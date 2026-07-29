# Architecture After Repair

- Existing llama.cpp inference path is preserved.
- `ConversationState` and validated `ResponsePlan` drive prompt construction, budgets, examples, quality checks, and debug metadata.
- Context is embedded as structured untrusted sections in the system message, not fake conversation turns.
- Reviewed JSONL few-shots are dynamically selected, two to four per generation.
- Lore retrieval requires meaningful query relevance and reviewed entries.
- SQLite persistence stores sessions, messages, attempts, summaries, long-term memories, relationship state, scene state, feedback, and migrations.
- Fast mode produces one draft and at most one targeted retry; Quality mode scores three candidates.
- Catastrophic fallback is mode-generic and no longer keyed to ordinary user phrases.
