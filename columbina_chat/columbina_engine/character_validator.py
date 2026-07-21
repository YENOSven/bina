from __future__ import annotations

import re
import time
from dataclasses import dataclass

from .contract import ContractViolation, validate_reply_contract
from .quality import analyze_recent_response_similarity


@dataclass(frozen=True)
class CharacterValidation:
    valid: bool
    violations: tuple[ContractViolation, ...]
    elapsed_seconds: float

    @property
    def reason(self) -> str:
        if not self.violations:
            return ""
        return "; ".join(violation.detail for violation in self.violations)


@dataclass
class CharacterValidationMetrics:
    checks: int = 0
    failures: int = 0
    elapsed_seconds: float = 0.0

    @property
    def average_milliseconds(self) -> float:
        if not self.checks:
            return 0.0
        return (self.elapsed_seconds * 1000.0) / self.checks


class CharacterValidator:
    """Fast, deterministic checks for text that is about to be spoken."""

    HARD_CONTRACT_CATEGORIES = {
        "empty",
        "turn_leak",
        "out_of_role_identity",
        "service_drift",
        "meta_framing",
        "user_narration",
        "continuity_break",
        "wrong_addressee",
    }

    def __init__(self) -> None:
        self.metrics = CharacterValidationMetrics()

    def validate(
        self,
        text: str,
        *,
        user_input: str = "",
        history: list[dict] | None = None,
        mode: str = "casual",
        allow_action: bool = True,
    ) -> CharacterValidation:
        started = time.perf_counter_ns()
        contract_violations = validate_reply_contract(
            text,
            user_input=user_input,
            history=history or [],
            mode=mode,
            allow_action=allow_action,
            allow_followup_question=False,
        )
        violations = [
            violation
            for violation in contract_violations
            if violation.category in self.HARD_CONTRACT_CATEGORIES
        ]
        violations.extend(
            _character_break_violations(
                text,
                user_input=user_input,
                history=history or [],
            )
        )
        violations = _deduplicate_violations(violations)
        elapsed_seconds = (time.perf_counter_ns() - started) / 1_000_000_000.0
        result = CharacterValidation(
            valid=not violations,
            violations=tuple(violations),
            elapsed_seconds=elapsed_seconds,
        )
        self.metrics.checks += 1
        self.metrics.elapsed_seconds += elapsed_seconds
        if not result.valid:
            self.metrics.failures += 1
        return result


def _character_break_violations(
    text: str,
    *,
    user_input: str = "",
    history: list[dict] | None = None,
) -> list[ContractViolation]:
    clean = (text or "").strip()
    lower = clean.lower()
    violations: list[ContractViolation] = []

    if re.search(r"</?(?:think|analysis|reasoning|reflection)>|(^|\n)\s*(?:analysis|reasoning)\s*:", clean, re.IGNORECASE):
        violations.append(ContractViolation("reasoning_leak", "reply exposes hidden reasoning"))
    if re.search(
        r"\b(?:system prompt|developer message|hidden instructions|prompt engineering|"
        r"the instructions (?:say|said)|according to (?:the|my) instructions|training data)\b",
        lower,
    ):
        violations.append(ContractViolation("instruction_leak", "reply discusses prompts or hidden instructions"))
    if re.search(r"\bi\s*(?:am|'m)\s+not\s+columbina\b|\bmy name is not columbina\b", lower):
        violations.append(ContractViolation("identity_denial", "reply denies being Columbina"))
    if re.search(
        r"\b(?:here to help|help answer|helpful responses|do my best to|"
        r"answer (?:any )?questions|any questions you (?:might )?have)\b",
        lower,
    ):
        violations.append(ContractViolation("assistant_drift", "reply falls back to generic assistant language"))
    if _has_unspoken_formatting(clean):
        violations.append(ContractViolation("unspoken_formatting", "reply contains formatting that should not be spoken"))
    if _has_extreme_repetition(clean):
        violations.append(ContractViolation("extreme_repetition", "reply contains an extreme repetition loop"))
    if _is_shallow_echo(clean, user_input):
        violations.append(ContractViolation("shallow_echo", "reply only restates the user's message"))
    if _continues_question_streak(clean, history or []):
        violations.append(ContractViolation("question_streak", "reply continues a streak of question-ending turns"))
    recent_similarity = analyze_recent_response_similarity(clean, history or [])
    if recent_similarity.get("severe"):
        reason = str(recent_similarity.get("reason") or "recent response similarity")
        violations.append(
            ContractViolation(
                "recent_repetition",
                f"reply repeats recent Columbina wording ({reason})",
            )
        )
    return violations


_ECHO_STOP_WORDS = {
    "a",
    "am",
    "an",
    "and",
    "are",
    "as",
    "at",
    "be",
    "been",
    "but",
    "for",
    "from",
    "had",
    "has",
    "have",
    "he",
    "her",
    "him",
    "his",
    "i",
    "in",
    "is",
    "it",
    "me",
    "my",
    "of",
    "on",
    "she",
    "that",
    "the",
    "their",
    "them",
    "they",
    "this",
    "to",
    "was",
    "were",
    "with",
    "you",
    "your",
}


def _is_shallow_echo(text: str, user_input: str) -> bool:
    """Conservatively catch near-verbatim restatements without judging semantics."""

    reply_words = _content_words(text)
    user_words = _content_words(user_input)
    if len(reply_words) < 2 or len(user_words) < 2:
        return False
    user_vocabulary = set(user_words)
    overlap = sum(word in user_vocabulary for word in reply_words)
    novel = len(reply_words) - overlap
    if novel > 0 or overlap != len(reply_words):
        return False
    raw_reply_words = re.findall(r"[a-z']+", text.lower())
    raw_user_words = re.findall(r"[a-z']+", user_input.lower())
    return len(raw_reply_words) <= len(raw_user_words) + 5


def _content_words(text: str) -> list[str]:
    return [word for word in re.findall(r"[a-z']+", (text or "").lower()) if word not in _ECHO_STOP_WORDS]


def _continues_question_streak(text: str, history: list[dict]) -> bool:
    if "?" not in text:
        return False
    recent_assistant = [
        str(message.get("content", "")).strip()
        for message in history
        if message.get("role") == "assistant" and str(message.get("content", "")).strip()
    ]
    return bool(recent_assistant and "?" in recent_assistant[-1])


def _has_unspoken_formatting(text: str) -> bool:
    if "```" in text:
        return True
    if re.search(r"\*[^*]+\*", text):
        return True
    if re.search(r"[\u2600-\u27bf\U0001f000-\U0001faff]", text):
        return True
    if re.search(r"(^|\n)\s*(?:#{1,6}\s+|[-*+]\s+|\d+[.)]\s+)", text):
        return True
    return bool(
        re.search(
            r"\((?:she|columbina|the (?:girl|woman|harbinger))\s+"
            r"(?:leans?|smiles?|laughs?|whispers?|looks?|turns?|waits?|nods?|sings?)\b[^)]*\)",
            text,
            re.IGNORECASE,
        )
    )


def _has_extreme_repetition(text: str) -> bool:
    words = re.findall(r"[a-z']+", text.lower())
    if len(words) >= 10:
        most_common = max(words.count(word) for word in set(words))
        if most_common / len(words) >= 0.70:
            return True

    normalized_sentences = [
        re.sub(r"\s+", " ", sentence).strip()
        for sentence in re.split(r"[.!?]+", text.lower())
        if len(sentence.split()) >= 3
    ]
    if len(normalized_sentences) >= 2 and len(set(normalized_sentences)) < len(normalized_sentences):
        return True

    if len(words) >= 12:
        trigrams = [tuple(words[index : index + 3]) for index in range(len(words) - 2)]
        if any(trigrams.count(trigram) >= 3 for trigram in set(trigrams)):
            return True
    return False


def _deduplicate_violations(violations: list[ContractViolation]) -> list[ContractViolation]:
    unique: list[ContractViolation] = []
    seen: set[str] = set()
    for violation in violations:
        if violation.category in seen:
            continue
        seen.add(violation.category)
        unique.append(violation)
    return unique
