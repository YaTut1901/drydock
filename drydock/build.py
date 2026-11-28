"""Hashes, external trees, and the two-step image build."""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Mapping
from pathlib import Path

from drydock.buildroot import Release, apply_defconfig, ensure_buildroot, make_env
from drydock.errors import PackageError
from drydock.model import DevicePackage, GuestOs, Vessel

_GUEST_DIR = Path(__file__).resolve().parent / "guest"
_BIND = _GUEST_DIR / "drydock-bind"
_LAUNCH = _GUEST_DIR / "drydock-launch"

# Kernel options that make the virtio I2C adapter visible to the guest.
# Added when the vessel has at least one package with a bus.
# CONFIG_IIO keeps a one-line mainline sensor option (the imu fixture) from
# being dropped: that option lives under the IIO switch.
VIRTIO_I2C = """\
CONFIG_I2C=y
CONFIG_VIRTIO_PCI=y
CONFIG_I2C_VIRTIO=y
CONFIG_IIO=y
"""

# The program disk is a squashfs. The virt board config does not enable it.
GUEST_KERNEL = """\
CONFIG_SQUASHFS=y
CONFIG_SQUASHFS_ZLIB=y
CONFIG_SQUASHFS_XZ=y
"""

_VIRT_LINUX_CONFIG = Path("board/qemu/aarch64-virt/linux.config")


def service_version() -> str:
    """Identity of the guest services baked into an OS image."""

    digest = hashlib.sha256()
    for path in (_BIND, _LAUNCH):
        digest.update(path.name.encode())
        digest.update(b"\0")
        digest.update(path.read_bytes())
    return digest.hexdigest()


def os_hash(guest: GuestOs) -> str:
    """Cache key of an OS build: normalized ``guest.os`` and the service version."""

    lines = [
        guest.type,
        guest.version,
        guest.arch,
        guest.kernel,
        guest.hostname,
        guest.rootfs_size,
        service_version(),
    ]
    lines.extend(f"{key}={value}" for key, value in guest.extra)
    return _short("\n".join(lines) + "\n")


def bind_list(vessel: Vessel) -> str:
    """``/etc/drydock/devices`` text: one ``<i2c_name> 0xhh`` line per bus instance."""

    lines = []
    for instance in vessel.instances:
        package = instance.package
        if package.bus is None or package.driver is None or instance.address is None:
            continue
        lines.append(f"{package.driver.i2c_name} 0x{instance.address:02x}")
    if not lines:
        return ""
    return "\n".join(lines) + "\n"


def image_hash(vessel: Vessel, cache: Path) -> str:
    """Cache key of an image. Program, qemu, values, ports and body are not inputs."""

    digest = hashlib.sha256()
    digest.update(os_hash(vessel.os).encode())
    digest.update(b"\n")
    seen: set[tuple[str, str]] = set()
    for instance in vessel.instances:
        package = instance.package
        identity = (package.name, package.version)
        if identity in seen:
            continue
        seen.add(identity)
        if package.bus is not None:
            digest.update(package.bus.type.encode())
            digest.update(b"\n")
        for path, data in _driver_files(package, cache):
            digest.update(path.encode())
            digest.update(b"\0")
            digest.update(data)
            digest.update(b"\0")
    digest.update(bind_list(vessel).encode())
    return digest.hexdigest()[:16]


def write_guest_external(destination: Path, kernel_config: Path | None = None) -> None:
    """External tree that installs both guest services, bind before launch.

    ``kernel_config`` is the virt board config from the Buildroot tree. It is
    copied in when that file exists. The synthetic tree used by tests has none.
    """

    if destination.exists():
        shutil.rmtree(destination)
    overlay = destination / "overlay"
    sbin = overlay / "usr" / "sbin"
    init = overlay / "etc" / "init.d"
    sbin.mkdir(parents=True)
    init.mkdir(parents=True)
    for source, name in ((_BIND, "drydock-bind"), (_LAUNCH, "drydock-launch")):
        target = sbin / name
        target.write_bytes(source.read_bytes())
        target.chmod(0o755)
    # Separate init scripts: a failing bind still lets the launcher run.
    for name, body in (
        ("S40drydock-bind", "#!/bin/sh\n/usr/sbin/drydock-bind\n"),
        ("S50drydock-launch", "#!/bin/sh\n/usr/sbin/drydock-launch\n"),
    ):
        script = init / name
        script.write_text(body)
        script.chmod(0o755)
    board = destination / "board"
    board.mkdir()
    (board / "kernel.fragment").write_text(GUEST_KERNEL)
    if kernel_config is not None and kernel_config.is_file():
        shutil.copyfile(kernel_config, board / "linux.config")
    (destination / "external.desc").write_text("name: DRYDOCK\ndesc: guest services\n")
    (destination / "external.mk").write_text("\n")
    (destination / "Config.in").write_text("\n")


def write_vessel_external(vessel: Vessel, cache: Path, destination: Path) -> None:
    """External tree of one vessel: modules, the kernel fragment, the bind list."""

    if destination.exists():
        shutil.rmtree(destination)
    destination.mkdir(parents=True)
    (destination / "external.desc").write_text("name: VESSEL\ndesc: vessel packages\n")
    # external.mk is the only file Buildroot includes. Package makefiles are not.
    (destination / "external.mk").write_text(
        "include $(sort $(wildcard $(BR2_EXTERNAL_VESSEL_PATH)/package/*/*.mk))\n"
    )
    fragment: list[str] = []
    sources: list[str] = []
    seen: set[tuple[str, str]] = set()
    has_bus = False
    for instance in vessel.instances:
        package = instance.package
        if package.bus is not None:
            has_bus = True
        identity = (package.name, package.version)
        if identity in seen:
            continue
        seen.add(identity)
        driver = package.driver
        if driver is None:
            continue
        if driver.kconfig is not None:
            piece = _read(cache, package, driver.kconfig).decode()
            if piece and not piece.endswith("\n"):
                piece += "\n"
            fragment.append(piece)
        if driver.module is not None:
            _write_module_package(destination, package, cache)
            sources.append(
                f'source "$BR2_EXTERNAL_VESSEL_PATH/package/{package.name}/Config.in"'
            )
    if has_bus:
        fragment.append(VIRTIO_I2C)
    if sources:
        menu = 'menu "Vessel packages"\n\n' + "\n".join(sources) + "\n\nendmenu\n"
    else:
        menu = "\n"
    (destination / "Config.in").write_text(menu)
    board = destination / "board"
    board.mkdir()
    text = "".join(fragment)
    if text and not text.endswith("\n"):
        text += "\n"
    (board / "kernel.fragment").write_text(text)
    devices = destination / "overlay" / "etc" / "drydock"
    devices.mkdir(parents=True)
    (devices / "devices").write_text(bind_list(vessel))


def build_vessel(
    vessel: Vessel,
    cache: Path,
    *,
    releases: Mapping[str, Release] | None = None,
    journal: Path | None = None,
) -> Path:
    """Build the image into the cache and print its directory.

    An image that is already cached is printed without calling Buildroot.
    The OS build is reused across vessels that share ``guest.os``.
    """

    digest = image_hash(vessel, cache)
    image = cache / "images" / digest
    if (image / "Image").is_file() and (image / "rootfs.qcow2").is_file():
        print(image)
        return image

    calls = journal or (cache / "journal")
    tree = ensure_buildroot(vessel.os.version, cache, releases)
    env = {**os.environ, **make_env(cache)}
    guest_external = cache / "external" / "guest"
    write_guest_external(guest_external, tree / _VIRT_LINUX_CONFIG)
    os_dir = cache / "os" / os_hash(vessel.os)
    if not (os_dir / "images" / "Image").is_file():
        _build_os(vessel, cache, tree, os_dir, guest_external, env, calls)
    _build_image(vessel, cache, tree, os_dir, image, guest_external, env, calls, digest)
    print(image)
    return image


def _build_os(
    vessel: Vessel,
    cache: Path,
    tree: Path,
    os_dir: Path,
    guest_external: Path,
    env: Mapping[str, str],
    journal: Path,
) -> None:
    os_dir.parent.mkdir(parents=True, exist_ok=True)
    # Buildroot writes this path into host tools such as fakeroot. The
    # directory has to keep the path it was built at, so a failed build is
    # deleted instead of being renamed into place.
    if os_dir.exists():
        shutil.rmtree(os_dir)
    os_dir.mkdir()
    try:
        apply_defconfig(
            tree,
            os_dir,
            vessel.os,
            journal,
            env=dict(env),
            external=str(guest_external),
            suffix=_suffix(_guest_symbols(guest_external)),
        )
        _make(tree, os_dir, "all", journal, env, str(guest_external))
    except Exception as exc:
        _fail(cache, os_hash(vessel.os), os_dir, exc)


def _build_image(
    vessel: Vessel,
    cache: Path,
    tree: Path,
    os_dir: Path,
    image: Path,
    guest_external: Path,
    env: Mapping[str, str],
    journal: Path,
    digest: str,
) -> None:
    work_parent = cache / "tmp"
    work_parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=".image.", dir=work_parent))
    publishing: Path | None = None
    try:
        _tell("copying guest os")
        _copy_tree(os_dir, staging)
        _retarget_fakeroot(staging / "host")
        vessel_external = staging / "vessel-external"
        write_vessel_external(vessel, cache, vessel_external)
        symbols = _image_symbols(guest_external, vessel_external, _module_names(vessel))
        _set_symbols(staging / ".config", symbols)
        external = f"{guest_external}:{vessel_external}"
        _make(tree, staging, "olddefconfig", journal, env, external)
        _require_symbols(staging / ".config", symbols)
        _make(tree, staging, "all", journal, env, external)
        image.parent.mkdir(parents=True, exist_ok=True)
        publishing = Path(tempfile.mkdtemp(prefix=".out.", dir=image.parent))
        source = staging / "images" / "rootfs.ext2"
        converted = publishing / "rootfs.qcow2"
        _tell("converting rootfs")
        result = subprocess.run(
            ["qemu-img", "convert", "-O", "qcow2", str(source), str(converted)],
            check=False,
            capture_output=True,
            text=True,
            env=dict(env),
        )
        if result.returncode != 0:
            raise PackageError(result.stderr.strip() or "qemu-img convert failed")
        shutil.copyfile(staging / "images" / "Image", publishing / "Image")
        os.rename(publishing, image)
        publishing = None
    except Exception as exc:
        if publishing is not None and publishing.exists():
            shutil.rmtree(publishing, ignore_errors=True)
        _fail(cache, digest, staging, exc)
    finally:
        if staging.exists():
            shutil.rmtree(staging, ignore_errors=True)


class _MakeFailed(Exception):
    def __init__(self, output: str) -> None:
        super().__init__("buildroot make failed")
        self.output = output


def _make(
    tree: Path,
    build: Path,
    target: str,
    journal: Path,
    env: Mapping[str, str],
    external: str,
) -> None:
    _tell(f"buildroot {target}")
    process = subprocess.Popen(
        [
            "make",
            "-C",
            str(tree),
            f"O={build}",
            f"JOURNAL={journal}",
            f"BR2_EXTERNAL={external}",
            f"BR2_DL_DIR={env['BR2_DL_DIR']}",
            target,
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        bufsize=1,
        env=dict(env),
    )
    assert process.stdout is not None
    stream = sys.stdout if sys.stdout.isatty() else None
    chunks: list[str] = []
    for line in process.stdout:
        chunks.append(line)
        if stream is not None:
            stream.write(line)
            stream.flush()
    if process.wait() != 0:
        raise _MakeFailed("".join(chunks))


def _fail(cache: Path, digest: str, staging: Path, exc: Exception) -> None:
    log = cache / "logs" / f"{digest}.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    text = exc.output if isinstance(exc, _MakeFailed) else str(exc)
    log.write_text(text if text.strip() else "build failed\n")
    if staging.exists():
        shutil.rmtree(staging, ignore_errors=True)
    raise PackageError(f"build failed: {log}") from None


def _tell(message: str) -> None:
    if sys.stdout.isatty():
        print(message, flush=True)


def _retarget_fakeroot(host: Path) -> None:
    """Point the copied fakeroot script at this tree.

    The script stores the output directory it was configured in. After a copy
    that path is the original tree, and the preload library is not found.
    """

    script = host / "bin" / "fakeroot"
    if not script.is_file():
        return
    text = script.read_text(errors="replace")
    old = None
    marker = "FAKEROOT_PREFIX="
    for line in text.splitlines():
        if line.startswith(marker):
            old = line[len(marker) :]
            break
    new = str(host)
    if not old or old == new:
        return
    script.write_text(text.replace(old, new))


def _copy_tree(source: Path, destination: Path) -> None:
    """Copy a Buildroot output tree, including symlinks and device nodes."""

    result = subprocess.run(
        ["cp", "-a", f"{source}/.", str(destination)],
        check=False,
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        detail = result.stderr.strip() or "could not copy the os build"
        raise PackageError(detail)


def _driver_files(package: DevicePackage, cache: Path) -> tuple[tuple[str, bytes], ...]:
    driver = package.driver
    if driver is None:
        return ()
    found: list[tuple[str, bytes]] = []
    if driver.kconfig is not None:
        found.append((driver.kconfig, _read(cache, package, driver.kconfig)))
    if driver.module is not None:
        root = _package_dir(cache, package) / driver.module
        for path in sorted(item for item in root.rglob("*") if item.is_file()):
            relative = path.relative_to(_package_dir(cache, package)).as_posix()
            found.append((relative, path.read_bytes()))
    return tuple(found)


def _write_module_package(destination: Path, package: DevicePackage, cache: Path) -> None:
    assert package.driver is not None and package.driver.module is not None
    package_dir = destination / "package" / package.name
    source = _package_dir(cache, package) / package.driver.module
    module_dir = package_dir / "module"
    shutil.copytree(source, module_dir)
    # The kernel build reads Makefile. A module that ships only Kbuild needs one.
    if (module_dir / "Kbuild").is_file() and not (module_dir / "Makefile").is_file():
        (module_dir / "Makefile").write_text("include $(src)/Kbuild\n")
    var = _pkg_var(package.name)
    symbol = _pkg_symbol(package.name)
    (package_dir / f"{package.name}.mk").write_text(
        f"{var}_VERSION = {package.version}\n"
        f"{var}_SITE = $(BR2_EXTERNAL_VESSEL_PATH)/package/{package.name}/module\n"
        f"{var}_SITE_METHOD = local\n"
        f"{var}_LICENSE = GPL-2.0\n"
        "$(eval $(kernel-module))\n"
        "$(eval $(generic-package))\n"
    )
    (package_dir / "Config.in").write_text(
        f"config {symbol}\n"
        f'\tbool "{package.name}"\n'
        "\tdepends on BR2_LINUX_KERNEL\n"
        "\thelp\n"
        f"\t  Kernel module from the {package.name} device package.\n"
    )


def _module_names(vessel: Vessel) -> list[str]:
    names: list[str] = []
    for instance in vessel.instances:
        driver = instance.package.driver
        if driver is None or driver.module is None:
            continue
        if instance.package.name not in names:
            names.append(instance.package.name)
    return names


def _guest_symbols(external: Path) -> dict[str, str]:
    symbols: dict[str, str] = {}
    config = external / "board" / "linux.config"
    if config.is_file():
        symbols["BR2_LINUX_KERNEL_USE_CUSTOM_CONFIG"] = "y"
        symbols["BR2_LINUX_KERNEL_CUSTOM_CONFIG_FILE"] = str(config)
    symbols["BR2_LINUX_KERNEL_CONFIG_FRAGMENT_FILES"] = str(external / "board" / "kernel.fragment")
    symbols["BR2_ROOTFS_OVERLAY"] = str(external / "overlay")
    return symbols


def _image_symbols(
    guest_external: Path, vessel_external: Path, names: list[str]
) -> dict[str, str]:
    symbols = _guest_symbols(guest_external)
    symbols["BR2_LINUX_KERNEL_CONFIG_FRAGMENT_FILES"] = " ".join(
        (
            str(guest_external / "board" / "kernel.fragment"),
            str(vessel_external / "board" / "kernel.fragment"),
        )
    )
    symbols["BR2_ROOTFS_OVERLAY"] = " ".join(
        (str(guest_external / "overlay"), str(vessel_external / "overlay"))
    )
    for name in names:
        symbols[_pkg_symbol(name)] = "y"
    return symbols


def _suffix(symbols: Mapping[str, str]) -> str:
    return "".join(_symbol_line(key, value) + "\n" for key, value in symbols.items())


def _set_symbols(path: Path, symbols: Mapping[str, str]) -> None:
    if not path.is_file():
        raise PackageError("buildroot produced no .config")
    remaining = dict(symbols)
    new_lines: list[str] = []
    for line in path.read_text().splitlines():
        key = _symbol_key(line)
        if key in remaining:
            new_lines.append(_symbol_line(key, remaining.pop(key)))
        else:
            new_lines.append(line)
    for key, value in remaining.items():
        new_lines.append(_symbol_line(key, value))
    path.write_text("\n".join(new_lines) + "\n")


def _require_symbols(path: Path, symbols: Mapping[str, str]) -> None:
    text = path.read_text() if path.is_file() else ""
    for key, value in symbols.items():
        assigned = _assigned(text, key)
        if assigned is None:
            raise PackageError(f"{key} was not set")
        if value in ("y", "n") or value.isdigit():
            ok = assigned == value
        else:
            ok = value in assigned.strip('"')
        if not ok:
            raise PackageError(f"{key} was not set")


def _symbol_key(line: str) -> str | None:
    if line.startswith("# ") and line.endswith(" is not set"):
        return line[2 : -len(" is not set")]
    if line.startswith("#") or "=" not in line:
        return None
    return line.split("=", 1)[0]


def _symbol_line(key: str, value: str) -> str:
    if value == "n":
        return f"# {key} is not set"
    if value == "y" or value.isdigit():
        return f"{key}={value}"
    return f'{key}="{value}"'


def _assigned(config: str, key: str) -> str | None:
    for line in config.splitlines():
        if line.startswith(f"{key}="):
            return line.split("=", 1)[1]
        if line == f"# {key} is not set":
            return "n"
    return None


def _pkg_var(name: str) -> str:
    return name.upper().replace("-", "_")


def _pkg_symbol(name: str) -> str:
    return "BR2_PACKAGE_" + _pkg_var(name)


def _read(cache: Path, package: DevicePackage, relative: str) -> bytes:
    path = _package_dir(cache, package) / relative
    if not path.is_file():
        raise PackageError(f"{package.name} is missing {relative}")
    return path.read_bytes()


def _package_dir(cache: Path, package: DevicePackage) -> Path:
    return cache / "packages" / f"{package.name}-{package.version}"


def _short(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()[:16]
