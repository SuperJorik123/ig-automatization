"""Radar settings — its OWN env file, with `.env.shared` underneath.

The radar is a separate process with its own bot token, group and Telegram
listening account. It deliberately does not import `shared.config`: that module
loads every brand's credentials into the environment, and the radar has no
business holding a single posting token. `ENV_FILE` (default `.env.radar`)
names its file (see `deploy/radar.env.example`); `.env.shared`
(`SHARED_ENV_FILE`) is loaded under it for the keys every process shares —
the OpenRouter key — and holds no posting token by construction: a side-only
key in it refuses startup (shared/sides.py), as it does for the bots.
"""
import os

from dotenv import load_dotenv

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
ENV_FILE = os.environ.get("ENV_FILE", "").strip() or ".env.radar"
if not os.path.isabs(ENV_FILE):
    ENV_FILE = os.path.join(ROOT_DIR, ENV_FILE)
load_dotenv(ENV_FILE)

SHARED_ENV_FILE = (os.environ.get("SHARED_ENV_FILE", "").strip()
                   or ".env.shared")
if not os.path.isabs(SHARED_ENV_FILE):
    SHARED_ENV_FILE = os.path.join(ROOT_DIR, SHARED_ENV_FILE)
if os.path.isfile(SHARED_ENV_FILE) and SHARED_ENV_FILE != ENV_FILE:
    from dotenv import dotenv_values
    from shared import sides as _sides
    _bad = _sides.shared_violations(dotenv_values(SHARED_ENV_FILE))
    if _bad:
        raise SystemExit(f"{SHARED_ENV_FILE} holds one side's settings — move "
                         f"them out: {', '.join(_bad)}")
    load_dotenv(SHARED_ENV_FILE)


def _str(name: str, default: str = "") -> str:
    return os.environ.get(name, "").strip() or default


def _int(name: str, default: int) -> int:
    try:
        return int(_str(name) or default)
    except ValueError:
        return default


def _list(name: str, default: str) -> list:
    return [s.strip() for s in _str(name, default).split(",") if s.strip()]


HERE = os.path.dirname(os.path.abspath(__file__))

# --- Telegram: the alert bot + the group it writes to ----------------------
BOT_TOKEN = _str("RADAR_BOT_TOKEN")
CHAT_ID = _int("RADAR_CHAT_ID", 0)  # a SUPERgroup (-100…) — see docs/RADAR_PLAN.md

# The NEWS BOT's control group (its TELEGRAM_CHAT_ID). 📤 Send to bot has the
# listening account post there — it must be a member. Unset = button refuses.
NEWS_BOT_CHAT_ID = _int("RADAR_NEWS_BOT_CHAT_ID", 0)

# --- Telegram: the LISTENING user account (a spare one, not the bots') ------
API_ID = _str("RADAR_API_ID") or _str("TELEGRAM_API_ID")
API_HASH = _str("RADAR_API_HASH") or _str("TELEGRAM_API_HASH")
DATA_DIR = _str("RADAR_DATA_DIR", os.path.join(HERE, "data"))
SESSION = os.path.join(DATA_DIR, "listener")
DB_PATH = os.path.join(DATA_DIR, "radar.db")
CHANNELS_FILE = _str("RADAR_CHANNELS_FILE", os.path.join(HERE, "channels.json"))
CALENDAR_FILE = _str("RADAR_CALENDAR_FILE", os.path.join(HERE, "calendar.json"))

# --- AI labelling of VIDEOS (OpenRouter) -----------------------------------
OPENROUTER_API_KEY = _str("OPENROUTER_API_KEY")
LABEL_MODEL = _str("RADAR_LABEL_MODEL", "google/gemini-3.5-flash-lite")
AI_MAX_PER_DAY = _int("RADAR_AI_MAX_PER_DAY", 400)  # 0 = no AI, rules only

# --- Alerting ---------------------------------------------------------------
# Alerts go out the moment an incident crosses the bar — any hour (owner,
# 2026-11-19). MAX_PER_HOUR is only a runaway guard; 0 = no cap.
ALERT_MIN_SCORE = _int("RADAR_ALERT_MIN_SCORE", 60)
# THE gate (owner, 2026-11-23): a video alerts only when the AI calls it a
# real event AND rates it at least AI_MIN — AI_MIN_US for one in the US. The
# bonuses in score.py only rank what passes; on 4 days of live alerts the old
# "score >= 60" let 325 through (124 the AI itself said weren't events), this
# lets 77. No AI verdict (budget, outage) = no alert.
AI_MIN = _int("RADAR_AI_MIN", 75)
AI_MIN_US = _int("RADAR_AI_MIN_US", 60)
MAX_PER_HOUR = _int("RADAR_MAX_PER_HOUR", 0)
# Categories never alerted (labels from label.CATEGORIES), e.g. "war,politics".
BLOCK_CATEGORIES = set(_list("RADAR_BLOCK_CATEGORIES", ""))
US_BONUS = _int("RADAR_US_BONUS", 10)
# Videos up to this size are copied into the group when a channel forbids
# forwarding; bigger ones are linked.
MAX_COPY_MB = _int("RADAR_MAX_COPY_MB", 50)

# --- Clustering ---------------------------------------------------------------
# A story keeps one alert (edited as it grows) for this long after its last
# post — 3 h split the Poland missile / Benghazi / Sinaloa stories in 10+.
CLUSTER_WINDOW_H = _int("RADAR_CLUSTER_WINDOW_H", 12)

# --- 📰 Story alerts (story.py; docs/RADAR_PLAN.md §11, owner 2026-11-30) ----
# on = alert in the group, log = check and log what WOULD alert (dry run),
# off = no story checking at all.
STORIES = _str("RADAR_STORIES", "on").lower()
STORY_TRIAGE_S = _int("RADAR_STORY_TRIAGE_S", 600)       # how often stories are looked at
STORY_TRIAGE_MAX = _int("RADAR_STORY_TRIAGE_MAX", 50)    # incident titles per triage call
STORY_TRIAGE_MODEL = _str("RADAR_STORY_TRIAGE_MODEL", "google/gemini-3.5-flash-lite")
STORY_MODEL = _str("RADAR_STORY_MODEL", "google/gemini-3.5-flash-lite")
# Topics whose deep check searches the web (the post says WHAT passed, not
# what it means for people). The model gets ":online" on OpenRouter.
STORY_SEARCH_TOPICS = set(_list("RADAR_STORY_SEARCH_TOPICS", "politics,law,economy"))
STORY_MIN = _int("RADAR_STORY_MIN", 80)                  # story_worthy to alert
STORY_FRESH_H = float(_str("RADAR_STORY_FRESH_H", "3"))  # "latest": first seen this recently
STORY_EXCEPTIONAL = _int("RADAR_STORY_EXCEPTIONAL", 90)  # this good may be older…
STORY_MAX_AGE_H = float(_str("RADAR_STORY_MAX_AGE_H", "48"))  # …up to this old
STORY_RECHECK_M = _int("RADAR_STORY_RECHECK_M", 30)      # a growing story re-checked at most this often
STORY_AI_MAX_PER_DAY = _int("RADAR_STORY_AI_MAX_PER_DAY", 200)  # deep checks (triage not counted)
STORY_CHECK_PHOTOS = _int("RADAR_STORY_CHECK_PHOTOS", 3)  # photos the deep check looks at
STORY_MAX_PHOTOS = _int("RADAR_STORY_MAX_PHOTOS", 10)    # photos brought into the group per alert

# --- News websites (sources/news.py) — RSS, no account ------------------------
NEWS_SITES_FILE = _str("RADAR_NEWS_SITES_FILE", os.path.join(HERE, "news_sites.json"))
NEWS_POLL_S = _int("RADAR_NEWS_POLL_S", 600)
NEWS_MAX_AGE_H = _int("RADAR_NEWS_MAX_AGE_H", 6)

# --- Reddit -----------------------------------------------------------------
REDDIT_SUBS = _list("RADAR_REDDIT_SUBS", ",".join([
    "PublicFreakout", "ActualPublicFreakouts", "CrazyFuckingVideos",
    "Damnthatsinteresting", "nextfuckinglevel", "WeatherGifs", "IdiotsInCars",
    "iamatotalpieceofshit", "instant_regret", "TikTokCringe", "Whatcouldgowrong",
    "CatastrophicFailure", "PoliceChases",
]))   # news / worldnews dropped 2026-11-23: article links, almost never a video
# SPARE Reddit accounts' sessions (Netscape cookies.txt) for live upvotes —
# never the news bot's credentials/reddit_cookies.txt. This file plus every
# reddit_cookies*.txt beside it (reddit_cookies_2.txt, …) is one account each;
# requests take turns across them. No file = Reddit off.
REDDIT_COOKIES_FILE = _str("RADAR_REDDIT_COOKIES_FILE",
                           os.path.join(DATA_DIR, "reddit_cookies.txt"))
if not os.path.isabs(REDDIT_COOKIES_FILE):
    REDDIT_COOKIES_FILE = os.path.join(ROOT_DIR, REDDIT_COOKIES_FILE)
# One Arctic Shift request per sub + one Reddit request per poll.
REDDIT_POLL_S = _int("RADAR_REDDIT_POLL_S", 600)
REDDIT_MAX_AGE_H = _int("RADAR_REDDIT_MAX_AGE_H", 4)
# Live upvote reads per post: at most CHECKS_MAX, RECHECK_M apart (owner,
# 2026-11-23: 3 checks, 30 min — ~400 Reddit requests a day, 24/7).
REDDIT_CHECKS_MAX = _int("RADAR_REDDIT_CHECKS_MAX", 3)
REDDIT_RECHECK_M = _int("RADAR_REDDIT_RECHECK_M", 30)
REDDIT_MIN_UPS = _int("RADAR_REDDIT_MIN_UPS", 50)

# --- X (Twitter) — sources/x.py ----------------------------------------------
# Who is watched (x_accounts.json) and which SPARE accounts read when
# (x_shifts.json; account N = DATA_DIR/x_cookies_N.txt). No shift with a
# cookie file = X off.
X_ACCOUNTS_FILE = _str("RADAR_X_ACCOUNTS_FILE", os.path.join(HERE, "x_accounts.json"))
X_SHIFTS_FILE = _str("RADAR_X_SHIFTS_FILE", os.path.join(HERE, "x_shifts.json"))
X_MEAN_GAP_M = float(_str("RADAR_X_MEAN_GAP_M", "12"))   # per account (owner, 2026-11-27)
X_MAX_AGE_H = _int("RADAR_X_MAX_AGE_H", 3)
X_BURST_NEW = _int("RADAR_X_BURST_NEW", 3)     # new videos in one look = something's up
X_STALE_H = _int("RADAR_X_STALE_H", 24)        # video uploaded this long before the tweet = old clip
# x.com's persisted id for its search query; X's web app changes it now and
# then — the group is told when it stops working.
X_SEARCH_ID = _str("RADAR_X_SEARCH_ID", "Za9-aiSxqqLDXUNFg6XuGA")

# --- Hazard feeds -----------------------------------------------------------
HAZARD_POLL_S = _int("RADAR_HAZARD_POLL_S", 300)
QUAKE_MIN_WORLD = float(_str("RADAR_QUAKE_MIN_WORLD", "6.0"))
QUAKE_MIN_US = float(_str("RADAR_QUAKE_MIN_US", "4.8"))
QUAKE_FLOOR_US = float(_str("RADAR_QUAKE_FLOOR_US", "4.0"))   # never below, felt or not
QUAKE_DEDUPE_H = _int("RADAR_QUAKE_DEDUPE_H", 3)   # one alert per quake area

# --- Evening briefing -------------------------------------------------------
TZ = _str("RADAR_TZ", "Europe/Chisinau")
BRIEFING_AT = _str("RADAR_BRIEFING_AT", "21:00")  # "" = off

# Contact string in the User-Agent the NWS and Reddit ask for — generic on
# purpose (no owner name or e-mail goes to outside services).
USER_AGENT = _str("RADAR_USER_AGENT", "news-radar/1.0")
