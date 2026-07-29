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

DEFAULT_CANON_TRAIN = PROJECT_ROOT / "data" / "canon" / "qwen_sft" / "train.jsonl"
DEFAULT_CANON_VALIDATION = PROJECT_ROOT / "data" / "canon" / "qwen_sft" / "validation.jsonl"
DEFAULT_RETENTION = [
    PROJECT_ROOT / "data" / "canon" / "columbina_v2_realtime_seed.json",
    PROJECT_ROOT / "data" / "canon" / "columbina_v3_conversation_seed.json",
]
DEFAULT_GOLD_EXAMPLES = PROJECT_ROOT / "data" / "gold_examples.jsonl"
DEFAULT_CONTRASTIVE_EXAMPLES = PROJECT_ROOT / "data" / "contrastive_examples.jsonl"
DEFAULT_OUTPUT = PROJECT_ROOT / "data" / "canon" / "qwen25_v2_sft"
DEFAULT_VERSION = "qwen25-columbina-style-v2"

# Train on the exact system prompt the real runtime uses for local inference
# (`FAST_SYSTEM_PROMPT` in examples/realtime_voice_chat.py, and the eval
# harness in evaluate_qwen25_adapter.py both use realtime_text() too) rather
# than a synthetic placeholder. A short generic string here was a real
# train/inference mismatch: the adapter never saw the prompt shape it would
# actually be conditioned on at inference, letting the base model's assistant
# persona reassert itself once a longer, unfamiliar system block showed up.
TRAINING_SYSTEM = CharacterConfig.load().realtime_text()

# Runtime retrieval owns facts; this adapter should primarily learn voice.
LORE_TERMS = {
    "abyss",
    "arlecchino",
    "cataclysm",
    "damselette",
    "dottore",
    "fatui",
    "frostmoon",
    "gnosis",
    "goddess",
    "harbinger",
    "iridescent",
    "khaenri",
    "kuuhenki",
    "kuutar",
    "kuuvahki",
    "lauma",
    "marrow",
    "moon",
    "moon-prayer",
    "moonchanter",
    "nod-krai",
    "rerir",
    "sandrone",
    "solnari",
    "tsaritsa",
    "teyvat",
    "wild hunt",
}

MOJIBAKE_MARKERS = ("\ufffd", "\u00c2", "\u00c3", "\u00e2")
REJECTED_RETENTION_PREFIXES = {"lore", "sandrone", "fatui"}


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Build a conservative Qwen2.5 Columbina style-tuning corpus."
    )
    parser.add_argument("--canon-train", type=Path, default=DEFAULT_CANON_TRAIN)
    parser.add_argument("--canon-validation", type=Path, default=DEFAULT_CANON_VALIDATION)
    parser.add_argument("--retention", type=Path, nargs="+", default=DEFAULT_RETENTION)
    parser.add_argument("--gold-examples", type=Path, default=DEFAULT_GOLD_EXAMPLES)
    parser.add_argument("--contrastive-examples", type=Path, default=DEFAULT_CONTRASTIVE_EXAMPLES)
    parser.add_argument(
        "--extra-examples",
        type=Path,
        nargs="+",
        default=[],
        help="Additional JSONL file(s) in the gold_examples.jsonl flat {user, assistant, ...} schema. "
        "Unlike --gold-examples, these are recorded under source_type "
        "'candidate_generated_example' rather than 'reviewed_gold_example' -- use this for large "
        "AI-drafted batches that have not been through the project's per-line manual approval step, "
        "so the distinction stays visible in dataset_profile.json rather than silently blending into "
        "the hand-reviewed gold set.",
    )
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--dataset-version", default=DEFAULT_VERSION)
    parser.add_argument("--canon-train-limit", type=int, default=10000)
    parser.add_argument("--canon-validation-limit", type=int, default=10000)
    parser.add_argument("--per-quest-limit", type=int, default=100)
    parser.add_argument(
        "--include-retention",
        action="store_true",
        help="Include project-authored retention examples. Canon-only is the safer default.",
    )
    parser.add_argument(
        "--no-gold-examples",
        dest="include_gold_examples",
        action="store_false",
        default=True,
        help="Exclude data/gold_examples.jsonl (49 unique hand-reviewed short in-character turns, "
        "catalogued under 150 mode/tag rows). Included by default -- it is already reviewed, small, "
        "and directly targets voice/brevity.",
    )
    parser.add_argument(
        "--no-contrastive-examples",
        dest="include_contrastive_examples",
        action="store_false",
        default=True,
        help="Exclude the `preferred` side of data/contrastive_examples.jsonl (10 unique hand-reviewed "
        "pairs, catalogued under 100 rows). Included by default. Only `preferred` targets are trained "
        "on; `rejected` is not used as a training target by this plain-SFT builder.",
    )
    parser.add_argument(
        "--oversample-modes",
        nargs="+",
        default=[],
        help="gold_examples.jsonl `mode` values to duplicate in the TRAIN split only (never validation, "
        "to keep the loss estimate unbiased). Use this to raise an underrepresented category's gradient "
        "share without inflating apparent variety -- pair it with actually writing more unique examples "
        "for that mode, not as a substitute for it. Example: --oversample-modes false_premise identity.",
    )
    parser.add_argument(
        "--oversample-factor",
        type=int,
        default=2,
        help="How many total times each matching row appears in TRAIN (2 = one duplicate added). "
        "Only applies to modes named in --oversample-modes.",
    )
    args = parser.parse_args()

    canon_train = _select_canon(
        _read_jsonl(args.canon_train),
        limit=args.canon_train_limit,
        per_quest_limit=args.per_quest_limit,
    )
    canon_validation = _select_canon(
        _read_jsonl(args.canon_validation),
        limit=args.canon_validation_limit,
        per_quest_limit=args.per_quest_limit,
    )
    retention_train: list[dict] = []
    retention_validation: list[dict] = []
    if args.include_retention:
        for retention_path in args.retention:
            r_train, r_validation = _select_retention(retention_path)
            retention_train.extend(r_train)
            retention_validation.extend(r_validation)
    gold_train, gold_validation = (
        _select_gold_examples(args.gold_examples) if args.include_gold_examples else ([], [])
    )
    contrastive_train, contrastive_validation = (
        _select_contrastive_preferred(args.contrastive_examples)
        if args.include_contrastive_examples
        else ([], [])
    )
    extra_train: list[dict] = []
    extra_validation: list[dict] = []
    for extra_path in args.extra_examples:
        e_train, e_validation = _select_gold_examples(extra_path, source_type="candidate_generated_example")
        extra_train.extend(e_train)
        extra_validation.extend(e_validation)

    train = _dedupe([*canon_train, *retention_train, *gold_train, *contrastive_train, *extra_train])
    train_pairs = {_row_pair(row) for row in train}
    validation = _dedupe(
        [
            *canon_validation,
            *retention_validation,
            *gold_validation,
            *contrastive_validation,
            *extra_validation,
        ],
        excluded_pairs=train_pairs,
    )
    oversample_counts: dict[str, int] = {}
    if args.oversample_modes and args.oversample_factor > 1:
        train, oversample_counts = _oversample(train, modes=args.oversample_modes, factor=args.oversample_factor)
    _validate(train, validation)

    args.output.mkdir(parents=True, exist_ok=True)
    _write_jsonl(args.output / "train.jsonl", train)
    _write_jsonl(args.output / "validation.jsonl", validation)
    profile = _profile(train, validation)
    profile.update(
        {
            "version": args.dataset_version,
            "training_system": TRAINING_SYSTEM,
            "sources": {
                "canon_train": str(args.canon_train.resolve()),
                "canon_validation": str(args.canon_validation.resolve()),
                "retention": [str(path.resolve()) for path in args.retention],
                "gold_examples": str(args.gold_examples.resolve()),
                "contrastive_examples": str(args.contrastive_examples.resolve()),
                "extra_examples": [str(path.resolve()) for path in args.extra_examples],
            },
            "selection": {
                "canon_train_limit": args.canon_train_limit,
                "canon_validation_limit": args.canon_validation_limit,
                "per_quest_limit": args.per_quest_limit,
                "excluded_retention_prefixes": sorted(REJECTED_RETENTION_PREFIXES),
                "include_retention": args.include_retention,
                "include_gold_examples": args.include_gold_examples,
                "include_contrastive_examples": args.include_contrastive_examples,
                "extra_examples_count": len(args.extra_examples),
                "oversample_modes": args.oversample_modes,
                "oversample_factor": args.oversample_factor if args.oversample_modes else 1,
                "oversampled_unique_row_counts": oversample_counts,
                "purpose": (
                    "canonical cadence plus reviewed open conversation; runtime retrieval owns lore"
                    if args.include_retention
                    else "canonical cadence only; runtime retrieval owns lore"
                ),
            },
        }
    )
    (args.output / "dataset_profile.json").write_text(
        json.dumps(profile, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    retention_note = (
        "It also includes a small, manually reviewed set of project-authored open-conversation examples "
        "to teach ordinary dialogue without adding synthetic lore. "
        if args.include_retention
        else "Project-authored conversation examples are excluded. "
    )
    gold_note = (
        "It includes data/gold_examples.jsonl: 49 unique hand-reviewed short in-character turns "
        "(casual, affectionate, comfort, conflict, playful, practical, lore, and out-of-character "
        "boundary/refusal cases), catalogued under 150 mode/tag entries for the runtime few-shot "
        "system but deduplicated to their unique pairs here. Written to be spoken standalone. "
        if args.include_gold_examples
        else "Gold examples are excluded. "
    )
    contrastive_note = (
        "It includes the preferred side of data/contrastive_examples.jsonl: 10 unique hand-reviewed "
        "pairs (out of 100 catalogued rows) each labelled with the specific failure mode its rejected "
        "alternative demonstrates (too long, unrequested reflection, unsupported lore certainty, mood "
        "mismatch, and similar); only the preferred target is trained on. "
        if args.include_contrastive_examples
        else "Contrastive preferred examples are excluded. "
    )
    extra_note = (
        f"It also includes {len(args.extra_examples)} additional batch file(s) of "
        "`candidate_generated_example` rows (see `sources.extra_examples` in dataset_profile.json for "
        "exact paths) -- large character-consistent batches drafted for this training round that have "
        "not been through the project's per-line manual approval step, unlike gold_examples.jsonl. "
        if args.extra_examples
        else ""
    )
    (args.output / "README.md").write_text(
        f"# {args.dataset_version}\n\n"
        "This response-only SFT corpus contains mechanically filtered, verbatim Yatta quest dialogue. "
        f"{retention_note}{gold_note}{contrastive_note}{extra_note}Runtime local retrieval experts own factual grounding.\n\n"
        "Train and validation retain the original quest-level separation. Targets are deduplicated "
        "across both splits. The system text is the real runtime's realtime_core prompt from "
        "config/character.yaml (the same one local inference and the adapter-gate eval use), not a "
        "synthetic placeholder, so training and inference see the same prompt shape.\n",
        encoding="utf-8",
    )
    print(json.dumps(profile, indent=2, ensure_ascii=False))
    return 0


def _select_canon(rows: list[dict], *, limit: int, per_quest_limit: int) -> list[dict]:
    by_quest: dict[int, list[tuple[float, dict]]] = defaultdict(list)
    for row in rows:
        if not _eligible_canon(row):
            continue
        normalized = _normalized_row(row, source_type="exact_yatta_style_dialogue")
        by_quest[int(row.get("quest_id") or 0)].append((_canon_score(normalized), normalized))
    for candidates in by_quest.values():
        candidates.sort(key=lambda item: (-item[0], str(item[1].get("id") or "")))

    selected: list[dict] = []
    quest_ids = sorted(by_quest)
    for rank in range(max(1, per_quest_limit)):
        for quest_id in quest_ids:
            candidates = by_quest[quest_id]
            if rank < len(candidates):
                selected.append(candidates[rank][1])
                if len(selected) >= limit:
                    return selected
    return selected


def _eligible_canon(row: dict) -> bool:
    user = _role_text(row, "user")
    target = _assistant_text(row)
    user_words = len(user.split())
    target_words = len(target.split())
    if not 2 <= user_words <= 90 or not 4 <= target_words <= 45:
        return False
    if any(marker in user or marker in target for marker in MOJIBAKE_MARKERS):
        return False
    if any(marker in target for marker in ("*", "#", "<", ">", "[", "]", "\u266a")):
        return False
    if target.count("...") > 1 or target.startswith(("...", "(", "-")) or target.endswith("..."):
        return False
    if not re.search(r"[.!?][\"']?$", target):
        return False
    if re.match(r"^(columbina|the damselette|assistant)\s*:", target, re.IGNORECASE):
        return False
    return _lore_density(target) == 0


def _canon_score(row: dict) -> float:
    target = _assistant_text(row)
    words = len(target.split())
    score = 40.0 - abs(words - 18) * 0.8
    score += 4.0 if re.search(r"\b(i|me|my|you|your)\b", target, re.IGNORECASE) else 0.0
    score += 3.0 if "?" in target else 0.0
    score += 2.0 if re.search(r"\b(actually|anyway|alright|perhaps|seems|suppose|think)\b", target, re.IGNORECASE) else 0.0
    score -= _lore_density(target) * 8.0
    score -= target.count("...") * 3.0
    return score


def _select_retention(path: Path) -> tuple[list[dict], list[dict]]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    train: list[dict] = []
    validation: list[dict] = []
    for example in payload.get("examples") or []:
        prefix = str(example.get("id") or "").split("-", 1)[0].casefold()
        if prefix in REJECTED_RETENTION_PREFIXES:
            continue
        row = _normalized_row(
            {
                # path.stem keeps ids unique across multiple retention files
                # (v2 and v3 both use prefixes like "emotion-001").
                "id": f"retention-{path.stem}-{example.get('id')}",
                "messages": example.get("messages") or [],
            },
            source_type="reviewed_conversation_retention",
        )
        bucket = int(hashlib.sha256(str(row["id"]).encode("utf-8")).hexdigest()[:8], 16) % 5
        (validation if bucket == 0 else train).append(row)
    return train, validation


def _select_gold_examples(
    path: Path, *, source_type: str = "reviewed_gold_example"
) -> tuple[list[dict], list[dict]]:
    """Hand-authored short in-character turns in the flat {user, assistant} schema.

    Also used for `--extra-examples` batches (with source_type overridden to
    "candidate_generated_example") so a large AI-drafted batch shares the same
    loader/filter/split logic without silently being recorded as manually
    reviewed. `path.stem` keeps ids unique across multiple such files.

    For the default `data/gold_examples.jsonl`: the file has 150 rows, but
    only 49 are unique (user, assistant) pairs -- the same reviewed line is
    deliberately catalogued under several mode/tag entries (e.g. both
    "casual" and "playful") for the runtime few-shot retrieval system's
    matching, not meant as 150 independent training signals. `_dedupe()`'s
    pair-based key naturally collapses this back to the 49 unique pairs.
    Unlike quest dialogue, these were written to be spoken standalone, so no
    lore-density/length filtering is applied.
    """

    train: list[dict] = []
    validation: list[dict] = []
    for example in _read_jsonl(path):
        if not example.get("enabled", True):
            continue
        row = _normalized_row(
            {
                "id": f"{path.stem}-{example.get('id')}",
                "messages": [
                    {"role": "user", "content": str(example.get("user") or "")},
                    {"role": "assistant", "content": str(example.get("assistant") or "")},
                ],
                "mode": example.get("mode"),
            },
            source_type=source_type,
        )
        bucket = int(hashlib.sha256(str(row["id"]).encode("utf-8")).hexdigest()[:8], 16) % 5
        (validation if bucket == 0 else train).append(row)
    return train, validation


def _select_contrastive_preferred(path: Path) -> tuple[list[dict], list[dict]]:
    """The `preferred` side of hand-reviewed preferred/rejected pairs.

    The file has 100 rows but only 10 unique (user, preferred) pairs, for the
    same reason as `_select_gold_examples`: repeated across several rejected
    counter-examples that share the same correct answer. Only `preferred` is
    used as a plain-SFT training target here. `rejected` is not fed to this
    builder at all -- each pair's `reason` tags (e.g. "too long",
    "unrequested reflection", "unsupported lore certainty") name this
    project's own documented failure modes, and are used instead as source
    material for the new candidate-conversation review batch, not as
    negative training examples for a plain next-token objective.
    """

    train: list[dict] = []
    validation: list[dict] = []
    for example in _read_jsonl(path):
        row = _normalized_row(
            {
                "id": f"contrastive-{example.get('id')}",
                "messages": [
                    {"role": "user", "content": str(example.get("user") or "")},
                    {"role": "assistant", "content": str(example.get("preferred") or "")},
                ],
            },
            source_type="reviewed_contrastive_preferred",
        )
        bucket = int(hashlib.sha256(str(row["id"]).encode("utf-8")).hexdigest()[:8], 16) % 5
        (validation if bucket == 0 else train).append(row)
    return train, validation


def _normalized_row(row: dict, *, source_type: str) -> dict:
    normalized = {
        "id": str(row.get("id") or ""),
        "source_type": source_type,
        "messages": [
            {"role": "system", "content": TRAINING_SYSTEM},
            {"role": "user", "content": _role_text(row, "user").strip()},
            {"role": "assistant", "content": _assistant_text(row).strip()},
        ],
    }
    for key in ("quest_id", "chapter_title", "source_url", "mode"):
        if row.get(key) not in (None, ""):
            normalized[key] = row[key]
    return normalized


def _row_pair(row: dict) -> tuple[str, str]:
    return (_role_text(row, "user").strip().casefold(), _assistant_text(row).casefold())


def _oversample(train: list[dict], *, modes: list[str], factor: int) -> tuple[list[dict], dict[str, int]]:
    # Runs after _dedupe(), on TRAIN only. Duplicating before dedup would be a
    # no-op: _dedupe()'s pair-based `seen` set would immediately collapse the
    # copies back to one. Validation is untouched so its loss stays an
    # unbiased estimate; duplicated rows don't introduce new (user, assistant)
    # pairs, so the existing train/validation leakage check is unaffected.
    mode_set = set(modes)
    counts: dict[str, int] = {mode: 0 for mode in modes}
    oversampled: list[dict] = []
    for row in train:
        oversampled.append(row)
        mode = row.get("mode")
        if mode in mode_set:
            counts[mode] += 1
            for copy_index in range(2, factor + 1):
                duplicate = dict(row)
                duplicate["id"] = f"{row['id']}-os{copy_index}"
                oversampled.append(duplicate)
    return oversampled, counts


def _dedupe(rows: list[dict], *, excluded_pairs: set[tuple[str, str]] | None = None) -> list[dict]:
    # Dedupe by the full (user, assistant) pair, not the assistant text alone.
    # Gold/contrastive examples intentionally reuse the same short answer
    # across several differently-phrased prompts (e.g. "Waiting for you,
    # apparently." legitimately answers both "What are you doing?" and "What's
    # up?"); target-only dedup was silently discarding most of that reviewed
    # data, keeping only the first prompt each answer happened to appear under.
    seen = set(excluded_pairs or ())
    result = []
    for row in rows:
        pair = _row_pair(row)
        if not pair[1] or pair in seen:
            continue
        seen.add(pair)
        result.append(row)
    return result


def _validate(train: list[dict], validation: list[dict]) -> None:
    if not train or not validation:
        raise SystemExit("Training and validation must both contain examples.")
    train_pairs = {_row_pair(row) for row in train}
    validation_pairs = {_row_pair(row) for row in validation}
    overlap = train_pairs & validation_pairs
    if overlap:
        raise SystemExit(f"Target leakage between train and validation: {len(overlap)}")
    train_quests = {row.get("quest_id") for row in train if row.get("quest_id") is not None}
    validation_quests = {row.get("quest_id") for row in validation if row.get("quest_id") is not None}
    quest_overlap = train_quests & validation_quests
    if quest_overlap:
        raise SystemExit(f"Quest leakage between train and validation: {sorted(quest_overlap)}")
    for split, rows in (("train", train), ("validation", validation)):
        for index, row in enumerate(rows, start=1):
            roles = [message.get("role") for message in row.get("messages") or []]
            if roles != ["system", "user", "assistant"]:
                raise SystemExit(f"{split} row {index} has invalid roles: {roles}")


def _profile(train: list[dict], validation: list[dict]) -> dict:
    all_rows = [*train, *validation]
    word_counts = [len(_assistant_text(row).split()) for row in all_rows]
    return {
        "train_count": len(train),
        "validation_count": len(validation),
        "source_type_counts": dict(sorted(Counter(row["source_type"] for row in all_rows).items())),
        "train_quest_count": len({row.get("quest_id") for row in train if row.get("quest_id") is not None}),
        "validation_quest_count": len({row.get("quest_id") for row in validation if row.get("quest_id") is not None}),
        "unique_target_count": len({_assistant_text(row).casefold() for row in all_rows}),
        "median_target_words": statistics.median(word_counts),
        "mean_target_words": round(statistics.mean(word_counts), 2),
    }


def _lore_density(text: str) -> int:
    lowered = text.casefold()
    return sum(1 for term in LORE_TERMS if term in lowered)


def _role_text(row: dict, role: str) -> str:
    for message in row.get("messages") or []:
        if message.get("role") == role:
            return str(message.get("content") or "")
    return ""


def _assistant_text(row: dict) -> str:
    return _role_text(row, "assistant")


def _read_jsonl(path: Path) -> list[dict]:
    if not path.is_file():
        raise SystemExit(f"Missing JSONL source: {path}")
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def _write_jsonl(path: Path, rows: list[dict]) -> None:
    path.write_text(
        "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows),
        encoding="utf-8",
    )


if __name__ == "__main__":
    raise SystemExit(main())
