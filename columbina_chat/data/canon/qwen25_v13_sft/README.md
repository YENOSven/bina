# qwen25-columbina-style-v13 (corrects "composed, not spoken" register + topic-fixation defects in v11/v12)

## The problem this fixes

In-app testing of the trained v12 adapter confirmed the original overfitting/imitation
symptom (v12's README) had genuinely improved. It surfaced two different, more subtle
problems instead:

**1. Register: Columbina's casual speech reads as "a little robotic" and replies
"like Shakespeare"** -- composed, aphoristic, quotable, rather than spoken -- even
though her underlying personality (straightforward, blunt, dry) is intact and correct.
Auditing v11/v12's own `casual_conversation_bank.py` content confirms the specific
mechanism, not just the symptom:

- **A single dominant rhetorical shape.** A large fraction of responses use balanced
  antithesis -- "X, not Y" / "X isn't Y, it's Z" -- e.g. "That's not winding down,
  that's just delaying being tired somewhere less comfortable." / "Freezing isn't the
  same as not caring." This is a real trait of hers (character.yaml's blunt, literal
  humor), but treating it as the *default template for nearly every line* instead of
  one flavor among several reads as a writer's tic, not a person talking.
- **Elevated, uniform diction.** Words like "disproportionately," "genuinely,"
  "structural," "ceremonial" appear routinely in what's meant to be small talk about
  coffee and weather.
- **Near-universal grammatical completeness.** Every v11/v12 response is a fully
  formed, polished sentence (often two, with a crafted closing clause). Real
  spoken/texted conversation is full of fragments, one-beat reactions, and trailing
  thoughts -- `character.yaml`'s own `speech_model` section explicitly calls for
  "varied punctuation and pacing" and hesitation, which the actual v11/v12 content
  under-delivers on despite the system prompt asking for it correctly.

**2. Conversation progression: Columbina gets stuck interrogating one topic instead of
letting a conversation move.** A real transcript surfaced this directly -- a user
mistyped her name ("Columbia"), and every subsequent reply kept circling back to
probe the philosophical meaning of names ("What makes you stick with Columbina?",
"Do you have a name you feel truly belongs to you?", "Do you think you'd want one?")
for four turns straight, never letting the exchange move to anything else. That reads
as an interview, not a conversation. It's a different mechanism from the register
problem above -- even perfectly natural-sounding sentences would still read as robotic
if every one of them re-litigates the same narrow topic. And it compounds with the
register problem: the transcript's aphoristic filler ("Real or not, a name is only as
useful as the person behind it") is exactly the antithesis pattern from problem 1,
stalling on the same topic instead of using the sentence to actually go somewhere.

Both are the same underlying class of problem as v11/v12's original fix (SFT trains
on the distribution it's shown, not on the system prompt's aspirations), just applied
to register and conversational structure instead of content diversity.

## What changed

**New content, same "directly authored, standalone pair" discipline as every prior
round, substantially larger this round than the first draft** (an earlier, smaller
version of this dataset was rejected before training on the grounds that ~140 new
rows against a ~2900-row dataset was too marginal a change to probably matter):

- **`human_casual_bank.py`: 282 single-turn pairs** (up from an initial 114) across 14
  categories -- the original 10 (short reactions, daily-update reactions, casual
  agree/disagree, natural clarifying questions, casual venting, Columbina's own stray
  unpolished thoughts, actual texting-register exchanges, casual check-in questions,
  small affirmations, quick mundane opinions), each roughly doubled, plus 4 new
  categories: excitement/good-news reactions, tired/burnt-out complaints, quick
  logistics ("free tonight?"), and **`HC_MOVING_ON`** -- pairs modeling the direct fix
  for the topic-fixation flaw: a small correction gets one beat of acknowledgment, then
  either a plain reaction with no question at all, or an explicit pivot ("Anyway --
  how'd the rest of your day go."), never another probing question circling the same
  narrow thing.
- **`human_casual_multiturn.py`: 42 scenes** (up from an initial 30), averaging 6.8
  turns each, adding three new registers specifically: **name-correction-then-moves-on**
  (4 scenes, including a near-direct rewrite of the reported transcript's exact
  scenario -- "Hello, Columbia." corrected once, then the conversation moves to the
  user's actual day, never touching names again), **Columbina volunteers her own
  reactions/opinions instead of only returning a question** (3 scenes -- a conversation
  that's entirely the user talking and Columbina only ever asking reads like an
  interview), and **topic progression** (5 scenes where the conversation genuinely
  drifts through two or three subjects in one exchange -- weather to weekend plans to
  a personal admission, wifi complaints to room-cleaning, a game to childhood nostalgia
  to a plan -- instead of staying fixed on the opening topic turn after turn).

**Oversampling (new mechanism this round):** all `authored_human_casual_v13`/
`authored_human_casual_multiturn_v13` train rows are duplicated once
(`--human-casual-oversample-factor 2`, same technique the pipeline already uses for
`false_premise`/`identity` content), so this round's content carries roughly double
its raw row-count share of gradient updates. This required a real fix to the shared
cleaning pipeline: the near-duplicate-scenario collapse step (keyed on prompt text)
was silently eating most of the intentional duplicates *before* they ever reached the
exact-duplicate-target cap that's supposed to allow 2 copies through, because -- unlike
`false_premise`/`identity` candidates, which get organic prompt variation from
`WRAPPERS`-cloning within their own candidate pool -- these duplicates are genuinely
identical in prompt to their original by design. `clean_v12_to_v13.py` now exempts
rows whose id contains `-hcos` (the human-casual oversample marker) from that specific
collapse step; the `false_premise`/`identity` `-os` mechanism is deliberately left
untouched since it already achieves its intended multiplication through the existing
route. Measured effect: retention of the intentional duplicates went from 45% (before
the fix) to a blended ~68% (after).

**Antithesis-pattern downweighting (new mechanism this round, the more surgical
counterpart to just adding volume):** `build_columbina_v13_dataset.py` now actively
drops rows from `synthetic_gold_v7` (the dominant, machine-generated, never-individually-
reviewed category) whose target matches the "X, not Y" / "X isn't Y, it's Z" pattern
via regex, rather than only diluting around it with new content -- the "next lever"
v12's README identified if register-correction-by-volume-alone proved insufficient.
Measured directly: matches ~8.5% of `synthetic_gold_v7`'s casual/general targets, a
similar rate to several other categories (not uniquely concentrated there), but
`synthetic_gold_v7` is the only large pool that's safe to algorithmically prune --
`reviewed_gold_example`, `exact_yatta_style_dialogue`, and the hand-authored banks are
human-curated or canonical and were deliberately left untouched. 57 rows dropped this
round.

**Generator (`build_columbina_v13_dataset.py`, forked from v12's):** built with
`--base-train qwen25_v12_sft/train.jsonl --base-validation qwen25_v12_sft/validation.jsonl
--target-train-lines 2320`. `human_casual`/`human_casual_mt` are kept out of
`GENERAL_FAMS` and added directly, unconditionally, after `fill()` runs -- identical
treatment to v10's `mischief` bank and v12's `casual_new` bank. v12's own
`authored_casual_v12`/`authored_casual_multiturn_v12` content is **not** re-imported;
it already flows forward via `--base-train` as part of `base_other`.

## Numbers

- Pre-generated draft: 3342 train / 494 validation.
- After cleaning: **2610 train / 494 validation**.
- Zero cross-split target or prompt leakage. Opening-phrase cap held: max 3 (train) /
  max 2-3 (validation), same standard since v9.
- `authored_human_casual_v13` instances in final train+val: 371 (from 282 unique
  candidates, oversampled). `authored_human_casual_multiturn_v13`: 61 (from 42 unique).
- 57 `synthetic_gold_v7` rows dropped for matching the antithesis pattern.

**Composition shift, train+validation combined (v12 -> v13):**

| | v12 (2758 rows) | v13 (3104 rows) |
|---|---|---|
| `synthetic_gold_v7` (template x shell) | 47.2% | 39.9% |
| Hand-authored + human-reviewed share | 38.8% | **47.7%** |
| Multi-turn rows | 3.7% (101 rows) | 5.1% (159 rows) |
| New this-round content's own share | -- | 13.9% (432 rows: 371 single-turn + 61 multi-turn) |

For comparison, the first (rejected-as-too-marginal) draft of this round only moved
hand-authored share from 38.8% to 41.6% and multi-turn from 3.7% to 4.4% -- roughly a
third of this version's actual shift. `synthetic_gold_v7`'s share drop (47.2% -> 39.9%)
is now a real, measured reduction (antithesis-pattern removal plus dilution), not
dilution alone.

## What this does not fix

Same hyperparameters as v9-v12 (rank 8, epochs 1.5, lr 4e-5, grad-accum 16, patience
3) -- data-composition change only.

`synthetic_gold_v7` is still the largest single category (39.9%) even after this
round's antithesis-pattern trim -- that trim only removed the rows matching one
specific, narrow regex pattern, not a general register rewrite of the category. If the
Shakespearean-register or topic-fixation symptoms persist after training on v13, the
regex itself is worth revisiting (it's deliberately conservative -- calibrated against
real data to avoid false-positive drops of legitimate content, which means it's also
missing softer instances of the same pattern that a human reader would still flag).

No automated gate in this project currently checks for "does this sound composed vs.
spoken" or "does this conversation actually progress vs. fixate" -- same caveat as
v12's README. Manual listening/reading of generations, specifically including a
multi-turn exchange where something minor gets corrected partway through, remains the
actual test.
