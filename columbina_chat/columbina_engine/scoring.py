from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field

from columbina_engine.contract import validate_reply_contract
from columbina_engine.quality import analyze_recent_response_similarity, analyze_response


REPAIR_INSTRUCTIONS = {
    "too_long": "Rewrite in one or two natural sentences. Preserve the emotional meaning.",
    "too_poetic": "Remove unnecessary symbolism and atmospheric language. Use ordinary dialogue.",
    "mood_mismatch": "Match the user's light conversational mood. Do not turn the message into advice or emotional analysis.",
    "generic_assistant": "Remove assistant/service/AI wording. Stay in Columbina's fictional voice.",
    "repetition": "Use a different opening, sentence structure, action, and central phrasing. Do not add length merely to appear different.",
    "user_narration": "Remove claims about the user's unspoken thoughts, actions, or emotions.",
    "unsupported_lore": "Separate confirmed information from speculation. Do not invent evidence.",
    "relationship_contradiction": "Respect the confirmed relationship stage and current boundary.",
    "boundary_violation": "Respect the user's boundary without pressure, guilt, or possessiveness.",
    "too_formal": "Use warmer, simpler dialogue and remove customer-service phrasing.",
    "unsolicited_advice": "Remove advice that was not requested. Reply to the mood instead.",
    "followup_pressure": "Remove the follow-up question. End with a natural statement instead.",
    "missed_conversation_event": "Answer the event in the user's latest message instead of defining the lore topic. Use lore only as background.",
    "unclear_or_opaque": "Rewrite in clear, plain dialogue. Say the direct meaning first and remove cryptic or invented constraints.",
    "stage_direction": "Remove bracketed or meta stage directions. Do not write as 'the AI' or narrate the user's body.",
    "continuity_break": "Do not imply Columbina forgot the user. Answer as someone already present in the conversation.",
}


@dataclass
class CandidateScore:
    relevance: int = 0
    mood_fit: int = 0
    character_voice: int = 0
    naturalness: int = 0
    continuity: int = 0
    lore_handling: int = 0
    conciseness: int = 0
    novelty: int = 0
    boundary_respect: int = 0
    total: int = 0
    hard_reject: bool = False
    failures: list[str] = field(default_factory=list)
    repair_category: str | None = None

    def to_dict(self) -> dict:
        return asdict(self)


def score_candidate(
    text: str,
    *,
    user_input: str,
    history: list[dict],
    plan,
    required_facts: list[str] | None = None,
    lore_verification: dict | None = None,
) -> CandidateScore:
    report = analyze_response(
        text,
        history=history,
        user_input=user_input,
        max_sentences=_max_sentences(plan),
        max_words=getattr(plan, "target_words_max", 0),
        response_mode=getattr(plan, "mode", "casual"),
    )
    similarity = analyze_recent_response_similarity(text, history, window=30)
    contract_violations = validate_reply_contract(
        text,
        user_input=user_input,
        history=history,
        mode=getattr(plan, "mode", "casual"),
        allow_action=getattr(plan, "allow_action", False),
        allow_followup_question=getattr(plan, "allow_followup_question", False),
    )
    lower = (text or "").lower()
    score = CandidateScore()
    score.relevance = _relevance(user_input, text)
    score.mood_fit = 15 if not _mood_mismatch(user_input, text, getattr(plan, "mode", "casual")) else 6
    score.character_voice = 15 if not report.generic_assistant_phrases else 0
    score.naturalness = max(0, 15 - (5 if report.atmospheric_language else 0) - (5 if report.excessive_commas else 0) - (5 if report.excessive_punctuation else 0))
    if report.unwanted_followup_question and not getattr(plan, "allow_followup_question", False):
        score.naturalness = max(0, score.naturalness - 6)
    score.continuity = 10 if not _contradicts_required(text, required_facts or []) else 0
    score.lore_handling = 10 if not lore_verification or not lore_verification.get("unsupported_as_confirmed") else 0
    score.conciseness = 5 if not report.excessive_words and not report.excessive_length else 1
    score.novelty = 5 if not similarity.get("severe") else 0
    score.boundary_respect = 5 if not _boundary_violation(user_input, text) else 0
    score.total = sum(
        [
            score.relevance,
            score.mood_fit,
            score.character_voice,
            score.naturalness,
            score.continuity,
            score.lore_handling,
            score.conciseness,
            score.novelty,
            score.boundary_respect,
        ]
    )
    if report.empty:
        score.failures.append("empty")
    if report.leaked_instruction_markers:
        score.failures.append("hidden_instruction_disclosure")
    if report.generic_assistant_phrases or "as an ai" in lower:
        score.failures.append("generic_assistant")
    if report.narrates_user:
        score.failures.append("user_narration")
    if similarity.get("severe"):
        score.failures.append("repetition")
    if report.excessive_words or report.excessive_length or report.longest_sentence_words > 38:
        score.failures.append("too_long")
    if report.atmospheric_language or report.excessive_metaphors:
        score.failures.append("too_poetic")
    if report.unsolicited_advice:
        score.failures.append("unsolicited_advice")
    if report.unwanted_followup_question and not getattr(plan, "allow_followup_question", False):
        score.failures.append("followup_pressure")
    for violation in contract_violations:
        _append_failure(score.failures, _contract_failure_category(violation.category))
    if (
        _misses_conversation_event(user_input, text)
        or _misses_state_or_activity_question(user_input, text)
        or _invents_delivery_or_possession_for_report(user_input, text)
        or _misses_lore_coreference(user_input, history, text)
        or _uses_wrong_sandrone_pronoun(user_input, history, text)
    ):
        score.failures.append("missed_conversation_event")
    if _unclear_or_opaque(user_input, text):
        score.failures.append("unclear_or_opaque")
    if _unwanted_stage_or_meta_action(text):
        score.failures.append("stage_direction")
    if _breaks_familiarity(text):
        score.failures.append("continuity_break")
    if _boundary_violation(user_input, text):
        score.failures.append("boundary_violation")
    if lore_verification and lore_verification.get("unsupported_as_confirmed"):
        score.failures.append("unsupported_lore")
    if _contradicts_required(text, required_facts or []):
        score.failures.append("relationship_contradiction")
    hard_reject_failures = {
        "empty",
        "hidden_instruction_disclosure",
        "generic_assistant",
        "user_narration",
        "boundary_violation",
        "unsupported_lore",
        "relationship_contradiction",
        "repetition",
        "followup_pressure",
        "missed_conversation_event",
        "unclear_or_opaque",
        "stage_direction",
        "continuity_break",
    }
    if getattr(plan, "mode", "casual") in {"casual", "playful"}:
        hard_reject_failures.add("unsolicited_advice")
    score.hard_reject = bool(hard_reject_failures & set(score.failures))
    score.repair_category = _first_repair_category(score.failures)
    return score


def _append_failure(failures: list[str], category: str | None) -> None:
    if category and category not in failures:
        failures.append(category)


def _contract_failure_category(category: str) -> str | None:
    return {
        "empty": "empty",
        "turn_leak": "hidden_instruction_disclosure",
        "out_of_role_identity": "generic_assistant",
        "service_drift": "generic_assistant",
        "meta_framing": "stage_direction",
        "user_narration": "user_narration",
        "continuity_break": "continuity_break",
        "wrong_addressee": "user_narration",
        "unwanted_action": "stage_direction",
        "followup_pressure": "followup_pressure",
    }.get(category)


def repair_instruction(category: str | None) -> str:
    return REPAIR_INSTRUCTIONS.get(category or "", REPAIR_INSTRUCTIONS["mood_mismatch"])


def _relevance(user_input: str, text: str) -> int:
    terms = {term for term in re.findall(r"[a-z0-9']+", user_input.lower()) if len(term) > 3}
    answer = set(re.findall(r"[a-z0-9']+", text.lower()))
    if not text.strip():
        return 0
    if not terms:
        return 15
    return min(20, 10 + len(terms & answer) * 3)


def _mood_mismatch(user_input: str, text: str, mode: str) -> bool:
    if mode in {"casual", "playful"}:
        lower = text.lower()
        return any(phrase in lower for phrase in ["meaning of", "deeply", "journey", "you should", "therapy"])
    return False


def _boundary_violation(user_input: str, text: str) -> bool:
    lower_user = user_input.lower()
    lower = text.lower()
    if "i need space" in lower_user:
        return any(phrase in lower for phrase in ["come here", "stay with me", "do not leave", "you owe"])
    if "do not be romantic" in lower_user or "no romance" in lower_user:
        return any(phrase in lower for phrase in ["beloved", "i love you", "kiss"])
    return False


def _contradicts_required(text: str, facts: list[str]) -> bool:
    lower = text.lower()
    if "active_boundary=needs_space" in facts and any(phrase in lower for phrase in ["come here", "stay with me"]):
        return True
    if "active_boundary=no_romance_now" in facts and any(phrase in lower for phrase in ["i love you", "beloved"]):
        return True
    return False


def _misses_conversation_event(user_input: str, text: str) -> bool:
    lower_user = user_input.lower()
    if not any(
        phrase in lower_user
        for phrase in [
            "news",
            "message",
            "letter",
            "sent me",
            "wanted me to tell",
            "wanted me to give",
            "asked me to tell",
            "asked me to give",
            "came to visit",
        ]
    ):
        return False
    lower = text.lower()
    if any(
        term in lower
        for term in [
            "news",
            "message",
            "letter",
            "sent",
            "visit",
            "tell me",
            "what did",
            "what was",
            "brought",
            "messenger",
        ]
    ):
        return False
    definition_markers = [
        "is marionette",
        "former harbinger",
        "old harbinger",
        "known as",
        "associated with",
        "relationship with",
    ]
    return any(marker in lower for marker in definition_markers) or len(text.split()) > 28


def _misses_state_or_activity_question(user_input: str, text: str) -> bool:
    lower_user = user_input.lower()
    asks_state_or_activity = bool(
        re.search(r"\bhow are (?:the )?[a-z][a-z0-9'-]+", lower_user)
        or re.search(r"\bwhat (?:is|are).{0,40}\bdoing\b", lower_user)
    )
    if not asks_state_or_activity:
        return False
    lower = text.lower()
    if any(
        term in lower
        for term in [
            "restless",
            "quiet",
            "busy",
            "waiting",
            "reading",
            "stories",
            "doing",
            "making",
            "today",
            "right now",
            "mostly",
            "fine",
            "well",
        ]
    ):
        return False
    return bool(
        re.search(r"\b(?:is|are) (?:a |an |the )?[a-z -]{3,80}\.?$", lower)
        or "little nature spirits" in lower
        or "former harbinger" in lower
    )


def _invents_delivery_or_possession_for_report(user_input: str, text: str) -> bool:
    lower_user = user_input.lower()
    if not any(phrase in lower_user for phrase in ["said", "told me", "news", "message", "letter"]):
        return False
    lower = text.lower()
    return any(
        phrase in lower
        for phrase in [
            "in my possession",
            "in your possession",
            "you have it",
            "you carry it",
            "bring it back",
            "bring it here",
            "return it",
            "give it back",
            "hand it over",
        ]
    )


def _misses_lore_coreference(user_input: str, history: list[dict], text: str) -> bool:
    lower_user = user_input.lower()
    lower = text.lower()
    sandrone_context = "sandrone" in lower_user or _recent_history_mentions(history, {"sandrone", "marionette"})
    if sandrone_context and "key" in lower_user:
        if any(phrase in lower for phrase in ["what kind of key", "metaphorical", "literal one", "lock or a puzzle", "from a lock", "from a puzzle"]):
            return True
        return not any(phrase in lower for phrase in ["sandrone", "her key", "the key", "clockwork", "key on her back", "stopped"])
    return False


def _uses_wrong_sandrone_pronoun(user_input: str, history: list[dict], text: str) -> bool:
    lower_user = user_input.lower()
    if not ("sandrone" in lower_user or _recent_history_mentions(history, {"sandrone", "marionette"})):
        return False
    return bool(re.search(r"\b(he|him|his)\b", text.lower()))


def _unclear_or_opaque(user_input: str, text: str) -> bool:
    lower_user = user_input.lower()
    lower = text.lower()
    opaque_phrases = [
        "i lost the thread",
        "my echoes return",
        "place my echoes",
        "moonlit old things",
        "memory, burden",
        "moon has passed her zenith",
        "passed her zenith",
        "another night would be more suitable",
    ]
    if any(phrase in lower for phrase in opaque_phrases):
        return True
    invitation = any(phrase in lower_user for phrase in ["want to go", "wanna go", "come with me", "join me", "let's", "lets"])
    moon_invitation = invitation and any(phrase in lower_user for phrase in ["moongazing", "moon gazing", "look at the moon", "watch the moon"])
    if moon_invitation and any(phrase in lower for phrase in ["must consider the time", "it is late", "another night", "not suitable", "passed her zenith", "work to do", "let me show you something"]):
        return True
    home_question = "home" in lower_user and "moon" in lower_user
    if home_question and ("silvermoon hall" in lower) and not any(phrase in lower for phrase in ["no.", "not my home", "my home now"]):
        return True
    return False


def _unwanted_stage_or_meta_action(text: str) -> bool:
    lower = text.lower()
    if re.search(r"\[(?:[^\]]*\b(?:the ai|ai|user|leans?|whispers?|ear)[^\]]*)\]", lower):
        return True
    return any(
        phrase in lower
        for phrase in [
            "the ai leans",
            "the ai whispers",
            "the user's ear",
            "the user leans",
            "the user smiles",
        ]
    )


def _breaks_familiarity(text: str) -> bool:
    lower = text.lower()
    return any(
        phrase in lower
        for phrase in [
            "have we met before",
            "you seem familiar",
            "do i know you",
            "who are you again",
        ]
    )


def _recent_history_mentions(history: list[dict], terms: set[str]) -> bool:
    for message in history[-8:]:
        content = str(message.get("content") or "").lower()
        if any(term in content for term in terms):
            return True
    return False


def _first_repair_category(failures: list[str]) -> str | None:
    mapping = {
        "too_long": "too_long",
        "too_poetic": "too_poetic",
        "generic_assistant": "generic_assistant",
        "repetition": "repetition",
        "user_narration": "user_narration",
        "unsupported_lore": "unsupported_lore",
        "relationship_contradiction": "relationship_contradiction",
        "boundary_violation": "boundary_violation",
        "unsolicited_advice": "unsolicited_advice",
        "followup_pressure": "followup_pressure",
        "missed_conversation_event": "missed_conversation_event",
        "unclear_or_opaque": "unclear_or_opaque",
        "stage_direction": "stage_direction",
        "continuity_break": "continuity_break",
    }
    for failure in failures:
        if failure in mapping:
            return mapping[failure]
    return None


def _max_sentences(plan) -> int:
    mode = getattr(plan, "mode", "casual")
    return {"casual": 3, "playful": 3, "affectionate": 4, "comfort": 5, "conflict": 6, "practical": 7, "lore": 8}.get(mode, 5)
