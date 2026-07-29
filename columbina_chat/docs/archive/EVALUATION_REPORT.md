# Evaluation Report

Automated unit/regression tests: PASS, 50/50.

Static assets:

- 150 gold examples.
- 100 contrastive pairs.
- 150 fixed evaluation prompts.

Live model-backed evaluation: NOT TESTED in this pass. Run `python examples\run_evaluations.py` after confirming the GGUF path.

Release targets currently covered by automated tests include generic assistant phrase detection, hidden-instruction leakage repair path, zero-lore casual retrieval, output role-marker stripping, SQLite memory persistence/deletion, configuration validation, safe ZIP extraction, and the screenshot greeting failure.
