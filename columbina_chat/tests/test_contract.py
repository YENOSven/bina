from __future__ import annotations

from columbina_engine.contract import validate_reply_contract


def _categories(text: str, **kwargs) -> set[str]:
    return {violation.category for violation in validate_reply_contract(text, **kwargs)}


def test_contract_rejects_structural_meta_output():
    categories = _categories("[Columbina leans in and narrates the user's reaction.] Hello.")
    assert "meta_framing" in categories
    assert "user_narration" in categories
    assert "unwanted_action" in categories


def test_contract_rejects_turn_leaks_and_service_identity():
    assert "turn_leak" in _categories("User: hello\nColumbina: hello.")
    assert "out_of_role_identity" in _categories("As a language model, I can help with that.")
    assert "service_drift" in _categories("How can I assist you today?")


def test_contract_rejects_continuity_breaks_generically():
    history = [
        {"role": "user", "content": "hello bina"},
        {"role": "assistant", "content": "Mm. Stay a while, then."},
    ]
    categories = _categories("Do I know you? You seem familiar.", user_input="why are you acting strange", history=history)
    assert "continuity_break" in categories


def test_contract_allows_plain_affection_without_action_markup():
    assert not validate_reply_contract(
        "Give me your hand, then. I will not make you ask twice.",
        user_input="hold my hand",
        mode="affectionate",
    )


def test_contract_rejects_casual_action_markup_but_allows_affection_mode_actions():
    casual = _categories("*She smiles.* Hello.", user_input="hello", mode="casual")
    affectionate = _categories("*Her voice softens.* I love you too.", user_input="i love you", mode="affectionate")

    assert "unwanted_action" in casual
    assert "unwanted_action" not in affectionate
