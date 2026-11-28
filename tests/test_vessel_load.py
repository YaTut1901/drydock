"""A vessel file unpacks packages relative to itself."""

import os
import stat
import subprocess
from pathlib import Path

import pytest

from drydock.errors import PackageError
from drydock.vessel import load_vessel
from tests.helpers import write_archive

GUEST = """\
guest:
  os:
    type: buildroot
    version: "2026.08"
    arch: aarch64
    kernel: 6.18.7
  qemu:
    machine: virt
    cpu: cortex-a53
"""

MANIFEST = b"""\
apiVersion: drydock.dev/v1
kind: Device
name: imu
version: 1.0.0
scene:
  module: imu
bus:
  type: i2c
  addresses: [0x68]
  default_address: 0x68
registers:
  size: 16
driver:
  kconfig: driver/kconfig
  i2c_name: mpu6050
"""

FILES = {
    "device.yaml": MANIFEST,
    "scene/imu.py": b"",
    "driver/kconfig": b"CONFIG_INV_MPU6050_I2C=y\n",
}


def _fake_qemu(directory: Path) -> None:
    script = directory / "qemu-system-aarch64"
    script.write_text(
        "#!/bin/sh\n"
        'case "$1" in\n'
        "  -machine) echo virt ;;\n"
        "  -cpu) echo cortex-a53 ;;\n"
        "esac\n"
    )
    script.chmod(script.stat().st_mode | stat.S_IEXEC)


def test_s1_package_path_is_relative_to_the_vessel_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    qemu_bin = tmp_path / "bin"
    qemu_bin.mkdir()
    _fake_qemu(qemu_bin)
    monkeypatch.setenv("PATH", f"{qemu_bin}{os.pathsep}{os.environ.get('PATH', '')}")
    vessel_dir = tmp_path / "vessel"
    vessel_dir.mkdir()
    write_archive(vessel_dir / "imu.ddpkg", FILES)
    (vessel_dir / "vessel.yaml").write_text(
        "apiVersion: drydock.dev/v1\n"
        "kind: Vessel\n"
        f"{GUEST}"
        "devices:\n"
        "  - id: imu0\n"
        "    package: imu.ddpkg\n"
    )
    decoy = tmp_path / "decoy"
    decoy.mkdir()
    (decoy / "imu.ddpkg").write_text("not a package\n")
    monkeypatch.chdir(decoy)

    cache = tmp_path / "cache"
    vessel = load_vessel(vessel_dir / "vessel.yaml", cache)

    assert vessel.instances[0].id == "imu0"
    assert vessel.instances[0].address == 0x68
    assert (cache / "packages" / "imu-1.0.0" / "device.yaml").is_file()
    assert os.getcwd() == str(decoy)


def test_s1_a_broken_package_is_named_and_leaves_the_cache(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    qemu_bin = tmp_path / "bin"
    qemu_bin.mkdir()
    _fake_qemu(qemu_bin)
    monkeypatch.setenv("PATH", f"{qemu_bin}{os.pathsep}{os.environ.get('PATH', '')}")
    vessel_dir = tmp_path / "vessel"
    vessel_dir.mkdir()
    write_archive(vessel_dir / "broken.ddpkg", {"readme.txt": b"no manifest\n"})
    (vessel_dir / "vessel.yaml").write_text(
        "apiVersion: drydock.dev/v1\n"
        "kind: Vessel\n"
        f"{GUEST}"
        "devices:\n"
        "  - id: imu0\n"
        "    package: broken.ddpkg\n"
    )
    cache = tmp_path / "cache"

    with pytest.raises(PackageError, match="broken.ddpkg"):
        load_vessel(vessel_dir / "vessel.yaml", cache)

    assert not cache.exists()


def _vessel_text(program: str) -> str:
    return f"apiVersion: drydock.dev/v1\nkind: Vessel\n{GUEST}{program}"


def test_s2_program_image_must_be_a_squashfs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    qemu_bin = tmp_path / "bin"
    qemu_bin.mkdir()
    _fake_qemu(qemu_bin)
    monkeypatch.setenv("PATH", f"{qemu_bin}{os.pathsep}{os.environ.get('PATH', '')}")
    vessel_dir = tmp_path / "vessel"
    vessel_dir.mkdir()
    config = vessel_dir / "vessel.yaml"
    cache = tmp_path / "cache"

    config.write_text(_vessel_text("program:\n  image: missing.squashfs\n  exec: /hello\n"))
    with pytest.raises(PackageError, match="missing.squashfs"):
        load_vessel(config, cache)

    plain = vessel_dir / "notes.txt"
    plain.write_text("not a filesystem\n")
    config.write_text(_vessel_text("program:\n  image: notes.txt\n  exec: /hello\n"))
    with pytest.raises(PackageError, match="not a squashfs"):
        load_vessel(config, cache)

    source = vessel_dir / "root"
    source.mkdir()
    (source / "hello").write_text("#!/bin/sh\n")
    image = vessel_dir / "hello.squashfs"
    subprocess.run(["mksquashfs", str(source), str(image), "-noappend"], check=True, capture_output=True)
    config.write_text(_vessel_text("program:\n  image: hello.squashfs\n  exec: /hello\n"))
    vessel = load_vessel(config, cache)
    assert vessel.program is not None
    assert vessel.program.exec == "/hello"


def test_s3_qemu_machine_and_cpu_are_checked_before_any_download(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    qemu_bin = tmp_path / "bin"
    qemu_bin.mkdir()
    _fake_qemu(qemu_bin)
    monkeypatch.setenv("PATH", str(qemu_bin))
    config = tmp_path / "vessel.yaml"
    cache = tmp_path / "cache"

    for field, value in (("machine", "nosuch"), ("cpu", "nosuch")):
        text = GUEST.replace(f"{field}: virt" if field == "machine" else "cpu: cortex-a53", f"{field}: {value}")
        config.write_text(f"apiVersion: drydock.dev/v1\nkind: Vessel\n{text}")
        with pytest.raises(PackageError, match="nosuch"):
            load_vessel(config, cache)
        assert not (cache / "buildroot").exists()

    empty = tmp_path / "empty-path"
    empty.mkdir()
    monkeypatch.setenv("PATH", str(empty))
    config.write_text(f"apiVersion: drydock.dev/v1\nkind: Vessel\n{GUEST}")
    with pytest.raises(PackageError, match="qemu-system-aarch64"):
        load_vessel(config, cache)
