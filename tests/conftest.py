"""Shared manifest fixtures. Later stories extend the valid manifest."""

from __future__ import annotations

import pytest


def valid_manifest() -> dict:
    return {
        "apiVersion": "drydock.dev/v1",
        "kind": "Device",
        "name": "sample",
        "version": "1.0.0",
        "description": "A sample device",
    }


def write_archive(path: Path, files: dict[str, bytes]) -> None:
    with zipfile.ZipFile(path, "w") as archive:
        for name, content in files.items():
            archive.writestr(name, content)


@pytest.fixture
def manifest() -> dict:
    return valid_manifest()
