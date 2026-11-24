"""Packages whose drivers and scene components are real source, not placeholders."""

import os
import shutil
import subprocess
import sys
from pathlib import Path

from drydock.package import load_package

FIXTURES = Path(__file__).parent / "fixtures"
IMU = FIXTURES / "imu-mpu6050"
AIRFRAME = FIXTURES / "airframe"
MOTOR = FIXTURES / "motor"
DRYDOCK = Path(sys.executable).parent / "drydock"
PROTOS = Path("/usr/share/gz/gz-msgs10/protos")


def _zip(source: Path, archive: Path) -> None:
    subprocess.run(["zip", "-r", "-q", str(archive), "."], cwd=source, check=True)


def _build(archive: Path, home: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [str(DRYDOCK), "build", str(archive)],
        env={**os.environ, "HOME": str(home)},
        capture_output=True,
        text=True,
        check=False,
    )


def test_r1_mpu6050_package_passes_build(tmp_path: Path):
    archive = tmp_path / "imu-mpu6050-1.0.0.ddpkg"
    _zip(IMU, archive)
    home = tmp_path / "home"
    home.mkdir()
    built = _build(archive, home)
    assert built.returncode == 0, built.stderr

    package = load_package(archive)
    assert package.bus.addresses == (0x68, 0x69)
    assert package.bus.reset[0x75] == 0x68
    assert [(region.start, region.end, region.owner) for region in package.bus.regions] == [
        (0x43, 0x48, "scene"),
        (0x75, 0x75, "const"),
    ]
    assert package.driver.i2c_name == "mpu6050"
    kconfig = home / ".cache/drydock/packages/imu-mpu6050-1.0.0/driver/kconfig"
    assert kconfig.read_text(encoding="utf-8").strip() == "CONFIG_INV_MPU6050_I2C=y"


def test_r2_airframe_package_exposes_joints_and_module(tmp_path: Path):
    archive = tmp_path / "airframe-1.0.0.ddpkg"
    _zip(AIRFRAME, archive)
    home = tmp_path / "home"
    home.mkdir()
    built = _build(archive, home)
    assert built.returncode == 0, built.stderr

    package = load_package(archive)
    assert package.scene.values["rotor_joints"] == [
        "rotor_0_joint",
        "rotor_1_joint",
        "rotor_2_joint",
        "rotor_3_joint",
    ]
    assert package.driver.module == "driver/module"
    assert package.driver.kconfig is None


def test_r3_motor_package_forwards_guest_commands(tmp_path: Path):
    archive = tmp_path / "motor-1.0.0.ddpkg"
    _zip(MOTOR, archive)
    home = tmp_path / "home"
    home.mkdir()
    built = _build(archive, home)
    assert built.returncode == 0, built.stderr

    package = load_package(archive)
    region = package.bus.regions[0]
    assert (region.start, region.end, region.owner, region.forward) == (0x00, 0x07, "guest", True)
    port = package.scene.ports[0]
    assert (port.name, port.direction, port.msg, port.required) == (
        "motor_cmd",
        "produces",
        "gz.msgs.Double_V",
        True,
    )


def test_r6_port_messages_match_installed_gz_msgs(tmp_path: Path):
    installed = set()
    for proto in PROTOS.rglob("*.proto"):
        for line in proto.read_text(encoding="utf-8", errors="replace").splitlines():
            stripped = line.strip()
            if stripped.startswith("message "):
                installed.add(f"gz.msgs.{stripped.split()[1]}")

    for source in (IMU, AIRFRAME, MOTOR):
        archive = tmp_path / f"{source.name}.ddpkg"
        _zip(source, archive)
        for port in load_package(archive).scene.ports:
            assert port.msg in installed

    broken = tmp_path / "motor-src"
    shutil.copytree(MOTOR, broken)
    text = (broken / "device.yaml").read_text(encoding="utf-8")
    (broken / "device.yaml").write_text(text.replace("gz.msgs.Double_V", "gz.msgs.NoSuchType"), encoding="utf-8")
    archive = tmp_path / "broken-motor.ddpkg"
    _zip(broken, archive)
    home = tmp_path / "home"
    home.mkdir()
    built = _build(archive, home)
    assert built.returncode != 0
