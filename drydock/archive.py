"""Open a device-package zip and replace its directory in the cache."""

from __future__ import annotations

import os
import posixpath
import shutil
import stat
import tempfile
import zipfile
from pathlib import Path

from drydock.errors import PackageError


def default_cache_root() -> Path:
    """Cache root from the specification: ``~/.cache/drydock``."""

    return Path.home() / ".cache" / "drydock"


def entry_name_is_inside(name: str) -> bool:
    """True when a zip entry name cannot leave the archive root."""

    if name == "" or "\\" in name:
        return False
    if name.startswith("/"):
        return False
    return ".." not in posixpath.normpath(name).split("/")


def read_manifest(path: Path) -> tuple[bytes, set[str]]:
    """Return ``device.yaml`` bytes and the normalized names of every entry.

    Rejects an archive that is not a ``.ddpkg`` zip, has no root manifest, or
    contains an entry that escapes the archive.
    """

    if path.suffix != ".ddpkg":
        raise PackageError(f"{path} is not a .ddpkg archive")
    if not path.is_file() or not zipfile.is_zipfile(path):
        raise PackageError(f"{path} is not a zip archive")
    try:
        with zipfile.ZipFile(path) as archive:
            _reject_escaping_entries(archive)
            names = {_entry_name(info.filename) for info in archive.infolist()}
            manifest = _manifest_entry(archive)
            raw = archive.read(manifest)
    except zipfile.BadZipFile as exc:
        raise PackageError(f"{path} is not a zip archive") from exc
    return raw, names


def cache_name(name: str) -> str:
    """Package name safe to use as a single directory inside the cache."""

    if name in ("", ".", "..") or "/" in name or "\\" in name or ".." in name:
        raise PackageError(f"name {name!r} cannot be used as a cache directory")
    return name


def extract_replacing(archive_path: Path, destination: Path) -> None:
    """Replace ``destination`` with the archive contents.

    The previous directory stays in place until the new tree is fully extracted.
    """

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


def _extract_entry(archive: zipfile.ZipFile, info: zipfile.ZipInfo, root: Path) -> None:
    name = _entry_name(info.filename)
    if name == "":
        return
    target = root / name
    if name.endswith("/"):
        target.mkdir(parents=True, exist_ok=True)
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    if _is_symlink(info):
        link = archive.read(info).decode("utf-8", "surrogateescape")
        target.symlink_to(link)
        return
    target.write_bytes(archive.read(info))


def _entry_name(name: str) -> str:
    while name.startswith("./"):
        name = name[2:]
    return name


def _manifest_entry(archive: zipfile.ZipFile) -> zipfile.ZipInfo:
    for info in archive.infolist():
        if _entry_name(info.filename) == "device.yaml" and not info.filename.endswith("/"):
            return info
    raise PackageError("device.yaml must be at the root of the archive")
