from __future__ import annotations

import json
import random
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]
INPUT = PROJECT_ROOT / "evals" / "pairwise_candidates.jsonl"
OUTPUT = PROJECT_ROOT / "evals" / "pairwise_judgments.jsonl"

FIELDS = [
    "preferred_response",
    "character_voice",
    "naturalness",
    "mood_fit",
    "continuity",
    "lore_handling",
    "conciseness",
    "variety",
    "overall_satisfaction",
]


def main() -> int:
    if not INPUT.exists():
        print(f"Create {INPUT} with prompt, response_a, response_b, config_a, and config_b fields first.")
        return 1
    rows = [json.loads(line) for line in INPUT.read_text(encoding="utf-8").splitlines() if line.strip()]
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    with OUTPUT.open("a", encoding="utf-8") as out:
        for row in rows:
            flipped = random.choice([False, True])
            left = row["response_b"] if flipped else row["response_a"]
            right = row["response_a"] if flipped else row["response_b"]
            print("\nPrompt:", row["prompt"])
            print("\nA:", left)
            print("\nB:", right)
            judgment = {"id": row.get("id"), "prompt": row["prompt"], "blind_flip": flipped}
            judgment["preferred_response"] = input("Preferred response (A/B/tie): ").strip()
            for field in FIELDS[1:]:
                judgment[field] = input(f"{field} (1-5 or blank): ").strip() or None
            out.write(json.dumps(judgment, ensure_ascii=False, sort_keys=True) + "\n")
    print(f"Wrote {OUTPUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
