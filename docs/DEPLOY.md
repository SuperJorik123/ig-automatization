# VPS deployment — the news pipeline, 24/7

The Telegram/YouTube news pipeline runs on a VPS as three systemd services.
The Instagram half stays on this PC: it drives a physical phone over ADB, so
there is nothing for it to talk to on a server.

| | |
| --- | --- |
| Host | `193.36.38.133` (root, Ubuntu 20.04) |
| App root | `/opt/ig-automatization2` |
| Python | `/opt/python3.12/bin/python3.12`, built from source — 20.04 is EOL and deadsnakes dropped it, so there is no packaged 3.11+. The venv is `/opt/ig-automatization2/.venv`. |
| ffmpeg | `/usr/local/bin/ffmpeg` — an **ffmpeg 8 static build** (BtbN), not the distro's 4.2. `shared/branding.py`'s row separator is a bare CR, which is an ffmpeg-8 drawtext behaviour; the apt build would render it differently. `/usr/local/bin` precedes `/usr/bin`, so the right binary wins. |
| Headline font | `/usr/local/share/fonts/segoeuib.ttf`, copied from Windows. `branding.FONT_CANDIDATES` finds it there; without it every clip falls back to the much heavier shipped DejaVu. |
| Timezone | `Europe/Bucharest`, matching `TIMEZONE` in `.env` — the weekly cleanup and the daily jobs are local-clock. |
| Swap | 2 GB at `/swapfile` (2 vCPU since 2026-10 — was 1 — / 2 GB RAM; 1080×1920 encodes need the headroom). |
| RAM sizing | Measured peaks: 4 services idle ~0.5 GB; branded video ~0.5 GB + ~0.39 GB per extra brand **within one ffmpeg pass**, capped by `BRAND_RENDER_BATCH` (default 4 → ~1.65 GB); one photo card **6.9 GB on `bria-rmbg`, 0.73 GB on `u2net`**. 2 GB needs `CARD_CUTOUT_MODEL=u2net` and `BRAND_RENDER_BATCH=2`; 4 GB runs the defaults; only 8 GB runs bria-rmbg cards. The `[monitor] Memory at 99%` mails come from these peaks — `psutil.virtual_memory().percent` is `MemAvailable`-based, so they are real pressure, not page cache. |

## Services

> **Unattended posting is gone:** the Telegram autopilot drip, the publish
> picker's idle auto-publish, `BUNDLE_AUTO_PUBLISH` and the dispatcher's
> YouTube auto-upload were REMOVED from the code on 2026-11-19 at the owner's
> request (unattended posting had been prohibited since 2026-10-06; a stale
> `TG_AUTOPILOT` line in `.env` is now ignored). `news-collector` and
> `news-dispatcher` stay stopped and disabled — do not start, enable or restart
> them, and leave them out of the deploy restart below, until the owner says
> otherwise. Only `news-bot` (manual posting) and `render-bot` run;
> `newsroom-bot` was stopped + `systemctl disable`d on 2026-12-18 at the
> owner's request — leave it out of deploy restarts (a `restart` would start
> it again) until the owner says otherwise. Pre-change `.env` backup: `.env.bak-2026-10-06`.

```
systemctl status  news-collector news-dispatcher news-bot
journalctl -u news-bot -f            # live log
systemctl restart news-bot
```

| Unit | Runs | Notes |
| ---- | ---- | ----- |
| `news-collector` | `modules/telegram/collector.py` | Needs a one-off interactive login (below) before it can be enabled. |
| `news-dispatcher` | `modules/telegram/dispatcher.py` | The only process that scores. Publishes nothing. |
| `news-bot` | `modules/telegram/news_bot.py` | Manual broadcaster + weekly cleanup. |
| `render-bot` | `modules/telegram/news_bot.py` with `ENV_FILE=.env.lite` | **Lite render bot** (since 2026-11-13): render only — video in, headline spell-fixed, optional `edit:`, PulseNews-branded clip back into its own group; nothing published, no posting credentials loaded. Unit file `deploy/render-bot.service`, env template `deploy/render-bot.env.example`, data in `modules/telegram/data_lite/`. Shares `data/render.lock` with news-bot so only one renders at a time (see "Lite render bot" below). |
| `newsroom-bot` | `modules/newsroom/main.py` | The client's WordPress→Telegram bot. Same checkout and venv as the three above since 2026-09-03 (it was the `client/wp-newsbot` branch and `/opt/wp-newsbot` before); its own token (`NR_BOT_TOKEN`), its own SQLite store under `modules/newsroom/data/`, its own BulkFollows key. **Stopped + disabled since 2026-12-18 (owner)** — not restarted by deploys. The store makes a later restart safe (seen articles are never reposted). |

All four are `Restart=always` and `WantedBy=multi-user.target`, so they come
back after a crash and after a reboot.

**One bot token allows exactly one poller.** Never run `news_bot.py` locally
while the VPS unit is up — both will fight over `getUpdates`.

## Lite render bot

A second instance of `news_bot.py` from the same checkout, for someone who
only needs videos rendered: `BOT_MODE=lite` in `.env.lite` (template
`deploy/render-bot.env.example`). In its group a video (or video link) opens
the plan card with 🎬 Render / ▶ Preview edit / ✕ Cancel; a reply replaces the
headline, `edit: …` cuts the clip, and Render spell-fixes the headline and
sends the branded clip back. Every other callback, command and job is off, and
`credentials/brands/` is not loaded — the bot refuses to start if `.env.lite`
names any destination or brand account. Its error mails arrive as
`[lite-render-bot] …`.

Setup, once:

```
# .env.lite from the template: token, TELEGRAM_CHAT_ID, ALERT_* copied from .env
cd /opt/ig-automatization2 && chmod 600 .env.lite
ENV_FILE=.env.lite .venv/bin/python modules/telegram/mtproto.py --login --qr   # its own session, same account
cp deploy/render-bot.service /etc/systemd/system/
systemctl daemon-reload && systemctl enable --now render-bot
journalctl -u render-bot -f
```

**Render lock.** Both bots take `data/render.lock` (`shared/render_lock.py`,
`flock` — released by the kernel if a process dies) around every ffmpeg / card
render, so the 1.9 GB box never runs two at once. A started render always
finishes; when both are waiting the main bot goes first. Each side tells its
group when it is waiting for the other.

## Two sides — Right Wing (news-bot) and Left Wing (left-bot)

Two full news bots run from this one checkout, one per Telegram control group.
A left-wing account must never get a right-wing clip, so they share no
accounts, data, chat or token (design: `docs/superpowers/specs/2026-12-21-left-wing-bot-design.md`).

| | Right Wing | Left Wing |
|---|---|---|
| systemd unit | `news-bot` | `left-bot` (`deploy/left-bot.service`) |
| side env file | `.env.right` | `.env.left` (template `deploy/left-bot.env.example`) |
| shared env | `.env.shared` (template `deploy/shared.env.example`) | same file |
| brand files | `credentials/brands/` | `credentials/brands_left/` |
| brand assets | `brands/GMN`, `brands/JNN` | `brands/Left/<name>/` |
| data dir | `modules/telegram/data` | `modules/telegram/data_left` |

Each bot loads its side file and then `.env.shared` underneath it (the side
file wins). Startup refuses when `.env.shared` holds a side-only key, or when
the sides share a brand, an account handle (IG id, FB page, YT channel, X or TG
handle), an as-is destination, a data dir, a chat id or a bot token — the error
names it. A shared key (OpenRouter, Apify, SMTP…) is changed once, in
`.env.shared`. Since 2026-12-27 the lite render bot (`.env.lite`) and the radar
(`.env.radar`) load `.env.shared` under their own file too: a shared key
(OpenRouter, SMTP, MTProto id/hash) lives ONLY in `.env.shared` — a copy left
in a process's own file wins and shadows it.

**One-time cutover of the live Right Wing bot** (needs the owner's go — it
restarts news-bot):

```
cd /opt/ig-automatization2
cp .env .env.bak-$(date +%Y%m%d%H%M)
.venv/bin/python shared/sides.py --split .env      # writes .env.shared + .env.right, .env untouched
grep -c . .env.shared .env.right                   # eyeball: no token/chat/brand line in .env.shared
systemctl edit news-bot     # [Service]  Environment=ENV_FILE=/opt/ig-automatization2/.env.right
sh deploy/restart_when_idle.sh news-bot
journalctl -u news-bot -n 30                       # "side check failed" = fix what it names
```

`.env` stays for the processes that read it by default (server.py, the
monitor timer); `.env.shared` loads under it too.

**Left Wing setup:**

1. BotFather → new bot token. Add the bot to the Left Wing group as admin
   (Delete messages right — the weekly wipe needs it). Get the group's id.
2. `cp deploy/left-bot.env.example .env.left` and fill `NEWS_BOT_TOKEN`,
   `TELEGRAM_CHAT_ID`, `HEALTHCHECK_URL_NEWSBOT`.
3. One file per account in `credentials/brands_left/<name>.json` with
   `"group": "Left"`, plus `brands/Left/<name>/logo.png` + `style.json`
   (a brand with no logo can't render and isn't offered).
4. Add the big-file Telegram user account to the Left Wing group, then
   `ENV_FILE=.env.left .venv/bin/python modules/telegram/mtproto.py --login`.
5. `cp deploy/left-bot.service /etc/systemd/system/ && systemctl daemon-reload
   && systemctl enable --now left-bot`, then `journalctl -u left-bot -f`.
6. From then on deploys restart both: `sh deploy/restart_when_idle.sh news-bot
   left-bot render-bot` (it waits on `data_left/busy` too).

Renders: both full bots go before the lite bot on `data/render.lock`; between
the two full bots, whichever polls first.

## Sessions

Both Telethon sessions are logged in as `@viceB`.
`modules/telegram/data/bigfile.session` was copied from the PC and stayed
authorised. `collector.session` did not exist on the PC and was created on the
server by **QR login** — worth remembering, because the phone-code route is
painful over SSH and Telegram delivers those codes in-app, not by SMS:

```
py modules/telegram/mtproto.py --login --qr    # the built-in flow, draws the QR in the terminal
```

Then scan from Telegram → Settings → Devices → "Link Desktop Device". Tokens
expire in ~25 s, so scan the live terminal, never a screenshot. If a QR ever
has to cross a non-interactive channel, render it to a PNG and inline it into
the page as a `data:` URI — serving it as a separate `<img src>` gets cached by
the browser and every scan then hits an already-dead token ("invalid QR code").

## Monitoring (shared/monitoring)

Four layers, all inert until `ALERT_SMTP_HOST` + `ALERT_EMAIL_TO` are set in
`.env` (see `.env.example`, "Monitoring / alert email"):

1. **Error emails** — each service mails every logged ERROR/traceback as it
   happens (`errmail.install()` in each entrypoint; subject tag = process).
2. **Heartbeats** — news_bot / collector / dispatcher each ping their own
   healthchecks.io check URL every 5 min from inside their own loop. Create
   three checks at healthchecks.io (grace ~15 min), paste the URLs into
   `HEALTHCHECK_URL_NEWSBOT/_COLLECTOR/_DISPATCHER`. Missing pings → email:
   this is the "server down" alarm, and it also fires on a crashed or hung
   process and a dead network. No pings are sent while the URL is blank.
3. **Machine + balance checks** — `shared/monitoring/checks.py` on a 5-minute
   systemd timer: CPU over `ALERT_CPU_PCT` (80), disk over `ALERT_DISK_PCT`
   (85, the filesystem holding the checkout) and memory over `ALERT_MEM_PCT`
   (90) each run; hourly, BulkFollows balance under `ALERT_BULKFOLLOWS_MIN`
   ($2) and OpenRouter credits under `ALERT_OPENROUTER_MIN` ($0.50). One
   email on crossing, a daily reminder while bad, an all-clear on recovery.
   A failing check (panel unreachable, bad key) alerts with the same shape.
   A condition counts as "alerted" only once the email actually left, so a
   crossing that met a dead mail server is retried next tick. The script's
   own crashes are mailed too (errmail tag `monitor`).
4. **Restart resilience** — already there: every unit is `Restart=always`; a
   crash-loop shows up as error emails + eventually silent heartbeats.

Timer units (one timer covers everything, the newsroom bot included — it
reads both BulkFollows keys from the same `.env`):

```
# /etc/systemd/system/news-monitor.service
[Unit]
Description=ig-automatization machine + balance checks

[Service]
Type=oneshot
WorkingDirectory=/opt/ig-automatization2
ExecStart=/opt/ig-automatization2/.venv/bin/python shared/monitoring/checks.py

# /etc/systemd/system/news-monitor.timer
[Unit]
Description=run news-monitor every 5 minutes

[Timer]
OnBootSec=2min
OnUnitActiveSec=5min

[Install]
WantedBy=timers.target
```

```
systemctl daemon-reload && systemctl enable --now news-monitor.timer
```

The newsroom bot has its own heartbeat check (`HEALTHCHECK_URL_NEWSROOM`) and
its errors are mailed with tag `newsroom`; nothing else is per-product.

### Verifying monitoring after a deploy

Do these in order; each one proves the layer below it.

1. **Mailbox** — must print `test email SENT` and exit 0. Anything else is an
   SMTP problem (Gmail: app password, not the account password):

       .venv/bin/python shared/monitoring/checks.py --test

2. **Checks** — run once by hand, read the log lines, then look at the state
   file. Every leg logs its current value and floor. To force an alert
   without waiting for a real one, run with a floor you are already over,
   then again with the normal floor to get the all-clear:

       .venv/bin/python shared/monitoring/checks.py
       cat data/monitor_state.json
       ALERT_CPU_PCT=1 .venv/bin/python shared/monitoring/checks.py   # -> "CPU at N%" email
       .venv/bin/python shared/monitoring/checks.py                   # -> "CPU back under the limit"

3. **Timer** — the next run should be within 5 minutes and the last run's
   log lines should be in the journal:

       systemctl list-timers --all | grep monitor
       journalctl -u news-monitor.service -n 20

4. **Heartbeats** — after restarting the services each logs
   `heartbeat: pinging healthchecks every 300s`, and the healthchecks.io
   dashboard turns green within 5 minutes. Stop one service
   (`systemctl stop news-dispatcher`) and the "down" email must arrive once
   the check's grace period passes; start it again for the "up" email.

5. **Error emails** — each service logs `error emails on -> <address>` at
   startup. Trigger one on purpose, e.g. paste a broken Instagram URL into
   the trigger bot, and the traceback should land in the inbox with the
   process name in the subject.

## Instagram media hosting

Instagram's Graph API (`modules/instagram/graph.py`) has no upload: it fetches
`image_url` / `video_url` from a public https URL. The VPS therefore also runs
nginx, serving one directory read-only under a free DuckDNS hostname with a
Let's Encrypt certificate. `shared/public_media.py` copies each render into
that directory under an unguessable name for the seconds a publish takes, then
deletes it; leftovers older than an hour are swept when the news bot starts.

| | |
| --- | --- |
| Hostname | `<sub>.duckdns.org` — registered at duckdns.org (free, GitHub/Google login); the token shown there is what the updater sends. |
| Directory | `/var/www/igmedia` (`PUBLIC_MEDIA_DIR`) — root-owned, 755; files are written 644 so nginx (`www-data`) can read them. |
| URL | `https://<sub>.duckdns.org/m/<name>` (`PUBLIC_MEDIA_BASE_URL=https://<sub>.duckdns.org/m/`). Everything outside `/m/` is a 404; `/m/` itself has `autoindex off`, so the random file name is the whole access control. |
| Cert | certbot, nginx plugin, auto-renewed by the packaged `certbot.timer` (twice daily). |
| IP updater | `/opt/duckdns/duck.sh` from cron every 5 minutes (also `@reboot`), log in `/opt/duckdns/duck.log`. |

One-shot setup, run **on the VPS** (nginx + certbot + DuckDNS cron + vhost;
idempotent, safe to re-run):

```
scp deploy/ig_media_hosting.sh root@193.36.38.133:/tmp/
ssh root@193.36.38.133 'bash /tmp/ig_media_hosting.sh <sub> <duckdns-token> you@example.com'
```

Then add to the VPS `.env` (the script prints these two lines at the end):

```
PUBLIC_MEDIA_DIR=/var/www/igmedia
PUBLIC_MEDIA_BASE_URL=https://<sub>.duckdns.org/m/
```

and `systemctl restart news-bot`. The bot's startup log line
`instagram (graph api): … | media hosting: …` confirms both settings were
read. Verify the vhost end to end:

```
echo hi > /var/www/igmedia/probe.txt
curl -sI https://<sub>.duckdns.org/m/probe.txt | head -1     # HTTP/1.1 200
curl -sI https://<sub>.duckdns.org/m/                        # 403 / 404, never a listing
rm /var/www/igmedia/probe.txt
```

The IG tokens themselves live in `credentials/brands/<name>.json`, under the
brand's `instagram` block (`access_token`, `user_id`, `token_refreshed`); the
news bot refreshes any token older than 7 days once a day and writes the new
one straight back into that file, so the VPS copy is the live one — when
pasting a fresh token by hand also set `"token_refreshed": "YYYY-MM-DD"`.
Accounts still configured the old way in `.env`
(`IG_GRAPH_<ACCOUNT>_ACCESS_TOKEN` + `_TOKEN_REFRESHED`) keep working and get
their `.env` line rewritten instead.

### Privacy policy page

The Meta app needs a Privacy Policy URL and a User data deletion URL. Both
point at one static page, `deploy/site/privacy.html`, served by the same vhost.
The live vhost also serves `/var/www/legal` at `/` (hand-made 2026-09-14): its
`/privacy.html` is the older YouTube-only "Newsbot" page Google's OAuth consent
screen was verified against — leave that URL alone; `/privacy` is the new one.

| | |
| --- | --- |
| Privacy Policy URL | `https://news-automation.duckdns.org/privacy` |
| User data deletion URL | `https://news-automation.duckdns.org/privacy#data-deletion` |

`deploy/privacy_page.sh` copies the page to `/var/www/igsite/`, writes
`/etc/nginx/snippets/igsite.conf` and includes it in the vhost next to the
catch-all 404 (backing the vhost up first). Run it from the checkout after the
code is deployed, and again whenever the page changes:

```
ssh root@193.36.38.133 'bash /opt/ig-automatization2/deploy/privacy_page.sh'
```

Keep the `id="data-deletion"` anchor: Meta has the URL with that fragment.

### credentials/brands/ holds SECRETS the deploy does not carry

Per-brand accounts (Telegram channel, Twitter keys, Instagram token, YouTube
channel) live in `credentials/brands/<name>.json`, one file per brand, all
git-ignored and — like `.env` — excluded from the deploy tarball below,
because the VPS copies are the LIVE ones: the bot writes refreshed IG tokens
into them. Adding or re-keying a brand on this PC therefore does NOT reach the
VPS on the next push. Send the files deliberately, and restart the services
(one brand, or the whole directory):

```
scp credentials/brands/wswire.json     root@193.36.38.133:/opt/ig-automatization2/credentials/brands/
ssh root@193.36.38.133 'chmod 600 /opt/ig-automatization2/credentials/brands/*.json     && systemctl restart news-bot'
```

Careful in the other direction too: the VPS copy is the live one for IG
tokens, so copying a stale local file over it costs that account's token
(paste a fresh one, or run `py modules/instagram/graph.py --account <n>
--refresh` on the VPS afterwards). Only the brand you actually changed needs
sending, which is the point of one file per brand. Check either side with
`py shared/credentials.py --check` — it masks the secrets.

## Pushing new code

Secrets and runtime state are git-ignored, so a plain `git pull` never touches
them. From this PC, tar the tree without them and drop it over the old one:

```
tar czf app.tar.gz --exclude=.git --exclude=__pycache__ --exclude=node_modules \
    --exclude=.env --exclude='.env.*' --exclude='credentials/*' \
    --exclude='posts/*' --exclude='modules/telegram/data/*' \
    --exclude='modules/telegram/data_lite/*' --exclude='modules/telegram/data_left/*' \
    --exclude='modules/newsroom/data/*' \
    --exclude='modules/radar/data/*' --exclude='backup_*' --exclude=conversationplan.md --exclude=.claude \
    --exclude=.vexp --exclude=.pytest_cache \
    --exclude='tools/find_original/chrome-profile' --exclude='tools/find_original/runs' .
# modules/radar/data/ holds the radar's db and its listening account's session.
# modules/newsroom/data/ is the newsroom bot's LIVE db on the VPS (a local copy
# would overwrite it); backup_* holds brand credentials; chrome-profile holds
# browser cookies. Check before uploading:
#   tar tzf app.tar.gz | grep -iE '\.(db|session|pickle)$|backup|credentials/brands'
scp app.tar.gz root@193.36.38.133:/tmp/
ssh root@193.36.38.133 'cd /opt/ig-automatization2 && tar xzf /tmp/app.tar.gz \
    && .venv/bin/pip install -q -r requirements.txt \
    && sh deploy/restart_when_idle.sh news-bot render-bot'   # collector/dispatcher/newsroom-bot: PROHIBITED, see Services
```

`restart_when_idle.sh` waits while `modules/telegram/data/busy` exists — the
news bot keeps that file while it renders, sends a download, counts down to a
publish or publishes — so a deploy never cuts a post in half. It gives up after
an hour without restarting (the code is on disk; rerun it). Scheduled posts
(🕒 on the publish picker, `/scheduled` lists them) are in `news.db` and are
re-armed on startup; one due during the restart fires right after it.

Excluding `modules/telegram/data/` is the important part — it holds the live
SQLite queue and the Telethon session. `.env` and `credentials/` are excluded
for the same reason: the VPS copies are the live ones (the news bot rewrites
Instagram tokens into them daily), so shipping this PC's copies over them
costs you whatever the bot refreshed since you last pulled them down. Push
either one by hand, deliberately, when you actually changed it.

Gotcha when running these from Git Bash on Windows: it rewrites anything that
looks like a Unix path into a Windows one, so `scp app.tar.gz root@host:/tmp/`
silently targets `C:/Users/.../tmp`. Prefix the command with
`MSYS_NO_PATHCONV=1`.
