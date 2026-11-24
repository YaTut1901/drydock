"""``drydock build`` on a device package, with no daemon."""

import os
import subprocess
import sys
from pathlib import Path

from tests.helpers import write_archive
from tests.test_archive import MANIFEST, MINIMAL


def test_s8_build_unpacks_a_valid_package_and_rejects_an_invalid_one(tmp_path: Path):
    home = tmp_path / "home"
    home.mkdir()
    archive = tmp_path / "sample-1.0.0.ddpkg"
    write_archive(archive, MINIMAL)
    cache = home / ".cache" / "drydock" / "packages"
    cache.mkdir(parents=True)
    (cache / "keep").write_text("unchanged\n", encoding="utf-8")

    built = _build(archive, home)
    assert built.returncode == 0, built.stderr
    unpacked = cache / "sample-1.0.0" / "device.yaml"
    assert unpacked.read_bytes() == MINIMAL["device.yaml"]

    invalid = tmp_path / "notes.ddpkg"
    invalid.write_text("not a zip\n", encoding="utf-8")
    before = _snapshot(cache)
    failed = _build(invalid, home)
    assert failed.returncode != 0
    assert failed.stderr.strip() != ""
    assert _snapshot(cache) == before


def test_s9_build_does_not_start_the_daemon(tmp_path: Path):
    home = tmp_path / "home"
    runtime = tmp_path / "runtime"
    home.mkdir()
    runtime.mkdir()
    archive = tmp_path / "sample-1.0.0.ddpkg"
    write_archive(archive, {"device.yaml": MANIFEST, "scene/sample.py": b""})
    before = _drydockd_processes()

    built = _build(archive, home, runtime)
    assert built.returncode == 0, built.stderr
    assert _drydockd_processes() == before
    assert not (runtime / "drydock" / "daemon.sock").exists()


def _build(archive: Path, home: Path, runtime: Path | None = None) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env["HOME"] = str(home)
    if runtime is not None:
        env["XDG_RUNTIME_DIR"] = str(runtime)
    return subprocess.run(
        [sys.executable, "-m", "drydock", "build", str(archive)],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def _snapshot(root: Path) -> set[tuple[str, bytes]]:
    return {
        (path.relative_to(root).as_posix(), path.read_bytes())
        for path in root.rglob("*")
        if path.is_file()
    }


def _drydockd_processes() -> list[str]:
    listing = subprocess.run(["ps", "-eo", "pid,comm"], capture_output=True, text=True, check=True)
    return [line for line in listing.stdout.splitlines() if "drydockd" in line]
