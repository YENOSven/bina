from __future__ import annotations

import zipfile
import sys
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from columbina_engine.archive import should_package

OUT = PROJECT_ROOT / "dist" / "columbina_release.zip"


def main() -> int:
    OUT.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(OUT, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for path in PROJECT_ROOT.rglob("*"):
            if path == OUT or not path.is_file():
                continue
            relative = path.relative_to(PROJECT_ROOT)
            if should_package(relative):
                archive.write(path, relative.as_posix())
    print(f"Wrote {OUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
