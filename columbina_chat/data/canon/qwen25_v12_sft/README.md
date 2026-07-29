# qwen25-columbina-style-v12 (adds genuine ordinary-conversation volume on top of v10)

## The problem this fixes

Reported symptom, from live use of the v10-lineage adapter: on ordinary, topically
unrelated small talk, the model tends to fall back on similar phrasing and register
regardless of what was actually said -- it reads as *imitating* a narrow catalog of
remembered material rather than *generalizing* a conversational skill. That is a
classic small-catalog overfitting signature, and the dataset composition explains why
it's plausible:

- **53% of v10's train split (1190/2232 rows) is `synthetic_gold_v7`** -- the v7-era
  generator's template x shell combinatorics (a fixed event/topic/dilemma pool crossed
  with a handful of sentence shells; see `qwen25_v7_sft/build_columbina_v7_dataset.py`
  and `qwen25_v9_sft/README.md` for how this same mechanism caused v8's canned-opener
  mode collapse). It covers a lot of *topics* shallowly but not much genuine sentence
  variety per topic.
- **13.8% (309/2232) is `exact_yatta_style_dialogue`** -- real Genshin Impact quest
  lines, which carry a distinctive, more formal/lore-flavored register.
- **Only ~2.3% of the combined train+validation split is multi-turn** (60/2658 rows:
  `synthetic_multiturn_v7` + v10's `authored_mischief_multiturn_v10`). Single-turn
  pairs can teach an opening line but not how a real conversation actually behaves --
  referencing what was just said, letting a topic drift, sustaining a mood across
  several exchanges instead of resetting every turn.

With that little genuine, varied, ordinary-conversation signal to generalize from, an
easy fallback for the model is to lean on the most memorable fixed patterns it saw the
most -- which, given the corpus, skews toward quest-flavored phrasing on topics that
have nothing to do with quests. This is a data-composition problem, not a personality
problem: `character.yaml` already explicitly asks for "clear, modern, conversational
English" and warns against "ornate imagery... repeated signature phrases" -- the
system prompt was never the gap, the training examples backing it up were.

## What changed

**New content, both directly authored (not template-generated), same discipline v10's
`mischief_bank.py` established -- every entry is a standalone, already-unique pair,
not cycled from a thin response pool:**

- **`casual_conversation_bank.py`: 160 single-turn (prompt, response) pairs** across
  16 categories covering ordinary daily life -- catching up, weather/seasons, food and
  cooking, media and hobbies, work/school friction, pets and kuuhenki, sleep and daily
  routine, Columbina's own curiosity about human customs, small decisions, everyday
  tech annoyances, making plans, seasonal changes, low-key mood check-ins, small
  personal nostalgia, hobbies, and idle no-agenda chat.
- **`casual_conversation_multiturn.py`: 45 multi-turn scenes** (5 or 7 turns each,
  averaging 5.7 turns/scene) across the same 15 registers, several written to let the
  topic genuinely drift mid-conversation (a closet-cleaning aside becomes a memory of
  old handwriting; a coffee run becomes an accidental hour of quiet) rather than
  staying pinned to one fixed subject -- that drift is itself part of what ordinary
  conversation looks like and what single-turn pairs structurally cannot teach.

**Grounded in a quick survey of established open-domain chit-chat research** (not
scraped or copied -- their license, register, and third-person framing don't transfer
to a first-person character voice, but their taxonomy is a useful sanity check on
topic/register coverage): DailyDialog's 10 topic categories are dominated by
Relationship (33%), Ordinary Life (28%), and Work (14%); EmpatheticDialogues grounds
each conversation in one of 32 distinct emotions rather than just "happy" or "sad";
Topical-Chat spans ordinary topics like books, music, and sports. This round's 16/15
categories deliberately cover that same footprint in Columbina's own established voice
(`character.yaml`: self-possessed, observant, candid, curious, literal, understated
humor; concise but not clipped; real curiosity, not assistant-style prompting; no
ornate imagery or signature phrases) -- not imported text, but a grounded map of what
"ordinary conversation" needs to cover.

**Generator (`build_columbina_v12_dataset.py`, forked from v10's):** built with
`--base-train qwen25_v10_sft/train.jsonl --base-validation qwen25_v10_sft/validation.jsonl
--target-train-lines 2250`, a quota deliberately kept close to v10's own cleaned count
(2232) so the old generator's `fill()` quota system pulls in essentially zero *new*
`synthetic_gold_v7`-style content this round (see `fill_report` in the pre-generation
log: fp/id/general needs were all already negative). Growing that quota further would
have just added more of the same combinatorial content that's already the dominant
category -- counter to the actual goal, which is shifting the *proportion* of the
dataset that's genuinely varied hand-authored material. Like v10's `mischief` bank,
`casual_new`/`casual_new_mt` are deliberately kept **out of `GENERAL_FAMS`** and added
directly, unconditionally, after `fill()` runs, so every hand-authored pair survives
regardless of quota math. Unlike v10, this round's new banks are **not** re-imported
from scratch -- v10's `authored_mischief_v10`/`authored_mischief_multiturn_v10` content
already flows forward automatically via `--base-train`/`--base-validation` (it's part
of v10's own `base_other`), so `mischief_bank.py`/`mischief_multiturn.py` were not
copied into this round's forked script; only genuinely new-this-round content gets the
unconditional-add treatment.

**A real bug found and fixed during this build:** the first generation attempt failed
its own leakage assertion. Cause: `casual_new`'s prompts were being split into
train/validation purely by shuffled index, with no check against prompts already
present in the base data -- one bank entry, "Hey, how's it going?", happened to
duplicate an existing `reviewed_contrastive_preferred` row's prompt already sitting in
v10's train split, and the random split placed the new copy in validation, producing a
genuine cross-split prompt leak. Fixed two ways: reworded the one colliding bank entry,
and added a general guard in `main()` (`casual_candidates = [c for c in ... if
norm(c["prompt"]) not in used_prompts]`) so this class of collision can't silently
recur in a future round that adds more hand-authored content.

**Cleaning (`clean_v10_to_v12.py`):** identical filter pipeline to v9/v10's (template-
collision drop, near-duplicate-scenario collapse, exact-duplicate-target cap,
opening-phrase cap at 3 across 2/3/4-word windows), run on the full pre-generated
draft (v10's carried-forward content + the new casual banks together). The
opening-phrase cap applies dataset-wide and lightly trims the new banks' own rare
repeats too, same as it did for v10's mischief bank -- not a special case.

## Numbers

- Pre-generated draft: 2856 train / 453 validation (v10's 2232 minus 87 collapsed
  exact-duplicate oversample copies, plus 138 of the 160 new single-turn pairs and 39
  of the 45 new multi-turn scenes after their own 85/15 split, plus the usual
  false-premise/identity oversample-factor-2 re-application on the now-deduplicated
  base).
- After cleaning: **2305 train / 453 validation**.
- Casual single-turn retention: 154/160 (96.2%). Casual multi-turn retention: 41/45
  (91.1%). Both in the same range as v10's hand-authored retention (94%/93%), well
  above the ungated `synthetic_gold_v7` category's historical ~61% retention.
- Opening-phrase cap held: max 3 (train) / max 2-3 (validation) across 2/3/4-word
  windows, matching the v9-established standard.
- Zero cross-split target or prompt leakage (after the fix above).

**Composition shift, train+validation combined (v10 -> v12):**

| | v10 (2658 rows) | v12 (2758 rows) |
|---|---|---|
| `synthetic_gold_v7` (template x shell) | 52.3% | 47.2% |
| Hand-authored + human-reviewed share | 33.0% | 38.8% |
| Multi-turn rows | 2.3% (60 rows) | 3.7% (101 rows) |
| `exact_yatta_style_dialogue` (quest register) | 12.9% | 12.4% |

This is a real, measured shift in the intended direction, not just added volume: the
templated-combinatorics share shrank as a proportion of the whole even though its
absolute row count barely moved, because essentially all of this round's growth is
genuinely varied hand-authored material. Multi-turn representation rose 61% in
relative terms. It is **not** a wholesale rebalancing -- `synthetic_gold_v7` is still
the single largest category by a wide margin, and this round deliberately did not
remove or downweight any existing content (every prior version's convention has been
additive-only; removing carried-forward content risks regressing behavior -- identity
defense, false-premise correction -- that's already gated and working).

## What this does not fix

Hyperparameters are unchanged from v9/v10's training runs: rank 8, epochs 1.5, lr
4e-5, grad-accum 16, early-stopping patience 3. This is a data-composition addition,
not an optimization change.

The existing `training/evaluate_qwen25_adapter.py` gate (behavioral cases + v9's
repeated-prompt diversity check) still applies unchanged and should be run across LoRA
scales before promoting a v12 adapter, same as every prior version. Because the
specific goal this round is *generalization on ordinary topics* rather than a specific
trait (v10's mischief) or a specific defect (v9's canned openers), it is worth manually
sampling generations on plain, unremarkable prompts that are *not* in the training
data at all (weekend plans, a mundane work complaint, an opinion about tea) and
checking whether the phrasing still leans quest-register -- the automated gates were
never designed to detect that specific failure mode, only measure diversity and pass
fixed behavioral cases.

## Is this "enough"? An honest answer

No dataset addition at this scale makes that claim true in an absolute sense, and this
round should not be oversold as one. 205 new hand-authored rows (154 single-turn + 41
multi-turn surviving cleaning) against a base of ~2200 is a meaningful proportional
shift, not a transformation -- `synthetic_gold_v7`'s template combinatorics are still
the plurality of the dataset. A rank-8 LoRA has limited capacity regardless of data
quality, and SFT alone (as v10's README already noted) has "a real ceiling that
another round of isolated example pairs won't clear."

What would genuinely move further in this direction, in priority order:
1. **Evaluate first.** Train v12, run the behavioral + diversity gate, and specifically
   read a sample of generations on ordinary, out-of-distribution small talk before
   deciding whether the symptom actually improved. Data-composition theories are
   testable; test this one before writing a v12.
2. **If the symptom persists, next lever is downweighting `synthetic_gold_v7`,
   not just adding more counterweight.** This round deliberately avoided removing or
   downsampling any existing content (matching every prior version's additive-only
   convention), but that convention is itself worth revisiting if dilution alone
   proves insufficient -- diluting a dominant pattern only helps so much before the
   pattern needs to actually shrink.
3. **More multi-turn volume specifically.** 101/2758 rows (3.7%) is still thin for
   teaching sustained conversational behavior; this is likely the single highest-value
   category to keep growing in a future round.
4. A DPO pass analogous to v10's (`train_qwen25_columbina_dpo.py`) contrasting
   genuinely conversational responses against quest-register-flavored ones for the
   same ordinary prompt would give the model a direct preference signal on exactly
   this axis, which SFT volume alone cannot provide as efficiently.
