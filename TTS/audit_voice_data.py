from __future__ import annotations

import argparse
import json
from dataclasses import asdict, dataclass
from pathlib import Path

import librosa
import numpy as np
import soundfile as sf


ROOT = Path(__file__).resolve().parent
DEFAULT_SOURCE = ROOT / "fine_tuning" / "raw_audio"
DEFAULT_OUTPUT = ROOT / "fine_tuning" / "voice_data_inventory.json"
AUDIO_EXTENSIONS = {".wav", ".mp3", ".flac", ".ogg", ".m4a", ".aac", ".opus"}


@dataclass
class AudioFile:
    path: str
    duration_seconds: float
    sample_rate: int | None
    channels: int | None
    warning: str | None


def audio_paths(source: Path, recursive: bool) -> list[Path]:
    if source.is_file():
        return [source] if source.suffix.lower() in AUDIO_EXTENSIONS else []
    pattern = "**/*" if recursive else "*"
    return sorted(path for path in source.glob(pattern) if path.is_file() and path.suffix.lower() in AUDIO_EXTENSIONS)


def duration_info(path: Path) -> tuple[float, int | None, int | None, str | None]:
    try:
        info = sf.info(str(path))
        return float(info.duration), int(info.samplerate), int(info.channels), None
    except Exception:
        pass

    try:
        duration = float(librosa.get_duration(path=str(path)))
        return duration, None, None, None
    except Exception as exc:
        return 0.0, None, None, f"{type(exc).__name__}: {exc}"


def classify_minutes(minutes: float) -> str:
    if minutes < 30:
        return "not_enough_for_finetune"
    if minutes < 120:
        return "basic_lora_candidate"
    if minutes < 300:
        return "good_lora_candidate"
    if minutes <= 600:
        return "strong_lora_candidate"
    return "large_dataset"


def build_report(source: Path, recursive: bool) -> dict:
    files = []
    for path in audio_paths(source, recursive):
        duration, sample_rate, channels, error = duration_info(path)
        warning = error
        if not warning and duration < 3.0:
            warning = "too_short_for_tts_segment"
        elif not warning and duration > 30.0:
            warning = "long_file_should_be_segmented_to_3_10s_clips"
        files.append(
            AudioFile(
                path=str(path),
                duration_seconds=round(duration, 3),
                sample_rate=sample_rate,
                channels=channels,
                warning=warning,
            )
        )

    durations = np.asarray([item.duration_seconds for item in files], dtype=np.float64)
    total_seconds = float(np.sum(durations)) if durations.size else 0.0
    total_minutes = total_seconds / 60.0
    ready_segments = [
        item
        for item in files
        if 3.0 <= item.duration_seconds <= 10.0 and not item.warning
    ]
    long_files = [item for item in files if item.duration_seconds > 30.0]

    return {
        "source": str(source),
        "recursive": recursive,
        "file_count": len(files),
        "total_seconds": round(total_seconds, 3),
        "total_minutes": round(total_minutes, 3),
        "readiness": classify_minutes(total_minutes),
        "ready_segment_count": len(ready_segments),
        "long_file_count": len(long_files),
        "recommendation": recommendation(total_minutes, len(ready_segments), len(long_files)),
        "files": [asdict(item) for item in files],
    }


def recommendation(total_minutes: float, ready_segment_count: int, long_file_count: int) -> str:
    if total_minutes < 30:
        return "Collect at least 30 minutes of clean, single-speaker Columbina audio before LoRA fine-tuning."
    if ready_segment_count < 100 or long_file_count:
        return "There is enough raw duration to start, but it should be segmented into accurate 3-10 second transcript pairs."
    if total_minutes < 120:
        return "Enough for a first LoRA experiment. Expect improvement, but not production consistency yet."
    if total_minutes < 300:
        return "Good LoRA range. Clean transcripts and varied emotion will matter more than adding weak clips."
    return "Strong LoRA range. Keep the best 5-10 hours rather than training on noisy or duplicated audio."


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Audit Columbina voice data for TTS fine-tuning readiness.")
    parser.add_argument("--source", type=Path, default=DEFAULT_SOURCE)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--no-recursive", action="store_true")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    source = args.source.resolve()
    if not source.exists():
        print(f"Source does not exist yet: {source}")
        print("Create it and place raw Columbina audio files there.")
        return 1

    report = build_report(source, recursive=not args.no_recursive)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps({key: report[key] for key in report if key != "files"}, indent=2))
    print(f"Inventory: {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
