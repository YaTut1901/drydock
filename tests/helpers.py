"""Build device-package archives for tests."""

from __future__ import annotations

import zipfile
from pathlib import Path


def write_archive(path: Path, files: dict[str, bytes]) -> None:
    with zipfile.ZipFile(path, "w") as archive:
        for name, content in files.items():
            archive.writestr(name, content)
