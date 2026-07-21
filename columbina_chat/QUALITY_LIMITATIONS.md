# Quality Upgrade Limitations

- The response planner is deterministic and validated locally. It does not call a separate planning model yet.
- Quality mode samples three candidates from the same local model call path and scores them with deterministic checks. There is no external judge model.
- Lore verification uses retrieved reviewed lore and lexical claim matching. It reduces unsupported certainty but is not a complete fact-checker.
- Scene tracking stores only explicit state supplied through the current state model; there is no automatic long-term scene database yet.
- Relationship changes are explicit and inspectable, but persistent relationship editing beyond local state/config remains intentionally conservative.
- Feedback export is review-gated and deduplicated, but private-information removal is best-effort pattern redaction, not a full privacy classifier.
- The expanded evaluation script requires the local GGUF model to generate fresh reports.
