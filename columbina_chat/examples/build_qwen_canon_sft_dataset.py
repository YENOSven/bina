from __future__ import annotations

import argparse
import hashlib
import json
import re
import statistics
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from columbina_engine.config import PACKAGE_ROOT


SOURCE = PACKAGE_ROOT / "data" / "canon" / "yatta_columbina_quests.json"
OUT_DIR = PACKAGE_ROOT / "data" / "canon" / "qwen_sft"
SYSTEM_TEXT = (
    "You are Columbina Hyposelenia. Speak as yourself in clear natural dialogue and return only your spoken words."
)


def main() -> int:
    parser = argparse.ArgumentParser(description="Build clean canon-only Qwen SFT pairs from Yatta quests.")
    parser.add_argument("--source", type=Path, default=SOURCE)
    parser.add_argument("--output-dir", type=Path, default=OUT_DIR)
    parser.add_argument("--validation-percent", type=int, default=10)
    args = parser.parse_args()

    quests = json.loads(args.source.read_text(encoding="utf-8"))
    records = build_records(quests)
    train, validation = split_by_quest(records, validation_percent=args.validation_percent)
    args.output_dir.mkdir(parents=True, exist_ok=True)
    _write_jsonl(args.output_dir / "train.jsonl", train)
    _write_jsonl(args.output_dir / "validation.jsonl", validation)
    profile = build_style_profile(quests, train, validation)
    (args.output_dir / "dataset_profile.json").write_text(
        json.dumps(profile, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    (args.output_dir / "README.md").write_text(_dataset_readme(profile), encoding="utf-8")

    print(f"train={len(train)} validation={len(validation)}")
    print(f"unique_quests={profile['quest_count']} unique_targets={profile['unique_target_count']}")
    print(f"output={args.output_dir}")
    return 0


def build_records(quests: list[dict]) -> list[dict]:
    records: list[dict] = []
    seen_targets: set[str] = set()
    for quest in quests:
        dialogue = list(quest.get("dialogue") or [])
        index = 0
        while index < len(dialogue):
            if not dialogue[index].get("is_columbina"):
                index += 1
                continue

            target_rows = []
            cursor = index
            while cursor < len(dialogue) and dialogue[cursor].get("is_columbina") and len(target_rows) < 4:
                row = dialogue[cursor]
                if target_rows and not _loosely_adjacent(target_rows[-1], row):
                    break
                target_rows.append(row)
                cursor += 1

            target_parts = [_clean_spoken(row.get("text")) for row in target_rows]
            target_parts = [part for part in target_parts if _usable_target(part)]
            target = " ".join(target_parts).strip()
            normalized_target = _normalized(target)
            if not target or normalized_target in seen_targets:
                index = max(index + 1, cursor)
                continue

            context_rows = []
            back = index - 1
            while back >= 0 and len(context_rows) < 3:
                row = dialogue[back]
                if row.get("is_columbina"):
                    break
                if context_rows and not _loosely_adjacent(row, context_rows[0]):
                    break
                text = _clean_context(row.get("text"))
                if text:
                    context_rows.insert(0, {**row, "clean_text": text})
                back -= 1
            user_text = _format_context(context_rows)
            if not _usable_context(user_text):
                index = max(index + 1, cursor)
                continue

            seen_targets.add(normalized_target)
            quest_id = int(quest.get("quest_id") or 0)
            records.append(
                {
                    "id": f"yatta-{quest_id}-{target_rows[0].get('node_id')}",
                    "quest_id": quest_id,
                    "chapter_title": quest.get("chapter_title"),
                    "source_url": quest.get("source_url"),
                    "messages": [
                        {"role": "system", "content": SYSTEM_TEXT},
                        {"role": "user", "content": user_text},
                        {"role": "assistant", "content": target},
                    ],
                }
            )
            index = max(index + 1, cursor)
    return records


def split_by_quest(records: list[dict], *, validation_percent: int) -> tuple[list[dict], list[dict]]:
    validation_percent = max(1, min(40, int(validation_percent)))
    train: list[dict] = []
    validation: list[dict] = []
    for record in records:
        bucket = int(hashlib.sha256(str(record["quest_id"]).encode("ascii")).hexdigest()[:8], 16) % 100
        (validation if bucket < validation_percent else train).append(record)
    return train, validation


def build_style_profile(quests: list[dict], train: list[dict], validation: list[dict]) -> dict:
    targets = [record["messages"][-1]["content"] for record in train + validation]
    word_counts = [len(_words(text)) for text in targets]
    starts = Counter(_words(text)[0].casefold() for text in targets if _words(text))
    return {
        "source": str(SOURCE),
        "quest_count": len({record["quest_id"] for record in train + validation}),
        "train_count": len(train),
        "validation_count": len(validation),
        "unique_target_count": len({_normalized(text) for text in targets}),
        "median_target_words": statistics.median(word_counts) if word_counts else 0,
        "mean_target_words": round(statistics.mean(word_counts), 2) if word_counts else 0,
        "question_fraction": round(sum("?" in text for text in targets) / max(1, len(targets)), 4),
        "exclamation_fraction": round(sum("!" in text for text in targets) / max(1, len(targets)), 4),
        "ellipsis_fraction": round(sum("..." in text for text in targets) / max(1, len(targets)), 4),
        "common_first_words": starts.most_common(20),
        "filters": [
            "parenthetical internal monologue",
            "singing-only glyphs",
            "template placeholders",
            "empty or punctuation-only lines",
            "exact duplicate targets",
            "targets above 90 words",
        ],
    }


def _loosely_adjacent(left: dict, right: dict) -> bool:
    left_order = left.get("source_order")
    right_order = right.get("source_order")
    if isinstance(left_order, int) and isinstance(right_order, int):
        return 0 <= right_order - left_order <= 2
    left_node = str(left.get("node_id") or "")
    right_node = str(right.get("node_id") or "")
    left_next = str(left.get("next_id") or "")
    if left_node and left_node == right_node:
        return True
    if left_next and left_next == right_node:
        return True
    try:
        return abs(int(right_node.split("-")[0]) - int(left_node.split("-")[0])) <= 2
    except (TypeError, ValueError):
        return False


def _clean_spoken(value) -> str:
    text = " ".join(str(value or "").split()).strip()
    if text.startswith("(") and text.endswith(")"):
        return ""
    if "#" in text or "{RUBY" in text or "♪" in text:
        return ""
    text = text.replace("*sigh*", "").replace("*chuckle*", "")
    return re.sub(r"\s+", " ", text).strip()


def _clean_context(value) -> str:
    text = " ".join(str(value or "").split()).strip()
    if not text or "#" in text or "{RUBY" in text or "♪" in text:
        return ""
    if text.startswith("(") and text.endswith(")"):
        return ""
    return text if _words(text) else ""


def _usable_target(text: str) -> bool:
    word_count = len(_words(text))
    return 2 <= word_count <= 90 and not _malformed(text)


def _usable_context(text: str) -> bool:
    word_count = len(_words(text))
    return 2 <= word_count <= 130 and not _malformed(text)


def _malformed(text: str) -> bool:
    return bool(re.search(r"(?:^|\s)[<>#{}]|\ufffd", text))


def _format_context(rows: list[dict]) -> str:
    if not rows:
        return ""
    if len(rows) == 1:
        return rows[0]["clean_text"]
    lines = []
    for row in rows:
        role = str(row.get("role") or "").strip()
        lines.append(f"{role}: {row['clean_text']}" if role else row["clean_text"])
    return "\n".join(lines)


def _words(text: str) -> list[str]:
    return re.findall(r"[A-Za-z][A-Za-z'-]*", text)


def _normalized(text: str) -> str:
    return re.sub(r"[^a-z0-9']+", " ", text.casefold()).strip()


def _write_jsonl(path: Path, rows: list[dict]) -> None:
    path.write_text(
        "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows),
        encoding="utf-8",
    )


def _dataset_readme(profile: dict) -> str:
    return f"""# Columbina Canon Qwen SFT Dataset

This dataset is derived only from exact Yatta quest dialogue. It contains {profile['train_count']} training pairs and {profile['validation_count']} validation pairs across {profile['quest_count']} quests.

Each target is a real Columbina or The Damselette spoken turn. The input is the immediately preceding dialogue context when that context is available and connected in the quest graph.

The split is by quest ID, not random row, which prevents alternate lines from the same quest leaking into both train and validation. Internal monologue, singing-only glyphs, unresolved templates, malformed text, and duplicate targets are excluded.

This corpus teaches observed voice and conversational reactions. It should be mixed with a smaller clean general-conversation retention set before production training so Qwen does not forget ordinary user requests or overfit to quest exposition.
"""


if __name__ == "__main__":
    raise SystemExit(main())
