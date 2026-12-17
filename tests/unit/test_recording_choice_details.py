from tests.unit.test_recording_studio_js import run_js


def test_record_choices_distinguish_assigned_hooks_trends_and_suggestions():
    examples = [
        {"video_length": "short", "estimated_seconds": 46, "visual_hooks": [{"id": "proof-pop", "name": "Proof Pop"}]},
        {"video_length": "medium", "trend_formats": [{"id": "never-again", "name": "Never again"}]},
        {"video_length": "regular", "visual_hook_offer": {"id": "proof-pop", "name": "Proof Pop"}},
        {"video_length": "short", "assigned_visual_hook_name": "Proof Pop",
         "assigned_trend_name": "Never again", "continue_upload_id": "resume"},
        {"no_visual_hook": True, "hook_options": [{"id": "words", "name": "Spoken line"}]},
    ]
    data = run_js("ideas.map(recordingFacts)", helpers=("recordingFacts",), ideas=examples)
    assert [row["length"] for row in data] == [
        "Super short", "Medium", "Regular", "Super short", "Regular"
    ]
    assert [row["range"] for row in data[:3]] == ["10–20 sec", "30–60 sec", "2–3 min"]
    assert data[0]["estimate"] == 46 and data[1]["estimate"] == 0
    assert data[0]["hooks"] == ["Proof Pop"]
    assert data[1]["trends"] == ["Never again"]
    assert not data[2]["hooks"] and data[2]["status"] == "No hook assigned"
    assert data[3]["hooks"] == ["Proof Pop"] and data[3]["trends"] == ["Never again"]
    assert not data[4]["hooks"] and data[4]["status"] == "No visual hook"


def test_planned_length_is_independent_of_news_shape_word_count_and_stale_packets(monkeypatch):
    from types import SimpleNamespace

    from tce.editorial import news_rules
    from tce.editorial.recording_length import recording_length

    monkeypatch.setattr(news_rules, "owner_policy", lambda ws: ws == "owner")
    candidate = SimpleNamespace(id="one", workspace_id="owner", gates={})
    packet = SimpleNamespace(candidate_id="one", format="short", script_phrases=["word " * 40])
    assert recording_length(candidate, packet) == "regular"
    for length in ("short", "medium", "regular"):
        candidate.gates = {"_video_format": length}
        assert recording_length(candidate, packet) == length
    candidate.gates = {"_video_format": "short"}
    packet.candidate_id = "other"
    assert recording_length(candidate, packet) == "regular"
    packet.candidate_id = "one"
    candidate.workspace_id = "guest"
    assert recording_length(candidate, packet) == "regular"
