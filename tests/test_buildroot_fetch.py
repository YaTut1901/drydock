"""Fetching a pinned Buildroot tree into the cache."""

import hashlib
import io
import tarfile
from pathlib import Path

import pytest

from drydock.buildroot import Release, download_dir, ensure_buildroot, make_env
from drydock.errors import PackageError


def _archive(directory: Path) -> tuple[Path, str]:
    blob = io.BytesIO()
    with tarfile.open(fileobj=blob, mode="w:gz") as archive:
        payload = tarfile.TarInfo("buildroot-test/Makefile")
        content = b"all:\n\t@echo ok\n"
        payload.size = len(content)
        archive.addfile(payload, io.BytesIO(content))
    raw = blob.getvalue()
    path = directory / "buildroot-test.tar.gz"
    path.write_bytes(raw)
    return path, hashlib.sha256(raw).hexdigest()


def test_s4_the_tree_is_downloaded_once(tmp_path: Path):
    archive, digest = _archive(tmp_path)
    releases = {"test": Release(archive.as_uri(), digest)}
    cache = tmp_path / "cache"

    first = ensure_buildroot("test", cache, releases)
    assert (first / "Makefile").read_bytes().startswith(b"all:")
    assert first == cache / "buildroot" / "test"

    archive.unlink()
    second = ensure_buildroot("test", cache, releases)
    assert second == first
    assert (second / "Makefile").is_file()


def test_s5_a_bad_checksum_does_not_create_the_tree(tmp_path: Path):
    archive, digest = _archive(tmp_path)
    releases = {"test": Release(archive.as_uri(), "0" * 64)}
    cache = tmp_path / "cache"

    with pytest.raises(PackageError, match="checksum"):
        ensure_buildroot("test", cache, releases)

    assert not (cache / "buildroot" / "test").exists()
    assert digest != "0" * 64


def test_s6_download_directory_is_shared(tmp_path: Path):
    archive, digest = _archive(tmp_path)
    releases = {"test": Release(archive.as_uri(), digest)}
    cache = tmp_path / "cache"

    ensure_buildroot("test", cache, releases)

    assert download_dir(cache).is_dir()
    assert make_env(cache) == {"BR2_DL_DIR": str(cache / "dl")}
