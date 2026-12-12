"""Offline tests for modules/telegram/bundle.py — the assignment of bundle
videos to accounts, the publish timetable, and the weekly report maths."""

import random

import pytest

from modules.telegram import bundle

ACCOUNTS = [f"acc{i}" for i in range(10)]


# --------------------------------------------------------------------------- #
# assignment                                                                  #
# --------------------------------------------------------------------------- #


def test_three_videos_on_ten_accounts_split_4_3_3():
    out, carried = bundle.assign(["a", "b", "c"], ACCOUNTS)
    assert set(out) == set(ACCOUNTS) and carried == []
    assert sorted(bundle.copies(out).values()) == [3, 3, 4]


def test_the_draw_differs_between_runs():
    draws = {tuple(sorted(bundle.assign(["a", "b", "c"], ACCOUNTS)[0].items()))
             for _ in range(20)}
    assert len(draws) > 1


def test_ten_videos_one_each():
    out, carried = bundle.assign(list("abcdefghij"), ACCOUNTS)
    assert sorted(out.values()) == list("abcdefghij") and carried == []


def test_one_video_goes_everywhere():
    out, _ = bundle.assign(["a"], ACCOUNTS)
    assert set(out.values()) == {"a"} and len(out) == 10


def test_twelve_videos_carry_two_over():
    videos = list("abcdefghijkl")
    out, carried = bundle.assign(videos, ACCOUNTS)
    assert len(out) == 10 and len(set(out.values())) == 10
    assert carried == ["k", "l"]          # the last to join wait


def test_a_paused_account_gets_nothing_and_the_split_uses_the_rest():
    active = [a for a in ACCOUNTS if a != "acc3"]
    out, _ = bundle.assign(["a", "b", "c"], active)
    assert "acc3" not in out and len(out) == 9
    assert sorted(bundle.copies(out).values()) == [3, 3, 3]


@pytest.mark.parametrize("seed", range(30))
def test_history_is_avoided_whenever_possible(seed):
    history = {"acc0": {"a"}, "acc1": {"a", "b"}, "acc2": {"b"},
               "acc3": {"c"}, "acc4": {"a", "c"}}
    out, _ = bundle.assign(["a", "b", "c"], ACCOUNTS, history,
                           rng=random.Random(seed))
    assert bundle.clashes(out, history) == []
    assert bundle.even_split_ok(out)


def test_an_unavoidable_clash_still_gives_every_account_a_video():
    history = {a: {"a"} for a in ACCOUNTS}
    out, _ = bundle.assign(["a"], ACCOUNTS, history)
    assert len(out) == 10            # posts everywhere; the clash is reported
    assert len(bundle.clashes(out, history)) == 10


# --- numbered groups: JNN 1 / JNN 2 / JNN 3 (2026-11-26) ---------------------

TIERS = [["a1", "a2", "a3"], ["b1", "b2", "b3"], ["c1", "c2", "c3"]]
TIER_ACCOUNTS = [a for t in TIERS for a in t]


def _videos_of(out, tier):
    return sorted(out[a] for a in tier if a in out)


@pytest.mark.parametrize("seed", range(10))
def test_one_video_goes_to_group_1_only(seed):
    out, carried = bundle.assign(["v1"], TIER_ACCOUNTS, tiers=TIERS,
                                 rng=random.Random(seed))
    assert sorted(out) == ["a1", "a2", "a3"] and carried == []


@pytest.mark.parametrize("seed", range(10))
def test_two_videos_six_accounts_group_1_gets_both(seed):
    out, carried = bundle.assign(["v1", "v2"], TIER_ACCOUNTS, tiers=TIERS,
                                 rng=random.Random(seed))
    assert len(out) == 6 and carried == []
    assert _videos_of(out, TIERS[0]) == ["v1", "v1", "v2"]   # owner's example
    assert _videos_of(out, TIERS[1]) == ["v1", "v2", "v2"]
    assert _videos_of(out, TIERS[2]) == []
    assert bundle.copies(out) == {"v1": 3, "v2": 3}


def test_three_videos_every_group_gets_all_three():
    out, _ = bundle.assign(["v1", "v2", "v3"], TIER_ACCOUNTS, tiers=TIERS)
    for t in TIERS:
        assert _videos_of(out, t) == ["v1", "v2", "v3"]


def test_four_videos_never_more_than_three_copies():
    out, carried = bundle.assign(["v1", "v2", "v3", "v4"], TIER_ACCOUNTS,
                                 tiers=TIERS)
    assert _videos_of(out, TIERS[0]) == ["v1", "v2", "v3"]
    assert _videos_of(out, TIERS[1]) == ["v1", "v2", "v4"]
    assert _videos_of(out, TIERS[2]) == ["v1", "v3", "v4"]
    assert max(bundle.copies(out).values()) == 3 and carried == []


def test_ten_videos_nine_used_the_last_carried():
    videos = [f"v{i}" for i in range(1, 11)]
    out, carried = bundle.assign(videos, TIER_ACCOUNTS, tiers=TIERS)
    assert sorted(out.values()) == sorted(videos[:9]) and carried == ["v10"]
    assert _videos_of(out, TIERS[0]) == ["v1", "v2", "v3"]


def test_a_paused_account_shrinks_its_group_and_the_deal_goes_on():
    tiers = [["a1", "a3"], TIERS[1], TIERS[2]]          # a2 paused
    out, _ = bundle.assign(["v1", "v2"], [a for t in tiers for a in t],
                           tiers=tiers)
    assert "a2" not in out
    assert _videos_of(out, tiers[0]) == ["v1", "v2"]
    assert _videos_of(out, tiers[1]) == ["v1", "v1", "v2"]
    assert _videos_of(out, tiers[2]) == ["v2"]


@pytest.mark.parametrize("seed", range(20))
def test_history_is_avoided_inside_a_group(seed):
    history = {"a1": {"v1"}, "a2": {"v1"}}
    out, _ = bundle.assign(["v1", "v2", "v3"], TIER_ACCOUNTS, history,
                           rng=random.Random(seed), tiers=TIERS)
    assert out["a3"] == "v1" and bundle.clashes(out, history) == []


def test_accounts_outside_the_groups_keep_the_even_split():
    gmn = ["g1", "g2", "g3", "g4"]
    out, carried = bundle.assign(["v1", "v2"], TIER_ACCOUNTS + gmn,
                                 tiers=TIERS)
    assert all(g in out for g in gmn)                  # GMN: every account
    assert sorted(out[g] for g in gmn) == ["v1", "v1", "v2", "v2"]
    assert _videos_of(out, TIERS[2]) == [] and carried == []


def test_a_video_only_gmn_can_take_is_not_carried():
    out, carried = bundle.assign([f"v{i}" for i in range(1, 6)],
                                 ["a1", "a2", "g1", "g2", "g3", "g4", "g5"],
                                 tiers=[["a1", "a2"]])
    assert carried == [] and sorted(out[g] for g in
                                    ["g1", "g2", "g3", "g4", "g5"]) ==         ["v1", "v2", "v3", "v4", "v5"]


def test_split_sizes():
    assert bundle.split_sizes(3, 10) == [4, 3, 3]
    assert bundle.split_sizes(12, 10) == [1] * 10
    assert bundle.split_sizes(0, 10) == [] and bundle.split_sizes(3, 0) == []


def test_no_accounts_carries_everything():
    assert bundle.assign(["a", "b"], []) == ({}, ["a", "b"])


# --------------------------------------------------------------------------- #
# timetable                                                                   #
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("videos", [["a"], ["a", "b", "c"], list("abcdefghij")])
@pytest.mark.parametrize("seed", range(10))
def test_timetable_is_one_post_every_1_to_3_minutes(videos, seed):
    rng = random.Random(seed)
    out, _ = bundle.assign(videos, ACCOUNTS, rng=rng)
    slots = bundle.timetable(out, rng=rng)
    assert sorted(a for _, a, _ in slots) == sorted(ACCOUNTS)
    times = [t for t, _, _ in slots]
    assert times == sorted(times) and times[0] == 0
    gaps = [b - a for a, b in zip(times, times[1:])]
    assert all(59 <= g <= 181 for g in gaps)
    if len(videos) > 1:      # interleaved: never the same video twice in a row
        vids = [v for _, _, v in slots]
        assert all(a != b for a, b in zip(vids, vids[1:]))


def test_one_video_no_longer_waits_for_a_copy_cap():
    out, _ = bundle.assign(["a"], ACCOUNTS)
    slots = bundle.timetable(out, rng=random.Random(1))
    assert len(slots) == len(ACCOUNTS) and slots[-1][0] <= 9 * 180


# --------------------------------------------------------------------------- #
# messages                                                                    #
# --------------------------------------------------------------------------- #


def test_a_video_line_says_what_it_still_needs():
    assert "waiting for info" in bundle.video_line(1, {"text": "H"})
    assert bundle.video_line(2, {"text": "H", "info": "i",
                                 "headline_pick": 0}) == "2. H ⭐"


def test_summary_lists_every_account_with_its_time():
    import datetime as dt
    start = dt.datetime(2026, 10, 18, 14, 0)
    slots = [(0, "acc0", "a"), (300, "acc1", "b"), (600, "acc2", "a")]
    text = bundle.summary_text(7, {"a": "Head A", "b": "Head B"}, slots,
                               start, ["IG", "X"])
    assert text.startswith("📦 Bundle #7 ready: 2 videos → 3 accounts (2 / 1)")
    assert "acc0 14:00 · acc2 14:10" in text and "acc1 14:05" in text
    assert "on IG · X" in text


def test_buttons_are_db_routed_by_bundle_id():
    kb = bundle.ready_keyboard(7).inline_keyboard
    data = [b.callback_data for row in kb for b in row]
    assert data == ["u:pub:7", "u:rs:7", "u:x:7"]
    kb = bundle.when_keyboard(7).inline_keyboard
    data = [b.callback_data for row in kb for b in row]
    assert data == ["u:now:7", "u:d3600:7", "u:d10800:7", "u:d21600:7",
                    "u:us:7", "u:back:7"]


# --------------------------------------------------------------------------- #
# report                                                                      #
# --------------------------------------------------------------------------- #


ROWS = [
    {"account": "acc0", "bundle_id": 1, "copy_count": 4,
     "insights_72h": {"views": 60_000}, "followers_at_post": 100,
     "followers_72h": 130},
    {"account": "acc1", "bundle_id": 1, "copy_count": 4,
     "insights_24h": {"views": 2_000}},
    {"account": "acc0", "bundle_id": 2, "copy_count": 1,
     "insights_72h": {"views": 12_000}},
    {"account": "acc2", "bundle_id": None, "copy_count": 1},
]


def test_account_stats():
    s = bundle.account_stats(ROWS)
    assert s["acc0"] == {"posts": 2, "follows": 30, "median": 36_000,
                         "hits10k": 2, "hits50k": 1}
    assert s["acc2"]["median"] is None


def test_bundle_spread_and_copies():
    assert bundle.bundle_spread(ROWS)[1] == (60_000, 31_000, 1.9)
    comp = bundle.copies_comparison(ROWS)
    assert comp["4+"] == (31_000, 2) and comp["1-2"] == (12_000, 1)


def test_report_text_is_laid_out_like_the_views_report():
    text = bundle.report_text(ROWS, "last 7 days")
    assert text.startswith("📊 <b>Reels this week</b>")
    assert "74K views in total" in text and "1 past 50K" in text
    assert "🏆 Best account: <b>acc0</b> — median 36K over 2 reels" in text
    assert "⭐ Best reel: <b>acc0</b> — 60K views (bundle #1)" in text
    table = text.split("<pre>")[1].split("</pre>")[0].splitlines()
    assert table[0].split() == ["reels", "median", "10K+", "follows"]
    assert table[1].split() == ["acc0", "2", "36K", "2", "+30"]   # best first
    assert table[-1].split()[:3] == ["acc2", "1", "—"]            # no views yet
    assert "📦 <b>Bundles</b>" in text and "4+ accounts: 31K (2)" in text
    assert "No reels logged" in bundle.report_text([], "x")


def test_report_text_escapes_account_names():
    rows = [dict(ROWS[0], account="a<b>")]
    assert "a&lt;b&gt;" in bundle.report_text(rows, "x")


# --- rotation: JNN 2 + JNN 3 (2026-12-11) ------------------------------------

ROT = ["r1", "r2", "r3", "r4", "r5", "r6"]


@pytest.mark.parametrize("n", [1, 2, 3, 5, 7])
def test_rotation_puts_every_video_on_every_account_once(n):
    videos = [f"v{i}" for i in range(n)]
    rounds = bundle.rotation(videos, ROT, rng=random.Random(n))
    assert len(rounds) == n
    for acc in ROT:
        assert sorted(r[acc] for r in rounds) == sorted(videos)
    for r in rounds:   # every round spreads the videos as evenly as it can
        counts = bundle.copies(r)
        assert max(counts.values()) - min(counts.values()) <= 1


def test_rotation_shifts_by_one_video_each_round():
    rounds = bundle.rotation(["a", "b", "c"], ROT, rng=random.Random(1))
    order = [rounds[0][x] for x in ROT[:3]]
    assert [rounds[0][x] for x in ROT] == order * 2          # v1 v2 v3 v1 v2 v3
    assert [rounds[1][x] for x in ROT[:3]] == order[1:] + order[:1]
    assert [rounds[2][x] for x in ROT[:3]] == order[2:] + order[:2]


def test_rotation_never_reposts_what_history_says_was_posted():
    rounds = bundle.rotation(["a", "b"], ROT, {"r1": {"a"}},
                             rng=random.Random(3))
    assert [r.get("r1") for r in rounds].count("a") == 0
    assert [r.get("r1") for r in rounds].count("b") == 1


def test_plan_rounds_keeps_jnn_1_and_gmn_and_rotates_the_rest():
    tier1 = ["a1", "a2", "a3"]
    gmn = ["g1", "g2"]
    accounts = tier1 + ROT + gmn
    rounds, carried = bundle.plan_rounds(["v1", "v2", "v3"], accounts,
                                         rng=random.Random(5), tiers=[tier1],
                                         rotating=ROT)
    assert carried == [] and len(rounds) == 3
    assert set(rounds[0]) == set(accounts)
    assert sorted(rounds[0][a] for a in tier1) == ["v1", "v2", "v3"]
    assert set(rounds[1]) == set(ROT) == set(rounds[2])


def test_plan_rounds_without_rotation_is_assign():
    rounds, carried = bundle.plan_rounds(["v1", "v2"], ACCOUNTS,
                                         rng=random.Random(1))
    assert len(rounds) == 1 and set(rounds[0]) == set(ACCOUNTS) and not carried


def test_plan_rounds_uses_every_video_when_rotation_takes_them():
    videos = [f"v{i}" for i in range(12)]
    rounds, carried = bundle.plan_rounds(videos, ["a1"] + ROT, tiers=[["a1"]],
                                         rotating=ROT)
    assert carried == [] and len(rounds) == 12


def test_round_timetable_starts_each_round_a_gap_later():
    rounds = [{"a": "v1", "b": "v2"}, {"a": "v2", "b": "v1"}, {}, {"a": "v3"}]
    slots = bundle.round_timetable(rounds, random.Random(1), gap=(60, 180),
                                   round_gap=3600)
    assert [s[0] // 3600 for s in slots] == [0, 0, 1, 1, 3]
    assert bundle.pairs(rounds) == [("a", "v1"), ("b", "v2"), ("a", "v2"),
                                    ("b", "v1"), ("a", "v3")]


def test_summary_counts_accounts_and_posts_and_marks_the_next_day():
    import datetime as dt
    start = dt.datetime(2026, 10, 18, 22, 0)
    slots = [(0, "acc0", "a"), (60, "acc1", "b"), (3 * 3600, "acc0", "b")]
    text = bundle.summary_text(1, {"a": "A", "b": "B"}, slots, start, ["IG"])
    assert "2 videos → 2 accounts, 3 posts (1 / 2)" in text
    assert "acc0 01:00 (+1d)" in text
