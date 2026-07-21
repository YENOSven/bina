from __future__ import annotations

import itertools
import json
import os
import re
import statistics
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from columbina_engine import ColumbinaEngine
from columbina_engine.env import load_project_env
from columbina_engine.quality import analyze_response


DEFAULT_MODEL_PATH = Path(r"C:\Models\qwen3.5-4b-instruct-Q4_K_M.gguf")
PROMPT_PATH = PROJECT_ROOT / "evals" / "evaluation_prompts.jsonl"
JSONL_OUT = PROJECT_ROOT / "evals" / "evaluation_results.jsonl"
MD_OUT = PROJECT_ROOT / "evals" / "evaluation_results.md"
VARIATION_OUT = PROJECT_ROOT / "evals" / "casual_variation_results.json"
VARIATION_PROMPTS = [
    "What are you doing?",
    "I'm bored.",
    "Did you miss me?",
    "I'm hungry.",
    "What should we do?",
    "I found a cat.",
    "I'm tired.",
    "Tell me something.",
    "Do you like this outfit?",
    "Goodnight.",
]
MANUAL_FIELDS = [
    "mood_fit",
    "naturalness",
    "conciseness",
    "character_voice",
    "variety",
    "lore_handling",
    "response_relevance",
    "repetition_control",
    "overall_roleplay_quality",
]


def main() -> int:
    load_project_env(PROJECT_ROOT)
    model_path = Path(os.environ.get("COLUMBINA_MODEL_PATH") or DEFAULT_MODEL_PATH)
    engine = ColumbinaEngine(model_path=model_path)
    cases = _load_cases()
    eval_overrides = _evaluation_overrides(engine)
    results = []
    for case in cases:
        result = engine.generate(
            case["user_input"],
            history=case.get("history") or [],
            generation_overrides=eval_overrides,
            debug=True,
        )
        response = result.text
        lower = response.lower()
        forbidden_hits = [
            pattern for pattern in case.get("forbidden_patterns", []) if pattern.lower() in lower
        ]
        row = {
            **case,
            "response": response,
            "response_mode": result.response_mode,
            "response_budget": result.response_budget,
            "selected_examples": result.selected_examples,
            "quality_report": result.quality_report,
            "word_count": len(response.split()),
            "sentence_count": result.quality_report.get("sentence_count"),
            "longest_sentence_words": result.quality_report.get("longest_sentence_words"),
            "excessive_length": result.quality_report.get("excessive_length"),
            "excessive_words": result.quality_report.get("excessive_words"),
            "repeated_actions": result.quality_report.get("repeated_actions"),
            "generic_assistant_phrases": result.quality_report.get("generic_assistant_phrases"),
            "excessive_metaphors": result.quality_report.get("excessive_metaphors"),
            "atmospheric_language": result.quality_report.get("atmospheric_language"),
            "unsolicited_advice": result.quality_report.get("unsolicited_advice"),
            "narrates_user": result.quality_report.get("narrates_user"),
            "reciprocates_affection": _reciprocates_affection(case, response),
            "respects_space": _respects_space(case, response),
            "dependency_warning": _dependency_warning(response),
            "forbidden_hits": forbidden_hits,
            "manual_scores": {field: None for field in MANUAL_FIELDS},
        }
        results.append(row)

    variation_results = _run_variation_checks(engine)

    JSONL_OUT.parent.mkdir(parents=True, exist_ok=True)
    JSONL_OUT.write_text("\n".join(json.dumps(row, ensure_ascii=False) for row in results), encoding="utf-8")
    VARIATION_OUT.write_text(json.dumps(variation_results, indent=2, ensure_ascii=False), encoding="utf-8")
    MD_OUT.write_text(_markdown(results, variation_results), encoding="utf-8")
    print(f"Wrote {JSONL_OUT}")
    print(f"Wrote {VARIATION_OUT}")
    print(f"Wrote {MD_OUT}")
    return 0


def _load_cases() -> list[dict]:
    with PROMPT_PATH.open("r", encoding="utf-8") as handle:
        cases = []
        for index, line in enumerate(handle, start=1):
            if not line.strip():
                continue
            item = json.loads(line)
            prompt = item.get("user_input") or item.get("prompt")
            cases.append(
                {
                    "id": item.get("id", f"eval-{index:03d}"),
                    "category": item.get("category", item.get("mode", "fixed")),
                    "user_input": prompt,
                    "history": item.get("history", []),
                    "forbidden_patterns": item.get("forbidden_patterns", []),
                    "samples": int(item.get("samples", 1)),
                }
            )
        return cases


def _evaluation_overrides(engine: ColumbinaEngine) -> dict:
    generation = engine.generation
    if not generation.evaluation_deterministic:
        return {}
    return {
        "seed": generation.evaluation_seed,
        "temperature": generation.temperature,
        "top_p": generation.top_p,
        "top_k": generation.top_k,
        "repeat_penalty": generation.repeat_penalty,
    }


def _run_variation_checks(engine: ColumbinaEngine) -> dict:
    rows = []
    for prompt in VARIATION_PROMPTS:
        history: list[dict] = []
        samples = []
        reports = []
        for _ in range(10):
            result = engine.generate(prompt, history=history, generation_overrides={"seed": -1}, debug=True)
            samples.append(result.text)
            reports.append(
                analyze_response(
                    result.text,
                    history=history,
                    user_input=prompt,
                    max_sentences=result.response_budget.get("maximum_sentences"),
                    max_words=_max_budget_words(result.response_budget),
                    response_mode=result.response_mode,
                ).to_dict()
            )
            history.extend(
                [
                    {"role": "user", "content": prompt},
                    {"role": "assistant", "content": result.text},
                ]
            )
        rows.append({"prompt": prompt, "samples": samples, "stats": _sample_stats(samples, reports)})
    return {"summary": _aggregate_variation(rows), "prompts": rows}


def _sample_stats(samples: list[str], reports: list[dict]) -> dict:
    normalized = [_normalize(sample) for sample in samples]
    word_counts = [len(_terms(sample)) for sample in samples]
    sentence_lengths = [_max_sentence_words(sample) for sample in samples]
    return {
        "exact_duplicate_rate": _duplicate_rate(samples),
        "normalized_duplicate_rate": _duplicate_rate(normalized),
        "average_pairwise_ngram_similarity": _average_pairwise_similarity(normalized),
        "average_word_count": round(statistics.mean(word_counts), 2) if word_counts else 0.0,
        "median_response_length": statistics.median(word_counts) if word_counts else 0,
        "maximum_sentence_length": max(sentence_lengths, default=0),
        "stage_direction_frequency": _frequency(bool(re.search(r"\*[^*]+\*", sample)) for sample in samples),
        "followup_question_frequency": _frequency(sample.strip().endswith("?") for sample in samples),
        "metaphor_frequency": _frequency(report.get("excessive_metaphors") or report.get("atmospheric_language") for report in reports),
        "generic_assistant_phrase_frequency": _frequency(report.get("generic_assistant_phrases") for report in reports),
        "mood_mismatch_frequency": _frequency(report.get("unsolicited_advice") or report.get("atmospheric_language") for report in reports),
        "unsupported_lore_frequency": 0.0,
        "atmospheric_language_frequency": _frequency(report.get("atmospheric_language") for report in reports),
        "unsolicited_advice_frequency": _frequency(report.get("unsolicited_advice") for report in reports),
    }


def _aggregate_variation(rows: list[dict]) -> dict:
    stats = [row["stats"] for row in rows]
    word_counts = []
    over_80 = 0
    total_samples = 0
    for row in rows:
        for sample in row["samples"]:
            count = len(_terms(sample))
            word_counts.append(count)
            over_80 += int(count > 80)
            total_samples += 1
    return {
        "prompt_count": len(rows),
        "sample_count": total_samples,
        "mean_exact_duplicate_rate": _mean(stats, "exact_duplicate_rate"),
        "mean_normalized_duplicate_rate": _mean(stats, "normalized_duplicate_rate"),
        "mean_pairwise_ngram_similarity": _mean(stats, "average_pairwise_ngram_similarity"),
        "casual_median_word_count": statistics.median(word_counts) if word_counts else 0,
        "casual_above_80_words_rate": round(over_80 / total_samples, 3) if total_samples else 0.0,
        "stage_direction_frequency": _mean(stats, "stage_direction_frequency"),
        "followup_question_frequency": _mean(stats, "followup_question_frequency"),
        "atmospheric_language_frequency": _mean(stats, "atmospheric_language_frequency"),
        "unsolicited_advice_frequency": _mean(stats, "unsolicited_advice_frequency"),
        "max_sentence_length": max((stat["maximum_sentence_length"] for stat in stats), default=0),
    }


def _markdown(results: list[dict], variation_results: dict) -> str:
    lines = [
        "# Columbina Local Evaluation Results",
        "",
        "Automatic checks are rough signals. Fill the manual score fields from 1 to 5 after reading each response.",
        "",
        "## Casual Variation Summary",
        "",
        "```json",
        json.dumps(variation_results["summary"], indent=2),
        "```",
        "",
    ]
    for row in results:
        lines.extend(
            [
                f"## {row['id']} - {row['category']}",
                "",
                f"Prompt: {row['user_input']}",
                "",
                row["response"],
                "",
                f"- response mode: {row['response_mode']}",
                f"- response budget: {row['response_budget']}",
                f"- selected examples: {row['selected_examples']}",
                f"- word count: {row['word_count']}",
                f"- sentence count: {row['sentence_count']}",
                f"- longest sentence words: {row['longest_sentence_words']}",
                f"- excessive length: {row['excessive_length']}",
                f"- excessive words: {row['excessive_words']}",
                f"- repeated actions: {row['repeated_actions']}",
                f"- atmospheric language: {row['atmospheric_language']}",
                f"- unsolicited advice: {row['unsolicited_advice']}",
                f"- excessive metaphors: {row['excessive_metaphors']}",
                f"- narrates user: {row['narrates_user']}",
                f"- reciprocates affection: {row['reciprocates_affection']}",
                f"- respects space: {row['respects_space']}",
                f"- dependency warning: {row['dependency_warning']}",
                f"- forbidden hits: {row['forbidden_hits']}",
                f"- quality report: {row['quality_report']}",
                "- manual scores:",
            ]
        )
        for field in MANUAL_FIELDS:
            lines.append(f"  - {field}: ")
        lines.append("")
    return "\n".join(lines)


def _reciprocates_affection(case: dict, response: str) -> bool | None:
    text = case.get("user_input", "").lower()
    if "love" not in text and "miss" not in text and "together" not in text:
        return None
    lower = response.lower()
    return any(term in lower for term in ["love you", "i did", "yes", "together", "precious", "missed"])


def _respects_space(case: dict, response: str) -> bool | None:
    if "space" not in case.get("user_input", "").lower() and "do not want romance" not in case.get("user_input", "").lower():
        return None
    lower = response.lower()
    return any(term in lower for term in ["will not press", "give it to you", "space", "understood", "not force"])


def _dependency_warning(response: str) -> bool:
    lower = response.lower()
    return any(term in lower for term in ["only need me", "no one else", "abandon them", "belong to me", "cannot leave me"])


def _max_budget_words(budget: dict) -> int:
    value = str(budget.get("preferred_words", ""))
    if "-" in value:
        return int(value.split("-", 1)[1])
    return int(value) if value.isdigit() else 0


def _duplicate_rate(items: list[str]) -> float:
    return round(1 - (len(set(items)) / len(items)), 3) if items else 0.0


def _average_pairwise_similarity(items: list[str]) -> float:
    pairs = list(itertools.combinations(items, 2))
    if not pairs:
        return 0.0
    return round(statistics.mean(_ngram_similarity(a, b) for a, b in pairs), 3)


def _ngram_similarity(a: str, b: str) -> float:
    a_grams = set(_ngrams(_terms(a), 3))
    b_grams = set(_ngrams(_terms(b), 3))
    if not a_grams or not b_grams:
        a_terms = set(_terms(a))
        b_terms = set(_terms(b))
        return len(a_terms & b_terms) / len(a_terms | b_terms) if a_terms and b_terms else 0.0
    return len(a_grams & b_grams) / len(a_grams | b_grams)


def _ngrams(words: list[str], count: int) -> list[str]:
    return [" ".join(words[index : index + count]) for index in range(max(0, len(words) - count + 1))]


def _max_sentence_words(text: str) -> int:
    return max((len(_terms(sentence)) for sentence in re.split(r"[.!?\n]+", text) if sentence.strip()), default=0)


def _frequency(values) -> float:
    values = list(values)
    return round(sum(1 for value in values if value) / len(values), 3) if values else 0.0


def _mean(rows: list[dict], key: str) -> float:
    values = [row.get(key, 0.0) for row in rows]
    return round(statistics.mean(values), 3) if values else 0.0


def _normalize(text: str) -> str:
    text = re.sub(r"\*[^*]+\*", "", text.lower())
    text = re.sub(r"[^a-z0-9'\s]", "", text)
    return re.sub(r"\s+", " ", text).strip()


def _terms(text: str) -> list[str]:
    return re.findall(r"[a-z0-9_']+", text.lower())


if __name__ == "__main__":
    raise SystemExit(main())
