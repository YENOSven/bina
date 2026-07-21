# Training Gate

Do not train on the existing 1.3-million-line synthetic corpus. It is too large, too noisy, and too detached from the quality targets this project now measures.

Future fine-tuning should start only after the no-adapter quality pipeline has a stable baseline and reviewed data exists:

- 300-800 manually approved gold character examples
- 2,000-5,000 carefully reviewed supervised conversations
- 1,000-3,000 chosen-versus-rejected preference pairs
- 100-300 hard negative examples
- a fixed untouched validation and test suite

Recommended sequence:

1. Establish a strong no-adapter baseline.
2. Collect real conversation feedback.
3. Clean and approve supervised examples.
4. Run a small QLoRA supervised fine-tune for style.
5. Compare base, epoch 1, and epoch 2.
6. Collect preference pairs from failures.
7. Apply preference optimization only when the supervised adapter is stable.
8. Keep lore and personal memory external.

Training should focus on natural dialogue, mood matching, character voice, brevity, affection style, conflict handling, formatting, and character-break resistance.

Training should not be the primary store for canon lore, current relationship state, personal memories, user preferences, changing facts, or scene continuity. Those belong in reviewed external state, memory, lore, and retrieval layers.

Manual approval is required before exporting feedback into `data/future_training/`. Raw feedback records are review-queue material only.
