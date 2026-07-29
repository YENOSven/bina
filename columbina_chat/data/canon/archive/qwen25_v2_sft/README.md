# Qwen2.5 Columbina Style v2

This response-only SFT corpus contains mechanically filtered, verbatim Yatta quest dialogue. Project-authored comfort and conversation examples are excluded by default so the adapter does not learn generic assistant phrasing or synthetic verbal motifs. Runtime local retrieval experts own factual grounding.

Train and validation retain the original quest-level separation. Targets are deduplicated across both splits. The short system text avoids teaching the adapter to inject biography into unrelated conversation.
