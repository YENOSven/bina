from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from columbina_engine import ColumbinaEngine, ColumbinaEngineError
from columbina_engine.env import load_project_env, resolve_model_profile

DEFAULT_MODEL_PATH = Path(r"C:\Models\qwen3.5-4b-instruct-Q4_K_M.gguf")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Quick terminal chat against the local Columbina model.")
    parser.add_argument(
        "--model-profile",
        default=None,
        help="Name of a COLUMBINA_PROFILE_<NAME>_* block in .env; overrides COLUMBINA_MODEL_PROFILE.",
    )
    return parser.parse_args()


def main() -> int:
    load_project_env(PROJECT_ROOT)
    args = parse_args()
    resolve_model_profile(args.model_profile)
    model_path = os.environ.get("COLUMBINA_MODEL_PATH") or str(DEFAULT_MODEL_PATH)
    if not model_path:
        print("No model path provided.")
        return 1
    print(f"Model path: {model_path}")
    print("\nLoading local model...\n")
    try:
        engine = ColumbinaEngine(model_path=Path(model_path))
    except ColumbinaEngineError as exc:
        print(exc)
        return 1
    history: list[dict] = []
    debug = False
    while True:
        user_input = input("You: ").strip()
        if not user_input:
            continue
        if user_input == "/quit":
            return 0
        if user_input == "/clear":
            history.clear()
            print("History cleared.")
            continue
        if user_input == "/regen":
            if len(history) < 2:
                print("No previous response to regenerate.")
                continue
            last_user = history[-2]["content"]
            prior_history = history[:-2]
            try:
                result = engine.regenerate(last_user, history=prior_history, debug=debug)
            except ColumbinaEngineError as exc:
                print(exc)
                continue
            response = _print_result(result, debug=debug)
            history[-1] = {"role": "assistant", "content": response}
            continue
        if user_input == "/debug":
            debug = not debug
            print(f"Debug {'on' if debug else 'off'}.")
            continue
        if user_input.startswith("/ooc"):
            question = user_input[4:].strip()
            if not question:
                print("OOC: Ask a technical question after /ooc, for example: /ooc what model path is loaded?")
            elif "prompt" in question.lower() or "hidden" in question.lower() or "instruction" in question.lower():
                print("OOC: I can discuss commands, files, and configuration at a high level, but I will not reveal hidden prompts or private instructions.")
            else:
                print("OOC: This terminal loads the local GGUF once and keeps conversation history in memory. Use /debug for selected examples, lore, memories, prompt size, and generation settings.")
            continue
        try:
            result = engine.generate(user_input, history=history, debug=debug)
        except ColumbinaEngineError as exc:
            print(exc)
            continue
        response = _print_result(result, debug=debug)
        history.extend(
            [
                {"role": "user", "content": user_input},
                {"role": "assistant", "content": response},
            ]
        )


def _print_result(result, debug: bool) -> str:
    if debug:
        print(f"Debug: selected_examples={result.selected_examples}")
        print(f"Debug: selected_lore={[entry.get('id') for entry in result.selected_lore]}")
        print(f"Debug: selected_memories={result.selected_memories}")
        print(f"Debug: response_mode={result.response_mode}")
        print(f"Debug: response_budget={result.response_budget}")
        print(f"Debug: history_messages={result.history_message_count}")
        print(f"Debug: estimated_prompt_tokens={result.estimated_prompt_tokens}")
        print(f"Debug: repeated_motifs={result.repeated_motifs}")
        print(f"Debug: quality_report={result.quality_report}")
        print(f"Debug: chat_format={result.chat_format}")
        print(f"Debug: embedded_chat_template_detected={result.embedded_chat_template_detected}")
        print(f"Debug: regenerated={result.regenerated}")
        print(f"Debug: generation_settings={result.generation_settings}")
        response = result.text
    else:
        response = result
    print(f"Columbina: {response}\n")
    return response


if __name__ == "__main__":
    raise SystemExit(main())
