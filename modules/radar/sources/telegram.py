"""Telegram channels via a USER account (bots can't read channels they don't run).

Every post counts: videos (🎬 video alerts) and text / photos / albums (📰
stories).

The pure half: which channels, and a Telethon message -> Item. The live half
(the client, the event handler, joining) is in `modules/radar/main.py`.
"""
import json
import time

from modules.radar import settings as S
from modules.radar.items import Item


def load_channels(path: str | None = None) -> list:
    with open(path or S.CHANNELS_FILE, encoding="utf-8") as fh:
        data = json.load(fh)
    return [c["handle"].lstrip("@") for c in data.get("channels", []) if c.get("handle")]


def _video_info(msg):
    """(is_video, size, duration) — a video upload, a round video or a
    video sent as a file all count; a GIF doesn't."""
    doc = getattr(msg, "document", None) or getattr(msg, "video", None)
    if doc is None:
        return False, 0, 0.0
    mime = (getattr(doc, "mime_type", "") or "").lower()
    duration = 0.0
    is_gif = False
    for attr in getattr(doc, "attributes", []) or []:
        name = type(attr).__name__
        if name == "DocumentAttributeVideo":
            duration = float(getattr(attr, "duration", 0) or 0)
        elif name == "DocumentAttributeAnimated":
            is_gif = True
    if not mime.startswith("video/") or is_gif:
        return False, 0, 0.0
    return True, int(getattr(doc, "size", 0) or 0), duration


def is_photo(msg) -> bool:
    """A photo, or an image sent as a file (not a sticker / GIF)."""
    if getattr(msg, "photo", None) is not None:
        return True
    doc = getattr(msg, "document", None)
    mime = (getattr(doc, "mime_type", "") or "").lower() if doc is not None else ""
    return mime in ("image/jpeg", "image/png", "image/webp") and not any(
        type(a).__name__ == "DocumentAttributeSticker" for a in getattr(doc, "attributes", []) or [])


def to_item(msg, username: str, chat_id: int) -> Item:
    has_video, size, duration = _video_info(msg)
    grouped = getattr(msg, "grouped_id", None)
    date = getattr(msg, "date", None)
    photo = is_photo(msg)
    return Item(
        source=f"tg:@{username}",
        # One album = one item (each part arrives as its own message).
        ext_id=f"g{grouped}" if grouped else str(msg.id),
        time=date.timestamp() if date else time.time(),
        text=getattr(msg, "message", "") or "",
        link=f"https://t.me/{username}/{msg.id}",
        has_video=has_video, media_size=size, duration=duration,
        n_photos=int(photo),
        ref={"chat_id": chat_id, "msg_id": msg.id, "username": username,
             "photo_ids": [msg.id] if photo else []},
    )


def album_item(msgs, username: str, chat_id: int) -> Item:
    """One Item for a post — a single message or every part of an album: the
    video part is the item (video alerts forward it), the photos are all
    counted and their message ids kept (📰 story alerts bring them in), the
    text is whichever part has one."""
    parts = [to_item(m, username, chat_id) for m in msgs]
    base = next((p for p in parts if p.has_video), parts[0])
    if not base.text:
        base.text = next((p.text for p in parts if p.text), "")
    ids = [i for p in parts for i in p.ref["photo_ids"]]
    base.n_photos = len(ids)
    base.ref = dict(base.ref, photo_ids=ids)
    return base
