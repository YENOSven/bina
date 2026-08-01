# Contributing

Thanks for helping improve Bina. Keep changes focused, explain the user-facing impact, and avoid committing credentials, model checkpoints, generated audio, or private conversation data.

## Development setup

```powershell
py -3.11 -m venv columbina_chat/.venv
columbina_chat/.venv/Scripts/Activate.ps1
python -m pip install -e "./columbina_chat[dev]"
cd columbina_chat
python -m pytest -q
```

## Pull requests

1. Add or update tests for behavior changes.
2. Run the complete mock-backed test suite.
3. Document new environment variables in `.env.example`.
4. Keep hardware-specific results out of general claims and record the test environment when benchmarks matter.
5. Confirm that new data and media can legally be redistributed.

Use short, imperative commit subjects such as `Add timeout handling for cloud generation`. Include a body when the motivation or trade-off is not obvious from the diff.
