"""
modules/telegram/branded.py — the Brand-it flow's pure pieces: the plan card
(defaults, summary lines, the card and its editor keyboards), which platforms
a set of renders can publish to, and the platform picker. Lifted out of
news_bot.py the same way reactions.py was: news_bot exits at import without
env, so anything that wants an offline test has to live here. No I/O beyond
one os.path check.

A branded post opens as ONE plan card — brands, design and platforms already
filled in from what the operator chose last time — instead of a wizard that
asks each question on its own screen (see "The plan card" below).

The publish step picks PLATFORMS, not brand→platform pairs. Brands are already
chosen (and rendered) one step earlier, so re-listing every combination made
the keyboard grow brands×platforms rows for a choice the operator makes per
platform anyway: "this one goes to X and IG". `expand` turns the ticked
platforms back into the flat pair list `_do_publish` consumes.

Brand selection OPENS COLLAPSED: one row per account group (GMN / JNN, from
modules/telegram/groups.py) with the thirteen-brand list behind a "Custom…"
button, because in practice a post goes to one whole family. The selection
underneath is the same set either way, so a group tick and a hand edit
compose — expand Custom after ticking GMN and you see exactly its five. With
no group configured anywhere there is nothing to collapse and the rows are
the flat list.

Callback namespace "b:" (the manual picker owns t:/y:/e:, asks own r:):
    b:go  b:edit  b:asis  b:cancel      the plan card
    b:dl                                plan card: send the original back, post nothing
    b:h:<i>                             plan card: use AI headline option i
    b:g:<i> b:custom b:groups           editor brands, collapsed (i indexes the groups)
    b:t:<i>                             editor brands, expanded (i indexes the brands)
    b:lay:<layout>  b:pk:<key>  b:done  editor design / platforms / back to the card
    b:p:<i> b:publish                   platform picker (i indexes the platforms list)
    b:noop                              disabled row (brand without a logo.png)
"""

import os
import re

from telegram import InlineKeyboardButton, InlineKeyboardMarkup

from modules.telegram import groups
from shared import vision
from modules.youtube.shorts_format import MAX_SHORT_S

# (brand-dict key, picker label) — the order platforms appear in the picker.
PLATFORMS = (("tg", "TG"), ("yt", "YT"), ("tw", "X"), ("ig", "IG"),
             ("fb", "FB"))

# A reply to an open picker used to mean exactly one thing: replace the
# headline. This prefix is how the operator hands the Instagram caption what
# they already know — the source, who the people are, what is confirmed. It is
# not published; it goes into the caption prompt as the source of truth and
# steers the web search. Optional space before the colon, any case; what
# follows keeps its own line breaks, only the prefix is stripped.
_INFO_PREFIX = re.compile(r"^\s*info\s*:[ \t]*\r?\n?", re.IGNORECASE)

# `edit: 23-26, crop bottom 10%, cut end 2` — the clip's hook, crop and cuts,
# applied before branding (shared/video_edit.py reads what follows).
_EDIT_PREFIX = re.compile(r"^\s*edit\s*:[ \t]*\r?\n?", re.IGNORECASE)


def parse_reply(text: str) -> tuple:
    """A picker reply as (field, value): "info", "edit" or "text".

    "info:" (or "edit:") with nothing after it is not a mistake — it is how
    the operator takes it back off, so it returns an empty value rather than
    falling through to the headline.
    """
    if _INFO_PREFIX.match(text or ""):
        return "info", _INFO_PREFIX.sub("", text, count=1).strip()
    if _EDIT_PREFIX.match(text or ""):
        return "edit", _EDIT_PREFIX.sub("", text, count=1).strip()
    return "text", (text or "").strip()


# The picker already carries the headline and the operator is reading it on a
# phone — what the analysis owes them here is one line, not the report. The
# full notes go into the caption prompt either way.
_SUMMARY_CHARS = 300


def footage_lines(footage: dict) -> list:
    """The 👁 line a picker shows for the media notes (shared/vision): what
    the clip SAYS — on-screen text, speech, setting. Since 2026-10-18 the
    analysis no longer narrates what happens, so neither does this line.

    Empty for an analysis that didn't happen, didn't come back, or found
    nothing it was sure of — vision is best-effort.
    """
    notes = vision.as_prompt(footage or {})
    if not notes:
        return []
    notes = notes.removeprefix("MEDIA NOTES: ")
    if len(notes) > _SUMMARY_CHARS:
        notes = notes[:_SUMMARY_CHARS].rstrip() + "…"
    return [f"👁 {notes}"]


def available_brands(brands: list) -> list:
    """Copies with has_logo added — checked once when the picker opens, so a
    logo dropped in mid-flow doesn't confuse an open keyboard."""
    return [dict(b, has_logo=os.path.isfile(b["logo"])) for b in brands]


def _publishable(render: dict, key: str, duration_s: float) -> bool:
    """Can this one render go out on this platform? A brand with no account
    configured for it can't; YouTube additionally can't take a clip past the
    Shorts cap (an upload that can't be a Short shouldn't be offered) or a
    photo card at all. Instagram and Facebook take both — a video render
    goes out as a Reel, a photo card as a feed post."""
    if not render["brand"].get(key):
        return False
    if key == "yt" and (duration_s > MAX_SHORT_S
                        or render.get("kind") == "photo"):
        return False
    return True


def platforms_for(renders: list, duration_s: float) -> list:
    """The platforms the publish picker offers: one entry per platform at
    least one rendered brand can actually publish to, carrying that platform's
    own subset of the renders. A platform no rendered brand has configured
    never appears, so every ticked row is guaranteed to publish something."""
    out = []
    for key, label in PLATFORMS:
        usable = [r for r in renders if _publishable(r, key, duration_s)]
        if usable:
            out.append({"platform": key, "label": label, "renders": usable})
    return out


def expand(platforms: list, selected: set) -> list:
    """Ticked platform indexes -> the flat (render, platform) pairs the
    publisher consumes — every selected platform crossed with the brands that
    platform is configured for. Grouped by platform, brands in render order."""
    pairs = []
    for i in sorted(selected):
        p = platforms[i]
        for r in p["renders"]:
            pairs.append({"render": r, "platform": p["platform"],
                          "label": f"{r['brand']['name']} → {p['label']}"})
    return pairs


# The four card designs (example1..4 at the repo root), in picker order:
# (design id, button label). Only offered when the post HAS the photos a design
# needs — one photo has only "solo" (every other design would render the same
# picture), two add Circles and the two-panel split, three add the three-panel
# split. Both splits are photo_card's "split"; the id only decides how many
# photos go into it (`render_args`).
CARD_LAYOUTS = (("insets", "⚪ Circles"), ("split2", "◧ Split ×2"),
                ("split3", "◫ Split ×3"), ("solo", "▭ Photo only"))
# design id -> (photos it needs, photo_card layout, extra photos it takes)
_LAYOUT_SPEC = {"solo": (1, "solo", 0), "insets": (2, "insets", 2),
                "split2": (2, "split", 1), "split3": (3, "split", 2)}


def card_layouts(n_photos: int) -> list[tuple[str, str]]:
    """The designs worth offering for a post of `n_photos` photos."""
    if n_photos <= 1:
        return [("solo", "🖼 Create post")]
    return [(lay, label) for lay, label in CARD_LAYOUTS
            if _LAYOUT_SPEC[lay][0] <= n_photos]


def render_args(layout: str, photos: list) -> tuple[str, str, list]:
    """A design id + the post's photos -> (hero, photo_card layout, insets).
    An unknown id (a stale "split" from before the two splits existed) falls
    back to the split that fits the photos."""
    if layout == "split":
        layout = "split3" if len(photos) >= 3 else "split2"
    _, pc_layout, extra = _LAYOUT_SPEC.get(layout, _LAYOUT_SPEC["solo"])
    return photos[0], pc_layout, photos[1:1 + extra]


def toggle_brand_group(brands: list, selected: set, index: int) -> set:
    """Tap on a group row -> the new selection. A group that is only PARTLY
    selected fills up first (one tap gets you the whole family, which is what
    the row claims); tapping a full one clears just its members, never a brand
    picked by hand outside it."""
    members = groups.brand_groups(brands)[index]["members"]
    return (selected - members) if members <= selected else (selected | members)


def _brand_rows(brands: list, selected: set, custom: bool) -> list:
    """The plan editor's brand rows: group rows + "Custom…", or the full
    per-brand list + "⬅ Groups" (the full list is also what you get when no
    brand declares a group, since then there is nothing to collapse)."""
    rows = []
    gs = groups.brand_groups(brands)
    if gs and not custom:
        for i, g in enumerate(gs):
            n = len(g["members"])
            rows.append([InlineKeyboardButton(
                f"{groups.mark(selected, g['members'])} {g['name']} · "
                f"{n} brand{'' if n == 1 else 's'}",
                callback_data=f"b:g:{i}")])
        rows.append([InlineKeyboardButton("⚙ Custom…", callback_data="b:custom")])
    else:
        for i, b in enumerate(brands):
            if b["has_logo"]:
                mark = "☑" if i in selected else "☐"
                rows.append([InlineKeyboardButton(
                    f"{mark} {b['name']} · {b['lang'] or 'raw'}",
                    callback_data=f"b:t:{i}")])
            else:
                rows.append([InlineKeyboardButton(
                    f"🚫 {b['name']} (no logo.png)", callback_data="b:noop")])
        if gs:
            rows.append([InlineKeyboardButton("⬅ Groups",
                                              callback_data="b:groups")])
    return rows


def platform_keyboard(platforms: list, selected: set) -> InlineKeyboardMarkup:
    """One row per platform. The brand count is on the button because it's the
    only thing the row hides — YT may cover fewer brands than TG. The plan card
    pre-ticks the rows it promised, so the publish button names them: with the
    usual plan the whole step is that one tap."""
    rows = []
    for i, p in enumerate(platforms):
        mark = "☑" if i in selected else "☐"
        n = len(p["renders"])
        rows.append([InlineKeyboardButton(
            f"{mark} {p['label']} · {n} brand{'' if n == 1 else 's'}",
            callback_data=f"b:p:{i}")])
    ticked = [p["label"] for i, p in enumerate(platforms) if i in selected]
    rows.append([
        InlineKeyboardButton(("🚀 Publish → " + " · ".join(ticked)) if ticked
                             else "▶ Publish", callback_data="b:publish"),
        InlineKeyboardButton("✕ Cancel", callback_data="b:cancel"),
    ])
    # Same platforms, later: see modules/telegram/schedule.py.
    # 🇺🇸 = the next minute in a US window in one tap (schedule.next_us_slot).
    rows.append([InlineKeyboardButton("🇺🇸 US time slot", callback_data="b:us"),
                 InlineKeyboardButton("🕒 Schedule", callback_data="b:sched")])
    return InlineKeyboardMarkup(rows)


def countdown_keyboard() -> InlineKeyboardMarkup:
    """The only button while a publish counts down: stop all of it."""
    return InlineKeyboardMarkup([[
        InlineKeyboardButton("✕ Cancel", callback_data="b:cancel")]])


# --------------------------------------------------------------------------- #
# The plan card                                                              #
# --------------------------------------------------------------------------- #
#
# A branded post used to be a wizard — gate, brand picker, render, platform
# picker — and every feature added a step. The plan card fills every answer
# in up front (the house default below) and asks for one approval: 🕒 Schedule
# asks WHEN (`when_keyboard`), then renders and publishes the plan's platforms
# at that time with no further tap — Now through the usual 60 s countdown, a
# later time as a scheduled post (✕ Cancel schedule until it fires). 🎬 Just
# render keeps the old path: render, then the publish picker. ✏️ Change opens one editor holding all the choices at once, for this
# post only. A new option becomes a line on the card with a default, not
# another screen.
#
# Callback verbs (all under "b:"):
#     b:when  b:edit  b:asis  b:cancel    the card (b:when is 🕒 Schedule)
#     b:w:<now|us|go|+secs>  b:wback      the time picker (b:go = lite Render)
#     b:g:<i> b:custom b:groups b:t:<i>   editor — brands (as in the picker)
#     b:lay:<layout>  b:pk:<key>  b:done  editor — design, platforms, back

# What every card opens with — the same plan every time, so the operator never
# has to check what a card inherited from the post before. JNN is the family
# most posts go to; Telegram is left off on purpose. A platform only shows up
# when a selected brand has an account on it. YouTube is left off too: it is
# still OFFERED (the operator ticks it in the editor or the publish picker),
# but never pre-ticked — an upload there has to be a deliberate choice, after
# three accounts were lost to strikes (2026-08). YT_UPLOADS_ENABLED (which
# gates the as-is picker's YT_DESTINATIONS) doesn't apply to this human pick.
# JNN 1 (frontiva24 / wswire / eur24news, the most promising) since
# 2026-11-26: the old default, all of JNN, put one clip on eight identical
# accounts and Instagram buried the copies. The first group that exists wins,
# so a VPS whose credentials still say plain "JNN" keeps opening on JNN.
HOUSE_DEFAULT_GROUPS = ("JNN 1", "JNN")


def parse_default_groups(text: str) -> tuple:
    """PLAN_DEFAULT_GROUPS ("Left", or "JNN 1,JNN") -> the groups a fresh plan
    card tries in order. Blank = the Right Wing house default. Each side's bot
    sets its own in its side env file (shared/sides.py)."""
    groups_ = tuple(g.strip() for g in (text or "").split(",") if g.strip())
    return groups_ or HOUSE_DEFAULT_GROUPS


DEFAULT_GROUPS = parse_default_groups(os.environ.get("PLAN_DEFAULT_GROUPS", ""))
DEFAULT_PLATFORMS = ("tw", "ig", "fb")
# One video on more numbered-group accounts than this gets the ⚠️ line.
MAX_SAME_VIDEO = 3

# Platform names on the card, where there is room to spell them out.
PLATFORM_NAMES = {"tg": "Telegram", "yt": "YouTube", "tw": "X",
                  "ig": "Instagram", "fb": "Facebook"}


def plan_platform_keys(brands: list, selected: set, kind: str) -> list:
    """The platforms the selected brands could publish to, in picker order.
    Mirrors `_publishable` as far as it can before anything is rendered: a
    photo card never goes to YouTube. The Shorts length cap is only known
    after the probe — `platforms_for` still applies it after the render."""
    keys = []
    for key, _ in PLATFORMS:
        if key == "yt" and kind == "photo":
            continue
        if any(brands[i].get(key) for i in selected):
            keys.append(key)
    return keys


def default_plan(brands: list, kind: str, n_photos: int) -> dict:
    """The plan a fresh card opens with: the first of DEFAULT_GROUPS that has
    brands (every usable brand when none does, so the card is never empty),
    the first design this many photos allow, and the DEFAULT_PLATFORMS those
    brands can actually publish to.

    Returns {"sel_brands": {index}, "layout": str | None, "platforms": {key}}.
    """
    usable = {i for i, b in enumerate(brands) if b.get("has_logo", True)}
    sel = set()
    for name in DEFAULT_GROUPS:
        sel = {i for i in usable if groups.group_of(brands[i]) == name}
        if sel:
            break
    sel = sel or set(usable)
    layout = card_layouts(n_photos)[0][0] if kind == "photo" else None
    avail = plan_platform_keys(brands, sel, kind)
    return {"sel_brands": sel, "layout": layout,
            "platforms": set(DEFAULT_PLATFORMS) & set(avail)}


def brands_summary(brands: list, selected: set) -> str:
    """The Brands line: whole groups by name ("GMN + JNN (13)"), a short hand
    pick by its brands, anything else by count — never a thirteen-name list."""
    if not selected:
        return "none"
    whole = [g for g in groups.brand_groups(brands) if g["members"] <= selected]
    covered = set().union(*(g["members"] for g in whole)) if whole else set()
    if whole and covered == selected:
        return " + ".join(g["name"] for g in whole) + f" ({len(selected)})"
    names = [brands[i]["name"] for i in sorted(selected)]
    if len(names) <= 3:
        return ", ".join(names)
    return f"{len(names)} brands"


def layout_label(layout: str) -> str:
    return dict(CARD_LAYOUTS).get(layout, layout)


def plan_lines(brands: list, selected: set, platforms: list,
               layout=None, n_photos: int = 0) -> list:
    """The plan block of the card. `platforms` is what will actually be
    offered (the plan's keys that the selected brands still have)."""
    lines = [f"Brands: {brands_summary(brands, selected)}"]
    if layout and n_photos > 1:  # one photo has one design — nothing to say
        lines.append(f"Design: {layout_label(layout)}")
    lines.append("Platforms: " + (" · ".join(PLATFORM_NAMES[k] for k in platforms)
                                  or "none"))
    # More than one numbered group's worth (JNN 1/2/3) on one clip: allowed,
    # for the odd huge story, but said out loud. GMN isn't counted.
    n = sum(1 for i in selected
            if groups.tier_number(groups.group_of(brands[i])) is not None)
    if n > MAX_SAME_VIDEO:
        lines.append(f"⚠️ same video on {n} accounts — Instagram hides copies")
    return lines


def _design_row(layouts: list, layout) -> list:
    return [InlineKeyboardButton(("● " if lay == layout else "") + label,
                                 callback_data=f"b:lay:{lay}")
            for lay, label in layouts]


# Sends the edited clip alone (no branding) — on the plan card and on a
# bundle video's line, only while the post has an `edit:`.
PREVIEW_EDIT_BUTTON = InlineKeyboardButton("▶ Preview edit", callback_data="b:pv")


# 🕒 Schedule on the plan card: when the post goes out. The delays are sent
# as "+<seconds>" and turned into a time on the TAP (news_bot), so +1h means
# an hour from when it was tapped, not from when the render finishes.
WHEN_DELAYS = (("+1h", 3600), ("+3h", 3 * 3600), ("+6h", 6 * 3600))


def when_keyboard() -> InlineKeyboardMarkup:
    """The plan card's time picker: Now / +1h / +3h / +6h / 🇺🇸 US time slot.
    Any of them renders and then publishes with no further tap; 🎬 Just
    render stops at the publish picker like before."""
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("▶ Now", callback_data="b:w:now")]
        + [InlineKeyboardButton(label, callback_data=f"b:w:+{secs}")
           for label, secs in WHEN_DELAYS],
        [InlineKeyboardButton("🇺🇸 US time slot", callback_data="b:w:us")],
        [InlineKeyboardButton("🎬 Just render", callback_data="b:w:go"),
         InlineKeyboardButton("⬅ Back", callback_data="b:wback")],
    ])


def plan_keyboard(layouts: list = (), layout=None, n_headlines: int = 0,
                  chosen=None, bundle: bool = False,
                  preview: bool = False) -> InlineKeyboardMarkup:
    """Schedule / Change / Download / Post as-is / Cancel, with the design row
    right on the card when a photo post has more than one design to choose
    from, and a 1-N row when AI headline options are on offer (`chosen` is
    the one currently set, marked ●). `preview`: the post has an `edit:`, so
    ▶ Preview edit is offered under Schedule."""
    rows = [[InlineKeyboardButton("🕒 Schedule", callback_data="b:when"),
             InlineKeyboardButton("✏️ Change", callback_data="b:edit")]]
    if len(layouts) > 1:
        rows.insert(0, _design_row(layouts, layout))
    if n_headlines:
        rows.insert(0, [InlineKeyboardButton(
            f"{'● ' if i == chosen else ''}{i + 1}", callback_data=f"b:h:{i}")
            for i in range(n_headlines)])
    if preview:
        rows.append([PREVIEW_EDIT_BUTTON])
    if bundle:
        # Starts a bundle with this video (or joins the one just opened).
        rows.append([InlineKeyboardButton("📦 Bundle", callback_data="b:bundle")])
    rows.append([InlineKeyboardButton("⬇ Download", callback_data="b:dl")])
    rows.append([InlineKeyboardButton("📤 Post as-is", callback_data="b:asis"),
                 InlineKeyboardButton("✕ Cancel", callback_data="b:cancel")])
    return InlineKeyboardMarkup(rows)


def plan_edit_keyboard(brands: list, selected: set, custom: bool,
                       layouts: list, layout, available: list,
                       platforms: set) -> InlineKeyboardMarkup:
    """Every choice on one screen: the brand rows, a design row (only when
    there is more than one design to choose), a platform row, then back to the
    card. `layouts` is card_layouts(n) for a photo post, [] for a video."""
    rows = _brand_rows(brands, selected, custom)
    if len(layouts) > 1:
        rows.append(_design_row(layouts, layout))
    if available:
        rows.append([InlineKeyboardButton(
            f"{'☑' if k in platforms else '☐'} {dict(PLATFORMS)[k]}",
            callback_data=f"b:pk:{k}") for k in available])
    rows.append([InlineKeyboardButton("✅ Done", callback_data="b:done")])
    return InlineKeyboardMarkup(rows)
