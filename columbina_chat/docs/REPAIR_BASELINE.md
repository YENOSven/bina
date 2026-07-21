# Repair Baseline

Baseline before this repair pass: existing automated tests passed 44/44. Full GGUF evaluation was not run because it requires loading the local model and generating the full suite.

Observed defects from inspection and screenshot:

- canned phrase-table local repairs existed in `engine.py`;
- fake user/assistant turns were used for lore, memory, and summary context;
- permanent character prompt was oversized;
- lorebook mixed application/security guidance with lore;
- casual greeting accepted generic check-in: `How are you today?`;
- runtime memory was YAML-first and not truly persistent;
- release archive hygiene was incomplete.

```json
{
  "tests": "50 passed via .\\.venv\\Scripts\\python.exe -m pytest",
  "full_model_evaluation": "NOT TESTED - local GGUF generation suite not run in this repair pass",
  "prompt_estimated_tokens_hi": 1528,
  "character_prompt_estimated_tokens": 473,
  "lore_retrieval_after": {
    "Hi": [],
    "I'm bored": [],
    "I found a cat": [],
    "I'm eating noodles": [],
    "Tell me about Columbina's past": [
      "columbina-identity-001"
    ]
  },
  "known_screenshot_failure": "casual greeting ending in How are you today? is now a severe unwanted follow-up question"
}
```
