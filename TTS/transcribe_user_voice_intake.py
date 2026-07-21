from __future__ import annotations

import argparse
import csv
import json
import re
import time
import wave
from pathlib import Path


ROOT = Path(__file__).resolve().parent
INTAKE_DIR = ROOT / "fine_tuning" / "user_voice_intake"
SPEECH_DIR = INTAKE_DIR / "speech"
DEFAULT_INPUT = SPEECH_DIR / "metadata_needs_transcripts.csv"
DEFAULT_OUTPUT = SPEECH_DIR / "metadata_whisper_draft.csv"
DEFAULT_REPORT = SPEECH_DIR / "transcription_report.json"

DEFAULT_PROMPT = (
    "Columbina, Kuutar, Moon Goddess, kuuhenki, kuuvahki, Nod-Krai, "
    "Silvermoon Hall, Fatui, Sandrone, Arlecchino, Dottore, Lauma, Traveler, Paimon."
)


def clean_transcript(text: str) -> str:
    text = text.strip()
    text = re.sub(r"\s+", " ", text)
    text = re.sub(r"^(columbina|the damselette)\s*:\s*", "", text, flags=re.IGNORECASE)
    text = text.replace(" Kuuhenki", " kuuhenki")
    text = text.replace(" Kuuvahki", " kuuvahki")
    text = text.replace(" Nod Krai", " Nod-Krai")
    return text.strip()


def wav_duration(path: Path) -> float:
    with wave.open(str(path), "rb") as handle:
        return handle.getnframes() / float(handle.getframerate())


def read_rows(path: Path) -> list[dict]:
    rows = []
    with path.open("r", encoding="utf-8", newline="") as handle:
        reader = csv.reader(handle, delimiter="|")
        for row in reader:
            if not row:
                continue
            rows.append(
                {
                    "relative_file": row[0],
                    "raw_text": row[1] if len(row) > 1 else "",
                    "normalized_text": row[2] if len(row) > 2 else "",
                }
            )
    return rows


def write_rows(path: Path, rows: list[dict]) -> None:
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, delimiter="|", lineterminator="\n")
        for row in rows:
            writer.writerow([row["relative_file"], row["raw_text"], row["normalized_text"]])


def pick_device(requested: str) -> str:
    if requested != "auto":
        return requested
    try:
        import torch

        return "cuda" if torch.cuda.is_available() else "cpu"
    except Exception:
        return "cpu"


def transcribe(args: argparse.Namespace) -> dict:
    from faster_whisper import WhisperModel

    rows = read_rows(args.input)
    device = pick_device(args.device)
    compute_type = args.compute_type
    if compute_type == "auto":
        compute_type = "float16" if device == "cuda" else "int8"

    model = WhisperModel(args.model, device=device, compute_type=compute_type)
    started = time.perf_counter()
    output_rows = []
    items = []
    for index, row in enumerate(rows, start=1):
        wav_path = (args.root / row["relative_file"]).resolve()
        clip_started = time.perf_counter()
        segments, info = model.transcribe(
            str(wav_path),
            beam_size=args.beam_size,
            language="en",
            vad_filter=False,
            initial_prompt=args.initial_prompt,
            condition_on_previous_text=False,
            temperature=0.0,
        )
        text = clean_transcript(" ".join(segment.text for segment in segments))
        output_rows.append(
            {
                "relative_file": row["relative_file"],
                "raw_text": text,
                "normalized_text": text,
            }
        )
        item = {
            "relative_file": row["relative_file"],
            "duration_seconds": round(wav_duration(wav_path), 3),
            "transcript": text,
            "language_probability": round(float(info.language_probability or 0.0), 4),
            "elapsed_seconds": round(time.perf_counter() - clip_started, 3),
        }
        items.append(item)
        if args.report_every and index % args.report_every == 0:
            print(f"{index}/{len(rows)} clips transcribed")

    write_rows(args.output, output_rows)
    report = {
        "warning": (
            "These are draft ASR transcripts. Review and correct them before using this "
            "metadata for final TTS fine-tuning."
        ),
        "input": str(args.input),
        "output": str(args.output),
        "clip_count": len(output_rows),
        "device": device,
        "compute_type": compute_type,
        "model": args.model,
        "wall_seconds": round(time.perf_counter() - started, 3),
        "items": items,
    }
    args.report.write_text(json.dumps(report, indent=2), encoding="utf-8")
    return report


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Draft-transcribe cleaned user voice intake clips with faster-whisper.")
    parser.add_argument("--input", type=Path, default=DEFAULT_INPUT)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--report", type=Path, default=DEFAULT_REPORT)
    parser.add_argument("--root", type=Path, default=SPEECH_DIR)
    parser.add_argument("--model", default="small.en")
    parser.add_argument("--device", default="auto", choices=["auto", "cuda", "cpu"])
    parser.add_argument("--compute-type", default="auto")
    parser.add_argument("--beam-size", type=int, default=5)
    parser.add_argument("--initial-prompt", default=DEFAULT_PROMPT)
    parser.add_argument("--report-every", type=int, default=25)
    return parser.parse_args()


def main() -> int:
    try:
        report = transcribe(parse_args())
    except Exception as exc:
        print(f"Transcription failed: {type(exc).__name__}: {exc}")
        return 1
    print(json.dumps({key: report[key] for key in report if key != "items"}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
