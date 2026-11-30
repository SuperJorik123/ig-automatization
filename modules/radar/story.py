"""📰 Story checks — "is this a NEWS STORY an American would want explained on a
carousel?" (docs/RADAR_PLAN.md §11, owner 2026-11-30). The video label asks
whether a CLIP is a reel; this asks whether the STORY is worth slides.

Two stages, so every post isn't a deep AI call:

  1. `triage(entries)` — ONE cheap call with the titles of every new or grown
     incident. LENIENT on purpose: a title is exactly where "dull-sounding but
     important" gets lost ("Senate passes H.R. 1234"), so anything about laws,
     courts, government, money, geopolitics or celebrities is kept when in
     doubt. Returns which ids to look at properly, and each one's topic.
  2. `check(blocks, images, online)` — the whole incident (every source's
     text + a few photos). Writes `why_it_matters` FIRST — what it means for
     an ordinary American — and scores from that, never from how loud the
     headline is. Politics / law / economy stories get web search (`online`):
     the post says what passed, not what it does.

`passes(label, first_age_s)` is the gate: a story, rated STORY_MIN+, first
seen within STORY_FRESH_H — or rated STORY_EXCEPTIONAL+ and up to
STORY_MAX_AGE_H old.

The AI calls never raise: no key, a failed call or a bad reply -> None.
"""
import base64
import json
import logging
import re

from modules.radar import settings as S

log = logging.getLogger(__name__)

TOPICS = ["politics", "law", "economy", "celebrity", "world", "war", "crime",
          "science", "tech", "health", "disaster", "sports", "bizarre", "other"]

_LENS = """THE AUDIENCE: ordinary Americans scrolling Instagram. Judge every story by WHAT IT MEANS FOR THEM,
never by how loud or dull its headline sounds.

- HIGH: anything that touches Americans' money, jobs, prices, taxes, rights, safety, health; US politics and
  government decisions; the US involved abroad; big world moves Americans will notice (wars that could pull the
  US in, China/Russia, oil, markets); science and tech breakthroughs; bizarre "you won't believe this" stories.
- HIDDEN IMPACT: a dull-sounding law, ruling, executive order or agency decision can be HUGE. "Trump signs
  H.R. 1234" means nothing until you see it ends overtime pay for 20 million workers. Look for that meaning.
- CELEBRITIES count by FAN interest, not importance: one celebrity accusing another, feuds, beefs, call-outs,
  breakups, scandals, a star's arrest or lawsuit — unimportant in the news sense, but big for their fans.
- LOW: another country's domestic politics with no effect on the US or the world (Albania elects a new prime
  minister), routine war updates (another night of strikes, "forces claim"), local news abroad, loud stories
  with no consequence, ads, promotions, opinion with no new fact.
- Foreign politics counts only through its effect (a NATO member's new leader quitting NATO: high)."""

TRIAGE_PROMPT = """You screen news for a US Instagram news account that makes carousel posts (several slides
explaining one story). Below are many short story titles, one per line, as `id | sources | text`.

""" + _LENS + """

This is a FIRST SCREEN, but a real one: a deep check costs money, so keep only titles that could be a
story people would TALK ABOUT today — usually a small minority of the list (often 5-15 %%).
KEEP when in doubt: laws, bills, court rulings, executive orders, agency or government decisions,
anything that moves prices / jobs / taxes / markets, geopolitics that touches the US — a dull title can
hide a huge story. KEEP celebrity stories with CONFLICT or SCANDAL: accusations, feuds, beefs, lawsuits,
arrests, breakups, call-outs.
DROP: soft features and lifestyle (shopping, sales, deals, recipes, how-to, wellness tips), interviews and
"reflects on" / "opens up about" pieces, anniversaries and retrospectives, TV show recaps, reviews,
routine celebrity life (pregnancies, outfits, vacations) without conflict, sports results, foreign
domestic politics with no effect on the US, routine war updates, ads, local trivia, spam, posts that say
nothing.

Answer ONLY with JSON: {"keep": [{"id": <id>, "topic": one of %s}, ...]}""" % json.dumps(TOPICS)

CHECK_PROMPT = """You decide whether a news story is worth a CAROUSEL post (several slides explaining one
story with a catchy headline) on a US Instagram news account. Below: every source's post about ONE story,
and maybe some of its photos. It must be LATEST news or extremely interesting.

""" + _LENS + """

Calibration ("story_worthy" — how much an American wants this explained TODAY):
 90-100  everyone will talk about it: a law/ruling that changes millions of American lives, a US mass
         event, a war step involving the US, a market crash, a huge celebrity scandal or feud
 75-89   strong story for a big audience: a big policy move with clear effects, a major world event
         Americans notice, a celebrity accusing another of something, a stunning discovery, a bizarre story
 50-74   real news but narrow or with little consequence for Americans
 0-49    foreign domestic politics with no US/world effect, routine war updates, trivia, ads, no new fact

Answer ONLY with JSON, keys IN THIS ORDER — work out what it means BEFORE you score it:
{"why_it_matters": "one sentence: the real consequence for ordinary Americans (or for fans, for a
                    celebrity story) — '' if there is none",
 "story": true/false,      // a real news story with enough substance for several slides
 "topic": one of %s,
 "us": true/false,         // happened in / directly concerns the United States
 "title": "max 100 chars, plain English, what happened",
 "facts": [{"fact": "one short fact", "source": "the source name exactly as given"}],   // 2-5, from the posts
 "story_worthy": 0-100
}
Never invent facts: every fact must come from the posts (or, if you searched, from what you found — then
name the site as its source).""" % json.dumps(TOPICS)


def _client():
    from openai import OpenAI
    return OpenAI(base_url="https://openrouter.ai/api/v1", api_key=S.OPENROUTER_API_KEY,
                  timeout=120)


def _json(reply: str):
    m = re.search(r"\{.*\}", reply or "", re.S)
    if not m:
        return None
    try:
        data = json.loads(m.group(0))
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def _one_line(s, n: int) -> str:
    return " ".join(str(s or "").split())[:n]


# --- 1. triage ------------------------------------------------------------------
def triage_lines(entries) -> str:
    """entries: [(id, n_sources, text)]."""
    return "\n".join(f"{i} | {n} | {_one_line(t, 220)}" for i, n, t in entries)


def parse_triage(reply: str, ids) -> dict | None:
    """{id: topic} of the kept ids (unknown ids ignored); None = unreadable."""
    data = _json(reply)
    if data is None or not isinstance(data.get("keep"), list):
        return None
    wanted, out = {int(i) for i in ids}, {}
    for k in data["keep"]:
        try:
            kid = int(k["id"] if isinstance(k, dict) else k)
        except (KeyError, TypeError, ValueError):
            continue
        if kid not in wanted:
            continue
        topic = str((k.get("topic") if isinstance(k, dict) else "") or "other").lower()
        out[kid] = topic if topic in TOPICS else "other"
    return out


def triage(entries) -> dict | None:
    """Blocking. {incident id: topic} worth a deep check, or None (failed)."""
    if not S.OPENROUTER_API_KEY:
        return None
    if not entries:
        return {}
    try:
        resp = _client().chat.completions.create(
            model=S.STORY_TRIAGE_MODEL, max_tokens=4000,
            messages=[{"role": "system", "content": TRIAGE_PROMPT},
                      {"role": "user", "content": triage_lines(entries)}])
        return parse_triage(resp.choices[0].message.content, [e[0] for e in entries])
    except Exception as exc:
        log.warning("story triage failed: %s", exc)
        return None


# --- 2. deep check ------------------------------------------------------------------
def parse_check(reply: str) -> dict | None:
    data = _json(reply)
    if data is None:
        return None
    try:
        worth = max(0, min(100, int(data.get("story_worthy", 0))))
    except (TypeError, ValueError):
        worth = 0
    facts = []
    for f in data.get("facts") or []:
        if isinstance(f, dict) and f.get("fact"):
            facts.append({"fact": _one_line(f["fact"], 200),
                          "source": _one_line(f.get("source"), 60)})
        elif isinstance(f, str) and f.strip():
            facts.append({"fact": _one_line(f, 200), "source": ""})
    topic = str(data.get("topic") or "other").lower()
    return {
        "why_it_matters": _one_line(data.get("why_it_matters"), 300),
        "story": bool(data.get("story")),
        "topic": topic if topic in TOPICS else "other",
        "us": bool(data.get("us")),
        "title": _one_line(data.get("title"), 140),
        "facts": facts[:5],
        "story_worthy": worth,
    }


def _image_part(img):
    if isinstance(img, (bytes, bytearray)):
        url = "data:image/jpeg;base64," + base64.b64encode(img).decode()
    elif isinstance(img, str) and img.startswith("https://"):
        url = img
    else:
        return None
    return {"type": "image_url", "image_url": {"url": url}}


def check(blocks, images=(), online: bool = False) -> dict | None:
    """Blocking. blocks: [(source name, text)] — one per post of the incident."""
    if not S.OPENROUTER_API_KEY:
        return None
    body = "\n\n".join(f"SOURCE: {name}\n{(text or '')[:900]}" for name, text in blocks[:15])
    content = [{"type": "text", "text": body}]
    content += [p for p in (_image_part(i) for i in images) if p]
    model = S.STORY_MODEL + (":online" if online and not S.STORY_MODEL.endswith(":online") else "")
    try:
        resp = _client().chat.completions.create(
            model=model, max_tokens=2000,
            messages=[{"role": "system", "content": CHECK_PROMPT},
                      {"role": "user", "content": content}])
        out = parse_check(resp.choices[0].message.content)
    except Exception as exc:
        log.warning("story check failed: %s", exc)
        return None
    if out is not None:
        out["online"] = bool(online)
    return out


# --- the gate ---------------------------------------------------------------------
def passes(label: dict | None, first_age_s: float) -> bool:
    if not label or not label.get("story"):
        return False
    worth = label.get("story_worthy", 0)
    if worth < S.STORY_MIN:
        return False
    if first_age_s <= S.STORY_FRESH_H * 3600:
        return True
    return worth >= S.STORY_EXCEPTIONAL and first_age_s <= S.STORY_MAX_AGE_H * 3600
