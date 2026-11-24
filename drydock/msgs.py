"""Message types from the installed gz.msgs10 protobuf definitions."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from drydock.errors import PackageError

_PROTOS = Path("/usr/share/gz/gz-msgs10/protos")


@lru_cache(maxsize=1)
def known_gz_messages() -> frozenset[str]:
    """Names such as ``gz.msgs.Double_V`` declared by the installed gz.msgs10."""

    if not _PROTOS.is_dir():
        raise PackageError("gz.msgs10 is not installed")
    names: set[str] = set()
    for proto in _PROTOS.rglob("*.proto"):
        for line in proto.read_text(encoding="utf-8", errors="replace").splitlines():
            stripped = line.strip()
            if not stripped.startswith("message "):
                continue
            parts = stripped.split()
            if len(parts) >= 2:
                names.add(f"gz.msgs.{parts[1]}")
    if not names:
        raise PackageError("gz.msgs10 does not declare any message types")
    return frozenset(names)
