# Qwen3.5 Columbina Evaluation

## Serving Decision

The active local runtime uses the complete Qwen3.5-4B-Instruct Q4_K_M base
model. The v4 LoRA adapter is an evaluated experiment, not a production
default. It is deliberately not configured through COLUMBINA_LORA_PATH.

The default quality path combines the local Qwen draft with two independent
Groq Qwen 3.6 27B calls: a private answer brief and a final response stitch.
The cloud stitcher treats the local draft as wording only, never as a source
of facts. This preserves fast local generation while preventing the adapter's
weaknesses from reaching speech.

## Data Provenance

- Canonical dialogue was collected from the Yatta Genshin quest archive:
  https://gi.yatta.moe/en/archive/quest
- Firecrawl scan: 1,665 quests examined, 49 relevant quests, 2,129 Columbina
  dialogue lines, and 469 direct external mentions.
- The v4 mixed corpus contains 185 training and 27 validation conversations:
  112 mechanically cleaned exact quest examples and 100 labelled,
  project-authored conversational-retention examples.

Exact quest dialogue is useful evidence, but isolated game lines are often
context-dependent. It cannot by itself teach an open-ended conversation model
when to avoid a quest topic.

## v4 Experiment

Artifact:
C:\Models\columbina-qwen35-4b-v4-lora\columbina-qwen35-v4-checkpoint36-lora.gguf

Training configuration:

- QLoRA rank 8 on Qwen/Qwen3.5-4B
- RTX 4060, 8 GB VRAM, CUDA and BF16 available
- sequence length 512, micro-batch 1, gradient accumulation 16
- fixed cosine schedule of 36 steps
- response-only ChatML masking

Held-out validation loss improved from 2.0133 at step 24 to 1.9981 at step 36.
The converted GGUF adapter is 32.5 MB.

## Behavioral Gate

The v4 adapter correctly learned some direct anchors:

- Kuutar is Columbina.
- Sandrone is a woman.
- Columbina no longer serves the Fatui.
- The kuuhenki are not possessions.

It failed the broader quality gate:

- inserted Sandrone, the moon, and Nod-Krai into unrelated turns;
- invented scenes, personality details, and shared history;
- became overly lyrical and verbose on ordinary conversation;
- answered some location and song requests with weak or unsupported details.

Validation loss therefore did not justify deployment. A future adapter must
pass the behavioral suite, not merely improve loss, before it is enabled.

## Next Adapter Standard

Do not extend v4 with more raw isolated quest turns. Build a larger
human-reviewed corpus that pairs exact canon facts with ordinary, direct
conversation and explicit uncertainty. Evaluate identity, relationship,
casual, emotional, long-form, and false-premise prompts before promotion.
