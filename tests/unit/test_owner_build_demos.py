"""Owner build pitches keep the demonstrated workflow through selection and deduplication."""

from types import SimpleNamespace

from tce.editorial import dedupe, selector, solution_names


def test_distinct_verified_demos_can_share_a_handoff_lesson():
    old = SimpleNamespace(
        title="Don't tell the client it's done. Show them how to check.",
        lesson="Send test instructions after delivery and keep a backup and rollback.",
        public_angle="Have the client check the class replay after switching systems.",
        moment_ids=["other"], citations_private=[],
    )
    new = {
        "title": "Don't just say it's done. Show them where it is.",
        "lesson": "Have the assistant send an annotated screenshot after delivery.",
        "public_angle": "The assistant marks the new button in a screenshot with an arrow and label.",
        "gates": {"_solution_central": True, "_primary_source_kind": "github_commit_group"},
        "moment_ids": ["new"],
        "citations_private": [{"source_kind": "github_commit_group", "moment_id": "new",
            "excerpt_private": "The assistant marks the new button in a screenshot with an arrow and label."}],
    }
    assert dedupe.find_duplicate(new, [old]) is None
    # Another repo or a different moment doesn't turn the same demonstration into a new film.
    same = SimpleNamespace(
        title=old.title, lesson=new["lesson"], public_angle=new["public_angle"],
        moment_ids=["independent"], citations_private=[],
    )
    assert dedupe.find_duplicate(new, [same]) is not None
    assert dedupe.find_duplicate(dict(new, gates={}), [old]) is not None
    news = dict(new, gates={"_solution_central": True, "_primary_source_kind": "news_item"})
    assert dedupe.find_duplicate(news, [old]) is not None
    assert dedupe.find_duplicate(dict(new, title=old.title), [old]) is not None
    assert dedupe.find_duplicate(dict(new, moment_ids=old.moment_ids), [old]) is not None


def test_owner_editorial_system_has_a_capability_and_release_test_remit():
    prompt = getattr(selector, "OWNER_SYSTEM_PROMPT", "")
    assert "AI builders" in prompt and "small-business operators" in prompt
    assert "on-screen demonstration" in prompt and "release" in prompt and "copy" in prompt
    assert "AI builders" not in selector.SYSTEM_PROMPT
    assert solution_names.verified_solution_for_repo("kivimedia/feature-pointer")[0] == "Feature Pointer"
    assert solution_names.verified_solution_for_repo("kivimedia/vercel-deploy-watcher")[0] == "Vercel Deploy Watcher"
