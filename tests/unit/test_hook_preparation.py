"""A spoken cue on the kept clock must be usable without typing timestamps."""

from tce.hooks import edit_open
from tce.hooks.catalog import BY_ID


def shot(start, line):
    return {"out_in": start, "out_out": start + 3, "text": line, "owords": [
        {"text": word, "s": start + i * .25, "e": start + i * .25 + .2}
        for i, word in enumerate(line.split())
    ]}


def test_result_rewind_uses_the_result_in_the_kept_cut():
    shots = [shot(0, "We started with this."), shot(3, "Here is the finished result.")]
    recipe = edit_open.recipe(BY_ID["payoff-rewind"], shots)
    assert recipe["state"] == "ready", recipe["reason"]
    assert 3 <= recipe["result_s"] < 5
    assert edit_open.recipe(BY_ID["payoff-rewind"], shots, inputs={"result_s": 1})["result_s"] == 1
    assert edit_open.recipe(BY_ID["payoff-rewind"], shots, inputs={"result_s": 30})["state"] == "needs_input"
    assert edit_open.recipe(BY_ID["payoff-rewind"], [shot(0, "Imagine the result tomorrow.")])["state"] == "needs_input"


def test_anchored_comparisons_do_not_guess_the_winner():
    shots = [shot(0, "A quick intro."), shot(3, "Before, we had a mess."), shot(6, "After, the inbox was empty."), shot(9, "More tomorrow.")]
    recipe = edit_open.recipe(BY_ID["split-screen"], shots)
    assert (recipe["before_s"], recipe["after_s"]) == (3, 6)
    shots = [shot(0, "Option A is quick."), shot(3, "Option B is cheap.")]
    assert edit_open.recipe(BY_ID["blind-ab"], shots)["state"] == "needs_input"
    recipe = edit_open.recipe(BY_ID["blind-ab"], [*shots, shot(6, "The winner is B.")])
    assert recipe["state"] == "ready" and recipe["winner"] == "B"
    assert (recipe["a_s"], recipe["b_s"]) == (0, 3)


def test_replay_needs_real_separate_cues():
    shots = [shot(0, "Here is the mistake."), shot(3, "Here is the fix.")]
    assert edit_open.recipe(BY_ID["mistake-replay"], shots)["state"] == "ready"
    assert edit_open.recipe(BY_ID["mistake-replay"], shots[:1])["state"] == "needs_input"
    assert edit_open.recipe(BY_ID["hands-sound-first"], shots)["state"] == "needs_input"


def test_identify_matching_picture_and_leave_ambiguous_material_alone():
    pics = [{"id": "a", "description": "calendar booking"}, {"id": "b", "description": "monthly invoice total"}]
    shots = [shot(0, "Here is the monthly invoice total.")]
    assert edit_open.recipe(BY_ID["proof-pop"], shots, pics)["picture"] == "b"
    assert edit_open.recipe(BY_ID["proof-pop"], shots, [*pics, {**pics[1], "id":"c"}])["state"] == "needs_input"
    assert edit_open.recipe(BY_ID["proof-pop"], shots, pics, {"proof_picture":"a"})["picture"] == "a"


def test_only_an_approved_proof_for_this_topic_can_follow_a_take(monkeypatch, tmp_path):
    from io import BytesIO
    from uuid import uuid4
    from PIL import Image
    from tce.hooks import library, auto_inputs

    monkeypatch.setattr(library.settings, "evidence_upload_dir", str(tmp_path))
    ws, cid, packet = uuid4(), uuid4(), uuid4()
    img = BytesIO()
    Image.new("RGB", (320, 220), "blue").save(img, format="PNG")
    asset = auto_inputs.approve_picture(ws, cid, img.getvalue())
    assert auto_inputs.preferred(auto_inputs.for_candidate(ws, cid, "See this screenshot."))[0] == "proof-pop"
    assert not auto_inputs.for_candidate(uuid4(), cid, "See this screenshot.").get("proof_picture")
    assert not auto_inputs.for_candidate(ws, uuid4(), "See this screenshot.").get("proof_picture")
    library.write_store(ws, {"weeks": {}, "video_openings": {str(cid): "proof-pop"}})
    chosen = edit_open.binding(ws, cid, packet)
    assert chosen["inputs"]["proof_picture"] == asset["id"]
    assert auto_inputs.picture(ws, cid, asset["id"]).is_file()
    assert auto_inputs.picture(ws, cid, "../a") is None
    assert auto_inputs.picture(uuid4(), cid, asset["id"]) is None
    auto_inputs.remove_picture(ws, cid)
    assert auto_inputs.picture(ws, cid, asset["id"]) is None
    assert auto_inputs.for_candidate(ws, cid, "See this screenshot.").get("proof_picture") is None


def test_preparation_is_evidence_dependent():
    from tce.hooks import auto_inputs
    def prefer(text):
        return auto_inputs.preferred(auto_inputs.for_candidate(None, None, text))
    assert prefer("Before, it took an hour. After, it took seconds.") == ["split-screen"]
    assert prefer("After, check it. Before, be very sure.") == []
    assert prefer("Why is delivery extra? That covers setup.") == ["comment-answer"]
    assert not prefer("Look at the screenshot that is missing.")
    assert not prefer("Send me an invoice at me@example.org.")
    assert not prefer("Option A or option B? It depends.")
    assert not prefer("Here is the result. Here is the result.")


def test_new_approvals_do_not_rewrite_existing_recordings(monkeypatch):
    from tce.hooks import auto_inputs

    monkeypatch.setattr(auto_inputs, "approved_id", lambda *args: "new")
    monkeypatch.setattr(auto_inputs, "picture", lambda ws, cid, key: key if key == "new" else None)
    assert auto_inputs.studio_proof("ws", "idea", "proof-pop", {}, []) is None
    assert auto_inputs.studio_proof("ws", "idea", "proof-pop", {}, [], preview=True) == "new"
    assert auto_inputs.studio_proof("ws", "idea", "proof-pop", {"proof_picture": "old"}, []) is None
    frozen = auto_inputs.attach_choice("ws", "idea", "proof-pop", {})
    assert auto_inputs.studio_proof("ws", "idea", "proof-pop", frozen, []) == "new"
