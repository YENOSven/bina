from __future__ import annotations

import argparse
import hashlib
import json
import re
import time
from pathlib import Path

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry


ROOT = Path(__file__).resolve().parent
INVENTORY_DIR = ROOT / "fine_tuning" / "source_inventory"
DEFAULT_MANIFEST = INVENTORY_DIR / "columbina_voice_source_manifest.json"
DEFAULT_SEGMENTS = INVENTORY_DIR / "columbina_voice_segments.jsonl"
DEFAULT_OUTPUT = ROOT / "fine_tuning" / "gpt_sovits_v3_sources"


def slugify(title: str) -> str:
    value = re.sub(r"^File:", "", title, flags=re.IGNORECASE)
    value = re.sub(r"\.ogg$", "", value, flags=re.IGNORECASE).lower()
    value = re.sub(r"[^a-z0-9]+", "_", value).strip("_")
    return value[:112] or "columbina_clip"


def read_jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def media_by_title(manifest: dict) -> dict[str, dict]:
    media: dict[str, dict] = {}
    for page in manifest.get("pages", []):
        for item in page.get("media", []):
            title = str(item.get("title") or "").strip()
            if title and item.get("direct_url"):
                media.setdefault(title, item)
    return media


def session_with_retries() -> requests.Session:
    retry = Retry(
        total=4,
        connect=4,
        read=4,
        backoff_factor=0.4,
        status_forcelist=(429, 500, 502, 503, 504),
        allowed_methods=frozenset({"GET"}),
    )
    session = requests.Session()
    session.headers.update({"User-Agent": "ColumbinaLocalVoiceDataset/3.0"})
    session.mount("https://", HTTPAdapter(max_retries=retry))
    return session


def unique_output_name(title: str, used_names: dict[str, str]) -> str:
    slug = slugify(title)
    existing_title = used_names.get(slug)
    if existing_title is not None and existing_title != title:
        suffix = hashlib.sha1(title.encode("utf-8")).hexdigest()[:8]
        slug = f"{slug[:103]}_{suffix}"
    used_names[slug] = title
    return f"{slug}.ogg"


def main() -> int:
    parser = argparse.ArgumentParser(description="Download the reviewed Columbina voice corpus with provenance hashes.")
    parser.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST)
    parser.add_argument("--segments", type=Path, default=DEFAULT_SEGMENTS)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--delay", type=float, default=0.03)
    parser.add_argument("--limit", type=int, default=0)
    args = parser.parse_args()

    manifest_path = args.manifest.resolve()
    segments_path = args.segments.resolve()
    output_dir = args.output_dir.resolve()
    audio_dir = output_dir / "audio"
    audio_dir.mkdir(parents=True, exist_ok=True)

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    segments = read_jsonl(segments_path)
    media = media_by_title(manifest)
    requested_titles = sorted({str(item.get("title") or "").strip() for item in segments if item.get("title")})
    if args.limit > 0:
        requested_titles = requested_titles[: args.limit]

    session = session_with_retries()
    used_names: dict[str, str] = {}
    hash_owner: dict[str, str] = {}
    records: list[dict] = []
    downloaded = 0
    reused = 0
    failures = 0
    duplicates = 0

    for index, title in enumerate(requested_titles, 1):
        item = media.get(title)
        if item is None:
            records.append({"title": title, "status": "missing_manifest_media"})
            failures += 1
            continue
        filename = unique_output_name(title, used_names)
        path = audio_dir / filename
        try:
            if path.exists() and path.stat().st_size >= 1024:
                payload = path.read_bytes()
                reused += 1
                status = "cached"
            else:
                response = session.get(str(item["direct_url"]), timeout=(15, 60))
                response.raise_for_status()
                payload = response.content
                if len(payload) < 1024:
                    raise RuntimeError(f"download was only {len(payload)} bytes")
                path.write_bytes(payload)
                downloaded += 1
                status = "downloaded"
            digest = hashlib.sha256(payload).hexdigest()
            duplicate_of = hash_owner.get(digest)
            if duplicate_of is None:
                hash_owner[digest] = filename
            else:
                duplicates += 1
            records.append(
                {
                    "title": title,
                    "filename": filename,
                    "path": str(path),
                    "source_page": item.get("file_page_url"),
                    "direct_url": item.get("direct_url"),
                    "source_size": item.get("size"),
                    "downloaded_size": len(payload),
                    "sha256": digest,
                    "duplicate_of": duplicate_of,
                    "status": status,
                }
            )
        except Exception as exc:
            failures += 1
            records.append({"title": title, "filename": filename, "status": "failed", "error": str(exc)})
        if index % 50 == 0 or index == len(requested_titles):
            print(f"Sources {index}/{len(requested_titles)} downloaded={downloaded} cached={reused} failed={failures}")
        if args.delay > 0:
            time.sleep(args.delay)

    report = {
        "dataset": "gpt_sovits_v3_sources",
        "manifest": str(manifest_path),
        "segments": str(segments_path),
        "audio_dir": str(audio_dir),
        "requested": len(requested_titles),
        "downloaded": downloaded,
        "cached": reused,
        "failed": failures,
        "exact_audio_duplicates": duplicates,
        "unique_audio_hashes": len(hash_owner),
        "records": records,
    }
    report_path = output_dir / "source_provenance.json"
    report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps({key: report[key] for key in report if key != "records"}, indent=2))
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
