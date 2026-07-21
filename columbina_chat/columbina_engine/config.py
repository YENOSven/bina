from __future__ import annotations

import os
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import yaml


PACKAGE_ROOT = Path(__file__).resolve().parents[1]


DEFAULT_RESPONSE_BUDGETS = {
    "casual": {"preferred_sentences": "1", "maximum_sentences": 3, "preferred_words": "8-35", "action_probability": 0.10, "followup_question_probability": 0.05},
    "playful": {"preferred_sentences": "1", "maximum_sentences": 3, "preferred_words": "6-40", "action_probability": 0.12, "followup_question_probability": 0.05},
    "affectionate": {"preferred_sentences": "1-2", "maximum_sentences": 4, "preferred_words": "10-60", "action_probability": 0.30, "followup_question_probability": 0.10},
    "comfort": {"preferred_sentences": "2-4", "maximum_sentences": 5, "preferred_words": "25-95", "action_probability": 0.25, "followup_question_probability": 0.30},
    "conflict": {"preferred_sentences": "2-4", "maximum_sentences": 6, "preferred_words": "25-120", "action_probability": 0.15, "followup_question_probability": 0.25},
    "practical": {"preferred_sentences": "2-5", "maximum_sentences": 7, "preferred_words": "30-140", "action_probability": 0.05, "followup_question_probability": 0.20},
    "lore": {"preferred_sentences": "1-3", "maximum_sentences": 4, "preferred_words": "18-80", "action_probability": 0.05, "followup_question_probability": 0.10},
    "roleplay_action": {"preferred_sentences": "1-4", "maximum_sentences": 6, "preferred_words": "20-140", "action_probability": 0.55, "followup_question_probability": 0.25},
    "out_of_character": {"preferred_sentences": "1-4", "maximum_sentences": 6, "preferred_words": "20-120", "action_probability": 0.0, "followup_question_probability": 0.25},
    "story": {"preferred_words": "150-600"},
    "long_form": {"preferred_words": "150-800"},
}


@dataclass
class GenerationConfig:
    context_length: int = 4096
    gpu_layers: int = -1
    batch_size: int = 512
    ubatch_size: int = 512
    threads: int = 8
    threads_batch: int = 8
    flash_attention: bool = False
    offload_kqv: bool = True
    use_mmap: bool = True
    use_mlock: bool = False
    prompt_cache_mb: int = 256
    chat_format: str = "auto"
    lora_path: str | None = None
    lora_scale: float = 1.0
    temperature: float = 0.78
    top_p: float = 0.9
    top_k: int = 40
    min_p: float = 0.05
    repeat_penalty: float = 1.13
    max_new_tokens: int = 180
    history_message_limit: int = 16
    lore_entry_limit: int = 3
    few_shot_limit: int = 0
    seed: int = -1
    relationship_mode: str = "romantic"
    default_sentences_min: int = 1
    default_sentences_max: int = 4
    comfort_sentences_max: int = 5
    practical_advice_sentences_max: int = 6
    debug_show_prompt: bool = False
    debug_verbose_model_loading: bool = False
    quality_control_enabled: bool = False
    regenerate_on_severe_failure: bool = False
    maximum_regenerations: int = 0
    response_budgets: dict[str, dict[str, Any]] | None = None
    interactive_deterministic: bool = False
    interactive_temperature: float = 0.85
    interactive_top_p: float = 0.92
    interactive_top_k: int = 40
    interactive_repetition_penalty: float = 1.10
    evaluation_deterministic: bool = True
    evaluation_seed: int = 3407
    casual_action_probability: float = 0.15
    affectionate_action_probability: float = 0.35
    comfort_action_probability: float = 0.30
    conflict_action_probability: float = 0.20
    casual_followup_question_probability: float = 0.05
    comfort_followup_question_probability: float = 0.30
    practical_followup_question_probability: float = 0.20
    quality_mode: str = "auto"
    automatic_quality_selection: bool = True
    style_controls_path: str | None = None

    @classmethod
    def load(cls, path: str | Path | None = None) -> "GenerationConfig":
        path = Path(path) if path else PACKAGE_ROOT / "config" / "generation.yaml"
        if not path.exists():
            return cls()
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        values = {**asdict(cls()), **_flatten_config(data)}
        env_lora = os.environ.get("COLUMBINA_LORA_PATH", "").strip()
        if env_lora:
            values["lora_path"] = env_lora
        env_scale = os.environ.get("COLUMBINA_LORA_SCALE", "").strip()
        if env_scale:
            values["lora_scale"] = float(env_scale)
        for env_name, field_name in {
            "COLUMBINA_CONTEXT_LENGTH": "context_length",
            "COLUMBINA_GPU_LAYERS": "gpu_layers",
            "COLUMBINA_BATCH_SIZE": "batch_size",
            "COLUMBINA_UBATCH_SIZE": "ubatch_size",
            "COLUMBINA_THREADS": "threads",
            "COLUMBINA_THREADS_BATCH": "threads_batch",
            "COLUMBINA_PROMPT_CACHE_MB": "prompt_cache_mb",
        }.items():
            env_value = os.environ.get(env_name, "").strip()
            if env_value:
                values[field_name] = int(env_value)
        for env_name, field_name in {
            "COLUMBINA_FLASH_ATTENTION": "flash_attention",
            "COLUMBINA_OFFLOAD_KQV": "offload_kqv",
        }.items():
            env_value = os.environ.get(env_name, "").strip()
            if env_value:
                values[field_name] = env_value.casefold() in {"1", "true", "yes", "on"}
        return cls(**values)

    def merged(self, overrides: dict[str, Any] | None = None) -> "GenerationConfig":
        data = asdict(self)
        if overrides:
            unknown = sorted(set(overrides) - set(data))
            if unknown:
                raise ValueError(f"Unknown generation override(s): {', '.join(unknown)}")
            data.update(overrides)
        return GenerationConfig(**_validate_config(data))

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def budget_for(self, mode: str) -> dict[str, Any]:
        budgets = self.response_budgets or DEFAULT_RESPONSE_BUDGETS
        return dict(budgets.get(mode) or budgets["casual"])

    def selected_quality_mode(self, response_mode: str, emotional_weight: str, explicit_quality: bool = False) -> str:
        configured = str(self.quality_mode or "auto").lower()
        if configured in {"fast", "quality"} and not self.automatic_quality_selection:
            return configured.title()
        if explicit_quality or response_mode in {"conflict", "lore"}:
            return "Quality"
        if response_mode == "comfort" and emotional_weight in {"serious", "crisis"}:
            return "Quality"
        return "Fast"


def env_model_path() -> str | None:
    return os.environ.get("COLUMBINA_MODEL_PATH") or os.environ.get("MODEL_PATH")


def estimate_tokens(text: str) -> int:
    return max(1, (len(text or "") + 3) // 4)


def _flatten_config(data: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(data, dict):
        return {}
    if any(key in data for key in ("model", "generation", "context", "debug", "quality_control")):
        flat: dict[str, Any] = {}
        flat.update(data.get("model") or {})
        flat.update(data.get("generation") or {})
        flat.update(data.get("context") or {})
        relationship = data.get("relationship") or {}
        flat.update(relationship)
        response_length = data.get("response_length") or {}
        flat.update(response_length)
        debug = data.get("debug") or {}
        flat["debug_show_prompt"] = bool(debug.get("show_prompt", False))
        flat["debug_verbose_model_loading"] = bool(debug.get("verbose_model_loading", False))
        quality = data.get("quality_control") or {}
        flat["quality_control_enabled"] = bool(quality.get("enabled", False))
        flat["regenerate_on_severe_failure"] = bool(quality.get("regenerate_on_severe_failure", False))
        flat["maximum_regenerations"] = int(quality.get("maximum_regenerations", 0))
        if "response_budgets" in data:
            flat["response_budgets"] = data.get("response_budgets")
        interactive = data.get("interactive_generation") or {}
        flat["interactive_deterministic"] = bool(interactive.get("deterministic", False))
        flat["interactive_temperature"] = float(interactive.get("temperature", 0.85))
        flat["interactive_top_p"] = float(interactive.get("top_p", 0.92))
        flat["interactive_top_k"] = int(interactive.get("top_k", 40))
        flat["interactive_repetition_penalty"] = float(interactive.get("repetition_penalty", 1.10))
        evaluation = data.get("evaluation_generation") or {}
        flat["evaluation_deterministic"] = bool(evaluation.get("deterministic", True))
        flat["evaluation_seed"] = int(evaluation.get("seed", 3407))
        style = data.get("style") or {}
        flat["casual_action_probability"] = float(style.get("casual_action_probability", 0.15))
        flat["affectionate_action_probability"] = float(style.get("affectionate_action_probability", 0.35))
        flat["comfort_action_probability"] = float(style.get("comfort_action_probability", 0.30))
        flat["conflict_action_probability"] = float(style.get("conflict_action_probability", 0.20))
        flat["casual_followup_question_probability"] = float(style.get("casual_followup_question_probability", 0.05))
        flat["comfort_followup_question_probability"] = float(style.get("comfort_followup_question_probability", 0.30))
        flat["practical_followup_question_probability"] = float(style.get("practical_followup_question_probability", 0.20))
        controls = data.get("quality_modes") or {}
        flat["quality_mode"] = str(controls.get("quality_mode", "auto"))
        flat["automatic_quality_selection"] = bool(controls.get("automatic_quality_selection", True))
        flat["style_controls_path"] = controls.get("style_controls_path")
        return _validate_config(flat)
    return _validate_config(dict(data))


def _validate_config(data: dict[str, Any]) -> dict[str, Any]:
    mode = str(data.get("relationship_mode", "romantic"))
    if mode not in {"platonic", "developing", "romantic"}:
        raise ValueError(f"Invalid relationship_mode: {mode}")
    data["relationship_mode"] = mode
    quality_mode = str(data.get("quality_mode", "auto")).lower()
    if quality_mode not in {"auto", "fast", "quality"}:
        raise ValueError(f"Invalid quality_mode: {quality_mode}")
    data["quality_mode"] = quality_mode
    data["response_budgets"] = data.get("response_budgets") or DEFAULT_RESPONSE_BUDGETS
    for field in ["context_length", "batch_size", "ubatch_size", "threads", "threads_batch", "prompt_cache_mb", "max_new_tokens", "history_message_limit", "lore_entry_limit", "few_shot_limit", "top_k"]:
        if int(data.get(field, 0)) < 0:
            raise ValueError(f"{field} must be non-negative.")
    if int(data.get("context_length", 0)) < 512:
        raise ValueError("context_length must be at least 512.")
    if int(data.get("max_new_tokens", 0)) < 1:
        raise ValueError("max_new_tokens must be at least 1.")
    for field in ["temperature", "top_p", "min_p", "repeat_penalty", "interactive_temperature", "interactive_top_p", "interactive_repetition_penalty", "lora_scale"]:
        value = float(data.get(field, 0))
        if field in {"top_p", "min_p", "interactive_top_p"} and not 0 <= value <= 1:
            raise ValueError(f"{field} must be between 0 and 1.")
        if field not in {"top_p", "min_p", "interactive_top_p"} and value < 0:
            raise ValueError(f"{field} must be non-negative.")
    for field in [
        "casual_action_probability",
        "affectionate_action_probability",
        "comfort_action_probability",
        "conflict_action_probability",
        "casual_followup_question_probability",
        "comfort_followup_question_probability",
        "practical_followup_question_probability",
    ]:
        value = float(data.get(field, 0))
        if not 0 <= value <= 1:
            raise ValueError(f"{field} must be between 0 and 1.")
    _validate_budgets(data["response_budgets"])
    return data


def _validate_budgets(budgets: dict[str, dict[str, Any]]) -> None:
    for mode, budget in budgets.items():
        if mode not in DEFAULT_RESPONSE_BUDGETS and mode not in {"story", "long_form"}:
            raise ValueError(f"Unknown response budget mode: {mode}")
        maximum = budget.get("maximum_sentences")
        if maximum is not None and int(maximum) < 1:
            raise ValueError(f"{mode}.maximum_sentences must be positive.")
        words = str(budget.get("preferred_words", ""))
        if "-" in words:
            left, right = words.split("-", 1)
            if int(left) < 1 or int(right) < int(left):
                raise ValueError(f"{mode}.preferred_words has an impossible range.")
