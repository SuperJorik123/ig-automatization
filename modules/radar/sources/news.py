"""News websites by RSS / Atom — for 📰 story alerts (owner, 2026-11-30).

`news_sites.json` lists the feeds: {"sites": [{"name": "apnews", "url": "…"}]}.
The owner picks the sites; an empty list = news websites off. Each article
is one Item (`news:<name>`, text = title + summary, its picture as the photo),
so it groups with the Telegram / Reddit / X posts about the same event. No
account and no key: a feed is a public file, read every RADAR_NEWS_POLL_S.
Only articles under RADAR_NEWS_MAX_AGE_H are kept, so the first poll after
adding a site doesn't bring a day of back-articles.

Stdlib XML only (no feedparser). Blocking — the radar uses asyncio.to_thread.
"""
import datetime as dt
import email.utils
import html
import json
import logging
import re
import time
import xml.etree.ElementTree as ET

import requests

from modules.radar import settings as S
from modules.radar.items import Item

log = logging.getLogger(__name__)

_TAG = re.compile(r"<[^>]+>")
_ATOM = "{http://www.w3.org/2005/Atom}"
_MEDIA = "{http://search.yahoo.com/mrss/}"


def load_sites(path: str | None = None) -> list:
    try:
        with open(path or S.NEWS_SITES_FILE, encoding="utf-8") as fh:
            data = json.load(fh)
    except FileNotFoundError:
        return []
    return [{"name": re.sub(r"[^\w.-]", "", str(s["name"]))[:40], "url": s["url"]}
            for s in data.get("sites", []) if s.get("name") and s.get("url")]


def enabled() -> bool:
    return bool(load_sites())


def _plain(s) -> str:
    return " ".join(html.unescape(_TAG.sub(" ", s or "")).split())


def _when(s) -> float:
    s = (s or "").strip()
    if not s:
        return 0.0
    try:
        d = email.utils.parsedate_to_datetime(s)          # RSS: RFC 822
    except (TypeError, ValueError):
        try:
            d = dt.datetime.fromisoformat(s.replace("Z", "+00:00"))   # Atom: ISO 8601
        except ValueError:
            return 0.0
    if d.tzinfo is None:
        d = d.replace(tzinfo=dt.timezone.utc)
    return d.timestamp()


def _image(el) -> str:
    """media:content / media:thumbnail / an image enclosure — the biggest given."""
    best, best_w = "", -1
    for tag in (_MEDIA + "content", _MEDIA + "thumbnail"):
        for m in el.iter(tag):
            url = m.get("url") or ""
            kind = (m.get("medium") or m.get("type") or "image").lower()
            if not url.startswith("https://") or "image" not in kind:
                continue
            try:
                w = int(m.get("width") or 0)
            except ValueError:
                w = 0
            if w > best_w:
                best, best_w = url, w
    if best:
        return best
    for enc in list(el.iter("enclosure")) + [l for l in el.iter(_ATOM + "link")
                                             if l.get("rel") == "enclosure"]:
        url = enc.get("url") or enc.get("href") or ""
        if url.startswith("https://") and (enc.get("type") or "").startswith("image/"):
            return url
    return ""


def _text(el, *names) -> str:
    for n in names:
        found = el.find(n)
        if found is not None and (found.text or "").strip():
            return found.text
    return ""


def parse(xml: bytes | str, site: str, now: float | None = None) -> list:
    """Articles under NEWS_MAX_AGE_H as Items; [] for an unreadable feed."""
    now = now or time.time()
    try:
        root = ET.fromstring(xml)
    except ET.ParseError as exc:
        log.warning("news feed %s unreadable: %s", site, exc)
        return []
    entries = list(root.iter("item")) or list(root.iter(_ATOM + "entry"))
    out = []
    for e in entries:
        title = _plain(_text(e, "title", _ATOM + "title"))
        link = _text(e, "link").strip()
        if not link:
            for l in e.iter(_ATOM + "link"):
                if l.get("rel", "alternate") == "alternate" and l.get("href"):
                    link = l.get("href")
                    break
        when = _when(_text(e, "pubDate", _ATOM + "published", _ATOM + "updated",
                           "{http://purl.org/dc/elements/1.1/}date"))
        if not title or not when or now - when > S.NEWS_MAX_AGE_H * 3600 or when > now + 600:
            continue
        summary = _plain(_text(e, "description", _ATOM + "summary", _ATOM + "content"))
        guid = (_text(e, "guid", _ATOM + "id") or link or title).strip()
        img = _image(e)
        out.append(Item(
            source=f"news:{site}",
            ext_id=guid[:300],
            time=when,
            text=(title + ("\n" + summary[:600] if summary and summary != title else "")),
            link=link if link.startswith("http") else "",
            n_photos=int(bool(img)),
            ref={"photo_urls": [img] if img else []},
        ))
    return out


def fetch(now: float | None = None) -> list:
    """Every site's fresh articles. A failing site is skipped (logged); all
    failing raises — the caller counts failures."""
    sites = load_sites()
    out, errors = [], []
    for site in sites:
        try:
            r = requests.get(site["url"], headers={"User-Agent": S.USER_AGENT}, timeout=30)
            r.raise_for_status()
            out += parse(r.content, site["name"], now)
        except Exception as exc:
            errors.append(f"{site['name']}: {exc}")
    if sites and len(errors) == len(sites):
        raise RuntimeError("every news site failed — " + errors[0])
    for e in errors:
        log.warning("news site %s", e)
    return out
