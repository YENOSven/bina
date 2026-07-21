from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from pathlib import Path

from columbina_engine.config import PACKAGE_ROOT


LEVELS = {"low": 0.25, "medium": 0.5, "high": 0.85}
QUALITY_VALUES = {"auto", "fast", "quality"}


@dataclass
class StyleControls:
    response_length: str = "medium"
    playfulness: str = "medium"
    affection: str = "medium"
    mystery: str = "medium"
    humor: str = "medium"
    action_frequency: str = "medium"
    metaphor_frequency: str = "low"
    directness: str = "medium"
    followup_question_frequency: str = "low"
    lore_strictness: str = "high"
    quality_mode: str = "auto"

    def validate(self) -> "StyleControls":
        for field in self.__dataclass_fields__:
            value = getattr(self, field)
            if field == "quality_mode":
                setattr(self, field, value if value in QUALITY_VALUES else "auto")
            elif value not in LEVELS:
                setattr(self, field, "medium")
        return self

    def numeric(self, name: str) -> float:
        return LEVELS[getattr(self, name)]

    def to_dict(self) -> dict:
        return asdict(self)


class StyleControlStore:
    def __init__(self, path: str | Path | None = None):
        self.path = Path(path) if path else PACKAGE_ROOT / "data" / "style_controls.json"

    def load(self, conversation_id: str = "default") -> StyleControls:
        data = self._read()
        raw = data.get(conversation_id, {})
        return StyleControls(**{k: v for k, v in raw.items() if k in StyleControls.__dataclass_fields__}).validate()

    def save(self, controls: StyleControls, conversation_id: str = "default") -> None:
        data = self._read()
        data[conversation_id] = controls.validate().to_dict()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(data, indent=2, sort_keys=True), encoding="utf-8")

    def _read(self) -> dict:
        if not self.path.exists():
            return {}
        return json.loads(self.path.read_text(encoding="utf-8") or "{}")
