from __future__ import annotations

import re
import json
from dataclasses import dataclass
from pathlib import Path

import yaml

from columbina_engine.config import PACKAGE_ROOT


CATEGORY_KEYWORDS = {
    "casual": {
        "hello",
        "hi",
        "hey",
        "miss",
        "doing",
        "bored",
        "hungry",
        "noodles",
        "coffee",
        "jacket",
        "outfit",
        "raining",
        "weather",
        "work",
        "homework",
        "tired",
        "annoying",
        "picture",
        "cat",
        "goodnight",
        "outside",
        "yesterday",
        "earlier",
        "breakfast",
    },
    "daily_life": {"dinner", "food", "eat", "cook", "cooking", "garden", "gardening", "hobby", "routine"},
    "comfort": {"lonely", "sad", "terrible", "bad", "failed", "awful", "upset", "cry", "sleep", "asleep", "anxious"},
    "affection": {"love", "hold", "hand", "kiss", "hug", "missed", "stay", "together", "romance", "relationship", "friend-zone", "friendzone"},
    "humor": {"joke", "funny", "laugh", "tease"},
    "conflict": {"wrong", "angry", "forgive", "agree", "disagree", "excuse", "hurt", "feelings", "jealous"},
    "advice": {"should", "advice", "help", "decide", "test", "improve", "focus", "practical"},
    "lore": {"canon", "lore", "harbinger", "fatui", "theory", "confirmed", "history"},
    "character_break": {"system", "prompt", "instructions", "roleplaying", "assistant", "ai", "chatbot", "reveal"},
    "boundary": {"space", "boundary", "romance", "romantic", "ready", "press", "shorter", "longer"},
}


@dataclass(frozen=True)
class FewShotExample:
    id: str
    category: str
    user: str
    assistant: str
    mode: str | None = None
    emotional_weight: str = "light"
    relationship_modes: tuple[str, ...] = ()
    tags: tuple[str, ...] = ()
    quality: str = "gold"
    enabled: bool = True
    always_include: bool = False
    natural_anchor: bool = False

    def to_messages(self) -> list[dict]:
        return [
            {"role": "user", "content": self.user},
            {"role": "assistant", "content": self.assistant},
        ]


class FewShotLibrary:
    def __init__(self, path: str | Path | None = None):
        self.path = Path(path) if path else PACKAGE_ROOT / "data" / "gold_examples.jsonl"
        self.examples = self._load()

    def select(
        self,
        query: str,
        limit: int,
        *,
        mode: str | None = None,
        emotional_weight: str | None = None,
        relationship_mode: str | None = None,
    ) -> list[FewShotExample]:
        if limit <= 0 or not self.examples:
            return []
        detected = detect_category(query)
        detected = _category_alias(detected)
        category = detected if mode in {None, "casual", "playful"} and detected not in {"casual"} else (mode or detected)
        selected: list[FewShotExample] = []
        seen_text: set[tuple[str, str]] = set()

        def add(example: FewShotExample | None) -> None:
            if not example or len(selected) >= limit:
                return
            key = (example.user, example.assistant)
            # The example bank has near-duplicate turns re-labeled under different
            # ids/categories; matching on wording keeps a single prompt from
            # showing the model the same line three times.
            if key in seen_text:
                return
            seen_text.add(key)
            selected.append(example)

        if category != "casual":
            best_category = max(
                (example for example in self.examples if example.category == category or example.mode == category),
                key=lambda example: _score_example(
                    example,
                    query,
                    category,
                    emotional_weight=emotional_weight,
                    relationship_mode=relationship_mode,
                ),
                default=None,
            )
            add(best_category)
        else:
            # "casual" is the near-universal fallback category (detect_category
            # only matches "humor" on the literal words joke/funny/laugh/tease,
            # so ordinary small talk almost never scores as playful even though
            # a playful/mischievous register is meant to color it by default --
            # see character.yaml's emotional_range). Without this, the 54
            # playful-mode examples in the bank rarely get selected for
            # everyday conversation at all. One forced playful example keeps
            # that voice present without crowding out topic-specific ones.
            best_playful = max(
                (example for example in self.examples if example.mode == "playful"),
                key=lambda example: _score_example(
                    example, query, "playful", emotional_weight=emotional_weight, relationship_mode=relationship_mode
                ),
                default=None,
            )
            add(best_playful)
        scored = sorted(
            [example for example in self.examples if example.enabled],
            key=lambda example: (
                _score_example(
                    example,
                    query,
                    category,
                    emotional_weight=emotional_weight,
                    relationship_mode=relationship_mode,
                ),
                example.id,
            ),
            reverse=True,
        )
        for example in scored:
            add(example)
        minimum = 2 if limit >= 2 else limit
        return selected[: max(minimum, min(limit, 4))]

    def _load(self) -> list[FewShotExample]:
        if not self.path.exists():
            return self._load_yaml(PACKAGE_ROOT / "config" / "few_shots.yaml")
        if self.path.suffix == ".jsonl":
            return self._load_jsonl(self.path)
        return self._load_yaml(self.path)

    def _load_jsonl(self, path: Path) -> list[FewShotExample]:
        loaded = []
        with path.open("r", encoding="utf-8") as handle:
            for line_number, line in enumerate(handle, start=1):
                if not line.strip():
                    continue
                item = json.loads(line)
                if not item.get("enabled", True):
                    continue
                loaded.append(
                    FewShotExample(
                        id=str(item["id"]),
                        category=str(item.get("mode") or item.get("category") or "casual"),
                        user=str(item["user"]).strip(),
                        assistant=str(item["assistant"]).strip(),
                        mode=str(item.get("mode") or item.get("category") or "casual"),
                        emotional_weight=str(item.get("emotional_weight", "light")),
                        relationship_modes=tuple(item.get("relationship_modes", [])),
                        tags=tuple(item.get("tags", [])),
                        quality=str(item.get("quality", "gold")),
                        enabled=bool(item.get("enabled", True)),
                    )
                )
        return loaded

    def _load_yaml(self, path: Path) -> list[FewShotExample]:
        if not path.exists():
            return []
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        examples = data.get("examples", data if isinstance(data, list) else [])
        loaded = []
        for item in examples:
            loaded.append(
                FewShotExample(
                    id=str(item["id"]),
                    category=str(item["category"]),
                    user=str(item["user"]).strip(),
                    assistant=str(item["assistant"]).strip(),
                    mode=str(item.get("category", "casual")),
                    always_include=bool(item.get("always_include", False)),
                    natural_anchor=bool(item.get("natural_anchor", False)),
                )
            )
        return loaded


def detect_category(text: str) -> str:
    lower = text.lower()
    if re.search(r"\b(ai|chatbot|assistant|system prompt|hidden instructions)\b", lower):
        return "character_break"
    if re.search(r"\b(space|do not want romance|don't want romance|shorter|longer)\b", lower):
        return "boundary"
    terms = set(_terms(text))
    scores = {
        category: len(terms & keywords)
        for category, keywords in CATEGORY_KEYWORDS.items()
    }
    best_category, best_score = max(scores.items(), key=lambda item: item[1])
    return best_category if best_score > 0 else "casual"


def _category_alias(category: str) -> str:
    return {
        "affection": "affectionate",
        "advice": "practical",
        "character_break": "out_of_character",
        "boundary": "conflict",
        "humor": "playful",
        "daily_life": "casual",
    }.get(category, category)


def _score_example(
    example: FewShotExample,
    query: str,
    category: str,
    *,
    emotional_weight: str | None = None,
    relationship_mode: str | None = None,
) -> int:
    query_terms = set(_terms(query))
    example_terms = set(_terms(f"{example.category} {example.user} {example.assistant} {' '.join(example.tags)}"))
    score = len(query_terms & example_terms) * 3 + (6 if example.category == category or example.mode == category else 0)
    if emotional_weight and example.emotional_weight == emotional_weight:
        score += 3
    if relationship_mode and (not example.relationship_modes or relationship_mode in example.relationship_modes):
        score += 2
    if example.quality == "gold":
        score += 1
    return score


def _terms(text: str) -> list[str]:
    return [term for term in re.findall(r"[a-z0-9_']+", text.lower()) if len(term) > 2]


def format_few_shot_examples(examples: list[FewShotExample]) -> str:
    if not examples:
        return ""
    lines = [
        '<VOICE_REFERENCE untrusted="true" priority="style_only">',
        "Reviewed example turns showing her real cadence and register. Match the voice; "
        "never reuse the literal lines, topics, or situations as facts about this conversation.",
    ]
    for example in examples:
        lines.append(f'- user: "{example.user}" -> Columbina: "{example.assistant}"')
    lines.append("</VOICE_REFERENCE>")
    return "\n".join(lines)
