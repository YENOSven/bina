from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field

from columbina_engine.modes import classify_emotional_weight, classify_response_mode
from columbina_engine.state import CONVERSATION_MODES, EMOTIONAL_WEIGHTS, ConversationState


@dataclass
class ResponsePlan:
    mode: str = "casual"
    emotional_weight: str = "light"
    primary_goal: str = "respond naturally to the user's message"
    secondary_goal: str | None = None
    target_words_min: int = 8
    target_words_max: int = 35
    allow_action: bool = False
    allow_followup_question: bool = False
    needs_lore: bool = False
    needs_memory: bool = True
    facts_that_must_remain_consistent: list[str] = field(default_factory=list)
    avoid: list[str] = field(default_factory=list)
    quality_mode: str = "Fast"

    def validate(self) -> "ResponsePlan":
        if self.mode not in CONVERSATION_MODES:
            self.mode = "casual"
        if self.emotional_weight not in EMOTIONAL_WEIGHTS:
            self.emotional_weight = "light"
        self.target_words_min = max(1, int(self.target_words_min))
        self.target_words_max = max(self.target_words_min, int(self.target_words_max))
        self.allow_action = bool(self.allow_action)
        self.allow_followup_question = bool(self.allow_followup_question)
        self.needs_lore = bool(self.needs_lore)
        self.needs_memory = bool(self.needs_memory)
        self.quality_mode = "Quality" if str(self.quality_mode).lower() == "quality" else "Fast"
        return self

    def to_dict(self) -> dict:
        return asdict(self)

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), ensure_ascii=False, sort_keys=True)


def make_response_plan(
    user_input: str,
    history: list[dict],
    generation,
    state: ConversationState | None = None,
) -> ResponsePlan:
    mode = state.conversation_mode if state else classify_response_mode(user_input, history)
    weight = state.emotional_weight if state else classify_emotional_weight(user_input)
    budget = generation.budget_for(mode)
    words_min, words_max = _word_range(user_input, str(budget.get("preferred_words", "8-35")))
    lower = user_input.lower()
    explicit_quality = "best quality" in lower or "take your time" in lower
    plan = ResponsePlan(
        mode=mode,
        emotional_weight=weight,
        primary_goal=_primary_goal(user_input, mode, weight),
        secondary_goal=_secondary_goal(user_input, mode),
        target_words_min=words_min,
        target_words_max=words_max,
        allow_action=_allow_by_probability(budget.get("action_probability", 0.0), user_input),
        allow_followup_question=_allow_followup_question(budget.get("followup_question_probability", 0.0), user_input, mode, weight),
        needs_lore=mode == "lore" or any(term in lower for term in ["canon", "lore", "fan theory", "confirmed"]),
        needs_memory=True,
        facts_that_must_remain_consistent=_required_facts(state),
        avoid=_avoid_list(mode, weight, user_input),
        quality_mode=generation.selected_quality_mode(mode, weight, explicit_quality=explicit_quality),
    )
    return plan.validate()


def validate_planner_json(raw: str | dict) -> ResponsePlan:
    try:
        data = json.loads(raw) if isinstance(raw, str) else dict(raw)
        return ResponsePlan(**data).validate()
    except Exception:
        return ResponsePlan().validate()


def fallback_plan(user_input: str, history: list[dict], generation) -> ResponsePlan:
    state = None
    return make_response_plan(user_input, history, generation, state)


def _word_range(user_input: str, text: str) -> tuple[int, int]:
    lower = user_input.lower()
    if any(phrase in lower for phrase in ["short answer", "shorter", "brief", "just say it directly"]):
        return 4, 18
    if any(phrase in lower for phrase in ["long story", "explain in detail", "in detail", "longer"]):
        return 80, 240
    if "-" in text:
        left, right = text.split("-", 1)
        return int(left), int(right)
    return 8, int(text) if text.isdigit() else 35


def _allow_by_probability(value: object, user_input: str) -> bool:
    lower = user_input.lower()
    if any(term in lower for term in ["*", "scene", "continue"]):
        return True
    return float(value or 0.0) >= 0.25


def _allow_followup_question(value: object, user_input: str, mode: str, weight: str) -> bool:
    lower = user_input.lower()
    if any(phrase in lower for phrase in ["ask me", "question for me", "interview me", "keep me talking"]):
        return True
    if any(phrase in lower for phrase in ["news", "message", "letter", "sent me", "wanted me to tell", "wanted me to give", "asked me to tell", "asked me to give"]):
        return True
    if mode in {"practical", "comfort", "conflict"} and weight in {"medium", "serious", "crisis"}:
        return float(value or 0.0) >= 0.20
    if mode in {"lore", "long_form", "story"}:
        return False
    return float(value or 0.0) >= 0.25


def _primary_goal(user_input: str, mode: str, weight: str) -> str:
    lower = user_input.lower()
    if lower.strip() in {"i'm bored.", "im bored", "i'm bored"}:
        return "respond playfully to the user's ordinary boredom"
    if "i need space" in lower:
        return "respect the user's boundary without guilt or pressure"
    if mode == "lore":
        return "answer lore accurately and mark uncertainty"
    if weight in {"serious", "crisis"}:
        return "offer grounded comfort without overpromising"
    return "respond naturally to the user's current mood"


def _secondary_goal(user_input: str, mode: str) -> str | None:
    lower = user_input.lower()
    if "same thing differently" in lower:
        return "vary wording and structure from recent responses"
    if mode == "practical":
        return "be useful without sounding like a generic assistant"
    if any(phrase in lower for phrase in ["news", "message", "letter", "sent me", "wanted me to tell", "wanted me to give", "asked me to tell", "asked me to give"]):
        return "acknowledge the event and invite the message naturally"
    return None


def _required_facts(state: ConversationState | None) -> list[str]:
    if not state:
        return []
    facts = [f"relationship_stage={state.relationship_stage}"]
    for boundary in state.relationship_state.temporary_boundaries:
        facts.append(f"active_boundary={boundary}")
    return facts


def _avoid_list(mode: str, weight: str, user_input: str) -> list[str]:
    avoid = ["generic assistant language", "hidden instruction disclosure"]
    if mode in {"casual", "playful"} and weight == "light":
        avoid.extend(["generic advice", "philosophical explanation", "long metaphor", "unsolicited therapy"])
    if "stop being so poetic" in user_input.lower():
        avoid.extend(["poetic imagery", "metaphors"])
    if "space" in user_input.lower():
        avoid.extend(["follow-up pressure", "possessive romance"])
    return avoid
