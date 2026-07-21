from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from columbina_engine.config import GenerationConfig, estimate_tokens
from columbina_engine.character import CharacterConfig
from columbina_engine.env import load_project_env
from columbina_engine.exceptions import ColumbinaEngineError
from columbina_engine.model import LocalLlamaModel

DEFAULT_MODEL_PATH = Path(r"C:\Models\qwen3.5-4b-instruct-Q4_K_M.gguf")

SYSTEM_PROMPT = CharacterConfig.load().realtime_text()


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Benchmark the local Qwen chat model without ASR or TTS.")
    parser.add_argument("--model-path", type=Path, default=None)
    parser.add_argument("--prompt", default="hello bina")
    parser.add_argument("--runs", type=int, default=2)
    parser.add_argument("--max-new-tokens", type=int, default=48)
    parser.add_argument("--context-length", type=int, default=None)
    parser.add_argument("--gpu-layers", type=int, default=None)
    parser.add_argument("--batch-size", type=int, default=None)
    parser.add_argument("--no-flash-attn", action="store_true")
    parser.add_argument("--verbose-loading", action="store_true")
    return parser.parse_args()


def main() -> int:
    load_project_env(PROJECT_ROOT)
    args = parse_args()
    model_path = args.model_path or Path(os.environ.get("COLUMBINA_MODEL_PATH") or DEFAULT_MODEL_PATH)

    overrides = {
        "max_new_tokens": args.max_new_tokens,
        "quality_control_enabled": False,
        "regenerate_on_severe_failure": False,
        "maximum_regenerations": 0,
        "history_message_limit": 0,
        "lore_entry_limit": 0,
        "few_shot_limit": 0,
        "flash_attention": not args.no_flash_attn,
        "debug_verbose_model_loading": args.verbose_loading,
    }
    if args.context_length is not None:
        overrides["context_length"] = args.context_length
    if args.gpu_layers is not None:
        overrides["gpu_layers"] = args.gpu_layers
    if args.batch_size is not None:
        overrides["batch_size"] = args.batch_size
        overrides["ubatch_size"] = args.batch_size

    generation = GenerationConfig.load().merged(overrides)
    loaded_at = time.perf_counter()
    try:
        model = LocalLlamaModel(model_path, generation)
    except ColumbinaEngineError as exc:
        print(exc)
        return 1
    load_seconds = time.perf_counter() - loaded_at

    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": args.prompt},
    ]
    prompt_tokens = sum(estimate_tokens(message["content"]) for message in messages)
    print(f"Model: {model_path}")
    print(f"Load: {load_seconds:.2f}s")
    print(f"Prompt tokens~{prompt_tokens}")
    print(f"Runtime: {json.dumps(model.debug_info(), sort_keys=True)}")

    for run in range(1, max(1, args.runs) + 1):
        started = time.perf_counter()
        first_token = None
        pieces = []
        for token in model.generate_stream(messages, generation):
            if first_token is None:
                first_token = time.perf_counter() - started
            pieces.append(token)
        elapsed = time.perf_counter() - started
        text = "".join(pieces).strip()
        generated_tokens = estimate_tokens(text)
        rate = generated_tokens / elapsed if elapsed > 0 else 0.0
        print(
            f"Run {run}: first_token={_fmt(first_token)} total={elapsed:.2f}s "
            f"generated_tokens~{generated_tokens} rate~{rate:.1f} tok/s"
        )
        print(f"Reply: {text}\n")
    return 0


def _fmt(value: float | None) -> str:
    return "n/a" if value is None else f"{value:.2f}s"


if __name__ == "__main__":
    raise SystemExit(main())
