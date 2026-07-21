from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request
import wave
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from columbina_engine import ColumbinaEngine, ColumbinaEngineError
from columbina_engine.env import load_project_env


DEFAULT_MODEL_PATH = Path(r"C:\Models\qwen3.5-4b-instruct-Q4_K_M.gguf")
DEFAULT_TTS_ROOT = PROJECT_ROOT.parent / "TTS"
DEFAULT_GPT_SOVITS_URL = "http://127.0.0.1:9880"
DEFAULT_GPT_SOVITS_REF_AUDIO = DEFAULT_TTS_ROOT / "voice_refs" / "columbina_core_10s.wav"
DEFAULT_GPT_SOVITS_PROMPT_TEXT = (
    "I love the snow. It's so beautiful and peaceful. "
    "And I can have snowball fights with the Kuhanki. Shall we have one now?"
)


def transcribe_audio(path: Path, *, model_size: str = "small.en") -> str:
    if not path.exists():
        raise RuntimeError(f"Audio file not found: {path}")
    try:
        from faster_whisper import WhisperModel
    except ModuleNotFoundError as exc:
        raise RuntimeError(
            "faster-whisper is not installed. Run: .\\.venv\\Scripts\\python.exe -m pip install -e \".[voice]\""
        ) from exc

    device = "cuda"
    compute_type = "float16"
    model = WhisperModel(model_size, device=device, compute_type=compute_type)
    segments, _info = model.transcribe(str(path), vad_filter=True, beam_size=3)
    text = " ".join(segment.text.strip() for segment in segments).strip()
    if not text:
        raise RuntimeError(f"No speech was transcribed from: {path}")
    return text


def synthesize_voice(text: str, output: Path) -> Path:
    api_url = os.environ.get("GPT_SOVITS_API_URL", DEFAULT_GPT_SOVITS_URL).rstrip("/")
    ref_audio = Path(os.environ.get("GPT_SOVITS_REF_AUDIO") or DEFAULT_GPT_SOVITS_REF_AUDIO)
    if not ref_audio.exists():
        raise RuntimeError(f"GPT-SoVITS reference audio is missing: {ref_audio}")

    output.parent.mkdir(parents=True, exist_ok=True)
    media_type = os.environ.get("GPT_SOVITS_MEDIA_TYPE", "raw").lower()
    sample_rate = int(os.environ.get("GPT_SOVITS_SAMPLE_RATE", "32000"))
    request_body = {
        "text": text,
        "text_lang": os.environ.get("GPT_SOVITS_TEXT_LANG", "en"),
        "ref_audio_path": str(ref_audio),
        "prompt_text": os.environ.get("GPT_SOVITS_PROMPT_TEXT", DEFAULT_GPT_SOVITS_PROMPT_TEXT),
        "prompt_lang": os.environ.get("GPT_SOVITS_PROMPT_LANG", "en"),
        "media_type": media_type,
        "top_k": 15,
        "top_p": 1.0,
        "temperature": 1.0,
        "text_split_method": "cut0",
        "batch_size": 1,
        "batch_threshold": 0.75,
        "split_bucket": True,
        "speed_factor": float(os.environ.get("GPT_SOVITS_SPEED_FACTOR", "1.18")),
        "repetition_penalty": 1.35,
        "streaming_mode": int(os.environ.get("GPT_SOVITS_STREAMING_MODE", "2")),
        "overlap_length": int(os.environ.get("GPT_SOVITS_OVERLAP_LENGTH", "8")),
        "min_chunk_length": int(os.environ.get("GPT_SOVITS_MIN_CHUNK_LENGTH", "36")),
        "fragment_interval": float(os.environ.get("GPT_SOVITS_FRAGMENT_INTERVAL", "0.3")),
        "seed": int(os.environ.get("GPT_SOVITS_SEED", "1234")),
    }
    data = json.dumps(request_body).encode("utf-8")
    request = urllib.request.Request(
        f"{api_url}/tts",
        data=data,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            audio = response.read()
    except urllib.error.URLError as exc:
        raise RuntimeError(
            "GPT-SoVITS API is not reachable. Start it first with .\\Start-ColumbinaTTS.ps1"
        ) from exc

    if media_type == "raw":
        audio = _apply_pcm_gain(audio, float(os.environ.get("GPT_SOVITS_VOLUME_GAIN_DB", "7.0")))
        _write_pcm_wav(output, audio, sample_rate=sample_rate)
    else:
        output.write_bytes(audio)
    return output


def _apply_pcm_gain(pcm: bytes, gain_db: float) -> bytes:
    if abs(gain_db) < 0.01 or not pcm:
        return pcm
    try:
        import numpy as np
    except ModuleNotFoundError:
        return pcm
    samples = np.frombuffer(pcm, dtype="<i2").astype(np.int32)
    if samples.size == 0:
        return pcm
    peak = int(np.max(np.abs(samples)))
    if peak <= 0:
        return pcm
    factor = 10 ** (gain_db / 20.0)
    factor = min(factor, (32767 * 0.96) / peak)
    if factor <= 1.001:
        return pcm
    boosted = np.clip(np.rint(samples.astype(np.float32) * factor), -32768, 32767).astype("<i2")
    return boosted.tobytes()


def _write_pcm_wav(path: Path, pcm: bytes, *, sample_rate: int) -> None:
    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(sample_rate)
        wav.writeframes(pcm)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Local Columbina voice pipeline: faster-whisper -> memory -> Qwen3.5 -> GPT-SoVITS."
    )
    input_group = parser.add_mutually_exclusive_group(required=True)
    input_group.add_argument("--text", help="Typed user input.")
    input_group.add_argument("--audio", type=Path, help="Audio file to transcribe with faster-whisper.")
    parser.add_argument("--model-path", type=Path, default=None)
    parser.add_argument("--whisper-model", default="small.en")
    parser.add_argument("--no-tts", action="store_true")
    parser.add_argument("--tts-out", type=Path, default=PROJECT_ROOT / "outputs" / "voice_reply.wav")
    parser.add_argument("--debug", action="store_true")
    return parser.parse_args()


def main() -> int:
    load_project_env(PROJECT_ROOT)

    args = parse_args()
    try:
        if args.audio:
            user_text = transcribe_audio(args.audio, model_size=args.whisper_model)
            print(f"You: {user_text}")
        else:
            user_text = args.text.strip()
    except RuntimeError as exc:
        print(exc)
        return 1

    model_path = args.model_path or Path(os.environ.get("COLUMBINA_MODEL_PATH") or DEFAULT_MODEL_PATH)
    try:
        engine = ColumbinaEngine(model_path=model_path)
        result = engine.generate(user_text, debug=args.debug)
    except (ColumbinaEngineError, RuntimeError) as exc:
        print(exc)
        return 1

    reply = result.text if args.debug else result
    print(f"Columbina: {reply}")

    if not args.no_tts:
        try:
            out = synthesize_voice(reply, args.tts_out)
        except RuntimeError as exc:
            print(f"TTS skipped: {exc}")
            return 1
        print(f"TTS: {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
