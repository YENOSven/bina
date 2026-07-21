from __future__ import annotations

import json
import re
from pathlib import Path

from columbina_engine.config import PACKAGE_ROOT
from columbina_engine.feedback import FeedbackStore


def build_review_queue(feedback_path: str | Path | None = None, output_path: str | Path | None = None) -> dict:
    store = FeedbackStore(feedback_path)
    records = store.list()
    output = Path(output_path) if output_path else PACKAGE_ROOT / "data" / "training_review_queue.jsonl"
    output.parent.mkdir(parents=True, exist_ok=True)
    count = 0
    seen = set()
    with output.open("w", encoding="utf-8") as handle:
        for record in records:
            item = _queue_item(record)
            key = json.dumps(item, sort_keys=True)
            if key in seen:
                continue
            seen.add(key)
            handle.write(json.dumps(item, ensure_ascii=False, sort_keys=True) + "\n")
            count += 1
    return {"path": str(output), "records": count}


def export_approved_feedback(
    feedback_path: str | Path | None = None,
    output_dir: str | Path | None = None,
) -> dict:
    records = [record for record in FeedbackStore(feedback_path).list() if record.get("reviewed") and record.get("approved")]
    directory = Path(output_dir) if output_dir else PACKAGE_ROOT / "data" / "future_training"
    directory.mkdir(parents=True, exist_ok=True)
    supervised_path = directory / "supervised_examples.jsonl"
    preference_path = directory / "preference_pairs.jsonl"
    supervised_seen: set[str] = set()
    preference_seen: set[str] = set()
    supervised_count = 0
    preference_count = 0
    with supervised_path.open("w", encoding="utf-8") as supervised, preference_path.open("w", encoding="utf-8") as preference:
        for record in records:
            edited = _clean_private(record.get("edited_response") or "")
            original = _clean_private(record.get("original_response") or "")
            prompt = _clean_private(record.get("user_message") or "")
            if edited:
                item = {
                    "messages": [{"role": "user", "content": prompt}, {"role": "assistant", "content": edited}],
                    "metadata": {"source": "user_edited", "reviewed": True, "mode": record.get("response_plan", {}).get("mode")},
                }
                key = json.dumps(item, sort_keys=True)
                if key not in supervised_seen:
                    supervised.write(json.dumps(item, ensure_ascii=False, sort_keys=True) + "\n")
                    supervised_seen.add(key)
                    supervised_count += 1
            if edited and original and edited != original:
                item = {
                    "prompt": prompt,
                    "chosen": edited,
                    "rejected": original,
                    "reason": record.get("feedback_category", "better_wording"),
                }
                key = json.dumps(item, sort_keys=True)
                if key not in preference_seen:
                    preference.write(json.dumps(item, ensure_ascii=False, sort_keys=True) + "\n")
                    preference_seen.add(key)
                    preference_count += 1
    return {
        "supervised_path": str(supervised_path),
        "preference_path": str(preference_path),
        "supervised_records": supervised_count,
        "preference_records": preference_count,
    }


def _queue_item(record: dict) -> dict:
    allowed = {
        "id",
        "conversation_context_id",
        "user_message",
        "original_response",
        "edited_response",
        "feedback_category",
        "selected_generation_settings",
        "response_plan",
        "retrieved_example_ids",
        "retrieved_lore_ids",
        "retrieved_memory_ids",
        "timestamp",
    }
    return {key: _clean_private(value) if isinstance(value, str) else value for key, value in record.items() if key in allowed}


def _clean_private(text: str) -> str:
    text = re.sub(r"[A-Za-z]:\\Users\\[^\\\s]+", "[local-user-path]", text)
    text = re.sub(r"[\w.+-]+@[\w.-]+\.[a-zA-Z]{2,}", "[email]", text)
    return text
