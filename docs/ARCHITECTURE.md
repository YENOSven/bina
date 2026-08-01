# Architecture

## Goals

Bina is designed around three constraints: responsive spoken interaction, graceful degradation when optional services fail, and explicit separation between character behavior, factual grounding, and conversation memory.

## Components

### Dialogue engine

`columbina_chat/columbina_engine` is the reusable Python package. It owns configuration loading, prompt construction, model adapters, response cleanup, memory, retrieval, scoring, and structured errors. Hardware and user-interface concerns stay outside the package.

### Runtime orchestration

`columbina_chat/examples/realtime_voice_chat.py` coordinates microphone capture, transcription, generation, synthesis, playback, and avatar events. Root PowerShell scripts provide the Windows operator interface and process lifecycle management.

### Memory and grounding

Recent conversation is held in a bounded in-memory window. Durable turns and user facts use SQLite; FTS5 retrieves a small number of relevant older records. A separate canon index contributes exact dialogue only when a prompt names a relevant lore subject. Retrieved content is delimited and treated as data, not instruction.

### Generation and fallback

The quality profile sends one coherent request to an optional cloud writer. Empty, invalid, timed-out, or rejected results fall back to the local GGUF model. Local-only mode bypasses cloud calls entirely. Response checks run before speech synthesis so service-like refusals and malformed text are not spoken.

### Voice and avatar

Silero VAD segments microphone input and faster-whisper transcribes it. GPT-SoVITS generates PCM audio from the accepted response. Playback events drive a browser-hosted VRM avatar bridge, keeping lip-sync state aligned with completed audio frames.

## Design decisions

- **Configuration over hard-coded behavior:** personality and generation parameters live in YAML and environment configuration.
- **One writer per turn:** the primary path avoids multi-model prose stitching, which improves voice consistency and latency.
- **Bounded retrieval:** context size is controlled and retrieved records never replace system-level instructions.
- **Explicit failure paths:** optional network dependencies have timeouts and a local fallback.
- **Offline tests:** the default test suite mocks inference, keeping regression checks fast and deterministic.
- **Experiment lineage:** datasets and evaluation artifacts are versioned so model changes remain auditable.

## Known technical debt

The real-time orchestrator is intentionally centralized but has grown large. A future iteration should split device I/O, provider clients, response routing, and playback scheduling into independently testable services. Hardware integration tests also require a dedicated runner and are not part of CI.
