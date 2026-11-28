"""Synthetic two-step image build against a fake Buildroot."""

import hashlib
import io
import os
import stat
import tarfile
from pathlib import Path

import pytest

from drydock.build import _retarget_fakeroot, build_vessel, write_vessel_external
from drydock.buildroot import Release
from drydock.errors import PackageError
from drydock.vessel import load_vessel
from tests.helpers import write_archive

FIXTURES = Path(__file__).resolve().parent / "fixtures"

PACK = r'''
import io
import os
import sys
import tarfile
from pathlib import Path

mode = sys.argv[1]
journal = Path(os.environ["JOURNAL"])
journal.parent.mkdir(parents=True, exist_ok=True)
with journal.open("a") as handle:
    handle.write(
        "{mode} O={o} BR2_EXTERNAL={ext} BR2_DL_DIR={dl}\n".format(
            mode=mode,
            o=os.environ.get("O", ""),
            ext=os.environ.get("BR2_EXTERNAL", ""),
            dl=os.environ.get("BR2_DL_DIR", ""),
        )
    )
if mode == "defconfig":
    output = Path(os.environ["O"])
    output.mkdir(parents=True, exist_ok=True)
    dropped = set()
    drop = Path("DROP")
    if drop.is_file():
        dropped = {line.strip() for line in drop.read_text().splitlines() if line.strip()}
    kept = []
    for line in Path(os.environ["BR2_DEFCONFIG"]).read_text().splitlines():
        if line.split("=", 1)[0] not in dropped:
            kept.append(line)
    (output / ".config").write_text("\n".join(kept) + "\n")
elif mode == "all":
    if Path("FAIL").is_file():
        sys.exit(1)
    output = Path(os.environ["O"])
    images = output / "images"
    images.mkdir(parents=True, exist_ok=True)
    config = (output / ".config").read_bytes() if (output / ".config").is_file() else b""
    (images / "Image").write_bytes(b"Image\n" + config)
    blob = io.BytesIO()
    with tarfile.open(fileobj=blob, mode="w") as archive:
        externals = [Path(item) for item in os.environ.get("BR2_EXTERNAL", "").split(":") if item]
        for external in externals:
            overlay = external / "overlay"
            if overlay.is_dir():
                for path in sorted(item for item in overlay.rglob("*") if item.is_file()):
                    archive.add(path, arcname=path.relative_to(overlay).as_posix())
            package_root = external / "package"
            if not package_root.is_dir():
                continue
            for mk in sorted(package_root.glob("*/*.mk")):
                if "$(kernel-module)" not in mk.read_text():
                    continue
                chunks = []
                module = mk.parent / "module"
                if module.is_dir():
                    for path in sorted(item for item in module.rglob("*") if item.is_file()):
                        chunks.append(path.read_bytes())
                data = b"".join(chunks) or b"module"
                info = tarfile.TarInfo("lib/modules/{0}.ko".format(mk.parent.name))
                info.size = len(data)
                archive.addfile(info, io.BytesIO(data))
    (images / "rootfs.ext2").write_bytes(blob.getvalue())
'''

MAKEFILE = """\
defconfig:
\tJOURNAL='$(JOURNAL)' O='$(O)' BR2_DEFCONFIG='$(BR2_DEFCONFIG)' BR2_EXTERNAL='$(BR2_EXTERNAL)' BR2_DL_DIR='$(BR2_DL_DIR)' python3 $(CURDIR)/pack.py defconfig
olddefconfig:
\tJOURNAL='$(JOURNAL)' O='$(O)' BR2_EXTERNAL='$(BR2_EXTERNAL)' BR2_DL_DIR='$(BR2_DL_DIR)' python3 $(CURDIR)/pack.py olddefconfig
all:
\tJOURNAL='$(JOURNAL)' O='$(O)' BR2_EXTERNAL='$(BR2_EXTERNAL)' BR2_DL_DIR='$(BR2_DL_DIR)' python3 $(CURDIR)/pack.py all
"""

GUEST = """\
guest:
  os:
    type: buildroot
    version: "2026.08"
    arch: aarch64
    kernel: 6.18.7
    hostname: drone
    rootfs_size: 256M
  qemu:
    machine: virt
    cpu: cortex-a53
    cpus: 2
    memory_mb: 512
"""


def _executable(path: Path, text: str) -> None:
    path.write_text(text)
    path.chmod(path.stat().st_mode | stat.S_IEXEC)


def _host_tools(directory: Path) -> None:
    directory.mkdir()
    _executable(
        directory / "qemu-system-aarch64",
        "#!/bin/sh\n"
        'case "$1" in\n'
        "  -machine) echo virt ;;\n"
        "  -cpu) echo cortex-a53 ;;\n"
        "esac\n",
    )
    _executable(
        directory / "qemu-img",
        "#!/bin/sh\n"
        "src=\n"
        "dst=\n"
        "skip=\n"
        'for arg in "$@"; do\n'
        '  if [ -n "$skip" ]; then skip=; continue; fi\n'
        '  case "$arg" in\n'
        "    -O|-f) skip=1 ;;\n"
        "    -*|convert) ;;\n"
        '    *) if [ -z "$src" ]; then src=$arg; else dst=$arg; fi ;;\n'
        "  esac\n"
        "done\n"
        'cp "$src" "$dst"\n',
    )


def _archive(directory: Path, fail: bool = False) -> tuple[Path, str]:
    blob = io.BytesIO()
    with tarfile.open(fileobj=blob, mode="w:gz") as archive:
        _add(archive, "buildroot-test/Makefile", MAKEFILE.encode())
        _add(archive, "buildroot-test/pack.py", PACK.encode())
        if fail:
            _add(archive, "buildroot-test/FAIL", b"1\n")
    raw = blob.getvalue()
    path = directory / "buildroot.tar.gz"
    path.write_bytes(raw)
    return path, hashlib.sha256(raw).hexdigest()


def _add(archive: tarfile.TarFile, name: str, content: bytes) -> None:
    info = tarfile.TarInfo(name)
    info.size = len(content)
    archive.addfile(info, io.BytesIO(content))


def _pack_fixture(name: str, dest: Path, replace: dict[str, bytes] | None = None) -> None:
    root = FIXTURES / name
    files: dict[str, bytes] = {}
    for path in root.rglob("*"):
        if path.is_file():
            files[path.relative_to(root).as_posix()] = path.read_bytes()
    if replace:
        files.update(replace)
    write_archive(dest, files)


def _squash(path: Path, payload: bytes = b"hello") -> None:
    path.write_bytes(b"hsqs" + payload)


def _reference_yaml(program: str = "program.squashfs", publish_hz: int = 100, cpus: int = 2) -> str:
    guest = GUEST.replace("cpus: 2", f"cpus: {cpus}")
    return (
        "apiVersion: drydock.dev/v1\n"
        "kind: Vessel\n"
        "body:\n"
        "  model: body/model.sdf\n"
        f"{guest}"
        "devices:\n"
        "  - id: imu0\n"
        "    package: imu-mpu6050.ddpkg\n"
        "    address: 0x68\n"
        "    values:\n"
        f"      publish_hz: {publish_hz}\n"
        "  - id: airframe0\n"
        "    package: airframe.ddpkg\n"
        "program:\n"
        f"  image: {program}\n"
        "  exec: /usr/bin/autopilot\n"
        "  args: []\n"
    )


def _prepare(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, fail: bool = False):
    tools = tmp_path / "bin"
    _host_tools(tools)
    monkeypatch.setenv("PATH", f"{tools}{os.pathsep}{os.environ.get('PATH', '')}")
    archive, digest = _archive(tmp_path, fail=fail)
    releases = {"2026.08": Release(archive.as_uri(), digest)}
    cache = tmp_path / "cache"
    journal = tmp_path / "journal"
    vessel_dir = tmp_path / "vessel"
    vessel_dir.mkdir()
    _pack_fixture("imu-mpu6050", vessel_dir / "imu-mpu6050.ddpkg")
    _pack_fixture("airframe", vessel_dir / "airframe.ddpkg")
    _pack_fixture("motor", vessel_dir / "motor.ddpkg")
    _squash(vessel_dir / "program.squashfs")
    _squash(vessel_dir / "program-b.squashfs", b"other")
    return releases, cache, journal, vessel_dir


def _load(vessel_dir: Path, cache: Path, text: str, name: str = "vessel.yaml"):
    path = vessel_dir / name
    path.write_text(text)
    return load_vessel(path, cache)


def _build(vessel, cache: Path, releases, journal: Path):
    return build_vessel(vessel, cache, releases=releases, journal=journal)


def _externals(journal: Path) -> list[tuple[str, str]]:
    found = []
    if not journal.is_file():
        return found
    for line in journal.read_text().splitlines():
        kind, _, rest = line.partition(" ")
        external = rest.split(" BR2_EXTERNAL=", 1)[1].split(" BR2_DL_DIR=", 1)[0]
        found.append((kind, external))
    return found


def _members(image: Path) -> dict[str, bytes]:
    with tarfile.open(image / "rootfs.qcow2") as archive:
        return {
            name: archive.extractfile(name).read()
            for name in archive.getnames()
            if archive.extractfile(name) is not None
        }


def test_a_copied_fakeroot_script_points_at_the_copy(tmp_path: Path):
    host = tmp_path / "host"
    (host / "bin").mkdir(parents=True)
    (host / "bin" / "fakeroot").write_text(
        "#!/bin/bash\n"
        "FAKEROOT_PREFIX=/old/os/host\n"
        "FAKEROOT_BINDIR=/old/os/host/bin\n"
        "PATHS=/old/os/host/lib:${FAKEROOT_PREFIX}/lib64/libfakeroot\n"
    )

    _retarget_fakeroot(host)

    text = (host / "bin" / "fakeroot").read_text()
    assert f"FAKEROOT_PREFIX={host}\n" in text
    assert f"FAKEROOT_BINDIR={host}/bin\n" in text
    assert f"PATHS={host}/lib:" in text
    assert "/old/os" not in text
    _retarget_fakeroot(tmp_path / "missing")


def test_s8_the_vessel_tree_has_one_module_package(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    releases, cache, journal, vessel_dir = _prepare(tmp_path, monkeypatch)
    vessel = _load(vessel_dir, cache, _reference_yaml())
    tree = tmp_path / "external"
    write_vessel_external(vessel, cache, tree)
    packages = list((tree / "package").iterdir())
    assert [path.name for path in packages] == ["airframe"]
    assert "$(kernel-module)" in (packages[0] / "airframe.mk").read_text()
    fragment = (tree / "board" / "kernel.fragment").read_text()
    assert "CONFIG_INV_MPU6050_I2C=y" in fragment
    assert "CONFIG_I2C_VIRTIO=y" in fragment
    assert (tree / "overlay" / "etc" / "drydock" / "devices").read_text() == (
        "mpu6050 0x68\nairframe 0x69\n"
    )

    text = (FIXTURES / "airframe" / "device.yaml").read_text().replace(
        "addresses: [0x69]", "addresses: [0x69, 0x6a]"
    )
    _pack_fixture("airframe", vessel_dir / "airframe.ddpkg", {"device.yaml": text.encode()})
    two = _load(
        vessel_dir,
        cache,
        "apiVersion: drydock.dev/v1\n"
        "kind: Vessel\n"
        f"{GUEST}"
        "devices:\n"
        "  - id: left\n"
        "    package: airframe.ddpkg\n"
        "    address: 0x69\n"
        "  - id: right\n"
        "    package: airframe.ddpkg\n"
        "    address: 0x6a\n",
        name="two.yaml",
    )
    other = tmp_path / "two-external"
    write_vessel_external(two, cache, other)
    assert [path.name for path in (other / "package").iterdir()] == ["airframe"]


def test_s9_both_builds_install_the_guest_services(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
):
    releases, cache, journal, vessel_dir = _prepare(tmp_path, monkeypatch)
    image = _build(_load(vessel_dir, cache, _reference_yaml()), cache, releases, journal)
    capsys.readouterr()
    alls = [external for kind, external in _externals(journal) if kind == "all"]
    assert len(alls) == 2
    guest = Path(alls[0])
    assert alls[1].split(":", 1)[0] == str(guest)
    assert (guest / "overlay" / "usr" / "sbin" / "drydock-bind").is_file()
    assert (guest / "overlay" / "usr" / "sbin" / "drydock-launch").is_file()
    names = set(_members(image))
    assert "usr/sbin/drydock-bind" in names
    assert "usr/sbin/drydock-launch" in names
    assert "etc/init.d/S40drydock-bind" in names
    assert "etc/init.d/S50drydock-launch" in names


def test_s10_the_build_prints_the_image_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
):
    releases, cache, journal, vessel_dir = _prepare(tmp_path, monkeypatch)
    image = _build(_load(vessel_dir, cache, _reference_yaml()), cache, releases, journal)
    assert capsys.readouterr().out.strip() == str(image)
    assert (image / "Image").is_file()
    assert (image / "rootfs.qcow2").is_file()
    assert list((cache / "os").iterdir())
    dl = str(cache / "dl")
    assert journal.read_text().strip()
    assert all(f"BR2_DL_DIR={dl}" in line for line in journal.read_text().splitlines())


def _snapshot(root: Path) -> dict[str, bytes]:
    return {
        path.relative_to(root).as_posix(): path.read_bytes()
        for path in sorted(root.rglob("*"))
        if path.is_file()
    }


def test_s11_a_second_vessel_reuses_the_os_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
):
    releases, cache, journal, vessel_dir = _prepare(tmp_path, monkeypatch)
    _build(_load(vessel_dir, cache, _reference_yaml()), cache, releases, journal)
    capsys.readouterr()
    os_dir = next((cache / "os").iterdir())
    before = _snapshot(os_dir)
    imu_only = (
        "apiVersion: drydock.dev/v1\nkind: Vessel\n"
        f"{GUEST}"
        "devices:\n  - id: imu0\n    package: imu-mpu6050.ddpkg\n    address: 0x68\n"
    )
    _build(_load(vessel_dir, cache, imu_only, name="imu.yaml"), cache, releases, journal)
    assert _snapshot(os_dir) == before
    os_alls = [external for kind, external in _externals(journal) if kind == "all" and ":" not in external]
    assert len(os_alls) == 1


def test_s12_only_an_address_change_rebuilds_the_image(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
):
    releases, cache, journal, vessel_dir = _prepare(tmp_path, monkeypatch)
    image = _build(_load(vessel_dir, cache, _reference_yaml()), cache, releases, journal)
    capsys.readouterr()
    baseline = journal.read_text()

    def unchanged(text: str, name: str) -> None:
        again = _build(_load(vessel_dir, cache, text, name=name), cache, releases, journal)
        assert again == image
        assert journal.read_text() == baseline
        capsys.readouterr()

    unchanged(_reference_yaml(), "same.yaml")
    unchanged(_reference_yaml(publish_hz=50), "values.yaml")
    unchanged(_reference_yaml(program="program-b.squashfs"), "program.yaml")
    unchanged(_reference_yaml(cpus=4), "qemu.yaml")
    body = _reference_yaml().replace("model: body/model.sdf", "model: body/other.sdf")
    unchanged(body, "body.yaml")

    motor = (
        "apiVersion: drydock.dev/v1\nkind: Vessel\n"
        f"{GUEST}"
        "devices:\n"
        "  - id: motor0\n"
        "    package: motor.ddpkg\n"
        "    ports:\n"
        "      motor_cmd: motors/cmd\n"
    )
    first_motor = _build(_load(vessel_dir, cache, motor, name="motor.yaml"), cache, releases, journal)
    capsys.readouterr()
    motor_other = motor.replace("motors/cmd", "motors/other")
    second_motor = _build(_load(vessel_dir, cache, motor_other, name="motor-b.yaml"), cache, releases, journal)
    assert second_motor == first_motor
    after_motor = journal.read_text()

    moved = (
        "apiVersion: drydock.dev/v1\nkind: Vessel\n"
        f"{GUEST}"
        "devices:\n  - id: imu0\n    package: imu-mpu6050.ddpkg\n    address: 0x69\n"
    )
    relocated = _build(_load(vessel_dir, cache, moved, name="moved.yaml"), cache, releases, journal)
    assert relocated != image
    added = [line for line in journal.read_text().splitlines() if line not in after_motor.splitlines()]
    assert [line.split(" ", 1)[0] for line in added] == ["olddefconfig", "all"]
    assert ":" in added[1].split("BR2_EXTERNAL=", 1)[1]


def test_s13_a_removed_package_is_absent_from_the_new_image(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
):
    releases, cache, journal, vessel_dir = _prepare(tmp_path, monkeypatch)
    image = _build(_load(vessel_dir, cache, _reference_yaml()), cache, releases, journal)
    capsys.readouterr()
    first = _members(image)
    assert "lib/modules/airframe.ko" in first
    assert b"airframe 0x69" in first["etc/drydock/devices"]

    imu_only = (
        "apiVersion: drydock.dev/v1\nkind: Vessel\n"
        f"{GUEST}"
        "devices:\n  - id: imu0\n    package: imu-mpu6050.ddpkg\n    address: 0x68\n"
    )
    rebuilt = _build(_load(vessel_dir, cache, imu_only, name="imu.yaml"), cache, releases, journal)
    second = _members(rebuilt)
    assert "lib/modules/airframe.ko" not in second
    assert b"airframe" not in second["etc/drydock/devices"]


def test_s14_a_failed_build_leaves_no_cached_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    releases, cache, journal, vessel_dir = _prepare(tmp_path, monkeypatch, fail=True)
    with pytest.raises(PackageError, match=r"logs/[0-9a-f]{16}\.log") as caught:
        _build(_load(vessel_dir, cache, _reference_yaml()), cache, releases, journal)
    log = Path(str(caught.value).split("build failed: ", 1)[1])
    assert log.is_file()
    digest = log.stem
    assert not (cache / "os" / digest).exists()
    assert not (cache / "images" / digest).exists()

    (cache / "buildroot" / "2026.08" / "FAIL").unlink()
    image = _build(_load(vessel_dir, cache, _reference_yaml()), cache, releases, journal)
    assert (image / "Image").is_file()
    assert (image / "rootfs.qcow2").is_file()
