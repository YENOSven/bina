from __future__ import annotations

import argparse
import json
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path


DEFAULT_LLAMA_CPP_DIR = Path("/mnt/c/Models/llama.cpp")
DEFAULT_BASE_MODEL_ID = "Qwen/Qwen2.5-7B-Instruct"


def main() -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Export a validated HF LoRA checkpoint as a standalone GGUF LoRA adapter, using "
            "llama.cpp's native convert_lora_to_gguf.py rather than merging through Unsloth."
        )
    )
    parser.add_argument("--adapter", type=Path, required=True, help="HF LoRA checkpoint directory (adapter_hf/).")
    parser.add_argument("--output", type=Path, required=True, help="Directory for the exported GGUF adapter file.")
    parser.add_argument(
        "--quantization",
        default="f16",
        choices=["f32", "f16", "bf16", "q8_0", "auto"],
        help="GGUF tensor dtype for the LoRA delta weights. f16 matches every adapter this project "
        "has shipped so far (v1-v5); q4_k_m/q5_k_m are not offered here because llama.cpp's LoRA "
        "converter does not k-quantize adapter deltas the way it quantizes full base models.",
    )
    parser.add_argument(
        "--base-model-id",
        default=DEFAULT_BASE_MODEL_ID,
        help="HF repo used ONLY for base config/tokenizer metadata (vocab size, architecture, chat "
        "template) -- no base model weights are downloaded or needed. Deliberately defaults to the "
        "unquantized 'Qwen/Qwen2.5-7B-Instruct' rather than the adapter's own recorded base "
        "('unsloth/Qwen2.5-7B-Instruct-bnb-4bit'): pointing at a bitsandbytes-quantized config trips "
        "convert_lora_to_gguf.py's 'Quant method is not yet supported: bitsandbytes' error, since it "
        "tries to dequantize base tensors it doesn't actually need for a LoRA-only export.",
    )
    parser.add_argument(
        "--llama-cpp-dir",
        type=Path,
        default=DEFAULT_LLAMA_CPP_DIR,
        help="Local llama.cpp checkout containing convert_lora_to_gguf.py.",
    )
    parser.add_argument(
        "--python",
        default=sys.executable,
        help="Python interpreter to run convert_lora_to_gguf.py with (needs `transformers`; the "
        "project's .venv-qwen35 already has it). Defaults to whatever interpreter runs this script.",
    )
    args = parser.parse_args()

    if not (args.adapter / "adapter_config.json").is_file() or not (
        args.adapter / "adapter_model.safetensors"
    ).is_file():
        raise SystemExit(f"Not a complete HF LoRA adapter directory: {args.adapter}")
    converter = args.llama_cpp_dir / "convert_lora_to_gguf.py"
    if not converter.is_file():
        raise SystemExit(f"llama.cpp LoRA converter not found: {converter}")

    args.output.mkdir(parents=True, exist_ok=True)
    outfile = args.output / f"{args.adapter.parent.name}-lora-{args.quantization}.gguf"

    command = [
        args.python,
        str(converter),
        str(args.adapter),
        "--outfile",
        str(outfile),
        "--outtype",
        args.quantization,
        "--base-model-id",
        args.base_model_id,
    ]
    print("Running:", " ".join(command))
    subprocess.run(command, check=True)

    if not outfile.is_file():
        raise SystemExit(f"Converter reported success but output is missing: {outfile}")

    provenance = {
        "source_adapter": str(args.adapter.resolve()),
        "quantization": args.quantization,
        "base_model_config_source": f"{args.base_model_id} (config/tokenizer metadata only, no weights)",
        "conversion_tool": str(converter),
        "output_file": str(outfile.resolve()),
        "exported_at_utc": datetime.now(UTC).isoformat(),
    }
    (args.output / "export_provenance.json").write_text(
        json.dumps(provenance, indent=2) + "\n", encoding="utf-8"
    )
    print(f"GGUF export complete: {outfile}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
