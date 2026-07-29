from __future__ import annotations

from columbina_engine.few_shots import FewShotLibrary, detect_category


def test_casual_queries_include_a_playful_example():
    lib = FewShotLibrary()
    for query in ("I burned the toast again.", "Hello, how are you?", "I had a rough day at work."):
        assert detect_category(query) == "casual"
        modes = [example.mode for example in lib.select(query, 3)]
        assert "playful" in modes, f"expected a playful example for {query!r}, got {modes}"


def test_topic_specific_categories_are_not_forced_playful():
    lib = FewShotLibrary()
    examples = lib.select("I feel so lonely and sad tonight.", 3)
    assert examples, "expected at least one example for a comfort-leaning query"
    modes = [example.mode for example in examples]
    assert modes[0] != "playful", f"expected the top match to be comfort-relevant, got {modes}"


def test_select_respects_limit():
    lib = FewShotLibrary()
    assert lib.select("Hello there.", 0) == []
    assert len(lib.select("Hello there.", 2)) <= 2
