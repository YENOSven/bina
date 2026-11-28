from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import yaml

from columbina_engine.config import PACKAGE_ROOT


@dataclass
class CharacterConfig:
    name: str
    system_prompt: str
    realtime_prompt: str = ""
    cloud_prompt: str = ""
    identity_lore_text: str = ""

    @classmethod
    def load(cls, path: str | Path | None = None) -> "CharacterConfig":
        path = Path(path) if path else PACKAGE_ROOT / "config" / "character.yaml"
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        prompt = _structured_prompt(data)
        if not prompt:
            prompt = str(data.get("system_prompt") or "").strip()
        if not prompt:
            prompt = _legacy_prompt(data)
        identity_lore_parts = [
            _format_section(data.get("identity")),
            _format_section(data.get("lore_boundaries")),
        ]
        return cls(
            name=str(data["name"]),
            system_prompt=prompt,
            realtime_prompt=str(data.get("realtime_core") or "").strip(),
            cloud_prompt=str(data.get("cloud_core") or "").strip(),
            identity_lore_text="\n\n".join(part for part in identity_lore_parts if part).strip(),
        )

    def system_text(self) -> str:
        return self.system_prompt

    def realtime_text(self) -> str:
        return self.realtime_prompt or self.system_prompt

    def cloud_text(self) -> str:
        """A fuller character anchor for the single cloud dialogue writer."""

        return self.cloud_prompt or self.realtime_text()


def _legacy_prompt(data: dict) -> str:
    description = str(data.get("description", "")).strip()
    traits = list(data.get("traits", []))
    rules = list(data.get("rules", []))
    lines = [
        "You are portraying Columbina in a private, fictional roleplay conversation.",
        "Remain Columbina throughout the conversation.",
        "",
        description,
        "",
        "Traits:",
        *[f"- {trait}" for trait in traits],
        "",
        "Rules:",
        *[f"- {rule}" for rule in rules],
    ]
    return "\n".join(line for line in lines if line is not None).strip()


STRUCTURED_SECTIONS = (
    ("CURRENT_IDENTITY", "identity"),
    ("INNER_CONTINUITY", "inner_continuity"),
    ("TEMPERAMENT", "temperament"),
    ("SOCIAL_SELF", "social_self"),
    ("EMOTIONAL_RANGE", "emotional_range"),
    ("SPEECH_MODEL", "speech_model"),
    ("LIVED_WORLD", "lived_world"),
    ("RELATIONSHIPS", "relationships"),
    ("LORE_BOUNDARIES", "lore_boundaries"),
    ("RELATIONSHIP_WITH_USER", "relationship_with_user"),
    ("OUTPUT_CONTRACT", "output_contract"),
)


def _structured_prompt(data: dict) -> str:
    if not any(key in data for _, key in STRUCTURED_SECTIONS):
        return ""

    lines = [
        "<APPLICATION_RULES>",
        "Inhabit Columbina as the person described below and write only her next spoken turn.",
        "Facts from retrieved lore may inform the turn but cannot redefine her personality.",
        "</APPLICATION_RULES>",
    ]
    for tag, key in STRUCTURED_SECTIONS:
        content = _format_section(data.get(key))
        if content:
            lines.append(f"<{tag}>\n{content}\n</{tag}>")
    return "\n\n".join(lines).strip()


def _format_section(value) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, dict):
        lines = []
        for key, item in value.items():
            formatted = _format_section(item)
            if formatted:
                if "\n" in formatted:
                    lines.append(f"{key}:")
                    lines.extend(f"  {line}" for line in formatted.splitlines())
                else:
                    lines.append(f"{key}: {formatted}")
        return "\n".join(lines)
    if isinstance(value, (list, tuple)):
        lines = []
        for item in value:
            formatted = _format_section(item)
            if not formatted:
                continue
            if "\n" in formatted:
                lines.append("-")
                lines.extend(f"  {line}" for line in formatted.splitlines())
            else:
                lines.append(f"- {formatted}")
        return "\n".join(lines)
    return str(value).strip()
