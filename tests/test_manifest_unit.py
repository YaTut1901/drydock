"""Unit tests for general manifest fields. No archive and no filesystem."""

import pytest

from drydock.errors import PackageError
from drydock.package import entry_name_is_inside, validate_manifest


def test_u1_api_version_and_kind(manifest):
    package = validate_manifest(manifest)
    assert package.api_version == "drydock.dev/v1"
    assert package.kind == "Device"

    for field, bad in (
        ("apiVersion", "drydock.dev/v2"),
        ("kind", "Base"),
    ):
        broken = dict(manifest)
        broken[field] = bad
        with pytest.raises(PackageError):
            validate_manifest(broken)
        removed = dict(manifest)
        del removed[field]
        with pytest.raises(PackageError):
            validate_manifest(removed)


def test_u2_name_version_and_description(manifest):
    for field in ("name", "version"):
        broken = dict(manifest)
        del broken[field]
        with pytest.raises(PackageError):
            validate_manifest(broken)

    for version in ("1.0", "v1.0.0", "abc"):
        broken = dict(manifest)
        broken["version"] = version
        with pytest.raises(PackageError):
            validate_manifest(broken)

    for version in ("1.0.0", "1.0.0-rc.1"):
        accepted = dict(manifest)
        accepted["version"] = version
        assert validate_manifest(accepted).version == version

    without_description = dict(manifest)
    del without_description["description"]
    assert validate_manifest(without_description).description is None


def test_u17_archive_entry_names_stay_inside():
    assert entry_name_is_inside("scene/a.py")
    assert entry_name_is_inside("driver/module/Kbuild")
    assert not entry_name_is_inside("/etc/passwd")
    assert not entry_name_is_inside("../x")
    assert not entry_name_is_inside("scene/../../x")
