from __future__ import annotations

import argparse
import json
import math
import os
import re
import sys
import time
import urllib.parse
from dataclasses import asdict, dataclass
from difflib import SequenceMatcher
from io import BytesIO
from pathlib import Path

import librosa
import numpy as np
import requests
import soundfile as sf


WORKSPACE = Path(__file__).resolve().parents[1]
TTS_DIR = WORKSPACE / "TTS"
ENGINE_DIR = TTS_DIR / "engines" / "GPT-SoVITS"
DEFAULT_OUTPUT = TTS_DIR / "fine_tuning" / "gpt_sovits_clean_v3" / "benchmark"
DEFAULT_REFERENCE = TTS_DIR / "voice_refs" / "columbina_core_10s.wav"
DEFAULT_PROMPT = (
    "I love the snow. It's so beautiful and peaceful. "
    "Then I can have snowball fights with the kuhanki. Shall we have one now?"
)
TEST_LINES = (
    "The moon is quiet tonight. Stay with me for a little while.",
    "I wondered when you would return. You always find me eventually.",
    "Sandrone would pretend not to worry, but her clockwork key always betrayed her.",
    "Take my hand. There is no need to hurry beneath this sky.",
)


@dataclass
class SampleResult:
    pair: str
    text: str
    path: str
    first_byte_seconds: float
    synthesis_seconds: float
    audio_seconds: float
    real_time_factor: float
    rms_dbfs: float
    peak_dbfs: float
    clipping_fraction: float
    high_frequency_ratio: float
    spectral_flatness: float
    asr_text: str = ""
    asr_similarity: float | None = None
    speaker_similarity: float | None = None


def read_env(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if not path.exists():
        return values
    for line in path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        key, value = stripped.split("=", 1)
        values[key.strip()] = value.strip().strip('"').strip("'")
    return values


def dbfs(value: float) -> float:
    return 20.0 * math.log10(max(float(value), 1.0e-8))


def normalize_words(text: str) -> str:
    text = text.lower().replace("kuhanki", "kuuhenki")
    text = re.sub(r"[^a-z0-9']+", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def text_similarity(expected: str, actual: str) -> float:
    return SequenceMatcher(a=normalize_words(expected), b=normalize_words(actual)).ratio()


def set_weights(api_url: str, gpt: Path, sovits: Path) -> None:
    for endpoint, path in (("set_gpt_weights", gpt), ("set_sovits_weights", sovits)):
        response = requests.get(
            f"{api_url.rstrip('/')}/{endpoint}",
            params={"weights_path": str(path.resolve())},
            timeout=90,
        )
        response.raise_for_status()


def synthesize(
    api_url: str,
    text: str,
    *,
    reference: Path,
    prompt_text: str,
    output: Path,
    seed: int,
) -> tuple[float, float]:
    payload = {
        "text": text,
        "text_lang": "en",
        "ref_audio_path": str(reference.resolve()),
        "prompt_text": prompt_text,
        "prompt_lang": "en",
        "top_k": 15,
        "top_p": 1.0,
        "temperature": 1.0,
        "text_split_method": "cut0",
        "batch_size": 1,
        "batch_threshold": 0.75,
        "split_bucket": True,
        "speed_factor": 1.0,
        "fragment_interval": 0.3,
        "seed": seed,
        "parallel_infer": True,
        "repetition_penalty": 1.35,
        "media_type": "wav",
        "streaming_mode": 0,
    }
    started = time.perf_counter()
    response = requests.post(f"{api_url.rstrip('/')}/tts", json=payload, stream=True, timeout=120)
    response.raise_for_status()
    chunks = []
    first_byte = None
    for chunk in response.iter_content(chunk_size=4096):
        if not chunk:
            continue
        if first_byte is None:
            first_byte = time.perf_counter() - started
        chunks.append(chunk)
    elapsed = time.perf_counter() - started
    body = b"".join(chunks)
    if not body:
        raise RuntimeError("GPT-SoVITS returned no audio")
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_bytes(body)
    return first_byte if first_byte is not None else elapsed, elapsed


def audio_measurements(path: Path) -> dict[str, float]:
    wav, sr = sf.read(path, dtype="float32", always_2d=False)
    if wav.ndim > 1:
        wav = np.mean(wav, axis=1)
    peak = float(np.max(np.abs(wav))) if wav.size else 0.0
    rms = float(np.sqrt(np.mean(np.square(wav), dtype=np.float64))) if wav.size else 0.0
    stft = np.abs(librosa.stft(wav, n_fft=1024, hop_length=320)) ** 2
    frequencies = librosa.fft_frequencies(sr=sr, n_fft=1024)
    high_ratio = float(stft[frequencies >= 7600].sum() / max(float(stft.sum()), 1.0e-8))
    flatness = float(np.median(librosa.feature.spectral_flatness(S=stft)))
    return {
        "audio_seconds": wav.size / float(sr),
        "rms_dbfs": dbfs(rms),
        "peak_dbfs": dbfs(peak),
        "clipping_fraction": float(np.mean(np.abs(wav) >= 0.995)),
        "high_frequency_ratio": high_ratio,
        "spectral_flatness": flatness,
    }


class SpeakerEncoder:
    def __init__(self, device: str = "cpu") -> None:
        import torch
        import torchaudio

        eres_dir = ENGINE_DIR / "GPT_SoVITS" / "eres2net"
        sys.path.insert(0, str(eres_dir))
        from ERes2NetV2 import ERes2NetV2
        import kaldi as Kaldi

        checkpoint = (
            ENGINE_DIR
            / "GPT_SoVITS"
            / "pretrained_models"
            / "sv"
            / "pretrained_eres2netv2w24s4ep4.ckpt"
        )
        model = ERes2NetV2(baseWidth=24, scale=4, expansion=4)
        model.load_state_dict(torch.load(checkpoint, map_location="cpu"))
        self.torch = torch
        self.torchaudio = torchaudio
        self.kaldi = Kaldi
        self.device = torch.device(device)
        self.model = model.eval().to(self.device)

    def encode(self, path: Path) -> np.ndarray:
        wav, sample_rate = self.torchaudio.load(str(path))
        wav = wav.mean(dim=0, keepdim=True)
        if sample_rate != 16000:
            wav = self.torchaudio.functional.resample(wav, sample_rate, 16000)
        wav = wav.to(self.device)
        with self.torch.no_grad():
            features = self.kaldi.fbank(wav, num_mel_bins=80, sample_frequency=16000, dither=0)
            embedding = self.model.forward3(features.unsqueeze(0))[0]
        vector = embedding.float().cpu().numpy().reshape(-1)
        norm = float(np.linalg.norm(vector))
        return vector / norm if norm else vector


def load_whisper(model_name: str):
    from faster_whisper import WhisperModel

    return WhisperModel(model_name, device="cpu", compute_type="int8")


def transcribe(model, path: Path) -> str:
    segments, _ = model.transcribe(
        str(path),
        language="en",
        beam_size=1,
        best_of=1,
        condition_on_previous_text=False,
        vad_filter=False,
    )
    return " ".join(segment.text.strip() for segment in segments if segment.text.strip()).strip()


def candidate_epochs(directory: Path, pattern: str, epochs: tuple[int, ...]) -> list[Path]:
    found = []
    for epoch in epochs:
        matches = sorted(directory.glob(pattern.format(epoch=epoch)))
        if matches:
            found.append(matches[-1].resolve())
    return found


def aggregate(samples: list[SampleResult]) -> list[dict]:
    pairs = sorted({sample.pair for sample in samples})
    rows = []
    for pair in pairs:
        group = [sample for sample in samples if sample.pair == pair]
        mean = lambda key: float(np.mean([getattr(item, key) for item in group]))
        asr = mean("asr_similarity")
        speaker = mean("speaker_similarity")
        clipping = mean("clipping_fraction")
        flatness = mean("spectral_flatness")
        audio_quality = max(0.0, 1.0 - clipping * 100.0 - flatness * 2.0)
        score = speaker * 0.52 + asr * 0.36 + audio_quality * 0.12
        rows.append(
            {
                "pair": pair,
                "score": round(score, 5),
                "speaker_similarity": round(speaker, 5),
                "asr_similarity": round(asr, 5),
                "synthesis_seconds": round(mean("synthesis_seconds"), 4),
                "first_byte_seconds": round(mean("first_byte_seconds"), 4),
                "real_time_factor": round(mean("real_time_factor"), 4),
                "rms_dbfs": round(mean("rms_dbfs"), 3),
                "peak_dbfs": round(mean("peak_dbfs"), 3),
                "clipping_fraction": round(clipping, 7),
                "high_frequency_ratio": round(mean("high_frequency_ratio"), 7),
                "spectral_flatness": round(flatness, 7),
            }
        )
    return sorted(rows, key=lambda item: item["score"], reverse=True)


def main() -> int:
    parser = argparse.ArgumentParser(description="Benchmark Columbina GPT-SoVITS v3 candidate checkpoints.")
    parser.add_argument("--api-url", default="http://127.0.0.1:9880")
    parser.add_argument("--reference", type=Path, default=DEFAULT_REFERENCE)
    parser.add_argument("--prompt-text", default=DEFAULT_PROMPT)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--seed", type=int, default=1234)
    parser.add_argument("--whisper-model", default="base.en")
    parser.add_argument("--sovits", type=Path, action="append", default=[])
    parser.add_argument("--gpt", type=Path, action="append", default=[])
    args = parser.parse_args()
    args.output_dir = args.output_dir.resolve()
    args.reference = args.reference.resolve()

    env = read_env(WORKSPACE / ".env")
    sovits_paths = [path.resolve() for path in args.sovits]
    gpt_paths = [path.resolve() for path in args.gpt]
    if not sovits_paths:
        sovits_paths = candidate_epochs(
            ENGINE_DIR / "SoVITS_weights_v2ProPlus",
            "columbina_v3clean_e{epoch}_s*.pth",
            (3, 4, 5),
        )
    if not gpt_paths:
        current_gpt = Path(env.get("GPT_SOVITS_GPT_WEIGHTS", ""))
        new_gpt = candidate_epochs(
            ENGINE_DIR / "GPT_weights_v2ProPlus",
            "columbina_v3clean-e{epoch}.ckpt",
            (4, 6, 8),
        )
        gpt_paths = ([current_gpt.resolve()] if current_gpt.exists() else []) + new_gpt
    if not sovits_paths or not gpt_paths:
        raise SystemExit("No v3 candidate weights were found. Finish training first.")

    pairs = [(gpt, sovits) for gpt in gpt_paths for sovits in sovits_paths]
    generated: list[SampleResult] = []
    args.output_dir.mkdir(parents=True, exist_ok=True)
    for pair_index, (gpt, sovits) in enumerate(pairs, 1):
        pair_name = f"{gpt.stem}__{sovits.stem}"
        print(f"[{pair_index}/{len(pairs)}] Loading {pair_name}")
        set_weights(args.api_url, gpt, sovits)
        warmup_path = args.output_dir / "_warmup.wav"
        synthesize(
            args.api_url,
            "The moon is quiet.",
            reference=args.reference,
            prompt_text=args.prompt_text,
            output=warmup_path,
            seed=args.seed,
        )
        for line_index, text in enumerate(TEST_LINES, 1):
            output = args.output_dir / pair_name / f"line_{line_index:02d}.wav"
            first_byte, elapsed = synthesize(
                args.api_url,
                text,
                reference=args.reference,
                prompt_text=args.prompt_text,
                output=output,
                seed=args.seed,
            )
            metrics = audio_measurements(output)
            generated.append(
                SampleResult(
                    pair=pair_name,
                    text=text,
                    path=str(output),
                    first_byte_seconds=first_byte,
                    synthesis_seconds=elapsed,
                    real_time_factor=elapsed / max(metrics["audio_seconds"], 0.01),
                    **metrics,
                )
            )

    print("Running CPU intelligibility and speaker-similarity evaluation...")
    whisper = load_whisper(args.whisper_model)
    speaker_encoder = SpeakerEncoder(device="cpu")
    reference_embedding = speaker_encoder.encode(args.reference)
    for index, sample in enumerate(generated, 1):
        path = Path(sample.path)
        sample.asr_text = transcribe(whisper, path)
        sample.asr_similarity = text_similarity(sample.text, sample.asr_text)
        embedding = speaker_encoder.encode(path)
        sample.speaker_similarity = float(np.dot(reference_embedding, embedding))
        if index % 10 == 0 or index == len(generated):
            print(f"Evaluated {index}/{len(generated)} samples")

    rankings = aggregate(generated)
    report = {
        "architecture": "GPT-SoVITS v2ProPlus",
        "runtime_compute_change": "none",
        "reference": str(args.reference),
        "test_lines": list(TEST_LINES),
        "rankings": rankings,
        "winner": rankings[0] if rankings else None,
        "samples": [asdict(sample) for sample in generated],
    }
    report_path = args.output_dir / "benchmark_report.json"
    report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps({"winner": report["winner"], "rankings": rankings}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
