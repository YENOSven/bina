# qwen25-columbina-style-v9 (fixes canned-opener mode collapse in v8)

## The problem this fixes

Direct testing of the v8 adapter (loading the real GGUF+LoRA and generating through `ColumbinaEngine`, not just reading the training data) showed a real mode-collapse defect: asking "Tell me about the moon tonight." four times in a row, at two different decoding configs, produced an opening starting with "The moon tonight..." in all 8 generations. Retuning sampling parameters (temperature/repeat_penalty/min_p) did not fix it -- the canned opening is baked into the model's learned prior from training data, not a decoding artifact.

Measured directly on `qwen25_v8_sft/train.jsonl` (2991 rows): the two-word opener "Short answer:" alone opened 111 targets (3.7%), with "First, the" (43), "One fix:" (20), "A correction" (15), and "Let's keep" (33) close behind. 1614 unique two-word openers existed across 2991 rows.

Traced to source in `qwen25_v7_sft/build_columbina_v7_dataset.py`:
- `TARGET_PREFIXES` (5 strings) is the generic quota-filling fallback inside the generator's `Selector.place()`: whenever a synthetic candidate's target text already hit its reuse cap (2x), instead of dropping the row, the generator glued one of these 5 prefixes onto the target to manufacture a technically-unique row and hit the fixed `--target-train-lines` quota (4000). Per `qwen25_v7_sft/dataset_profile.json`'s `target_reuse_tiers_train`, 822 of 1677 general-bucket train placements (49%) went through this exact fallback.
- `FP_OPENERS_GENDERED` (8 strings) and `FP_OPENERS_THEY` (4 strings) are a separate, independent small-pool bug: used directly for every false-premise/pronoun-correction example, responsible for the "First, the"/"One fix:"/"A correction"/"Let's keep" clusters.

## What changed

**1. Generator fix (`build_columbina_v9_dataset.py`, forked from v7's script -- not patched in place, since that script is v7/v8's provenance record):**
- `TARGET_PREFIXES` widened from 5 to 26 entries.
- `FP_OPENERS_GENDERED` widened from 8 to 18; `FP_OPENERS_THEY` from 4 to 10. The `rel_open`/`norel_open` split is now derived by checking for the `{rel}` placeholder in each string, not by hardcoded index, so the pool can grow freely in the future without silently breaking.
- `CS_RESP` (casual small-talk responses, the thinnest bank relative to its `CS_EVENTS x CS_SHELLS` demand) widened from 3-4 to 6 variants per class.
- Built with `--base-train qwen25_v8_sft/train.jsonl --base-validation qwen25_v8_sft/validation.jsonl --target-train-lines 3000` (v9 builds on cleaned v8, not raw v6). At this quota almost no new synthetic content is needed (v8 already covers the quota), so the pre-cleaning draft is overwhelmingly v8's own carried-forward content -- the generator fix mainly future-proofs any dataset that gets regenerated from scratch later, while the real fix for *this* round is the cleaning pass below.

**2. New cleaning script (`clean_v8_to_v9.py`) -- the v7->v8 cleaning pass was run ad hoc and never checked in; this reimplements it plus one new filter:**
1. Template-collision drop (leaked "Capitalized phrase: Capitalized phrase:" scaffolding).
2. Near-duplicate-scenario collapse (same core prompt after stripping one leading "Word:" opener).
3. Exact-duplicate-target cap at 2 occurrences per split.
4. **New: opening-phrase cap at 3 occurrences per split**, checked across 2/3/4-word windows simultaneously (a single window is insufficient -- a fixed 2-word prefix like "Short answer:" survives a 3-word check because the 3rd token is actually the first word of whatever variable text follows it). Reuses `columbina_engine.quality`'s own `_normalize_response`/`_first_words` rather than re-deriving tokenization.

## Before / after

| | v8 (2991 train) | v9 (1951 train) |
|---|---|---|
| Max single two-word-opener share | 3.84% ("Short answer:", 111 rows) | 0.15% (3 rows, the enforced cap) |
| Unique two-word openers | 1614 / 2991 (54%) | 1562 / 1951 (80%) |

Train count dropped from 2991 to 1951 (35% smaller) -- this is the expected cost of actually removing the repetition rather than padding around it. The reduction was not uniform: human-reviewed/curated content survived at a much higher rate than ungated synthetic content (`exact_yatta_style_dialogue` 89% retained, `reviewed_conversation_retention` 85% retained, vs. `synthetic_gold_v7` 61% retained), which is the intended direction -- the cleaning pass preferentially trims the content that was never reviewed, not the vetted content.

Validation: 444 -> 405 rows. Zero cross-split target or prompt leakage after cleaning (checked against the *raw*, non-opener-stripped prompt -- the near-duplicate-scenario key used for in-split collapsing is deliberately loose and would produce false-positive leakage flags if reused for the cross-split check).

## What this does not fix

This is a data-composition fix, not a training-hyperparameter change -- `training/train_qwen35_columbina_lora.py`'s defaults (rank 8, epochs 1.5, lr 4e-5, early-stopping patience 3) are unchanged for v9's first training attempt, since no evidence pointed at optimization as the problem.

The existing behavioral eval (`training/evaluate_qwen25_adapter.py`) never would have caught this regression (each of its 13 cases runs once per LoRA scale, no repeated-prompt testing). A new `DIVERSITY_CASES` gate (repeating a handful of open-ended prompts multiple times per scale and flagging any shared opening n-gram) was added alongside this dataset fix so the same regression class is caught automatically before any future adapter is promoted, not just fixed reactively this one time.
