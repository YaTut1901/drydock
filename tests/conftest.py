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


@pytest.fixture
def bus_manifest(manifest: dict) -> dict:
    manifest["bus"] = {
        "type": "i2c",
        "addresses": [0x68, 0x69],
        "default_address": 0x68,
    }
    manifest["registers"] = {"size": 16}
    manifest["driver"] = {"kconfig": "driver/kconfig", "i2c_name": "sample"}
    return manifest
