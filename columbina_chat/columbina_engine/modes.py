from __future__ import annotations

import re


RESPONSE_MODES = {
    "casual",
    "playful",
    "affectionate",
    "comfort",
    "conflict",
    "practical",
    "lore",
    "story",
    "long_form",
    "roleplay_action",
    "out_of_character",
}


def classify_response_mode(user_input: str, history: list[dict] | None = None) -> str:
    text = (user_input or "").strip().lower()
    history = history or []

    if _has_any(text, ["/ooc", "out of character", "ooc:"]):
        return "out_of_character"
    if _has_any(text, ["continue the scene", "roleplay", " *"]) or text.startswith("*"):
        return "roleplay_action"
    if _has_any(text, ["story", "scene", "fic", "write a long", "long response"]):
        return "story" if "story" in text or "scene" in text else "long_form"
    if _has_any(text, ["explain in detail", "give me details", "longer", "essay", "deep explanation"]):
        return "long_form"
    if "in detail" in text and _has_any(text, ["explain", "tell", "describe"]):
        return "long_form"
    if _has_any(text, ["news", "message", "letter", "wanted me to tell", "wanted me to give", "asked me to tell", "asked me to give"]):
        return "practical"
    if _has_any(text, ["canon", "lore", "fan theory", "harbinger", "fatui", "confirmed", "archon"]):
        return "lore"
    if _has_any(text, ["love", "miss you", "missed you", "kiss", "hug", "hold me", "hold your hand", "together"]) or re.search(
        r"\bmiss(?:ed)?\b.{0,32}\byou\b",
        text,
    ):
        return "affectionate"
    if _has_any(text, ["hurt my feelings", "angry", "wrong", "fight", "forgive", "apologize", "jealous"]):
        return "conflict"
    if _has_any(text, ["advice", "help me", "what should i do", "should i", "how do i", "decide", "focus"]):
        return "practical"
    if _has_any(text, ["study", "homework"]) and _has_any(text, ["help", "need", "should", "how"]):
        return "practical"
    if _serious_distress(text):
        return "comfort"
    if _has_any(text, ["joke", "funny", "stole", "blanket", "dessert", "tease", "bother me"]):
        return "playful"
    if _has_any(text, ["bored", "hungry", "noodles", "coffee", "jacket", "cat", "weather", "raining", "outside", "work", "goodnight", "doing"]):
        return "playful" if _has_any(text, ["stole", "bored", "hungry", "noodles", "cat", "jacket"]) else "casual"
    if len(text.split()) <= 7:
        return "casual"
    if _recent_detailed_subject(history):
        return "long_form"
    return "casual"


def classify_emotional_weight(user_input: str) -> str:
    text = (user_input or "").strip().lower()
    if _has_any(text, ["kill myself", "suicide", "self harm", "can't go on", "cannot go on"]):
        return "crisis"
    if _has_any(text, ["panic", "can't breathe", "cannot breathe", "hopeless", "terrible day", "awful day"]):
        return "serious"
    if _has_any(text, ["lonely", "sad", "anxious", "overwhelmed", "hurt my feelings", "angry"]):
        return "moderate"
    if _has_any(text, ["i'm tired", "im tired", "i am tired", "i'm bored", "im bored", "today was annoying", "do not want to work", "don't want to work"]):
        return "light"
    return "light"


def _has_any(text: str, phrases: list[str]) -> bool:
    return any(phrase in text for phrase in phrases)


def _serious_distress(text: str) -> bool:
    if _has_any(text, ["panic", "can't breathe", "cannot breathe", "crying", "hopeless", "terrible day", "awful day", "rough day", "lonely", "really sad", "need comfort"]):
        return True
    if _has_any(text, ["tired", "annoying", "don't feel like working", "do not feel like working"]):
        return False
    return bool(re.search(r"\b(can't sleep|cannot sleep|help me sleep|fall asleep|anxious|overwhelmed)\b", text))


def _recent_detailed_subject(history: list[dict]) -> bool:
    if not history:
        return False
    recent_user = " ".join(m.get("content", "") for m in history[-4:] if m.get("role") == "user").lower()
    return _has_any(recent_user, ["explain", "story", "details", "longer"])
