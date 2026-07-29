# Personal Release Checklist

- PASS: automated tests pass.
- PASS: canned ordinary phrase repairs removed.
- PASS: casual lore retrieval returns zero for tested casual prompts.
- PASS: structured prompt sections replaced fake context turns.
- PASS: SQLite memory persistence exists and is tested.
- PASS: output role-marker stopping is tested.
- PASS: release packaging excludes private/runtime files by rule.
- WARNING: full GGUF evaluation was not run.
- WARNING: tokenizer budgeting still uses the project fallback estimate unless model tokenizer access is added to prompt building.
- WARNING: rolling summary generation and rollback schema exists, but automatic summary generation is not fully implemented.
- WARNING: scene state schema exists, but contradiction checking is still lightweight.
- PASS: packaged release ZIP inspected; no forbidden private/runtime files found.
