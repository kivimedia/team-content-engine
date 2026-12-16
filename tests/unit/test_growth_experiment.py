"""No external services, wall clock, publisher, or owner data."""

import json
from collections import Counter
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import pytest

from tce.hooks.growth_experiment import build_schedule, evaluate_experiment

ZONE = ZoneInfo("Asia/Jerusalem")
START = "2027-03-05"  # all first-week slots precede the Israeli spring clock change


def _day(n):
    return date.fromisoformat(START) + timedelta(days=n)


def _daily(counts=(90, 92, 96, 99, 102, 102)):
    anchors = dict(zip((0, 14, 21, 28, 35, 42), counts, strict=True))
    daily = []
    for n in range(43):
        at = datetime.combine(_day(n), time(9), ZONE).astimezone(UTC)
        daily.append({
            "date": _day(n).isoformat(), "at": at.isoformat(),
            "followers": anchors.get(n, daily[-1]["followers"] if daily else 0),
        })
    return daily


def _posts(per_week=5, diff=5):
    posts = []
    for s in build_schedule(START, per_week)["slots"]:
        key = s["slot_id"]
        at = datetime.fromisoformat(s["scheduled_at"]).astimezone(UTC)
        posts.append({
            "slot_id": key, "original_id": "orig-" + key, "edit_id": "edit-" + key,
            "media_id": "ig-" + key, "exact_match": True, "arm": s["arm"],
            "organic": True, "media_type": "VIDEO", "media_product_type": "REELS",
            "audience": "owners", "topic": s["pair_id"], "format": "demo",
            "length_bucket": "30-45", "recording_minutes": 8.5, "retakes": 1,
            "published_at": at.isoformat(),
            "observations": {
                label: {
                    "at": (at + timedelta(hours=h)).isoformat(), "views": 40, "reach": 20,
                    "skip_rate": 60 - (diff if s["arm"] == "story" else 0),
                    "saved": 1, "shares": 0, "follows": None, "avg_watch_s": 7,
                }
                for label, h in (("24h", 24), ("7d", 168))
            },
        })
    return posts


def _result(posts=None, daily=None, **overrides):
    args = {"as_of": _day(49).isoformat(), "relevant_conversations": 2, "sustainable": True}
    return evaluate_experiment(
        START, _posts() if posts is None else posts, _daily() if daily is None else daily,
        **(args | overrides),
    )


@pytest.mark.parametrize("pace", [3, 5])
def test_calendar_pairs_and_weekday_balance(pace):
    plan = build_schedule(START, pace)
    assert plan == build_schedule(START, pace)
    assert plan["campaign_end"] == _day(42).isoformat()
    assert plan["review_on"] == _day(49).isoformat()
    slots = plan["slots"]
    assert len(slots) == len({s["slot_id"] for s in slots}) == pace * 4
    assert len({s["pair_id"] for s in slots}) == pace * 2
    for week in range(1, 5):
        counts = Counter(s["arm"] for s in slots if s["week"] == week)
        assert abs(counts["story"] - counts["curiosity"]) == 1
    for n in range(pace):
        group = slots[n::pace]
        a, b, c, d = (s["arm"] for s in group)
        assert a == d and b == c and a != b
        dates = [datetime.fromisoformat(s["scheduled_at"]) for s in group]
        assert len({dt.weekday() for dt in dates}) == 1
        assert {dt.time() for dt in dates} == {time(17, 30)}
        assert {dt.date() for dt in dates} <= {_day(i) for i in range(15, 43)}
        assert len({dt.utcoffset() for dt in dates}) == 2
    r = _result(_posts(pace), per_week=pace)
    assert r["opening"]["required_pairs"] == (8 if pace == 5 else 6)
    assert r["opening"]["valid_pairs"] == pace * 2


def test_calendar_validation_and_custom_times():
    with pytest.raises(ValueError):
        build_schedule(START, 4)
    with pytest.raises(ValueError):
        build_schedule(START, slot_times=[])
    plan = build_schedule(START, 3, slot_times=["10:00", "18:00", "20:00"])
    assert "T20:00" in plan["slots"][2]["scheduled_at"]


def test_exact_thresholds_unknown_vs_zero_and_retry():
    posts = _posts()
    posts[1]["observations"]["7d"]["follows"] = 0
    posts[2]["observations"]["7d"]["follows"] = 2
    daily = _daily()
    retry = {**daily[0], "at": START + "T09:01:00+02:00", "followers": 300}
    r = _result(posts + [posts[0]], [retry, *daily])
    assert r["decision"] == "repeat"
    assert r["growth"]["weekly"] == [4, 3, 3, 0]
    assert r["growth"]["campaign_net"] == 10
    assert r["growth"]["extra"] == 6
    assert r["growth"]["positive_weeks"] == 3
    assert r["opening"]["favorite"] == "story"
    assert r["opening"]["median_paired_pp"] == 5
    assert r["effort"] == {
        "originals": 20, "recording_minutes": 170, "retakes": 20,
        "minutes_per_original": 8.5, "sustainable": True,
    }
    seven = [row["observations"]["7d"] for row in r["posts"]]
    assert [x["follows_per_1000_views"] for x in seven[:3]] == [None, 0, 50]
    assert seven[0]["saves_per_1000_reached"] == 50
    assert seven[0]["shares_per_1000_reached"] == 0
    assert json.loads(json.dumps(r, allow_nan=False)) == r


@pytest.mark.parametrize(("counts", "extra", "meets"), [
    ((100, 98, 102, 105, 108, 108), 14, True),
    ((100, 100, 103, 107, 110, 110), 10, True),
    ((100, 103, 106, 110, 113, 113), 4, False),
    ((100, 103, 106, 110, 113, 114), 5, True),
    ((100, 100, 105, 110, 110, 110), 10, False),
    ((100, 100, 103, 106, 109, 109), 9, False),
])
def test_growth_uses_absolute_changes(counts, extra, meets):
    r = _result(daily=_daily(counts))
    assert r["growth"]["extra"] == extra
    assert r["growth"]["meets_thresholds"] is meets
    assert r["decision"] == ("repeat" if meets else "review_fit")


def test_no_future_data_and_no_made_up_zeros():
    for n, expected in [(1, "baseline"), (16, "running"), (42, "maturing")]:
        r = _result(as_of=_day(n).isoformat())
        assert r["decision"] == expected
        assert r["opening"]["favorite"] is None
        if n < 42:
            assert r["growth"]["campaign_net"] is None
    assert _result(daily=[])["decision"] == "restart_window"
    daily = _daily()
    daily[0]["followers"] = False
    assert _result(daily=daily)["growth"]["baseline_net"] is None
    daily = _daily()
    daily[21]["at"] = _day(21).isoformat() + "T09:15:01+03:00"
    r = _result(daily=daily)
    assert r["quality"]["missing_dates"] == [_day(21).isoformat()]
    assert r["growth"]["weekly"][:2] == [None, None]
    assert r["growth"]["meets_thresholds"] is None
    assert r["decision"] == "extend"
    daily[21]["at"] = _day(21).isoformat() + "T09:15:00+03:00"
    assert _result(daily=daily)["decision"] == "repeat"


@pytest.mark.parametrize(("field", "value"), [
    ("audience", "different"), ("format", "different"), ("length_bucket", "other"),
    ("topic", "different"), ("organic", None), ("edit_id", ""), ("original_id", ""),
    ("media_id", None), ("published_at", "2027-03-24T17:30"), ("variant", True),
    ("arm", "authority"), ("status", "scheduled"), ("media_product_type", "STORY"),
])
def test_unmatched_posts_stay_visible_without_scoring(field, value):
    posts = _posts(3)
    posts[0][field] = value
    r = _result(posts, per_week=3)
    assert len(r["posts"]) == 12
    assert r["opening"]["valid_pairs"] == 5
    assert r["decision"] == "extend"


def test_age_window_low_reach_and_maturation_from_actual_publication():
    posts = _posts()
    for index, minutes in enumerate([15, 16, -1]):
        seven = posts[index]["observations"]["7d"]
        seven["at"] = (datetime.fromisoformat(seven["at"]) + timedelta(minutes=minutes)).isoformat()
    posts[3]["observations"]["7d"]["reach"] = 19
    r = _result(posts)
    assert r["opening"]["valid_pairs"] == 7
    assert r["posts"][1]["observations"]["24h"]
    assert r["posts"][1]["observations"]["7d"] is None
    assert "low_reach" in r["posts"][3]["reasons"]
    assert r["decision"] == "extend"
    posts[-1]["published_at"] = _day(44).isoformat() + "T17:30:00+03:00"
    late = _result(posts)
    assert late["decision"] == "maturing"
    assert late["quality"]["pending_until"].startswith(_day(51).isoformat())


def test_opening_ties_win_share_rounds_and_effect_floor():
    for diff in (0, 4.99):
        result = _result(_posts(diff=diff))
        assert result["opening"]["favorite"] is None
        assert result["decision"] == "repeat"
    assert _result(_posts(diff=-5))["opening"]["favorite"] == "curiosity"
    posts = _posts()
    for i in (0, 1, 2):  # Seven wins but all three losses in round one.
        for p in (posts[i], posts[i + 5]):
            p["observations"]["7d"]["skip_rate"] = 80 if p["arm"] == "story" else 55
    assert _result(posts)["opening"]["favorite"] is None
    for p in (posts[2], posts[7], posts[10], posts[15], posts[11], posts[16]):
        p["observations"]["7d"]["skip_rate"] = 55
    # The three ties count in the denominator, and cannot become wins.
    r = _result(posts)
    assert r["opening"]["ties"] == 3
    assert r["opening"]["favorite"] is None


def test_quality_pauses_and_gap_in_effort():
    assert _result(paused=True)["decision"] == "paused"
    assert _result(flags=["major_event"])["decision"] == "extend"
    assert _result(flags=["outside_post"])["decision"] == "repeat"
    assert _result(relevant_conversations=None)["decision"] == "extend"
    assert _result(relevant_conversations=1)["decision"] == "review_fit"
    assert _result(sustainable=False)["decision"] == "revise"
    assert _result(sustainable=None)["decision"] == "extend"
    posts = _posts()
    posts[0].pop("recording_minutes")
    assert _result(posts)["effort"]["minutes_per_original"] is None
    posts[0]["original_id"] = posts[1]["original_id"]
    r = _result(posts)
    assert r["decision"] == "paused"
    assert r["opening"]["favorite"] is None
    assert r["effort"]["originals"] == 19
    posts = _posts()
    posts[0]["exact_match"] = False
    r = _result(posts)
    assert r["posts"][0]["observations"]["7d"] is None
    assert r["decision"] == "paused"


@pytest.mark.parametrize("field", ["original_id", "edit_id", "media_id"])
def test_nested_id_conflict_blocks_credit_even_with_enough_other_pairs(field):
    posts = _posts()
    posts[0]["observations"]["24h"][field] = "another-cut"
    r = _result(posts)
    assert r["decision"] == "paused"
    assert r["opening"]["valid_pairs"] == 9
    assert r["opening"]["favorite"] is None
    assert r["posts"][0]["observations"] == {"7d": None, "24h": None}


def test_eight_pairs_and_exact_two_thirds_of_valid_pairs():
    posts = _posts()
    posts[0]["observations"]["7d"] = None
    posts[1]["observations"]["7d"] = None
    result = _result(posts)
    assert result["opening"]["valid_pairs"] == 8
    assert result["opening"]["favorite"] == "story"
    # Six wins, three ties and one unavailable pair. Each round favors story.
    posts[1]["observations"]["7d"] = _posts()[1]["observations"]["7d"]
    for index in (1, 2, 10):
        for p in (posts[index], posts[index + 5]):
            p["observations"]["7d"]["skip_rate"] = 55
    result = _result(posts)
    assert result["opening"]["valid_pairs"] == 9
    assert result["opening"]["story_wins"] == 6
    assert result["opening"]["favorite"] == "story"
    for p in (posts[11], posts[16]):
        p["observations"]["7d"]["skip_rate"] = 55
    assert _result(posts)["opening"]["favorite"] is None


def test_actual_day_and_slot_are_required_even_for_mature_matched_metrics():
    posts = _posts()
    for p, shift in zip(posts[:2], (timedelta(days=1), timedelta(hours=1)), strict=True):
        p["published_at"] = (datetime.fromisoformat(p["published_at"]) + shift).isoformat()
        for metrics in p["observations"].values():
            metrics["at"] = (datetime.fromisoformat(metrics["at"]) + shift).isoformat()
    r = _result(posts)
    assert r["posts"][0]["reasons"] == ["wrong_day"]
    assert r["posts"][1]["reasons"] == ["wrong_slot"]
    assert r["opening"]["valid_pairs"] == 8
