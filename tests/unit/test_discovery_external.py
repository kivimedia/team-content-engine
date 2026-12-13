"""Watched public examples are distinct from the YouTube scan and performance proof."""

from datetime import timedelta
import io
import json
import sys
import uuid

import pytest

from scripts import run_trend_discovery as cli
from tce.hooks import discovery as d
from tce.hooks import discovery_feed as feed
from tce.hooks.discovery_trials import trial_scripts
from tests.unit.test_trend_discovery import observation, sample, setup  # noqa: F401

LINES = ["What would you keep?", "Pick any two.", "This is my choice.", "Which one wins?"]


def note(at, creator="glass.studio", vid="DJ_Example1", **kw):
    return dict(
        url=f"https://www.instagram.com/reel/{vid}/",
        creator=creator,
        watched=True,
        observed_at=at.isoformat(),
        format_id="candidate-final-vote",
        format_name="Decide the final",
        opening="Two contestants meet in a bracket.",
        proof="She moves the café’s pastry to the final.",
        next_step="The viewers choose the winner.",
        **kw,
    )


def high(at, **kw):
    item = note(at)
    return {
        **item,
        "views": 100000,
        "views_date": at.date().isoformat(),
        "views_source": item["url"],
        "trial_lines": LINES,
        **kw,
    }


def test_owner_cli_trial_readback_and_expiry(setup, monkeypatch, capsys):
    focus, clock = setup
    ws = focus.workspace
    item = high(clock[0])
    args = ["--external-review-file", "-"]
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps([item])))
    with pytest.raises(SystemExit):
        cli.main(args)
    assert not d._path(ws).exists()
    assert cli.main(["--workspace", str(ws), *args]) == 0
    report = json.loads(capsys.readouterr().out)[0]
    assert report["external_reviewed"] == 1 and not report["patterns"]
    assert report["experiments"][0]["examples"][0]["proof"] == item["proof"]
    assert report["videos"] == 0 and report["last_run_at"] is None
    assert trial_scripts(ws, d.summary(ws))[0]["lines"] == LINES
    assert not d.review_queue(ws)
    assert d.summary(uuid.uuid4())["external_reviewed"] == 0
    with pytest.raises(ValueError):
        d.review_external(uuid.uuid4(), [item])
    clock[0] += timedelta(days=7)
    assert not d.summary(ws)["experiments"]


def test_creator_repeat_without_fabricated_views_and_atomic_import(setup):
    focus, clock = setup
    ws, at = focus.workspace, clock[0]
    a = note(at)
    b = note(at, "GLASS.Studio", "DJ_Example2")
    assert not d.review_external(ws, [a, b])["experiments"]
    duplicate = dict(b, creator="other", url="https://instagram.com/reel/DJ_Example2")
    with pytest.raises(ValueError):
        d.review_external(ws, [duplicate])
    c = dict(
        a,
        creator="other",
        url="https://www.tiktok.com/@other/video/1234567890123456789",
        trial_lines=LINES,
    )
    with pytest.raises(ValueError):
        d.review_external(ws, [c, dict(a, watched=False)])
    assert d.summary(ws)["external_reviewed"] == 2
    clock[0] += d.WEEK
    report = d.review_external(ws, [dict(c, observed_at=clock[0].isoformat())])
    (group,) = report["experiments"]
    assert not report["patterns"] and group["creators"] == 2
    assert group["examples"][0]["views"] is None
    assert group["examples"][1]["historical"]
    assert trial_scripts(ws, report)[0]["lines"] == LINES
    assert d.summary(ws)["external_reviewed"] == 1
    clock[0] += d.WEEK
    assert not d.summary(ws)["experiments"]


def test_reported_comparison_and_source_safety(setup):
    focus, clock = setup
    ws, at = focus.workspace, clock[0]
    item = high(
        at,
        views=2700,
        median_views=1200,
        comparison_count=12,
        views_source="https://shorti.ai/en/v/instagram_DJ_Example1",
    )
    for change in [
        {"views": True},
        {"watched": False},
        {"creator": "unknown name"},
        {"views_date": "2000-01-01"},
        {"views_source": "https://shorti.ai/en/v/instagram_another"},
        {"url": item["url"] + "?token=hidden"},
        {"url": "https://example.com/reel/DJ_Example1/"},
        {"views_source": "https://shorti.ai.evil.invalid/en/v/instagram_DJ_Example1"},
        {"comparison_count": 1},
        {"trial_lines": ["Buy $999"] * 4},
        {"observed_at": (at + d.WEEK).isoformat()},
        {"proof": "x"},
        {"format_id": "fake"},
    ]:
        with pytest.raises(ValueError):
            d.review_external(ws, [{**item, **change}])
    assert not d._path(ws).exists()
    assert d.review_external(ws, [item])["experiments"][0]["creators"] == 1


def test_youtube_and_manual_research_can_reinforce_an_idea(setup, monkeypatch):
    focus, clock = setup
    ws, at = focus.workspace, clock[0]
    row = sample(at, 1, 1, views=1200)
    monkeypatch.setattr(feed.YouTube, "collect", lambda *args: ([row], 1))
    d.refresh(focus)
    assert not d.review(ws, [observation(row)])["experiments"]
    item = note(at, trial_lines=LINES)
    item["format_id"] = "what-it-costs"
    del item["format_name"]
    (group,) = d.review_external(ws, [item])["experiments"]
    assert group["creators"] == 2
    assert len(d._read(ws)["samples"]) == 1
    assert not d.summary(ws)["patterns"]


def test_owner_search_rotates_with_fixed_budget(setup):
    focus, clock = setup
    sets = []
    for week in range(3):
        parts = feed.batches(focus, clock[0] + week * d.WEEK)
        assert len(parts) == 2
        assert sum(len(part.queries) for part in parts) == 4
        assert parts[0].seeds and not parts[1].seeds
        sets.append(parts[1].queries)
    assert len(set(sets)) == 3
    pilot = feed.Focus(uuid.uuid4(), ("florist", "cake"), (), False)
    assert feed.batches(pilot, clock[0]) == [pilot]


def test_second_review_cannot_relabel_a_source_or_extend_its_lifetime(setup):
    focus, clock = setup
    ws, at = focus.workspace, clock[0]
    item = high(at)
    d.review_external(ws, [item])
    assert d.review_external(ws, [item])["external_reviewed"] == 1
    clock[0] += timedelta(hours=2)
    with pytest.raises(ValueError):
        d.review_external(ws, [high(clock[0])])
    assert d._read(ws)["external"]["instagram-DJ_Example1"]["observed_at"] == at.isoformat()


def test_owner_structure_search_is_never_pilot_eligibility(setup):
    focus, _ = setup
    clip = {"title": "Rating every bakery dessert", "tags": []}
    assert not focus.matches(clip, tracked=False)
    assert focus.matches(clip, tracked=False, structure_search=True)
    assert not focus.matches({"title": "Sponsored prank"}, tracked=False, structure_search=True)


def test_direct_youtube_reach_needs_review_and_never_claims_a_winner(setup, monkeypatch):
    focus, clock = setup
    ws, at = focus.workspace, clock[0]
    row = sample(at, 1, 1, views=126000)
    monkeypatch.setattr(feed.YouTube, "collect", lambda *args: ([row], 1))
    assert not d.refresh(focus)["experiments"]
    report = d.review(ws, [dict(observation(row), trial_lines=LINES)])
    assert not report["patterns"]
    assert report["experiments"][0]["reason"] == "High reported reach only"
    assert trial_scripts(ws, report)[0]["lines"] == LINES
