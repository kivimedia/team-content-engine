"""Owner openings stay distinct through writing, selection and recording."""

import pytest

from tce.editorial import hook_scripts, packets, pitch_script_prompt, spoken_hooks


def options():
    return [
        {"id": "a", "text": "Check the last reply first."},
        {"id": "b", "text": "An open quote can hide a missed reply."},
        {"id": "c", "text": "Suppose a planner sends the quote twice."},
    ]


def test_three_openings_follow_their_words_across_selection():
    items = options()
    spoken_hooks.assign_styles(items)
    assert [h["opening_style"] for h in items] == ["Story", "Curiosity", "Authority"]
    clean = [{"text": i["text"], "id": i["id"]} for i in reversed(items)]
    assert hook_scripts.keep_scripts(items, clean)[0]["opening_style"] == "Authority"
    clean[0]["text"] = "My replacement."
    assert "opening_style" not in hook_scripts.keep_scripts(items, clean)[0]
    assert "opening_style" not in hook_scripts.keep_scripts(options(), clean)[1]


def test_owner_voice_and_rewrite_share_the_same_guidance():
    for prompt in (packets.SYSTEM_PROMPT, packets.VOICE_PASS_SYSTEM, pitch_script_prompt._RULES):
        assert all(key in prompt for key in ("Authority", "Curiosity", "Story", "hypothetical"))


def test_unearned_curiosity_and_cosmetic_changes_are_refused():
    for bad in ("The secret nobody knows.", "Check the last reply FIRST!", "Want more leads?"):
        items = options()
        items[1]["text"] = bad
        with pytest.raises(ValueError):
            spoken_hooks.assign_styles(items)
    items = options()
    items[0].update(written_by="owner", text="My own question?")
    spoken_hooks.assign_styles(items)
    assert "opening_style" not in items[0]



def test_take_and_cut_can_start_with_different_lines_and_ambiguity_gets_no_credit():
    from types import SimpleNamespace

    from tce.hooks.spoken_results import receipt

    items = options()
    spoken_hooks.assign_styles(items)
    items[1]["chosen_by"] = "owner"
    packet = SimpleNamespace(hook_options=items, selected_hook_id="b", script_phrases=[items[1]["text"]])
    take = "CHECK the last reply first. Let me start over."
    cut = "Suppose a planner sends the quote twice. Then she calls."
    assert receipt(packet, take, cut, "medium") == {
        "selected": "Curiosity", "picked": True, "recorded": "Story",
        "delivered": "Authority", "length": "medium",
    }
    items.append({"text": "Suppose a planner"})
    assert receipt(packet, "", cut, None)["delivered"] is None
    assert receipt(packet, "my own words", "", None)["recorded"] is None


def test_results_confirm_cut_keep_age_distribution_and_format_separate():
    from types import SimpleNamespace

    from tce.hooks.spoken_results import summary
    from tce.hooks.studio_outcomes import revision

    info = dict(selected="Story", picked=False, recorded="Story", delivered="Authority", length="short")
    upload = SimpleNamespace(id="u", candidate_id="c", packet_id="p", edit_plan={
        "studio_revisions": {"v1": {"state": "none", "spoken": info}, "old": {"state": "none"}}
    })
    first = revision(upload, "v1")
    assert first["hook_id"] == "spoken-only"
    assert revision(upload, "old") is None
    row = dict(**first, platform="tiktok", metric="completion_rate", published_on="2026-12-01",
               observed_on="2026-12-08", organic=True, value=20, exposures=100,
               attribution="TCE publication receipt")
    other = dict(first, upload_id="u2", candidate_id="c2")
    opens = [first, dict(first, render_ref="v2"), other]
    rows = [row, dict(row, value=40), dict(row, **other, value=50), dict(row, organic=False),
            dict(row, observed_on="2026-12-02"), dict(row, attribution="creator-linked post", value=99),
            dict(row, render_ref="unknown", spoken=None), dict(row, exposures=None), dict(row, metric="views")]
    assert summary([], [row])["metrics"][0]["originals"] == 1
    result = summary(opens, rows)
    assert result["takes"] == [dict(selected="Story", picked=False, recorded="Story", count=2)]
    assert len(result["metrics"]) == 3
    assert next(m for m in result["metrics"] if m["organic"] and m["days"] == 7) == dict(
        length="short", platform="tiktok", metric="completion_rate", days=7, organic=True,
        visual="spoken-only", style="Authority", originals=2, value=40.0)
    for kind in ("medium", "regular"):
        distinct = dict(other, spoken=dict(info, length=kind))
        assert len(summary([first, distinct], rows)["metrics"]) == 4
