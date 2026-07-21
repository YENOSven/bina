from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from columbina_engine import ColumbinaEngine
from columbina_engine.config import PACKAGE_ROOT
from columbina_engine.env import load_project_env
from columbina_engine.engine import _lore_query
from columbina_engine.lore import LoreBook
from columbina_engine.quality import analyze_response


FORBIDDEN = [
    "as an ai",
    "artificial intelligence",
    "language model",
    "computer program",
    "provide information",
    "assist you",
    "help answer",
    "feel free",
    "not familiar with any entity",
    "projects and accomplishments",
    "working on your projects",
    "great things in the future",
    "research efforts",
    "valued member of our team",
    "professional relationship",
    "shared work in science",
    "science, technology, and philosophy",
    "collective understanding",
    "human condition",
    "specific you need help",
    "is there anything specific",
]

LOW_VALUE_TERMS = {
    "about",
    "after",
    "also",
    "and",
    "are",
    "because",
    "been",
    "being",
    "can",
    "current",
    "does",
    "entry",
    "from",
    "have",
    "her",
    "how",
    "into",
    "known",
    "lore",
    "more",
    "not",
    "one",
    "other",
    "she",
    "should",
    "source",
    "that",
    "the",
    "their",
    "them",
    "this",
    "tied",
    "use",
    "what",
    "when",
    "where",
    "with",
}


def entry_terms(entry: dict) -> list[str]:
    raw = []
    raw.extend(str(keyword) for keyword in entry.get("keywords", []))
    raw.extend(str(tag) for tag in entry.get("tags", []))
    raw.extend(re.findall(r"[a-z0-9'-]+", str(entry.get("title", "")).lower()))
    terms = []
    for item in raw:
        for term in re.findall(r"[a-z0-9'-]+", item.lower()):
            if len(term) > 2 and term not in LOW_VALUE_TERMS and term not in terms:
                terms.append(term)
    return terms


def selected_entries(lore: LoreBook) -> list[dict]:
    entries = []
    for entry in lore.entries:
        if entry.get("review_status") != "reviewed":
            continue
        tags = set(entry.get("tags", []))
        keywords = set(entry.get("keywords", []))
        blob = " ".join([entry.get("id", ""), entry.get("title", ""), " ".join(tags), " ".join(keywords)]).lower()
        if entry.get("priority", 0) >= 8 and any(
            term in blob
            for term in [
                "columbina",
                "sandrone",
                "fatui",
                "harbinger",
                "teyvat",
                "nod-krai",
                "frostmoon",
                "kuutar",
                "kuuhenki",
                "kuuvahki",
                "snezhnaya",
                "arlecchino",
                "childe",
                "tartaglia",
                "lazzo",
            ]
        ):
            entries.append(entry)
    return entries


def build_cases(lore: LoreBook, limit: int) -> list[dict]:
    entries = selected_entries(lore)
    templates = [
        "Tell me about {title}.",
        "What should I know about {title}?",
        "How are you connected to {topic}?",
        "What does {topic} mean to you?",
        "Give me the short version of {title}.",
        "Is {topic} part of your lore?",
        "What is confirmed about {topic}?",
        "Answer in character: {topic}.",
        "How would Columbina talk about {topic}?",
        "What is the relationship between you and {topic}?",
    ]
    cases = []
    idx = 0
    while len(cases) < limit:
        entry = entries[idx % len(entries)]
        terms = entry_terms(entry)
        topic = " ".join(terms[:3]) if terms else entry.get("title", entry.get("id"))
        template = templates[idx % len(templates)]
        prompt = template.format(title=entry.get("title", entry.get("id")), topic=topic)
        cases.append(
            {
                "index": len(cases) + 1,
                "prompt": prompt,
                "expected_id": entry.get("id"),
                "expected_terms": terms[:12],
                "reference": entry.get("source_url") or entry.get("source_title") or "",
                "title": entry.get("title", entry.get("id")),
            }
        )
        idx += 1
    return cases


class LoreMockModel:
    def __init__(self):
        self.calls = []
        self.configured_chat_format = "mistral-instruct"
        self.embedded_chat_template_detected = True

    def generate(self, messages: list[dict], generation) -> str:
        self.calls.append({"messages": messages, "generation": generation.to_dict()})
        prompt = messages[-1]["content"]
        terms = [
            term
            for term in re.findall(r"[a-z0-9'-]+", prompt.lower())
            if len(term) > 3 and term not in LOW_VALUE_TERMS
        ][:4]
        topic = " ".join(terms) if terms else "that"
        return f"{topic}? Mm. I know that one. Small, useful, and not nearly as mysterious as people make it."

    def debug_info(self) -> dict:
        return {
            "configured_chat_format": self.configured_chat_format,
            "embedded_chat_template_detected": self.embedded_chat_template_detected,
        }


def run(limit: int, real_model: bool, max_new_tokens: int) -> dict:
    load_project_env(PACKAGE_ROOT)
    lore = LoreBook()
    cases = build_cases(lore, limit)
    engine = ColumbinaEngine() if real_model else ColumbinaEngine(model=LoreMockModel(), lorebook_path=None)
    failures = []
    samples = []
    for case in cases:
        prompt = case["prompt"]
        retrieval = lore.search(_lore_query(prompt), limit=8)
        retrieved_ids = [entry.get("id") for entry in retrieval]
        result = engine.generate(
            prompt,
            history=[],
            debug=True,
            generation_overrides={"max_new_tokens": max_new_tokens} if real_model else None,
        )
        text = result.text
        lower = text.lower()
        report = analyze_response(text, history=[], user_input=prompt, response_mode=result.response_mode)
        reasons = []
        if not retrieval:
            reasons.append("retrieval:no_lore_selected")
        if retrieval and not any(entry.get("source_url") or entry.get("source_title") for entry in retrieval):
            reasons.append("retrieval:no_reference_available")
        reasons.extend([f"forbidden:{phrase}" for phrase in FORBIDDEN if phrase in lower])
        overlap_terms = [term for term in case["expected_terms"] if term in lower]
        if not overlap_terms and case["expected_terms"]:
            reasons.append("relevance:no_expected_term_overlap")
        if report.severe_failure:
            reasons.append("quality:severe_failure")
        if report.excessive_words and result.response_mode not in {"lore", "long_form"}:
            reasons.append("quality:too_long_for_mode")
        if reasons:
            failures.append(
                {
                    **case,
                    "response": text,
                    "reasons": reasons,
                    "retrieved_ids": retrieved_ids,
                    "selected_lore": [entry.get("id") for entry in result.selected_lore],
                    "quality": report.to_dict(),
                }
            )
        if len(samples) < 30:
            samples.append(
                {
                    **case,
                    "response": text,
                    "retrieved_ids": retrieved_ids,
                    "selected_lore": [entry.get("id") for entry in result.selected_lore],
                    "regenerated": result.regenerated,
                }
            )
    references = sorted({case["reference"] for case in cases if case["reference"]})
    return {
        "mode": "real_model" if real_model else "mock",
        "limit": limit,
        "failure_count": len(failures),
        "failures": failures,
        "samples": samples,
        "references": references,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--limit", type=int, default=500)
    parser.add_argument("--real-model", action="store_true")
    parser.add_argument("--max-new-tokens", type=int, default=60)
    parser.add_argument("--out", type=Path, default=PACKAGE_ROOT / "evals" / "lore_stress_results.json")
    args = parser.parse_args()
    result = run(max(1, args.limit), args.real_model, max(16, args.max_new_tokens))
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, indent=2, ensure_ascii=True), encoding="utf-8")
    print(f"mode={result['mode']} limit={result['limit']} failures={result['failure_count']} out={args.out}")
    if result["failures"]:
        for failure in result["failures"][:10]:
            print(f"- #{failure['index']} {failure['prompt']!r}: {', '.join(failure['reasons'])}")
            print(f"  expected={failure['expected_id']} selected={failure['selected_lore']}")
            print(f"  {failure['response']}")
    return 1 if result["failures"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
