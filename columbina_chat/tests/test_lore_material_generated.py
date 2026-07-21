from __future__ import annotations

import json

import pytest

pytest.skip(
    "Legacy lorebook evaluation is disabled; exact quest canon is tested in test_quest_canon.py.",
    allow_module_level=True,
)

from columbina_engine.config import PACKAGE_ROOT
from columbina_engine.lore import LoreBook


MATERIAL_PATH = PACKAGE_ROOT / "evals" / "lore_material_500.jsonl"


def _load_cases() -> list[dict]:
    if not MATERIAL_PATH.exists():
        return []
    return [json.loads(line) for line in MATERIAL_PATH.read_text(encoding="utf-8").splitlines() if line.strip()]


MATERIAL_CASES = _load_cases()
LORE = LoreBook()


def test_lore_material_case_file_has_500_cases():
    assert MATERIAL_PATH.exists()
    assert len(MATERIAL_CASES) == 500


@pytest.mark.parametrize("case", MATERIAL_CASES, ids=lambda case: case["id"])
def test_lore_material_retrieves_expected_entry(case: dict):
    retrieved = LORE.search(_lore_query(case["prompt"]), limit=12)
    retrieved_ids = {entry["id"] for entry in retrieved}
    assert retrieved_ids & set(case["expected_lore_ids"]), {
        "prompt": case["prompt"],
        "expected": case["expected_lore_ids"],
        "retrieved": sorted(retrieved_ids),
    }
    assert any(entry.get("source_url") for entry in retrieved)
