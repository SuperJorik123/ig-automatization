"""Which watched sources actually post — `py -m modules.radar --activity [hours]`.

Read from the radar's own DB (every post it received, KEEP_DAYS back), so it
costs no request. A source silent for more than `stale_h` (72 h, owner
2026-11-30: "more than 3 days, no need to listen") is flagged, and one with no
post at all since the radar began is "never". What counts: every Telegram
post; Reddit media posts that reached a live upvote read; X media tweets —
video only before 2026-11-30, so an X account that posts only text or photos
looked silent until then. See docs/RADAR_SOURCES.md.
"""
from modules.radar import settings as S
from modules.radar.sources import news, telegram as tgsrc, x as xsrc

STALE_H = 72


def configured() -> dict:
    """{family: [source key as stored]} for everything the radar listens to."""
    return {
        "tg": [f"tg:@{h}" for h in tgsrc.load_channels()],
        "reddit": [f"reddit:{s}" for s in S.REDDIT_SUBS],
        "x": [f"x:{h}" for h in xsrc.load_handles()],
        "news": [f"news:{s['name']}" for s in news.load_sites()],
    }


def last_posts(store) -> dict:
    """{source lower-cased: (posts, newest post time, first seen)}."""
    rows = store.db.execute(
        "SELECT source, COUNT(*) AS n, MAX(time) AS last, MIN(seen) AS first"
        " FROM items GROUP BY source").fetchall()
    return {r["source"].lower(): (r["n"], r["last"], r["first"]) for r in rows}


def report(conf: dict, seen: dict, now: float, stale_h: float = STALE_H) -> list:
    """Lines, the silent sources first in each family."""
    first_all = min((v[2] for v in seen.values()), default=now)
    lines = [f"Radar sources — data since {(now - first_all) / 86400:.1f} days ago; "
             f"silent = no post for {stale_h:g} h+"]
    for fam, keys in conf.items():
        if not keys:
            continue
        rows = []
        for k in keys:
            n, last, _ = seen.get(k.lower(), (0, None, None))
            age = (now - last) / 3600 if last else None
            mark = "never" if age is None else ("SILENT" if age > stale_h else "ok")
            rows.append((0 if mark != "ok" else 1, -(age or 1e9), k, n, age, mark))
        lines.append(f"\n== {fam}")
        for _, _, k, n, age, mark in sorted(rows):
            when = "no post seen" if age is None else f"last post {age:6.1f} h ago"
            lines.append(f"  {mark:6} {k:34} {when}  ({n} posts)")
    return lines
