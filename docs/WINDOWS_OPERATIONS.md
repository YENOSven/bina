# Windows Operations Guide

> This document contains hardware-specific setup, tuning, and troubleshooting notes. For a portable project overview, see the repository README.

## Local voice chat

Local realtime Columbina chat using:

```text
microphone -> Silero VAD -> faster-whisper -> shared context -> one cloud dialogue writer -> GPT-SoVITS -> playback
```

## Daily Run

```powershell
cd C:\Users\alanl\OneDrive\Documents\Columbina
.\Check-Columbina.ps1
.\Run-ColumbinaVoice.ps1
```

`Run-ColumbinaVoice.ps1` starts the local GPT-SoVITS server if needed and shuts it down when you quit. Stop with `Ctrl+C`.
It refuses to start a second voice-chat process if one is already running, because duplicate microphone listeners can corrupt captures and playback.
The default `realtime` profile uses `base.en` Whisper on CUDA, the `quality-cloud` response framework, and one buffered GPT-SoVITS waveform per reply. The local Qwen model remains loaded as an offline fallback; it is not used as a competing draft on normal turns. `parallel-stitch` remains only as a legacy comparison path.

For a clean restart that stops stale voice-chat/TTS processes first:

```powershell
.\Run-ColumbinaVoice.ps1 -Reset
```

`-Reset` does not change the model, voice, or selected profile. It only stops stale voice-chat and GPT-SoVITS processes before launching the same configuration cleanly.

To keep the GPT-SoVITS server alive after voice chat exits:

```powershell
.\Run-ColumbinaVoice.ps1 -KeepServers
```

To manually clean up the local TTS server:

```powershell
.\Stop-ColumbinaServers.ps1
```

To stop both GPT-SoVITS and any stuck voice-chat processes:

```powershell
.\Stop-ColumbinaServers.ps1 -IncludeVoiceChat
```

Voice-chat recordings and generated TTS clips are saved under `columbina_chat\outputs\realtime_voice_chat`. Each launch clears the previous audio session before recording anything new, while the completed current run remains available after shutdown for listening and debugging. Text conversation memory persists separately in `columbina_chat\data\columbina.sqlite3`; audio is never added to that database. Use `--no-keep-session-files` for a run whose audio should be deleted on exit.

To clear broader development outputs and first-party Python test caches:

```powershell
.\Clean-Columbina.ps1
```

Stop voice chat first. The cleanup script refuses to remove live runtime files if `realtime_voice_chat.py` or `Run-ColumbinaVoice.ps1` is still running.

Preview what would be removed without deleting anything:

```powershell
.\Clean-Columbina.ps1 -DryRun
```

## Useful Options

```powershell
.\Run-ColumbinaVoice.ps1 -GptSoVitsMode balanced
.\Run-ColumbinaVoice.ps1 -GptSoVitsMode fast
.\Run-ColumbinaVoice.ps1 -Profile fast
.\Run-ColumbinaVoice.ps1 -Profile quality
.\Run-ColumbinaVoice.ps1 -VolumeGainDb 12
.\Run-ColumbinaVoice.ps1 -InputDevice 9
.\Run-ColumbinaVoice.ps1 -PlaybackEngine wav
.\Run-ColumbinaVoice.ps1 -GptSoVitsSeed 1234
.\Run-ColumbinaVoice.ps1 -ResponseFramework quality-cloud
.\Run-ColumbinaVoice.ps1 -ResponseFramework routed
.\Run-ColumbinaVoice.ps1 -TtsDelivery low-latency
.\Run-ColumbinaVoice.ps1 -MaxNewTokens 64 -MaxResponseChunks 4
.\Run-ColumbinaVoice.ps1 -LookaheadFirstChars 72 -LookaheadNextChars 220 -LookaheadMaxWait 0.20
.\Run-ColumbinaVoice.ps1 -TtsSchedule auto -GptSoVitsStreamingMode 2
.\Run-ColumbinaVoice.ps1 -AudioCrossfadeMs 16 -AudioJitterBufferMs 240
```

The default `realtime` profile uses persistent Windows `waveOut` PCM playback through the system default output. It tracks submitted and completed frames, recreates an invalidated output endpoint and retries the exact waveform once, then falls back to synchronous WAV playback if necessary. It waits for the complete utterance to finish before listening again.

## LLM Acceleration

This project should use the CUDA llama-cpp-python wheel on the RTX 4060. If `.\Check-Columbina.ps1` says the llama backend is not CUDA, reinstall it from the chat venv:

```powershell
cd C:\Users\alanl\OneDrive\Documents\Columbina\columbina_chat
.\.venv\Scripts\python.exe -m pip install --upgrade --force-reinstall --no-cache-dir "llama-cpp-python==0.3.34" --extra-index-url https://abetlen.github.io/llama-cpp-python/whl/cu124 --only-binary=:all:
```

The verified local Qwen3.5 configuration uses full GPU layer offload, Flash Attention, K/Q/V offload, a `4096`-token context, and `256`-token batches. A direct 64-token Qwen3.5 smoke benchmark on this machine loaded in about `2s`, reached first token in about `0.2-0.4s`, and streamed roughly `50-60 tok/s`.

Runtime efficiency safeguards:

- The old summary lorebook/RAG path remains disabled. A separate exact Yatta quest-dialogue index is queried only when the user names a Genshin lore topic; casual turns add no canon excerpts.
- Finished TTS/playback diagnostics are released after each timing report, keeping long sessions flat in RAM.
- Live GPT-SoVITS assembly retains the final PCM needed for saved WAV output without also retaining a duplicate network-response buffer.
- The launcher checks TTS readiness every `250ms` and does not add an unconditional one-second startup pause.
- GPT-SoVITS retains its built-in reference-audio, prompt-semantic, and speaker-conditioning cache; no second conditioning pass is added by the chat client.

## Response Framework

The default framework is now:

```text
Microphone
-> Silero VAD
-> faster-whisper on CUDA
-> optional game-name correction
-> shared context builder
   -> compact realtime card and fuller cloud character anchor
   -> recent conversation
   -> relevant memory
   -> optional exact canon excerpts for named lore turns
-> one Groq cloud dialogue writer (GPT-OSS 120B by default)
   -> optional Gemini/Perplexity web evidence only for explicit current/search requests
   -> Qwen3.5 local fallback only when the cloud request fails
-> minimal text cleanup
-> save final response to SQLite memory
-> GPT-SoVITS v2ProPlus
-> ordered playback
-> wait for playback before listening again
```

The connector detects the key type. With a Groq `gsk_` key, `CLOUD_RESPONDER_MODEL=openai/gpt-oss-120b` is the default quality writer. It receives the character anchor and compact conversation context directly, so a lower-quality local draft cannot leak invented scenes, repeated motifs, or generic assistant language into the final response. If the cloud request is unavailable or exceeds its deadline, the local Qwen path remains a functional fallback.

Every cloud reply is checked before it reaches TTS, not just relied on from the prompt. A reply is regenerated once (lower temperature, an added in-character correction instruction) if it trips `columbina_engine.quality.analyze_response`'s severe-failure detectors -- including `assistant_register_phrases`, which catches capability-disclaimer and content-policy register (`"I don't have access to..."`, `"spreads hate"`, `"I operate independently"`) that a plain "as an AI" keyword list misses. This specifically covers the case where the underlying cloud model's own safety training overrides the character on a refusal-triggering request; the character card also has explicit guidance on declining in Columbina's own voice instead of policy language. If the retry still fails the check, the turn falls back to local Qwen the same way an empty or failed cloud response already does -- the broken line is never spoken. `--show-timings` reports this as `cloud_repair_retries`.

Normal conversation uses a single dialogue writer rather than a reasoner-plus-stitcher chain. That gives the model one coherent voice and removes sequential cloud latency. Exact local time and date requests include the computer's authoritative local clock. Live web evidence is only added to explicit current/search/verification requests.

The local quest index contains exact dialogue extracted from all 1,665 Yatta archive records: 49 matched quests, 2,129 Columbina lines, and 469 direct references by other characters. It uses SQLite FTS5 and contributes at most three short excerpts only when a named lore subject is present. It does not provide greeting examples, response recipes, or phrases to imitate.

`WEB_GROUNDING_PROVIDER=auto` keeps live web lore dormant for normal chat and stable canon questions answered by the local quest index. Gemini and Perplexity are reserved for explicit current, search, verification, or likely post-index update requests.

`--show-timings` reports the local fallback, cloud dialogue, web-evidence, and TTS timings separately.

## Streaming Audio Pipeline

The `realtime` profile (the default) uses `-TtsDelivery quality`, which buffers the entire GPT-SoVITS response and submits it as one ordered PCM waveform. It does not send individual LLM tokens or partial clauses to TTS. This is the proven path: the cloud dialogue request is one blocking, non-streaming call, and the reply is spoken as a single continuous take.

`-TtsDelivery low-latency -TtsSchedule stream` is available as an **experimental, opt-in** path. It streams the Groq/xAI request (SSE) and dispatches each completed sentence to GPT-SoVITS as its own take the moment it finishes, instead of waiting for the whole reply to finish generating and then buffering it into one waveform, and holds any early sub-sentence fragment (the chunker can cut mid-clause before it has punctuation to split on) until it forms a complete sentence rather than sending it to TTS alone. In principle this both shortens the time to first audio and gives sentence-level pauses instead of one continuous breath -- but it has not yet been validated end to end against the real GPT-SoVITS/Groq runtime and previously produced broken audio, so it stays off by default until that's confirmed fixed. `-TtsSchedule auto` groups sentences into fewer, larger takes via `-LookaheadFirstChars`/`-LookaheadNextChars`/`-LookaheadMaxWait` instead of one take per sentence.

Tuning:

- Lower `-VolumeGainDb` toward `5-6` if the voice sounds metallic or strained.
- Keep `-GptSoVitsSpeedFactor` at `1.0` if the voice sounds rushed or unnatural.
- Keep `-GptSoVitsSeed 1234` for stable pacing; use `-1` only to audition random prosody.
- A normal reply stays one voice request. The `320`-character and four-sentence limits only split unusually long requests into ordered takes.
- `audio_expected`, `playback_shortfall`, `playback_cutoffs`, and `playback_sequence_errors` distinguish a truncated WAV from a generation or TTS-boundary issue.
- `playback_frames=completed/submitted` must match. A nonzero `playback_frame_mismatches` value identifies a real native playback loss.
- `playback_recoveries`, `playback_retry_successes`, and `playback_retry_failures` show whether Windows output had to be recreated. `tts_invalid_cache` and `tts_retries` identify a bad cached or generated waveform before it reaches the speakers.
- `AudioCrossfadeMs` applies only when manually testing the optional `sounddevice` backend. `waveout` is the normal Windows backend.
- A take (one voice request) is synthesized up to 3 times total before it is dropped from the reply; a dropped take always prints a `TTS error: ...` line, so a missing snippet of audio should always have a matching console line explaining why. Longer replies (stories, songs) are the case most likely to hit this, since they alone are split into multiple ordered takes even at the default delivery -- if one take's synthesis is persistently bad, only that take goes missing while the rest of the reply still plays.
- `--show-timings` reports `first_tts_dispatch` for the cloud path too, so you can see how much earlier speech starts under `low-latency` versus `quality`.

## Reply Length

The normal launcher now permits up to `144` generated tokens; the cloud writer accepts up to `384` when a longer profile is active. Ordinary conversation remains concise by instruction, while stories, songs, and explicit long-form requests automatically receive up to `320` tokens. You can set a one-run ceiling without changing the project:

```powershell
.\Run-ColumbinaVoice.ps1 -MaxNewTokens 220
```

## Hybrid Routing

The current default is `quality-cloud`. The older local-first router is still available:

```text
mic -> faster-whisper -> local Qwen3.5 -> cleanup -> GPT-SoVITS
```

The voice path preserves the raw Faster-Whisper transcript for `You:`. Optional Genshin ASR repair can be enabled with `GAME_CORRECTIONS=true` or `--game-corrections`. `quality-cloud` is the production route; `routed` and `parallel-stitch` are retained for local/offline testing and regression comparison.

The local character validator has been removed from the realtime path. Responses still pass through minimal cleanup for labels, fabricated turns, punctuation repair, and obvious service tails before TTS, but there is no validator retry gate.

The realtime character core is loaded from `columbina_chat\config\character.yaml`. It now describes stable tendencies observed across canon dialogue: direct practical speech, literal curiosity, independent judgment, sincere uncertainty, and selective reflection. It does not assume the user has arrived somewhere, manufacture a shared setting, or inject greeting scripts and situation-to-reaction recipes.

Quest extraction outputs and the reproducible scanner are under `columbina_chat\data\canon` and `columbina_chat\examples\extract_yatta_columbina_quests.py`.

## Conversation Memory

The voice runtime uses SQLite in WAL mode with an FTS5 index and a bounded in-memory cache. The latest six complete turns stay hot in RAM. The normal prompt still receives only its configured recent history, while FTS5 can add at most two older, relevant excerpts. Recalled text is marked as untrusted continuity and cannot override Columbina's identity or character card.

Memory is enabled by default and reports its lookup time as `memory=` under `--show-timings`. Useful controls:

```text
MEMORY_ENABLED=true
MEMORY_DB_PATH=
MEMORY_RECENT_TURNS=6
MEMORY_RETRIEVAL_LIMIT=2
MEMORY_MAX_CHARS=500
```

Use `--no-memory` for a private, RAM-only launch. `sqlite-vec` is not installed or loaded; FTS5 is the current retrieval engine, and a vector extension should only be added after lexical retrieval proves insufficient.

Explicit long requests such as `tell me a story`, `read me a story`, `sing me a lullaby`, or `continue` after a story get a larger per-turn budget. Regular chat still uses the short realtime budget, so this does not slow normal replies.

Useful env knobs:

- `WHISPER_INITIAL_PROMPT` tunes name recognition. Keep `WHISPER_HOTWORDS` empty unless you disable the initial prompt; using both duplicates decoder bias on `tiny.en`.
- `WHISPER_DECODE_FILTERS=false`, `GAME_CORRECTIONS=false`, and `VOICE_NOISE_FILTER=false` keep the printed user transcript as close to raw Whisper output as possible.
- `CLOUD_REASONER_ENABLED=false` disables the cloud writer and uses the local fallback.
- `CLOUD_RESPONDER_MODEL=openai/gpt-oss-120b` selects the normal Groq dialogue writer. `CLOUD_DIALOGUE_TIMEOUT_SECONDS=3.0` is its fallback deadline.
- `RESPONSE_FRAMEWORK=quality-cloud` is the default. Use `local` for an offline session, `routed` for the older exception router, or `parallel-stitch` only for regression comparison.
- `CLOUD_REASONING_MAX_TOKENS=96` and `CLOUD_RESEARCH_MAX_TOKENS=192` set normal and research brief budgets.
- `CLOUD_RESEARCH_TIMEOUT_SECONDS=5.0` applies only to search-grounded exception turns.
- `WEB_GROUNDING_PROVIDER=auto`, `GEMINI_CHECKER_MODEL=gemini-2.5-flash-lite`, `GEMINI_CHECKER_TIMEOUT_SECONDS=0.8`, `PERPLEXITY_MODEL=sonar`, `PERPLEXITY_SEARCH_LIMIT=3`, and `WEB_LORE_TIMEOUT_SECONDS=3.0` control the optional live web-lore branch. Use `off` to disable it.
- `GROK_API_KEY`/`GROK_API_KEY2` is the xAI pair. `GROQ_RESPONDER_API_KEY` or `GROQ_API_KEY` selects the Groq writer.
- `TTS_DELIVERY=quality` buffers one complete waveform. Set `low-latency` only when deliberately testing progressive playback.
- `QWEN_VOICE_MAX_TOKENS`, `QWEN_VOICE_TEMPERATURE`, and `QWEN_VOICE_TOP_P` affect the offline fallback and legacy comparison routes.
- `LONG_FORM_MAX_NEW_TOKENS`, `LONG_FORM_TTS_MAX_CHARS`, and `LONG_FORM_MAX_RESPONSE_CHUNKS` tune story/song length.
- `LLM_TOP_K`, `LLM_MIN_P`, and `LLM_REPEAT_PENALTY` tune Qwen sampling.
- The launcher keeps `-LlmTemperature 0.50` for the older local routes; the cloud writer has its own sampling configuration.

## Status

- The normal dialogue model is Groq GPT-OSS 120B; local Qwen3.5-4B-Instruct Q4_K_M remains the offline fallback.
- Qwen3.5 LoRA training lives in `columbina_chat\training\train_qwen35_columbina_lora.py`; the current canon SFT set is under `columbina_chat\data\canon\qwen_sft`.
- The current voice is GPT-SoVITS v2ProPlus with Columbina reference conditioning.
- The current voice uses the proven GPT e8 checkpoint with the clean-v3 SoVITS e5 checkpoint. V3 keeps the same v2ProPlus runtime architecture while improving the measured speaker match and synthesis speed.
- Project details live in `columbina_chat\README.md`.
- TTS benchmark notes live in `TTS\GPT_SOVITS_BENCHMARK.md`.
