"""Radar X source (modules/radar/sources/x.py) — offline: no X requests."""
import datetime as dt
import json
import os
import random
import statistics
from zoneinfo import ZoneInfo

import pytest

from modules.radar import alert as A, settings as S
from modules.radar.sources import x

TZ = ZoneInfo("Europe/Chisinau")
SHIFTS = [x.Shift(dt.time(17), dt.time(5), ["1", "2"]), x.Shift(dt.time(5), dt.time(17), [])]
NOW = dt.datetime(2026, 11, 27, 12, 0, tzinfo=TZ).timestamp()   # noon: off shift


@pytest.fixture
def xdir(tmp_path, monkeypatch):
    monkeypatch.setattr(S, "DATA_DIR", str(tmp_path))
    shifts = tmp_path / "x_shifts.json"
    shifts.write_text(json.dumps({"timezone": "Europe/Chisinau", "shifts": [
        {"from": "17:00", "to": "05:00", "accounts": ["1", "2"]},
        {"from": "05:00", "to": "17:00", "accounts": ["3"]}]}))
    monkeypatch.setattr(S, "X_SHIFTS_FILE", str(shifts))
    handles = tmp_path / "x_accounts.json"
    handles.write_text(json.dumps({"accounts": [{"handle": "visegrad24"}, {"handle": "@ClashReport"},
                                                {"handle": "visegrad24"}]}))
    monkeypatch.setattr(S, "X_ACCOUNTS_FILE", str(handles))
    for n in ("1", "2"):                       # 3 has no cookie file
        (tmp_path / f"x_cookies_{n}.txt").write_text("# Netscape HTTP Cookie File\n")
    return tmp_path


# --- config -------------------------------------------------------------------------
def test_config_files(xdir):
    tz, shifts = x.load_shifts()
    assert str(tz) == "Europe/Chisinau" and shifts[0].start == dt.time(17)
    assert x.accounts() == ["1", "2"]                # 3: no cookie file, left out
    assert x.load_handles() == ["visegrad24", "ClashReport"]
    assert x.enabled()


def test_queries_split_when_long():
    hs = [f"account{i:02d}" for i in range(40)]
    qs = x.queries(hs)
    assert len(qs) > 1 and all(len(q) <= x.QUERY_MAX_CHARS for q in qs)
    assert all(q.endswith("filter:native_video") for q in qs)
    assert sum(q.count("from:") for q in qs) == 40
    assert x.queries(["a", "b"]) == ["(from:a OR from:b) filter:native_video"]


def test_overnight_window_ends_next_day():
    around = dt.datetime(2026, 11, 27, 20, 0, tzinfo=TZ)
    w = [(s, e) for s, e in x.windows(SHIFTS, "1", TZ, around) if s <= around < e]
    assert w and w[0][0].hour == 17 and w[0][1] == dt.datetime(2026, 11, 28, 5, 0, tzinfo=TZ)
    assert x.windows(SHIFTS, "9", TZ, around) == []


# --- rhythm ---------------------------------------------------------------------------
def _looks(seed, hours=24 * 7, found=lambda i: 0):
    r = x.Rhythm("1", rng=random.Random(seed))
    t = r.plan(SHIFTS, TZ, NOW)
    out, i = [], 0
    while t and t < NOW + hours * 3600:
        out.append((t, r.window))
        t = r.plan(SHIFTS, TZ, t, found(i))
        i += 1
    return out


def test_looks_only_on_shift_with_soft_edges():
    for t, (start, end) in _looks(1):
        assert start <= t < end
        local = dt.datetime.fromtimestamp(t, TZ)
        mins = local.hour * 60 + local.minute
        assert mins >= 17 * 60 - 15 or mins <= 5 * 60 + 15      # 16:45 .. 05:15


def test_gaps_are_human_around_twelve_minutes():
    gaps = []
    for seed in range(5):
        ts = [t for t, _ in _looks(seed)]
        gaps += [(b - a) / 60 for a, b in zip(ts, ts[1:]) if b - a < 3600 * 3]
    normal = [g for g in gaps if g <= x.GAP_MAX]               # breaks are longer
    assert min(normal) >= x.GAP_MIN
    assert 9 <= statistics.mean(normal) <= 15
    assert statistics.pstdev(normal) > 4                       # not a fixed beat
    from collections import Counter
    top = Counter(round(g * 60) for g in normal if x.GAP_MIN < g < x.GAP_MAX).most_common(1)[0][1]
    assert top <= len(normal) * 0.01                        # no repeating beat
    pinned = sum(1 for g in normal if g in (x.GAP_MIN, x.GAP_MAX))
    assert pinned < len(normal) * 0.05                      # the clamps rarely bite
    assert any(g >= 30 for g in gaps)                          # breaks happen


def test_two_accounts_have_different_paces():
    a = x.Rhythm("1", rng=random.Random(1))
    b = x.Rhythm("2", rng=random.Random(2))
    assert a.pace != b.pace and all(x.PERSONA[0] <= p <= x.PERSONA[1] for p in (a.pace, b.pace))


def test_burst_after_many_new_videos():
    r = x.Rhythm("1", rng=random.Random(3))
    start = r.plan(SHIFTS, TZ, NOW)
    t = start + 3600
    r.breaks = []
    nxt = r.plan(SHIFTS, TZ, t, found_new=S.X_BURST_NEW)
    assert (nxt - t) / 60 <= x.BURST_MAX
    assert r.burst_until - t >= x.BURST_LEN[0] * 60


def test_no_shift_means_no_looks():
    r = x.Rhythm("7", rng=random.Random(0))
    assert r.plan(SHIFTS, TZ, NOW) is None


# --- replies ---------------------------------------------------------------------------
def test_check_classifies_errors():
    for status in (401, 403, 429):
        with pytest.raises(x.AccountRefused):
            x.check(status, "")
    with pytest.raises(x.AccountRefused):
        x.check(200, json.dumps({"errors": [{"code": 326, "message": "locked"}]}))
    with pytest.raises(x.QueryGone):
        x.check(404, '{"errors":[{"message":"Query not found"}]}')
    with pytest.raises(RuntimeError):
        x.check(503, "busy")
    assert x.check(200, '{"data": {}}') == {"data": {}}


def _tweet(tid, handle="visegrad24", text="Riot in Paris", ms=None, views=100):
    return {"content": {"__typename": "TimelineTimelineItem", "content": {
        "__typename": "TimelineTweet", "tweet_results": {"result": {
            "__typename": "Tweet", "rest_id": str(tid),
            "core": {"user_results": {"result": {"core": {"screen_name": handle}}}},
            "details": {"full_text": text, "created_at_ms": ms if ms is not None else NOW * 1000},
            "counts": {"favorite_count": 5, "retweet_count": 2},
            "views": {"count": str(views)}}}}}}


def _reply(tweets, cursor="CUR"):
    entries = list(tweets) + [{"content": {"__typename": "TimelineTimelineCursor",
                                           "cursor_type": "Bottom", "value": cursor}}]
    return {"data": {"search_by_raw_query": {"search_timeline": {"timeline": {
        "instructions": [{"__typename": "TimelineAddEntries", "entries": entries}]}}}}}


def test_parse_reply():
    tweets, cursor = x.parse(_reply([_tweet(1, views=22676)]))
    assert cursor == "CUR"
    assert tweets[0] == {"id": "1", "handle": "visegrad24", "text": "Riot in Paris",
                         "time": NOW, "likes": 5, "reposts": 2, "views": 22676}
    assert x.parse({"data": {}}) == ([], None)


def test_snowflake_and_old_clip():
    tid = 2126311472594600219            # 2026-11-27 13:45:34 UTC, per X
    assert dt.datetime.fromtimestamp(x.snowflake_time(tid), dt.timezone.utc).strftime(
        "%Y-%m-%d %H:%M") == "2026-11-27 13:45"
    med = x.embed_media({"mediaDetails": [{"type": "video", "media_url_https":
                         "https://pbs.twimg.com/amplify_video_thumb/2126311405477384192/img/a.jpg",
                         "video_info": {"duration_millis": 71488}}]})
    assert med["duration"] == pytest.approx(71.488) and med["thumb"].endswith("a.jpg")
    tw = {"id": "9", "handle": "h", "text": "t", "time": med["media_time"] + 60,
          "likes": 0, "reposts": 0, "views": 0}
    assert "old_clip" not in x.to_item(tw, med).metrics
    tw["time"] = med["media_time"] + 3 * 86400
    it = x.to_item(tw, med)
    assert it.metrics["old_clip"] == int(med["media_time"])
    assert it.source == "x:h" and it.link == "https://x.com/h/status/9" and it.has_video
    assert x.embed_media({"mediaDetails": [{"type": "photo"}]}) == {}


def test_embed_token_shape():
    tok = x._embed_token("2126311472594600219")
    assert tok and "." not in tok and "0" not in tok


# --- one look ------------------------------------------------------------------------
@pytest.fixture(autouse=True)
def _fresh_seen():
    x._seen.clear()
    yield
    x._seen.clear()


def test_check_feed_new_young_once():
    old = (NOW - (S.X_MAX_AGE_H + 1) * 3600) * 1000
    pages = [_reply([_tweet(1), _tweet(2, ms=old)])]
    calls = []

    def search(sess, q, cursor=None):
        calls.append(cursor)
        return pages[0]

    items = x.check_feed("1", ["visegrad24"], now=NOW, search_fn=search,
                         media_fn=lambda tid: {}, pause=lambda s: None)
    assert [i.ext_id for i in items] == ["1"]                 # the old one dropped
    assert calls == [None]                                    # not all new -> no scroll
    again = x.check_feed("2", ["visegrad24"], now=NOW + 60, search_fn=search,
                         media_fn=lambda tid: {}, pause=lambda s: None)
    assert again == []                                        # the other account: already seen


def test_check_feed_scrolls_once_when_everything_was_new():
    calls = []

    def search(sess, q, cursor=None):
        calls.append(cursor)
        return _reply([_tweet(3)]) if cursor is None else _reply([_tweet(4)], cursor="C2")

    items = x.check_feed("1", ["a"], now=NOW, search_fn=search,
                         media_fn=lambda tid: {"thumb": "https://t/x.jpg"}, pause=lambda s: None)
    assert calls == [None, "CUR"]
    assert {i.ext_id for i in items} == {"3", "4"} and items[0].thumb == "https://t/x.jpg"


# --- the shift manager ------------------------------------------------------------------
def test_watch_refused_rests_until_cookies_reexported(xdir):
    w = x.Watch(random.Random(5))
    w.reload(NOW)
    assert set(w.rhythms) == {"1", "2"}
    r = w.rhythms["1"]
    t = r.next_at
    assert w.due(t - 1) == [] or "1" not in w.due(t - 1)
    assert "1" in w.due(t)
    w.refused("1", t, "X answered 403")
    assert "refused spare account 1" in w.notices.pop()
    assert "1" not in w.due(t + 3600)
    path = x.cookie_file("1")
    os.utime(path, (t + 99, t + 99))                          # re-exported
    w.due(t + 3600)
    assert not r.refused_until and "new cookies" in w.notices.pop()
    assert any("X 1" in line for line in w.status(t + 3600))


def test_simulate_no_requests(xdir):
    looks = x.simulate(24, start=NOW, seed=1)
    assert {a for a, _ in looks} == {"1", "2"}
    per = {a: sum(1 for b, _ in looks if b == a) for a in ("1", "2")}
    assert all(35 <= n <= 80 for n in per.values())           # ~12 h / ~12 min each


# --- alert text --------------------------------------------------------------------------
def test_alert_names_x_and_flags_old_clip():
    assert A._source_name("x:visegrad24") == "@visegrad24"
    item = {"source": "x:visegrad24", "link": "https://x.com/visegrad24/status/1",
            "time": NOW, "has_video": 1, "text": "Riot",
            "metrics": json.dumps({"old_clip": int(NOW - 5 * 86400)})}
    inc = {"category": "unrest", "place": "Paris", "country": "France", "title": "Riot",
           "english": "", "graphic": 0, "score": 80, "sent": 0, "watch": 0, "ignored": ""}
    text = A.incident_text(inc, [item], NOW)
    assert "@visegrad24" in text and "📼 old clip" in text
