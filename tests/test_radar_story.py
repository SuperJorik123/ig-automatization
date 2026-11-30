"""📰 Radar story alerts (modules/radar/story.py + pipeline.check_stories) and the
sources' photo / news additions — offline: no Telegram, OpenRouter or feeds."""
import asyncio
import json
import sqlite3

import pytest

from modules.radar import alert as A, settings as S, story as ST
from modules.radar.items import Item
from modules.radar.pipeline import Pipeline
from modules.radar.sources import news, reddit, telegram as tgsrc, x
from modules.radar.store import Store

NOW = 1_800_000_000.0


def run(coro):
    return asyncio.run(coro)


class Clock:
    def __init__(self, t=NOW):
        self.t = t

    def __call__(self):
        return self.t


class FakeNotifier:
    def __init__(self):
        self.alerts, self.stories, self.story_updates, self.texts = [], [], [], []
        self._id = 500

    async def alert(self, inc, items, video):
        self._id += 1
        self.alerts.append(inc["id"])
        return self._id

    async def update(self, *a):
        pass

    async def story(self, inc, items, label):
        self._id += 1
        self.stories.append((inc["id"], label["title"], len(items)))
        return self._id, [i["id"] for i in items if i["n_photos"]]

    async def story_update(self, inc, items, label, note, new_photos):
        self.story_updates.append((inc["id"], note, [i["id"] for i in new_photos]))
        return [i["id"] for i in new_photos]

    async def text(self, html):
        self.texts.append(html)
        return 1


def _story_label(worth=88, **kw):
    lab = {"why_it_matters": "Ends overtime pay for 20 million workers", "story": True,
           "topic": "law", "us": True, "title": "New law ends overtime pay",
           "facts": [{"fact": "Signed today", "source": "BNONews"}], "story_worthy": worth}
    lab.update(kw)
    return lab


@pytest.fixture
def env(monkeypatch):
    monkeypatch.setattr(S, "STORIES", "on")
    monkeypatch.setattr(S, "STORY_AI_MAX_PER_DAY", 100)
    monkeypatch.setattr(S, "STORY_MIN", 80)
    monkeypatch.setattr(S, "STORY_FRESH_H", 3)
    monkeypatch.setattr(S, "STORY_EXCEPTIONAL", 90)
    monkeypatch.setattr(S, "STORY_MAX_AGE_H", 48)
    monkeypatch.setattr(S, "STORY_RECHECK_M", 30)
    monkeypatch.setattr(S, "STORY_SEARCH_TOPICS", {"politics", "law", "economy"})
    monkeypatch.setattr(S, "AI_MAX_PER_DAY", 100)
    monkeypatch.setattr(S, "MAX_PER_HOUR", 0)
    clock = Clock()
    calls = {"triage": [], "check": []}
    state = {"keep": "all", "label": _story_label()}

    def triager(entries):
        calls["triage"].append([e[0] for e in entries])
        if state["keep"] is None:
            return None
        ids = [e[0] for e in entries] if state["keep"] == "all" else state["keep"]
        return {i: "law" for i in ids}

    def checker(blocks, images, online):
        calls["check"].append({"blocks": blocks, "online": online, "images": images})
        return state["label"]

    def labeler(text, thumb, source):
        return None

    note = FakeNotifier()
    pipe = Pipeline(Store(":memory:"), note, labeler=labeler, clock=clock,
                    triager=triager, checker=checker)
    return pipe, note, clock, calls, state


def _post(ext, text, chan="BNONews", t=NOW - 600, photos=0, video=False):
    return Item(source=f"tg:@{chan}", ext_id=ext, time=t, text=text,
                link=f"https://t.me/{chan}/{ext}", has_video=video,
                media_size=5_000_000 if video else 0, n_photos=photos,
                ref={"chat_id": -1, "msg_id": int(ext), "photo_ids": list(range(photos))})


# --- the flow -----------------------------------------------------------------------
def test_text_story_is_triaged_checked_and_alerted_once(env):
    pipe, note, clock, calls, _ = env
    run(pipe.ingest(_post("1", "President signs overtime bill into law tonight", photos=2)))
    run(pipe.ingest(_post("2", "Albania parliament elects new speaker", chan="balkans")))
    assert sorted(run(pipe.check_stories())) == [1, 2]   # the fake checker passes both
    assert len(calls["triage"]) == 1 and sorted(calls["triage"][0]) == [1, 2]  # ONE batch
    assert note.stories[0][1] == "New law ends overtime pay"
    assert note.alerts == []                          # no video, no video alert
    # Nothing new: no triage, no check, no second alert.
    run(pipe.check_stories())
    assert len(calls["triage"]) == 1 and len(calls["check"]) == 2 and len(note.stories) == 2


def test_triage_rejects_cost_no_deep_check_until_the_story_grows(env):
    pipe, note, clock, calls, state = env
    state["keep"] = []
    run(pipe.ingest(_post("1", "Senate passes overtime bill vote tonight")))
    run(pipe.check_stories())
    assert calls["check"] == [] and note.stories == []
    run(pipe.check_stories())
    assert len(calls["triage"]) == 1                  # not re-triaged while unchanged
    run(pipe.ingest(_post("2", "Senate passes overtime bill vote", chan="spectatorindex")))
    state["keep"] = "all"
    run(pipe.check_stories())
    assert len(calls["triage"]) == 2 and len(note.stories) == 1


def test_failed_triage_is_retried_next_round(env):
    pipe, note, clock, calls, state = env
    state["keep"] = None
    run(pipe.ingest(_post("1", "Senate passes overtime bill vote tonight")))
    run(pipe.check_stories())
    state["keep"] = "all"
    run(pipe.check_stories())
    assert len(calls["triage"]) == 2 and len(note.stories) == 1


def test_low_story_score_does_not_alert(env):
    pipe, note, clock, calls, state = env
    state["label"] = _story_label(60)
    run(pipe.ingest(_post("1", "Senate passes overtime bill vote tonight")))
    run(pipe.check_stories())
    assert len(calls["check"]) == 1 and note.stories == []


@pytest.mark.parametrize("age_h,worth,alerts", [
    (2, 82, True),       # latest
    (5, 82, False),      # too old for a normal story
    (5, 93, True),       # exceptional: up to 48 h
    (47, 95, True),
])
def test_freshness_gate(env, age_h, worth, alerts):
    pipe, note, clock, calls, state = env
    state["label"] = _story_label(worth)
    run(pipe.ingest(_post("1", "Senate passes overtime bill vote", t=NOW - age_h * 3600)))
    run(pipe.check_stories())
    assert bool(note.stories) is alerts


def test_older_than_max_age_is_never_even_triaged(env):
    pipe, note, clock, calls, state = env
    run(pipe.ingest(_post("1", "Senate passes overtime bill vote", t=NOW - 50 * 3600)))
    run(pipe.check_stories())
    assert calls["triage"] == []


def test_law_and_politics_stories_search_the_web_others_dont(env):
    pipe, note, clock, calls, state = env
    pipe.triager = lambda entries: {entries[0][0]: "law", entries[1][0]: "celebrity"}
    run(pipe.ingest(_post("1", "Senate passes overtime bill vote tonight")))
    run(pipe.ingest(_post("2", "Drake accuses Kendrick of lying in new diss", chan="popbase")))
    run(pipe.check_stories())
    assert [c["online"] for c in calls["check"]] == [True, False]


def test_cap_stops_deep_checks_and_tells_the_group_once(env, monkeypatch):
    pipe, note, clock, calls, state = env
    monkeypatch.setattr(S, "STORY_AI_MAX_PER_DAY", 1)
    run(pipe.ingest(_post("1", "Senate passes overtime bill vote tonight")))
    run(pipe.ingest(_post("2", "Drake accuses Kendrick of lying in new diss", chan="popbase")))
    run(pipe.ingest(_post("3", "Fed raises interest rates by a full point", chan="markets")))
    run(pipe.check_stories())
    assert len(calls["check"]) == 1
    assert len(note.texts) == 1 and "cap" in note.texts[0]
    run(pipe.check_stories())
    assert len(note.texts) == 1                       # once a day


def test_a_growing_story_is_rechecked_and_its_alert_updated(env):
    pipe, note, clock, calls, state = env
    run(pipe.ingest(_post("1", "Senate passes overtime bill vote tonight", photos=1)))
    run(pipe.check_stories())
    assert len(note.stories) == 1
    run(pipe.ingest(_post("2", "Senate passes overtime bill vote", chan="spectatorindex", photos=3)))
    run(pipe.check_stories())
    assert note.story_updates == []                   # within RECHECK_M: waits
    clock.t += 31 * 60
    run(pipe.check_stories())
    assert len(calls["check"]) == 2 and len(note.stories) == 1
    inc_id, txt, new_photos = note.story_updates[0]
    assert "2 sources" in txt and new_photos == [2]   # only the new post's photos


def test_dry_run_logs_instead_of_alerting(env, monkeypatch):
    pipe, note, clock, calls, state = env
    monkeypatch.setattr(S, "STORIES", "log")
    run(pipe.ingest(_post("1", "Senate passes overtime bill vote tonight")))
    assert run(pipe.check_stories()) == [1]
    assert note.stories == []
    run(pipe.ingest(_post("2", "Senate passes overtime bill vote", chan="spectatorindex")))
    clock.t += 3600
    run(pipe.check_stories())
    assert len(calls["check"]) == 1                   # a dry-run "alert" isn't re-checked


def test_off_does_nothing(env, monkeypatch):
    pipe, note, clock, calls, state = env
    monkeypatch.setattr(S, "STORIES", "off")
    run(pipe.ingest(_post("1", "Senate passes overtime bill vote tonight")))
    assert run(pipe.check_stories()) == [] and calls["triage"] == []


def test_not_interesting_closes_the_story_only(env):
    pipe, note, clock, calls, state = env
    run(pipe.ingest(_post("1", "Senate passes overtime bill vote tonight")))
    run(pipe.check_stories())
    inc = pipe.on_button("tr", 1, "thin")
    assert inc["story_ignored"] == "thin" and inc["ignored"] == ""
    assert A.story_keyboard(inc) == []
    run(pipe.ingest(_post("2", "Senate passes overtime bill vote", chan="spectatorindex")))
    clock.t += 3600
    run(pipe.check_stories())
    assert len(calls["check"]) == 1


def test_video_incident_can_also_be_a_story(env):
    """Two separate alerts for one event (owner): the video one and the story one."""
    pipe, note, clock, calls, state = env
    pipe.labeler = lambda *a: {"incident": True, "category": "fire", "place": "Brooklyn",
                               "country": "United States", "us": True, "english": "yes",
                               "graphic": False, "title": "Huge Brooklyn fire",
                               "newsworthy": 85}
    run(pipe.ingest(_post("1", "Huge warehouse fire Brooklyn", video=True)))
    run(pipe.check_stories())
    assert note.alerts == [1] and note.stories and note.stories[0][0] == 1


# --- the AI halves ------------------------------------------------------------------
def test_parse_triage_keeps_only_asked_ids_and_known_topics():
    reply = 'ok {"keep": [{"id": 3, "topic": "celebrity"}, {"id": "4", "topic": "nonsense"},' \
            ' {"id": 99, "topic": "law"}, 5]}'
    assert ST.parse_triage(reply, [3, 4, 5]) == {3: "celebrity", 4: "other", 5: "other"}
    assert ST.parse_triage("no json", [1]) is None
    assert ST.parse_triage('{"keep": []}', [1]) == {}


def test_parse_check_clamps_and_cleans():
    lab = ST.parse_check('{"why_it_matters": "x", "story": true, "topic": "LAW", "us": 1,'
                         ' "title": "t", "facts": ["plain", {"fact": "f", "source": "s"}],'
                         ' "story_worthy": 140}')
    assert lab["story_worthy"] == 100 and lab["topic"] == "law" and lab["us"] is True
    assert lab["facts"] == [{"fact": "plain", "source": ""}, {"fact": "f", "source": "s"}]
    assert ST.parse_check("nope") is None


def test_prompts_carry_the_owners_lens():
    for p in (ST.TRIAGE_PROMPT, ST.CHECK_PROMPT):
        assert "Albania" in p and "overtime" in p and "celebrit" in p.lower()
    answer = ST.CHECK_PROMPT[ST.CHECK_PROMPT.index("Answer ONLY"):]
    assert answer.index('"why_it_matters"') < answer.index('"story_worthy"')   # reason, then score


def test_ai_halves_never_raise_without_a_key(monkeypatch):
    monkeypatch.setattr(S, "OPENROUTER_API_KEY", "")
    assert ST.triage([(1, 1, "x")]) is None and ST.check([("a", "b")]) is None


def test_story_text_escapes_and_shows_why_facts_and_sources(env):
    pipe, note, clock, calls, state = env
    run(pipe.ingest(_post("1", "Senate <b>passes</b> overtime bill", photos=2)))
    inc = pipe.store.incident(1)
    lab = _story_label(title="Law <script>", online=True)
    txt = A.story_text(inc, pipe.store.incident_items(1), lab, NOW)
    assert "📰 <b>STORY</b>" in txt and "🇺🇸" in txt and "&lt;script&gt;" in txt
    assert "💡 Ends overtime pay" in txt and "<i>BNONews</i>" in txt
    assert "🖼 2" in txt and "🔎 checked online" in txt and "story 88" in txt
    assert A.story_keyboard(inc) == [[("✕ Not interesting", "r:t:1")]]


def test_story_callbacks_round_trip():
    assert A.parse_callback("r:t:5") == ("t", 5, None)
    assert A.parse_callback("r:tr:5:thin") == ("tr", 5, "thin")
    assert A.parse_callback("r:tr:5:graphic") is None       # a video-only reason
    assert A.parse_callback("r:tb:5") == ("tb", 5, None)
    datas = [d for row in A.story_reasons_keyboard(5) for _, d in row]
    assert datas[-1] == "r:tb:5" and len(datas) == len(A.STORY_REASONS) + 1


# --- store ---------------------------------------------------------------------------
def test_old_db_migrates_in_place_and_loses_the_spike_tables(tmp_path):
    path = tmp_path / "radar.db"
    db = sqlite3.connect(path)
    db.executescript("""
        CREATE TABLE items (id INTEGER PRIMARY KEY, source TEXT, ext_id TEXT, time REAL,
            seen REAL, text TEXT, link TEXT, kind TEXT, has_video INTEGER, media_size INTEGER,
            duration REAL, place TEXT, country TEXT, metrics TEXT, ref TEXT, label TEXT,
            processed INTEGER DEFAULT 0, incident_id INTEGER, UNIQUE(source, ext_id));
        CREATE TABLE incidents (id INTEGER PRIMARY KEY, created REAL, updated REAL, kind TEXT,
            category TEXT, place TEXT, country TEXT, us INTEGER DEFAULT 0, title TEXT,
            summary TEXT, tokens TEXT, score INTEGER DEFAULT 0, has_video INTEGER DEFAULT 0,
            graphic INTEGER DEFAULT 0, english TEXT DEFAULT '', alert_msg_id INTEGER,
            alerted_at REAL, alerted_sources INTEGER DEFAULT 0, alerted_videos INTEGER DEFAULT 0,
            watch INTEGER DEFAULT 0, ignored TEXT DEFAULT '');
        CREATE TABLE term_hits (term TEXT, hour INTEGER, source TEXT, n INTEGER);
        CREATE TABLE spikes (term TEXT PRIMARY KEY, at REAL);
        INSERT INTO incidents (created, updated, kind) VALUES (1, 1, 'post');
    """)
    db.commit()
    db.close()
    st = Store(str(path))
    inc = st.incident(1)
    assert inc["story_ignored"] == "" and inc["story_msg_id"] is None and inc["sent"] == 0
    tables = {r[0] for r in st.db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert "term_hits" not in tables and "spikes" not in tables
    st.add_item(_post("1", "x", photos=2), NOW)
    assert st.item(1)["n_photos"] == 2


# --- sources -------------------------------------------------------------------------
def test_telegram_album_counts_every_photo_and_keeps_the_video_part():
    photo = object()
    vid_attr = type("DocumentAttributeVideo", (), {"duration": 9})()
    vdoc = type("Doc", (), {"mime_type": "video/mp4", "size": 77, "attributes": [vid_attr]})()

    def msg(i, text="", p=None, doc=None):
        return type("Msg", (), {"id": i, "grouped_id": 9, "message": text, "date": None,
                                "photo": p, "document": doc, "video": doc})()

    it = tgsrc.album_item([msg(1, p=photo), msg(2, "caption here", p=photo), msg(3, doc=vdoc)],
                          "BNONews", -100)
    assert it.has_video and it.ref["msg_id"] == 3 and it.n_photos == 2
    assert it.ref["photo_ids"] == [1, 2] and it.text == "caption here"
    single = tgsrc.album_item([msg(4, "text only")], "BNONews", -100)
    assert single.n_photos == 0 and not single.has_video and single.text == "text only"


def test_reddit_keeps_image_gallery_and_link_posts_not_self_posts(monkeypatch):
    monkeypatch.setattr(S, "REDDIT_MAX_AGE_H", 4)
    gallery = {"id": "g", "subreddit": "pics", "title": "Gallery", "is_gallery": True,
               "created_utc": NOW - 600, "ups": 300, "permalink": "/r/pics/g",
               "gallery_data": {"items": [{"media_id": "b"}, {"media_id": "a"}]},
               "media_metadata": {"a": {"e": "Image", "s": {"u": "https://i.redd.it/a.jpg?x=1&amp;y=2"}},
                                  "b": {"e": "Image", "s": {"u": "https://i.redd.it/b.jpg"}}}}
    link = {"id": "l", "subreddit": "news", "title": "Bill passes", "post_hint": "link",
            "domain": "apnews.com", "url_overridden_by_dest": "https://apnews.com/a",
            "created_utc": NOW - 600, "ups": 90, "permalink": "/r/news/l",
            "preview": {"images": [{"source": {"url": "https://external-preview.redd.it/p.jpg"}}]}}
    selfp = {"id": "s", "subreddit": "news", "title": "Discussion", "is_self": True,
             "domain": "self.news", "created_utc": NOW - 600, "ups": 900, "permalink": "/r/news/s"}
    items = reddit.parse({"data": {"children": [{"data": d} for d in (gallery, link, selfp)]}}, NOW)
    by = {i.ext_id: i for i in items}
    assert set(by) == {"g", "l"}
    assert by["g"].ref["photo_urls"] == ["https://i.redd.it/b.jpg", "https://i.redd.it/a.jpg?x=1&y=2"]
    assert not by["g"].has_video and by["g"].thumb is None
    assert by["l"].n_photos == 1 and "https://apnews.com/a" in by["l"].text


def test_x_photo_tweet_becomes_a_photo_item_and_a_failed_lookup_stays_a_video():
    med = x.embed_media({"mediaDetails": [
        {"type": "photo", "media_url_https": "https://pbs.twimg.com/media/a.jpg"},
        {"type": "photo", "media_url_https": "https://pbs.twimg.com/media/b.jpg"}]})
    tw = {"id": "9", "handle": "h", "text": "t", "time": NOW, "likes": 0, "reposts": 0, "views": 0}
    it = x.to_item(tw, med)
    assert not it.has_video and it.n_photos == 2 and it.thumb is None
    assert it.ref["photo_urls"][0].endswith("a.jpg")
    assert x.to_item(tw, {}).has_video


RSS = """<?xml version="1.0"?>
<rss version="2.0" xmlns:media="http://search.yahoo.com/mrss/"><channel>
<item><title>Senate passes &amp; signs bill</title><link>https://site.com/a</link>
<guid>a1</guid><pubDate>{fresh}</pubDate><description>&lt;p&gt;What it does&lt;/p&gt;</description>
<media:content url="https://site.com/small.jpg" medium="image" width="200"/>
<media:content url="https://site.com/big.jpg" medium="image" width="1200"/></item>
<item><title>Old story</title><link>https://site.com/b</link><pubDate>{old}</pubDate></item>
</channel></rss>"""

ATOM = """<?xml version="1.0"?><feed xmlns="http://www.w3.org/2005/Atom">
<entry><title>Star accuses rival</title><id>tag:x,1</id><updated>{iso}</updated>
<link rel="alternate" href="https://site.com/c"/><summary>Feud</summary></entry></feed>"""


def test_news_rss_and_atom_parse_fresh_articles_with_their_picture(monkeypatch):
    import email.utils
    import datetime as dt
    monkeypatch.setattr(S, "NEWS_MAX_AGE_H", 6)
    fresh = email.utils.formatdate(NOW - 3600)
    old = email.utils.formatdate(NOW - 10 * 3600)
    items = news.parse(RSS.format(fresh=fresh, old=old), "site", NOW)
    assert len(items) == 1
    it = items[0]
    assert it.source == "news:site" and it.ext_id == "a1" and it.link == "https://site.com/a"
    assert it.text == "Senate passes & signs bill\nWhat it does"
    assert it.ref["photo_urls"] == ["https://site.com/big.jpg"] and it.n_photos == 1
    iso = dt.datetime.fromtimestamp(NOW - 60, dt.timezone.utc).isoformat()
    [a] = news.parse(ATOM.format(iso=iso), "atom", NOW)
    assert a.link == "https://site.com/c" and a.n_photos == 0 and a.text.startswith("Star")
    assert news.parse("<not xml", "bad", NOW) == []


def test_news_sites_file(tmp_path):
    f = tmp_path / "s.json"
    f.write_text(json.dumps({"sites": [{"name": "ap news!", "url": "https://a/rss"}, {"name": "x"}]}))
    assert news.load_sites(str(f)) == [{"name": "apnews", "url": "https://a/rss"}]
    assert news.load_sites(str(tmp_path / "missing.json")) == []
    shipped = news.load_sites()
    assert shipped and all(s["url"].startswith("https://") for s in shipped)


def test_activity_flags_silent_and_never_seen_sources():
    from modules.radar import activity
    st = Store(":memory:")
    st.add_item(_post("1", "a", chan="alive", t=NOW - 3600), NOW - 86400 * 5)
    st.add_item(_post("2", "b", chan="quiet", t=NOW - 100 * 3600), NOW - 86400 * 5)
    conf = {"tg": ["tg:@alive", "tg:@quiet", "tg:@ghost"], "x": []}
    lines = activity.report(conf, activity.last_posts(st), NOW)
    body = "\n".join(lines)
    assert "5.0 days" in lines[0]
    order = [l.split()[1] for l in lines if l.startswith("  ")]
    assert order == ["tg:@ghost", "tg:@quiet", "tg:@alive"]           # silent first
    assert "never  tg:@ghost" in body and "SILENT tg:@quiet" in body and "ok     tg:@alive" in body
    assert "== x" not in body
