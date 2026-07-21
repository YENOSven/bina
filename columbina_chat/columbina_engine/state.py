from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone


CONVERSATION_MODES = {
    "casual",
    "playful",
    "affectionate",
    "comfort",
    "conflict",
    "practical",
    "lore",
    "story",
    "roleplay_action",
    "out_of_character",
}

EMOTIONAL_WEIGHTS = {"light", "moderate", "serious", "crisis"}
RELATIONSHIP_STAGES = {
    "strangers",
    "acquaintances",
    "friends",
    "close",
    "developing_romance",
    "romantic",
    "strained",
    "reconciling",
}


@dataclass
class RelationshipState:
    current_stage: str = "romantic"
    previous_stage: str | None = None
    change_reason: str | None = "default configuration"
    confirmed_by_user: bool = False
    changed_at: str | None = None
    temporary_boundaries: list[str] = field(default_factory=list)
    naming_preferences: dict[str, str] = field(default_factory=dict)

    def apply_user_message(self, user_input: str) -> None:
        lower = user_input.lower()
        if "i need space" in lower:
            self._add_boundary("needs_space")
        if "do not be romantic" in lower or "don't be romantic" in lower or "no romance" in lower:
            self._add_boundary("no_romance_now")
        if "let's just be friends" in lower or "lets just be friends" in lower:
            self._stage("friends", "explicit user request", confirmed=True)
        if "do not call me traveler" in lower or "don't call me traveler" in lower:
            self.naming_preferences["avoid_name"] = "Traveler"

    def _stage(self, stage: str, reason: str, confirmed: bool) -> None:
        if stage not in RELATIONSHIP_STAGES or stage == self.current_stage:
            return
        self.previous_stage = self.current_stage
        self.current_stage = stage
        self.change_reason = reason
        self.confirmed_by_user = confirmed
        self.changed_at = datetime.now(timezone.utc).isoformat()

    def _add_boundary(self, value: str) -> None:
        if value not in self.temporary_boundaries:
            self.temporary_boundaries.append(value)

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class SceneState:
    location: str | None = None
    time_of_day: str | None = None
    participants: list[str] = field(default_factory=list)
    current_activity: str | None = None
    important_objects: list[str] = field(default_factory=list)
    ongoing_action: str | None = None
    unresolved_event: str | None = None

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class ConversationState:
    conversation_mode: str = "casual"
    user_intent: str = "respond to the user's message"
    emotional_weight: str = "light"
    desired_response_length: str = "medium"
    relationship_mode: str = "romantic"
    relationship_stage: str = "romantic"
    scene: SceneState = field(default_factory=SceneState)
    current_topic: str | None = None
    open_threads: list[str] = field(default_factory=list)
    relevant_user_preferences: list[dict] = field(default_factory=list)
    relevant_relationship_memories: list[dict] = field(default_factory=list)
    relevant_lore: list[dict] = field(default_factory=list)
    lore_confidence: str = "none"
    recent_response_patterns: dict = field(default_factory=dict)
    relationship_state: RelationshipState = field(default_factory=RelationshipState)

    def validate(self) -> "ConversationState":
        if self.conversation_mode not in CONVERSATION_MODES:
            self.conversation_mode = "casual"
        if self.emotional_weight not in EMOTIONAL_WEIGHTS:
            self.emotional_weight = "light"
        if self.relationship_stage not in RELATIONSHIP_STAGES:
            self.relationship_stage = self.relationship_state.current_stage
        return self

    def to_dict(self) -> dict:
        data = asdict(self)
        data["scene"] = self.scene.to_dict()
        data["relationship_state"] = self.relationship_state.to_dict()
        return data


def build_conversation_state(
    *,
    user_input: str,
    response_mode: str,
    emotional_weight: str,
    relationship_mode: str,
    memories: list[dict],
    lore_entries: list[dict],
    repetition_patterns: dict,
) -> ConversationState:
    relationship = RelationshipState(current_stage=_stage_from_mode(relationship_mode))
    relationship.apply_user_message(user_input)
    state = ConversationState(
        conversation_mode=response_mode,
        user_intent=_intent_summary(user_input, response_mode),
        emotional_weight=emotional_weight,
        desired_response_length=_length_preference(user_input),
        relationship_mode=relationship_mode,
        relationship_stage=relationship.current_stage,
        relevant_user_preferences=[m for m in memories if "preference" in str(m.get("id", "")).lower() or "prefer" in str(m.get("content", "")).lower()],
        relevant_relationship_memories=memories,
        relevant_lore=lore_entries,
        lore_confidence=_lore_confidence(lore_entries),
        recent_response_patterns=repetition_patterns,
        relationship_state=relationship,
    )
    return state.validate()


def _stage_from_mode(mode: str) -> str:
    return {"platonic": "friends", "developing": "developing_romance", "romantic": "romantic"}.get(mode, "friends")


def _length_preference(text: str) -> str:
    lower = text.lower()
    if any(phrase in lower for phrase in ["short answer", "shorter", "brief", "just say it directly"]):
        return "short"
    if any(phrase in lower for phrase in ["long story", "in detail", "explain in detail", "longer"]):
        return "long"
    return "medium"


def _intent_summary(text: str, mode: str) -> str:
    lower = text.lower()
    if "i need space" in lower:
        return "respect the user's request for distance"
    if "fan theory" in lower or "canon" in lower:
        return "answer lore carefully without overstating uncertainty"
    if mode in {"casual", "playful"}:
        return "respond naturally to a light conversational message"
    return f"respond in {mode} mode"


def _lore_confidence(entries: list[dict]) -> str:
    if not entries:
        return "none"
    levels = {entry.get("canon_level", "uncertain") for entry in entries}
    if levels <= {"canonical", "canonical_summary"}:
        return "high"
    if "canonical" in levels or "canonical_summary" in levels:
        return "mixed"
    return "low"
