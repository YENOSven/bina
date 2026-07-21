from __future__ import annotations

import argparse
import csv
import json
import math
import re
from dataclasses import asdict, dataclass
from pathlib import Path

import librosa
import numpy as np
import pyloudnorm as pyln
import soundfile as sf


ROOT = Path(__file__).resolve().parent
OUT_DIR = ROOT / "fine_tuning" / "user_voice_intake"
SPEECH_DIR = OUT_DIR / "speech" / "wavs"
SINGING_DIR = OUT_DIR / "singing_holdout" / "wavs"
SPEECH_METADATA = OUT_DIR / "speech" / "metadata_needs_transcripts.csv"
SINGING_METADATA = OUT_DIR / "singing_holdout" / "metadata_needs_transcripts.csv"
REPORT_PATH = OUT_DIR / "intake_report.json"

DEFAULT_SOURCES = [
    Path(r"C:\Users\alanl\Downloads\Columbina voicelines-2.wav"),
    Path(r"C:\Users\alanl\Downloads\Columbina voicelines.mp3"),
    Path(r"C:\Users\alanl\Downloads\Columbina singing.mp3"),
]


@dataclass
class SourceReport:
    path: str
    bucket: str
    source_duration_seconds: float
    source_sample_rate: int
    output_clip_count: int
    output_seconds: float
    rejected_count: int
    note: str


@dataclass
class ClipReport:
    file: str
    source: str
    bucket: str
    start_seconds: float
    end_seconds: float
    duration_seconds: float
    peak: float
    rms_dbfs: float
    integrated_lufs: float | None
    quiet_fraction: float
    clipped_fraction: float


def slugify(value: str) -> str:
    value = value.lower()
    value = re.sub(r"[^a-z0-9]+", "_", value).strip("_")
    return value[:72] or "audio"


def dbfs(value: float) -> float:
    return 20.0 * math.log10(max(float(value), 1.0e-8))


def integrated_lufs(wav: np.ndarray, sr: int) -> float | None:
    if wav.size < sr:
        return None
    try:
        meter = pyln.Meter(sr)
        value = float(meter.integrated_loudness(wav.astype(np.float64)))
    except Exception:
        return None
    return value if math.isfinite(value) else None


def normalize_audio(wav: np.ndarray, sr: int, target_lufs: float) -> np.ndarray:
    wav = np.asarray(wav, dtype=np.float32)
    wav = np.nan_to_num(wav)
    if wav.size == 0:
        return wav
    wav = wav - float(np.mean(wav))
    loudness = integrated_lufs(wav, sr)
    if loudness is not None:
        try:
            wav = pyln.normalize.loudness(wav.astype(np.float64), loudness, target_lufs)
            wav = np.asarray(wav, dtype=np.float32)
        except Exception:
            pass
    peak = float(np.max(np.abs(wav))) if wav.size else 0.0
    if peak > 0.98:
        wav = wav * (0.98 / peak)
    fade = min(int(sr * 0.012), wav.size // 5)
    if fade > 0:
        ramp = np.linspace(0.0, 1.0, fade, dtype=np.float32)
        wav[:fade] *= ramp
        wav[-fade:] *= ramp[::-1]
    return np.clip(wav, -0.98, 0.98).astype(np.float32)


def frame_rms(wav: np.ndarray, sr: int) -> np.ndarray:
    frame_length = max(int(sr * 0.05), 1)
    hop_length = max(int(sr * 0.025), 1)
    rms = librosa.feature.rms(y=wav, frame_length=frame_length, hop_length=hop_length, center=False)[0]
    return rms.astype(np.float32) if rms.size else np.asarray([0.0], dtype=np.float32)


def clip_metrics(wav: np.ndarray, sr: int) -> dict:
    peak = float(np.max(np.abs(wav))) if wav.size else 0.0
    rms = float(np.sqrt(np.mean(np.square(wav)))) if wav.size else 0.0
    frames = np.asarray([dbfs(value) for value in frame_rms(wav, sr)], dtype=np.float32)
    return {
        "peak": round(peak, 5),
        "rms_dbfs": round(dbfs(rms), 2),
        "integrated_lufs": (
            round(value, 2)
            if (value := integrated_lufs(wav, sr)) is not None
            else None
        ),
        "quiet_fraction": round(float(np.mean(frames < -45.0)) if frames.size else 1.0, 5),
        "clipped_fraction": round(float(np.mean(np.abs(wav) >= 0.98)) if wav.size else 0.0, 8),
    }


def split_chunks(
    wav: np.ndarray,
    sr: int,
    *,
    top_db: float,
    min_duration: float,
    max_duration: float,
    max_gap: float,
    pad_seconds: float,
) -> tuple[list[tuple[int, int]], int]:
    intervals = librosa.effects.split(wav, top_db=top_db, frame_length=2048, hop_length=512)
    pad = int(pad_seconds * sr)
    min_samples = int(min_duration * sr)
    max_samples = int(max_duration * sr)
    max_gap_samples = int(max_gap * sr)
    chunks: list[tuple[int, int]] = []
    rejected = 0
    current_start: int | None = None
    current_end: int | None = None

    def flush() -> None:
        nonlocal current_start, current_end, rejected
        if current_start is None or current_end is None:
            return
        start = max(0, current_start - pad)
        end = min(len(wav), current_end + pad)
        duration = end - start
        if duration < min_samples:
            rejected += 1
        elif duration <= max_samples:
            chunks.append((start, end))
        else:
            step = max_samples
            cursor = start
            while cursor < end:
                part_end = min(end, cursor + step)
                if part_end - cursor >= min_samples:
                    chunks.append((cursor, part_end))
                else:
                    rejected += 1
                cursor = part_end
        current_start = None
        current_end = None

    for start, end in intervals:
        if current_start is None:
            current_start = int(start)
            current_end = int(end)
            continue
        assert current_end is not None
        gap = int(start) - current_end
        proposed_duration = int(end) - current_start
        if gap <= max_gap_samples and proposed_duration <= max_samples:
            current_end = int(end)
        else:
            flush()
            current_start = int(start)
            current_end = int(end)
    flush()
    return chunks, rejected


def bucket_for(path: Path) -> str:
    return "singing_holdout" if "sing" in path.name.lower() else "speech"


def prepare_source(path: Path, args: argparse.Namespace) -> tuple[SourceReport, list[ClipReport]]:
    wav, sr = librosa.load(str(path), sr=args.sample_rate, mono=True)
    wav = np.nan_to_num(wav.astype(np.float32))
    bucket = bucket_for(path)
    out_dir = SINGING_DIR if bucket == "singing_holdout" else SPEECH_DIR
    out_dir.mkdir(parents=True, exist_ok=True)

    min_duration = args.singing_min_duration if bucket == "singing_holdout" else args.min_duration
    max_duration = args.singing_max_duration if bucket == "singing_holdout" else args.max_duration
    chunks, rejected = split_chunks(
        wav,
        sr,
        top_db=args.top_db,
        min_duration=min_duration,
        max_duration=max_duration,
        max_gap=args.max_gap,
        pad_seconds=args.pad_seconds,
    )

    base = slugify(path.stem)
    reports: list[ClipReport] = []
    for index, (start, end) in enumerate(chunks, start=1):
        clip = normalize_audio(wav[start:end], sr, args.target_lufs)
        duration = float(len(clip) / sr) if sr else 0.0
        metrics = clip_metrics(clip, sr)
        filename = f"{base}_{index:04d}.wav"
        output = out_dir / filename
        sf.write(output, clip, sr, subtype="PCM_16")
        reports.append(
            ClipReport(
                file=str(output),
                source=str(path),
                bucket=bucket,
                start_seconds=round(start / sr, 3),
                end_seconds=round(end / sr, 3),
                duration_seconds=round(duration, 3),
                peak=float(metrics["peak"]),
                rms_dbfs=float(metrics["rms_dbfs"]),
                integrated_lufs=metrics["integrated_lufs"],
                quiet_fraction=float(metrics["quiet_fraction"]),
                clipped_fraction=float(metrics["clipped_fraction"]),
            )
        )

    note = (
        "Keep separate from normal speech TTS training unless you intentionally want singing behavior."
        if bucket == "singing_holdout"
        else "Usable only after accurate transcripts are added and duplicates are removed."
    )
    return (
        SourceReport(
            path=str(path),
            bucket=bucket,
            source_duration_seconds=round(float(len(wav) / sr), 3),
            source_sample_rate=sr,
            output_clip_count=len(reports),
            output_seconds=round(sum(item.duration_seconds for item in reports), 3),
            rejected_count=rejected,
            note=note,
        ),
        reports,
    )


def write_metadata(path: Path, clips: list[ClipReport], root: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, delimiter="|", lineterminator="\n")
        for clip in clips:
            rel = Path(clip.file).relative_to(root)
            writer.writerow([str(rel).replace("\\", "/"), "", ""])


def clear_outputs() -> None:
    for folder in [SPEECH_DIR, SINGING_DIR]:
        if not folder.exists():
            continue
        for path in folder.glob("*.wav"):
            path.unlink()


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Clean and segment user-provided Columbina audio for review.")
    parser.add_argument("--source", type=Path, action="append", default=None)
    parser.add_argument("--sample-rate", type=int, default=22050)
    parser.add_argument("--target-lufs", type=float, default=-23.0)
    parser.add_argument("--top-db", type=float, default=32.0)
    parser.add_argument("--min-duration", type=float, default=1.0)
    parser.add_argument("--max-duration", type=float, default=13.0)
    parser.add_argument("--singing-min-duration", type=float, default=2.0)
    parser.add_argument("--singing-max-duration", type=float, default=18.0)
    parser.add_argument("--max-gap", type=float, default=0.45)
    parser.add_argument("--pad-seconds", type=float, default=0.06)
    parser.add_argument("--keep-existing", action="store_true")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    sources = args.source or DEFAULT_SOURCES
    if not args.keep_existing:
        clear_outputs()

    source_reports: list[SourceReport] = []
    all_clips: list[ClipReport] = []
    for source in sources:
        source = source.resolve()
        if not source.exists():
            print(f"Missing source: {source}")
            continue
        report, clips = prepare_source(source, args)
        source_reports.append(report)
        all_clips.extend(clips)

    speech_clips = [clip for clip in all_clips if clip.bucket == "speech"]
    singing_clips = [clip for clip in all_clips if clip.bucket == "singing_holdout"]
    write_metadata(SPEECH_METADATA, speech_clips, OUT_DIR / "speech")
    write_metadata(SINGING_METADATA, singing_clips, OUT_DIR / "singing_holdout")

    payload = {
        "output_dir": str(OUT_DIR),
        "speech_metadata": str(SPEECH_METADATA),
        "singing_metadata": str(SINGING_METADATA),
        "speech_clip_count": len(speech_clips),
        "speech_minutes": round(sum(item.duration_seconds for item in speech_clips) / 60.0, 3),
        "singing_clip_count": len(singing_clips),
        "singing_minutes": round(sum(item.duration_seconds for item in singing_clips) / 60.0, 3),
        "sources": [asdict(item) for item in source_reports],
        "clips": [asdict(item) for item in all_clips],
    }
    REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
    REPORT_PATH.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    print(json.dumps({key: payload[key] for key in payload if key != "clips"}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
