"""Offline: /who — who sent a post in, who made it go, and the report."""

import asyncio
import datetime as dt
import types

from shared import config

_STUBS = {
    "NEWS_BOT_TOKEN": "test:token",
    "TELEGRAM_CHAT_ID": "-100123",
    "TG_DESTINATIONS": [{"chat_id": "@somewhere", "lang": ""}],
}
_saved = {k: getattr(config, k) for k in _STUBS}
for _k, _v in _STUBS.items():
    if not getattr(config, _k):
        setattr(config, _k, _v)
from modules.telegram import news_bot, schedule, who  # noqa: E402
for _k, _v in _saved.items():
    setattr(config, _k, _v)

UTC = dt.timezone.utc
ANNA = {"id": 1, "name": "@anna"}
BOB = {"id": 2, "name": "Bob Smith"}


def _user(uid, username=None, first="", last=""):
    return types.SimpleNamespace(id=uid, username=username, first_name=first,
                                 last_name=last)


# --- person ---------------------------------------------------------------

def test_person_prefers_the_username_then_the_full_name():
    assert who.person(_user(1, "anna")) == ANNA
    assert who.person(_user(2, None, "Bob", "Smith")) == BOB
    assert who.person(_user(3)) == {"id": 3, "name": "3"}
    assert who.person(None) is None


def test_an_anonymous_admin_is_the_group_itself():
    chat = types.SimpleNamespace(id=-100, title="Newsroom")
    assert who.person(_user(1087968824, "GroupAnonymousBot"), chat) == {
        "id": -100, "name": "Newsroom"}


# --- the store ------------------------------------------------------------

def test_publish_log_round_trip_with_ig_views_from_the_reel_log(store):
    store.log_publish("ig", "alpha_ig", brand="alpha", media_id="m1",
                      submitter=BOB, publisher=ANNA, headline="Big news")
    store.log_publish("tw", "alpha_x", brand="alpha", publisher=ANNA,
                      scheduled=True, bundle_id=4)
    store.log_reel("k", "alpha", "alpha_ig", "m1")
    rid = store.reels_since(dt.datetime(2000, 1, 1, tzinfo=UTC))[0]["id"]
    store.save_insights(rid, "24h", {"views": 1500}, None)

    ig, tw = store.publishes_since(dt.datetime(2000, 1, 1, tzinfo=UTC))
    assert (ig["publisher_name"], ig["submitter_name"], ig["views"],
            ig["headline"]) == ("@anna", "Bob Smith", 1500, "Big news")
    assert (tw["views"], tw["scheduled"], tw["bundle_id"],
            tw["submitter_id"]) == (None, 1, 4, None)

    store.save_insights(rid, "72h", {"views": 4000}, None)
    assert store.publishes_since(
        dt.datetime(2000, 1, 1, tzinfo=UTC))[0]["views"] == 4000


def test_publishes_since_leaves_older_rows_out(store):
    store.log_publish("ig", "a", brand="a", publisher=ANNA)
    with store._conn() as c:
        c.execute("UPDATE publish_log SET posted_at='2000-01-01T00:00:00+00:00'")
    store.log_publish("ig", "b", brand="b", publisher=ANNA)
    rows = store.publishes_since(dt.datetime.now(UTC) - dt.timedelta(hours=1))
    assert [r["brand"] for r in rows] == ["b"]


# --- which taps count as publishing ---------------------------------------

def test_only_the_taps_that_make_it_go_credit_the_publisher():
    for verb in ("publish", "us", "at:1800000000", "w:now", "w:us", "w:+3600"):
        assert news_bot._commits(verb), verb
    for verb in ("w:go", "go", "p:0", "sched", "cancel", "edit", "when"):
        assert not news_bot._commits(verb), verb


def test_schedule_payload_keeps_both_people():
    brand = {"name": "alpha", "ig": "alpha_ig"}
    render = {"brand": brand, "path": "x.mp4", "headline": "h", "kind": "video"}
    state = {"renders": [render],
             "platforms": [{"platform": "ig", "label": "IG", "renders": [render]}],
             "sel_platforms": {0}, "submitter": BOB, "publisher": ANNA}
    back, _ = schedule.from_payload(schedule.to_payload(state), [brand])
    assert (back["submitter"], back["publisher"]) == (BOB, ANNA)


# --- the publish loop records what went out --------------------------------

class _Msg:
    message_id = 77

    def __init__(self):
        self.edits = []

    async def edit_text(self, text, reply_markup=None):
        self.edits.append(text)


def test_each_published_pair_is_logged_and_a_failed_one_is_not(store, monkeypatch):
    brand = {"name": "alpha", "ig": "alpha_ig", "tw": "alpha_x", "logo": "x"}
    render = {"brand": brand, "path": "r.mp4", "headline": "Big news",
              "kind": "video"}
    state = {"text": "Big news", "renders": [render], "files": [],
             "platforms": [{"platform": "ig", "label": "IG", "renders": [render]},
                           {"platform": "tw", "label": "X", "renders": [render]}],
             "sel_platforms": {0, 1}, "submitter": BOB, "publisher": ANNA}

    async def no_captions(*a, **k):
        return {}

    monkeypatch.setattr(news_bot, "_ig_captions", no_captions)
    monkeypatch.setattr(news_bot.public_media, "expose",
                        lambda p: ("https://h/x.mp4", lambda: None))
    monkeypatch.setattr(news_bot.ig_graph, "publish_reel",
                        lambda url, cap, acc: {"status": "success", "id": "m9"})
    monkeypatch.setattr(news_bot.ig_graph, "followers", lambda a: 10)
    from modules.twitter import poster as tw_poster
    monkeypatch.setattr(tw_poster, "post_media",
                        lambda *a: {"status": "failed", "error": "nope"})

    asyncio.run(news_bot._publish_pairs(_Msg(), None, state))
    (row,) = store.publishes_since(dt.datetime(2000, 1, 1, tzinfo=UTC))
    assert (row["platform"], row["brand"], row["account"], row["media_id"],
            row["publisher_name"], row["submitter_name"], row["scheduled"]) == (
        "ig", "alpha", "alpha_ig", "m9", "@anna", "Bob Smith", 0)


# --- the report -----------------------------------------------------------

def _row(platform, brand, publisher, submitter=None, views=None,
         at="2026-11-28T15:00:00+00:00"):
    pub, sub = publisher or {}, submitter or {}
    return {"posted_at": at, "platform": platform, "brand": brand,
            "account": brand + "_acc", "views": views,
            "publisher_id": pub.get("id"), "publisher_name": pub.get("name"),
            "submitter_id": sub.get("id"), "submitter_name": sub.get("name")}


def test_render_counts_people_platforms_times_and_accounts():
    rows = [_row("ig", "alpha", ANNA, BOB, views=1000),
            _row("ig", "beta", ANNA, ANNA, views=3000),
            _row("tw", "alpha", ANNA, BOB),
            _row("fb", "beta", BOB, BOB, at="2026-11-28T03:00:00+00:00")]
    text = "\n".join(who.render(rows, dt.datetime(2026, 11, 28, 18, tzinfo=UTC), 24))
    assert "4 posts · 2 people" in text
    assert "Most posts: <b>@anna</b> (3)" in text
    assert "Best IG average: <b>@anna</b> (2K views a reel)" in text
    # @anna: 3 published (IG 2, X 1), sent 1, 4K views
    anna = next(l for l in text.splitlines() if l.startswith("@anna "))
    assert anna.split()[:2] == ["@anna", "3"] and anna.split()[-1] == "4K"
    assert "<b>@anna</b>: alpha 2, beta 1" in text
    # 15:00 UTC = 17:00 Chisinau (12-18), 03:00 UTC = 05:00 (00-06)
    assert "When" in text


def test_unknown_people_are_named_and_explained():
    text = "\n".join(who.render([_row("ig", "alpha", None)]))
    assert "unknown" in text and "before /who started" in text


def test_nothing_in_the_window():
    (page,) = who.render([], hours=24)
    assert "Nothing was published" in page
