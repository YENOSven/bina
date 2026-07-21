from __future__ import annotations

import json
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from columbina_engine.config import PACKAGE_ROOT


FEEDBACK_CATEGORIES = {
    "like",
    "dislike",
    "too_long",
    "too_short",
    "out_of_character",
    "repetitive",
    "wrong_mood",
    "wrong_lore",
    "too_formal",
    "better_wording",
}


@dataclass
class FeedbackRecord:
    conversation_context_id: str
    user_message: str
    original_response: str
    edited_response: str | None = None
    feedback_category: str = "like"
    selected_generation_settings: dict = field(default_factory=dict)
    response_plan: dict = field(default_factory=dict)
    retrieved_example_ids: list[str] = field(default_factory=list)
    retrieved_lore_ids: list[str] = field(default_factory=list)
    retrieved_memory_ids: list[str] = field(default_factory=list)
    timestamp: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    reviewed: bool = False
    approved: bool = False
    id: str = field(default_factory=lambda: uuid.uuid4().hex)

    def validate(self) -> "FeedbackRecord":
        if self.feedback_category not in FEEDBACK_CATEGORIES:
            self.feedback_category = "dislike"
        return self

    def to_dict(self) -> dict:
        return asdict(self)


class FeedbackStore:
    def __init__(self, path: str | Path | None = None):
        self.path = Path(path) if path else PACKAGE_ROOT / "data" / "feedback.jsonl"

    def add(self, record: FeedbackRecord) -> str:
        record.validate()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record.to_dict(), ensure_ascii=False, sort_keys=True) + "\n")
        return record.id

    def list(self) -> list[dict]:
        if not self.path.exists():
            return []
        records = []
        with self.path.open("r", encoding="utf-8") as handle:
            for line in handle:
                if line.strip():
                    records.append(json.loads(line))
        return records

    def update(self, record_id: str, **changes) -> bool:
        records = self.list()
        found = False
        for record in records:
            if record.get("id") == record_id:
                record.update({k: v for k, v in changes.items() if k not in {"response_plan_hidden", "hidden_prompt"}})
                found = True
        if found:
            self._rewrite(records)
        return found

    def delete(self, record_id: str) -> bool:
        records = self.list()
        kept = [record for record in records if record.get("id") != record_id]
        if len(kept) == len(records):
            return False
        self._rewrite(kept)
        return True

    def _rewrite(self, records: list[dict]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("w", encoding="utf-8") as handle:
            for record in records:
                handle.write(json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n")
