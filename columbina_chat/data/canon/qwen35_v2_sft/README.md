# Qwen3.5 Columbina v2 SFT Dataset

This is the production-candidate mixed fine-tuning set. It contains 268 training and 40 validation conversations.

The corpus has two explicitly labelled sources:

- `exact_yatta_quest_dialogue`: mechanically cleaned, verbatim Columbina quest turns from the Firecrawl-extracted Yatta quest archive.
- `reviewed_project_authored_retention`: a small hand-reviewed conversational-retention set. These are not presented as canon quotations. Their job is to preserve natural everyday dialogue, uncertainty, and boundaries that quest-only SFT would otherwise weaken.

The split preserves the original quest-level holdout and a deterministic retention holdout. Do not replace the retention examples with unreviewed synthetic generations; quality of this small section matters more than its size.
