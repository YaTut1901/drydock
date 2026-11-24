"""Packages whose drivers and scene components are real source, not placeholders."""

import os
import subprocess
import sys
from pathlib import Path

from drydock.package import load_package

FIXTURES = Path(__file__).parent / "fixtures"
IMU = FIXTURES / "imu-mpu6050"
DRYDOCK = Path(sys.executable).parent / "drydock"


def test_r1_mpu6050_package_passes_build(tmp_path: Path):
    archive = tmp_path / "imu-mpu6050-1.0.0.ddpkg"
    subprocess.run(["zip", "-r", "-q", str(archive), "."], cwd=IMU, check=True)
    home = tmp_path / "home"
    home.mkdir()

    built = subprocess.run(
        [str(DRYDOCK), "build", str(archive)],
        cwd=tmp_path,
        env={**os.environ, "HOME": str(home)},
        capture_output=True,
        text=True,
        check=False,
    )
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
