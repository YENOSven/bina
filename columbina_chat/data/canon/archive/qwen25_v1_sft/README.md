# Qwen2.5 Columbina Style v1

This response-only SFT corpus combines mechanically filtered, verbatim Yatta quest dialogue with unique project-authored conversation-retention examples. Named lore-heavy retention examples are excluded because the runtime local retrieval experts own factual grounding.

Train and validation retain the original quest-level separation. Targets are deduplicated across both splits. The short system text avoids teaching the adapter to inject biography into unrelated conversation.
