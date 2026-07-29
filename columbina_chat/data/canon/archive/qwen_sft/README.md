# Columbina Canon Qwen SFT Dataset

This dataset is derived only from exact Yatta quest dialogue. It contains 802 training pairs and 68 validation pairs across 41 quests.

Each target is a real Columbina or The Damselette spoken turn. The input is the immediately preceding dialogue context when that context is available and connected in the quest graph.

The split is by quest ID, not random row, which prevents alternate lines from the same quest leaking into both train and validation. Internal monologue, singing-only glyphs, unresolved templates, malformed text, and duplicate targets are excluded.

This corpus teaches observed voice and conversational reactions. It should be mixed with a smaller clean general-conversation retention set before production training so Qwen does not forget ordinary user requests or overfit to quest exposition.
