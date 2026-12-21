"""
modules/telegram/mtproto.py — big-file transfers through a Telethon USER client.

Why this exists: the HTTP Bot API refuses `getFile` above 20 MB and `sendFile`
above 50 MB, so a clip you upload into the control group by hand could not be
pulled onto disk for the YouTube leg or for branding. Your own account has no
such ceiling (2 GB, 4 GB with Premium) and the collector already proves the
MTProto path works — this module reuses the same credentials to fetch the
ORIGINAL message and download it whole.

file_id vs message id: a Bot-API `file_id` is meaningless to a user client (the
access hashes are per-account), so the bot records `chat_id` + `msg_id` when the
message arrives and this module re-fetches the message from there. That also
means the account must be a member of the chat — it is, it's your control group.

Session: its own file. A Telethon session is a SQLite database that cannot be
shared by two live processes, and collector.py holds `collector.session`. One
login, once, by QR — scanned from a phone already signed in to the account:

    py modules/telegram/mtproto.py --login

Login is QR ONLY (owner, 2026-12-21): the phone-number + code path is gone.
Telegram delivers codes in the app rather than by SMS and often where nobody
finds them; the QR is approved straight from Settings -> Devices.

Everything degrades gracefully. No credentials, no session, or a failed
download and `ensure_ready()` returns False — the caller falls back to the Bot
API's 20 MB path and says so in the group.
"""

import asyncio
import collections
import logging
import os
import sys

# Make the repo root importable so `from shared` resolves when run directly
# (`py modules/telegram/mtproto.py --login`).
_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from telethon import TelegramClient  # noqa: E402
from telethon.tl.types import DocumentAttributeVideo  # noqa: E402

from shared import config  # noqa: E402

log = logging.getLogger("mtproto")

SESSION = os.path.join(config.TG_DATA_DIR, "bigfile.session")

# One client per process, created lazily inside the running loop (Telethon binds
# to the loop it is constructed on). _ready is tri-state: None = never tried.
_client = None
_ready = None
_lock = asyncio.Lock()
_self_id = None

# Everything this client has posted, as (chat_id, msg_id). The bot polls the
# same control group, so a preview sent from the user account arrives at
# news_bot.on_message like any other post — and would open a second picker for
# the render we just made. send_video() records here; on_message skips what it
# finds. Bounded: only the last few sends can still be in flight.
_sent = collections.deque(maxlen=256)


def self_id():
    """The user client's own account id, or None until ensure_ready() runs.

    Used to recognise our own messages in the race where the bot's getUpdates
    delivers one before send_file() has returned its id."""
    return _self_id


def sent_by_us(chat_id: int, msg_id: int) -> bool:
    """True for a message this process sent through the user client."""
    return (int(chat_id), int(msg_id)) in _sent


def human_size(n: int) -> str:
    """Size for operator-facing messages: MB up to a gigabyte, then GB."""
    mb = n / 1024 / 1024
    return f"{mb / 1024:.1f} GB" if mb >= 1024 else f"{mb:.0f} MB"


def is_configured() -> bool:
    """True when .env has the MTProto credentials and big files are enabled.

    Says nothing about whether the session is logged in — that needs a
    connection, which is `ensure_ready()`'s job."""
    return bool(
        config.TG_BIG_FILES and config.TELEGRAM_API_ID and config.TELEGRAM_API_HASH
    )


def unavailable_reason() -> str:
    """Why big-file transfer is off, phrased for the control group."""
    if not config.TG_BIG_FILES:
        return "big-file transfer is disabled (TG_BIG_FILES=0 in .env)"
    if not (config.TELEGRAM_API_ID and config.TELEGRAM_API_HASH):
        return ("TELEGRAM_API_ID / TELEGRAM_API_HASH missing in .env "
                "(get them at my.telegram.org)")
    return ("not logged in — run `py modules/telegram/mtproto.py --login` once "
            "and scan the QR (Telegram → Settings → Devices → Link Desktop Device)")


async def ensure_ready() -> bool:
    """Connect the user client and confirm it's authorised. Cached: the first
    call pays the connection, later ones are free. Never raises — a dead
    network here must only cost the caller its big-file path, not the post."""
    global _client, _ready, _self_id
    if _ready is not None:
        return _ready
    async with _lock:
        if _ready is not None:  # another coroutine won the race
            return _ready
        if not is_configured():
            log.info("big-file transfer off: %s", unavailable_reason())
            _ready = False
            return False
        try:
            os.makedirs(config.TG_DATA_DIR, exist_ok=True)
            client = TelegramClient(
                SESSION, int(config.TELEGRAM_API_ID), config.TELEGRAM_API_HASH
            )
            await client.connect()
            if not await client.is_user_authorized():
                await client.disconnect()
                log.warning("big-file transfer off: %s", unavailable_reason())
                _ready = False
                return False
            # Populates the entity cache. Without it, resolving the control
            # group by its numeric id can fail with "could not find the input
            # entity" on a session that has never seen the chat.
            await client.get_dialogs()
            _client, _ready = client, True
            me = await client.get_me()
            _self_id = getattr(me, "id", None)
            log.info("big-file transfer ready as @%s (up to 2 GB)",
                     getattr(me, "username", None) or me.id)
            return True
        except Exception as exc:  # bad credentials, no network, corrupt session
            log.warning("big-file transfer unavailable: %s", exc)
            _ready = False
            return False


async def close() -> None:
    """Disconnect on shutdown so the session file is released cleanly."""
    global _client, _ready
    if _client is not None:
        try:
            await _client.disconnect()
        except Exception:
            pass
    _client, _ready = None, None


def _progress_logger(label: str, total: int):
    """Log every 10% — a multi-hundred-MB download is otherwise silent for
    minutes and looks like a hang in the terminal."""
    state = {"mark": 0}

    def cb(received: int, expected: int) -> None:
        expected = expected or total
        if not expected:
            return
        pct = int(received * 100 / expected)
        if pct >= state["mark"]:
            log.info("%s %d%% (%s / %s)", label, pct,
                     human_size(received), human_size(expected))
            state["mark"] = (pct // 10 + 1) * 10

    return cb


async def download(chat_id: int, msg_id: int, dest_stem: str) -> str:
    """Download the media of one message to disk and return the real path.

    `dest_stem` is a path WITHOUT an extension — Telethon appends the source's
    own one (.mp4/.mov/…), so nothing gets mislabelled. Raises if the client
    isn't ready, the message is gone, or it carries no media."""
    if not await ensure_ready():
        raise RuntimeError(unavailable_reason())
    msg = await _client.get_messages(chat_id, ids=msg_id)
    if msg is None:
        raise RuntimeError(f"message {msg_id} not found in chat {chat_id}")
    if not msg.media:
        raise RuntimeError(f"message {msg_id} carries no media")
    size = getattr(getattr(msg, "document", None), "size", 0) or 0
    log.info("downloading %s from %s/%s", human_size(size) if size else "media",
             chat_id, msg_id)
    path = await msg.download_media(
        file=dest_stem, progress_callback=_progress_logger("download", size)
    )
    if not path:
        raise RuntimeError("download produced no file")
    return path


async def send_video(chat_id: int, path: str, caption: str,
                     width: int = 0, height: int = 0, duration: int = 0):
    """Send a video the Bot API is too small to carry (>50 MB). Comes from your
    account rather than the bot — the only visible difference in the group."""
    if not await ensure_ready():
        raise RuntimeError(unavailable_reason())
    attrs = None
    if width and height:
        # Without explicit dimensions Telegram sizes the inline player from
        # defaults and plays the clip squashed.
        attrs = [DocumentAttributeVideo(duration=int(duration), w=int(width),
                                        h=int(height), supports_streaming=True)]
    total = os.path.getsize(path)
    sent = await _client.send_file(
        chat_id, path, caption=caption, attributes=attrs,
        supports_streaming=True,
        progress_callback=_progress_logger("upload", total),
    )
    # Remember it here rather than at the call site: a caller that forgets
    # gets the bot re-picking its own preview as a fresh news post.
    if getattr(sent, "id", None) is not None:
        _sent.append((int(chat_id), int(sent.id)))
    return sent


# --------------------------------------------------------------------------- #
# One-time login (--login)                                                    #
# --------------------------------------------------------------------------- #

def _print_qr(url: str) -> None:
    """Draw the login token as a QR in the terminal. `qrcode` is an optional
    dependency — without it the raw tg:// URL is still printed, which some
    desktop clients accept when opened directly."""
    try:
        import qrcode
    except ImportError:
        print("(pip install qrcode to see a scannable QR here)")
        print(url)
        return
    q = qrcode.QRCode(border=1)
    q.add_data(url)
    q.make(fit=True)
    q.print_ascii(invert=True)


async def _qr_login(client) -> None:
    """Log in by scanning a QR with an already-signed-in Telegram app — no
    code, no SMS. This is the way in when in-app codes never surface: the
    phone approves the session directly instead of relaying five digits.

    The token expires in well under a minute, so it is redrawn in a loop until
    it's scanned or the operator gives up."""
    from getpass import getpass

    from telethon import errors

    qr = await client.qr_login()
    print("\nOn your phone: Telegram → Settings → Devices → "
          "\"Link Desktop Device\", then scan this:\n")
    while True:
        _print_qr(qr.url)
        print("waiting for the scan … (Ctrl+C to give up)")
        try:
            await qr.wait(30)
            return
        except asyncio.TimeoutError:
            await qr.recreate()
            print("\n(token expired — here's a fresh one)\n")
        except errors.SessionPasswordNeededError:
            await client.sign_in(password=getpass("2FA password: "))
            return


async def _login_async() -> None:
    """QR login with a proper teardown. The old `with client:` form left
    Telethon's loops running into a closed event loop on any failure, which is
    what buried the real error under pages of asyncio noise."""
    os.makedirs(config.TG_DATA_DIR, exist_ok=True)
    client = TelegramClient(SESSION, int(config.TELEGRAM_API_ID),
                            config.TELEGRAM_API_HASH)
    try:
        await client.connect()
        if await client.is_user_authorized():
            me = await client.get_me()
            print(f"already logged in as @{getattr(me, 'username', None) or me.id}"
                  f" — nothing to do ({SESSION})")
            return
        await _qr_login(client)
        me = await client.get_me()
        print(f"✅ logged in as @{getattr(me, 'username', None) or me.id} — "
              f"session saved to {SESSION}")
        print("news_bot.py can now download and send files up to 2 GB.")
    finally:
        # Always tear the client down on the SAME loop that built it.
        try:
            await client.disconnect()
        except Exception:
            pass


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s")
    if "--login" not in sys.argv:
        raise SystemExit(
            "usage: py modules/telegram/mtproto.py --login\n"
            "  draws a QR — scan it on a phone signed in to the account:\n"
            "  Telegram → Settings → Devices → Link Desktop Device.")
    if not (config.TELEGRAM_API_ID and config.TELEGRAM_API_HASH):
        raise SystemExit("TELEGRAM_API_ID / TELEGRAM_API_HASH missing in .env "
                         "(get them at my.telegram.org)")
    try:
        asyncio.run(_login_async())
    except KeyboardInterrupt:
        print("\naborted — nothing was saved")
