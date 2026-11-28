"""Export a stratified human-review sample from generate_llm_casual_bank_v14.py's
raw output, before that content is treated as final.

Per TRAINING_GATE.md's manual-approval requirement, LLM-generated content
doesn't go straight into the dataset -- this pulls a representative sample
(stratified by family, over-weighting multi-turn since that's where
topic-fixation risk concentrates) into a skimmable markdown file plus a
machine-readable manifest, so a human can flag rows to cut before
finalize_review_v14.py produces the files build_columbina_v14_dataset.py
actually consumes.

Usage:
    python export_review_sample_v14.py --scale pilot
    python export_review_sample_v14.py --scale full --sample-size 150
"""

from __future__ import annotations

import argparse
import collections
import json
import random
from pathlib import Path

THIS_DIR = Path(__file__).resolve().parent


def load_jsonl(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def stratified_sample(rows: list[dict], sample_size: int, rng: random.Random) -> list[dict]:
    if len(rows) <= sample_size:
        return list(rows)
    by_family = collections.defaultdict(list)
    for row in rows:
        by_family[row.get("family", "unknown")].append(row)
    families = list(by_family.keys())
    per_family = max(1, sample_size // max(len(families), 1))
    picked: list[dict] = []
    for fam in families:
        bucket = by_family[fam]
        rng.shuffle(bucket)
        picked.extend(bucket[:per_family])
    if len(picked) < sample_size:
        remaining = [r for r in rows if r not in picked]
        rng.shuffle(remaining)
        picked.extend(remaining[: sample_size - len(picked)])
    rng.shuffle(picked)
    return picked[:sample_size]


def render_markdown(single_sample: list[dict], multi_sample: list[dict]) -> str:
    lines = [
        "# v14 LLM-casual content: review sample",
        "",
        "For each row you don't want kept, copy its `id` into "
        "`llm_casual_v14_excluded_ids.txt` (one id per line), then run "
        "`finalize_review_v14.py`.",
        "",
        f"## Single-turn ({len(single_sample)} rows)",
        "",
    ]
    for row in single_sample:
        lines.append(f"### `{row['id']}` -- {row.get('family', '')} / {row.get('mode', '')}")
        lines.append(f"- **User:** {row['prompt']}")
        lines.append(f"- **Columbina:** {row['target']}")
        lines.append("")
    lines.append(f"## Multi-turn ({len(multi_sample)} scenes)")
    lines.append("")
    for row in multi_sample:
        lines.append(f"### `{row['id']}` -- {row.get('family', '')} / {row.get('mode', '')}")
        turns = row.get("turns") or []
        for i, turn in enumerate(turns):
            speaker = "User" if i % 2 == 0 else "Columbina"
            lines.append(f"- **{speaker}:** {turn}")
        lines.append("")
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scale", choices=["pilot", "full"], default="pilot")
    parser.add_argument("--sample-size", type=int, default=None)
    parser.add_argument("--seed", type=int, default=99)
    args = parser.parse_args()

    single_path = THIS_DIR / f"llm_casual_bank_v14.raw.{args.scale}.jsonl"
    multi_path = THIS_DIR / f"llm_casual_multiturn_v14.raw.{args.scale}.jsonl"
    single_rows = load_jsonl(single_path)
    multi_rows = load_jsonl(multi_path)

    if not single_rows and not multi_rows:
        print(f"No raw content found at {single_path} / {multi_path}. Run the generator first.")
        return 1

    rng = random.Random(args.seed)
    if args.scale == "pilot":
        # Pilot is small enough to review essentially in full.
        single_sample = list(single_rows)
        multi_sample = list(multi_rows)
    else:
        sample_size = args.sample_size or 150
        # Over-weight multi-turn: ~40% of a 150-row sample even though it's a
        # much smaller share of the raw pool, since that's where
        # topic-fixation risk concentrates.
        multi_target = min(len(multi_rows), max(30, sample_size * 2 // 5))
        single_target = max(1, sample_size - multi_target)
        single_sample = stratified_sample(single_rows, single_target, rng)
        multi_sample = stratified_sample(multi_rows, multi_target, rng)

    review_dir = THIS_DIR / "review"
    review_dir.mkdir(exist_ok=True)

    md_path = review_dir / f"llm_casual_review_v14.{args.scale}.md"
    manifest_path = review_dir / f"llm_casual_review_v14.{args.scale}.manifest.json"
    excluded_path = review_dir / "llm_casual_v14_excluded_ids.txt"

    md_path.write_text(render_markdown(single_sample, multi_sample), encoding="utf-8")
    manifest = {row["id"]: row for row in single_sample + multi_sample}
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    if not excluded_path.exists():
        excluded_path.write_text(
            "# One row id per line. Rows listed here are dropped by finalize_review_v14.py.\n",
            encoding="utf-8",
        )

    print(f"Sampled {len(single_sample)} single-turn + {len(multi_sample)} multi-turn rows "
          f"(of {len(single_rows)} + {len(multi_rows)} raw).")
    print(f"Review file: {md_path}")
    print(f"Exclusion file (edit this, then run finalize_review_v14.py): {excluded_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
