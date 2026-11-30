"""Alert messages and buttons — pure (Telegram HTML strings + button specs).

Callback namespace `r:`
  r:s:<incident>        📤 Send to bot — the listening account hands the video
                        (Telegram) or the link (Reddit…) to the news bot's group
  r:w:<incident>        toggle 👀 Watch (no longer on new alerts; old ones still work)
  r:x:<incident>        ✕ Not interesting -> the reasons row
  r:xr:<incident>:<k>   the reason (kept for learning) — closes the alert
  r:b:<incident>        back from the reasons row
  r:t:<incident>        📰 story alert: ✕ Not interesting -> its reasons row
  r:tr:<incident>:<k>   the story reason — closes the story alert only
  r:tb:<incident>       back from the story reasons row
"""
import datetime as dt
import html
import json

from modules.radar.sources.hazards import snap_map

EMOJI = {
    "robbery": "💰", "shooting": "🔫", "stabbing": "🔪", "fight": "👊", "police": "🚓",
    "chase": "🚨", "crash": "💥", "fire": "🔥", "explosion": "💥", "weather": "🌪",
    "flood": "🌊", "earthquake": "🌍", "disaster": "⚠️", "rescue": "🛟", "protest": "📢",
    "riot": "🔥", "politics": "🏛", "war": "🎖", "animal": "🐾", "crowd": "👥",
    "stunt": "🤸", "other": "📍",
}

REASONS = {
    "boring": "Boring", "old": "Old", "everywhere": "Already everywhere",
    "audience": "Not my audience", "graphic": "Too graphic",
}

STORY_REASONS = {
    "boring": "Boring", "old": "Old", "everywhere": "Already everywhere",
    "audience": "Not for Americans", "thin": "Not enough for a carousel",
}

TOPIC_EMOJI = {
    "politics": "🏛", "law": "⚖️", "economy": "💵", "celebrity": "⭐", "world": "🌍",
    "war": "🎖", "crime": "🚓", "science": "🔬", "tech": "💻", "health": "🩺",
    "disaster": "⚠️", "sports": "🏆", "bizarre": "🤯", "other": "📰",
}


def esc(s) -> str:
    return html.escape(str(s or ""), quote=False)


def ago(seconds: float) -> str:
    m = int(max(seconds, 0) // 60)
    if m < 1:
        return "just now"
    if m < 60:
        return f"{m} min ago"
    return f"{m // 60} h {m % 60} min ago"


def source_name(src: str) -> str:
    fam, _, rest = src.partition(":")
    if fam == "tg":
        return rest
    if fam == "reddit":
        return f"r/{rest}"
    if fam == "x":
        return f"@{rest}"
    if fam == "news":
        return rest
    return fam.upper()


_source_name = source_name


def _links(items, limit: int = 4) -> str:
    seen, parts = set(), []
    for it in items:
        if it["source"] in seen or not it["link"]:
            continue
        seen.add(it["source"])
        parts.append(f'<a href="{esc(it["link"])}">{esc(_source_name(it["source"]))}</a>')
        if len(parts) >= limit:
            break
    more = len({i["source"] for i in items}) - len(parts)
    return " · ".join(parts) + (f" +{more}" if more > 0 else "")


def incident_text(inc, items, now: float, note: str = "") -> str:
    cat = inc["category"] or "other"
    where = ", ".join(x for x in (inc["place"], inc["country"]) if x)
    first = min(i["time"] for i in items) if items else now
    sources = len({i["source"] for i in items})
    videos = sum(1 for i in items if i["has_video"])
    head = f'{EMOJI.get(cat, "📍")} <b>{esc(cat.upper())}</b>'
    if where:
        head += f" · {esc(where)}"
    head += f" · {ago(now - first)}"
    lines = [head, esc(inc["title"] or (items[0]["text"] if items else ""))[:300]]
    facts = [f"📡 {sources} source{'s' * (sources != 1)}", f"🎥 {videos}"]
    if inc["english"] in ("yes", "no"):
        facts.append("🗣 English" if inc["english"] == "yes" else "🗣 not English")
    for it in items:
        if it["source"].startswith("reddit:"):
            m = json.loads(it["metrics"] or "{}")
            facts.append(f"⬆ {m.get('ups', 0)} ({m.get('velocity', 0)}/min)")
            break
    old = [json.loads(i["metrics"] or "{}").get("old_clip") for i in items
           if i["source"].startswith("x:")]
    old = [o for o in old if o]
    if old:
        day = dt.datetime.fromtimestamp(min(old), dt.timezone.utc).strftime("%d %b")
        facts.append(f"📼 old clip — video first uploaded to X {day}")
    if inc["graphic"]:
        facts.append("⚠️ graphic")
    facts.append(f"score {inc['score']}")
    lines.append(" · ".join(facts))
    lines.append("🔗 " + _links(items))
    if inc["sent"]:
        lines.append("📤 sent to the news bot")
    else:
        lines.append("<i>→ 📤 Send to bot hands it to the news bot</i>")
    if inc["watch"]:
        lines.append("👀 watching")
    if inc["ignored"]:
        lines.append(f"✕ not interesting — {esc(REASONS.get(inc['ignored'], inc['ignored']))}")
    if note:
        lines.append(note)
    return "\n".join(lines)


def keyboard(inc) -> list:
    """Rows of (label, callback_data); [] once the alert is closed."""
    if inc["ignored"]:
        return []
    send = "📤 Sent ✓ (again?)" if inc["sent"] else "📤 Send to bot"
    return [[(send, f"r:s:{inc['id']}"), ("✕ Not interesting", f"r:x:{inc['id']}")]]


def send_target(items):
    """What 📤 Send to bot hands over: ("forward", item) for a Telegram video
    (forwarded as-is — no download), else ("link", url) for the first video
    with a link (Reddit…: the news bot downloads it), else (None, None)."""
    videos = [i for i in items if i["has_video"]]
    for it in videos:
        if it["source"].startswith("tg:"):
            return "forward", it
    for it in videos + list(items):
        if it["link"] and not it["source"].startswith("tg:"):
            return "link", it["link"]
    return None, None


def reasons_keyboard(inc_id: int) -> list:
    keys = list(REASONS.items())
    rows = [[(label, f"r:xr:{inc_id}:{k}") for k, label in keys[:3]],
            [(label, f"r:xr:{inc_id}:{k}") for k, label in keys[3:]]]
    rows.append([("↩ Back", f"r:b:{inc_id}")])
    return rows


def parse_callback(data: str):
    """('s'|'w'|'x'|'xr'|'b'|'t'|'tr'|'tb', incident id, reason|None) or None."""
    parts = (data or "").split(":")
    verbs = ("s", "w", "x", "xr", "b", "t", "tr", "tb")
    if len(parts) < 3 or parts[0] != "r" or parts[1] not in verbs:
        return None
    try:
        inc = int(parts[2])
    except ValueError:
        return None
    reason = parts[3] if parts[1] in ("xr", "tr") and len(parts) > 3 else None
    if parts[1] == "xr" and reason not in REASONS:
        return None
    if parts[1] == "tr" and reason not in STORY_REASONS:
        return None
    return parts[1], inc, reason


def hazard_text(item, now: float) -> str:
    cat = item.metrics.get("category", "disaster")
    lines = [f'{EMOJI.get(cat, "⚠️")} <b>{esc(cat.upper())}</b> · {esc(item.place or item.country)}'
             f" · {ago(now - item.time)}",
             esc(item.text)]
    links = []
    if item.link:
        links.append(f'<a href="{esc(item.link)}">{esc(item.source.upper())}</a>')
    sm = snap_map(item.lat, item.lon)
    if sm:
        links.append(f'<a href="{esc(sm)}">👻 Snap Map here</a>')
    if links:
        lines.append("🔗 " + " · ".join(links))
    lines.append("<i>→ no video yet: look on Snap Map / TikTok / X for this place</i>")
    return "\n".join(lines)


def story_text(inc, items, label: dict, now: float, note: str = "") -> str:
    """📰 Story alert: what happened, why it matters to Americans, the facts
    with their sources, and where to read more. The photos go above it."""
    topic = label.get("topic") or inc["story_topic"] or "other"
    first = min(i["time"] for i in items) if items else now
    head = f'📰 <b>STORY</b> · {TOPIC_EMOJI.get(topic, "📰")} {esc(topic)}'
    if label.get("us"):
        head += " · 🇺🇸"
    head += f" · {ago(now - first)}"
    lines = [head, f"<b>{esc(label.get('title') or inc['title'])}</b>"]
    if label.get("why_it_matters"):
        lines.append(f"💡 {esc(label['why_it_matters'])}")
    for f in label.get("facts") or []:
        src = f" — <i>{esc(f['source'])}</i>" if f.get("source") else ""
        lines.append(f"• {esc(f['fact'])}{src}")
    sources = len({i["source"] for i in items})
    photos = sum(i["n_photos"] or 0 for i in items)
    videos = sum(1 for i in items if i["has_video"])
    facts = [f"📡 {sources} source{'s' * (sources != 1)}", f"🖼 {photos}"]
    if videos:
        facts.append(f"🎥 {videos}")
    if label.get("online"):
        facts.append("🔎 checked online")
    facts.append(f"story {label.get('story_worthy', 0)}")
    lines.append(" · ".join(facts))
    lines.append("🔗 " + _links(items, limit=6))
    if inc["story_ignored"]:
        why = STORY_REASONS.get(inc["story_ignored"], inc["story_ignored"])
        lines.append(f"✕ not interesting — {esc(why)}")
    if note:
        lines.append(note)
    return "\n".join(lines)


def story_keyboard(inc) -> list:
    if inc["story_ignored"]:
        return []
    return [[("✕ Not interesting", f"r:t:{inc['id']}")]]


def story_reasons_keyboard(inc_id: int) -> list:
    keys = list(STORY_REASONS.items())
    rows = [[(label, f"r:tr:{inc_id}:{k}") for k, label in keys[:3]],
            [(label, f"r:tr:{inc_id}:{k}") for k, label in keys[3:]]]
    rows.append([("↩ Back", f"r:tb:{inc_id}")])
    return rows


def _story_title(inc) -> str:
    try:
        return json.loads(inc["story_label"] or "{}").get("title") or inc["title"]
    except ValueError:
        return inc["title"]


def briefing_text(today: dt.date, upcoming: list, hazards: list, top: list,
                  stories: list = ()) -> str:
    lines = [f"🌙 <b>Radar briefing — {today:%a %d %b}</b>", "", "<b>Coming up (7 days)</b>"]
    lines += [f"• {d:%a %d %b} — {esc(t)}" for d, t in upcoming] or ["• nothing on the calendar"]
    lines += ["", "<b>Hazards in the last 24 h</b>"]
    lines += [f"• {esc(h['title'])}" for h in hazards] or ["• none"]
    lines += ["", "<b>Top alerts in the last 24 h</b>"]
    lines += [f"• {EMOJI.get(i['category'] or 'other', '📍')} {esc(i['title'])} (score {i['score']})"
              for i in top] or ["• none"]
    lines += ["", "<b>Top 📰 stories in the last 24 h</b>"]
    lines += [f"• {esc(_story_title(i))} (story {i['story_score']})" for i in stories] or ["• none"]
    return "\n".join(lines)
