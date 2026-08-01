# Bina

A local-first, real-time conversational character system that connects speech recognition, retrieval-backed dialogue, persistent memory, neural text-to-speech, and a lip-synced 3D avatar.

The project is an end-to-end applied AI prototype: it combines a testable Python dialogue engine with a Windows voice runtime, an optional cloud quality path, offline model fallback, dataset tooling, evaluation suites, and GPT-SoVITS voice synthesis.

> [!NOTE]
> Bina is an independent, non-commercial fan project inspired by *Genshin Impact*. It is not affiliated with or endorsed by HoYoverse. Character names, voice recordings, and visual assets remain the property of their respective owners. See [Licensing and assets](#licensing-and-assets).

## What it demonstrates

- Real-time audio orchestration with voice activity detection, GPU speech recognition, TTS, and ordered playback
- A hybrid inference strategy with a local GGUF model and an optional cloud dialogue provider
- SQLite-backed conversational memory with bounded context and FTS5 retrieval
- Retrieval of exact source dialogue for lore-sensitive prompts
- Response quality gates, retry/fallback behavior, and regression tests
- Reproducible SFT/DPO dataset preparation, training, and adapter evaluation
- Browser-based VRM rendering with audio-driven lip sync

## Architecture

```text
Microphone
   │
   ▼
Silero VAD ──► faster-whisper ──► context builder
                                      │
                         ┌────────────┼────────────┐
                         ▼            ▼            ▼
                    character     SQLite/FTS5   canon index
                         └────────────┼────────────┘
                                      ▼
                         cloud writer (optional)
                                      │ failure/offline
                                      ▼
                              local Qwen fallback
                                      │
                                      ▼
                          quality checks + memory
                                      │
                                      ▼
                         GPT-SoVITS ──► playback
                                      │
                                      ▼
                               VRM lip sync
```

See [Architecture](docs/ARCHITECTURE.md) for component boundaries and design decisions.

## Repository layout

```text
columbina_chat/
├── columbina_engine/   # Reusable dialogue, memory, retrieval, and quality modules
├── config/             # Character and generation configuration
├── examples/           # Terminal, voice, evaluation, and maintenance entry points
├── tests/              # Unit and regression test suite
├── training/           # LoRA/DPO training and export utilities
├── evals/              # Evaluation prompts and recorded reports
├── data/               # Curated corpora and reproducible dataset lineage
└── webviewer/          # Browser VRM viewer and avatar bridge
TTS/                    # GPT-SoVITS setup, corpus preparation, and benchmarks
```

## Quick start: text engine

Requirements: Windows or Linux, Python 3.11, and a compatible GGUF instruction model. Voice features have additional Windows, CUDA, microphone, and GPT-SoVITS requirements.

```powershell
git clone https://github.com/YENOSven/bina.git
cd bina
Copy-Item .env.example .env
py -3.11 -m venv columbina_chat/.venv
columbina_chat/.venv/Scripts/Activate.ps1
python -m pip install -e "./columbina_chat[dev]"
```

Set `COLUMBINA_MODEL_PATH` in `.env`, then run:

```powershell
cd columbina_chat
python examples/interactive_terminal.py
```

The package can also be used directly:

```python
from columbina_engine import ColumbinaEngine

engine = ColumbinaEngine(model_path="path/to/model.gguf")
reply = engine.generate("Tell me something you remember.", history=[])
print(reply)
```

## Voice runtime

The complete voice pipeline requires an NVIDIA GPU, a working microphone, local GPT-SoVITS installation, reference audio, and model checkpoints. Configuration is supplied through `.env`; secrets and local model weights are ignored by Git.

```powershell
./Check-Columbina.ps1
./Run-ColumbinaVoice.ps1
```

For installation details, runtime profiles, and troubleshooting, read the [Windows operations guide](docs/WINDOWS_OPERATIONS.md). For voice training and provenance, read the [TTS guide](TTS/fine_tuning/README.md).

## Configuration

Copy `.env.example` to `.env` and edit only the settings you need. The main configuration surfaces are:

- `columbina_chat/config/character.yaml` — character behavior and boundaries
- `columbina_chat/config/generation.yaml` — model and sampling settings
- `columbina_chat/config/memories.yaml` — editable seed memories
- `.env` — machine paths, optional API credentials, and runtime overrides

Cloud services are optional. Use `RESPONSE_FRAMEWORK=local` for text generation that stays on the local machine.

## Tests

The default suite uses mocked model interfaces and does not load a GGUF model:

```powershell
cd columbina_chat
python -m pytest -q
```

The CI workflow runs these tests on Python 3.11 and 3.12. Hardware-dependent voice and GPU checks remain opt-in.

## Engineering notes

- The live pipeline degrades to local generation when a cloud request fails or exceeds its deadline.
- Conversation history and long-term facts are stored separately, allowing either to be reset independently.
- Retrieved dialogue is treated as untrusted context and cannot override the character configuration.
- Generated audio, SQLite state, model weights, virtual environments, and credentials are excluded from commits.
- Training data and evaluation reports are retained with versioned lineage so experiments can be compared rather than overwritten.

## Limitations

- The full voice stack is currently optimized for Windows and NVIDIA CUDA.
- Model and TTS checkpoints are not distributed with the repository.
- Cloud quality depends on third-party API availability when cloud mode is enabled.
- The progressive low-latency TTS path is experimental; buffered synthesis is the stable default.
- Included evaluation reports are experimental results, not claims of general model quality.

## Contributing

Bug reports and focused improvements are welcome. Please read [CONTRIBUTING.md](CONTRIBUTING.md) before opening a pull request.

## Licensing and assets

Original source code is available under the [MIT License](LICENSE). The license does **not** grant rights to third-party character IP, voice recordings, model weights, datasets, or the VRM avatar. Those materials are included only for research/prototyping context and must be reviewed or replaced before redistribution or commercial use. Details are in [THIRD_PARTY_ASSETS.md](THIRD_PARTY_ASSETS.md).
