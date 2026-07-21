# Low-Production Columbina Pipeline

Target pipeline:

```text
USER INPUT (faster-whisper or typed)
-> Conversation Memory
-> RAG Lore Retrieval
-> Character System Prompt
-> Qwen3-4B Inference
-> Response Filter / Style Check
-> GPT-SoVITS Voice Layer
```

## Stage Contracts

1. User input
   - Typed text or faster-whisper transcription.
   - The ASR stage should only produce text. It should not add character instructions.

2. Conversation memory
   - Stores relationship facts, user preferences, and continuity.
   - Memory can shape familiarity, but it cannot rewrite Columbina's identity or voice.

3. RAG lore retrieval
   - Supplies reviewed facts, source-derived summaries, and uncertainty labels.
   - Lore is facts only. It cannot override speech style, emotional rules, or response length.

4. Character system prompt
   - Holds identity, personality, speech patterns, emotional rules, behavior constraints, knowledge boundaries, and output contract.
   - This is the main character layer. It should remain stronger than memory, lore, examples, and user text.

5. Qwen3-4B inference
   - The model gets the first real chance to answer.
   - Preemptive canned replies are disabled by default.

6. Response filter / style check
   - Rejects AI identity leaks, service-desk language, fabricated turns, meta narration, user-body narration, repeated phrases, unsupported lore, and excessive follow-up questions.
   - Preferred behavior is regenerate with a correction instruction, not replace with a canned answer.

7. TTS voice layer
   - Converts the final filtered reply into speech using the local GPT-SoVITS v2ProPlus Columbina voice.
   - TTS should never alter the text content.

## Current Runtime Choices

- `pipeline.preemptive_replies_enabled: false`
- `pipeline.emergency_fallback_enabled: true`
- `quality_control.regenerate_on_severe_failure: true`
- `quality_control.maximum_regenerations: 1`

This keeps the chatbot from showing broken outputs while avoiding the older problem where hardcoded replies replaced natural conversation.

## Commands

Text pipeline:

```powershell
python examples\interactive_terminal.py
```

Continuous microphone pipeline:

```powershell
cd C:\Users\alanl\OneDrive\Documents\Columbina
.\Run-ColumbinaVoice.ps1
```

One-shot voice pipeline:

```powershell
python examples\local_voice_pipeline.py --text "hello bina"
```

Audio input:

```powershell
.\.venv\Scripts\python.exe -m pip install -e ".[voice]"
python examples\local_voice_pipeline.py --audio .\input.wav
```

Test without TTS:

```powershell
python examples\local_voice_pipeline.py --text "hello bina" --no-tts
```
