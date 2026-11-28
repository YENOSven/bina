"""Apply the human review pass: drop excluded rows, write the bank files
build_columbina_v14_dataset.py actually consumes.

Reads the raw generator output plus review/llm_casual_v14_excluded_ids.txt
(one id per line, from export_review_sample_v14.py), drops excluded rows
from BOTH the reviewed sample and the full raw pool (an excluded id might
have been sampled from either the single-turn or multi-turn raw file), and
writes llm_casual_bank_v14.jsonl / llm_casual_multiturn_v14.jsonl.

Usage:
    python finalize_review_v14.py --scale pilot
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

THIS_DIR = Path(__file__).resolve().parent


def load_jsonl(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def load_excluded_ids(path: Path) -> set[str]:
    if not path.exists():
        return set()
    ids = set()
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        ids.add(line)
    return ids


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scale", choices=["pilot", "full"], default="pilot")
    args = parser.parse_args()

    single_raw_path = THIS_DIR / f"llm_casual_bank_v14.raw.{args.scale}.jsonl"
    multi_raw_path = THIS_DIR / f"llm_casual_multiturn_v14.raw.{args.scale}.jsonl"
    excluded_path = THIS_DIR / "review" / "llm_casual_v14_excluded_ids.txt"

    single_rows = load_jsonl(single_raw_path)
    multi_rows = load_jsonl(multi_raw_path)
    excluded_ids = load_excluded_ids(excluded_path)

    if not single_rows and not multi_rows:
        print(f"No raw content found at {single_raw_path} / {multi_raw_path}. Run the generator first.")
        return 1

    kept_single = [r for r in single_rows if r["id"] not in excluded_ids]
    kept_multi = [r for r in multi_rows if r["id"] not in excluded_ids]

    dropped_single = len(single_rows) - len(kept_single)
    dropped_multi = len(multi_rows) - len(kept_multi)

    single_out = THIS_DIR / "llm_casual_bank_v14.jsonl"
    multi_out = THIS_DIR / "llm_casual_multiturn_v14.jsonl"
    with single_out.open("w", encoding="utf-8") as f:
        for row in kept_single:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    with multi_out.open("w", encoding="utf-8") as f:
        for row in kept_multi:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")

    by_family_single: dict[str, int] = {}
    for r in kept_single:
        by_family_single[r.get("family", "unknown")] = by_family_single.get(r.get("family", "unknown"), 0) + 1

    print(f"Single-turn: kept {len(kept_single)}, dropped {dropped_single} (excluded ids: {len(excluded_ids)})")
    print(f"Multi-turn: kept {len(kept_multi)}, dropped {dropped_multi}")
    print(f"Wrote {single_out}")
    print(f"Wrote {multi_out}")
    print("Single-turn kept by family:", json.dumps(by_family_single, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
