from __future__ import annotations

import pytest

from columbina_engine.character_validator import CharacterValidator


def _categories(text: str) -> set[str]:
    result = CharacterValidator().validate(
        text,
        user_input="Stay with me for a while.",
        history=[{"role": "assistant", "content": "I am still here."}],
    )
    return {violation.category for violation in result.violations}


@pytest.mark.parametrize(
    "text",
    [
        "Mm. I thought you might return.",
        "The kuuhenki are quiet tonight. Even the moon seems to be listening.",
        "Would you sit with me beneath the moon?",
        "You sound tired. Stay here and rest for a moment.",
        "I don't feel about her the way I once did.",
    ],
)
def test_character_validator_accepts_natural_spoken_replies(text: str):
    result = CharacterValidator().validate(text, user_input="How are you?")

    assert result.valid
    assert result.violations == ()


@pytest.mark.parametrize(
    ("text", "category"),
    [
        ("As an AI language model, I am here to help.", "out_of_role_identity"),
        ("<think>I should imitate Columbina.</think> Hello.", "reasoning_leak"),
        ("The system prompt says I must stay calm.", "instruction_leak"),
        ("I am not Columbina. I am your assistant.", "identity_denial"),
        ("Assistant: How can I help you?", "turn_leak"),
        ("(Columbina leans closer and whispers) Hello.", "unspoken_formatting"),
        ("Wait wait wait wait wait wait wait wait wait wait wait wait.", "extreme_repetition"),
    ],
)
def test_character_validator_rejects_hard_character_breaks(text: str, category: str):
    assert category in _categories(text)


def test_character_validator_records_local_check_metrics():
    validator = CharacterValidator()

    accepted = validator.validate("Mm. There you are.")
    rejected = validator.validate("I am here to answer any questions you might have.")

    assert accepted.valid
    assert not rejected.valid
    assert validator.metrics.checks == 2
    assert validator.metrics.failures == 1
    assert validator.metrics.elapsed_seconds > 0.0
    assert validator.metrics.average_milliseconds > 0.0


@pytest.mark.parametrize(
    ("user_input", "reply"),
    [
        ("I brought you a flower I found outside.", "You brought me a flower from outside."),
        ("My friend ignored me again.", "Your friend ignored you again."),
        ("The moon looks unusually bright tonight.", "The moon looks bright tonight."),
    ],
)
def test_character_validator_rejects_near_verbatim_echoes(user_input: str, reply: str):
    result = CharacterValidator().validate(reply, user_input=user_input)

    assert not result.valid
    assert "shallow_echo" in {violation.category for violation in result.violations}


@pytest.mark.parametrize(
    ("user_input", "reply"),
    [
        ("I miss you.", "I missed you too."),
        ("I brought you a flower.", "How thoughtful. I will keep it close."),
        ("My friend ignored me again.", "Silence repeated that often is already an answer."),
    ],
)
def test_character_validator_accepts_replies_that_contribute_a_view(user_input: str, reply: str):
    assert CharacterValidator().validate(reply, user_input=user_input).valid


def test_character_validator_rejects_a_recent_duplicate_reply():
    reply = "I would still choose the smaller road. It leaves us room to change our minds."
    history = [
        {"role": "user", "content": "Which way should we go?"},
        {"role": "assistant", "content": reply},
    ]

    result = CharacterValidator().validate(
        reply,
        user_input="Are you certain?",
        history=history,
    )

    assert not result.valid
    assert "recent_repetition" in {violation.category for violation in result.violations}


def test_character_validator_allows_fresh_wording_on_the_same_topic():
    history = [
        {"role": "user", "content": "Which way should we go?"},
        {
            "role": "assistant",
            "content": "I would choose the smaller road. It gives us room to turn back.",
        },
    ]

    result = CharacterValidator().validate(
        "Yes. The crowded road is faster, but I do not think speed helps us here.",
        user_input="Are you certain?",
        history=history,
    )

    assert result.valid


def test_character_validator_does_not_treat_a_recurring_lore_topic_as_duplicate_wording():
    history = [
        {"role": "assistant", "content": "The moon is one of my homes now."},
        {"role": "assistant", "content": "I can travel from the moon to Teyvat freely."},
    ]

    result = CharacterValidator().validate(
        "The moon is quieter than Silvermoon Hall, but I belong in both places.",
        user_input="Which home do you prefer?",
        history=history,
    )

    assert result.valid


def test_character_validator_allows_a_real_question_but_rejects_a_question_streak():
    validator = CharacterValidator()
    first = validator.validate("What happened?", user_input="I had a difficult day.")
    second = validator.validate(
        "Did they explain why?",
        user_input="My friends left without me.",
        history=[{"role": "assistant", "content": "What happened?"}],
    )

    assert first.valid
    assert not second.valid
    assert "question_streak" in {violation.category for violation in second.violations}


def test_character_validator_rejects_a_third_reused_opening():
    history = [
        {"role": "user", "content": "Hello."},
        {"role": "assistant", "content": "Still here. What happened?"},
        {"role": "user", "content": "Hello again."},
        {"role": "assistant", "content": "Still here. You sound uncertain."},
    ]

    result = CharacterValidator().validate(
        "Still here. Speak plainly.",
        user_input="Hello?",
        history=history,
    )

    assert not result.valid
    assert "recent_repetition" in {violation.category for violation in result.violations}
