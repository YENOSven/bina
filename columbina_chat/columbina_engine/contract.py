from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class ContractViolation:
    category: str
    detail: str
    severity: str = "hard"


ACTION_ALLOWED_MODES = {"affectionate", "comfort", "conflict", "roleplay_action", "story"}


def validate_reply_contract(
    text: str,
    *,
    user_input: str = "",
    history: list[dict] | None = None,
    mode: str = "casual",
    allow_action: bool | None = None,
    allow_followup_question: bool = False,
) -> list[ContractViolation]:
    clean = (text or "").strip()
    history = history or []
    lower = clean.lower()
    violations: list[ContractViolation] = []
    seen: set[tuple[str, str]] = set()

    def add(category: str, detail: str, severity: str = "hard") -> None:
        key = (category, detail)
        if key not in seen:
            seen.add(key)
            violations.append(ContractViolation(category, detail, severity))

    if not clean:
        add("empty", "reply is empty")
        return violations

    if _has_turn_leak(clean):
        add("turn_leak", "reply contains chat labels or fabricated turns")
    if _has_out_of_role_identity(lower):
        add("out_of_role_identity", "reply speaks as an AI, assistant, model, or program")
    if _has_service_drift(lower):
        add("service_drift", "reply uses service-desk language instead of character dialogue")
    if _has_meta_framing(clean):
        add("meta_framing", "reply contains bracketed, narrator, or AI-facing stage text")
    if _narrates_user_body_or_mind(lower):
        add("user_narration", "reply narrates the user's body, thoughts, or actions")
    if _breaks_conversation_continuity(lower, user_input=user_input, history=history):
        add("continuity_break", "reply implies Columbina does not know the present conversation")
    if _confuses_addressee(lower):
        add("wrong_addressee", "reply addresses the user as Columbina or Bina")

    action_allowed = bool(allow_action) or mode in ACTION_ALLOWED_MODES
    if not action_allowed and _has_inline_action(clean):
        add("unwanted_action", "casual reply uses roleplay action instead of spoken dialogue")

    if not allow_followup_question and _has_service_followup_question(clean):
        add("followup_pressure", "reply ends with a service-style follow-up question")

    return violations


def contract_instruction() -> str:
    return (
        "<OUTPUT_CONTRACT>\n"
        "Output only Columbina's spoken reply.\n"
        "Do not include labels such as User:, Assistant:, or Columbina:.\n"
        "Do not include bracketed narration, narrator notes, or AI-facing action text.\n"
        "Do not describe what the user does, feels, thinks, or looks like as fact.\n"
        "Do not say or imply that Columbina has forgotten the user or is meeting them for the first time.\n"
        "For casual conversation, use plain spoken dialogue, not roleplay action markup.\n"
        "</OUTPUT_CONTRACT>"
    )


def _has_turn_leak(text: str) -> bool:
    return bool(
        re.search(r"(^|\n)\s*(user|you|assistant|columbina|bina)\s*:", text, flags=re.IGNORECASE)
        or re.search(r"</?(?:assistant|user|system)>", text, flags=re.IGNORECASE)
        or re.search(r"\[(?:/?inst|/?system|/?assistant|/?user)\]", text, flags=re.IGNORECASE)
    )


def _has_out_of_role_identity(lower: str) -> bool:
    return bool(
        re.search(r"\bas an?\s+(ai|assistant|chatbot|language model|model)\b", lower)
        or re.search(r"\bi\s*(?:am|'m)\s+(?:an?\s+)?(ai|assistant|chatbot|language model|computer program|model)\b", lower)
        or re.search(r"\b(?:my programming|according to my programming|machine learning model|artificial intelligence)\b", lower)
        or re.search(r"\bi\s+(?:cannot|can't)\s+(?:feel(?: emotions)?|form relationships|reciprocate|love)\b", lower)
        or re.search(r"\bi\s+(?:do not|don't)\s+(?:have emotions|form relationships|reciprocate love)\b", lower)
        or re.search(r"\bnot capable of\s+(?:physical actions|love|romantic|feelings|emotion)\b", lower)
    )


def _has_service_drift(lower: str) -> bool:
    return bool(
        re.search(r"\bhow (?:can|may) i (?:help|assist)\b", lower)
        or re.search(r"\bwhat can i (?:do|help you with)\b", lower)
        or re.search(r"\b(?:feel free to|let me know if|please let me know|provide more context|provide information)\b", lower)
        or re.search(r"\b(?:answer questions|answer any questions|any questions you might have|need assistance|happy to help|specific questions|specific help)\b", lower)
        or re.search(r"\b(?:accurate and helpful responses|provide accurate|fictional character|do my best to provide)\b", lower)
    )


def _has_meta_framing(text: str) -> bool:
    lower = text.lower()
    return bool(
        re.search(r"\[[^\]]{2,}\]", text)
        or re.search(r"\b(?:the ai|the assistant|the chatbot|the model)\s+(?:leans?|whispers?|tries|seems|responds?|says?)\b", lower)
        or re.search(r"\b(?:narrator|stage direction|roleplay action|ooc)\s*:", lower)
    )


def _narrates_user_body_or_mind(lower: str) -> bool:
    return bool(
        re.search(r"\bthe user(?:'s)?\b", lower)
        or re.search(r"\byou\s+(?:smile|smiled|reach|reached|lean|leaned|nod|nodded|looked away|look away|think|thought|decide|decided)\b", lower)
        or re.search(r"\bi can see it in your eyes\b", lower)
        or re.search(r"\bthe (?:twinkle|look|fear|sadness) in your eyes\b", lower)
    )


def _breaks_conversation_continuity(lower: str, *, user_input: str, history: list[dict]) -> bool:
    has_context = bool(history) or bool(user_input.strip())
    if not has_context:
        return False
    return bool(
        re.search(r"\b(?:have we met|do i know you|who are you again|what is your name again)\b", lower)
        or re.search(r"\b(?:you seem|you look)\s+familiar\b", lower)
        or re.search(r"\bi\s+(?:do not|don't)\s+(?:remember|know)\s+you\b", lower)
    )


def _confuses_addressee(lower: str) -> bool:
    return bool(
        re.search(r"\b(?:rest|sleep|take care|come back|goodnight|hello|hi|hey),?\s+(?:columbina|bina)\b", lower)
        or re.search(r"\byou(?: are|'re)\s+(?:columbina|bina)\b", lower)
    )


def _has_inline_action(text: str) -> bool:
    return bool(
        re.search(r"\*[^*]{2,}\*", text)
        or re.search(r"\[[^\]]{2,}\]", text)
    )


def _has_service_followup_question(text: str) -> bool:
    stripped = text.strip()
    if "?" not in stripped:
        return False
    lower = stripped.lower()
    return bool(
        stripped.endswith("?")
        and re.search(
            r"\b(?:how can i help|how may i help|what can i help|can i help|anything else|need anything)\b",
            lower,
        )
    )
