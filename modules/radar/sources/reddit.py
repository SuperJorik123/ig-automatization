"""Reddit posts under REDDIT_MAX_AGE_H old, with LIVE upvotes: videos (🎬
video alerts) and — since 2026-11-30 — image, gallery and link posts (📰
stories; a link to a news article is a story signal). Self (text-only) posts
are left out.

Reddit closed its public API to new apps (Oct 2026) and blocks subreddit
listings (new / rising / hot) to anything that isn't its own app — even a
logged-in session gets "403 Blocked". Two steps get around neither block,
they just don't need the listings:

  1. FIND — Arctic Shift (arctic-shift.photon-reddit.com), a free public
     Reddit archive that picks new posts up within minutes. One request per
     sub, posts since `now - REDDIT_MAX_AGE_H`. Its upvotes are the ones it
     saw at intake (a fresh post reads 1), so they are never used.
  2. LIVE — the posts kept above (Arctic Shift knows each post's link), one
     Reddit /comments/<id>.json request each — the only lookup Reddit still
     answers (/api/info.json and /by_id/ are 403 too, tested 2026-11-23) —
     sent with the cookies of SPARE Reddit accounts — one Netscape
     cookies.txt each: RADAR_REDDIT_COOKIES_FILE (default
     modules/radar/data/reddit_cookies.txt) plus every reddit_cookies*.txt
     beside it; requests take turns across them, and one that Reddit refuses
     rests REFUSED_REST_S (1 h; named in the group the first time) and is
     then tried again, while the others carry on
     over curl_cffi with a Chrome TLS fingerprint — Reddit answers "403
     Blocked" to every Python TLS client. Never the news bot's prod session:
     if Reddit flags this account, only the radar loses Reddit.

One request per post, so the accounts are spared: a post is re-read at most
REDDIT_CHECKS_MAX times, REDDIT_RECHECK_M apart, never again once it has
cleared the bar (`worth_a_look` — the pipeline takes it from there), and
requests go LIVE_PAUSE_S apart. Most posts never take off; the cap is what
stops a dud being re-read every half hour until it is 4 h old. No cookie
file = Reddit off.
"""
import glob
import http.cookiejar
import logging
import os
import time

import requests

from modules.radar import settings as S
from modules.radar.items import Item

log = logging.getLogger(__name__)

ARCTIC = "https://arctic-shift.photon-reddit.com/api/posts/search"
POST = "https://www.reddit.com/comments/{}.json"
# A free volunteer service. Its search times out under load and answers
# 422 {"error": "Timeout. Maybe slow down a bit"} — ~1 in 4 searches on
# 2026-12-09 at 1 s apart — so searches go 3 s apart and a timed-out one is
# retried once after ARCTIC_RETRY_S.
ARCTIC_PAUSE_S = 3.0
ARCTIC_RETRY_S = 8.0
LIVE_PAUSE_S = 2.0
# A refused spare account rests this long, then is tried again. Until
# 2026-12-09 one refusal retired it until its cookie file was re-exported:
# a single 403 at 05:46 that day switched Reddit off for good, though the
# account answered normally minutes later.
REFUSED_REST_S = 3600.0

# id -> {"checks": n, "last": ts, "done": bool, "created": ts}. In memory: a
# restart only costs one extra read per young post.
_track: dict = {}

_VIDEO_DOMAINS = ("v.redd.it", "streamable.com", "youtube.com", "youtu.be",
                  "x.com", "twitter.com", "tiktok.com", "instagram.com")


def accounts() -> list:
    """Every spare account's cookie file, in a stable order."""
    first = S.REDDIT_COOKIES_FILE
    pattern = os.path.join(os.path.dirname(first), "reddit_cookies*.txt")
    found = [first] if os.path.isfile(first) else []
    found += sorted(p for p in glob.glob(pattern) if os.path.abspath(p) != os.path.abspath(first))
    return found


def enabled() -> bool:
    return bool(accounts())


def _cookies(path: str | None = None) -> dict:
    jar = http.cookiejar.MozillaCookieJar()
    jar.load(path or S.REDDIT_COOKIES_FILE, ignore_discard=True, ignore_expires=True)
    return {c.name: c.value for c in jar if "reddit" in (c.domain or "")}


# Accounts Reddit refused, by file -> (its mtime then, resting until): tried
# again once the rest is over, or at once when the file is re-exported.
_dead: dict = {}
_strikes: dict = {}     # file -> refusals in a row (the group hears the first)
_turn = {"n": 0}
notices: list = []      # one-off messages for the group (main.poll_reddit)


def _alive() -> list:
    out = []
    for p in accounts():
        try:
            m = os.path.getmtime(p)
        except OSError:
            continue
        if p in _dead:
            mtime, until = _dead[p]
            if mtime == m and time.time() < until:
                continue
            del _dead[p]
            log.info("Reddit spare account %s: trying it again", os.path.basename(p))
        out.append(p)
    return out


def _get(url: str, **kw):
    """curl_cffi as Chrome (it is in requirements.txt), plain requests otherwise."""
    try:
        from curl_cffi import requests as cffi
    except ImportError:
        return requests.get(url, **kw)
    return cffi.get(url, impersonate="chrome", **kw)


def is_video(d: dict) -> bool:
    return bool(d.get("is_video") or d.get("post_hint") in ("hosted:video", "rich:video")
                or any(dom in (d.get("domain") or "") for dom in _VIDEO_DOMAINS))


def is_media(d: dict) -> bool:
    """Worth a live read: a video, an image / gallery, or a link out (an
    article). Not a self post."""
    if is_video(d):
        return True
    if d.get("is_self") or (d.get("domain") or "").startswith("self."):
        return False
    return bool(d.get("is_gallery") or d.get("post_hint") in ("image", "link")
                or d.get("url_overridden_by_dest") or d.get("url"))


def photo_urls(d: dict, limit: int = 10) -> list:
    """The post's pictures, biggest version: a gallery's images in order, an
    image post's image, a link post's preview (the article's own picture)."""
    meta = d.get("media_metadata") or {}
    out = []
    order = [g.get("media_id") for g in ((d.get("gallery_data") or {}).get("items") or [])]
    for mid in order or list(meta):
        m = meta.get(mid) or {}
        u = (m.get("s") or {}).get("u") or (m.get("s") or {}).get("gif") or ""
        if m.get("e") == "Image" and u.startswith("https://"):
            out.append(u.replace("&amp;", "&"))
    if not out and not is_video(d):
        u = _thumb(d)
        if u:
            out.append(u.replace("&amp;", "&"))
    return out[:limit]


def _thumb(d: dict) -> str:
    try:
        return d["preview"]["images"][0]["source"]["url"]
    except (KeyError, IndexError, TypeError):
        t = d.get("thumbnail") or ""
        return t if t.startswith("https://") else ""


# --- 1. find ------------------------------------------------------------------
def _arctic(sub: str, after: int):
    """One Arctic Shift search, retried once when its search timed out."""
    for attempt in (1, 2):
        r = requests.get(ARCTIC, params={"subreddit": sub, "after": after, "limit": 100},
                         headers={"User-Agent": S.USER_AGENT}, timeout=30)
        if attempt == 1 and r.status_code == 422 and "timeout" in (r.text or "").lower():
            time.sleep(ARCTIC_RETRY_S)
            continue
        r.raise_for_status()
        return r


def recent(now: float) -> list:
    """Arctic Shift's records of every media post in REDDIT_SUBS younger than
    REDDIT_MAX_AGE_H. A sub that fails is skipped (logged); all failing raises."""
    after = int(now - S.REDDIT_MAX_AGE_H * 3600)
    posts, errors = {}, []
    for n, sub in enumerate(S.REDDIT_SUBS):
        if n:
            time.sleep(ARCTIC_PAUSE_S)
        try:
            r = _arctic(sub, after)
            for p in r.json().get("data") or []:
                if p.get("id") and is_media(p):
                    posts[str(p["id"])] = p
        except Exception as exc:
            errors.append(f"{sub}: {exc}")
    if errors and len(errors) == len(S.REDDIT_SUBS):
        raise RuntimeError("Arctic Shift unreachable — " + errors[0])
    for e in errors:
        log.warning("Arctic Shift %s", e)
    return list(posts.values())


def due(posts: list, now: float) -> list:
    """The ids worth a Reddit request this poll."""
    cutoff = now - S.REDDIT_MAX_AGE_H * 3600
    for k in [k for k, t in _track.items() if t["created"] < cutoff]:
        del _track[k]
    out = []
    for p in posts:
        t = _track.setdefault(str(p["id"]), {"checks": 0, "last": 0.0, "done": False,
                                             "created": float(p.get("created_utc") or now)})
        if (t["done"] or t["checks"] >= S.REDDIT_CHECKS_MAX
                or now - t["last"] < S.REDDIT_RECHECK_M * 60):
            continue
        out.append(str(p["id"]))
    return out


# --- 2. live --------------------------------------------------------------------
def live(ids: list, now: float) -> dict:
    """Reddit's current data for `ids` as one Listing ({"data": {"children"}}),
    the requests taking turns across the spare accounts."""
    children, jars = [], {}
    for n, pid in enumerate(ids):
        alive = _alive()
        if not alive:
            raise RuntimeError(
                "Reddit refused every spare account — resting, tried again within "
                f"{REFUSED_REST_S / 3600:g} h. If it keeps happening: cookies expired or "
                "accounts flagged? Re-export " + ", ".join(os.path.basename(p) for p in accounts()))
        if n:
            time.sleep(LIVE_PAUSE_S)
        path = alive[_turn["n"] % len(alive)]
        _turn["n"] += 1
        if path not in jars:
            jars[path] = _cookies(path)
        r = _get(POST.format(pid), params={"raw_json": 1, "limit": 1}, cookies=jars[path],
                 timeout=30)
        if r.status_code in (401, 403) or (r.status_code == 200
                                           and not r.text.lstrip().startswith("[")):
            _dead[path] = (os.path.getmtime(path), time.time() + REFUSED_REST_S)
            _strikes[path] = _strikes.get(path, 0) + 1
            msg = (f"Reddit answered {r.status_code} to the spare account in "
                   f"{os.path.basename(path)} — it rests {REFUSED_REST_S / 3600:g} h and is "
                   f"tried again; {len(_alive())} account(s) left meanwhile. Refused "
                   f"{_strikes[path]}x in a row — if that keeps growing, the cookies "
                   f"expired or the account is flagged: re-export that file.")
            if _strikes[path] == 1:
                log.error(msg)          # errmail: once per run of refusals, not hourly
                notices.append(msg)
            else:
                log.warning(msg)
            continue          # this post waits for the next poll
        if _strikes.pop(path, 0):
            log.info("Reddit spare account %s answers again", os.path.basename(path))
        t = _track.get(pid)
        if t is not None:
            t["checks"] += 1
            t["last"] = now
        if r.status_code == 404:
            if t is not None:
                t["done"] = True
            continue
        r.raise_for_status()
        try:
            children.append(r.json()[0]["data"]["children"][0])
        except (KeyError, IndexError, TypeError, ValueError):
            continue
    return {"data": {"children": children}}


def parse(listing: dict, now: float) -> list:
    """Media posts (video / image / gallery / link) younger than REDDIT_MAX_AGE_H as Items."""
    out = []
    for child in (listing.get("data") or {}).get("children", []):
        d = child.get("data") or {}
        created = float(d.get("created_utc") or 0)
        age_min = max((now - created) / 60, 1.0)
        if not created or age_min > S.REDDIT_MAX_AGE_H * 60 or not is_media(d):
            continue
        if d.get("removed_by_category"):
            continue                       # removed by mods / Reddit
        ups = int(d.get("ups") or d.get("score") or 0)
        video = is_video(d)
        photos = photo_urls(d)
        text = d.get("title") or ""
        out_url = d.get("url_overridden_by_dest") or ""
        if not video and out_url and "reddit.com" not in out_url and "redd.it" not in out_url:
            text += "\n" + out_url              # the article it links to
        out.append(Item(
            source=f"reddit:{d.get('subreddit', '?')}",
            ext_id=str(d.get("id")),
            time=created,
            text=text,
            link="https://www.reddit.com" + (d.get("permalink") or ""),
            has_video=video,
            n_photos=len(photos),
            ref={"photo_urls": photos},
            metrics={"ups": ups, "velocity": round(ups / age_min, 2),
                     "comments": int(d.get("num_comments") or 0),
                     "nsfw": bool(d.get("over_18"))},
            thumb=_thumb(d) if video else None,
        ))
    return out


def worth_a_look(it: Item) -> bool:
    m = it.metrics
    return m.get("ups", 0) >= S.REDDIT_MIN_UPS or m.get("velocity", 0) >= 1.0


def fetch(now: float | None = None) -> list:
    """Blocking. Raises on trouble — the caller counts failures."""
    now = now or time.time()
    ids = due(recent(now), now)
    if not ids:
        return []
    items = parse(live(ids, now), now)
    for it in items:
        if worth_a_look(it):
            _track[it.ext_id]["done"] = True   # the pipeline has it now
    return items
