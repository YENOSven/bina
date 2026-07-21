from __future__ import annotations

import argparse
import csv
import hashlib
import html
import json
import math
import re
import statistics
from dataclasses import asdict, dataclass
from difflib import SequenceMatcher
from pathlib import Path

import librosa
import numpy as np
import soundfile as sf


ROOT = Path(__file__).resolve().parent
INVENTORY_DIR = ROOT / "fine_tuning" / "source_inventory"
SOURCE_DIR = ROOT / "fine_tuning" / "gpt_sovits_v3_sources"
DEFAULT_SEGMENTS = INVENTORY_DIR / "columbina_voice_segments.jsonl"
DEFAULT_PROVENANCE = SOURCE_DIR / "source_provenance.json"
DEFAULT_OUTPUT = ROOT / "fine_tuning" / "gpt_sovits_clean_v3"

NON_CONVERSATIONAL_TITLE_TERMS = (
    "light attack",
    "heavy attack",
    "hit taken",
    "sprint start",
    "climbing",
    "jumping",
    "standby",
    "catalyst extra attack",
    "elemental skill",
    "elemental burst",
    "low hp",
    "fallen",
    "chat - singing",
)


@dataclass
class AudioMetrics:
    duration_seconds: float
    raw_peak_dbfs: float
    raw_rms_dbfs: float
    crest_db: float
    silence_fraction: float
    snr_estimate_db: float
    high_frequency_ratio: float
    spectral_flatness: float
    clipping_fraction: float
    dc_offset: float


@dataclass
class Candidate:
    title: str
    transcript: str
    source_url: str
    source_audio: str
    source_sha256: str
    wav_name: str
    metrics: AudioMetrics
    quality_score: float
    asr_text: str = ""
    asr_similarity: float | None = None
    perceptual_signature: list[float] | None = None


@dataclass
class Rejection:
    title: str
    reason: str
    detail: str = ""


def dbfs(value: float) -> float:
    return 20.0 * math.log10(max(float(value), 1.0e-8))


def rms(wav: np.ndarray) -> float:
    return float(np.sqrt(np.mean(np.square(wav), dtype=np.float64))) if wav.size else 0.0


def normalize_words(text: str) -> str:
    text = text.lower().replace("kuhanki", "kuuhenki")
    text = re.sub(r"[^a-z0-9']+", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def clean_transcript(value: str) -> str:
    value = html.unescape(value).replace("<br>", " ").replace("<br/>", " ")
    value = re.sub(r"<[^>]+>", " ", value)
    value = value.replace("\u2014", "-").replace("\u2013", "-").replace("\u2026", "...")
    value = re.sub(r"\s+", " ", value).strip()
    return value.replace("|", ",")


def read_jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def choose_transcripts(segments: list[dict]) -> dict[str, dict]:
    grouped: dict[str, list[dict]] = {}
    for segment in segments:
        title = str(segment.get("title") or "").strip()
        transcript = clean_transcript(str(segment.get("transcript") or ""))
        if title and transcript:
            grouped.setdefault(title, []).append({**segment, "transcript": transcript})

    chosen: dict[str, dict] = {}
    for title, rows in grouped.items():
        frequencies: dict[str, int] = {}
        for row in rows:
            key = normalize_words(row["transcript"])
            frequencies[key] = frequencies.get(key, 0) + 1
        rows.sort(
            key=lambda row: (
                frequencies.get(normalize_words(row["transcript"]), 0),
                -abs(len(row["transcript"]) - 90),
            ),
            reverse=True,
        )
        chosen[title] = rows[0]
    return chosen


def trim_with_padding(wav: np.ndarray, sr: int) -> np.ndarray:
    wav = np.nan_to_num(np.asarray(wav, dtype=np.float32))
    wav = wav - float(np.mean(wav))
    if not wav.size:
        return wav
    _, index = librosa.effects.trim(wav, top_db=40)
    padding = int(sr * 0.035)
    start = max(0, int(index[0]) - padding)
    end = min(wav.size, int(index[1]) + padding)
    return wav[start:end]


def audio_metrics(wav: np.ndarray, sr: int) -> AudioMetrics:
    duration = wav.size / float(sr) if sr else 0.0
    peak = float(np.max(np.abs(wav))) if wav.size else 0.0
    raw_rms = rms(wav)
    frame_length = max(512, int(sr * 0.05))
    hop_length = max(256, int(sr * 0.025))
    frame_values = librosa.feature.rms(
        y=wav,
        frame_length=frame_length,
        hop_length=hop_length,
        center=False,
    )[0]
    frame_db = np.asarray([dbfs(value) for value in frame_values], dtype=np.float32)
    if frame_db.size:
        speech_level = float(np.percentile(frame_db, 75))
        noise_level = float(np.percentile(frame_db, 10))
        silence_threshold = max(-52.0, speech_level - 38.0)
        silence = float(np.mean(frame_db < silence_threshold))
        snr = speech_level - noise_level
    else:
        silence = 1.0
        snr = 0.0

    stft = np.abs(librosa.stft(wav, n_fft=1024, hop_length=320, win_length=1024)) ** 2
    if stft.size:
        frequencies = librosa.fft_frequencies(sr=sr, n_fft=1024)
        high_ratio = float(stft[frequencies >= 7600.0].sum() / max(float(stft.sum()), 1.0e-8))
        flatness = float(np.median(librosa.feature.spectral_flatness(S=stft)))
    else:
        high_ratio = 1.0
        flatness = 1.0
    clipping = float(np.mean(np.abs(wav) >= 0.995)) if wav.size else 1.0
    return AudioMetrics(
        duration_seconds=round(duration, 4),
        raw_peak_dbfs=round(dbfs(peak), 3),
        raw_rms_dbfs=round(dbfs(raw_rms), 3),
        crest_db=round(dbfs(peak) - dbfs(raw_rms), 3),
        silence_fraction=round(silence, 5),
        snr_estimate_db=round(snr, 3),
        high_frequency_ratio=round(high_ratio, 6),
        spectral_flatness=round(flatness, 7),
        clipping_fraction=round(clipping, 7),
        dc_offset=round(abs(float(np.mean(wav))) if wav.size else 1.0, 7),
    )


def rejection_reason(title: str, transcript: str, metrics: AudioMetrics, args: argparse.Namespace) -> str:
    lower_title = title.lower()
    if any(term in lower_title for term in NON_CONVERSATIONAL_TITLE_TERMS):
        return "non_conversational_delivery"
    if any(marker in transcript for marker in ("{{", "}}", "Text for male", "Text for female", "[", "]")):
        return "transcript_markup"
    if len(normalize_words(transcript).split()) < 2:
        return "too_few_words"
    if len(transcript) > args.max_text_chars:
        return "transcript_too_long"
    if metrics.duration_seconds < args.min_duration:
        return "duration_too_short"
    if metrics.duration_seconds > args.max_duration:
        return "duration_too_long"
    if metrics.raw_rms_dbfs < -31.0 or metrics.raw_rms_dbfs > -10.5:
        return "abnormal_loudness"
    if metrics.crest_db < 7.5:
        return "overcompressed"
    if metrics.clipping_fraction > 0.0005:
        return "clipped"
    if metrics.silence_fraction > 0.32:
        return "too_much_silence"
    if metrics.snr_estimate_db < 17.0:
        return "low_snr"
    if metrics.high_frequency_ratio > 0.075:
        return "excess_high_frequency_energy"
    if metrics.spectral_flatness > 0.09:
        return "noise_like_spectrum"
    speech_rate = len(normalize_words(transcript).split()) / max(metrics.duration_seconds, 0.1)
    if speech_rate < 0.75 or speech_rate > 5.2:
        return "transcript_duration_mismatch"
    return ""


def score_candidate(metrics: AudioMetrics, transcript: str) -> float:
    score = 100.0
    score -= abs(metrics.duration_seconds - 4.6) * 1.6
    score -= max(0.0, 24.0 - metrics.snr_estimate_db) * 1.2
    score -= metrics.silence_fraction * 12.0
    score -= max(0.0, metrics.high_frequency_ratio - 0.025) * 120.0
    score -= max(0.0, metrics.spectral_flatness - 0.025) * 90.0
    score -= max(0.0, 9.5 - metrics.crest_db) * 1.8
    word_count = len(normalize_words(transcript).split())
    if word_count < 5:
        score -= 3.0
    return round(max(0.0, min(score, 100.0)), 3)


def perceptual_signature(wav: np.ndarray, sr: int) -> np.ndarray:
    reduced = librosa.resample(wav, orig_sr=sr, target_sr=16000)
    mel = librosa.feature.melspectrogram(
        y=reduced,
        sr=16000,
        n_fft=512,
        hop_length=160,
        n_mels=32,
        fmin=80,
        fmax=7600,
        power=2.0,
    )
    log_mel = librosa.power_to_db(mel + 1.0e-8, ref=np.max)
    source_x = np.linspace(0.0, 1.0, log_mel.shape[1])
    target_x = np.linspace(0.0, 1.0, 64)
    resized = np.vstack([np.interp(target_x, source_x, row) for row in log_mel])
    vector = resized.reshape(-1).astype(np.float32)
    vector -= float(np.mean(vector))
    norm = float(np.linalg.norm(vector))
    return vector / norm if norm > 0 else vector


def load_asr(model_name: str, device: str, compute_type: str):
    from faster_whisper import WhisperModel

    print(f"Loading faster-whisper {model_name} on {device} for transcript verification...")
    return WhisperModel(model_name, device=device, compute_type=compute_type)


def transcribe(model, path: Path) -> str:
    segments, _ = model.transcribe(
        str(path),
        language="en",
        beam_size=1,
        best_of=1,
        temperature=0.0,
        condition_on_previous_text=False,
        vad_filter=False,
    )
    return " ".join(segment.text.strip() for segment in segments if segment.text.strip()).strip()


def asr_similarity(reference: str, hypothesis: str) -> float:
    expected = normalize_words(reference)
    actual = normalize_words(hypothesis)
    return round(SequenceMatcher(a=expected, b=actual).ratio(), 4) if expected and actual else 0.0


def near_duplicate(candidate: Candidate, accepted: list[Candidate]) -> Candidate | None:
    candidate_text = normalize_words(candidate.transcript)
    candidate_sig = np.asarray(candidate.perceptual_signature, dtype=np.float32)
    for other in accepted:
        if abs(candidate.metrics.duration_seconds - other.metrics.duration_seconds) > 0.45:
            continue
        text_similarity = SequenceMatcher(a=candidate_text, b=normalize_words(other.transcript)).ratio()
        if text_similarity < 0.90:
            continue
        other_sig = np.asarray(other.perceptual_signature, dtype=np.float32)
        acoustic_similarity = float(np.dot(candidate_sig, other_sig))
        if acoustic_similarity >= 0.985:
            return other
    return None


def gentle_level(wav: np.ndarray, sr: int, target_rms_dbfs: float, peak_ceiling_dbfs: float) -> np.ndarray:
    wav = trim_with_padding(wav, sr)
    current_rms = rms(wav)
    if current_rms > 0:
        desired_gain_db = target_rms_dbfs - dbfs(current_rms)
        limited_gain_db = max(-4.0, min(4.0, desired_gain_db))
        wav = wav * (10.0 ** (limited_gain_db / 20.0))
    ceiling = 10.0 ** (peak_ceiling_dbfs / 20.0)
    peak = float(np.max(np.abs(wav))) if wav.size else 0.0
    if peak > ceiling:
        wav = wav * (ceiling / peak)
    fade = min(int(sr * 0.012), wav.size // 6)
    if fade:
        ramp = np.linspace(0.0, 1.0, fade, dtype=np.float32)
        wav[:fade] *= ramp
        wav[-fade:] *= ramp[::-1]
    return np.clip(wav, -0.98, 0.98).astype(np.float32)


def select_candidates(candidates: list[Candidate], target_seconds: float, min_score: float) -> list[Candidate]:
    selected: list[Candidate] = []
    total = 0.0
    for candidate in sorted(candidates, key=lambda item: (-item.quality_score, item.title)):
        if candidate.quality_score < min_score:
            continue
        selected.append(candidate)
        total += candidate.metrics.duration_seconds
        if total >= target_seconds:
            break
    return sorted(selected, key=lambda item: item.title)


def choose_holdout(selected: list[Candidate], target_seconds: float) -> set[str]:
    ranked = sorted(
        selected,
        key=lambda item: hashlib.sha256(item.title.encode("utf-8")).hexdigest(),
    )
    holdout: set[str] = set()
    seconds = 0.0
    for candidate in ranked:
        if seconds >= target_seconds:
            break
        if 2.5 <= candidate.metrics.duration_seconds <= 7.5:
            holdout.add(candidate.title)
            seconds += candidate.metrics.duration_seconds
    return holdout


def write_dataset(args: argparse.Namespace, selected: list[Candidate], holdout: set[str]) -> dict:
    output_dir = args.output_dir
    wav_dir = output_dir / "wavs"
    wav_dir.mkdir(parents=True, exist_ok=True)
    keep_names = {candidate.wav_name for candidate in selected}
    for old_path in wav_dir.glob("*.wav"):
        if old_path.name not in keep_names:
            old_path.unlink()

    train_list = output_dir / "columbina_v3_clean.list"
    holdout_list = output_dir / "columbina_v3_holdout.list"
    metadata_path = output_dir / "metadata.csv"
    with train_list.open("w", encoding="utf-8", newline="\n") as train_handle, holdout_list.open(
        "w", encoding="utf-8", newline="\n"
    ) as holdout_handle, metadata_path.open("w", encoding="utf-8", newline="") as metadata_handle:
        metadata_writer = csv.writer(metadata_handle, delimiter="|", lineterminator="\n")
        train_seconds = 0.0
        holdout_seconds = 0.0
        for candidate in selected:
            source_path = Path(candidate.source_audio)
            wav, _ = librosa.load(str(source_path), sr=args.sample_rate, mono=True)
            leveled = gentle_level(wav, args.sample_rate, args.target_rms_dbfs, args.peak_ceiling_dbfs)
            output_path = wav_dir / candidate.wav_name
            sf.write(output_path, leveled, args.sample_rate, subtype="PCM_16")
            row = f"{output_path.resolve()}|Columbina|en|{candidate.transcript}\n"
            split = "holdout" if candidate.title in holdout else "train"
            if split == "holdout":
                holdout_handle.write(row)
                holdout_seconds += candidate.metrics.duration_seconds
            else:
                train_handle.write(row)
                train_seconds += candidate.metrics.duration_seconds
            metadata_writer.writerow([f"wavs/{candidate.wav_name}", candidate.transcript, split])
    return {
        "train_clips": len(selected) - len(holdout),
        "train_minutes": round(train_seconds / 60.0, 2),
        "holdout_clips": len(holdout),
        "holdout_minutes": round(holdout_seconds / 60.0, 2),
        "train_list": str(train_list),
        "holdout_list": str(holdout_list),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Build the clean, deduplicated Columbina GPT-SoVITS v3 dataset.")
    parser.add_argument("--segments", type=Path, default=DEFAULT_SEGMENTS)
    parser.add_argument("--provenance", type=Path, default=DEFAULT_PROVENANCE)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--sample-rate", type=int, default=32000)
    parser.add_argument("--target-minutes", type=float, default=30.0)
    parser.add_argument("--holdout-seconds", type=float, default=75.0)
    parser.add_argument("--min-duration", type=float, default=1.35)
    parser.add_argument("--max-duration", type=float, default=9.5)
    parser.add_argument("--max-text-chars", type=int, default=240)
    parser.add_argument("--min-quality-score", type=float, default=72.0)
    parser.add_argument("--target-rms-dbfs", type=float, default=-18.5)
    parser.add_argument("--peak-ceiling-dbfs", type=float, default=-2.5)
    parser.add_argument("--asr-model", default="base.en")
    parser.add_argument("--asr-device", choices=("cuda", "cpu"), default="cuda")
    parser.add_argument("--asr-compute-type", default="float16")
    parser.add_argument("--min-asr-similarity", type=float, default=0.46)
    parser.add_argument("--no-asr", action="store_true")
    args = parser.parse_args()
    args.segments = args.segments.resolve()
    args.provenance = args.provenance.resolve()
    args.output_dir = args.output_dir.resolve()

    segments = read_jsonl(args.segments)
    transcripts = choose_transcripts(segments)
    provenance = json.loads(args.provenance.read_text(encoding="utf-8"))
    records = {item.get("title"): item for item in provenance.get("records", []) if item.get("status") != "failed"}
    rejected: list[Rejection] = []
    initial: list[Candidate] = []

    for index, (title, segment) in enumerate(sorted(transcripts.items()), 1):
        record = records.get(title)
        if not record or not record.get("path"):
            rejected.append(Rejection(title, "missing_source"))
            continue
        if record.get("duplicate_of"):
            rejected.append(Rejection(title, "exact_audio_duplicate", str(record["duplicate_of"])))
            continue
        transcript = segment["transcript"]
        source_path = Path(record["path"])
        try:
            wav, _ = librosa.load(str(source_path), sr=args.sample_rate, mono=True)
            wav = trim_with_padding(wav, args.sample_rate)
            metrics = audio_metrics(wav, args.sample_rate)
        except Exception as exc:
            rejected.append(Rejection(title, "decode_failure", str(exc)))
            continue
        reason = rejection_reason(title, transcript, metrics, args)
        if reason:
            rejected.append(Rejection(title, reason))
            continue
        signature = perceptual_signature(wav, args.sample_rate)
        initial.append(
            Candidate(
                title=title,
                transcript=transcript,
                source_url=str(segment.get("source_url") or record.get("source_page") or ""),
                source_audio=str(source_path),
                source_sha256=str(record.get("sha256") or ""),
                wav_name=f"{source_path.stem}.wav",
                metrics=metrics,
                quality_score=score_candidate(metrics, transcript),
                perceptual_signature=signature.tolist(),
            )
        )
        if index % 100 == 0:
            print(f"Analyzed {index}/{len(transcripts)} sources; viable={len(initial)}")

    by_transcript: dict[str, Candidate] = {}
    for candidate in initial:
        key = normalize_words(candidate.transcript)
        previous = by_transcript.get(key)
        if previous is None or candidate.quality_score > previous.quality_score:
            if previous is not None:
                rejected.append(Rejection(previous.title, "duplicate_transcript", candidate.title))
            by_transcript[key] = candidate
        else:
            rejected.append(Rejection(candidate.title, "duplicate_transcript", previous.title))

    unique: list[Candidate] = []
    for candidate in sorted(by_transcript.values(), key=lambda item: (-item.quality_score, item.title)):
        duplicate = near_duplicate(candidate, unique)
        if duplicate is not None:
            rejected.append(Rejection(candidate.title, "perceptual_duplicate", duplicate.title))
        else:
            unique.append(candidate)

    if not args.no_asr:
        model = load_asr(args.asr_model, args.asr_device, args.asr_compute_type)
        verified: list[Candidate] = []
        for index, candidate in enumerate(unique, 1):
            candidate.asr_text = transcribe(model, Path(candidate.source_audio))
            candidate.asr_similarity = asr_similarity(candidate.transcript, candidate.asr_text)
            word_count = len(normalize_words(candidate.transcript).split())
            if word_count >= 5 and candidate.asr_similarity < args.min_asr_similarity:
                rejected.append(
                    Rejection(
                        candidate.title,
                        "asr_transcript_mismatch",
                        f"similarity={candidate.asr_similarity:.3f}; asr={candidate.asr_text[:140]}",
                    )
                )
                continue
            candidate.quality_score = round(
                min(100.0, candidate.quality_score + max(-5.0, (candidate.asr_similarity - 0.70) * 8.0)),
                3,
            )
            verified.append(candidate)
            if index % 50 == 0 or index == len(unique):
                print(f"ASR verified {index}/{len(unique)}; retained={len(verified)}")
        unique = verified

    selected = select_candidates(unique, args.target_minutes * 60.0, args.min_quality_score)
    holdout = choose_holdout(selected, args.holdout_seconds)
    split_report = write_dataset(args, selected, holdout)
    durations = [item.metrics.duration_seconds for item in selected]
    report = {
        "dataset": "gpt_sovits_clean_v3",
        "objective": "higher quality with unchanged GPT-SoVITS v2ProPlus runtime architecture",
        "source_provenance": str(args.provenance),
        "settings": {
            "sample_rate": args.sample_rate,
            "target_minutes": args.target_minutes,
            "target_rms_dbfs": args.target_rms_dbfs,
            "peak_ceiling_dbfs": args.peak_ceiling_dbfs,
            "asr_model": None if args.no_asr else args.asr_model,
            "min_asr_similarity": args.min_asr_similarity,
            "min_quality_score": args.min_quality_score,
        },
        "source_records": len(records),
        "transcript_records": len(transcripts),
        "viable_before_dedup": len(initial),
        "unique_verified_candidates": len(unique),
        "selected": {
            **split_report,
            "total_clips": len(selected),
            "total_minutes": round(sum(durations) / 60.0, 2),
            "duration_median": round(statistics.median(durations), 3) if durations else None,
            "quality_mean": round(statistics.fmean(item.quality_score for item in selected), 2) if selected else None,
            "asr_similarity_mean": round(
                statistics.fmean(item.asr_similarity for item in selected if item.asr_similarity is not None), 3
            )
            if selected and not args.no_asr
            else None,
        },
        "rejection_counts": {
            reason: sum(1 for item in rejected if item.reason == reason)
            for reason in sorted({item.reason for item in rejected})
        },
        "selected_clips": [
            {
                **{key: value for key, value in asdict(item).items() if key != "perceptual_signature"},
                "split": "holdout" if item.title in holdout else "train",
            }
            for item in selected
        ],
        "rejections": [asdict(item) for item in rejected],
    }
    args.output_dir.mkdir(parents=True, exist_ok=True)
    report_path = args.output_dir / "dataset_report.json"
    report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps({key: report[key] for key in ("source_records", "viable_before_dedup", "unique_verified_candidates", "selected", "rejection_counts")}, indent=2))
    return 0 if selected else 1


if __name__ == "__main__":
    raise SystemExit(main())
