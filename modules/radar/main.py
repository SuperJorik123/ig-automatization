"""Radar — the live process: listens, polls, alerts. Never posts anywhere else.

    py -m modules.radar --login   one-time login of the LISTENING account: scan a QR
                                  with its phone (--phone for number + code instead)
    py -m modules.radar --join    join channels.json's channels, slowly
    py -m modules.radar --check   which channels are joined / missing
    py -m modules.radar --hazards print what the hazard feeds would alert now
    py -m modules.radar --news    print what news_sites.json's feeds give now
    py -m modules.radar --activity [HOURS]  which watched sources haven't posted
                                  for HOURS (72) — from the DB, no requests
    py -m modules.radar           run (systemd: deploy/radar.service)

Everything it sends goes to RADAR_CHAT_ID only. It holds no posting token of
any platform (see settings.py) — the alerts-only exception to the no-unattended-
posting rule depends on that.
"""
import argparse
import asyncio
import datetime as dt
import logging
import os
import random
import sys
import tempfile
import time
from zoneinfo import ZoneInfo

from modules.radar import alert as A, calendar_, settings as S
from modules.radar.pipeline import Pipeline
from modules.radar.sources import hazards, news, reddit, telegram as tgsrc, x as xsrc
from modules.radar.store import Store

log = logging.getLogger("radar")

FAIL_WARN_AFTER = 3
X_TICK_S = 20           # how often the X accounts are asked whether they want to look
SEND_DEBOUNCE_S = 60     # a double tap on 📤 Send to bot doesn't open two plan cards


def _markup(rows):
    from telegram import InlineKeyboardButton, InlineKeyboardMarkup
    if not rows:
        return None
    return InlineKeyboardMarkup([[InlineKeyboardButton(t, callback_data=d) for t, d in row]
                                 for row in rows])


def _handles(entity) -> set:
    """Every @username a channel answers to, lower-cased. Channels with
    collectible (Fragment) usernames keep them in `usernames`, and their
    `username` is then None — matching only `username` missed 3 of 22."""
    names = {(getattr(entity, "username", "") or "").lower()}
    for u in getattr(entity, "usernames", None) or []:
        names.add((getattr(u, "username", "") or "").lower())
    names.discard("")
    return names


class Notifier:
    """Puts things in the Radar group: the bot writes, the listening account
    forwards the videos (a bot can't forward from a channel it isn't in)."""

    def __init__(self, bot, client=None, clock=time.time):
        self.bot, self.client, self.clock = bot, client, clock

    async def _send(self, text, rows=None, reply_to=None, preview=False):
        msg = await self.bot.send_message(
            S.CHAT_ID, text, parse_mode="HTML", reply_markup=_markup(rows),
            reply_to_message_id=reply_to, disable_web_page_preview=not preview,
            allow_sending_without_reply=True)
        return msg.message_id

    async def _video(self, item_row):
        """Bring a Telegram video into the group; its message id, or None.
        Forward first (no download at all); a channel that forbids forwarding
        gets a copy when it's under RADAR_MAX_COPY_MB."""
        if self.client is None or item_row is None or not item_row["source"].startswith("tg:"):
            return None
        import json
        ref = json.loads(item_row["ref"] or "{}")
        try:
            sent = await self.client.forward_messages(S.CHAT_ID, ref["msg_id"], ref["chat_id"])
            sent = sent[0] if isinstance(sent, list) else sent
            return sent.id
        except Exception as exc:
            log.info("forward refused (%s) — copying instead", exc)
        if item_row["media_size"] > S.MAX_COPY_MB * 1024 * 1024:
            return None
        try:
            msg = await self.client.get_messages(ref["chat_id"], ids=ref["msg_id"])
            with tempfile.TemporaryDirectory() as tmp:
                path = await self.client.download_media(msg, file=os.path.join(tmp, "clip"))
                sent = await self.client.send_file(S.CHAT_ID, path, supports_streaming=True)
            return sent.id
        except Exception as exc:
            log.warning("couldn't copy the video: %s", exc)
            return None

    async def send_to_bot(self, items):
        """📤 Send to bot: the listening account hands the story to the news
        bot's control group — the Telegram video forwarded (copied when the
        channel forbids forwarding), or the Reddit/other link as text, which
        the news bot downloads. Either opens its normal plan card; nothing is
        published from here. Returns None on success, else why not."""
        if not S.NEWS_BOT_CHAT_ID:
            return "RADAR_NEWS_BOT_CHAT_ID isn't set in .env.radar"
        if self.client is None:
            return "the listening account isn't logged in"
        kind, what = A.send_target(items)
        if kind is None:
            return "this alert has no video or link to send"
        if kind == "link":
            try:
                await self.client.send_message(S.NEWS_BOT_CHAT_ID, what, link_preview=False)
                return None
            except Exception as exc:
                log.warning("send to bot failed: %s", exc)
                return f"couldn't post in the news bot's group: {exc}"[:190]
        import json
        ref = json.loads(what["ref"] or "{}")
        try:
            await self.client.forward_messages(S.NEWS_BOT_CHAT_ID, ref["msg_id"], ref["chat_id"])
            return None
        except Exception as exc:
            log.info("forward to bot refused (%s) — copying instead", exc)
        if what["media_size"] > S.MAX_COPY_MB * 1024 * 1024:
            return "the channel forbids forwarding and the video is too big to copy"
        try:
            msg = await self.client.get_messages(ref["chat_id"], ids=ref["msg_id"])
            with tempfile.TemporaryDirectory() as tmp:
                path = await self.client.download_media(msg, file=os.path.join(tmp, "clip"))
                await self.client.send_file(S.NEWS_BOT_CHAT_ID, path, supports_streaming=True,
                                            caption=(msg.message or "")[:1000])
            return None
        except Exception as exc:
            log.warning("couldn't copy the video to the bot: %s", exc)
            return f"couldn't copy the video: {exc}"[:190]

    async def alert(self, inc, items, video_row):
        reply_to = await self._video(video_row)
        text = A.incident_text(inc, items, self.clock())
        return await self._send(text, A.keyboard(inc), reply_to=reply_to,
                                preview=reply_to is None)

    async def update(self, inc, items, note, new_video_row, ping):
        text = A.incident_text(inc, items, self.clock(), note=note)
        try:
            await self.bot.edit_message_text(text, S.CHAT_ID, inc["alert_msg_id"],
                                             parse_mode="HTML", reply_markup=_markup(A.keyboard(inc)),
                                             disable_web_page_preview=True)
        except Exception as exc:
            log.info("alert edit skipped: %s", exc)
        if ping:
            vid = await self._video(new_video_row)
            await self._send(f"👀 {note}", reply_to=vid or inc["alert_msg_id"])

    async def hazard(self, item):
        return await self._send(A.hazard_text(item, self.clock()))

    # --- 📰 stories -------------------------------------------------------------
    async def _tg_photos(self, ref, ids, target):
        """Telegram photos into `target`: forwarded (no download), copied as
        an album when the channel forbids forwarding. First message id or None."""
        try:
            sent = await self.client.forward_messages(target, ids, ref["chat_id"])
            sent = sent if isinstance(sent, list) else [sent]
            return sent[0].id if sent else None
        except Exception as exc:
            log.info("photo forward refused (%s) — copying instead", exc)
        try:
            msgs = await self.client.get_messages(ref["chat_id"], ids=ids)
            files = [await self.client.download_media(m, bytes) for m in msgs if m]
            files = [f for f in files if f]
            if not files:
                return None
            sent = await self.client.send_file(target, files)
            sent = sent if isinstance(sent, list) else [sent]
            return sent[0].id
        except Exception as exc:
            log.warning("couldn't copy the photos: %s", exc)
            return None

    async def _url_photos(self, urls, reply_to=None):
        from telegram import InputMediaPhoto
        try:
            if len(urls) == 1:
                msg = await self.bot.send_photo(S.CHAT_ID, urls[0], reply_to_message_id=reply_to,
                                                allow_sending_without_reply=True)
                return msg.message_id
            msgs = await self.bot.send_media_group(
                S.CHAT_ID, [InputMediaPhoto(u) for u in urls], reply_to_message_id=reply_to,
                allow_sending_without_reply=True)
            return msgs[0].message_id if msgs else None
        except Exception as exc:
            log.info("photo URLs not accepted by Telegram (%s) — %d skipped", exc, len(urls))
            return None

    async def photos(self, item_rows, budget: int, reply_to=None):
        """Bring the items' photos into the group, at most `budget` in all.
        (first message id or None, [item ids whose photos went in])."""
        import json
        first, done = None, []
        for it in item_rows:
            if budget <= 0:
                break
            ref = json.loads(it["ref"] or "{}")
            mid = None
            if it["source"].startswith("tg:") and ref.get("photo_ids") and self.client:
                ids = ref["photo_ids"][:budget]
                mid = await self._tg_photos(ref, ids, S.CHAT_ID)
                used = len(ids)
            elif ref.get("photo_urls"):
                urls = ref["photo_urls"][:min(budget, 10)]
                mid = await self._url_photos(urls, reply_to=reply_to or first)
                used = len(urls)
            if mid:
                first = first or mid
                budget -= used
                done.append(it["id"])
        return first, done

    async def story(self, inc, items, label):
        """📰 Story alert: the photos first, then the text replying to them.
        (alert message id, [item ids whose photos are in the group])."""
        first, done = await self.photos([i for i in items if i["n_photos"]], S.STORY_MAX_PHOTOS)
        text = A.story_text(inc, items, label, self.clock())
        msg_id = await self._send(text, A.story_keyboard(inc), reply_to=first)
        return msg_id, done

    async def story_update(self, inc, items, label, note, new_photo_rows):
        text = A.story_text(inc, items, label, self.clock(), note=note)
        try:
            await self.bot.edit_message_text(text, S.CHAT_ID, inc["story_msg_id"],
                                             parse_mode="HTML",
                                             reply_markup=_markup(A.story_keyboard(inc)),
                                             disable_web_page_preview=True)
        except Exception as exc:
            log.info("story edit skipped: %s", exc)
        if not new_photo_rows:
            return []
        already = len((inc["story_photo_items"] or "").split())
        _, done = await self.photos(new_photo_rows, max(S.STORY_MAX_PHOTOS - already, 0),
                                    reply_to=inc["story_msg_id"])
        return done

    async def load_photos(self, item_rows, limit: int):
        """Images for the story deep check: Telegram photos as bytes (the
        listening account downloads them), everything else as its URL."""
        import json
        out = []
        for it in item_rows:
            if len(out) >= limit:
                break
            ref = json.loads(it["ref"] or "{}")
            if it["source"].startswith("tg:") and ref.get("photo_ids") and self.client:
                try:
                    msgs = await self.client.get_messages(
                        ref["chat_id"], ids=ref["photo_ids"][:limit - len(out)])
                    for m in msgs:
                        if m:
                            b = await self.client.download_media(m, bytes)
                            if b:
                                out.append(b)
                except Exception as exc:
                    log.info("story photo download failed: %s", exc)
            else:
                out += ref.get("photo_urls", [])[:limit - len(out)]
        return out[:limit]

    async def text(self, html_text):
        return await self._send(html_text)


class Radar:
    def __init__(self):
        self.store = Store(S.DB_PATH)
        self.client = None
        self.pipe = None
        self.health = {}       # source -> {"fails": n, "warned": bool, "ok": ts}
        self.seeded = set()
        self.xwatch = None     # sources/x.Watch, made on the first X tick
        self._x_busy = False

    # --- health -------------------------------------------------------------
    async def _ok(self, name):
        h = self.health.setdefault(name, {"fails": 0, "warned": False, "ok": 0})
        if h["warned"]:
            await self.pipe.notifier.text(f"✅ {A.esc(name)} is back")
        h.update(fails=0, warned=False, ok=time.time())

    async def _fail(self, name, exc):
        h = self.health.setdefault(name, {"fails": 0, "warned": False, "ok": 0})
        h["fails"] += 1
        log.warning("%s failed (%d): %s", name, h["fails"], exc)
        if h["fails"] >= FAIL_WARN_AFTER and not h["warned"]:
            h["warned"] = True
            await self.pipe.notifier.text(
                f"⚠️ {A.esc(name)} has failed {h['fails']}× in a row: {A.esc(str(exc))[:300]}")

    # --- jobs ---------------------------------------------------------------
    async def poll_reddit(self, _ctx=None):
        try:
            items = await asyncio.to_thread(reddit.fetch)
        except Exception as exc:
            await self._fail("Reddit", exc)
            return
        finally:
            while reddit.notices:      # a spare account Reddit refused
                await self.pipe.notifier.text("⚠️ " + A.esc(reddit.notices.pop(0)))
        await self._ok("Reddit")
        for it in items:
            await self.pipe.ingest(it)

    async def poll_x(self, _ctx=None):
        """Every ~20 s: does any X account on shift want to look now? Each
        has its own human rhythm (sources/x.py) — this only asks it."""
        if self._x_busy:          # a look is still running (embed lookups take a while)
            return
        self._x_busy = True
        try:
            await self._poll_x()
        finally:
            self._x_busy = False

    async def _poll_x(self):
        now = time.time()
        if self.xwatch is None:
            self.xwatch = xsrc.Watch()
            self.xwatch.reload(now)
        handles = xsrc.load_handles()
        for acct in self.xwatch.due(now):
            try:
                items = await asyncio.to_thread(xsrc.check_feed, acct, handles)
            except xsrc.AccountRefused as exc:
                self.xwatch.refused(acct, time.time(), str(exc))
                continue
            except xsrc.QueryGone as exc:
                self.xwatch.done(acct, time.time())
                await self._fail("X", f"{exc} — X changed its web app; the search id "
                                      "(RADAR_X_SEARCH_ID) needs updating")
                continue
            except Exception as exc:
                self.xwatch.done(acct, time.time())
                await self._fail("X", exc)
                continue
            # The burst rule counts new VIDEOS (photo tweets come in too now).
            self.xwatch.done(acct, time.time(), sum(1 for it in items if it.has_video))
            await self._ok("X")
            if not self.store.db.execute(
                    "SELECT 1 FROM items WHERE source LIKE 'x:%' LIMIT 1").fetchone():
                self.pipe.seed(items)     # the very first look: recorded, not alerted
                continue
            for it in items:
                await self.pipe.ingest(it)
        while self.xwatch.notices:
            await self.pipe.notifier.text("⚠️ " + A.esc(self.xwatch.notices.pop(0)))

    async def poll_hazards(self, _ctx=None):
        for name, fn in hazards.FETCHERS.items():
            try:
                items = await asyncio.to_thread(fn)
            except Exception as exc:
                await self._fail(name.upper(), exc)
                continue
            await self._ok(name.upper())
            if name not in self.seeded:
                # First poll since start: alert only what's new to the DB.
                known = [it for it in items if self.store.db.execute(
                    "SELECT 1 FROM items WHERE source=? LIMIT 1", (it.source,)).fetchone()]
                if not known:
                    self.pipe.seed(items)
                    self.seeded.add(name)
                    continue
                self.seeded.add(name)
            for it in items:
                await self.pipe.ingest(it)

    async def poll_news(self, _ctx=None):
        try:
            items = await asyncio.to_thread(news.fetch)
        except Exception as exc:
            await self._fail("News sites", exc)
            return
        await self._ok("News sites")
        for it in items:
            await self.pipe.ingest(it)

    async def check_stories(self, _ctx=None):
        try:
            await self.pipe.check_stories()
        except Exception:
            log.exception("story check failed")

    async def briefing(self, _ctx=None):
        today = dt.datetime.now(ZoneInfo(S.TZ)).date()
        await self.pipe.notifier.text(self.pipe.briefing(today, calendar_.upcoming(today)))

    async def prune(self, _ctx=None):
        self.store.prune(time.time())

    # --- telegram listener ----------------------------------------------------
    async def start_listener(self):
        if not (S.API_ID and S.API_HASH):
            log.warning("no RADAR_API_ID/HASH — Telegram channels off")
            return
        from telethon import TelegramClient, events
        os.makedirs(S.DATA_DIR, exist_ok=True)
        client = TelegramClient(S.SESSION, int(S.API_ID), S.API_HASH)
        await client.connect()
        if not await client.is_user_authorized():
            await self.pipe.notifier.text(
                "⚠️ The listening account isn't logged in — Telegram channels are off. "
                "Run <code>py -m modules.radar --login</code> on the server.")
            await client.disconnect()
            return
        wanted = {h.lower() for h in tgsrc.load_channels()}
        watch = {}
        chats = set()
        async for d in client.iter_dialogs():
            chats.add(d.id)
            hit = _handles(d.entity) & wanted if d.is_channel else set()
            if hit:
                watch[d.id] = next(h for h in tgsrc.load_channels() if h.lower() in hit)
        missing = wanted - {u.lower() for u in watch.values()}
        if missing:
            log.warning("not joined (run --join): %s", ", ".join(sorted(missing)))
        self.client = client
        self.pipe.notifier.client = client
        if S.NEWS_BOT_CHAT_ID and S.NEWS_BOT_CHAT_ID not in chats:
            await self.pipe.notifier.text(
                "⚠️ The listening account isn't in the news bot's group "
                f"(<code>{S.NEWS_BOT_CHAT_ID}</code>) — 📤 Send to bot won't work until "
                "it's added there.")
        elif S.NEWS_BOT_CHAT_ID:
            log.info("📤 Send to bot -> %s", S.NEWS_BOT_CHAT_ID)

        async def handle(msgs, chat_id):
            uname = watch.get(chat_id)
            if not uname:
                return
            it = tgsrc.album_item(msgs, uname, chat_id)
            base = next((m for m in msgs if m.id == it.ref["msg_id"]), msgs[0])
            if it.has_video:
                try:
                    it.thumb = await client.download_media(base, bytes, thumb=-1)
                except Exception:
                    it.thumb = None
            try:
                await self.pipe.ingest(it)
            except Exception:
                log.exception("ingest failed for %s", it.link)

        @client.on(events.Album(chats=list(watch)))
        async def _on_album(event):
            await handle(event.messages, event.chat_id)

        @client.on(events.NewMessage(chats=list(watch)))
        async def _on_message(event):
            if event.message.grouped_id:
                return
            await handle([event.message], event.chat_id)

        log.info("listening to %d channel(s)", len(watch))

    # --- bot ---------------------------------------------------------------
    async def on_button(self, update, context):
        q = update.callback_query
        if q.message is None or q.message.chat_id != S.CHAT_ID:
            await q.answer()
            return
        parsed = A.parse_callback(q.data)
        if not parsed:
            await q.answer()
            return
        verb, inc_id, reason = parsed
        if verb == "s":
            await self._send_to_bot(q, inc_id)
            return
        if verb == "x":
            await q.answer()
            await q.edit_message_reply_markup(_markup(A.reasons_keyboard(inc_id)))
            return
        if verb in ("t", "tr", "tb"):
            await self._story_button(q, verb, inc_id, reason)
            return
        inc = self.pipe.on_button(verb, inc_id, reason)
        await q.answer("noted" if verb == "xr" else "")
        if inc is None:
            return
        items = self.store.incident_items(inc_id)
        if items:
            await q.edit_message_text(A.incident_text(inc, items, time.time()), parse_mode="HTML",
                                      reply_markup=_markup(A.keyboard(inc)),
                                      disable_web_page_preview=True)

    async def _story_button(self, q, verb, inc_id, reason):
        import json
        if verb == "t":
            await q.answer()
            await q.edit_message_reply_markup(_markup(A.story_reasons_keyboard(inc_id)))
            return
        inc = self.pipe.on_button(verb, inc_id, reason) if verb == "tr" else self.store.incident(inc_id)
        await q.answer("noted" if verb == "tr" else "")
        items = self.store.incident_items(inc_id) if inc else []
        if not items or not inc["story_label"]:
            return
        label = json.loads(inc["story_label"])
        await q.edit_message_text(A.story_text(inc, items, label, time.time()), parse_mode="HTML",
                                  reply_markup=_markup(A.story_keyboard(inc)),
                                  disable_web_page_preview=True)

    async def _send_to_bot(self, q, inc_id):
        inc = self.store.incident(inc_id)
        items = self.store.incident_items(inc_id) if inc else []
        if not items:
            await q.answer("this alert is gone", show_alert=True)
            return
        if inc["sent"] and time.time() - inc["sent"] < SEND_DEBOUNCE_S:
            await q.answer("already sent — check the news bot")
            return
        err = await self.pipe.notifier.send_to_bot(items)
        if err:
            await q.answer("❌ " + err, show_alert=True)
            return
        self.store.update_incident(inc_id, sent=time.time())
        inc = self.store.incident(inc_id)
        await q.answer("📤 sent to the news bot")
        try:
            await q.edit_message_text(A.incident_text(inc, items, time.time()), parse_mode="HTML",
                                      reply_markup=_markup(A.keyboard(inc)),
                                      disable_web_page_preview=True)
        except Exception as exc:
            log.info("alert edit skipped: %s", exc)

    async def cmd_status(self, update, context):
        if update.effective_chat.id != S.CHAT_ID:
            return
        now = time.time()
        counts = self.store.counts_since(now - 86400)
        fam = {}
        for src, n in counts.items():
            f = src.split(":", 1)[0]
            fam[f] = fam.get(f, 0) + n
        day = dt.datetime.fromtimestamp(now, dt.timezone.utc).strftime("%Y-%m-%d")
        lines = ["📡 <b>Radar status</b> (last 24 h)",
                 "items: " + (", ".join(f"{k} {v}" for k, v in sorted(fam.items())) or "none"),
                 f"alerts: {self.store.alerts_since(now - 86400)}",
                 f"AI labels today: {self.store.ai_calls(day)}/{S.AI_MAX_PER_DAY}",
                 f"📰 story checks today: {self.store.ai_calls('story:' + day)}/"
                 f"{S.STORY_AI_MAX_PER_DAY} ({S.STORIES})",
                 f"news sites: {len(news.load_sites())}",
                 f"Telegram listener: {'on' if self.client else 'OFF'}"]
        if self.xwatch is not None:
            lines += self.xwatch.status(now)
        for name, h in sorted(self.health.items()):
            mark = "✅" if not h["fails"] else f"⚠️ {h['fails']} fails"
            lines.append(f"{name}: {mark}")
        await update.effective_message.reply_html("\n".join(lines))

    async def cmd_brief(self, update, context):
        if update.effective_chat.id == S.CHAT_ID:
            await self.briefing()

    def run(self):
        from telegram.ext import Application, CallbackQueryHandler, CommandHandler

        if not S.BOT_TOKEN or not S.CHAT_ID:
            raise SystemExit(f"RADAR_BOT_TOKEN / RADAR_CHAT_ID missing in {S.ENV_FILE}")
        if not str(S.CHAT_ID).startswith("-100"):
            log.warning("RADAR_CHAT_ID isn't a supergroup (-100…): forwarded videos and "
                        "replies may not line up — upgrade the group")

        async def post_init(app):
            notifier = Notifier(app.bot)
            self.pipe = Pipeline(self.store, notifier, photo_loader=notifier.load_photos)
            try:
                await self.start_listener()
            except Exception:
                log.exception("Telegram listener failed to start")
            jq = app.job_queue
            if reddit.enabled():
                jq.run_repeating(self.poll_reddit, S.REDDIT_POLL_S, first=20, name="reddit")
            else:
                log.info("Reddit off — no spare-account cookies at %s", S.REDDIT_COOKIES_FILE)
            if xsrc.enabled():
                jq.run_repeating(self.poll_x, X_TICK_S, first=30, name="x",
                               job_kwargs={"max_instances": 2})
            else:
                log.info("X off — no shift account with a cookie file, or no handles")
            jq.run_repeating(self.poll_hazards, S.HAZARD_POLL_S, first=10, name="hazards")
            if news.enabled():
                jq.run_repeating(self.poll_news, S.NEWS_POLL_S, first=40, name="news")
            else:
                log.info("news sites off — none in %s", S.NEWS_SITES_FILE)
            if S.STORIES != "off":
                jq.run_repeating(self.check_stories, S.STORY_TRIAGE_S, first=120, name="stories")
            else:
                log.info("📰 story checks off (RADAR_STORIES=off)")
            jq.run_repeating(self.prune, 86400, first=300, name="prune")
            if S.BRIEFING_AT:
                hh, mm = (int(x) for x in S.BRIEFING_AT.split(":"))
                jq.run_daily(self.briefing, dt.time(hh, mm, tzinfo=ZoneInfo(S.TZ)), name="briefing")
            await app.bot.set_my_commands([("status", "What the radar is watching"),
                                           ("brief", "The briefing, now")])
            log.info("radar running — alerts to %s", S.CHAT_ID)

        async def post_shutdown(app):
            if self.client:
                await self.client.disconnect()

        app = (Application.builder().token(S.BOT_TOKEN)
               .post_init(post_init).post_shutdown(post_shutdown).build())
        app.add_handler(CallbackQueryHandler(self.on_button, pattern=r"^r:"))
        # Telegram blips at WARNING, real errors with their cause (no handler =
        # "No error handlers are registered" mails for every Bad Gateway).
        from shared.monitoring import tg_errors
        app.add_error_handler(tg_errors.handler(log))
        app.add_handler(CommandHandler("status", self.cmd_status))
        app.add_handler(CommandHandler("brief", self.cmd_brief))
        app.run_polling(allowed_updates=["message", "callback_query"])


# --- CLI ----------------------------------------------------------------------
async def _login(qr: bool):
    from telethon import TelegramClient
    os.makedirs(S.DATA_DIR, exist_ok=True)
    client = TelegramClient(S.SESSION, int(S.API_ID), S.API_HASH)
    await client.connect()
    try:
        if await client.is_user_authorized():
            me = await client.get_me()
            print(f"already logged in as @{me.username or me.id}")
            return
        if qr:
            # Scan with the account's phone — no number, no code. The token
            # lives ~30 s, so it's redrawn until scanned (Ctrl+C gives up).
            from getpass import getpass

            import qrcode
            from telethon import errors
            login = await client.qr_login()
            while True:
                q = qrcode.QRCode(border=1)
                q.add_data(login.url)
                q.print_ascii(invert=True)
                print("On the SPARE account's phone: Telegram → Settings → Devices → "
                      "Link Desktop Device, and scan this. Waiting… (Ctrl+C to give up)")
                try:
                    await login.wait(30)
                    break
                except asyncio.TimeoutError:
                    await login.recreate()
                    print("\n(expired — here's a fresh one)\n")
                except errors.SessionPasswordNeededError:
                    await client.sign_in(password=getpass("2FA password: "))
                    break
        else:
            # Phone login wants the international form: +40…, not 07…
            await client.start()
        me = await client.get_me()
        print(f"✅ logged in as @{me.username or me.id} — session at {S.SESSION}")
    finally:
        await client.disconnect()


async def _join():
    from telethon import TelegramClient, errors
    from telethon.tl.functions.channels import JoinChannelRequest
    client = TelegramClient(S.SESSION, int(S.API_ID), S.API_HASH)
    await client.connect()
    try:
        joined = set()
        async for d in client.iter_dialogs():
            if d.is_channel:
                joined |= _handles(d.entity)
        todo = [h for h in tgsrc.load_channels() if h.lower() not in joined]
        print(f"{len(todo)} channel(s) to join")
        for h in todo:
            try:
                await client(JoinChannelRequest(h))
                print(f"joined @{h}")
            except errors.FloodWaitError as e:
                print(f"Telegram says wait {e.seconds}s — stopping; run --join again later")
                return
            except Exception as exc:
                print(f"@{h}: {exc}")
            # Slowly: mass-joining is what gets an account limited.
            await asyncio.sleep(random.uniform(40, 90))
    finally:
        await client.disconnect()


async def _check():
    from telethon import TelegramClient
    client = TelegramClient(S.SESSION, int(S.API_ID), S.API_HASH)
    await client.connect()
    try:
        joined = set()
        async for d in client.iter_dialogs():
            if d.is_channel:
                joined |= _handles(d.entity)
        for h in tgsrc.load_channels():
            print(("✅ " if h.lower() in joined else "❌ not joined ") + "@" + h)
    finally:
        await client.disconnect()


def _hazards_now():
    now = time.time()
    for name, fn in hazards.FETCHERS.items():
        try:
            items = fn()
        except Exception as exc:
            print(f"{name}: FAILED {exc}")
            continue
        hits = [it for it in items if it.metrics.get("alert")]
        print(f"{name}: {len(items)} item(s), {len(hits)} would alert")
        for it in hits:
            print("  " + A.hazard_text(it, now).replace("\n", "\n  "))


def _activity(hours: float):
    from modules.radar import activity
    store = Store(S.DB_PATH)
    for line in activity.report(activity.configured(), activity.last_posts(store),
                                time.time(), hours):
        print(line)


def _news_now():
    sites = news.load_sites()
    if not sites:
        print(f"no sites in {S.NEWS_SITES_FILE}")
        return
    for it in news.fetch():
        print(f"{it.source}  {A.ago(time.time() - it.time):>16}  🖼{it.n_photos}  "
              f"{it.text.splitlines()[0][:90]}")


def _x_plan(hours: float):
    """Print when each X account would look over the next `hours` — no requests."""
    tz, _ = xsrc.load_shifts()
    looks = xsrc.simulate(hours)
    if not looks:
        print("X: no account on any shift (x_shifts.json + data/x_cookies_N.txt)")
        return
    by = {}
    for a, t in looks:
        by.setdefault(a, []).append(t)
    for a, ts in sorted(by.items()):
        gaps = [(b - c) / 60 for c, b in zip(ts, ts[1:]) if b - c < 3 * 3600]
        print(f"account {a}: {len(ts)} looks, gaps {min(gaps):.1f}-{max(gaps):.1f} min, "
              f"average {sum(gaps) / len(gaps):.1f}" if gaps else f"account {a}: {len(ts)} looks")
    for a, t in looks:
        print(f"  {dt.datetime.fromtimestamp(t, tz):%a %H:%M:%S}  account {a}")


def _x_check():
    """ONE look per X account now (a real request each) — prints what it found."""
    handles = xsrc.load_handles()
    print(f"watching {len(handles)} accounts in {len(xsrc.queries(handles))} search(es)")
    for a in xsrc.accounts():
        try:
            items = xsrc.check_feed(a, handles)
        except Exception as exc:
            print(f"account {a}: FAILED {type(exc).__name__}: {exc}")
            continue
        vids = sum(1 for it in items if it.has_video)
        print(f"account {a}: OK, {vids} new video + {len(items) - vids} photo tweet(s) "
              f"under {S.X_MAX_AGE_H} h")
        for it in items[:8]:
            old = " [OLD CLIP]" if it.metrics.get("old_clip") else ""
            what = f"{it.duration:.0f}s" if it.has_video else f"{it.n_photos} photo(s)"
            print(f"  {it.source} {what}{old} {it.text[:80]!r}")
        xsrc._seen.clear()      # the next account sees the same feed fresh


def main(argv=None):
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    for noisy in ("httpx", "apscheduler", "telethon.network"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    p = argparse.ArgumentParser(prog="radar")
    p.add_argument("--login", action="store_true")
    p.add_argument("--phone", action="store_true",
                   help="log in with phone number + code instead of scanning a QR")
    p.add_argument("--join", action="store_true")
    p.add_argument("--check", action="store_true")
    p.add_argument("--hazards", action="store_true")
    p.add_argument("--news", action="store_true", help="print what the news feeds give now")
    p.add_argument("--activity", type=float, metavar="HOURS", nargs="?", const=72,
                   help="which watched sources haven't posted for HOURS (default 72)")
    p.add_argument("--x-plan", type=float, metavar="HOURS", nargs="?", const=24,
                   help="show when each X account would look (no requests)")
    p.add_argument("--x-check", action="store_true",
                   help="one real look per X account, printed")
    a = p.parse_args(argv)
    if a.hazards:
        return _hazards_now()
    if a.news:
        return _news_now()
    if a.activity:
        return _activity(a.activity)
    if a.x_plan:
        return _x_plan(a.x_plan)
    if a.x_check:
        return _x_check()
    if a.login or a.join or a.check:
        if not (S.API_ID and S.API_HASH):
            raise SystemExit(f"RADAR_API_ID / RADAR_API_HASH missing in {S.ENV_FILE}")
        coro = _login(not a.phone) if a.login else _join() if a.join else _check()
        return asyncio.run(coro)
    Radar().run()


if __name__ == "__main__":
    sys.exit(main())
