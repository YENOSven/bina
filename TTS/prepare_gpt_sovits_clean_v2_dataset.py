from __future__ import annotations

import argparse
import csv
import json
import math
import re
import statistics
from dataclasses import asdict, dataclass
from pathlib import Path

import librosa
import numpy as np
import soundfile as sf


ROOT = Path(__file__).resolve().parent
SEGMENTS_PATH = ROOT / "fine_tuning" / "source_inventory" / "columbina_voice_segments.jsonl"
SOURCE_OGG_DIR = ROOT / "fine_tuning" / "chatterbox_turbo_dataset" / "source_ogg"
OUT_DIR = ROOT / "fine_tuning" / "gpt_sovits_clean_v2"
WAV_DIR = OUT_DIR / "wavs"
METADATA_PATH = OUT_DIR / "metadata.csv"
PIPER_METADATA_PATH = OUT_DIR / "metadata_piper.csv"
LIST_PATH = OUT_DIR / "columbina_v2_clean.list"
REPORT_PATH = OUT_DIR / "dataset_report.json"

SINGING_TERMS = (
    "singing",
    "sing ",
    "sings",
    "sang",
    "song",
    "lullaby",
    "humming",
    "hum ",
    "melody",
    "chorus",
    "choir",
    "chant",
)


@dataclass
class Candidate:
    index: int
    slug: str
    source_audio: str
    wav_name: str
    title: str
    source_url: str
    transcript: str
    duration_seconds: float
    raw_peak_dbfs: float
    raw_rms_dbfs: float
    crest_db: float
    high_frequency_ratio: float
    quiet_fraction: float
    normalized_peak_dbfs: float
    normalized_rms_dbfs: float
    score: float


@dataclass
class RejectedClip:
    title: str
    transcript: str
    reason: str
    duration_seconds: float | None = None


def slugify(value: str) -> str:
    value = value.replace("File:", "").replace(".ogg", "")
    value = value.lower()
    value = re.sub(r"[^a-z0-9]+", "_", value).strip("_")
    return value[:96] or "clip"


def normalize_text(value: str) -> str:
    value = value.strip()
    if value.startswith("(") and value.endswith(")") and len(value) > 2:
        value = value[1:-1].strip()
    value = re.sub(r"\(([^)]{1,120})\)", r"\1", value)
    value = value.replace("â€”", "-").replace("â€“", "-")
    value = value.replace("\u2014", "-").replace("\u2013", "-")
    value = re.sub(r"\s+", " ", value)
    return value.strip()


def transcript_key(value: str) -> str:
    value = value.lower()
    value = re.sub(r"[^a-z0-9']+", " ", value)
    return re.sub(r"\s+", " ", value).strip()


def has_singing_marker(title: str, transcript: str) -> bool:
    haystack = f"{title} {transcript}".lower()
    return any(term in haystack for term in SINGING_TERMS)


def has_markup(transcript: str) -> bool:
    return any(marker in transcript for marker in ("{{", "}}", "|", "<", ">"))


def read_segments(path: Path) -> list[dict]:
    rows: list[dict] = []
    with path.open("r", encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows


def dbfs(value: float) -> float:
    return 20.0 * math.log10(max(float(value), 1.0e-8))


def rms(wav: np.ndarray) -> float:
    if wav.size == 0:
        return 0.0
    return float(np.sqrt(np.mean(np.square(wav), dtype=np.float64)))


def frame_rms(wav: np.ndarray, sr: int) -> np.ndarray:
    frame_length = max(int(sr * 0.05), 1)
    hop_length = max(int(sr * 0.025), 1)
    values = librosa.feature.rms(y=wav, frame_length=frame_length, hop_length=hop_length, center=False)[0]
    return values.astype(np.float32) if values.size else np.asarray([0.0], dtype=np.float32)


def quiet_fraction(wav: np.ndarray, sr: int) -> float:
    frames = np.asarray([dbfs(value) for value in frame_rms(wav, sr)], dtype=np.float32)
    return float(np.mean(frames < -47.0)) if frames.size else 1.0


def high_frequency_ratio(wav: np.ndarray, sr: int) -> float:
    if wav.size < 512:
        return 1.0
    spectrum = np.abs(np.fft.rfft(wav.astype(np.float32)))
    total = float(np.sum(spectrum)) + 1.0e-8
    freqs = np.fft.rfftfreq(wav.size, d=1.0 / sr)
    high = float(np.sum(spectrum[freqs >= 7600.0]))
    return high / total


def gentle_normalize(wav: np.ndarray, sr: int, target_rms_dbfs: float, peak_ceiling_dbfs: float) -> np.ndarray:
    wav = np.nan_to_num(np.asarray(wav, dtype=np.float32))
    if wav.size == 0:
        return wav
    wav = wav - float(np.mean(wav))
    wav, _ = librosa.effects.trim(wav, top_db=34)
    if wav.size == 0:
        return wav

    current_rms = rms(wav)
    target_rms = 10.0 ** (target_rms_dbfs / 20.0)
    if current_rms > 0:
        gain = target_rms / current_rms
        gain = max(0.25, min(gain, 2.0))
        wav = wav * gain

    peak_ceiling = 10.0 ** (peak_ceiling_dbfs / 20.0)
    peak = float(np.max(np.abs(wav))) if wav.size else 0.0
    if peak > peak_ceiling:
        wav = wav * (peak_ceiling / peak)

    fade = min(int(sr * 0.01), wav.size // 5)
    if fade > 0:
        ramp = np.linspace(0.0, 1.0, fade, dtype=np.float32)
        wav[:fade] *= ramp
        wav[-fade:] *= ramp[::-1]
    return np.clip(wav, -0.98, 0.98).astype(np.float32)


def score_clip(
    *,
    duration: float,
    raw_peak_db: float,
    raw_rms_db: float,
    crest_db: float,
    high_ratio: float,
    quiet: float,
    text_chars: int,
) -> float:
    score = 100.0
    score -= abs(duration - 4.0) * 3.0
    score -= max(0.0, -20.0 - raw_peak_db) * 1.8
    score -= max(0.0, raw_rms_db + 21.0) * 2.2
    score -= max(0.0, 9.0 - crest_db) * 3.0
    score -= max(0.0, high_ratio - 0.24) * 85.0
    score -= quiet * 28.0
    if text_chars < 24:
        score -= 7.0
    if text_chars > 150:
        score -= 4.0
    return round(max(0.0, min(score, 100.0)), 3)


def reject(rejected: list[RejectedClip], title: str, transcript: str, reason: str, duration: float | None = None) -> None:
    rejected.append(RejectedClip(title, transcript, reason, round(duration, 3) if duration is not None else None))


def build_candidates(args: argparse.Namespace) -> tuple[list[Candidate], list[RejectedClip]]:
    segments = read_segments(args.segments)
    rejected: list[RejectedClip] = []
    candidates_by_text: dict[str, Candidate] = {}
    seen_slugs: set[str] = set()

    for index, segment in enumerate(segments, start=1):
        title = str(segment.get("title") or "")
        transcript = normalize_text(str(segment.get("transcript") or ""))
        source_url = str(segment.get("source_url") or "")
        base_slug = slugify(title)
        slug = base_slug if base_slug not in seen_slugs else f"{base_slug}_{index:04d}"
        seen_slugs.add(base_slug)
        raw_path = args.source_ogg_dir / f"{slug}.ogg"

        if not raw_path.exists():
            reject(rejected, title, transcript, "missing_source_ogg")
            continue
        if has_singing_marker(title, transcript):
            reject(rejected, title, transcript, "singing_or_music")
            continue
        if has_markup(transcript):
            reject(rejected, title, transcript, "markup_transcript")
            continue
        if not re.search(r"[A-Za-z]", transcript):
            reject(rejected, title, transcript, "no_spoken_words")
            continue
        if len(transcript) < args.min_text_chars:
            reject(rejected, title, transcript, "text_too_short")
            continue
        if len(transcript) > args.max_text_chars:
            reject(rejected, title, transcript, "text_too_long")
            continue
        text_key = transcript_key(transcript)
        if not text_key:
            reject(rejected, title, transcript, "empty_transcript_key")
            continue

        try:
            raw_wav, _ = librosa.load(str(raw_path), sr=args.sample_rate, mono=True)
            raw_wav = np.nan_to_num(raw_wav.astype(np.float32))
            raw_wav, _ = librosa.effects.trim(raw_wav - float(np.mean(raw_wav)), top_db=34)
        except Exception as exc:
            reject(rejected, title, transcript, f"{type(exc).__name__}: {exc}")
            continue

        duration = float(raw_wav.shape[0] / args.sample_rate) if args.sample_rate else 0.0
        if duration < args.min_duration:
            reject(rejected, title, transcript, "duration_too_short", duration)
            continue
        if duration > args.max_duration:
            reject(rejected, title, transcript, "duration_too_long", duration)
            continue

        raw_peak = float(np.max(np.abs(raw_wav))) if raw_wav.size else 0.0
        raw_rms = rms(raw_wav)
        raw_peak_db = dbfs(raw_peak)
        raw_rms_db = dbfs(raw_rms)
        crest_db = raw_peak_db - raw_rms_db
        quiet = quiet_fraction(raw_wav, args.sample_rate)
        high_ratio = high_frequency_ratio(raw_wav, args.sample_rate)

        if raw_peak_db > args.max_raw_peak_dbfs:
            reject(rejected, title, transcript, "raw_peak_too_hot", duration)
            continue
        if raw_peak_db < args.min_raw_peak_dbfs:
            reject(rejected, title, transcript, "raw_peak_too_low", duration)
            continue
        if raw_rms_db > args.max_raw_rms_dbfs:
            reject(rejected, title, transcript, "raw_rms_too_loud", duration)
            continue
        if crest_db < args.min_crest_db:
            reject(rejected, title, transcript, "likely_overcompressed", duration)
            continue
        if quiet > args.max_quiet_fraction:
            reject(rejected, title, transcript, "too_much_silence", duration)
            continue
        if high_ratio > args.max_high_frequency_ratio:
            reject(rejected, title, transcript, "too_much_high_frequency_noise", duration)
            continue

        normalized = gentle_normalize(
            raw_wav,
            args.sample_rate,
            target_rms_dbfs=args.target_rms_dbfs,
            peak_ceiling_dbfs=args.peak_ceiling_dbfs,
        )
        normalized_peak_db = dbfs(float(np.max(np.abs(normalized))) if normalized.size else 0.0)
        normalized_rms_db = dbfs(rms(normalized))
        candidate = Candidate(
            index=index,
            slug=slug,
            source_audio=str(raw_path.resolve()),
            wav_name=f"{slug}.wav",
            title=title,
            source_url=source_url,
            transcript=transcript,
            duration_seconds=round(duration, 3),
            raw_peak_dbfs=round(raw_peak_db, 2),
            raw_rms_dbfs=round(raw_rms_db, 2),
            crest_db=round(crest_db, 2),
            high_frequency_ratio=round(high_ratio, 5),
            quiet_fraction=round(quiet, 5),
            normalized_peak_dbfs=round(normalized_peak_db, 2),
            normalized_rms_dbfs=round(normalized_rms_db, 2),
            score=score_clip(
                duration=duration,
                raw_peak_db=raw_peak_db,
                raw_rms_db=raw_rms_db,
                crest_db=crest_db,
                high_ratio=high_ratio,
                quiet=quiet,
                text_chars=len(transcript),
            ),
        )
        existing = candidates_by_text.get(text_key)
        if existing is None or candidate.score > existing.score:
            candidates_by_text[text_key] = candidate
        else:
            reject(rejected, title, transcript, "duplicate_lower_score", duration)

    return list(candidates_by_text.values()), rejected


def select_candidates(candidates: list[Candidate], target_minutes: float) -> list[Candidate]:
    target_seconds = target_minutes * 60.0
    selected: list[Candidate] = []
    total = 0.0
    for candidate in sorted(candidates, key=lambda item: (-item.score, item.duration_seconds, item.index)):
        if total >= target_seconds:
            break
        selected.append(candidate)
        total += candidate.duration_seconds
    return sorted(selected, key=lambda item: item.index)


def write_outputs(args: argparse.Namespace, selected: list[Candidate]) -> None:
    args.output_dir.mkdir(parents=True, exist_ok=True)
    args.wav_dir.mkdir(parents=True, exist_ok=True)
    keep = {candidate.wav_name for candidate in selected}
    for existing in args.wav_dir.glob("*.wav"):
        if existing.name not in keep:
            existing.unlink()

    with args.metadata_path.open("w", encoding="utf-8", newline="") as lj, args.piper_metadata_path.open(
        "w", encoding="utf-8", newline=""
    ) as piper, args.list_path.open("w", encoding="utf-8", newline="\n") as gsv:
        lj_writer = csv.writer(lj, delimiter="|", lineterminator="\n")
        piper_writer = csv.writer(piper, delimiter="|", lineterminator="\n")
        for candidate in selected:
            raw_wav, _ = librosa.load(candidate.source_audio, sr=args.sample_rate, mono=True)
            raw_wav = np.nan_to_num(raw_wav.astype(np.float32))
            normalized = gentle_normalize(
                raw_wav,
                args.sample_rate,
                target_rms_dbfs=args.target_rms_dbfs,
                peak_ceiling_dbfs=args.peak_ceiling_dbfs,
            )
            wav_path = args.wav_dir / candidate.wav_name
            sf.write(wav_path, normalized, args.sample_rate, subtype="PCM_16")
            rel_wav = Path("wavs") / candidate.wav_name
            lj_writer.writerow([rel_wav.as_posix(), candidate.transcript, candidate.transcript])
            piper_writer.writerow([rel_wav.as_posix(), candidate.transcript])
            gsv.write(f"{wav_path.resolve()}|Columbina|en|{candidate.transcript}\n")


def percentile(values: list[float], pct: float) -> float | None:
    if not values:
        return None
    values = sorted(values)
    index = min(len(values) - 1, max(0, round((pct / 100.0) * (len(values) - 1))))
    return round(values[index], 3)


def summarize_selected(selected: list[Candidate]) -> dict:
    durations = [clip.duration_seconds for clip in selected]
    raw_rms = [clip.raw_rms_dbfs for clip in selected]
    raw_peak = [clip.raw_peak_dbfs for clip in selected]
    norm_rms = [clip.normalized_rms_dbfs for clip in selected]
    norm_peak = [clip.normalized_peak_dbfs for clip in selected]
    total_seconds = round(sum(durations), 3)
    return {
        "clips": len(selected),
        "total_seconds": total_seconds,
        "total_minutes": round(total_seconds / 60.0, 2),
        "duration_p50": percentile(durations, 50.0),
        "raw_rms_dbfs_p10_p50_p90": [percentile(raw_rms, p) for p in (10.0, 50.0, 90.0)],
        "raw_peak_dbfs_p10_p50_p90": [percentile(raw_peak, p) for p in (10.0, 50.0, 90.0)],
        "normalized_rms_dbfs_p10_p50_p90": [percentile(norm_rms, p) for p in (10.0, 50.0, 90.0)],
        "normalized_peak_dbfs_p10_p50_p90": [percentile(norm_peak, p) for p in (10.0, 50.0, 90.0)],
        "score_mean": round(statistics.fmean([clip.score for clip in selected]), 2) if selected else None,
    }


def rejection_counts(rejected: list[RejectedClip]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for item in rejected:
        counts[item.reason] = counts.get(item.reason, 0) + 1
    return dict(sorted(counts.items(), key=lambda item: (-item[1], item[0])))


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Build a cleaner v2 GPT-SoVITS dataset from the best Columbina clips.")
    parser.add_argument("--segments", type=Path, default=SEGMENTS_PATH)
    parser.add_argument("--source-ogg-dir", type=Path, default=SOURCE_OGG_DIR)
    parser.add_argument("--output-dir", type=Path, default=OUT_DIR)
    parser.add_argument("--sample-rate", type=int, default=32000)
    parser.add_argument("--target-minutes", type=float, default=30.0)
    parser.add_argument("--min-duration", type=float, default=1.2)
    parser.add_argument("--max-duration", type=float, default=8.0)
    parser.add_argument("--min-text-chars", type=int, default=6)
    parser.add_argument("--max-text-chars", type=int, default=190)
    parser.add_argument("--max-raw-peak-dbfs", type=float, default=-0.35)
    parser.add_argument("--min-raw-peak-dbfs", type=float, default=-16.0)
    parser.add_argument("--max-raw-rms-dbfs", type=float, default=-15.2)
    parser.add_argument("--min-crest-db", type=float, default=7.0)
    parser.add_argument("--max-high-frequency-ratio", type=float, default=0.36)
    parser.add_argument("--max-quiet-fraction", type=float, default=0.28)
    parser.add_argument("--target-rms-dbfs", type=float, default=-24.0)
    parser.add_argument("--peak-ceiling-dbfs", type=float, default=-4.0)
    args = parser.parse_args()
    args.segments = args.segments.resolve()
    args.source_ogg_dir = args.source_ogg_dir.resolve()
    args.output_dir = args.output_dir.resolve()
    args.wav_dir = args.output_dir / "wavs"
    args.metadata_path = args.output_dir / "metadata.csv"
    args.piper_metadata_path = args.output_dir / "metadata_piper.csv"
    args.list_path = args.output_dir / "columbina_v2_clean.list"
    args.report_path = args.output_dir / "dataset_report.json"
    return args


def main() -> int:
    args = parse_args()
    candidates, rejected = build_candidates(args)
    selected = select_candidates(candidates, args.target_minutes)
    write_outputs(args, selected)
    report = {
        "dataset": "gpt_sovits_clean_v2",
        "segments": str(args.segments),
        "source_ogg_dir": str(args.source_ogg_dir),
        "output_dir": str(args.output_dir),
        "wav_dir": str(args.wav_dir),
        "metadata_csv": str(args.metadata_path),
        "metadata_piper_csv": str(args.piper_metadata_path),
        "gpt_sovits_list": str(args.list_path),
        "settings": {
            "sample_rate": args.sample_rate,
            "target_minutes": args.target_minutes,
            "target_rms_dbfs": args.target_rms_dbfs,
            "peak_ceiling_dbfs": args.peak_ceiling_dbfs,
            "max_raw_rms_dbfs": args.max_raw_rms_dbfs,
            "max_raw_peak_dbfs": args.max_raw_peak_dbfs,
            "min_crest_db": args.min_crest_db,
            "max_high_frequency_ratio": args.max_high_frequency_ratio,
        },
        "candidate_count": len(candidates),
        "selected": summarize_selected(selected),
        "rejection_counts": rejection_counts(rejected),
        "selected_examples": [asdict(item) for item in selected[:20]],
        "rejected_examples": [asdict(item) for item in rejected[:40]],
    }
    args.report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps({key: report[key] for key in ("candidate_count", "selected", "rejection_counts")}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
