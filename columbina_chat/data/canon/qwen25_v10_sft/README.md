# qwen25-columbina-style-v10 (adds mischievous/playful content on top of v9's fix)

## Why

After promoting v9, live testing showed her personality reading as flatter than intended -- not clearly mischievous or playful, which is a core, explicitly-written trait (`config/character.yaml`: "smirks when amused, plays games competitively, enjoys teasing friends, and can be mischievous enough to earn a scolding"). v9's fix targeted a different problem (canned-opener repetition) and never added content specifically representing this side of her -- the existing dataset's playful-leaning categories (`pl`, `af`) are thin and general-purpose, not focused on mischief/teasing/banter specifically.

## What changed

**New content: `mischief_bank.py`, 151 directly-authored (prompt, response) pairs** across 14 categories: playful teasing, being caught in the act of mischief, competitive games banter, witty comebacks, playful scheming, riddles/wordplay, reactions to being scolded, dares, flirtatious-but-platonic teasing, nickname banter, reactions to being underestimated, kuuhenki antics, food/cooking mischief, and smug victory gloating.

**Plus `mischief_multiturn.py`, 15 multi-turn scenes (3-5 turns each).** Single-turn pairs can teach a mischievous opening line but not how to *sustain* mischief across a back-and-forth -- escalating a tease, doubling down when caught, carrying a bit across several exchanges, which is what roleplay actually is. Each scene is a full alternating user/assistant exchange ending on a user turn, with Columbina's response to that final turn as the training target; the whole exchange (including the intermediate assistant turns) becomes one multi-turn row with response-only loss on every assistant turn, matching the existing `MT_SCENARIOS` convention. Same guaranteed-include handling as the single-turn bank (kept out of `GENERAL_FAMS`'s quota system). 14/15 (93%) survived cleaning.

**Also fed into the live few-shot mechanism, independent of training.** All 151 single-turn pairs were also appended to `data/gold_examples.jsonl` (the corpus `columbina_engine/few_shots.py`'s `FewShotLibrary` draws from at inference time, for both the local and cloud dialogue paths). This took effect immediately, before any retraining -- verified via live generation that a previously-flat response ("I think I did pretty well on that test." -> generic cheerleader praise) improved once playful examples were actually being surfaced. Separately, `FewShotLibrary.select()` had a real selection bug fixed: `detect_category()` only routes to the playful example pool on the literal words "joke/funny/laugh/tease", so ordinary small talk almost never matched it even though playful register is meant to color everyday conversation by default (`character.yaml`'s `emotional_range`). `select()` now forces in one playful example whenever the detected category is the generic "casual" fallback, without disturbing genuinely topic-specific categories (comfort, lore, conflict, etc).

Unlike the v7-era generator's template x shell approach (the root cause of v8's canned-opener clustering -- see `qwen25_v9_sft/README.md`), every entry here is written as a standalone, already-unique pair. There is no small response pool being cycled across many prompts. This was verified directly, not assumed: a two-word-opener frequency count across all 151 targets before cleaning showed 138/151 (91%) unique openers, max single-opener count 4 -- already close to clean without needing the cleaning pass to fix it.

**Generator integration (`build_columbina_v10_dataset.py`, forked from v9's):** the mischief bank is deliberately kept **out of `GENERAL_FAMS`** and its quota-based `fill()` selection. `fill()` only pulls as many candidates as the remaining quota needs, which is a small number once a large base dataset like v9's 1951 rows already covers most of `--target-train-lines` -- that would have silently included only a random handful of the new content instead of all of it. Instead, `main()` adds every `fams["mischief"]` candidate directly and unconditionally, split 85/15 into train/validation by shuffled index (not by category, so no sub-category is entirely absent from either split).

**Cleaning (`clean_v9_to_v10.py`):** identical filter pipeline to v9's (template-collision drop, near-duplicate-scenario collapse, exact-duplicate-target cap, opening-phrase cap at 3 across 2/3/4-word windows), run on the full pre-generated draft (v9's carried-forward content + the new mischief bank together). The opening-phrase cap applies dataset-wide and lightly trimmed the new bank's own rare repeats too (e.g. more than 3 "May have." openers) -- by design, not a special case for this content.

## Numbers

- Pre-generated draft: 3164 train / 427 validation (v9's 1951 + 419 fresh general-family rows the larger quota now had room for + all 151 single-turn mischief pairs + all 15 multi-turn scenes).
- After cleaning: **2232 train / 426 validation**.
- Single-turn mischief retention: 123+19 = 142/151 (94%). Multi-turn retention: 12+2 = 14/15 (93%). Both markedly higher than the old ungated `synthetic_gold_v7` category's ~61% retention in the v8->v9 cleaning pass.
- Opening-phrase cap held: max single opener count 3 (train) / 2 (validation) across 2/3/4-word windows, same standard v9 established.
- Zero cross-split target/prompt leakage.

## What this does not change

Hyperparameters are unchanged from v9's (and v8's) training run: rank 8, epochs 1.5, lr 4e-5, grad-accum 16, early-stopping patience 3. This is a data-composition addition, not an optimization change.

The existing `training/evaluate_qwen25_adapter.py` gate (including v9's diversity check) still applies unchanged. Given the new content is playful/mischievous rather than emotionally neutral, it may be worth a manual read-through of a sample of v10's actual generations for tone (does it read as mischievous, not just verbose) rather than relying on the automated flags alone, which were never designed to detect "does this sound playful."

## Beyond SFT: a real ceiling, and what's next

151 single-turn pairs plus 15 multi-turn scenes is a meaningful addition, not a transformation. A rank-8 LoRA on ~2,200 SFT rows, on top of an instruction-tuned base model with its own strong pull toward hedged, helpful-assistant register, has a real ceiling that another round of isolated example pairs won't clear. Two further steps, both prepared this round:

- **`training/train_qwen25_columbina_dpo.py`**: a DPO (preference-optimization) trainer, built and smoke-tested successfully (continuing from v9's adapter, 2 real training steps, eval reward accuracy 0.7). Trains on `data/contrastive_examples.jsonl` (199 pairs, up from 140 -- 59 new pairs added specifically on the personality axis: bland-assistant vs. genuinely mischievous responses to the same prompt, e.g. "flat_when_playful_called_for", "generic_cheerleader_praise", "invites_mischief"). DPO teaches the model to *prefer* one response quality over another directly, which is a stronger lever for consistent style than SFT alone, and is a genuinely new capability for this project, not just more of the same technique.
- **Local-first serving**: `RESPONSE_FRAMEWORK` switched from `quality-cloud` to `routed` in the root `.env`, so the local Qwen+LoRA now answers roleplay/general chat directly instead of a cloud model doing it with local as fallback. This means local personality quality now matters far more to everyday usage than it did when v8/v9 were built.

None of this is "production-grade" yet by the standard of a real commercial roleplay bot -- that would need an order of magnitude more data (particularly multi-turn), likely a higher LoRA rank to match, and much larger-scale human-judged evaluation than the ~30-sample automated gate this project currently runs. This round is a real, verified step, not the finish line.
