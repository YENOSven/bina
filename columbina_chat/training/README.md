# Columbina Qwen2.5-7B LoRA

## Current Status

The active runtime model is Qwen2.5-7B-Instruct Q4_K_M, served locally via
llama.cpp with a LoRA adapter loaded through `COLUMBINA_LORA_PATH`. The main
adapter lineage is SFT (v8 -> v9 -> v10) followed by a DPO refinement pass;
a second, parallel SFT-only branch (v10 -> v12 -> v13) was started later,
targeting casual-conversation quality specifically rather than continuing
the DPO branch -- see the numbering note under Source Data below.

- **v8**: first Qwen2.5-7B adapter trained on `data/canon/qwen25_v8_sft/`.
  Passed loss/behavioral gates but had a canned-opener mode collapse (see
  `data/canon/qwen25_v9_sft/README.md` for the root cause).
- **v9**: fixed the canned-opener collapse by widening the dataset
  generator's response-variant banks and adding an opening-phrase cap during
  cleaning, plus a new repeated-prompt diversity gate in
  `evaluate_qwen25_adapter.py` so the regression can't ship silently again.
- **v10**: adds 151 hand-authored mischievous/playful single-turn exchanges
  and 15 multi-turn scenes on top of v9 (see
  `data/canon/qwen25_v10_sft/README.md`), targeting a persistent personality
  gap plain SFT on quest dialogue couldn't close by itself.
- **DPO-v10** / **DPO-v11**: continue the v10 adapter with DPO passes over
  `data/contrastive_examples.jsonl` (199 hand-authored preference pairs), via
  `train_qwen25_columbina_dpo.py`. DPO-v10's gate numbers: highest
  `clean_case_rate` (88.2% at full scale) of that branch and the first
  adapter in the series to clear the "moon" diversity flag. DPO-v11 exists
  on disk (exported GGUF present) but is undocumented beyond this note --
  its own gate results were not recorded here at the time it was built.
- **v12** (SFT-only branch, continues v10 directly, not DPO-v10/v11): adds
  160 single-turn + 45 multi-turn directly-authored ordinary-conversation
  examples targeting a reported quest-register-imitation symptom on
  unrelated small talk (`data/canon/qwen25_v12_sft/README.md`). Trained
  2026-07-28: train_loss 2.398, eval_loss 2.327. **Promoted directly to
  `COLUMBINA_MODEL_PROFILE=QWEN25_V12` for manual in-app testing, without
  running it through `evaluate_qwen25_adapter.py` first** -- the user
  confirmed noticeable improvement on the target symptom through actual use.
- **v13** (continues v12): adds 282 single-turn + 42 multi-turn examples
  (grown from an initial 114/30 draft rejected as too marginal a change to
  probably matter) correcting two defects found in v12 through in-app
  testing: a "composed/Shakespearean rather than spoken" register, and
  Columbina fixating on one topic (e.g. re-litigating a name correction for
  several turns) instead of letting a conversation actually move
  (`data/canon/qwen25_v13_sft/README.md`). Also introduces 2x oversampling
  of this round's own content and a targeted filter that drops
  antithesis-pattern rows from the dominant `synthetic_gold_v7` category.
  Trained 2026-07-28: train_loss 2.324, eval_loss 2.292 -- both slightly
  better than v12's despite the data being deliberately less templated/
  harder to predict. **Promoted directly to
  `COLUMBINA_MODEL_PROFILE=QWEN25_V13` for manual in-app testing**, same as
  v12, without running `evaluate_qwen25_adapter.py` first.

Every prior adapter stays exported on disk and wired to its own `.env`
profile purely as a rollback path -- see `COLUMBINA_MODEL_PROFILE` in the
root `.env` to switch. `training/archive/` holds superseded documentation and
tooling (an old Qwen3.5-4B-era evaluation report and dataset builder) kept
for historical reference, not active use.

Do not promote a new adapter on held-out loss alone. Run
`training/evaluate_qwen25_adapter.py` (behavioral cases + the repeated-prompt
diversity gate) across LoRA scales and compare the flagged-case rate against
the currently active adapter before flipping `COLUMBINA_MODEL_PROFILE`.

## Source Data

The current SFT lineage (`data/canon/qwen25_v8_sft/` through `v13_sft/`)
builds on an original exact-dialogue corpus extracted from the Yatta Genshin
quest archive (`https://gi.yatta.moe/en/archive/quest`), quest-level split so
no quest leaks across train/validation. Each generation's `README.md` and
`dataset_profile.json` documents its own composition and the fixes applied
over the previous version -- read the newest one first
(`data/canon/qwen25_v13_sft/README.md`), since it links back through the
lineage.

**Note on numbering:** the SFT dataset lineage (v7/v8/v9/v10/v12/v13) and the
DPO round lineage (`DPO-v10`, `DPO-v11`) use separate counters -- `DPO-v11`
already existed (continuing the v10 SFT adapter) before the v12 SFT round
was built, so that SFT dataset was numbered v12 to avoid a collision even
though it directly follows v10 in the SFT-only sequence. v13 continues v12
normally. There is no `qwen25_v11_sft/`.

**`v13_sft` is built and cleaned (2610 train / 494 validation)**, adding 282
single-turn + 42 (7-9 turn) multi-turn directly-authored examples on top of
v12 (2x-oversampled), plus a targeted drop of 57 antithesis-pattern rows
from `synthetic_gold_v7`. Correcting both an over-composed/"Shakespearean"
register defect and a topic-fixation defect (re-litigating a small
correction for several turns instead of the conversation moving), both
found through in-app testing of the trained v12 adapter (see its README's
"The problem this fixes"). Trained and promoted to active (`QWEN25_V13`) --
see Current Status above.

**`v12_sft` (2305 train / 453 validation)** added 160 single-turn + 45
multi-turn directly-authored ordinary-conversation examples on top of v10,
targeting a reported overfitting-to-quest-register symptom on unrelated
small talk. Trained and promoted to active at the time; superseded by v13
above (rollback target if v13 has issues).

The DPO stage uses a separate, smaller hand-authored preference dataset,
`data/contrastive_examples.jsonl` (199 rows), pairing an in-voice preferred
response against a generic-assistant or out-of-character rejected response
for the same prompt -- a comparative signal plain SFT on isolated examples
can't provide.

Superseded dataset generations (v1-v6, and the original Qwen3.5-era
`qwen_sft`/`qwen35_v2_sft`/`qwen35_v3_sft`) live in `data/canon/archive/`.
`qwen25_v7_sft` is deliberately kept alongside the active generations (not
archived) because its generator script is cited as forensic evidence of the
canned-opener bug's root cause in the v8/v9/v10 READMEs.

## Recommended RTX 4060 Settings

Qwen2.5-7B QLoRA fits comfortably in 8GB VRAM with these settings (the
defaults in `train_qwen35_columbina_lora.py`, despite its filename -- see
below):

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

The DPO refinement stage (`train_qwen25_columbina_dpo.py`) uses a lower
learning rate (5e-6) and gentler defaults appropriate for continuing an
already-trained adapter rather than training from scratch -- see the
script's `--help` for the full set of DPO-specific knobs (`--beta`,
`--base-adapter`, etc.).

## Run From WSL

```bash
cd /mnt/c/Users/alanl/OneDrive/Documents/Columbina/columbina_chat
python3 -m venv .venv-qwen35
source .venv-qwen35/bin/activate
python -m pip install --upgrade pip
python -m pip install -r training/requirements-qwen-lora.txt
```

SFT training (the script is named `train_qwen35_columbina_lora.py` for
historical reasons, but its default `--model` is already
`unsloth/Qwen2.5-7B-Instruct-bnb-4bit`):

```bash
python training/train_qwen35_columbina_lora.py \
  --train data/canon/qwen25_v10_sft/train.jsonl \
  --validation data/canon/qwen25_v10_sft/validation.jsonl \
  --output /mnt/c/Models/columbina-qwen25-7b-lora-vN \
  --mode qlora
```

Dry-run the data checks first:

```bash
python training/train_qwen35_columbina_lora.py \
  --train data/canon/qwen25_v10_sft/train.jsonl \
  --validation data/canon/qwen25_v10_sft/validation.jsonl \
  --output /mnt/c/Models/columbina-qwen25-7b-lora-vN \
  --dry-run
```

DPO refinement, continuing an already-trained SFT adapter:

```bash
python training/train_qwen25_columbina_dpo.py \
  --base-adapter /mnt/c/Models/columbina-qwen25-7b-lora-v10/adapter_hf \
  --contrastive-examples data/contrastive_examples.jsonl \
  --output /mnt/c/Models/columbina-qwen25-7b-dpo-vN \
  --mode qlora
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
