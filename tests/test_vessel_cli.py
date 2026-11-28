"""``drydock build`` on a vessel config, with no daemon and no network."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

from tests.helpers import write_archive
from tests.test_archive import MANIFEST
from tests.test_cli import _drydockd_processes
from tests.test_image_build import (
    MAKEFILE,
    PACK,
    _host_tools,
    _pack_fixture,
    _reference_yaml,
    _squash,
)


def _home(tmp_path: Path) -> tuple[Path, Path]:
    home = tmp_path / "home"
    tools = tmp_path / "bin"
    home.mkdir()
    _host_tools(tools)
    tree = home / ".cache" / "drydock" / "buildroot" / "2026.08"
    tree.mkdir(parents=True)
    (tree / "Makefile").write_text(MAKEFILE)
    (tree / "pack.py").write_text(PACK)
    return home, tools


def _vessel(home: Path) -> Path:
    vessel_dir = home / "vessel"
    vessel_dir.mkdir()
    _pack_fixture("imu-mpu6050", vessel_dir / "imu-mpu6050.ddpkg")
    _pack_fixture("airframe", vessel_dir / "airframe.ddpkg")
    _squash(vessel_dir / "program.squashfs")
    path = vessel_dir / "vessel.yaml"
    path.write_text(_reference_yaml())
    return path


def _run(home: Path, tools: Path, target: Path, runtime: Path | None = None) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env["HOME"] = str(home)
    env["PATH"] = f"{tools}{os.pathsep}{env.get('PATH', '')}"
    if runtime is not None:
        env["XDG_RUNTIME_DIR"] = str(runtime)
    return subprocess.run(
        [sys.executable, "-m", "drydock", "build", str(target)],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def _images(home: Path) -> set[tuple[str, bytes]]:
    root = home / ".cache" / "drydock" / "images"
    if not root.exists():
        return set()
    return {
        (path.relative_to(root).as_posix(), path.read_bytes())
        for path in root.rglob("*")
        if path.is_file()
    }


def test_s15_build_prints_the_image_and_keeps_the_cache_on_failure(tmp_path: Path):
    home, tools = _home(tmp_path)
    built = _run(home, tools, _vessel(home))
    assert built.returncode == 0, built.stderr
    image = Path(built.stdout.strip())
    assert (image / "Image").is_file()
    assert (image / "rootfs.qcow2").is_file()

    cached = _images(home)
    broken = home / "vessel" / "broken.yaml"
    broken.write_text("apiVersion: drydock.dev/v1\nkind: Session\n")
    failed = _run(home, tools, broken)
    assert failed.returncode == 1
    assert failed.stderr.startswith("error:")
    assert _images(home) == cached


def test_s16_vessel_build_does_not_start_the_daemon_and_packages_stay(tmp_path: Path):
    home, tools = _home(tmp_path)
    runtime = tmp_path / "runtime"
    runtime.mkdir()
    before = _drydockd_processes()
    built = _run(home, tools, _vessel(home), runtime)
    assert built.returncode == 0, built.stderr
    assert _drydockd_processes() == before
    assert not (runtime / "drydock" / "daemon.sock").exists()

    archive = tmp_path / "sample-1.0.0.ddpkg"
    write_archive(archive, {"device.yaml": MANIFEST, "scene/sample.py": b""})
    package = _run(home, tools, archive, runtime)
    assert package.returncode == 0, package.stderr
    assert package.stdout == "sample 1.0.0\n"
