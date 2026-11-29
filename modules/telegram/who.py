"""
modules/telegram/who.py — /who: which Telegram user posted what, where and when.

Every brand/destination x platform the news bot publishes is a row in
queue_store's `publish_log`, carrying two people:

  * the SUBMITTER — who sent the video / photo / link into the control group
    (for a bundle, who sent that video);
  * the PUBLISHER — who tapped the button that made it go: 🚀 Publish (the
    countdown), a time or 🇺🇸 US time slot on the plan card or publish picker,
    a time typed as a reply, the time tapped after a bundle's 🚀 Publish, or the as-is
    picker's ✅ Submit. A scheduled post is credited to whoever scheduled it.

`person(user, sender_chat)` turns a Telegram user into the {"id", "name"} the
log stores. `render(rows, now, hours)` is pure — Telegram HTML laid out like
/report: totals, one table per person (posts as publisher, split per
platform, + how many they sent in + IG views where measured), when they post
(Chisinau time, four bands of the day) and which accounts they post to.

Only posts made through the bot are known: a reel posted by hand in the app
has no Telegram user behind it, and anything published before this log
existed has no row.
"""
import datetime as dt
import html
import os
import sys
from collections import Counter, defaultdict

_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from modules.telegram.report import fmt_num, paginate  # noqa: E402

WINDOW_H = 168  # /who with no argument = the last 7 days

PLATFORMS = (("ig", "IG"), ("fb", "FB"), ("tw", "X"), ("tg", "TG"), ("yt", "YT"))
BANDS = (  # (label, first hour, last hour + 1) in the schedule's TZ
    ("00-06", 0, 6), ("06-12", 6, 12), ("12-18", 12, 18), ("18-24", 18, 24))
UNKNOWN = "unknown"


def person(user, sender_chat=None) -> dict | None:
    """{"id", "name"} for a Telegram user (a message's from_user or a
    callback's from_user). "@username" when there is one — it is what the
    group sees — else the full name. A message sent as the group itself (an
    anonymous admin) is the chat's title under the chat's id."""
    if sender_chat is not None:
        return {"id": sender_chat.id,
                "name": getattr(sender_chat, "title", None) or str(sender_chat.id)}
    if user is None:
        return None
    if getattr(user, "username", None):
        name = "@" + user.username
    else:
        name = " ".join(p for p in (getattr(user, "first_name", None),
                                    getattr(user, "last_name", None)) if p)
    return {"id": user.id, "name": name or str(user.id)}


def _tz():
    from modules.telegram import schedule
    return schedule.TZ


def _when(row: dict) -> dt.datetime | None:
    try:
        stamp = dt.datetime.fromisoformat(row["posted_at"])
    except (KeyError, TypeError, ValueError):
        return None
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=dt.timezone.utc)
    return stamp.astimezone(_tz())


def _key(row: dict, role: str):
    return row.get(f"{role}_id")


def _names(rows: list) -> dict:
    """{person id: the newest name seen for them} — a renamed user shows
    under their current name."""
    out = {}
    for r in rows:
        for role in ("publisher", "submitter"):
            pid = r.get(f"{role}_id")
            if pid is not None and r.get(f"{role}_name"):
                out[pid] = r[f"{role}_name"]
    return out


def _cut(name: str, width: int = 12) -> str:
    return name if len(name) <= width else name[:width - 1] + "…"


def _account_name(row: dict) -> str:
    return row.get("brand") or row.get("account") or "?"


def render(rows: list, now: dt.datetime | None = None,
           hours: int = WINDOW_H) -> list:
    """Telegram HTML pages for the publish_log `rows` of the last `hours`."""
    now = now or dt.datetime.now(dt.timezone.utc)
    span = f"{hours // 24} days" if hours % 24 == 0 and hours >= 48 else f"{hours} h"
    head = [f"👤 <b>Who posted — last {span}</b>"]
    if not rows:
        head.append("Nothing was published through the bot in that window.")
        return [head[0] + "\n" + head[1]]

    names = _names(rows)

    def label(pid) -> str:
        return names.get(pid, UNKNOWN) if pid is not None else UNKNOWN

    published = defaultdict(list)   # publisher id -> rows
    sent = Counter()                # submitter id -> rows they sent in
    for r in rows:
        published[_key(r, "publisher")].append(r)
        sent[_key(r, "submitter")] += 1
    people = sorted(set(published) | set(sent),
                    key=lambda p: (-len(published.get(p, ())), -sent[p], label(p)))

    real = [p for p in people if p is not None]
    total_views = sum(r["views"] for r in rows if r.get("views") is not None)
    measured = sum(1 for r in rows if r.get("views") is not None)
    head.append(f"{len(rows)} posts · {len(real)} "
                f"{'person' if len(real) == 1 else 'people'}"
                + (f" · 👁 {fmt_num(total_views)} IG views ({measured} reels "
                   "measured)" if measured else ""))
    head.append("")
    top = max(real, key=lambda p: len(published.get(p, ())), default=None)
    if top is not None and published.get(top):
        head.append(f"🏆 Most posts: <b>{html.escape(label(top))}</b> "
                    f"({len(published[top])})")
    with_views = {p: [r["views"] for r in published.get(p, ())
                      if r.get("views") is not None] for p in real}
    with_views = {p: v for p, v in with_views.items() if v}
    if with_views:
        best = max(with_views, key=lambda p: sum(with_views[p]) / len(with_views[p]))
        avg = sum(with_views[best]) / len(with_views[best])
        head.append(f"🔥 Best IG average: <b>{html.escape(label(best))}</b> "
                    f"({fmt_num(avg)} views a reel)")
    if None in published or None in sent:
        head.append("❔ <i>unknown</i> = posted before /who started recording, "
                    "or a scheduled post made before then")

    # 1. Posts per person, per platform.
    plats = [(k, lbl) for k, lbl in PLATFORMS
             if any(r["platform"] == k for r in rows)]
    header = f"{'Person':<12} {'Pub':>4} " + " ".join(f"{lbl:>3}" for _, lbl in plats) \
        + f" {'Sent':>4} {'Views':>6}"
    body = []
    for p in people:
        mine = published.get(p, [])
        by_plat = Counter(r["platform"] for r in mine)
        views = [r["views"] for r in mine if r.get("views") is not None]
        body.append(f"{_cut(label(p)):<12} {len(mine):>4} "
                    + " ".join(f"{by_plat.get(k, 0) or '·':>3}" for k, _ in plats)
                    + f" {sent[p] or '·':>4} "
                    f"{fmt_num(sum(views)) if views else '—':>6}")
    tables = [("📋 <b>Posts</b> (Pub = published, Sent = media sent in)",
               header, body)]

    # 2. When — publish time in Chisinau, four bands of the day.
    header = f"{'Person':<12} " + " ".join(f"{b:>5}" for b, _, _ in BANDS) + "  last"
    body = []
    for p in people:
        mine = [w for w in (_when(r) for r in published.get(p, [])) if w]
        if not mine:
            continue
        bands = Counter(next(b for b, lo, hi in BANDS if lo <= w.hour < hi)
                        for w in mine)
        last = max(mine).strftime("%d.%m %H:%M")
        body.append(f"{_cut(label(p)):<12} "
                    + " ".join(f"{bands.get(b, 0) or '·':>5}" for b, _, _ in BANDS)
                    + f"  {last}")
    if body:
        tables.append(("🕒 <b>When</b> (Chisinau time)", header, body))

    # 3. Which accounts each person posts to.
    tail = ["", "📍 <b>Accounts</b>"]
    for p in people:
        mine = published.get(p, [])
        if not mine:
            continue
        accounts = Counter(_account_name(r) for r in mine)
        listed = ", ".join(f"{html.escape(a)} {n}"
                           for a, n in accounts.most_common())
        tail.append(f"• <b>{html.escape(label(p))}</b>: {listed}")
    return paginate(head, tables, tail)


def main() -> None:
    import argparse
    import re

    from modules.telegram import queue_store

    ap = argparse.ArgumentParser(description="Print the /who report.")
    ap.add_argument("hours", nargs="?", type=int, default=WINDOW_H)
    args = ap.parse_args()
    queue_store.init()
    now = dt.datetime.now(dt.timezone.utc)
    rows = queue_store.publishes_since(now - dt.timedelta(hours=args.hours))
    for page in render(rows, now, args.hours):
        print(html.unescape(re.sub(r"</?(b|i|pre)>", "", page)))
        print()


if __name__ == "__main__":
    main()
