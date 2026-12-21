# Left Wing bot Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Run a second full news bot (Left Wing, brand ProBreakingNews) from the same checkout, kept strictly apart from Right Wing.

**Architecture:** Each side has its own env file (`.env.right` / `.env.left`) layered over one `.env.shared`. Each side also has its own credentials directory. A pure `shared/sides.py` module holds the env split and the cross-side guards, and `news_bot.py` refuses to start when a guard fails.

**Tech Stack:** Python 3, python-dotenv, python-telegram-bot, pytest, systemd.

**Spec:** `docs/superpowers/specs/2026-12-21-left-wing-bot-design.md`

## Global Constraints

- Right Wing behaviour is unchanged when `SIDES` is unset: today's `.env`-only setup keeps working.
- The side file wins over `.env.shared` (`load_dotenv(side)` first, then `load_dotenv(shared)` with no override).
- A side-only key in `.env.shared` → `SystemExit` naming the keys.
- Render knobs that start with `BRAND_` are NOT brand lines: `BRAND_RENDER_BATCH`, `BRAND_PRESET`, `BRAND_CRF`, `BRAND_SHARPEN`.
- Never run the collector, dispatcher, radar or YouTube uploader. Never deploy to the VPS without the owner's OK.
- Use `py`, never `python`.

## Review Focus

1. A leftover `BRANDS=` / `BRAND_X_TG` line in `.env.left` naming a right brand → must refuse (test in Task 2).
2. The same IG user id / FB page / YT channel under two different brand names on the two sides → must refuse (Task 2).
3. `.env.shared` contains `TELEGRAM_CHAT_ID` → must refuse, not silently give both bots one group (Task 1).
4. `TG_DATA_DIR` unset on both sides resolves to the same default `modules/telegram/data` → must count as shared (Task 2).
5. The Instagram token refresh in the left process writes into `credentials/brands_left/`, never `credentials/brands/` (Task 1).

---

### Task 1: Layered env files + per-process credentials dir

**Files:**
- Create: `shared/sides.py` (pure: key classification, split, SIDES parsing, guards; CLI `--split`)
- Modify: `shared/config.py:46-73` (env loading, `CREDENTIALS_DIR`, `SIDES`, `BOT_SIDE`, `BOT_TAG`)
- Modify: `shared/credentials.py` (`default_dir()` replaces fixed `ACCOUNTS_DIR` at every call site)
- Test: `tests/test_sides.py`, `tests/test_credentials.py`

**Interfaces — Produces:**
- `sides.RENDER_KNOBS: frozenset[str]`, `sides.SIDE_KEYS: frozenset[str]`
- `sides.is_side_key(key: str) -> bool`: True for `SIDE_KEYS`, or a `TWITTER_` / `IG_GRAPH_` prefix, or a `BRAND_` prefix not in `RENDER_KNOBS`.
- `sides.split_env(values: dict) -> tuple[dict, dict]`: (shared, side).
- `sides.shared_violations(values: dict) -> list[str]`: sorted side keys found.
- `sides.parse_sides(text: str) -> dict[str, tuple[str, str]]`: `name -> (env_file, creds_dir)`; raises `ValueError` on a malformed entry.
- `credentials.default_dir() -> str`: `CREDENTIALS_DIR` env (relative → repo root), else `credentials/brands`.
- `config.CREDENTIALS_DIR`, `config.SHARED_ENV_FILE`, `config.SIDES` (parsed dict), `config.BOT_SIDE`, `config.BOT_TAG`

`SIDE_KEYS` = BRANDS, IG_GRAPH_ACCOUNTS, TG_DESTINATIONS, YT_DESTINATIONS, TW_DESTINATIONS, NEWS_BOT_TOKEN, TELEGRAM_CHAT_ID, TG_DATA_DIR, CREDENTIALS_DIR, BUNDLE_ACCOUNTS, PLAN_DEFAULT_GROUPS, BOT_TAG, BOT_SIDE, BOT_MODE, HEALTHCHECK_URL_NEWSBOT.

- [ ] Step 1: tests:
  - `test_is_side_key`: `BRAND_WSWIRE_TG`, `TWITTER_X_ACCESS_TOKEN`, `IG_GRAPH_A_USER_ID`, `TELEGRAM_CHAT_ID` are True; `BRAND_RENDER_BATCH`, `OPENROUTER_API_KEY`, `APIFY_TOKEN` are False.
  - `test_split_env`.
  - `test_shared_violations` returns `["TELEGRAM_CHAT_ID"]`.
  - `test_parse_sides` on `"right=.env.right:credentials/brands,left=.env.left:credentials/brands_left"`; garbage raises ValueError.
  - `test_default_dir_follows_env` (monkeypatch `CREDENTIALS_DIR=credentials/brands_left`).
  - `test_update_token_uses_default_dir`: a tmp dir via env; the file in it is rewritten.
- [ ] Step 2: `py -m pytest tests/test_sides.py tests/test_credentials.py -q` → FAIL.
- [ ] Step 3: implement. Config order: load `ENV_FILE`, then `SHARED_ENV_FILE` if it exists. Then check `shared_violations(dotenv_values(SHARED_ENV_FILE))` → SystemExit. Then `credentials.apply(CREDENTIALS_DIR)`.
- [ ] Step 4: whole suite `py -m pytest tests -q` → same pass count as before.
- [ ] Step 5: commit `feat(config): layered .env.shared + side env file, CREDENTIALS_DIR`.

### Task 2: Cross-side guards in the news bot

**Files:** Modify `shared/sides.py`, `modules/telegram/news_bot.py:140-150,4181`. Test `tests/test_sides.py`.

**Interfaces — Produces:**
- `sides.handles(name: str, doc: dict) -> set[str]`: lowercased, `@` stripped. Contains `name:<name>`, `tg:<channel>`, `yt:<channel>`, `yth:<handle>`, `tw:<account or name>`, `ig:<user_id>`, `iga:<account or name>`, `fb:<page_id>`; only for blocks that are present.
- `sides.cross_check(me: str, sides: dict, load_env, load_brands, root: str) -> list[str]`: one human-readable problem per line. `load_env(path) -> dict`, `load_brands(dir) -> {name: doc}`, injected for tests.

Checks: `me` not in `sides`; a brand name or handle on two sides; one of my `TG/YT/TW_DESTINATIONS` handles is owned by another side's brand; a name in my env `BRANDS` is not in my credentials dir; the same resolved `TG_DATA_DIR` (blank = `modules/telegram/data`), `TELEGRAM_CHAT_ID` or `NEWS_BOT_TOKEN` on two sides.

- [ ] Step 1: tests, each building two fake sides with dict loaders:
  - `test_clean_sides_pass` → `[]`
  - `test_same_brand_both_sides`
  - `test_same_fb_page_different_names`
  - `test_destination_owned_by_other_side` (`@WsWire` in left's TG_DESTINATIONS)
  - `test_stray_brands_line`
  - `test_default_data_dir_shared`
  - `test_same_chat_id`
  - `test_unknown_me`
- [ ] Step 2: run → FAIL.
- [ ] Step 3: implement. In news_bot, full mode with `config.SIDES`: problems → `SystemExit("side check failed:\n" + ...)`. The destinations check becomes `dests or config.BRANDS`. `errmail.install(config.BOT_TAG or ("lite-render-bot" if config.LITE else "news_bot"))`.
- [ ] Step 4: suite passes (incl. `tests/test_news_bot_lite.py`).
- [ ] Step 5: commit `feat(news_bot): refuse to start when the two sides share anything`.

### Task 3: Configurable plan default

**Files:** Modify `modules/telegram/branded.py:280`. Test `tests/test_branded.py`.

- [ ] Step 1: test `test_default_groups_from_env`: `branded.parse_default_groups("Left")` → `("Left",)`; `""` → `("JNN 1", "JNN")`.
- [ ] Step 2: FAIL. Step 3: `parse_default_groups(text: str) -> tuple[str, ...]` (comma-separated); `DEFAULT_GROUPS = parse_default_groups(os.environ.get("PLAN_DEFAULT_GROUPS", ""))`. Step 4: PASS. Step 5: commit.

### Task 4: Deploy files, env split tool run, docs

**Files:**
- Create: `deploy/left-bot.service`, `deploy/left-bot.env.example`, `deploy/shared.env.example` (cutover steps go in `docs/DEPLOY.md`).
- Modify: `deploy/restart_when_idle.sh` (also wait on `data_left/busy`; keep the uncommitted local edits), `CLAUDE.md` (a Left Wing row), `docs/DEPLOY.md` (setup and cutover), `.gitignore` (`credentials/brands_left/` if credentials/ isn't already ignored).
- Local: run `py shared/sides.py --split .env` → `.env.shared` + `.env.right`. Leave `.env` itself alone. Create `credentials/brands_left/_probreakingnews.json` (template, FB + YT blocks, `"group": "Left"`) and `brands/Left/probreakingnews/` (placeholder style.json copied from a GMN brand, logo still needed).

- [ ] Step 1: `--split` test `test_split_cli_writes_two_files` (tmp dir, refuses to overwrite without `--force`).
- [ ] Step 2–4: implement, run, suite green.
- [ ] Step 5: offline smoke: `ENV_FILE=.env.right` → `py -c "import shared.config as c; print(c.BOT_SIDE, len(c.BRANDS))"` gives the same brand count as plain `.env`.
- [ ] Step 6: commit (docs + deploy + tests; env files and credentials are git-ignored and never committed).
