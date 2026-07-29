"""Clean the v9 pre-generated dataset into the final qwen25_v9_sft split.

Re-implements the v7->v8 cleaning pass documented in
data/canon/qwen25_v8_sft/README.md (that pass was run ad hoc and never
checked in as a script) plus one new filter this project didn't have before:
an opening-phrase cap. Audit of v8's train.jsonl found "Short answer:"
alone opening 111/2991 targets (3.7%), traced to a too-small TARGET_PREFIXES
pool in the generator (see build_columbina_v9_dataset.py) glueing a canned
prefix onto reused targets to hit a fixed row quota. Widening that pool
(the v9 generator fix) only helps freshly generated rows; most of v9's
content is still carried forward unchanged from v8, so the opening-phrase
cap here is the filter that actually fixes the measured problem.

Filters, in order:
  1. Template-collision drop: a user turn starting with two or more
     "Capitalized phrase:" prefixes concatenated (leaked generator
     scaffolding, e.g. "Small question: Hot take: small talk is overrated.").
  2. Near-duplicate-scenario collapse: after stripping a single leading
     "Word:" opener from the user turn, scenarios with the same normalized
     prompt collapse to one representative.
  3. Exact-duplicate-target cap at 2 occurrences per split (matches this
     project's own --oversample-factor 2 convention).
  4. Opening-phrase cap at 3 occurrences per split, keyed on the assistant
     target's first 3 words (columbina_engine.quality's own
     _normalize_response/_normalized_opening, reused rather than
     re-derived) -- looser than the full-target cap on purpose, since a
     shared 3-word opening like "I don't know" is often legitimate natural
     language and only a hard structural repeat like "Short answer:" should
     actually get trimmed.

Usage:
    python clean_v8_to_v9.py \
        --train _pregenerated/train.jsonl \
        --validation _pregenerated/validation.jsonl \
        --out-dir .
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[3]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from columbina_engine.quality import _first_words, _normalize_response  # noqa: E402

TEMPLATE_COLLISION_RE = re.compile(r"^(?:[A-Z][A-Za-z']*(?:\s[A-Za-z']+){0,3}:\s*){2,}")
LEADING_OPENER_RE = re.compile(r"^[A-Z][A-Za-z']*(?:\s[A-Za-z']+){0,3}:\s*")

DUPLICATE_TARGET_CAP = 2
OPENING_PHRASE_CAP = 3
# A fixed canned prefix like "Short answer:" is only 2 words; checking a
# 3-word window alone lets it slip through uncapped because the 3rd token is
# actually the first word of whatever variable continuation follows (e.g.
# "short answer i" vs "short answer yes" -- different keys for the same
# canned prefix). Check every window and cap on the tightest one that fires.
OPENING_WORD_COUNTS = (2, 3, 4)


def load_jsonl(path: Path) -> list[dict]:
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            rows.append(json.loads(line))
    return rows


def write_jsonl(path: Path, rows: list[dict]) -> None:
    with path.open("w", encoding="utf-8") as f:
        for row in rows:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")


def user_turns(row: dict) -> list[str]:
    return [m.get("content", "") for m in row.get("messages", []) if m.get("role") == "user"]


def assistant_target(row: dict) -> str:
    for message in reversed(row.get("messages", [])):
        if message.get("role") == "assistant":
            return str(message.get("content") or "")
    return ""


def has_template_collision(row: dict) -> bool:
    return any(TEMPLATE_COLLISION_RE.match(turn.strip()) for turn in user_turns(row) if turn)


def scenario_key(row: dict) -> str:
    turns = user_turns(row)
    if not turns:
        return ""
    stripped = LEADING_OPENER_RE.sub("", turns[0].strip(), count=1)
    return re.sub(r"\s+", " ", stripped).strip().casefold()


def clean_split(rows: list[dict], *, is_validation: bool) -> tuple[list[dict], dict]:
    stats = {
        "input_count": len(rows),
        "dropped_template_collision": 0,
        "collapsed_near_duplicate_scenarios": 0,
        "dropped_duplicate_target_overcap": 0,
        "dropped_opening_phrase_overcap": 0,
    }

    survivors = []
    for row in rows:
        if has_template_collision(row):
            stats["dropped_template_collision"] += 1
            continue
        survivors.append(row)

    seen_scenarios: set[str] = set()
    collapsed = []
    before = len(survivors)
    for row in survivors:
        key = scenario_key(row)
        if key and key in seen_scenarios:
            continue
        if key:
            seen_scenarios.add(key)
        collapsed.append(row)
    stats["collapsed_near_duplicate_scenarios"] = before - len(collapsed)

    target_counts: Counter[str] = Counter()
    capped = []
    for row in collapsed:
        target_key = _normalize_response(assistant_target(row))
        if target_counts[target_key] >= DUPLICATE_TARGET_CAP:
            stats["dropped_duplicate_target_overcap"] += 1
            continue
        target_counts[target_key] += 1
        capped.append(row)

    opening_counts: dict[int, Counter[str]] = {n: Counter() for n in OPENING_WORD_COUNTS}
    final_rows = []
    for row in capped:
        normalized = _normalize_response(assistant_target(row))
        opening_keys = {n: _first_words(normalized, n) for n in OPENING_WORD_COUNTS}
        if any(key and opening_counts[n][key] >= OPENING_PHRASE_CAP for n, key in opening_keys.items()):
            stats["dropped_opening_phrase_overcap"] += 1
            continue
        for n, key in opening_keys.items():
            if key:
                opening_counts[n][key] += 1
        final_rows.append(row)

    stats["final_count"] = len(final_rows)
    stats["max_opening_phrase_count"] = {
        n: (max(counts.values()) if counts else 0) for n, counts in opening_counts.items()
    }
    return final_rows, stats


def raw_prompt_key(row: dict) -> str:
    # Deliberately NOT the opener-stripped scenario_key() used for near-dup
    # collapse -- that key is loose by design (meant to fold "Quick one: X"
    # and "Hot take: X" together within a split). Leakage across splits needs
    # the stricter, unstripped raw prompt so two genuinely different prompts
    # that happen to share a stripped core aren't flagged as a data leak.
    joined = " | ".join(user_turns(row))
    return re.sub(r"[^a-z0-9 ]", "", joined.casefold())


def check_leakage(train: list[dict], validation: list[dict]) -> dict:
    train_targets = {_normalize_response(assistant_target(r)) for r in train}
    val_targets = {_normalize_response(assistant_target(r)) for r in validation}
    train_prompts = {raw_prompt_key(r) for r in train}
    val_prompts = {raw_prompt_key(r) for r in validation}
    return {
        "cross_split_target_overlap": len(train_targets & val_targets),
        "cross_split_prompt_overlap": len(train_prompts & val_prompts),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Clean the v9 pre-generated dataset (v7->v8 filters + opening-phrase cap).")
    parser.add_argument("--train", type=Path, default=Path(__file__).parent / "_pregenerated" / "train.jsonl")
    parser.add_argument("--validation", type=Path, default=Path(__file__).parent / "_pregenerated" / "validation.jsonl")
    parser.add_argument("--out-dir", type=Path, default=Path(__file__).parent)
    args = parser.parse_args()

    train_rows = load_jsonl(args.train)
    validation_rows = load_jsonl(args.validation)

    clean_train, train_stats = clean_split(train_rows, is_validation=False)
    clean_validation, validation_stats = clean_split(validation_rows, is_validation=True)

    leakage = check_leakage(clean_train, clean_validation)
    if leakage["cross_split_target_overlap"] or leakage["cross_split_prompt_overlap"]:
        raise SystemExit(f"Leakage detected after cleaning: {leakage}")

    args.out_dir.mkdir(parents=True, exist_ok=True)
    write_jsonl(args.out_dir / "train.jsonl", clean_train)
    write_jsonl(args.out_dir / "validation.jsonl", clean_validation)

    profile = {
        "version": "qwen25-columbina-style-v9-cleaned-v8",
        "train_count": len(clean_train),
        "validation_count": len(clean_validation),
        "cleaning_stats": {"train": train_stats, "validation": validation_stats},
        "leakage_checks": leakage,
    }
    (args.out_dir / "dataset_profile.json").write_text(
        json.dumps(profile, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    print(json.dumps(profile, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
