"""Open a ``.ddpkg`` archive, check it, and unpack it into the cache."""

from __future__ import annotations

import os
import posixpath
import shutil
import stat
import tempfile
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
    whose root contains ``device.yaml`` is accepted. Every entry must stay
    inside the archive: an absolute path, a ``..`` segment, or a symlink that
    points outside is rejected.
    """

    archive_path = Path(path)
    if archive_path.suffix != ".ddpkg":
        raise PackageError(f"{archive_path} is not a .ddpkg archive")
    if not archive_path.is_file() or not zipfile.is_zipfile(archive_path):
        raise PackageError(f"{archive_path} is not a zip archive")
    try:
        with zipfile.ZipFile(archive_path) as archive:
            _reject_escaping_entries(archive)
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


def default_cache_root() -> Path:
    """Cache root from the specification: ``~/.cache/drydock``."""

    return Path.home() / ".cache" / "drydock"


def unpack_package(path: str | Path, cache_root: Path | None = None) -> DevicePackage:
    """Check ``path`` and unpack it to ``<cache>/packages/<name>-<version>``.

    An existing directory for the same name and version is replaced entirely.
    A package that fails the check does not change the cache.
    """

    archive_path = Path(path)
    package = load_package(archive_path)
    if not _is_cache_name(package.name):
        raise PackageError(f"name {package.name!r} cannot be used as a cache directory")
    root = Path(cache_root) if cache_root is not None else default_cache_root()
    destination = root / "packages" / f"{package.name}-{package.version}"
    _extract_replacing(archive_path, destination)
    return package


def entry_name_is_inside(name: str) -> bool:
    """True when a zip entry name cannot leave the archive root."""

    if name == "" or "\\" in name:
        return False
    if name.startswith("/"):
        return False
    return ".." not in posixpath.normpath(name).split("/")


def _is_cache_name(name: str) -> bool:
    return name not in ("", ".", "..") and "/" not in name and "\\" not in name and ".." not in name


def _reject_escaping_entries(archive: zipfile.ZipFile) -> None:
    for info in archive.infolist():
        if not entry_name_is_inside(info.filename):
            raise PackageError(f"archive entry {info.filename!r} is outside the package")
        if not _is_symlink(info):
            continue
        target = archive.read(info).decode("utf-8", "surrogateescape")
        if _symlink_escapes(info.filename, target):
            raise PackageError(f"symlink {info.filename!r} points outside the package")


def _is_symlink(info: zipfile.ZipInfo) -> bool:
    mode = info.external_attr >> 16
    return stat.S_ISLNK(mode)


def _symlink_escapes(entry: str, target: str) -> bool:
    if target == "" or target.startswith("/") or "\\" in target:
        return True
    parent = posixpath.dirname(entry.rstrip("/"))
    resolved = posixpath.normpath(posixpath.join(parent, target))
    return resolved == ".." or resolved.startswith("../") or resolved.startswith("/")


def _extract_replacing(archive_path: Path, destination: Path) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=f".{destination.name}.", dir=destination.parent))
    try:
        with zipfile.ZipFile(archive_path) as archive:
            for info in archive.infolist():
                _extract_entry(archive, info, staging)
        if destination.exists():
            shutil.rmtree(destination)
        os.rename(staging, destination)
    except Exception:
        shutil.rmtree(staging, ignore_errors=True)
        raise


def _extract_entry(archive: zipfile.ZipFile, info: zipfile.ZipInfo, root: Path) -> None:
    target = root / info.filename
    if info.filename.endswith("/"):
        target.mkdir(parents=True, exist_ok=True)
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    if _is_symlink(info):
        link = archive.read(info).decode("utf-8", "surrogateescape")
        target.symlink_to(link)
        return
    target.write_bytes(archive.read(info))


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
