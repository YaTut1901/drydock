"""Facade for checking and unpacking a device package."""

from __future__ import annotations

from pathlib import Path

import yaml

from drydock.archive import cache_name, default_cache_root, entry_name_is_inside, extract_replacing, read_manifest
from drydock.errors import PackageError
from drydock.manifest import require_archive_files, validate_manifest
from drydock.model import DevicePackage

__all__ = [
    "DevicePackage",
    "default_cache_root",
    "entry_name_is_inside",
    "load_package",
    "unpack_package",
    "validate_manifest",
]


def load_package(path: str | Path) -> DevicePackage:
    """Open a ``.ddpkg`` archive and return its checked manifest.

    The archive is not unpacked. Only a zip whose name ends in ``.ddpkg`` and
    whose root contains ``device.yaml`` is accepted. Every entry must stay
    inside the archive: an absolute path, a ``..`` segment, or a symlink that
    points outside is rejected.
    """

    archive_path = Path(path)
    raw, names = read_manifest(archive_path)
    try:
        data = yaml.safe_load(raw)
    except yaml.YAMLError as exc:
        raise PackageError(f"device.yaml is not valid YAML: {exc}") from exc
    package = validate_manifest(data)
    require_archive_files(package, names)
    return package


def unpack_package(path: str | Path, cache_root: Path | None = None) -> DevicePackage:
    """Check ``path`` and unpack it to ``<cache>/packages/<name>-<version>``.

    An existing directory for the same name and version is replaced entirely.
    A package that fails the check does not change the cache.
    """

    archive_path = Path(path)
    package = load_package(archive_path)
    root = Path(cache_root) if cache_root is not None else default_cache_root()
    destination = root / "packages" / f"{cache_name(package.name)}-{package.version}"
    extract_replacing(archive_path, destination)
    return package
