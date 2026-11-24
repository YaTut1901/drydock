"""Archive-level checks for opening a device package."""

from pathlib import Path

import pytest

from drydock.errors import PackageError
from drydock.package import load_package
from tests.helpers import write_archive

MANIFEST = b"""\
apiVersion: drydock.dev/v1
kind: Device
name: sample
version: 1.0.0
description: A sample device
"""


def test_load_package_reads_general_fields(tmp_path: Path):
    archive = tmp_path / "sample-1.0.0.ddpkg"
    write_archive(archive, {"device.yaml": MANIFEST, "README.md": b"notes\n"})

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
