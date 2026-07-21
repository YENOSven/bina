from __future__ import annotations

import os
from pathlib import Path


def env_file_candidates(project_root: Path | None = None) -> list[Path]:
    root = project_root or Path(__file__).resolve().parents[1]
    candidates = [
        root.parent / ".env",
        root / ".env",
    ]
    unique: list[Path] = []
    seen: set[Path] = set()
    for path in candidates:
        resolved = path.resolve()
        if resolved not in seen:
            unique.append(path)
            seen.add(resolved)
    return unique


def load_project_env(project_root: Path | None = None) -> Path | None:
    root = project_root or Path(__file__).resolve().parents[1]
    loaded: Path | None = None
    for path in env_file_candidates(root):
        if not path.exists():
            continue
        _load_env_file_without_dependency(path)
        loaded = loaded or path
    return loaded


def _load_env_file_without_dependency(path: Path) -> None:
    values: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        values[key.strip()] = value.strip().strip('"').strip("'")
    for key, value in values.items():
        os.environ.setdefault(key, value)
