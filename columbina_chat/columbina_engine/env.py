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


def resolve_model_profile(profile: str | None = None) -> None:
    """Resolve COLUMBINA_MODEL_PROFILE (or an explicit override) into the
    COLUMBINA_MODEL_PATH / COLUMBINA_LORA_PATH / COLUMBINA_LORA_SCALE env
    vars that model-loading code already reads.

    Call this after argparse has run (so an explicit --model-profile flag
    can win) and before anything reads those three variables. A profile
    named NAME is defined by three env vars: COLUMBINA_PROFILE_NAME_MODEL_PATH,
    _LORA_PATH, and _LORA_SCALE.
    """
    name = (profile or os.environ.get("COLUMBINA_MODEL_PROFILE", "")).strip()
    if not name:
        return
    prefix = f"COLUMBINA_PROFILE_{name}_"
    model_path = os.environ.get(f"{prefix}MODEL_PATH", "").strip()
    if not model_path:
        raise SystemExit(
            f"Unknown model profile {name!r}: no {prefix}MODEL_PATH set in the environment."
        )
    os.environ["COLUMBINA_MODEL_PATH"] = model_path
    lora_path = os.environ.get(f"{prefix}LORA_PATH", "").strip()
    if lora_path:
        os.environ["COLUMBINA_LORA_PATH"] = lora_path
    else:
        os.environ.pop("COLUMBINA_LORA_PATH", None)
    lora_scale = os.environ.get(f"{prefix}LORA_SCALE", "").strip()
    if lora_scale:
        os.environ["COLUMBINA_LORA_SCALE"] = lora_scale
