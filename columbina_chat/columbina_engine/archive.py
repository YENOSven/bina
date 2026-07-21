from __future__ import annotations

import zipfile
from pathlib import Path


EXCLUDED_RELEASE_PARTS = {".env", "__pycache__", ".pytest_cache", ".venv"}
EXCLUDED_SUFFIXES = {".pyc", ".sqlite3", ".sqlite", ".db", ".log", ".zip"}


def safe_extract_zip(zip_path: str | Path, destination: str | Path) -> list[Path]:
    zip_path = Path(zip_path)
    destination = Path(destination).resolve()
    destination.mkdir(parents=True, exist_ok=True)
    extracted = []
    with zipfile.ZipFile(zip_path) as archive:
        for member in archive.infolist():
            target = (destination / member.filename).resolve()
            if destination not in target.parents and target != destination:
                raise ValueError(f"Unsafe zip member path: {member.filename}")
            if member.is_dir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(member) as source, target.open("wb") as handle:
                handle.write(source.read())
            extracted.append(target)
    return extracted


def should_package(path: Path) -> bool:
    parts = set(path.parts)
    if parts & EXCLUDED_RELEASE_PARTS:
        return False
    if path.suffix in EXCLUDED_SUFFIXES:
        return False
    if path.name in {"feedback.jsonl", "columbina.sqlite3", "evaluation_results.jsonl", "evaluation_results.md"}:
        return False
    return True
