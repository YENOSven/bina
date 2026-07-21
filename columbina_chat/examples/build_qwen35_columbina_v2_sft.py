from __future__ import annotations

import argparse
import hashlib
import json
import re
import statistics
import sys
from collections import Counter, defaultdict
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from columbina_engine.character import CharacterConfig


CANON_DIR = PROJECT_ROOT / "data" / "canon"
CANON_TRAIN = CANON_DIR / "qwen_sft" / "train.jsonl"
CANON_VALIDATION = CANON_DIR / "qwen_sft" / "validation.jsonl"
SEED_PATH = CANON_DIR / "columbina_v2_realtime_seed.json"
DEFAULT_OUT = CANON_DIR / "qwen35_v2_sft"


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Build the reviewed mixed SFT set for Qwen3.5 Columbina LoRA v2."
    )
    parser.add_argument("--canon-train", type=Path, default=CANON_TRAIN)
    parser.add_argument("--canon-validation", type=Path, default=CANON_VALIDATION)
    parser.add_argument("--seed", type=Path, default=SEED_PATH)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUT)
    parser.add_argument(
        "--canon-per-quest",
        type=int,
        default=7,
        help="Maximum clean exact-dialogue examples retained per quest and split.",
    )
    parser.add_argument(
        "--seed-validation-percent",
        type=int,
        default=18,
        help="Deterministic holdout percentage for project-authored retention examples.",
    )
    parser.add_argument(
        "--dataset-version",
        default=None,
        help="Version label recorded in the profile/README. Defaults to the output directory name, "
        "so it always matches what was actually built instead of a stale hardcoded string.",
    )
    args = parser.parse_args()
    if args.dataset_version is None:
        args.dataset_version = f"qwen35-columbina-{args.output_dir.name}"

    runtime_system = CharacterConfig.load().realtime_text()
    canon_train = _select_canon(_read_jsonl(args.canon_train), args.canon_per_quest, runtime_system)
    canon_validation = _select_canon(
        _read_jsonl(args.canon_validation), args.canon_per_quest, runtime_system
    )
    seed_train, seed_validation = _load_seed(
        args.seed,
        runtime_system,
        validation_percent=args.seed_validation_percent,
    )

    train = _deduplicate(canon_train + seed_train)
    validation = _deduplicate(canon_validation + seed_validation)
    _assert_no_leakage(train, validation)
    _validate_records(train, "train")
    _validate_records(validation, "validation")

    args.output_dir.mkdir(parents=True, exist_ok=True)
    _write_jsonl(args.output_dir / "train.jsonl", train)
    _write_jsonl(args.output_dir / "validation.jsonl", validation)
    profile = _profile(train, validation, args, runtime_system)
    (args.output_dir / "dataset_profile.json").write_text(
        json.dumps(profile, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    (args.output_dir / "README.md").write_text(_readme(profile), encoding="utf-8")
    print(json.dumps(profile, indent=2, ensure_ascii=False))
    print(f"output={args.output_dir}")
    return 0


def _select_canon(rows: list[dict], per_quest: int, runtime_system: str) -> list[dict]:
    buckets: dict[int, list[dict]] = defaultdict(list)
    for row in rows:
        target = _assistant_text(row)
        if not _clean_canon_target(target):
            continue
        quest_id = int(row.get("quest_id") or 0)
        cleaned = {
            "id": f"canon-{row.get('id')}",
            "source_type": "exact_yatta_quest_dialogue",
            "quest_id": quest_id,
            "source_url": row.get("source_url"),
            "messages": [
                {"role": "system", "content": runtime_system},
                *[
                    {"role": str(message["role"]), "content": str(message["content"]).strip()}
                    for message in row["messages"]
                    if message.get("role") != "system"
                ],
            ],
        }
        buckets[quest_id].append(cleaned)

    selected: list[dict] = []
    for quest_id, candidates in sorted(buckets.items()):
        # Ellipses are authentic in the source, but a quest-only corpus contains
        # them far more often than natural voice conversation should. Keep them
        # available only after clear complete turns from the same quest.
        candidates.sort(
            key=lambda row: (
                "..." in _assistant_text(row),
                _stable_hash(row["id"]),
            )
        )
        selected.extend(candidates[: max(1, per_quest)])
    return selected


def _load_seed(seed_path: Path, runtime_system: str, *, validation_percent: int) -> tuple[list[dict], list[dict]]:
    payload = json.loads(seed_path.read_text(encoding="utf-8"))
    train: list[dict] = []
    validation: list[dict] = []
    for item in payload.get("examples") or []:
        item_id = str(item.get("id") or "").strip()
        messages = item.get("messages")
        if not item_id or not isinstance(messages, list):
            raise ValueError(f"Malformed retention example: {item!r}")
        row = {
            "id": f"retention-{item_id}",
            "source_type": "reviewed_project_authored_retention",
            "source_url": "; ".join(str(value) for value in payload.get("source_basis") or []),
            "messages": [
                {"role": "system", "content": runtime_system},
                *[
                    {"role": str(message["role"]), "content": str(message["content"]).strip()}
                    for message in messages
                ],
            ],
        }
        bucket = _stable_hash(item_id) % 100
        (validation if bucket < validation_percent else train).append(row)
    return train, validation


def _clean_canon_target(text: str) -> bool:
    words = _words(text)
    if not 5 <= len(words) <= 90:
        return False
    lowered = text.casefold().strip(" .!?�")
    if lowered in {"hmm", "hm", "yes", "no", "sure", "alright", "thank you"}:
        return False
    stripped = text.strip()
    # A single mid-sentence ellipsis is a natural pause; more than that, or a
    # line that opens or closes on one, is quest-narrative fragment/lyrical
    # phrasing rather than something a per-quest cap should be forced to keep
    # once a quest runs out of cleaner alternatives.
    if text.count("...") > 1 or stripped.startswith("...") or stripped.endswith("..."):
        return False
    return not bool(re.search(r"(?:^|\s)[<#{}]|�|♪", text))


def _deduplicate(rows: list[dict]) -> list[dict]:
    seen: set[tuple[str, str]] = set()
    kept: list[dict] = []
    for row in rows:
        key = (_normalise(_user_text(row)), _normalise(_assistant_text(row)))
        if key in seen:
            continue
        seen.add(key)
        kept.append(row)
    return kept


def _assert_no_leakage(train: list[dict], validation: list[dict]) -> None:
    train_pairs = {(_normalise(_user_text(row)), _normalise(_assistant_text(row))) for row in train}
    validation_pairs = {(_normalise(_user_text(row)), _normalise(_assistant_text(row))) for row in validation}
    overlap = train_pairs & validation_pairs
    if overlap:
        raise ValueError(f"Train/validation pair leakage: {len(overlap)} pair(s).")


def _validate_records(rows: list[dict], split: str) -> None:
    if not rows:
        raise ValueError(f"{split} is empty.")
    for index, row in enumerate(rows, start=1):
        messages = row.get("messages")
        if not isinstance(messages, list) or len(messages) < 3:
            raise ValueError(f"{split} record {index} has malformed messages.")
        roles = [message.get("role") for message in messages]
        if roles[0] != "system" or roles[-1] != "assistant" or "user" not in roles:
            raise ValueError(f"{split} record {index} has invalid roles: {roles!r}")
        if len(_words(_assistant_text(row))) < 2:
            raise ValueError(f"{split} record {index} has an unusable target.")


def _profile(train: list[dict], validation: list[dict], args: argparse.Namespace, runtime_system: str) -> dict:
    rows = train + validation
    targets = [_assistant_text(row) for row in rows]
    type_counts = Counter(str(row.get("source_type")) for row in rows)
    words = [len(_words(target)) for target in targets]
    return {
        "version": args.dataset_version,
        "canonical_source": "https://gi.yatta.moe/en/archive/quest",
        "canon_source_records": {"train": str(args.canon_train), "validation": str(args.canon_validation)},
        "retention_source": str(args.seed),
        "training_system_prompt": runtime_system,
        "build_invocation": {
            "script": "examples/build_qwen35_columbina_v2_sft.py",
            "canon_per_quest": args.canon_per_quest,
            "seed_validation_percent": args.seed_validation_percent,
            "output_dir": str(args.output_dir),
        },
        "train_count": len(train),
        "validation_count": len(validation),
        "source_type_counts": dict(sorted(type_counts.items())),
        "canon_per_quest": args.canon_per_quest,
        "median_target_words": statistics.median(words),
        "mean_target_words": round(statistics.mean(words), 2),
        "question_fraction": round(sum("?" in target for target in targets) / len(targets), 4),
        "ellipsis_fraction": round(sum("..." in target for target in targets) / len(targets), 4),
        "quality_notes": [
            "Exact quest targets remain verbatim Yatta dialogue after mechanical cleanup.",
            "Retention targets are project-authored style examples, not claims of canonical dialogue.",
            "Short, context-fragmentary quest replies are excluded to avoid a clipped conversational voice.",
            "Validation holds out whole quest examples from the existing quest split and deterministic retention examples.",
        ],
    }


def _readme(profile: dict) -> str:
    invocation = profile["build_invocation"]
    return f"""# {profile['version']}

Built by `{invocation['script']} --canon-per-quest {invocation['canon_per_quest']} --seed-validation-percent {invocation['seed_validation_percent']} --output-dir {invocation['output_dir']}`. It contains {profile['train_count']} training and {profile['validation_count']} validation conversations.

The corpus has two explicitly labelled sources:

- `exact_yatta_quest_dialogue`: mechanically cleaned, verbatim Columbina quest turns from the Firecrawl-extracted Yatta quest archive.
- `reviewed_project_authored_retention`: a small hand-reviewed conversational-retention set. These are not presented as canon quotations. Their job is to preserve natural everyday dialogue, uncertainty, and boundaries that quest-only SFT would otherwise weaken.

The split preserves the original quest-level holdout and a deterministic retention holdout. Do not replace the retention examples with unreviewed synthetic generations; quality of this small section matters more than its size.

The system prompt baked into every row is `CharacterConfig.load().realtime_text()` captured at build time -- the same realtime_core the real runtime and the adapter-gate eval condition on. Re-run this script after editing `config/character.yaml` to refresh a stale prompt snapshot.
"""


def _read_jsonl(path: Path) -> list[dict]:
    if not path.is_file():
        raise FileNotFoundError(path)
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def _write_jsonl(path: Path, rows: list[dict]) -> None:
    path.write_text(
        "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows), encoding="utf-8"
    )


def _assistant_text(row: dict) -> str:
    return str(row["messages"][-1]["content"]).strip()


def _user_text(row: dict) -> str:
    return "\n".join(
        str(message["content"]).strip()
        for message in row["messages"]
        if message.get("role") == "user"
    )


def _words(text: str) -> list[str]:
    return re.findall(r"[A-Za-z][A-Za-z'-]*", text)


def _normalise(text: str) -> str:
    return re.sub(r"[^a-z0-9']+", " ", text.casefold()).strip()


def _stable_hash(value: str) -> int:
    return int(hashlib.sha256(value.encode("utf-8")).hexdigest()[:12], 16)


if __name__ == "__main__":
    raise SystemExit(main())
