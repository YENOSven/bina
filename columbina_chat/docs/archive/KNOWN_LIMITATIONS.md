# Known Limitations

- The full model-backed evaluation suite was not run during this repair pass.
- Token budgeting still relies on the project estimate in prompt construction; actual tokenizer integration remains a warning item.
- Rolling summaries have persistence schema support but not a complete automatic summarizer.
- Scene persistence exists by schema; scene extraction and contradiction checks are conservative.
- Lore validation is lexical and provenance-aware, not a complete external canon verifier.
- SQLite memory correction APIs exist for update/delete/disable, but automatic natural-language memory extraction is intentionally limited.
