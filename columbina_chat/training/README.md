# Columbina Qwen3.5 LoRA

## Current Status

The completed v4 adapter reached a held-out validation loss of 1.9981 at step
36, but it failed behavioral evaluation by inventing scenes and overusing lore
motifs. It is retained as an experiment and is not the runtime default. See
MODEL_EVALUATION.md for the production serving decision and the next data
standard.

The runtime targets local Qwen3.5 4B GGUF inference. Fine-tuning produces a
small LoRA checkpoint which is converted to a GGUF adapter for llama.cpp. Do
not configure an adapter until it passes both held-out loss and behavioral
evaluation.

## Source Data

The canon corpus is rebuilt from Yatta quest data:

```text
data/canon/yatta_columbina_quests.json
data/canon/qwen_sft/train.jsonl
data/canon/qwen_sft/validation.jsonl
```

Original exact-dialogue corpus profile:

```text
train: 802
validation: 68
unique targets: 870
quest-level split: yes
median assistant length: 12 words
```

The extractor also stores a Firecrawl capture of `https://gi.yatta.moe/en/archive/quest`, but training targets come from exact quest dialogue, not wiki prose or generated summaries. This keeps the adapter focused on Columbina's actual speech patterns.

Qwen3.5 is packaged as a vision-language model, so TRL currently rejects `assistant_only_loss=True`. The trainer uses Unsloth's `train_on_responses_only` over the rendered Qwen3.5 ChatML template instead, after verifying that the template exposes user and assistant markers.

## Recommended RTX 4060 Settings

Unsloth's Qwen3.5 guide says BF16 LoRA for Qwen3.5 4B needs about 10GB VRAM, and QLoRA is less ideal for this family. Your RTX 4060 has 8GB, so the practical local setting is guarded 4-bit QLoRA:

```text
mode: qlora
sequence length: 512
micro-batch: 1
gradient accumulation: 16
LoRA rank: 8
learning rate: 4e-5
epochs: 1.5
checkpoint/eval every: 25 steps
best checkpoint: validation loss
```

Use BF16 LoRA only on a GPU with enough VRAM:

```bash
python training/train_qwen35_columbina_lora.py \
  --train data/canon/qwen_sft/train.jsonl \
  --validation data/canon/qwen_sft/validation.jsonl \
  --output /mnt/c/Models/columbina-qwen35-4b-lora-bf16 \
  --mode bf16-lora
```

## Run From WSL

```bash
cd /mnt/c/Users/alanl/OneDrive/Documents/Columbina/columbina_chat
python3 -m venv .venv-qwen35
source .venv-qwen35/bin/activate
python -m pip install --upgrade pip
python -m pip install -r training/requirements-qwen-lora.txt
python training/train_qwen35_columbina_lora.py \
  --train data/canon/qwen_sft/train.jsonl \
  --validation data/canon/qwen_sft/validation.jsonl \
  --output /mnt/c/Models/columbina-qwen35-4b-lora \
  --mode qlora
```

Dry-run the data checks first:

```bash
python training/train_qwen35_columbina_lora.py \
  --train data/canon/qwen_sft/train.jsonl \
  --validation data/canon/qwen_sft/validation.jsonl \
  --output /mnt/c/Models/columbina-qwen35-4b-lora \
  --dry-run
```

## Export The Runtime Adapter GGUF

Export the validation-selected checkpoint (its `adapter_hf/` directory) as a standalone GGUF LoRA adapter:

```bash
cd /mnt/c/Users/alanl/OneDrive/Documents/Columbina/columbina_chat
./.venv-qwen35/bin/python training/export_qwen35_checkpoint_to_gguf.py --adapter /mnt/c/Models/columbina-qwen25-7b-lora-vN/adapter_hf --output /mnt/c/Models/columbina-qwen25-7b-vN-lora
```

Despite its filename, this script now shells out to llama.cpp's own
`convert_lora_to_gguf.py` rather than merging through Unsloth. Unsloth's
`save_pretrained_gguf` merge path needs to download the full ~14.2GB
unquantized base model just to re-derive the LoRA delta -- on a slow
connection this stalled indefinitely and once took the WSL VM down with it.
llama.cpp's converter only reads the adapter's own tensors plus the base
model's *config/tokenizer metadata* (a few KB, via `--base-model-id`, default
`Qwen/Qwen2.5-7B-Instruct`) -- no base weights are downloaded at all. Output
is byte-identical in size/format to every adapter this project has produced
before (40,397,568 bytes, 392 tensors at rank 8): a small standalone LoRA
GGUF meant to be loaded via `COLUMBINA_LORA_PATH` alongside the unmodified
base GGUF, not a merged full model.

Do not point `--base-model-id` at the adapter's own recorded base
(`unsloth/Qwen2.5-7B-Instruct-bnb-4bit`) -- its bitsandbytes quantization
config trips `convert_lora_to_gguf.py`'s "Quant method is not yet supported:
bitsandbytes" error. The unquantized official repo has an identical
architecture/vocab and works fine, since only config/tokenizer shape is read.

Do not choose a checkpoint from training loss alone. Use validation loss plus held-out roleplay prompts, casual conversation prompts, and lore prompts. The target is not memorized quest text; it is better prior behavior: direct, curious, literal, restrained, and conversational without assistant framing.
