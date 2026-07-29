from __future__ import annotations

from columbina_engine.quality import repeated_opening_phrases


def test_repeated_opening_phrases_detects_shared_opener():
    responses = [
        "The moon tonight is a silver disc.",
        "The moon tonight, a silent sentinel.",
        "The moon tonight hangs low and silver.",
        "Sang a little song to the kuuhenki.",
    ]
    hits = repeated_opening_phrases(responses)
    assert dict(hits[2]) == {"the moon": 3}
    assert dict(hits[3]) == {"the moon tonight": 3}
    assert hits[8] == []


def test_repeated_opening_phrases_no_hits_when_all_distinct():
    responses = [
        "Sewed a patch on my cloak today.",
        "Walked under the night sky, talked with Lauma.",
        "Played hide-and-seek in the snow.",
    ]
    hits = repeated_opening_phrases(responses)
    assert hits[2] == []
    assert hits[3] == []
    assert hits[8] == []


def test_repeated_opening_phrases_respects_min_repeats():
    responses = ["Short answer: yes.", "Short answer: no.", "Fine, then. All right."]
    assert repeated_opening_phrases(responses, min_repeats=2)[2] == [("short answer", 2)]
    assert repeated_opening_phrases(responses, min_repeats=3)[2] == []


def test_repeated_opening_phrases_ignores_empty_responses():
    hits = repeated_opening_phrases(["", "The moon tonight is nice.", None])
    assert hits[2] == []
