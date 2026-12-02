"""December QC: a New Places edit changes a visible part of the actual video."""

from tce.production.backdrop import scenes


def test_background_runs_use_the_owner_footage_and_vary_within_the_half_share():
    spans = [(n * 60, (n + 1) * 60) for n in range(20)]
    groups = scenes.natural_runs(spans, 24, ["pines", "stone"], [], 87)
    changed = sum(row["shots"] for row in groups if row["look"])
    assert 8 <= changed <= 10
    assert groups[0]["look"] is None
    assert groups[0]["start"] == 0 and groups[-1]["end"] == 1200
    assert all(a["end"] == b["start"] for a, b in zip(groups, groups[1:]))
    assert all(1 <= row["shots"] <= 3 for row in groups)
    assert max(row["shots"] for row in groups) > 1
    assert groups == scenes.natural_runs(spans, 24, ["pines", "stone"], [], 87)


def test_short_single_walk_can_change_places_without_changing_duration():
    groups = scenes.natural_runs([(0, 288)], 24, ["pines"], [], 1)
    assert groups[0]["look"] is None and groups[-1]["end"] == 288
    assert any(row["look"] for row in groups)


def test_half_assignment_is_private_free_and_respects_choices(tmp_path, monkeypatch):
    from tce.production.backdrop import config
    from tce.production.backdrop import looks
    import json
    import uuid

    owner = tmp_path / "owner"
    owner.mkdir()
    (owner / looks.FILE).write_text(
        json.dumps({"looks": [{"id": "lane", "place": "studied owner lane"}]})
    )
    (owner / "lane.webp").write_bytes(b"workspace test plate")
    monkeypatch.setattr(config, "looks_dir", lambda ws: owner if ws == "owner" else None)
    monkeypatch.setattr(config.settings, "production_backdrop_key", "")
    picks = []
    for i in range(32):
        plan = {}
        uid = uuid.UUID(int=i)
        picks.append(config.automatic("owner", uid, plan))
        if picks[-1]:
            render = config.for_render("owner", uid, owner / "video.mp4", plan)
            assert render["method"] == "local" and "max_usd" not in render
            assert config.wanted(plan)
    assert sum(picks) == 16 and not config.automatic("other", uuid.UUID(int=2), {})
    for old in [{"style": "pill"}, {"backdrop": "off"}, {"backdrop": "on"}]:
        plan = {"overrides": old.copy()}
        assert not config.automatic("owner", uuid.UUID(int=2), plan)
        assert plan == {"overrides": old}


def test_pinned_note_changes_just_one_bound_scene_and_verifies_delivery():
    from tce.production.backdrop import local
    from tce.production import delivery

    scene = {"scene_id": "first-0-42", "start_s": 0, "end_s": 1.75, "result": "new", "revision": 1}
    other = {"scene_id": "next-42-96", "start_s": 1.75, "end_s": 4, "result": "real"}
    batch = {"overrides": {"style": "creatorz", "backdrop_redos": {"first-0-42": 1}}, "notes": [{}]}
    assert not local.background_request("Don't redo the background.")
    assert not local.simple_redo("Remove the line and redo the background.")
    local.apply_scene_notes(
        batch,
        [{"edit_s": 2.0, "said": "Redo the background on this scene"}],
        {"scenes": [scene, other]},
    )
    assert batch["overrides"]["backdrop_redos"] == {"first-0-42": 1, "next-42-96": 1}
    note = batch["notes"][0]
    evidence = {
        "duration": 4,
        "render_ref": "b",
        "keep": [[0, 4]],
        "backdrop": {"scenes": [scene, other]},
    }
    assert (
        delivery.verify(note, evidence, before_ref="a", source_s=2, edit_s=2)["state"]
        == "needs_review"
    )
    other.update(result="new", revision=1)
    assert (
        delivery.verify(note, evidence, before_ref="a", source_s=2, edit_s=2)["state"] == "verified"
    )
    for at in (None, 10.0):
        missing = {"overrides": {}, "notes": [{}]}
        local.apply_scene_notes(
            missing,
            [{"edit_s": at, "said": "Try a different background"}],
            {"scenes": [scene, other]},
        )
        assert not missing.get("changed") and missing["notes"][0]["outcome"] == "question"
