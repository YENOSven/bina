# qwen25-columbina-style-v3

This response-only SFT corpus contains mechanically filtered, verbatim Yatta quest dialogue. It also includes a small, manually reviewed set of project-authored open-conversation examples to teach ordinary dialogue without adding synthetic lore. Runtime local retrieval experts own factual grounding.

Train and validation retain the original quest-level separation. Targets are deduplicated across both splits. The short system text avoids teaching the adapter to inject biography into unrelated conversation.
