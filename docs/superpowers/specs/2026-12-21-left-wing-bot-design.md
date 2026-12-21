# Left Wing news bot — design

Date: 2026-12-21 · Status: approved 2026-12-21

## Intent

The news bot gets a second side. The control group it already has (now called
**Right Wing**) keeps its thirteen brands. A new Telegram group called **Left Wing**
gets the same bot with all the same features, but only its own accounts. For now
that is one account, **ProBreakingNews**, and the owner will add more later.

**Why:** the two sides have different voices and different audiences. A
left-wing account must never publish a right-wing clip, or the reverse, by
accident.

## Goals

- Left Wing does everything the full news bot does today: plan card, renders,
  photo cards, `info:`/`edit:`, AI headlines, captions, hashtags, schedule,
  🇺🇸 slot, idle auto-publish, bundles, `/report`, `/followers`, `/who`,
  `/scheduled`, `/bundle`, weekly report, reel log, token refresh, cleanup jobs.
- Adding a left account later means dropping in one credentials file plus a
  brand folder (logo and style) and restarting the left bot. No code change.
- Right Wing behaves exactly as it does today.

## Non-goals

- The radar's 📤 Send to bot keeps going to Right Wing only (`RADAR_NEWS_BOT_CHAT_ID`).
- No cross-side views. One `/report` that covers both sides is not part of this.
- No change to the lite render bot (PulseNews).
- Collector and dispatcher stay stopped. Nothing new publishes without a tap,
  except the idle auto-publish that already exists.

## Anti-goals (what failure looks like even if it "works")

- Either bot can ever **load** an account from the other side. Hiding an account
  in a picker is not enough. If the account is loaded, a bundle, a default
  plan, a scheduled post or a token refresh can still reach it.
- Two sides that silently share a database, a scheduled table, a reel log or a
  hashtag cache in a way that leaks one side's posts into the other's reports.

## Constraints

- One checkout and one codebase. Fixes must never be made twice.
- The VPS has 2 vCPU and 2 GB of RAM. It already runs news-bot, render-bot and
  radar. Renders are serialised by `shared/render_lock.py` (`data/render.lock`).
- Shared services (OpenRouter, Apify, SMTP, MTProto API id/hash) use one key for
  both sides, never one per brand. **Three env files (owner, 2026-12-21):**
  `.env.shared` (everything both sides use), `.env.right` and `.env.left`
  (only what is one side's). A bot loads its side file (`ENV_FILE`) and then
  `.env.shared` (`SHARED_ENV_FILE`, default `.env.shared`) underneath it: the
  side file wins on any key both set. A side-only key found in `.env.shared`
  (brand lines, destinations, bot token, chat id, data dir, credentials dir…)
  refuses startup. `py shared/sides.py --split .env` builds `.env.shared` +
  `.env.right` from today's `.env`. The VPS cutover (news-bot unit to
  `ENV_FILE=.env.right`) is a deploy step that needs the owner's OK.

## Approaches considered

- **A. A second full bot instance (CHOSEN).** Same code as `news_bot.py`, its own
  `ENV_FILE`, Telegram bot token, control group, `TG_DATA_DIR` and credentials
  directory. This is the pattern the lite render bot already proved
  (`ENV_FILE=.env.lite`). The sides are kept apart because nothing is shared:
  the left process never loads a right account. Cost: about 200–300 MB of RAM,
  one more systemd unit and deploy step, and a queue on the render lock.
- **B. One bot serving both groups.** Brands get tagged by side and every picker,
  default, bundle, report and schedule filters by the chat a post came from.
  Rejected: it needs dozens of filter points, and missing one of them is exactly
  the accident to avoid. A crash would also take down both sides.
- **C. Two copies of the code.** Rejected: every fix would have to be made twice.

## Design

### 1. Credentials directory per process

`shared/credentials.ACCOUNTS_DIR` is fixed today at `credentials/brands/`.
Change it to come from the environment:

- `CREDENTIALS_DIR` env var: relative to the repo root, defaulting to
  `credentials/brands`.
- Right Wing (`.env`) leaves it unset and stays on `credentials/brands/`.
- Left Wing (`.env.left`) sets `CREDENTIALS_DIR=credentials/brands_left`.
- `update_instagram_token`, `--check` and `--import-env` all follow the same value.
  The token refresh then rewrites only that side's files.

Brand assets follow the existing `brands/<group>/<name>/` layout:
`brands/Left/ProBreakingNews/logo.png` and `style.json`. That includes its
`writing_style`, the left voice. Its credentials file sets `"group": "Left"`.

### 2. Isolation guards (fail loudly at startup)

The sides are declared once, in `.env.shared`:
`SIDES=right=.env.right:credentials/brands,left=.env.left:credentials/brands_left`.
Each side file says which side it is: `BOT_SIDE=right` / `BOT_SIDE=left`. A full
bot with `SIDES` set runs `shared/sides.cross_check` at startup. With no
`SIDES` (the lite bot, tests, the plain `.env` of today) the check is skipped.

The guards go in news_bot startup and are pure functions, so they can be tested:

- **Disjoint sides.** The bot reads the brand names in *both* credentials
  directories (`credentials/brands/` and `credentials/brands_left/`, a list kept
  in one config constant). If any name, or any account handle (IG user id,
  X account, TG channel, YT channel, FB page), appears on both sides, it refuses
  to start and names the duplicate.
- **No stray brand config in the env file.** If `BRANDS`, `IG_GRAPH_ACCOUNTS` or
  any `BRAND_*`/`TWITTER_*`/`IG_GRAPH_*` line in the process's own env file names
  a brand that isn't in its credentials directory, the bot refuses to start.
  Background: `credentials.apply` merges `.env`'s `BRANDS` today, so a leftover
  line could pull an account in. The left env file must carry no brand lines at
  all.
- **Destinations too.** The as-is channel lists `TG_DESTINATIONS`,
  `YT_DESTINATIONS` and `TW_DESTINATIONS` are env lists, not brand files. Each
  bot's lists may only name handles owned by its own side's brands. A handle the
  other side owns refuses startup. A handle neither side owns is allowed but
  logged, the same rule as today. The left bot starts with these lists empty or
  holding only ProBreakingNews's channels.
- **Reading the other side.** For the overlap check, a bot opens the other
  side's credentials files only to collect names and handles. It never passes
  them to `apply`, never puts them in `os.environ`, and doesn't keep the
  documents (builder's call: no second manifest to keep in sync).
- **Different data.** If two bot env files point at the same `TG_DATA_DIR` or the
  same `TELEGRAM_CHAT_ID`, the bot refuses to start.

### 3. Side-specific settings

These are already env-driven, so `.env.left` simply sets its own values:
`NEWS_BOT_TOKEN`, `TELEGRAM_CHAT_ID`, `TG_DATA_DIR=modules/telegram/data_left`
(this covers `news.db`, the busy marker, media, the hashtag cache and its own
`bigfile.session`, which needs its own `mtproto.py --login`),
`HEALTHCHECK_URL_NEWSBOT`, `BUNDLE_ACCOUNTS` (empty = every left brand with IG).

The one thing that is hard-coded: `branded.DEFAULT_GROUPS = ("JNN 1", "JNN")`.
Make it configurable (`PLAN_DEFAULT_GROUPS`, the default staying as it is today),
and set `PLAN_DEFAULT_GROUPS=Left` for the left bot. Without this, the existing
fallback is "every usable brand", which with one brand gives the same result. The
setting matters once more left accounts arrive.

Bundles with numbered groups or rotation simply don't apply while Left has no
numbered groups. The even-split path handles one account.

### 4. Process and deploy

- `deploy/left-bot.service`: a copy of the news-bot unit with
  `Environment=ENV_FILE=/opt/ig-automatization2/.env.left`.
- `deploy/left-bot.env.example`: a template listing only what the left bot needs.
- Error mails tagged `[left-bot]`, so the two full bots can be told apart in mail.
  The tag is hard-coded at `news_bot.py` (`errmail.install(...)`) today. It
  becomes a `BOT_TAG` env setting with today's values as defaults.
- MTProto big files: the left bot uses the **same Telegram user account** as the
  right bot's session, in a new session file under `data_left/` (the same
  arrangement as the lite bot). **That account must be added to the Left Wing
  group**, or videos over 20 MB fail on Left.
- `deploy/restart_when_idle.sh` also waits on `data_left/busy`. The deploy tar
  already skips `.env.*`. It must also skip `data_left/` and
  `credentials/brands_left/`.
- Render lock: both full bots go ahead of the lite bot. Between the two full bots,
  either one may win (no first-come queue; owner OK'd). **No code change:** a
  waiting full bot rewrites the want file every 1 s poll. If the other full bot
  deletes it on acquiring, the lock is held during that 1 s gap, so the lite bot
  can't slip in. By the time the lock is released, the want file is back.
- The Telegram "Right Wing" rename is only a title. Nothing in the code depends on it.

### 5. Docs and memory

Update `CLAUDE.md` (a "Left Wing bot" row like the lite one), `docs/DEPLOY.md`
(setup steps: BotFather token, add the bot to the group as an admin with Delete
messages, `mtproto --login`, copy the unit, enable), and `docs/ACCOUNTS.md`.

## Tests

- `credentials`: `CREDENTIALS_DIR` is respected by load, apply and token update.
- Guards: an overlapping brand or handle across the two directories, a stray
  `BRANDS` entry and a shared data dir or chat id each refuse with a clear message.
- `default_plan` reads `PLAN_DEFAULT_GROUPS`.
- The existing suite still passes unchanged (Right Wing defaults are untouched).

## Owner inputs needed before go-live (not design decisions)

- A new bot token from BotFather, plus the Left Wing group's chat id.
- Add the big-file Telegram user account to the Left Wing group.
- ProBreakingNews is on **YouTube and Facebook** (owner). Still needed: its FB
  Page id + token, its YouTube OAuth (`credentials/youtube/<channel>/`) and
  @handle, its logo, colours and writing style.
- Note: YouTube uploading is switched off for every brand (`YT_UPLOADS_ENABLED=0`,
  pending the compliance gate). Until that changes, Left publishes to Facebook only.
- The full bot today refuses to start without `TG/YT/TW_DESTINATIONS`. Left has
  none, so the check becomes "destinations OR brands".

## Left to the builder

- The exact env-var names (`CREDENTIALS_DIR`, `PLAN_DEFAULT_GROUPS`) and where
  the "both directories" list lives.
- How the handle-overlap check reads handles out of the brand documents.
- Unit file details (Nice level, restart policy) are copied from news-bot.
