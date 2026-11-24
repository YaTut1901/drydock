"""Archive-level checks for opening and unpacking a device package."""

import stat
import zipfile
from pathlib import Path

import pytest

from drydock.errors import PackageError
from drydock.package import load_package, unpack_package
from tests.helpers import write_archive

MANIFEST = b"""\
apiVersion: drydock.dev/v1
kind: Device
name: sample
version: 1.0.0
description: A sample device
scene:
  module: sample
stream:
  type: video/capture
  format:
    pixel: rgb8
    width: 640
    height: 480
    fps: 30
"""


def test_load_package_reads_general_fields(tmp_path: Path):
    archive = tmp_path / "sample-1.0.0.ddpkg"
    write_archive(
        archive,
        {"device.yaml": MANIFEST, "scene/sample.py": b"", "README.md": b"notes\n"},
    )

    package = load_package(archive)

    assert package.name == "sample"
    assert package.version == "1.0.0"
    assert package.api_version == "drydock.dev/v1"
    assert package.kind == "Device"
    assert package.description == "A sample device"


def test_s2_rejects_archives_that_are_not_device_packages(tmp_path: Path):
    as_zip = tmp_path / "sample.zip"
    write_archive(as_zip, {"device.yaml": MANIFEST})
    with pytest.raises(PackageError):
        load_package(as_zip)

    renamed = tmp_path / "notes.ddpkg"
    renamed.write_text("this is not a zip\n", encoding="utf-8")
    with pytest.raises(PackageError):
        load_package(renamed)

    nested = tmp_path / "nested.ddpkg"
    write_archive(nested, {"pkg/device.yaml": MANIFEST})
    with pytest.raises(PackageError):
        load_package(nested)

    missing = tmp_path / "missing.ddpkg"
    write_archive(missing, {"README.md": b"no manifest\n"})
    with pytest.raises(PackageError):
        load_package(missing)


MINIMAL = {
    "device.yaml": b"""\
apiVersion: drydock.dev/v1
kind: Device
name: sample
version: 1.0.0
bus:
  type: i2c
  addresses: [0x68]
  default_address: 0x68
registers:
  size: 16
scene:
  module: sample
driver:
  kconfig: driver/kconfig
  i2c_name: sample
""",
    "scene/sample.py": b"",
    "driver/kconfig": b"CONFIG_SAMPLE=y\n",
    "driver/module/Kbuild": b"",
}


def test_s1_unpacks_minimal_bus_package_byte_for_byte(tmp_path: Path):
    archive = tmp_path / "sample-1.0.0.ddpkg"
    write_archive(archive, MINIMAL)
    cache = tmp_path / "cache"

    unpack_package(archive, cache_root=cache)

    unpacked = cache / "packages" / "sample-1.0.0"
    for name, content in MINIMAL.items():
        assert (unpacked / name).read_bytes() == content


def test_s3_rejects_entries_that_escape_the_archive(tmp_path: Path):
    cache = tmp_path / "cache"
    outside = tmp_path / "outside-target"

    traversal = tmp_path / "traversal.ddpkg"
    _write_named(traversal, "../outside", b"escaped\n")
    absolute = tmp_path / "absolute.ddpkg"
    _write_named(absolute, "/etc/passwd", b"nope\n")
    linked = tmp_path / "linked.ddpkg"
    _write_symlink(linked, "scene/escape", str(outside))

    for archive in (traversal, absolute, linked):
        with pytest.raises(PackageError):
            unpack_package(archive, cache_root=cache)

    assert not (cache / "packages" / "sample-1.0.0").exists()
    assert not outside.exists()
    assert not (tmp_path / "outside").exists()


def test_s6_declared_files_must_be_in_the_archive(tmp_path: Path):
    missing_kconfig = dict(MINIMAL)
    del missing_kconfig["driver/kconfig"]
    without_kbuild = dict(MINIMAL)
    without_kbuild["device.yaml"] = MINIMAL["device.yaml"].replace(
        b"kconfig: driver/kconfig\n",
        b"module: driver/module\n",
    )
    del without_kbuild["driver/module/Kbuild"]
    without_kbuild["driver/module/chip.c"] = b"int probe(void) { return 0; }\n"

    missing_scene = dict(MINIMAL)
    del missing_scene["scene/sample.py"]

    for files in (missing_kconfig, without_kbuild, missing_scene):
        archive = tmp_path / "broken.ddpkg"
        write_archive(archive, files)
        with pytest.raises(PackageError):
            load_package(archive)


def test_s7_stream_only_package_unpacks_without_a_driver(tmp_path: Path):
    files = {
        "device.yaml": b"""\
apiVersion: drydock.dev/v1
kind: Device
name: camera
version: 1.0.0
scene:
  module: camera
stream:
  type: video/capture
  format:
    pixel: rgb8
    width: 640
    height: 480
    fps: 30
""",
        "scene/camera.py": b"",
    }
    archive = tmp_path / "camera-1.0.0.ddpkg"
    write_archive(archive, files)
    cache = tmp_path / "cache"

    unpack_package(archive, cache_root=cache)

    unpacked = cache / "packages" / "camera-1.0.0"
    assert (unpacked / "scene" / "camera.py").read_bytes() == b""
    assert not (unpacked / "driver").exists()


def test_s5_overlapping_regions_are_not_unpacked(tmp_path: Path):
    cache = tmp_path / "cache"
    archive = tmp_path / "sample-1.0.0.ddpkg"
    write_archive(archive, MINIMAL)
    unpack_package(archive, cache_root=cache)
    unpacked = cache / "packages" / "sample-1.0.0"
    marker = unpacked / "marker.txt"
    marker.write_text("keep\n", encoding="utf-8")

    overlap = dict(MINIMAL)
    overlap["device.yaml"] = b"""\
apiVersion: drydock.dev/v1
kind: Device
name: sample
version: 1.0.0
bus:
  type: i2c
  addresses: [0x68]
  default_address: 0x68
registers:
  size: 16
  regions:
    - range: [0, 3]
      owner: scene
    - range: [3, 5]
      owner: guest
"""
    bad = tmp_path / "overlap.ddpkg"
    write_archive(bad, overlap)
    with pytest.raises(PackageError):
        unpack_package(bad, cache_root=cache)

    assert marker.read_text(encoding="utf-8") == "keep\n"
    assert (unpacked / "driver" / "kconfig").read_bytes() == MINIMAL["driver/kconfig"]


def test_s4_replaces_cached_package_with_the_same_name(tmp_path: Path):
    cache = tmp_path / "cache"
    first = dict(MINIMAL)
    first["old.txt"] = b"old\n"
    second = dict(MINIMAL)
    second["new.txt"] = b"new\n"
    first_archive = tmp_path / "first.ddpkg"
    second_archive = tmp_path / "second.ddpkg"
    write_archive(first_archive, first)
    write_archive(second_archive, second)

    unpack_package(first_archive, cache_root=cache)
    unpack_package(second_archive, cache_root=cache)

    unpacked = cache / "packages" / "sample-1.0.0"
    names = {path.relative_to(unpacked).as_posix() for path in unpacked.rglob("*") if path.is_file()}
    assert names == set(second)
    assert not (unpacked / "old.txt").exists()
    assert (unpacked / "new.txt").read_bytes() == b"new\n"


def _write_named(path: Path, entry: str, content: bytes) -> None:
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("device.yaml", MANIFEST)
        archive.writestr(zipfile.ZipInfo(entry), content)


def _write_symlink(path: Path, entry: str, target: str) -> None:
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("device.yaml", MANIFEST)
        info = zipfile.ZipInfo(entry)
        info.create_system = 3
        info.external_attr = (stat.S_IFLNK | 0o777) << 16
        archive.writestr(info, target.encode("utf-8"))
