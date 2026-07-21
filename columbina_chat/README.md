# Columbina Engine

A local voice character engine with a resilient Qwen3.5 4B fallback and a quality-first cloud dialogue writer.

The low-production local flow is:

```text
Microphone
-> Silero VAD
-> faster-whisper on CUDA
-> optional game-name correction
-> Shared context builder
   -> character instruction
   -> recent conversation
   -> relevant memory
   -> SQLite conversation memory
   -> optional exact quest excerpts for named lore only
-> one Groq GPT-OSS 120B dialogue writer
   -> optional Gemini/Perplexity evidence for explicit current/search requests
   -> local Qwen3.5 fallback when cloud is unavailable
-> Minimal response cleanup
-> Save final turn to SQLite memory
-> GPT-SoVITS v2ProPlus
-> Ordered playback
-> Wait for playback before listening again
```

No Ollama, LM Studio, web UI, or automatic model download is used by the chat runtime. The cloud writer is optional and controlled by the root `.env`; the default Groq model is `CLOUD_RESPONDER_MODEL=openai/gpt-oss-120b`. Use `RESPONSE_FRAMEWORK=local` for fully local text generation.

## Setup

```powershell
cd C:\Users\alanl\OneDrive\Documents\Columbina\columbina_chat
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install --upgrade --force-reinstall --no-cache-dir "llama-cpp-python==0.3.34" --extra-index-url https://abetlen.github.io/llama-cpp-python/whl/cu124 --only-binary=:all:
pip install -e ".[dev]"
```

The CUDA 12.4 wheel is the tested GPU backend on this RTX 4060 machine. `.\Check-Columbina.ps1` reports whether llama-cpp is using CUDA.

## Model Path

Default path:

```text
C:\Models\qwen3.5-4b-instruct-Q4_K_M.gguf
```

Override it in the workspace root `.env` if needed:

```text
COLUMBINA_MODEL_PATH=C:\Models\qwen3.5-4b-instruct-Q4_K_M.gguf
```

Optional Qwen3.5 Columbina adapter:

```text
COLUMBINA_LORA_PATH=
COLUMBINA_LORA_SCALE=1.0
```

The reproducible trainer is `training\train_qwen35_columbina_lora.py`. It uses the mixed, source-labelled corpus in `data\canon\qwen35_v3_sft`, saves the best checkpoint by validation loss, and trains only on assistant response tokens through Unsloth's ChatML response-only masker. See `training\README.md` and `training\MODEL_EVALUATION.md` before promoting an adapter.

## Run

Daily realtime voice run, from the workspace root:

```powershell
cd C:\Users\alanl\OneDrive\Documents\Columbina
.\Check-Columbina.ps1
.\Start-ColumbinaTTS.ps1
```

Leave the GPT-SoVITS terminal open. In a second terminal:

```powershell
cd C:\Users\alanl\OneDrive\Documents\Columbina
.\Run-ColumbinaVoice.ps1
```

Voice chat, with microphone input and automatic Columbina voice response:

```powershell
python examples\voice_chat.py
```

Use `Ctrl+C` to stop. Say `goodbye Columbina`, `stop listening`, `quit`, or `exit` to stop by voice.

List microphone devices if Windows picks the wrong input:

```powershell
python examples\voice_chat.py --list-devices
python examples\voice_chat.py --input-device 1
```

Text-only terminal:

```powershell
python examples\interactive_terminal.py
```

Commands:

```text
/clear
/debug
/ooc your technical question
/quit
```

Character diagnostic:

```powershell
python examples\test_character_behavior.py
```

Full local eval set:

```powershell
python examples\run_evaluations.py
```

## Configuration

- Character system prompt: `config/character.yaml`
- Legacy few-shot examples remain available for isolated experiments, but neither normal chat nor realtime voice injects them.
- Editable relationship/preferences memory: `config/memories.yaml`
- Model and generation settings: `config/generation.yaml`
- Exact quest canon: `data/canon/yatta_columbina_dialogue.jsonl` is indexed with FTS5 and queried only for named lore turns.
- Archived reviewed lore: `data/lorebook.jsonl` is kept on disk for future work, but its old summary-RAG path is not injected by the current runtime.
- Evaluation prompts: `evals/evaluation_prompts.jsonl`

Active chat format:

```yaml
model:
  chat_format: auto
```

Default relationship mode:

```yaml
relationship:
  relationship_mode: romantic
```

Supported values are `platonic`, `developing`, and `romantic`. This changes fictional roleplay behavior only; it does not weaken hidden-instruction boundaries or safety controls.

The engine uses the GGUF's embedded chat template by default. For Qwen3.5 this keeps the normal `system` role intact and avoids using the old Mistral instruction wrapper. Runtime cleanup strips hidden Qwen3.5 thinking tags before text reaches TTS.

## Python API

```python
from columbina_engine import ColumbinaEngine

engine = ColumbinaEngine(
    model_path=r"C:\Models\qwen3.5-4b-instruct-Q4_K_M.gguf"
)

response = engine.generate(
    user_input="Did you miss me?",
    history=[],
)

print(response)
```

`generate()` returns a plain string unless `debug=True`.

Optional summary context:

```python
response = engine.generate(
    "What did I tell you earlier?",
    history=history,
    conversation_summary="The user had a terrible day.",
)
```

Per-call generation overrides do not edit YAML:

```python
engine.generate(
    "Answer briefly.",
    generation_overrides={"temperature": 0.6, "max_new_tokens": 120},
)
```

## Prompt And Memory

The runtime keeps personality, memory, and cleanup separated:

- `config/character.yaml` is the single character source for normal chat, realtime Qwen, cloud fallback, and model benchmarks. It describes causes and continuity rather than scripted reactions.
- Its realtime core contains identity, psychology, and speech habits in a compact form. Biography is used only when the conversation actually calls for it.
- `docs/COLUMBINA_CHARACTER_RESEARCH.md` records the canon hierarchy, current findings, and source links behind the card.
- The old summary lorebook/RAG layer is disabled. A separate FTS5 index retrieves up to three exact Yatta quest lines only for named Genshin lore turns.
- Conversation memory is included as continuity, not as personality text. Realtime voice turns persist in SQLite WAL mode and older relevant turns are retrieved with FTS5.
- The realtime path does not call canned greeting, small-talk, relationship, or lore responses.
- The realtime voice path uses no synthetic few-shot dialogue and no local character validator retry gate.
- A small cleanup step still removes obvious labels, fabricated turns, and generic service tails before TTS.

## Tests

Unit tests use mock models and do not load the real chat model:

```powershell
python -m pytest
```

Reference for prebuilt GPU wheels: https://github.com/abetlen/llama-cpp-python

## Voice Pipeline

Continuous microphone chat:

```powershell
.\.venv\Scripts\python.exe examples\voice_chat.py
```

Realtime voice chat:

```powershell
cd C:\Users\alanl\OneDrive\Documents\Columbina
.\Run-ColumbinaVoice.ps1
```

This launcher starts the local GPT-SoVITS API if needed, runs voice chat, then shuts the matching local GPT-SoVITS server down when voice chat exits. Use `-KeepServers` if you want to leave the API running between sessions, or `.\Stop-ColumbinaServers.ps1` to clean it up manually.

Voice audio is saved under `outputs\realtime_voice_chat`. A launch clears the previous audio session first, then retains the current run's microphone WAVs, synthesized WAVs, and response cache after shutdown. Text turns persist separately in `data\columbina.sqlite3` using SQLite WAL mode and FTS5, with the latest turns cached in RAM. `config/memories.yaml` remains a read-only set of curated relationship preferences, not a conversation log. Use `--no-memory` for a RAM-only launch, or `--no-keep-session-files` to delete the current audio when the program exits.

The default `quality-cloud` voice path uses one cloud dialogue request for a normal turn, falls back to local Qwen only on failure, sends one finished utterance to GPT-SoVITS, and plays its validated WAV synchronously through the Windows default output. It waits for playback before listening again by default.

Use `--response-framework routed` or `parallel-stitch` only for legacy comparisons, or `--response-framework local` to disable cloud generation.

The realtime prompt uses the compact core from the canonical character card with no synthetic demonstrations or scenario instructions. Generated text passes through minimal cleanup before TTS, but there is no local character validator or validator retry.

Realtime chat now defaults to `--tts-engine gpt-sovits`. The GPT-SoVITS launcher first looks in `C:\Models\GPT-SoVITS-v2pro-20250604` for the v2ProPlus pretrained pair, then falls back to `C:\Models`. You can override this with `GPT_SOVITS_MODEL_DIR`, `GPT_SOVITS_GPT_WEIGHTS`, and `GPT_SOVITS_SOVITS_WEIGHTS` in the workspace root `.env`.

The current GPT-SoVITS path uses the local fine-tuned Columbina GPT and SoVITS weights from the workspace root `.env`. Realtime chat silently warms GPT-SoVITS once at startup with `GPT_SOVITS_WARMUP_TEXT` and applies `GPT_SOVITS_VOLUME_GAIN_DB` to generated WAV chunks before playback.

The old Piper and Chatterbox experiment resources were removed during cleanup. The supported daily voice path is GPT-SoVITS.

Fastest practical mode:

```powershell
.\Run-ColumbinaVoice.ps1
```

Lower-latency GPT-SoVITS modes:

```powershell
.\Run-ColumbinaVoice.ps1 -GptSoVitsMode balanced
.\Run-ColumbinaVoice.ps1 -GptSoVitsMode fast
```

Use the root launcher's default `balanced` profile first. It keeps the quality voice model and uses GPT-SoVITS mode 1, which benchmarked byte-identical to mode 0 while finishing faster.

Experimental overlap mode starts listening again while previous speech may still be playing. Use headphones for this:

```powershell
.\.venv\Scripts\python.exe examples\realtime_voice_chat.py --listen-during-playback --show-timings
```

Show per-turn latency for recording, Whisper, the local LLM, TTS, and playback:

```powershell
.\.venv\Scripts\python.exe examples\voice_chat.py --show-timings
```

Realtime timing fields:

- `vad_wait`: time spent waiting for you to begin speaking.
- `speech`: captured speech span before the ending silence.
- `end_silence`: trailing silence that ended recording.
- `raw_audio`: total captured audio. If this equals `--max-record-seconds`, the recorder did not see enough ending silence.
- `voice_wait`: time the main loop waited before listening again.
- `tts_queue`: time a chunk waited before synthesis began.
- `tts_wall`: actual TTS wall time for synthesized chunks.
- `tts_gpt_first_byte`: time until GPT-SoVITS first returned audio bytes.
- `playback_queue_wait`: time an audio chunk waited behind earlier playback.
- `settle`: post-playback echo guard. Default is `120` ms; use `--post-playback-settle-ms 0` with headphones or raise it if the mic hears Columbina.

The voice chat defaults use the same simple runtime as text chat: `base.en` Whisper, beam size `1`, shorter silence detection, no few-shot injection, no canned preemptive replies, no multi-candidate regeneration, and faster TTS sampling. For the fastest possible local test, use:

```powershell
.\.venv\Scripts\python.exe examples\voice_chat.py --whisper-model tiny.en --max-new-tokens 100 --silence-ms 700 --end-threshold-ratio 0.40 --tts-top-k 80 --show-timings
```

Use `--show-tts-logs` only when debugging the voice model startup; it is hidden by default to keep the chat readable.

Typed input through the full engine, then TTS:

```powershell
python examples\local_voice_pipeline.py --text "hello bina"
```

Audio file through faster-whisper, then the full engine, then TTS:

```powershell
.\.venv\Scripts\python.exe -m pip install -e ".[voice]"
python examples\local_voice_pipeline.py --audio .\input.wav
```

Use `--no-tts` to test ASR + the local LLM only.

## Latency Notes

The default real-time voice budget is tuned for conversation:

- Cloud dialogue max output: `96` tokens for normal turns; explicit stories and songs keep their larger dynamic budgets.
- Turn-based voice max output: `160` tokens.
- General text max output: `180` tokens.
- Default response framework: `quality-cloud`. It performs one authoritative cloud dialogue pass and retains local Qwen only as a fallback. `routed` and `parallel-stitch` remain available for comparison.
- Research and current-information turns use a separate `5.0s` exception deadline with a `192`-token brief budget. Exact local clock/date questions use the machine clock. Normal roleplay uses the `1.8s`/`96`-token brief budget.
- The local quest index handles stable named lore without network latency. With `WEB_GROUNDING_PROVIDER=auto`, Gemini and Perplexity remain exception paths for explicit current, research, or post-index update requests; unavailable evidence is never replaced with an invented current claim.
- GPT-SoVITS delivery: `quality`; one complete buffered waveform is played per normal reply to preserve prosody and avoid audible joins.
- GPT-SoVITS default mode: `quality`, with `balanced` and `fast` available after playback is verified.
- GPT-SoVITS naturalness preset: `7 dB` gain, speed `1.0`, stable seed `1234`, overlap `8`, min chunk `36`, fragment interval `0.3`.
- Post-playback echo guard: `120` ms by default.

Use a larger `--max-new-tokens` only for biography explanations or long scenes. The recommended path is `--response-framework quality-cloud --tts-delivery quality --gpt-sovits-streaming-mode 1 --gpt-sovits-seed 1234`. `low-latency` delivery is available for experimentation but is not the quality default.

Routed lookahead defaults are `--lookahead-first-chars 72`, `--lookahead-next-chars 220`, and `--lookahead-max-wait 0.20`. Only complete cleaned text can flush; the time limit never forces an unfinished clause into speech. The opening can begin early, while later sentences are held for one consolidated follow-up and force-flushed immediately at generation completion. `--show-timings` reports `first_tts_dispatch`, `tts_takes`, and `tts_requests` separately from Qwen completion and TTS readiness. It also compares expected WAV duration with blocking playback through `audio_expected`, `playback_shortfall`, `playback_cutoffs`, and `playback_sequence_errors`.

Default GPT-SoVITS audio flow:

```text
stitched short reply
-> one GPT-SoVITS request
-> GPT-SoVITS raw PCM response
-> WAV-header stripping/PCM validation
-> ordered Windows playback
```

Rerun local TTS profile/settings tuning after adding cleaner Columbina reference audio:

```powershell
cd ..\TTS
.\venv\Scripts\python.exe .\tune_turbo_settings.py --device cuda --profile-limit 3 --text-limit 3 --apply-best
```

This machine already combines CPU and GPU work where the libraries support it:

- Qwen3.5 GGUF uses llama-cpp GPU offload plus CPU threads.
- Whisper uses CUDA by default.
- GPT-SoVITS uses CUDA through its persistent local API process.
- Running Whisper, Qwen3.5, and TTS on the same GPU can create contention; `--show-timings` is the best way to see which stage is actually slow.

Cloud generation remains optional. In `quality-cloud`, GPT-OSS 120B receives the character anchor, recent conversation, memory, and optional evidence directly, so it produces the final reply in one pass. It uses no local VRAM, and local Qwen takes over only if that pass fails.
