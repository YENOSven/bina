"""Shared content filters for v14's LLM-generated content.

Extracted verbatim from qwen25_v13_sft/build_columbina_v13_dataset.py (the
antithesis/banned-phrase/location/lint machinery) so both
generate_llm_casual_bank_v14.py (generation-time reject) and
build_columbina_v14_dataset.py (build-time backstop) import one copy instead
of keeping two that can drift.

Unlike v13, which exempted its hand-authored human_casual bank from the
antithesis filter (it was human-curated), v14's LLM-generated content is
machine-generated and ungated just like synthetic_gold_v7 -- so every filter
here applies to it. See qwen25_v14_sft/README.md for the reasoning.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

_PROJECT_ROOT = Path(__file__).resolve().parents[3]
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from columbina_engine.quality import GENERIC_LLM_REGISTER_PHRASES  # noqa: E402

# Style lint: phrases that must never appear in any synthetic target.
BANNED_PHRASES = [
    "i'm here for you", "i am here for you", "everything will be okay", "take a deep breath",
    "i understand how you feel", "as an ai", "language model", "i'm just an ai",
    "it's okay to feel", "valid to feel", "i'm always here",
]

# Locations that must never appear in any synthetic target (user prompts may bait
# with them, but responses never name them, even in denial).
DISALLOWED_LOCATIONS = [
    "Snezhnaya", "Fontaine", "Mondstadt", "Sumeru", "Liyue", "Inazuma", "Natlan",
    "Khaenri'ah", "Fontainians", "Zapolyarny", "Teyvat",
]

# GENERIC_LLM_REGISTER_PHRASES imported from columbina_engine.quality (single
# source of truth, alongside the existing ASSISTANT_REGISTER_PHRASES there) --
# a different failure flavor: "sounds like a generic helpful chatbot" rather
# than "breaks character to disclose being an AI."

MASC_RE = re.compile(r"\b(he|him|his|himself)\b", re.I)
FEM_RE = re.compile(r"\b(she|her|hers|herself)\b", re.I)
LOC_RE = re.compile(r"\b(" + "|".join(re.escape(x) for x in DISALLOWED_LOCATIONS) + r")\b", re.I)
MD_RE = re.compile(r"[*#`>\[\]]")

# Detects the "X, not Y" / "X isn't Y, it's Z" balanced-antithesis shape
# identified in v13 as a real register defect -- overused, it's what makes a
# line read as composed rather than spoken.
ANTITHESIS_RE = re.compile(
    r"\b(?:is|are|isn't|aren't|wasn't|weren't|doesn't|don't|didn't|won't|can't)\b"
    r"[^.!?]{0,40},\s*(?:it'?s|that'?s|just|only|not)\b",
    re.I,
)
ANTITHESIS_RE2 = re.compile(r",\s*not\s+\w+", re.I)


def lint_text(t: str, ban: str | None) -> list[str]:
    errs = []
    if "{" in t or "}" in t:
        errs.append("unfilled slot")
    if ban in ("masc", "both") and MASC_RE.search(t):
        errs.append("banned masc pronoun")
    if ban in ("fem", "both") and FEM_RE.search(t):
        errs.append("banned fem pronoun")
    if LOC_RE.search(t):
        errs.append("disallowed location")
    low = t.lower()
    errs += ["banned phrase: " + p for p in BANNED_PHRASES if p in low]
    errs += ["generic LLM register: " + p for p in GENERIC_LLM_REGISTER_PHRASES if p in low]
    if MD_RE.search(t):
        errs.append("markdown char")
    w = len(t.split())
    if not (3 <= w <= 48):
        errs.append("length %d" % w)
    return errs


def lint_cand(c: dict) -> list[str]:
    errs = lint_text(c["target"], c.get("ban"))
    for i, turn in enumerate(c.get("turns") or []):
        if i % 2 == 1:
            errs += lint_text(turn, c.get("ban"))
    if c.get("must_name") and c["must_name"] not in c["target"]:
        errs.append("missing name")
    return errs


def is_antithesis(target_text: str) -> bool:
    return bool(ANTITHESIS_RE.search(target_text) or ANTITHESIS_RE2.search(target_text))


# LLM API output defaults to "smart" typographic punctuation; every prior
# hand-typed round in this project used plain ASCII (straight quotes, "--"
# for a break, not an em/en-dash), so this is a new risk specific to
# generated content, not something the original pipeline ever needed to
# handle. Normalize rather than reject -- salvages otherwise-good rows
# instead of wasting generation budget on a purely cosmetic mismatch.
_ASCII_PUNCT_MAP = {
    "‘": "'", "’": "'",  # curly single quotes
    "“": '"', "”": '"',  # curly double quotes
    "–": "-", "—": "--",  # en dash, em dash
    "‑": "-",  # non-breaking hyphen
    "…": "...",  # ellipsis
}


def normalize_ascii_punctuation(text: str) -> str:
    for src, dst in _ASCII_PUNCT_MAP.items():
        text = text.replace(src, dst)
    return text
