from __future__ import annotations

import argparse
import inspect
import json
import os
import platform
import random
import statistics
from pathlib import Path


DEFAULT_MODEL = "unsloth/Qwen2.5-7B-Instruct-bnb-4bit"
DEFAULT_TARGET_MODULES = (
    "q_proj,k_proj,v_proj,o_proj,gate_proj,up_proj,down_proj"
)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="QLoRA/LoRA tune a Qwen chat model on clean Columbina dialogue."
    )
    parser.add_argument("--train", type=Path, required=True)
    parser.add_argument("--validation", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--model", default=DEFAULT_MODEL)
    parser.add_argument("--epochs", type=float, default=1.5)
    parser.add_argument("--max-steps", type=int, default=0, help="0 means use epochs.")
    parser.add_argument("--learning-rate", type=float, default=4e-5)
    parser.add_argument("--max-seq-length", type=int, default=512)
    parser.add_argument("--rank", type=int, default=8)
    parser.add_argument("--gradient-accumulation", type=int, default=16)
    parser.add_argument("--warmup-ratio", type=float, default=0.06)
    parser.add_argument("--eval-steps", type=int, default=25)
    parser.add_argument("--save-steps", type=int, default=25)
    parser.add_argument("--save-total-limit", type=int, default=4)
    parser.add_argument("--early-stopping-patience", type=int, default=3)
    parser.add_argument("--seed", type=int, default=3407)
    parser.add_argument("--mode", choices=["qlora", "bf16-lora"], default="qlora")
    parser.add_argument(
        "--loss-mode",
        choices=["chatml-response", "assistant-only"],
        default="chatml-response",
        help=(
            "chatml-response uses Unsloth response-only masking after rendering the Qwen ChatML template. "
            "assistant-only uses TRL assistant_only_loss when the installed template supports it."
        ),
    )
    parser.add_argument(
        "--target-modules",
        default=DEFAULT_TARGET_MODULES,
        help="Comma-separated PEFT projections. The default covers Qwen attention and MLP layers.",
    )
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--dry-run", action="store_true", help="Validate data and environment without training.")
    args = parser.parse_args()

    train_rows = _read_jsonl(args.train)
    validation_rows = _read_jsonl(args.validation)
    profile = _profile_dataset(train_rows, validation_rows)
    _validate_dataset(train_rows, validation_rows)

    args.output.mkdir(parents=True, exist_ok=True)
    (args.output / "data_profile.json").write_text(
        json.dumps(profile, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    if args.dry_run:
        print(json.dumps(profile, indent=2, ensure_ascii=False))
        print("Dry run complete: dataset is valid. Training was not started.")
        return 0

    try:
        import unsloth  # noqa: F401  # Must patch Transformers/TRL before either is imported.
        from unsloth import FastLanguageModel, is_bfloat16_supported
        from unsloth.chat_templates import train_on_responses_only
        from datasets import load_dataset
        from transformers import EarlyStoppingCallback
        from trl import SFTConfig, SFTTrainer
    except ModuleNotFoundError as exc:
        raise SystemExit(
            f"Missing training dependency {exc.name!r}. Install training/requirements-qwen-lora.txt in WSL."
        ) from exc

    _print_environment(args, profile)
    if args.mode == "qlora":
        print("This project uses QLoRA because the RTX 4060 has 8GB VRAM.")

    model, tokenizer = FastLanguageModel.from_pretrained(
        model_name=args.model,
        max_seq_length=args.max_seq_length,
        load_in_4bit=args.mode == "qlora",
        load_in_16bit=args.mode == "bf16-lora",
        full_finetuning=False,
    )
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

    dataset = load_dataset(
        "json",
        data_files={"train": str(args.train), "validation": str(args.validation)},
    )
    trainer, loss_mode = _build_trainer(
        model=model,
        tokenizer=tokenizer,
        dataset=dataset,
        args=args,
        SFTConfig=SFTConfig,
        SFTTrainer=SFTTrainer,
        EarlyStoppingCallback=EarlyStoppingCallback,
        train_on_responses_only=train_on_responses_only,
        bf16=bool(is_bfloat16_supported()),
    )
    train_result = trainer.train(resume_from_checkpoint=args.resume or None)
    evaluation = trainer.evaluate()

    adapter_dir = args.output / "adapter_hf"
    model.save_pretrained(adapter_dir)
    tokenizer.save_pretrained(adapter_dir)
    metrics = {
        "base_model": args.model,
        "mode": args.mode,
        "loss_mode": loss_mode,
        "epochs": args.epochs,
        "max_steps": args.max_steps,
        "learning_rate": args.learning_rate,
        "max_seq_length": args.max_seq_length,
        "rank": args.rank,
        "gradient_accumulation": args.gradient_accumulation,
        "early_stopping_patience": args.early_stopping_patience,
        "best_model_checkpoint": trainer.state.best_model_checkpoint,
        "dataset_profile": profile,
        "train": train_result.metrics,
        "evaluation": evaluation,
    }
    (args.output / "metrics.json").write_text(
        json.dumps(metrics, indent=2, ensure_ascii=False, default=str) + "\n",
        encoding="utf-8",
    )
    print(f"Best HF adapter saved to {adapter_dir}")
    print("Convert this adapter to GGUF before setting COLUMBINA_LORA_PATH.")
    return 0


def _build_trainer(
    *,
    model,
    tokenizer,
    dataset,
    args,
    SFTConfig,
    SFTTrainer,
    EarlyStoppingCallback,
    train_on_responses_only,
    bf16: bool,
):
    config_kwargs = {
        "output_dir": str(args.output / "checkpoints"),
        "num_train_epochs": args.epochs,
        "per_device_train_batch_size": 1,
        "per_device_eval_batch_size": 1,
        "gradient_accumulation_steps": args.gradient_accumulation,
        "learning_rate": args.learning_rate,
        "warmup_ratio": args.warmup_ratio,
        "weight_decay": 0.01,
        "lr_scheduler_type": "cosine",
        "optim": "adamw_8bit" if args.mode == "qlora" else "adamw_torch",
        "bf16": bf16,
        "fp16": not bf16,
        "logging_steps": 5,
        "eval_strategy": "steps",
        "eval_steps": args.eval_steps,
        "save_strategy": "steps",
        "save_steps": args.save_steps,
        "save_total_limit": args.save_total_limit,
        "load_best_model_at_end": True,
        "metric_for_best_model": "eval_loss",
        "greater_is_better": False,
        "seed": args.seed,
        "data_seed": args.seed,
        "report_to": "none",
        "max_length": args.max_seq_length,
        "packing": False,
    }
    if args.max_steps > 0:
        config_kwargs["max_steps"] = args.max_steps
    accepted = inspect.signature(SFTConfig).parameters
    if "max_seq_length" in accepted and "max_length" not in accepted:
        config_kwargs["max_seq_length"] = config_kwargs.pop("max_length")

    if args.loss_mode == "assistant-only":
        if "assistant_only_loss" not in accepted:
            raise SystemExit("This TRL/SFTConfig version does not expose assistant_only_loss.")
        config_kwargs["assistant_only_loss"] = True
        training_args = SFTConfig(**{key: value for key, value in config_kwargs.items() if key in accepted})
        trainer_kwargs = {
            "model": model,
            "train_dataset": dataset["train"],
            "eval_dataset": dataset["validation"],
            "args": training_args,
            "callbacks": [
                EarlyStoppingCallback(early_stopping_patience=args.early_stopping_patience)
            ],
        }
        _attach_tokenizer(trainer_kwargs, SFTTrainer, tokenizer)
        return SFTTrainer(**trainer_kwargs), "assistant_only_loss"

    rendered = _render_dataset(dataset, tokenizer)
    config_kwargs["dataset_text_field"] = "text"
    training_args = SFTConfig(**{key: value for key, value in config_kwargs.items() if key in accepted})
    trainer_kwargs = {
        "model": model,
        "train_dataset": rendered["train"],
        "eval_dataset": rendered["validation"],
        "args": training_args,
        "callbacks": [
            EarlyStoppingCallback(early_stopping_patience=args.early_stopping_patience)
        ],
    }
    _attach_tokenizer(trainer_kwargs, SFTTrainer, tokenizer)
    trainer = SFTTrainer(**trainer_kwargs)
    sample_text = rendered["train"][0]["text"]
    if "<|im_start|>assistant" not in sample_text or "<|im_start|>user" not in sample_text:
        raise SystemExit(
            "The Qwen chat template did not render expected ChatML markers, "
            "so response-only masking would be unsafe."
        )
    loss_mode = "unsloth_train_on_responses_only_chatml"
    trainer = train_on_responses_only(
        trainer,
        instruction_part="<|im_start|>user\n",
        response_part="<|im_start|>assistant\n",
    )
    return trainer, loss_mode


def _attach_tokenizer(trainer_kwargs: dict, SFTTrainer, tokenizer) -> None:
    trainer_parameters = inspect.signature(SFTTrainer).parameters
    if "processing_class" in trainer_parameters:
        trainer_kwargs["processing_class"] = tokenizer
    elif "tokenizer" in trainer_parameters:
        trainer_kwargs["tokenizer"] = tokenizer


def _render_dataset(dataset, tokenizer):
    columns = dataset["train"].column_names

    def render(batch: dict) -> dict:
        return {
            "text": [
                tokenizer.apply_chat_template(messages, tokenize=False, add_generation_prompt=False)
                for messages in batch["messages"]
            ]
        }

    return dataset.map(render, batched=True, remove_columns=columns)


def _target_modules(value: str):
    value = str(value or "").strip()
    if not value or value == "all-linear":
        value = DEFAULT_TARGET_MODULES
    return [item.strip() for item in value.split(",") if item.strip()]


def _read_jsonl(path: Path) -> list[dict]:
    if not path.is_file():
        raise SystemExit(f"Missing dataset file: {path}")
    rows = []
    for line_number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError as exc:
            raise SystemExit(f"{path}:{line_number}: invalid JSON: {exc}") from exc
    if not rows:
        raise SystemExit(f"Dataset file is empty: {path}")
    return rows


def _validate_dataset(train_rows: list[dict], validation_rows: list[dict]) -> None:
    train_targets = {_assistant_text(row).casefold() for row in train_rows}
    validation_targets = {_assistant_text(row).casefold() for row in validation_rows}
    overlap = train_targets & validation_targets
    if overlap:
        raise SystemExit(f"Train/validation assistant target leakage detected: {len(overlap)} duplicate target(s).")
    for name, rows in [("train", train_rows), ("validation", validation_rows)]:
        for index, row in enumerate(rows, start=1):
            messages = row.get("messages")
            if not isinstance(messages, list) or len(messages) < 3:
                raise SystemExit(f"{name} row {index}: messages must contain system, user, assistant.")
            roles = [message.get("role") for message in messages]
            if roles[0] != "system" or "user" not in roles or roles[-1] != "assistant":
                raise SystemExit(f"{name} row {index}: unexpected message roles: {roles}")
            target = _assistant_text(row)
            if not target:
                raise SystemExit(f"{name} row {index}: assistant target is too short.")
            if any(token in target.lower() for token in ["as an ai", "language model", "system prompt"]):
                raise SystemExit(f"{name} row {index}: target contains assistant/system phrasing.")


def _assistant_text(row: dict) -> str:
    for message in reversed(row.get("messages") or []):
        if message.get("role") == "assistant":
            return str(message.get("content") or "").strip()
    return ""


def _profile_dataset(train_rows: list[dict], validation_rows: list[dict]) -> dict:
    targets = [_assistant_text(row) for row in [*train_rows, *validation_rows]]
    word_counts = [len(target.split()) for target in targets if target.strip()]
    quest_ids = {row.get("quest_id") for row in [*train_rows, *validation_rows] if row.get("quest_id") is not None}
    return {
        "train_count": len(train_rows),
        "validation_count": len(validation_rows),
        "quest_count": len(quest_ids),
        "unique_target_count": len({target.casefold() for target in targets}),
        "median_target_words": statistics.median(word_counts) if word_counts else 0,
        "mean_target_words": round(statistics.mean(word_counts), 2) if word_counts else 0,
        "sample_ids": [row.get("id") for row in random.Random(3407).sample(train_rows, min(5, len(train_rows)))],
    }


def _print_environment(args: argparse.Namespace, profile: dict) -> None:
    print(f"Training model: {args.model}")
    print(f"Output: {args.output}")
    print(f"Dataset: train={profile['train_count']} validation={profile['validation_count']}")
    print(f"Mode: {args.mode}; seq={args.max_seq_length}; rank={args.rank}; grad_accum={args.gradient_accumulation}")
    print(f"Python: {platform.python_version()} on {platform.platform()}")
    try:
        import torch

        print(f"Torch: {torch.__version__}; CUDA available={torch.cuda.is_available()}")
        if torch.cuda.is_available():
            props = torch.cuda.get_device_properties(0)
            print(f"GPU: {props.name}; VRAM={round(props.total_memory / (1024 ** 3), 2)} GiB")
    except Exception as exc:
        print(f"Torch environment probe failed: {type(exc).__name__}: {exc}")
    os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")


if __name__ == "__main__":
    raise SystemExit(main())
