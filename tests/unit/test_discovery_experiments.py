"""Separate early discovery from a claim of repeatable performance."""

from datetime import UTC, datetime, timedelta

import pytest

from tce.hooks.discovery_trials import trial_scripts

from tce.hooks import discovery as d
from tce.hooks import discovery_feed as feed
from tests.unit.test_trend_discovery import observation, sample, setup  # noqa: F401


def test_one_missing_comparison_does_not_hide_a_breakout(setup, monkeypatch):  # noqa: F811
    focus, at = setup
    clips = [
        sample(at[0], 1, 0, views=171553),
        sample(at[0], 1, 1, views=17598, hours=82),
        sample(at[0], 1, 2, views=26020, hours=89),
        sample(at[0], 2, 0, views=1258),
        sample(at[0], 2, 1, views=427, hours=88),
        sample(at[0], 3, 0, views=46),
    ]
    monkeypatch.setattr(feed.YouTube, "collect", lambda *args: (clips, 3))
    result = d.refresh(focus)
    assert result["awaiting_review"] == 0 and result["shortlisted"] == 3
    queue = d.review_queue(focus.workspace)
    assert [v["views"] for v in queue if v["shortlisted"]] == [171553, 1258, 26020]
    # The oldest comparison also qualifies on reach alone, with no baseline.
    assert queue[2]["research_reason"].startswith("Reach only")
    assert d.review(focus.workspace, [observation(queue[2])])["experiments"] == []
    assert result["experiments"] == [] and not result["patterns"]
    example = {
        **observation(queue[0]),
        "format_id": "candidate-outcome-quote",
        "format_name": "Start with the result",
    }
    with pytest.raises(ValueError):
        d.review(focus.workspace, [dict(example, trial_lines=["Call $999", "b", "c", "d"])])
    lines = [
        "What will they remember?",
        "Begin with a result.",
        "Then show the work.",
        "Check your quote.",
    ]
    first = d.review(focus.workspace, [dict(example, trial_lines=lines)])
    (trial,) = trial_scripts(focus.workspace, first)
    assert trial["reference_ids"] == ["weekly-" + queue[0]["video_id"]]
    assert trial["lines"] == lines
    assert first["experiments"][0]["examples"][0]["views"] == 171553
    assert not first["patterns"]
    at[0] += timedelta(days=7)
    assert not d.summary(focus.workspace)["experiments"]


def test_four_niches_get_a_weekly_chance_with_no_duplicate_ids(setup, monkeypatch):  # noqa: F811
    focus, at = setup
    groups = []

    def scan(self, part, stamp):
        groups.append(part.queries)
        return [sample(stamp, 1, 0), sample(stamp, 2, len(groups))], 2

    monkeypatch.setattr(feed.YouTube, "collect", scan)
    result = d.refresh(focus)
    assert len(groups) == 2
    assert len(set(groups[0] + groups[1])) == 4
    assert set(groups[0]) <= set(feed.OWNER_QUERIES)
    assert set(groups[1]) <= set(feed.STORY_QUERIES)
    assert result["videos"] == 3 and result["matched_channels"] == 2
    assert d.refresh(focus)["skipped"] and len(groups) == 2


def test_different_creators_before_repeated_high_views():
    now = datetime(2026, 12, 12, tzinfo=UTC)
    samples = [sample(now, 1, j, 12000 - j, hours=67 + j) for j in range(9)]
    samples += [sample(now, 2, 0, 1100), sample(now, 3, 0, 46)]
    status = d._status(dict(samples=samples, observed_at=now.isoformat(), state="ok"), now)
    assert status["shortlisted"] == 3
    assert not status["patterns"] and not status["experiments"]
