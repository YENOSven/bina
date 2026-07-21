from __future__ import annotations

import re
import secrets
from dataclasses import dataclass
from pathlib import Path

from columbina_engine.character import CharacterConfig
from columbina_engine.config import GenerationConfig, env_model_path
from columbina_engine.exceptions import LocalModelGenerationError, ModelFileNotFoundError
from columbina_engine.few_shots import FewShotLibrary
from columbina_engine.lore_verifier import lore_repair_instruction, verify_lore_claims
from columbina_engine.model import LocalLlamaModel
from columbina_engine.prompt_builder import PromptBuilder
from columbina_engine.quality import (
    QualityReport,
    analyze_recent_response_similarity,
    analyze_response,
    casual_rewrite_instruction,
    correction_instruction,
    regeneration_instruction,
    variation_instruction,
)
from columbina_engine.scoring import repair_instruction, score_candidate


@dataclass
class GenerationResult:
    text: str
    prompt: str | None
    estimated_prompt_tokens: int
    model_path: str
    generation_settings: dict
    selected_lore: list[dict]
    selected_memories: list[dict]
    selected_examples: list[dict]
    message_roles: list[str]
    history_message_count: int
    repeated_motifs: list[str]
    response_mode: str
    response_budget: dict
    quality_report: dict
    candidate_score: dict
    response_plan: dict
    conversation_state: dict
    lore_verification: dict
    selected_quality_mode: str
    chat_format: str
    embedded_chat_template_detected: bool | None
    regenerated: bool


class ColumbinaEngine:
    def __init__(
        self,
        model_path: str | Path | None = None,
        character_config_path: str | Path | None = None,
        generation_config_path: str | Path | None = None,
        lorebook_path: str | Path | None = None,
        model=None,
    ):
        self.generation = GenerationConfig.load(generation_config_path)
        self.character = CharacterConfig.load(character_config_path)
        self.prompt_builder = PromptBuilder(self.character, few_shots=FewShotLibrary())
        self.lorebook = None
        self.model_path = str(model_path or env_model_path() or "")
        if model is not None:
            self.model = model
            if not self.model_path:
                self.model_path = "<injected model>"
        else:
            if not self.model_path:
                raise ModelFileNotFoundError(
                    "No GGUF model path was provided. Pass model_path=... or set COLUMBINA_MODEL_PATH."
                )
            self.model = LocalLlamaModel(self.model_path, self.generation)

    def generate(
        self,
        user_input: str,
        history: list[dict] | None = None,
        lore_entries: list[dict] | None = None,
        generation_overrides: dict | None = None,
        conversation_summary: str | None = None,
        debug: bool = False,
        _initial_correction: str | None = None,
    ) -> str | GenerationResult:
        generation = _apply_interactive_generation(self.generation.merged(generation_overrides), generation_overrides)
        selected_lore = list(lore_entries or [])
        history = history or []
        text, build, quality_report, candidate_score, lore_verification, regenerated = self._generate_with_quality_control(
            user_input=user_input,
            history=history,
            selected_lore=selected_lore or [],
            generation=generation,
            conversation_summary=conversation_summary,
            initial_correction=_initial_correction,
        )
        if not debug:
            return text
        model_debug = self.model.debug_info() if hasattr(self.model, "debug_info") else {}
        return GenerationResult(
            text=text,
            prompt=build.debug_prompt if generation.debug_show_prompt else None,
            estimated_prompt_tokens=build.estimated_prompt_tokens,
            model_path=self.model_path,
            generation_settings=generation.to_dict(),
            selected_lore=build.selected_lore,
            selected_memories=[
                {"id": memory.get("id"), "priority": memory.get("priority")}
                for memory in build.selected_memories
            ],
            selected_examples=[
                {"id": example.id, "category": example.category}
                for example in build.selected_examples
            ],
            message_roles=[message["role"] for message in build.messages],
            history_message_count=len(history),
            repeated_motifs=build.repetition_report.motifs_to_avoid,
            response_mode=build.response_mode,
            response_budget=build.response_budget,
            quality_report=quality_report.to_dict(),
            candidate_score=candidate_score,
            response_plan=build.response_plan.to_dict(),
            conversation_state=build.conversation_state.to_dict(),
            lore_verification=lore_verification,
            selected_quality_mode=build.quality_mode,
            chat_format=generation.chat_format,
            embedded_chat_template_detected=model_debug.get("embedded_chat_template_detected"),
            regenerated=regenerated,
        )

    def _generate_with_quality_control(
        self,
        user_input: str,
        history: list[dict],
        selected_lore: list[dict],
        generation: GenerationConfig,
        conversation_summary: str | None,
        initial_correction: str | None = None,
    ):
        build = self.prompt_builder.build(
            user_input=user_input,
            history=history,
            lore_entries=selected_lore,
            generation=generation,
            conversation_summary=conversation_summary,
            correction=initial_correction,
        )
        text, quality, candidate_score, lore_verification = self._generate_and_score(
            build=build,
            generation=generation,
            user_input=user_input,
            history=history,
            selected_lore=selected_lore,
        )

        regenerated = False
        if generation.quality_control_enabled and _needs_repair(quality, candidate_score, lore_verification):
            for _ in range(max(0, generation.maximum_regenerations)):
                correction = _repair_prompt(candidate_score, lore_verification, quality, build.response_mode)
                repair_build = self.prompt_builder.build(
                    user_input=user_input,
                    history=history,
                    lore_entries=selected_lore,
                    generation=generation,
                    conversation_summary=conversation_summary,
                    correction=correction,
                )
                repaired_text, repaired_quality, repaired_score, repaired_lore = self._generate_and_score(
                    build=repair_build,
                    generation=generation,
                    user_input=user_input,
                    history=history,
                    selected_lore=selected_lore,
                )
                regenerated = True
                build = repair_build
                text, quality, candidate_score, lore_verification = (
                    repaired_text,
                    repaired_quality,
                    repaired_score,
                    repaired_lore,
                )
                if not _needs_repair(quality, candidate_score, lore_verification):
                    break

        return text, build, quality, candidate_score, lore_verification, regenerated

    def _generate_and_score(
        self,
        *,
        build,
        generation: GenerationConfig,
        user_input: str,
        history: list[dict],
        selected_lore: list[dict],
    ):
        raw = self.model.generate(build.messages, generation)
        if not isinstance(raw, str):
            raise LocalModelGenerationError("Model returned a non-string response.")
        text = _final_clean(raw, user_input=user_input)
        quality = analyze_response(
            text,
            history=history,
            user_input=user_input,
            max_sentences=_budget_max_sentences(build.response_budget),
            max_words=_budget_max_words(build.response_budget),
            response_mode=build.response_mode,
        )
        quality.recent_similarity = analyze_recent_response_similarity(text, history)
        lore_verification = verify_lore_claims(text, selected_lore, mode=build.response_mode).to_dict()
        candidate_score = score_candidate(
            text,
            user_input=user_input,
            history=history,
            plan=build.response_plan,
            required_facts=build.response_plan.facts_that_must_remain_consistent,
            lore_verification=lore_verification,
        ).to_dict()
        if candidate_score.get("hard_reject"):
            quality.severe_failure = True
            repair_category = candidate_score.get("repair_category")
            if repair_category:
                quality.notes.append(f"candidate score hard reject: {repair_category}")
        if _misses_required_topic(user_input, selected_lore, text):
            quality.severe_failure = True
            quality.notes.append("missing required lore topic")
            candidate_score["hard_reject"] = True
            candidate_score["repair_category"] = candidate_score.get("repair_category") or "missed_conversation_event"
            if "missed_conversation_event" not in candidate_score.get("failures", []):
                candidate_score.setdefault("failures", []).append("missed_conversation_event")
        return text, quality, candidate_score, lore_verification

    def _quality_candidates(self, *, build, generation, user_input: str, history: list[dict], selected_lore: list[dict]):
        candidates = []
        for _ in range(3):
            raw = self.model.generate(build.messages, generation)
            if not isinstance(raw, str):
                raise LocalModelGenerationError("Model returned a non-string response.")
            text = _final_clean(raw, user_input=user_input)
            quality = analyze_response(
                text,
                history=history,
                user_input=user_input,
                max_sentences=_budget_max_sentences(build.response_budget),
                max_words=_budget_max_words(build.response_budget),
                response_mode=build.response_mode,
            )
            lore = verify_lore_claims(text, selected_lore, mode=build.response_mode).to_dict()
            score = score_candidate(
                text,
                user_input=user_input,
                history=history,
                plan=build.response_plan,
                required_facts=build.response_plan.facts_that_must_remain_consistent,
                lore_verification=lore,
            )
            if score.hard_reject:
                quality.severe_failure = True
                quality.notes.append(f"quality candidate hard reject: {score.repair_category}")
            candidates.append((text, quality, score, lore))
        valid = [item for item in candidates if not item[2].hard_reject]
        chosen = max(valid or candidates, key=lambda item: item[2].total)
        chosen[1].notes.append("Quality mode evaluated three candidates")
        return chosen[0], chosen[1], chosen[2].to_dict(), chosen[3]

    def regenerate(
        self,
        user_input: str,
        history: list[dict] | None = None,
        lore_entries: list[dict] | None = None,
        generation_overrides: dict | None = None,
        conversation_summary: str | None = None,
        debug: bool = False,
    ) -> str | GenerationResult:
        overrides = dict(generation_overrides or {})
        overrides["seed"] = secrets.randbelow(2_000_000_000) + 1
        return self.generate(
            user_input=user_input,
            history=history,
            lore_entries=lore_entries,
            generation_overrides=overrides,
            conversation_summary=conversation_summary,
            debug=debug,
            _initial_correction=regeneration_instruction(),
        )


def _needs_repair(quality: QualityReport, candidate_score: dict, lore_verification: dict) -> bool:
    return bool(
        quality.severe_failure
        or candidate_score.get("hard_reject")
        or lore_verification.get("unsupported_as_confirmed")
    )


def _repair_prompt(
    candidate_score: dict,
    lore_verification: dict,
    quality: QualityReport,
    response_mode: str,
) -> str:
    if lore_verification.get("unsupported_as_confirmed"):
        return lore_repair_instruction()
    if quality.recent_similarity.get("severe"):
        return variation_instruction()
    if quality.generic_assistant_phrases or _has_identity_failure(quality):
        return correction_instruction()
    category = candidate_score.get("repair_category")
    if category:
        return repair_instruction(category)
    return _correction_for_quality(quality, response_mode)


def _final_clean(text: str, user_input: str = "") -> str:
    text = text.strip()
    for marker in ["</s>", "<s>", "[INST]", "[/INST]"]:
        text = text.replace(marker, "").strip()
    if re.match(r"^\s*(columbina|kolumbina)\s*:", text, flags=re.IGNORECASE):
        text = text.split(":", 1)[1].strip()
    if re.match(r"^\s*(assistant|<assistant>)\s*:?", text, flags=re.IGNORECASE):
        text = re.sub(r"^\s*(assistant|<assistant>)\s*:?\s*", "", text, flags=re.IGNORECASE).strip()
    if not re.search(r"\bcall me bina\b", user_input, flags=re.IGNORECASE):
        text = re.sub(r"^\s*bina\s*[,.:;!?-]*\s*", "", text, flags=re.IGNORECASE).strip()
    text = _strip_fabricated_turns(text)
    if "traveler" not in user_input.lower():
        text = re.sub(r"\b[Tt]raveler,\s*", "", text)
        text = re.sub(r",?\s*\b[Tt]raveler\b([.!?])", r"\1", text)
    for pattern in [
        r"\bhow may i help you today\??",
        r"\bhow can i help you today\??",
        r"\bhow can i help you with that today\??",
        r"\bhow can i help you with .+ today\??",
        r"\bhow may i assist you today\??",
        r"\bhow may i be of service today\??",
        r"\bhow may i be of service\??",
        r"\bhow may i be of assistance to you today\??",
        r"\bhow may i be of assistance\??",
        r"\bhow can i be of service today\??",
        r"\bhow can i be of service\??",
        r"\bhow can i be of assistance to you today\??",
        r"\bhow can i be of assistance\??",
        r"\bhow can i assist you today\??",
        r"\bwhat can i do for you today\??",
        r"\bwhat can i help you with today\??",
        r"\bis there anything else i can (?:help|assist).+?\??",
    ]:
        text = re.sub(pattern, "", text, flags=re.IGNORECASE).strip()
    for pattern in [
        r"\bhow are you faring\??$",
        r"\bhow fare you\??$",
        r"\bhow fares your day\??$",
        r"\bhow fares your own journey\??$",
        r"\bhow are you doing today\??$",
        r"\bhow about yourself\??$",
    ]:
        text = re.sub(pattern, "", text, flags=re.IGNORECASE).strip()
    text = re.sub(r"\s+([.!?])", r"\1", text)
    text = re.sub(r"[,;]\s*$", ".", text)
    text = re.sub(r"\s{2,}", " ", text).strip()
    if not text:
        raise LocalModelGenerationError("Model returned an empty response.")
    return text


def _has_identity_failure(quality: QualityReport) -> bool:
    identity_phrases = {
        "i am an assistant",
        "i'm an assistant",
        "i am a chatbot",
        "i'm a chatbot",
        "i am a language model",
        "as an ai",
        "as an ai language model",
        "i am an ai",
        "i'm an ai",
        "artificial intelligence",
        "i am an artificial intelligence",
        "i'm an artificial intelligence",
        "computer program",
        "language model",
        "i do not have emotions",
        "don't have emotions",
        "cannot have emotions",
        "do not have personal feelings",
        "do not know you personally",
        "personal feelings or relationships",
        "not capable of physical actions",
        "cannot form relationships",
        "cannot reciprocate",
    }
    return bool(identity_phrases & set(quality.generic_assistant_phrases))


def _misses_required_topic(user_input: str, selected_lore: list[dict], text: str) -> bool:
    lower_user = user_input.lower()
    lower_text = text.lower()
    lore_blob = " ".join(str(entry.get("id", "")) for entry in selected_lore).lower()
    checks = [
        (("kuuhenki" in lower_user or "kuuvahki" in lower_user or "kuuhenki" in lore_blob), ["kuuhenki", "kuuvahki", "nature spirit", "spirit", "moon-touched"]),
        ("sandrone" in lower_user, ["sandrone", "marionette", "key", "clockwork", "harbinger"]),
        (any(term in lower_user for term in ["hydro", "lunar", "gravity"]), ["hydro", "lunar", "gravity", "moon"]),
        ("frostmoon" in lower_user, ["frostmoon", "scions", "moonchildren", "kuutar"]),
        ("nod-krai" in lower_user or "nod krai" in lower_user, ["nod-krai", "nod krai", "hiisi", "kuuvahki", "kuutar"]),
        ("kuutar" in lower_user, ["kuutar", "moon", "frostmoon", "scions"]),
    ]
    for needed, terms in checks:
        if needed and not any(term in lower_text for term in terms):
            return True
    return False


def _normalize_local(text: str) -> str:
    text = re.sub(r"\*[^*]+\*", "", text.lower())
    text = re.sub(r"[^a-z0-9'\s]", "", text)
    return re.sub(r"\s+", " ", text).strip()


def _strip_fabricated_turns(text: str) -> str:
    lines = []
    for line in text.splitlines():
        if re.match(r"^\s*(user|assistant|system|<user>|<assistant>|<system>)\s*:?", line, flags=re.IGNORECASE):
            break
        lines.append(line)
    return "\n".join(lines).strip()


def _budget_max_sentences(budget: dict) -> int:
    value = budget.get("maximum_sentences")
    return int(value) if value else 0


def _budget_max_words(budget: dict) -> int:
    value = str(budget.get("preferred_words", ""))
    if "-" in value:
        return int(value.split("-", 1)[1])
    return int(value) if value.isdigit() else 0


def _correction_for_quality(quality: QualityReport, response_mode: str) -> str:
    if quality.recent_similarity.get("severe"):
        return variation_instruction()
    if response_mode in {"casual", "playful"} and (
        quality.excessive_length
        or quality.excessive_words
        or quality.atmospheric_language
        or quality.unsolicited_advice
        or quality.unwanted_followup_question
        or quality.wrong_perspective
        or quality.unwarranted_hostility
        or quality.narrates_user
        or quality.longest_sentence_words > 38
        or quality.excessive_commas
        or quality.excessive_punctuation
    ):
        return casual_rewrite_instruction()
    return correction_instruction()


def _apply_interactive_generation(generation: GenerationConfig, overrides: dict | None) -> GenerationConfig:
    overrides = overrides or {}
    if generation.interactive_deterministic:
        return generation
    data = generation.to_dict()
    if "temperature" not in overrides:
        data["temperature"] = generation.interactive_temperature
    if "top_p" not in overrides:
        data["top_p"] = generation.interactive_top_p
    if "top_k" not in overrides:
        data["top_k"] = generation.interactive_top_k
    if "repeat_penalty" not in overrides:
        data["repeat_penalty"] = generation.interactive_repetition_penalty
    if "seed" not in overrides:
        data["seed"] = secrets.randbelow(2_000_000_000) + 1
    return GenerationConfig(**data)
