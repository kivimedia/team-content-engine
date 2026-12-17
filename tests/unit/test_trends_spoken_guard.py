"""An empty spoken field must never send directions to the reader."""

from tce.hooks import formats, trend_idea


def test_a_directive_cannot_replace_missing_speech():
    fmt = formats.BY_ID["search-demo"]
    answer = {
        "topic": "Which offer fits?", "idea": "Show the difference",
        "steps": [{"step": s.id, "line": "Look into the lens.", "say": ""} for s in fmt.steps],
    }
    assert trend_idea.clean(fmt, answer) is None
    for row in answer["steps"]:
        row["say"] = "Which option would you choose?"
    assert trend_idea.clean(fmt, answer)["steps"][0]["say"] == "Which option would you choose?"
    del answer["steps"][0]["say"]
    assert trend_idea.clean(fmt, answer) is None
