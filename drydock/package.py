"""Open a ``.ddpkg`` archive and check the general manifest fields."""

from __future__ import annotations

import zipfile
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from drydock.errors import PackageError
from drydock.semver import is_semver

API_VERSION = "drydock.dev/v1"
KIND = "Device"


@dataclass(frozen=True)
class DevicePackage:
    """The parts of a device package other drydock code can rely on.

    Later stories fill in the bus, registers, scene, driver, and stream.
    """

    api_version: str
    kind: str
    name: str
    version: str
    description: str | None


def validate_manifest(data: Mapping[str, Any]) -> DevicePackage:
    """Check general manifest fields. ``data`` is an already parsed mapping."""

    if not isinstance(data, Mapping):
        raise PackageError("device.yaml must be a mapping")
    api_version = _require_string(data, "apiVersion")
    if api_version != API_VERSION:
        raise PackageError(f"unsupported apiVersion {api_version!r}; expected {API_VERSION}")
    kind = _require_string(data, "kind")
    if kind != KIND:
        raise PackageError(f"unsupported kind {kind!r}; expected {KIND}")
    name = _require_string(data, "name")
    if name == "":
        raise PackageError("name must not be empty")
    version = _require_string(data, "version")
    if not is_semver(version):
        raise PackageError(f"version {version!r} is not a semantic version")
    description = _optional_string(data, "description")
    return DevicePackage(
        api_version=api_version,
        kind=kind,
        name=name,
        version=version,
        description=description,
    )


def load_package(path: str | Path) -> DevicePackage:
    """Open a ``.ddpkg`` archive and return its checked manifest.

    The archive is not unpacked. Only a zip whose name ends in ``.ddpkg`` and
    whose root contains ``device.yaml`` is accepted.
    """

    archive_path = Path(path)
    if archive_path.suffix != ".ddpkg":
        raise PackageError(f"{archive_path} is not a .ddpkg archive")
    if not archive_path.is_file() or not zipfile.is_zipfile(archive_path):
        raise PackageError(f"{archive_path} is not a zip archive")
    try:
        with zipfile.ZipFile(archive_path) as archive:
            try:
                raw = archive.read("device.yaml")
            except KeyError:
                raise PackageError("device.yaml must be at the root of the archive") from None
    except zipfile.BadZipFile as exc:
        raise PackageError(f"{archive_path} is not a zip archive") from exc
    try:
        data = yaml.safe_load(raw)
    except yaml.YAMLError as exc:
        raise PackageError(f"device.yaml is not valid YAML: {exc}") from exc
    return validate_manifest(data)


def _require_string(data: Mapping[str, Any], field: str) -> str:
    if field not in data or data[field] is None:
        raise PackageError(f"{field} is required")
    value = data[field]
    if not isinstance(value, str):
        raise PackageError(f"{field} must be a string")
    return value


def _optional_string(data: Mapping[str, Any], field: str) -> str | None:
    if field not in data or data[field] is None:
        return None
    value = data[field]
    if not isinstance(value, str):
        raise PackageError(f"{field} must be a string")
    return value
