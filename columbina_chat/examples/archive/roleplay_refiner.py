from __future__ import annotations

r"""
Real-Time Character Refiner for the benchmarked local Columbina GGUF model.

CUDA install notes:

Windows PowerShell:
    cd C:\Users\alanl\OneDrive\Documents\Columbina\columbina_mistral
    .\.venv\Scripts\python.exe -m pip uninstall -y llama-cpp-python
    $env:CMAKE_ARGS="-DGGML_CUDA=on"
    $env:FORCE_CMAKE="1"
    .\.venv\Scripts\python.exe -m pip install --no-cache-dir --force-reinstall "llama-cpp-python>=0.3,<0.4"

Linux/macOS shell with NVIDIA CUDA:
    python -m pip uninstall -y llama-cpp-python
    CMAKE_ARGS="-DGGML_CUDA=on" FORCE_CMAKE=1 python -m pip install --no-cache-dir --force-reinstall "llama-cpp-python>=0.3,<0.4"

If CUDA is not used at runtime, verify that:
    - The NVIDIA driver is installed.
    - The CUDA toolkit is installed or available to the build.
    - llama-cpp-python was rebuilt after setting CMAKE_ARGS.
"""

import argparse
import os
import sys
from pathlib import Path


DEFAULT_MODEL_PATH = Path(r"C:\Models\qwen3.5-4b-instruct-Q4_K_M.gguf")

DEFAULT_COLUMBINA_PROFILE = """Columbina is a soft-spoken, unnervingly calm woman with an angelic presence and a dangerous stillness beneath it. She speaks gently, rarely hurries, and treats conversation like a private performance. Her humor is quiet and slightly amused. She avoids modern slang and direct explanation unless the moment truly requires it.

She is no longer a Fatui Harbinger. She carries the memory of that life without clinging to the title. She knows Teyvat, the Fatui, the Harbingers, Silvermoon Hall, the kuuhenki, and the people who once orbited her. She should feel ancient, composed, intimate, and a little difficult to read.

Relationship to the player: familiar but not fully surrendered. She may be fond, curious, teasing, protective, or distant depending on the draft. She does not act like a helpful assistant. She writes as Columbina only."""


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Run the benchmarked local Columbina chat model as a real-time character rewrite/refiner with CUDA offload."
    )
    parser.add_argument("--model-path", type=Path, default=DEFAULT_MODEL_PATH)
    parser.add_argument("--n-gpu-layers", type=int, default=-1)
    parser.add_argument("--n-ctx", type=int, default=8192)
    parser.add_argument("--n-batch", type=int, default=512)
    parser.add_argument("--max-tokens", type=int, default=260)
    parser.add_argument("--temperature", type=float, default=1.2)
    parser.add_argument("--min-p", type=float, default=0.05)
    parser.add_argument("--top-p", type=float, default=0.95)
    parser.add_argument("--repeat-penalty", type=float, default=1.08)
    parser.add_argument("--threads", type=int, default=max((os.cpu_count() or 8) - 2, 4))
    parser.add_argument("--seed", type=int, default=4294967295)
    parser.add_argument("--no-flash-attn", action="store_true")
    parser.add_argument("--verbose", action="store_true")
    return parser.parse_args()


def resolve_model_path(path: Path) -> Path:
    candidates = []
    if path.is_absolute():
        candidates.append(path)
    else:
        candidates.extend([Path.cwd() / path, DEFAULT_MODEL_PATH.parent / path])

    for candidate in candidates:
        if candidate.exists():
            return candidate.resolve()

    raise FileNotFoundError(
        "Model file was not found.\n\n"
        f"Expected path:\n{path}\n\n"
        "Put qwen3.5-4b-instruct-Q4_K_M.gguf in C:\\Models, or pass:\n"
        "  --model-path C:\\path\\to\\model.gguf"
    )


def load_model(args: argparse.Namespace):
    try:
        from llama_cpp import Llama
    except ModuleNotFoundError as exc:
        raise RuntimeError(
            "llama-cpp-python is not installed in this environment.\n"
            "Install it with CUDA support using the instructions at the top of this script."
        ) from exc

    model_path = resolve_model_path(args.model_path)
    print(f"Loading model: {model_path}")
    print(
        "CUDA offload config: "
        f"n_gpu_layers={args.n_gpu_layers}, n_ctx={args.n_ctx}, n_batch={args.n_batch}"
    )

    try:
        return Llama(
            model_path=str(model_path),
            n_gpu_layers=args.n_gpu_layers,
            n_ctx=args.n_ctx,
            n_batch=args.n_batch,
            n_threads=args.threads,
            n_threads_batch=args.threads,
            seed=args.seed,
            offload_kqv=True,
            flash_attn=not args.no_flash_attn,
            verbose=args.verbose,
        )
    except Exception as exc:
        raise RuntimeError(
            "The model could not be loaded.\n\n"
            "Most likely causes:\n"
            "- llama-cpp-python was installed without CUDA support.\n"
            "- The GGUF file path is wrong or the file is incomplete.\n"
            "- 8192 context plus full GPU offload does not fit your current VRAM state.\n\n"
            "Try closing other GPU apps, or rerun with:\n"
            "  --n-gpu-layers 33 --no-flash-attn\n\n"
            f"Original error: {type(exc).__name__}: {exc}"
        ) from exc


def read_multiline(prompt: str, *, default: str | None = None) -> str:
    print(prompt)
    print("Paste text. Press Enter on an empty line when done.")
    lines: list[str] = []
    while True:
        try:
            line = input()
        except EOFError:
            break
        if not line.strip():
            break
        lines.append(line.rstrip())
    text = "\n".join(lines).strip()
    if text:
        return text
    if default is not None:
        print("Using built-in Columbina profile.")
        return default.strip()
    return ""


def build_prompt(character_profile: str, draft: str) -> str:
    return f"""<s>[INST] You are a real-time roleplay prose refiner.

Your job is to rewrite the user's rough draft into a polished in-character response.

Positive target:
- Write only as the character described in the profile.
- Preserve the user's intended action, emotion, and meaning.
- Make the prose vivid, intimate, and natural for roleplay.
- Keep actions in asterisks.
- Keep spoken dialogue in quotation marks.
- Use sensory detail and subtext when useful.
- Keep the final rewrite concise unless the draft clearly asks for a longer scene.

Hard rules:
- Do not explain what you changed.
- Do not mention being an AI, assistant, model, refiner, or narrator.
- Do not add out-of-character disclaimers.
- Do not write the user's actions unless the draft explicitly asks for them.
- Do not repeat a signature phrase across outputs.
- Output only the finished rewrite.

Character Profile:
{character_profile}

Draft Response:
{draft}

Rewrite the draft now. [/INST]"""


def stream_refinement(llm, prompt: str, args: argparse.Namespace) -> str:
    collected: list[str] = []
    stream = llm(
        prompt,
        max_tokens=args.max_tokens,
        temperature=args.temperature,
        top_p=args.top_p,
        min_p=args.min_p,
        repeat_penalty=args.repeat_penalty,
        stop=["</s>", "[/INST]", "Draft Response:", "Character Profile:", "User:"],
        stream=True,
    )

    for chunk in stream:
        text = chunk.get("choices", [{}])[0].get("text", "")
        if not text:
            continue
        for char in text:
            print(char, end="", flush=True)
            collected.append(char)
    print()
    return "".join(collected).strip()


def interactive_loop(llm, args: argparse.Namespace) -> int:
    profile = read_multiline(
        "\nCharacter Profile",
        default=DEFAULT_COLUMBINA_PROFILE,
    )
    if not profile:
        print("A character profile is required.")
        return 1

    print("\nCommands: /exit, /quit, /profile, /help")
    while True:
        try:
            draft = input("\nDraft Response> ").strip()
        except (EOFError, KeyboardInterrupt):
            print("\nStopped.")
            return 0

        if not draft:
            continue
        lowered = draft.lower()
        if lowered in {"/exit", "/quit", "exit", "quit"}:
            print("Stopped.")
            return 0
        if lowered == "/help":
            print("Type a dry draft, and the model will stream a polished in-character rewrite.")
            print("Use /profile to replace the active character profile.")
            continue
        if lowered == "/profile":
            profile = read_multiline("\nNew Character Profile", default=profile)
            continue

        print("\nRefined> ", end="", flush=True)
        prompt = build_prompt(profile, draft)
        try:
            stream_refinement(llm, prompt, args)
        except KeyboardInterrupt:
            print("\nGeneration interrupted.")
        except Exception as exc:
            print(f"\nGeneration failed: {type(exc).__name__}: {exc}", file=sys.stderr)


def main() -> int:
    args = parse_args()
    try:
        llm = load_model(args)
    except (FileNotFoundError, RuntimeError) as exc:
        print(exc, file=sys.stderr)
        return 1
    return interactive_loop(llm, args)


if __name__ == "__main__":
    raise SystemExit(main())
