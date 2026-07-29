from __future__ import annotations

import argparse
import json
import random
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from columbina_engine.character import CharacterConfig


DEFAULT_MODEL = "unsloth/Qwen2.5-7B-Instruct-bnb-4bit"
DEFAULT_TARGET_MODULES = "q_proj,k_proj,v_proj,o_proj,gate_proj,up_proj,down_proj"


def main() -> int:
    parser = argparse.ArgumentParser(
        description=(
            "DPO-refine a Columbina LoRA adapter on preference pairs (data/contrastive_examples.jsonl), "
            "teaching the model to prefer in-voice, in-character responses over generic-assistant ones -- "
            "a direct comparative signal that plain SFT on isolated example pairs can't provide."
        )
    )
    parser.add_argument(
        "--model",
        default=DEFAULT_MODEL,
        help="Either a base model id/path, or the adapter_hf/ directory of an already-SFT-trained "
        "checkpoint (e.g. the v10 LoRA) to continue training with DPO. Continuing from an existing "
        "SFT adapter is the standard DPO pattern and is what --base-adapter is for; this flag stays "
        "the plain base model unless you also pass --base-adapter.",
    )
    parser.add_argument(
        "--base-adapter",
        type=Path,
        default=None,
        help="Path to an existing adapter_hf/ directory (e.g. /mnt/c/Models/columbina-qwen25-7b-lora-v10/"
        "adapter_hf) whose LoRA weights DPO training continues from, instead of starting a fresh LoRA "
        "on --model. This is what actually combines the SFT and DPO stages into one final adapter.",
    )
    parser.add_argument("--contrastive-examples", type=Path, default=PROJECT_ROOT / "data" / "contrastive_examples.jsonl")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--val-ratio", type=float, default=0.1)
    parser.add_argument("--epochs", type=float, default=2.0)
    parser.add_argument("--max-steps", type=int, default=0, help="0 means use epochs.")
    parser.add_argument("--learning-rate", type=float, default=5e-6)
    parser.add_argument(
        "--beta",
        type=float,
        default=0.1,
        help="DPO temperature: how strongly the loss penalizes preferring rejected over chosen. "
        "Lower beta (e.g. 0.05) is a stronger update per pair; higher (0.3+) is gentler. TRL/DPO "
        "papers commonly use 0.1-0.5; start conservative since this dataset is small (a couple hundred "
        "pairs), where an aggressive beta risks overfitting to a handful of specific phrasings.",
    )
    parser.add_argument("--max-seq-length", type=int, default=512)
    parser.add_argument("--max-prompt-length", type=int, default=384)
    parser.add_argument("--rank", type=int, default=8, help="Only used when --base-adapter is not given.")
    parser.add_argument("--gradient-accumulation", type=int, default=8)
    parser.add_argument("--warmup-ratio", type=float, default=0.1)
    parser.add_argument("--eval-steps", type=int, default=10)
    parser.add_argument("--save-steps", type=int, default=10)
    parser.add_argument("--save-total-limit", type=int, default=4)
    parser.add_argument("--early-stopping-patience", type=int, default=3)
    parser.add_argument("--seed", type=int, default=3407)
    parser.add_argument("--mode", choices=["qlora", "bf16-lora"], default="qlora")
    parser.add_argument(
        "--target-modules",
        default=DEFAULT_TARGET_MODULES,
        help="Only used when --base-adapter is not given; an existing adapter keeps its own target modules.",
    )
    parser.add_argument("--dry-run", action="store_true", help="Validate data and environment without training.")
    args = parser.parse_args()

    character = CharacterConfig.load()
    system_prompt = character.realtime_text()

    rows = _read_jsonl(args.contrastive_examples)
    _validate_rows(rows)
    train_rows, val_rows = _split(rows, val_ratio=args.val_ratio, seed=args.seed)
    profile = {
        "total_pairs": len(rows),
        "train_count": len(train_rows),
        "validation_count": len(val_rows),
        "reason_counts": _reason_counts(rows),
    }

    args.output.mkdir(parents=True, exist_ok=True)
    (args.output / "data_profile.json").write_text(
        json.dumps(profile, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    if args.dry_run:
        print(json.dumps(profile, indent=2, ensure_ascii=False))
        print("Dry run complete: contrastive data is valid. Training was not started.")
        return 0

    try:
        import unsloth  # noqa: F401  # Must patch Transformers/TRL before either is imported.
        from unsloth import FastLanguageModel, is_bfloat16_supported
        from datasets import Dataset
        from peft import PeftModel
        from transformers import EarlyStoppingCallback
        from trl import DPOConfig, DPOTrainer
    except ModuleNotFoundError as exc:
        raise SystemExit(
            f"Missing training dependency {exc.name!r}. Install training/requirements-qwen-lora.txt in WSL "
            "(DPO also needs 'mergekit': pip install mergekit)."
        ) from exc

    print(f"Base model: {args.model}")
    print(f"Continuing from adapter: {args.base_adapter or '(none -- fresh LoRA)'}")
    print(f"Contrastive pairs: train={len(train_rows)} validation={len(val_rows)}")

    model, tokenizer = FastLanguageModel.from_pretrained(
        model_name=args.model,
        max_seq_length=args.max_seq_length,
        load_in_4bit=args.mode == "qlora",
        load_in_16bit=args.mode == "bf16-lora",
        full_finetuning=False,
    )
    if args.base_adapter is not None:
        model = PeftModel.from_pretrained(model, str(args.base_adapter), is_trainable=True)
    else:
        model = FastLanguageModel.get_peft_model(
            model,
            r=args.rank,
            target_modules=_target_modules(args.target_modules),
            lora_alpha=args.rank * 2,
            lora_dropout=0,
            bias="none",
            use_gradient_checkpointing="unsloth",
            random_state=args.seed,
            use_rslora=True,
        )

    train_dataset = Dataset.from_list([_to_dpo_row(row, tokenizer, system_prompt) for row in train_rows])
    eval_dataset = Dataset.from_list([_to_dpo_row(row, tokenizer, system_prompt) for row in val_rows])

    config_kwargs = dict(
        output_dir=str(args.output / "checkpoints"),
        num_train_epochs=args.epochs,
        per_device_train_batch_size=1,
        per_device_eval_batch_size=1,
        gradient_accumulation_steps=args.gradient_accumulation,
        learning_rate=args.learning_rate,
        warmup_ratio=args.warmup_ratio,
        weight_decay=0.01,
        lr_scheduler_type="cosine",
        optim="adamw_8bit" if args.mode == "qlora" else "adamw_torch",
        bf16=bool(is_bfloat16_supported()),
        fp16=not bool(is_bfloat16_supported()),
        logging_steps=2,
        eval_strategy="steps",
        eval_steps=args.eval_steps,
        save_strategy="steps",
        save_steps=args.save_steps,
        save_total_limit=args.save_total_limit,
        load_best_model_at_end=True,
        metric_for_best_model="eval_loss",
        greater_is_better=False,
        seed=args.seed,
        data_seed=args.seed,
        report_to="none",
        beta=args.beta,
        max_length=args.max_seq_length,
        max_prompt_length=args.max_prompt_length,
    )
    if args.max_steps > 0:
        config_kwargs["max_steps"] = args.max_steps
    training_args = DPOConfig(**config_kwargs)

    trainer = DPOTrainer(
        model=model,
        ref_model=None,  # PEFT model: TRL uses the adapter-disabled base as the implicit reference.
        args=training_args,
        train_dataset=train_dataset,
        eval_dataset=eval_dataset,
        processing_class=tokenizer,
        callbacks=[EarlyStoppingCallback(early_stopping_patience=args.early_stopping_patience)],
    )
    train_result = trainer.train()
    evaluation = trainer.evaluate()

    adapter_dir = args.output / "adapter_hf"
    model.save_pretrained(adapter_dir)
    tokenizer.save_pretrained(adapter_dir)
    metrics = {
        "base_model": args.model,
        "base_adapter": str(args.base_adapter) if args.base_adapter else None,
        "mode": args.mode,
        "beta": args.beta,
        "epochs": args.epochs,
        "max_steps": args.max_steps,
        "learning_rate": args.learning_rate,
        "early_stopping_patience": args.early_stopping_patience,
        "best_model_checkpoint": trainer.state.best_model_checkpoint,
        "data_profile": profile,
        "train": train_result.metrics,
        "evaluation": evaluation,
    }
    (args.output / "metrics.json").write_text(
        json.dumps(metrics, indent=2, ensure_ascii=False, default=str) + "\n", encoding="utf-8"
    )
    print(f"Best DPO-refined adapter saved to {adapter_dir}")
    print("Convert this adapter to GGUF (training/export_qwen35_checkpoint_to_gguf.py) before setting COLUMBINA_LORA_PATH.")
    return 0


def _to_dpo_row(row: dict, tokenizer, system_prompt: str) -> dict:
    prompt = tokenizer.apply_chat_template(
        [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": row["user"]},
        ],
        tokenize=False,
        add_generation_prompt=True,
    )
    return {"prompt": prompt, "chosen": row["preferred"], "rejected": row["rejected"]}


def _read_jsonl(path: Path) -> list[dict]:
    if not path.is_file():
        raise SystemExit(f"Missing contrastive examples file: {path}")
    rows = []
    for line_number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError as exc:
            raise SystemExit(f"{path}:{line_number}: invalid JSON: {exc}") from exc
    if not rows:
        raise SystemExit(f"Contrastive examples file is empty: {path}")
    return rows


def _validate_rows(rows: list[dict]) -> None:
    seen_users: set[str] = set()
    for index, row in enumerate(rows, start=1):
        for key in ("user", "preferred", "rejected"):
            if not str(row.get(key) or "").strip():
                raise SystemExit(f"Row {index} ({row.get('id')}): missing or empty {key!r}.")
        if row["preferred"].strip() == row["rejected"].strip():
            raise SystemExit(f"Row {index} ({row.get('id')}): preferred and rejected are identical.")
        seen_users.add(row["user"].strip().casefold())


def _split(rows: list[dict], *, val_ratio: float, seed: int) -> tuple[list[dict], list[dict]]:
    shuffled = list(rows)
    random.Random(seed).shuffle(shuffled)
    val_count = max(1, round(len(shuffled) * val_ratio))
    return shuffled[val_count:], shuffled[:val_count]


def _reason_counts(rows: list[dict]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for row in rows:
        for reason in row.get("reason") or []:
            counts[reason] = counts.get(reason, 0) + 1
    return dict(sorted(counts.items(), key=lambda item: item[1], reverse=True))


def _target_modules(value: str) -> list[str]:
    value = str(value or "").strip()
    if not value or value == "all-linear":
        value = DEFAULT_TARGET_MODULES
    return [item.strip() for item in value.split(",") if item.strip()]


if __name__ == "__main__":
    raise SystemExit(main())
