"""X (Twitter) media posts from the accounts in x_accounts.json — read by SPARE
X accounts on shifts, at a human pace. Videos feed 🎬 video alerts; photo
tweets (since 2026-11-30, same one search) feed 📰 stories.

How it reads (2026-11-27, X's new web app): ONE search request per check —
`(from:a OR from:b …) filter:media`, "Latest" — the same GraphQL call
x.com's search page makes (`postListQuery`, a persisted query id), sent with
a spare account's cookies (auth_token + ct0) and the public web bearer, over
curl_cffi as Chrome. Only media tweets come back, newest first, from every
watched account at once, so no X List has to exist. X allows 50 of these per
15 minutes; a check every ~12 minutes is nowhere near it.

The search reply carries no media, so each NEW tweet is looked up once on
X's public embed service (cdn.syndication.twimg.com — no account, no
cookies): video or photos, thumbnail (for the AI label), duration, and the
video's media id. When that lookup fails the tweet is taken as a video (the
old behaviour — the search used to return only videos).
A media id is a snowflake — its upload time is in it — so a tweet re-posting
a video uploaded days ago is flagged as an old clip without another request.

When (x_shifts.json, owner): each shift names its accounts; every account on
shift runs its OWN rhythm — `Rhythm` — rather than a fixed poll:
  * gaps are log-normal around RADAR_X_MEAN_GAP_M (12 min average), never a
    round number, 2-40 min; each account is a bit faster or lazier than the
    other, and every shift a little different;
  * 1-2 breaks of 30-60 min per shift, at random times;
  * the shift starts and ends ±15 min off the clock;
  * a check that finds RADAR_X_BURST_NEW+ new videos (something is
    happening) makes that account look every ~3 min for 20-40 min;
  * a check scrolls one page further only when everything on the first page
    was new — what a person does when they've missed a lot.
An account X refuses (401/403, locked, rate-limited) stops for the rest of
its shift — no retries — and is named in the group; the other one carries
on. A re-exported cookie file (newer mtime) brings it back.

Video downloads never use the accounts: 📤 Send to bot posts the tweet link
and the news bot's yt-dlp fetches it logged out.
"""
import datetime as dt
import http.cookiejar
import json
import logging
import math
import os
import random
import re
import time
import urllib.parse
from dataclasses import dataclass, field
from zoneinfo import ZoneInfo

from modules.radar import settings as S
from modules.radar.items import Item

log = logging.getLogger(__name__)

# The bearer token x.com's own web app sends — public, the same for everyone.
BEARER = ("AAAAAAAAAAAAAAAAAAAAANRILgAAAAAAnNwIzUejRCOuH5E6I8xnZz4puTs%3D"
          "1Zv7ttfk8LF81IUq16cHjhLTvJu4FA33AGWWjCpTnA")
SEARCH_NAME = "postListQuery"
SEARCH_URL = "https://x.com/i/api/graphql/{id}/" + SEARCH_NAME
EMBED_URL = "https://cdn.syndication.twimg.com/tweet-result"
TWITTER_EPOCH_MS = 1288834974657
QUERY_MAX_CHARS = 450          # X refuses very long search queries
MEDIA_FILTER = "filter:media"  # videos AND photos (filter:native_video until 2026-11-30)
EMBED_PAUSE_S = 1.5

# Rhythm constants (minutes unless noted) — see the module docstring.
GAP_MIN, GAP_MAX, GAP_SIGMA = 2.0, 40.0, 0.55
BURST_MEDIAN, BURST_MIN, BURST_MAX = 3.0, 1.5, 6.0
BURST_LEN = (20.0, 40.0)
BREAKS = (1, 2)
BREAK_LEN = (30.0, 60.0)
EDGE_JITTER = 15.0             # shift start / end, ± minutes
PERSONA = (0.85, 1.15)         # each account's own pace
DAILY = (0.9, 1.1)             # and each shift's


class AccountRefused(Exception):
    """X turned this account away — it stops for the rest of its shift."""


class QueryGone(Exception):
    """X no longer knows the search query id — its web app changed."""


# --- config ---------------------------------------------------------------------
@dataclass
class Shift:
    start: dt.time
    end: dt.time
    accounts: list


def _hm(s: str) -> dt.time:
    h, m = (int(x) for x in s.strip().split(":"))
    return dt.time(h % 24, m)


def load_shifts(path: str | None = None):
    """(ZoneInfo, [Shift]) from x_shifts.json; no file = (tz, [])."""
    path = path or S.X_SHIFTS_FILE
    if not os.path.isfile(path):
        return ZoneInfo(S.TZ), []
    with open(path, encoding="utf-8") as fh:
        cfg = json.load(fh)
    tz = ZoneInfo(cfg.get("timezone") or S.TZ)
    shifts = [Shift(_hm(s["from"]), _hm(s["to"]), [str(a) for a in s.get("accounts") or []])
              for s in cfg.get("shifts") or []]
    return tz, shifts


def load_handles(path: str | None = None) -> list:
    path = path or S.X_ACCOUNTS_FILE
    if not os.path.isfile(path):
        return []
    with open(path, encoding="utf-8") as fh:
        cfg = json.load(fh)
    out = []
    for a in cfg.get("accounts") or []:
        h = (a.get("handle") if isinstance(a, dict) else str(a)).strip().lstrip("@")
        if h and h.lower() not in {x.lower() for x in out}:
            out.append(h)
    return out


def cookie_file(account: str) -> str:
    return os.path.join(S.DATA_DIR, f"x_cookies_{account}.txt")


def accounts(shifts=None) -> list:
    """Every account named in a shift that has a cookie file, stable order."""
    if shifts is None:
        _, shifts = load_shifts()
    out = []
    for sh in shifts:
        for a in sh.accounts:
            if a not in out and os.path.isfile(cookie_file(a)):
                out.append(a)
    return out


def enabled() -> bool:
    return bool(accounts()) and bool(load_handles())


def queries(handles: list) -> list:
    """`(from:a OR from:b …) filter:media`, split so none is too long."""
    out, cur = [], []
    for h in handles:
        trial = cur + [h]
        if cur and len(_query(trial)) > QUERY_MAX_CHARS:
            out.append(_query(cur))
            trial = [h]
        cur = trial
    if cur:
        out.append(_query(cur))
    return out


def _query(handles: list) -> str:
    return "(" + " OR ".join(f"from:{h}" for h in handles) + ") " + MEDIA_FILTER


# --- when: one human-like rhythm per account ---------------------------------------
def windows(shifts, account: str, tz, around: dt.datetime) -> list:
    """The account's shift windows (start, end) as aware datetimes, for the
    days around `around` — a shift past midnight ends the next day."""
    out = []
    for d in range(-1, 3):
        day = (around.astimezone(tz) + dt.timedelta(days=d)).date()
        for sh in shifts:
            if account not in sh.accounts:
                continue
            start = dt.datetime.combine(day, sh.start, tz)
            end = dt.datetime.combine(day, sh.end, tz)
            if end <= start:
                end += dt.timedelta(days=1)
            out.append((start, end))
    return sorted(out)


@dataclass
class Rhythm:
    """When ONE account looks next. Pure: the clock and the dice come in."""
    account: str
    rng: random.Random = field(default_factory=random.Random)
    pace: float = 1.0
    window: tuple | None = None        # (start_ts, end_ts) of the current shift
    breaks: list = field(default_factory=list)
    daily: float = 1.0
    burst_until: float = 0.0
    next_at: float | None = None
    refused_until: float = 0.0         # end of the shift X refused it in
    shift_start: float = 0.0           # the clock start of the shift in use —
                                       # jitter must never reopen the same one

    def __post_init__(self):
        if self.pace == 1.0:
            self.pace = self.rng.uniform(*PERSONA)

    # -- the dice -------------------------------------------------------------
    def gap_s(self, now: float) -> float:
        if now < self.burst_until:
            m = self.rng.lognormvariate(math.log(BURST_MEDIAN), 0.35)
            return min(max(m, BURST_MIN), BURST_MAX) * 60
        # A log-normal's mean is median·e^(σ²/2): pick the median that gives
        # the configured MEAN, then this account's and this shift's pace.
        median = S.X_MEAN_GAP_M / math.exp(GAP_SIGMA ** 2 / 2) * self.pace * self.daily
        m = self.rng.lognormvariate(math.log(median), GAP_SIGMA)
        return min(max(m, GAP_MIN), GAP_MAX) * 60

    def _open(self, start: float, end: float):
        j = EDGE_JITTER * 60
        start += self.rng.uniform(-j, j)
        end += self.rng.uniform(-j, j)
        self.window = (start, end)
        self.daily = self.rng.uniform(*DAILY)
        self.burst_until = 0.0
        self.breaks = []
        span = end - start
        for _ in range(self.rng.randint(*BREAKS)):
            length = self.rng.uniform(*BREAK_LEN) * 60
            if span < length + 2 * 3600:
                break
            b = self.rng.uniform(start + 1800, end - 1800 - length)
            self.breaks.append((b, b + length))
        self.breaks.sort()

    def _next_window(self, shifts, tz, now: float):
        """Open the shift we're in (or the next one); False when there's none."""
        here = dt.datetime.fromtimestamp(now, tz)
        for start, end in windows(shifts, self.account, tz, here):
            if end.timestamp() > now and start.timestamp() > self.shift_start:
                self.shift_start = start.timestamp()
                self._open(start.timestamp(), end.timestamp())
                if self.window[1] <= now:        # its jittered end already passed
                    continue
                return True
        self.window = None
        return False

    def plan(self, shifts, tz, now: float, found_new: int = 0) -> float | None:
        """Pick `next_at` after a check at `now` (or at start-up), and return it.
        None = the account has no shift at all."""
        if found_new >= S.X_BURST_NEW:
            self.burst_until = now + self.rng.uniform(*BURST_LEN) * 60
        if self.window is None or now >= self.window[1]:
            if not self._next_window(shifts, tz, now):
                self.next_at = None
                return None
        start, end = self.window
        if now < start:
            t = start
        else:
            t = now + self.gap_s(now)
        for b0, b1 in self.breaks:
            if b0 <= t < b1:
                t = b1 + self.rng.uniform(0, 4) * 60
        if t >= end:
            if not self._next_window(shifts, tz, now):
                self.next_at = None
                return None
            t = self.window[0]
        self.next_at = t
        return t

    def refuse(self, now: float):
        """X refused it: done until this shift is over."""
        end = self.window[1] if self.window and self.window[1] > now else now + 3600
        self.refused_until = end


# --- the requests ---------------------------------------------------------------
_sessions: dict = {}   # account -> (cookie mtime, Session): one "browser" each


def _session(account: str):
    """The account's long-lived session — same fingerprint, same connection,
    and a ct0 X rotates stays rotated. A re-exported file starts a new one."""
    m = os.path.getmtime(cookie_file(account))
    cached = _sessions.get(account)
    if cached and cached[0] == m:
        return cached[1]
    s = _new_session(account)
    _sessions[account] = (m, s)
    return s


def _new_session(account: str):
    from curl_cffi import requests as cffi
    jar = http.cookiejar.MozillaCookieJar()
    jar.load(cookie_file(account), ignore_discard=True, ignore_expires=True)
    s = cffi.Session(impersonate="chrome")
    for c in jar:
        if "x.com" in (c.domain or "") or "twitter.com" in (c.domain or ""):
            s.cookies.set(c.name, c.value, domain=c.domain)
    return s


def _ct0(sess) -> str:
    for c in sess.cookies.jar:
        if c.name == "ct0":
            return c.value
    return ""


def search(sess, query: str, cursor: str | None = None) -> dict:
    v = {"query": query, "product": "Latest", "cursor": cursor}
    url = (SEARCH_URL.format(id=S.X_SEARCH_ID) + "?variables="
           + urllib.parse.quote(json.dumps(v, separators=(",", ":"))))
    headers = {
        "authorization": "Bearer " + BEARER,
        "x-csrf-token": _ct0(sess),
        "x-twitter-auth-type": "OAuth2Session",
        "x-twitter-active-user": "yes",
        "x-twitter-client-language": "en",
        "content-type": "application/json",
        "referer": "https://x.com/search?q=" + urllib.parse.quote(query) + "&src=typed_query&f=live",
    }
    r = sess.get(url, headers=headers, timeout=30)
    return check(r.status_code, r.text)


# X's error codes that mean the ACCOUNT is the problem, not the request.
_ACCOUNT_CODES = {32, 64, 88, 89, 141, 215, 326, 353}


def check(status: int, body: str) -> dict:
    """The parsed reply, or AccountRefused / QueryGone / RuntimeError."""
    if status in (401, 403, 429):
        raise AccountRefused(f"X answered {status}")
    if status in (400, 404) and "query" in body.lower():
        raise QueryGone(f"X answered {status} to the search (query id {S.X_SEARCH_ID})")
    if status != 200:
        raise RuntimeError(f"X answered {status}: {body[:200]}")
    try:
        data = json.loads(body)
    except ValueError:
        raise RuntimeError("X sent something that isn't JSON: " + body[:200])
    errors = data.get("errors") or []
    if errors and not data.get("data"):
        codes = {e.get("code") for e in errors if isinstance(e, dict)}
        msg = "; ".join(str(e.get("message", e))[:120] for e in errors)
        if codes & _ACCOUNT_CODES:
            raise AccountRefused(msg)
        raise RuntimeError(msg)
    return data


def parse(data: dict) -> tuple:
    """([tweet dict], bottom cursor) from a search reply."""
    try:
        instr = data["data"]["search_by_raw_query"]["search_timeline"]["timeline"]["instructions"]
    except (KeyError, TypeError):
        return [], None
    tweets, cursor = [], None
    for ins in instr or []:
        for e in ins.get("entries") or []:
            c = e.get("content") or {}
            if c.get("__typename") == "TimelineTimelineCursor":
                if c.get("cursor_type") == "Bottom":
                    cursor = c.get("value")
                continue
            res = (((c.get("content") or {}).get("tweet_results") or {}).get("result") or {})
            if res.get("__typename") == "TweetWithVisibilityResults":
                res = res.get("tweet") or {}
            if res.get("__typename") != "Tweet" or not res.get("rest_id"):
                continue
            user = (((res.get("core") or {}).get("user_results") or {}).get("result") or {})
            det, cnt = res.get("details") or {}, res.get("counts") or {}
            tweets.append({
                "id": str(res["rest_id"]),
                "handle": ((user.get("core") or {}).get("screen_name") or "").strip(),
                "text": det.get("full_text") or "",
                "time": (det.get("created_at_ms") or 0) / 1000 or snowflake_time(res["rest_id"]),
                "likes": int(cnt.get("favorite_count") or 0),
                "reposts": int(cnt.get("retweet_count") or 0),
                "views": int((res.get("views") or {}).get("count") or 0),
            })
    return tweets, cursor


def snowflake_time(sid) -> float:
    """Unix seconds an X id (tweet or media) was minted."""
    try:
        return ((int(sid) >> 22) + TWITTER_EPOCH_MS) / 1000
    except (TypeError, ValueError):
        return 0.0


def _embed_token(tweet_id: str) -> str:
    """The token x.com's embed widget sends: (id / 1e15 · π) in base 36."""
    x = int(tweet_id) / 1e15 * math.pi
    digits = "0123456789abcdefghijklmnopqrstuvwxyz"
    whole, frac = int(x), x - int(x)
    out = ""
    while whole:
        out = digits[whole % 36] + out
        whole //= 36
    out = out or "0"
    for _ in range(10):
        frac *= 36
        out += digits[int(frac)]
        frac -= int(frac)
    return re.sub(r"(0+|\.)", "", out)


def media(tweet_id: str) -> dict:
    """{video, thumb, duration, media_time, photos} from the public embed
    service — {} on any trouble (taken as a video, without a thumbnail). No
    account."""
    from curl_cffi import requests as cffi
    try:
        r = cffi.get(EMBED_URL, params={"id": tweet_id, "lang": "en",
                                        "token": _embed_token(tweet_id)},
                     impersonate="chrome", timeout=20)
        if r.status_code != 200:
            return {}
        return embed_media(r.json())
    except Exception as exc:
        log.info("X embed lookup of %s failed: %s", tweet_id, exc)
        return {}


def embed_media(d: dict) -> dict:
    details = d.get("mediaDetails") or []
    for m in details:
        if m.get("type") not in ("video", "animated_gif"):
            continue
        mid = m.get("id_str") or ""
        if not mid:
            found = re.search(r"/(\d{15,})/", m.get("media_url_https") or "")
            mid = found.group(1) if found else ""
        return {"video": True, "thumb": m.get("media_url_https") or "",
                "duration": ((m.get("video_info") or {}).get("duration_millis") or 0) / 1000,
                "media_time": snowflake_time(mid) if mid else 0.0, "photos": []}
    photos = [m["media_url_https"] for m in details
              if m.get("type") == "photo" and str(m.get("media_url_https") or "").startswith("https://")]
    if photos:
        return {"video": False, "thumb": photos[0], "duration": 0.0, "media_time": 0.0,
                "photos": photos[:4]}
    return {}


def to_item(tw: dict, med: dict) -> Item:
    metrics = {"likes": tw["likes"], "reposts": tw["reposts"], "views": tw["views"]}
    video = med.get("video", True)       # lookup failed = a video, as before
    photos = [] if video else list(med.get("photos") or [])
    mt = med.get("media_time") or 0
    if mt and tw["time"] - mt > S.X_STALE_H * 3600:
        metrics["old_clip"] = int(mt)        # the video was uploaded long before
    return Item(
        source=f"x:{tw['handle'] or '?'}",
        ext_id=tw["id"],
        time=tw["time"],
        text=tw["text"],
        link=f"https://x.com/{tw['handle'] or 'i'}/status/{tw['id']}",
        has_video=video,
        n_photos=len(photos),
        duration=float(med.get("duration") or 0),
        metrics=metrics,
        ref={"photo_urls": photos},
        thumb=(med.get("thumb") or None) if video else None,
    )


# --- one check by one account ----------------------------------------------------
_seen: dict = {}       # tweet id -> first seen (in memory: the DB dedupes anyway)


def check_feed(account: str, handles: list, now: float | None = None,
               search_fn=None, media_fn=None, sess=None, pause=time.sleep) -> list:
    """Blocking. One look at the feed by `account`: the new media tweets under
    X_MAX_AGE_H as Items. Raises AccountRefused / QueryGone / RuntimeError."""
    now = now or time.time()
    search_fn = search_fn or search
    media_fn = media_fn or media
    if sess is None and search_fn is search:
        sess = _session(account)
    cutoff = now - S.X_MAX_AGE_H * 3600
    for k in [k for k, t in _seen.items() if t < cutoff - 86400]:
        del _seen[k]
    fresh = []
    for q in queries(handles):
        tweets, cursor = parse(search_fn(sess, q))
        young = [t for t in tweets if t["time"] >= cutoff]
        new = [t for t in young if t["id"] not in _seen]
        # Scroll once only when the whole first page was news to us.
        if tweets and cursor and len(new) == len(tweets):
            pause(random.uniform(2, 6))
            more, _ = parse(search_fn(sess, q, cursor))
            new += [t for t in more if t["time"] >= cutoff and t["id"] not in _seen]
        fresh += new
    out = []
    for n, tw in enumerate({t["id"]: t for t in fresh}.values()):
        if n:
            pause(EMBED_PAUSE_S)
        _seen[tw["id"]] = now
        out.append(to_item(tw, media_fn(tw["id"])))
    return out


# --- the shift manager the radar runs --------------------------------------------
class Watch:
    """Every account's rhythm + what the group should hear. `due(now)` says
    which accounts look now; `done(account, now, found)` / `refused(…)` move
    them on. No I/O except reading the two json files and cookie mtimes."""

    def __init__(self, rng: random.Random | None = None):
        self.rng = rng or random.Random()
        self.tz, self.shifts = load_shifts()
        self.rhythms: dict = {}
        self.notices: list = []
        self._mtimes: dict = {}

    def reload(self, now: float):
        self.tz, self.shifts = load_shifts()
        for a in accounts(self.shifts):
            if a not in self.rhythms:
                r = Rhythm(a, rng=random.Random(self.rng.random()))
                r.plan(self.shifts, self.tz, now)
                self.rhythms[a] = r
                self._mtimes[a] = os.path.getmtime(cookie_file(a))
        for a in list(self.rhythms):
            if a not in accounts(self.shifts):
                del self.rhythms[a]

    def due(self, now: float) -> list:
        out = []
        for a, r in self.rhythms.items():
            if r.refused_until:
                try:
                    m = os.path.getmtime(cookie_file(a))
                except OSError:
                    continue
                if m != self._mtimes.get(a):         # cookies re-exported
                    self._mtimes[a] = m
                    r.refused_until = 0.0
                    self.notices.append(f"X account {a}: new cookies — back on its shift")
                    r.plan(self.shifts, self.tz, now)
                elif now < r.refused_until:
                    continue
                else:
                    r.refused_until = 0.0
                    r.plan(self.shifts, self.tz, now)
            if r.next_at is not None and now >= r.next_at:
                out.append(a)
        return out

    def done(self, account: str, now: float, found: int = 0):
        self.rhythms[account].plan(self.shifts, self.tz, now, found)

    def refused(self, account: str, now: float, why: str):
        r = self.rhythms[account]
        r.refuse(now)
        left = [a for a, x in self.rhythms.items() if not x.refused_until]
        until = dt.datetime.fromtimestamp(r.refused_until, self.tz).strftime("%H:%M")
        self.notices.append(
            f"X refused spare account {account} ({why}) — it rests until its shift "
            f"ends ({until}); {len(left)} account(s) still reading. If it keeps "
            f"happening, re-export {os.path.basename(cookie_file(account))}.")

    def status(self, now: float) -> list:
        lines = []
        for a, r in sorted(self.rhythms.items()):
            if r.refused_until and now < r.refused_until:
                lines.append(f"X {a}: ⚠️ refused, resting")
            elif r.next_at is None:
                lines.append(f"X {a}: no shift")
            elif r.window and r.window[0] <= now:
                nxt = dt.datetime.fromtimestamp(r.next_at, self.tz).strftime("%H:%M")
                lines.append(f"X {a}: on shift, next look ~{nxt}")
            else:
                st = dt.datetime.fromtimestamp(r.next_at, self.tz).strftime("%a %H:%M")
                lines.append(f"X {a}: off, shift starts ~{st}")
        return lines


def simulate(hours: float = 24, start: float | None = None, seed: int | None = None) -> list:
    """(account, time) of every look over `hours` — no requests. For --x-plan."""
    start = start or time.time()
    w = Watch(random.Random(seed))
    w.reload(start)
    out, t = [], start
    while t < start + hours * 3600:
        nxt = [r.next_at for r in w.rhythms.values() if r.next_at]
        if not nxt:
            break
        t = min(nxt)
        if t >= start + hours * 3600:
            break
        for a in w.due(t):
            out.append((a, t))
            w.done(a, t, 0)
    return out
