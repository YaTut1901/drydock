"""Buildroot versions drydock can fetch, and the symbols it generates itself."""

from __future__ import annotations

import hashlib
import io
import os
import shutil
import subprocess
import tarfile
import tempfile
import urllib.request
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from drydock.errors import PackageError
from drydock.model import GuestOs


@dataclass(frozen=True)
class Release:
    """One Buildroot tarball. ``url`` may be ``https`` or ``file``."""

    url: str
    sha256: str


RELEASES = {
    "2026.08": Release(
        "https://buildroot.org/downloads/buildroot-2026.08.tar.xz",
        "87aaca4164ea9d5c8085854953018263f7963f07c22e73a2a2185cc98c581c34",
    ),
}


def render_defconfig(guest: GuestOs) -> str:
    """Defconfig for one guest: base fragment, then fields, then ``extra``."""

    lines = [line for line in BASE_FRAGMENT.splitlines() if line]
    lines.append("BR2_aarch64=y")
    lines.append("BR2_LINUX_KERNEL_CUSTOM_VERSION=y")
    lines.append(f'BR2_LINUX_KERNEL_CUSTOM_VERSION_VALUE="{guest.kernel}"')
    lines.append(f"{header_symbol(guest.kernel)}=y")
    lines.append(f'BR2_TARGET_GENERIC_HOSTNAME="{guest.hostname}"')
    lines.append(f'BR2_TARGET_ROOTFS_EXT2_SIZE="{guest.rootfs_size}"')
    for key, value in guest.extra:
        if value in ("y", "n") or value.isdigit():
            lines.append(f"{key}={value}")
        else:
            lines.append(f'{key}="{value}"')
    return "\n".join(lines) + "\n"


def check_extra(config: str, extra: tuple[tuple[str, str], ...]) -> None:
    """Each ``extra`` symbol must have survived Buildroot's config generation."""

    for key, value in extra:
        found = _assigned(config, key)
        if value == "n":
            ok = found == "n"
        elif value == "y":
            ok = found == "y"
        else:
            ok = found in (value, f'"{value}"')
        if not ok:
            raise PackageError(f"extra symbol {key} was not set")


def apply_defconfig(
    tree: Path,
    build: Path,
    guest: GuestOs,
    journal: Path,
    *,
    env: Mapping[str, str] | None = None,
    external: str | None = None,
    suffix: str = "",
) -> None:
    """Run ``make defconfig`` and reject an ``extra`` symbol the build dropped.

    ``suffix`` holds path-dependent lines (kernel config, fragments, overlay).
    It is not part of ``render_defconfig``, which stays free of host paths.
    """

    build.mkdir(parents=True, exist_ok=True)
    defconfig = build / "drydock_defconfig"
    defconfig.write_text(render_defconfig(guest) + suffix)
    journal.parent.mkdir(parents=True, exist_ok=True)
    command = [
        "make",
        "-C",
        str(tree),
        f"O={build}",
        f"BR2_DEFCONFIG={defconfig}",
        f"JOURNAL={journal}",
        "defconfig",
    ]
    if external:
        command.insert(-1, f"BR2_EXTERNAL={external}")
    result = subprocess.run(command, check=False, capture_output=True, text=True, env=env)
    if result.returncode != 0:
        detail = result.stderr.strip() or result.stdout.strip()
        raise PackageError(detail or "buildroot defconfig failed")
    config_path = build / ".config"
    if not config_path.is_file():
        raise PackageError("buildroot defconfig produced no .config")
    check_extra(config_path.read_text(), guest.extra)


def _assigned(config: str, key: str) -> str | None:
    for line in config.splitlines():
        if line.startswith(f"{key}="):
            return line.split("=", 1)[1]
        if line == f"# {key} is not set":
            return "n"
    return None


def download_dir(cache: Path) -> Path:
    """Shared directory Buildroot reads with ``BR2_DL_DIR``."""

    return cache / "dl"


def make_env(cache: Path) -> dict[str, str]:
    """Environment that points Buildroot at the shared download directory."""

    return {"BR2_DL_DIR": str(download_dir(cache))}


def ensure_buildroot(
    version: str,
    cache: Path,
    releases: Mapping[str, Release] | None = None,
) -> Path:
    """Return the unpacked Buildroot tree for ``version``, fetching it once.

    A checksum mismatch leaves no directory for that version. A later call
    reuses the unpacked tree and does not touch the archive.
    """

    table = RELEASES if releases is None else releases
    if version not in table:
        raise PackageError(f"unsupported buildroot version {version!r}")
    cache.mkdir(parents=True, exist_ok=True)
    download_dir(cache).mkdir(exist_ok=True)
    destination = cache / "buildroot" / version
    if (destination / "Makefile").is_file():
        return destination
    release = table[version]
    blob = _download(release.url)
    digest = hashlib.sha256(blob).hexdigest()
    if digest != release.sha256:
        raise PackageError(f"buildroot {version} checksum does not match")
    parent = destination.parent
    parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=f".{version}.", dir=parent))
    try:
        _extract(blob, staging)
        if not (staging / "Makefile").is_file():
            raise PackageError(f"buildroot {version} archive has no Makefile")
        os.rename(staging, destination)
    except Exception:
        if staging.exists():
            _remove(staging)
        raise
    return destination


def _download(url: str) -> bytes:
    try:
        with urllib.request.urlopen(url) as response:
            return response.read()
    except OSError as exc:
        raise PackageError(f"could not download buildroot: {exc}") from exc


def _extract_filter(member: tarfile.TarInfo, dest_path: str) -> tarfile.TarInfo:
    """``data`` filter, but keep the absolute links Buildroot's skeleton ships.

    Those links point at paths inside the guest (``/etc/init.d/...``), not at
    the host. The member name itself was already checked for escape.
    """

    try:
        return tarfile.data_filter(member, dest_path)
    except tarfile.AbsoluteLinkError:
        return member
    except tarfile.LinkOutsideDestinationError:
        if member.issym():
            return member
        raise


def _extract(blob: bytes, destination: Path) -> None:
    try:
        archive = tarfile.open(fileobj=io.BytesIO(blob), mode="r:*")
    except tarfile.TarError as exc:
        raise PackageError("buildroot archive could not be read") from exc
    with archive:
        prefix = _common_prefix(archive.getmembers())
        for member in archive.getmembers():
            name = member.name
            if prefix and (name == prefix or name.startswith(prefix + "/")):
                name = name[len(prefix) + 1 :]
            if name == "":
                continue
            if not _inside(name):
                raise PackageError("buildroot archive escapes its directory")
            member.name = name
            archive.extract(member, destination, filter=_extract_filter)


def _common_prefix(members: list[tarfile.TarInfo]) -> str:
    names = [member.name for member in members if member.name not in ("", ".")]
    if not names:
        return ""
    first = names[0].split("/")[0]
    if all(name == first or name.startswith(first + "/") for name in names):
        return first
    return ""


def _inside(name: str) -> bool:
    if name.startswith("/") or "\\" in name:
        return False
    return ".." not in Path(name).parts


def _remove(path: Path) -> None:
    shutil.rmtree(path, ignore_errors=True)

# What every drydock guest needs before the vessel's own fields are applied.
BASE_FRAGMENT = """\
BR2_TOOLCHAIN_BUILDROOT=y
BR2_LINUX_KERNEL=y
BR2_TARGET_ROOTFS_EXT2=y
BR2_LINUX_KERNEL_NEEDS_HOST_OPENSSL=y
BR2_KERNEL_HEADERS_AS_KERNEL=y
BR2_TARGET_ROOTFS_EXT2_4=y
BR2_TARGET_GENERIC_GETTY=y
BR2_TARGET_GENERIC_GETTY_PORT="ttyAMA0"
BR2_ROOTFS_DEVICE_CREATION_DYNAMIC_MDEV=y
# BR2_TARGET_ROOTFS_TAR is not set
"""

# Symbols the base fragment writes. ``extra`` cannot override them.
BASE_SYMBOLS = frozenset(
    line.split("=", 1)[0] for line in BASE_FRAGMENT.splitlines() if "=" in line
)


def field_symbols(arch: str) -> frozenset[str]:
    """Symbols translated from ``guest.os`` fields. ``extra`` cannot override them."""

    symbols = {
        "BR2_LINUX_KERNEL_CUSTOM_VERSION",
        "BR2_LINUX_KERNEL_CUSTOM_VERSION_VALUE",
        "BR2_TARGET_GENERIC_HOSTNAME",
        "BR2_TARGET_ROOTFS_EXT2_SIZE",
    }
    if arch == "aarch64":
        symbols.add("BR2_aarch64")
    return frozenset(symbols)


def header_symbol(kernel: str) -> str:
    """Headers series that matches ``guest.os.kernel`` (``6.18.7`` → ``6_18``)."""

    major, minor, _patch = kernel.split(".")
    return f"BR2_PACKAGE_HOST_LINUX_HEADERS_CUSTOM_{major}_{minor}"
