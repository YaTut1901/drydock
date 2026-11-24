"""Open a ``.ddpkg`` archive, check it, and unpack it into the cache."""

from __future__ import annotations

import os
import posixpath
import re
import shutil
import stat
import tempfile
import zipfile
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from drydock.errors import PackageError
from drydock.msgs import known_gz_messages
from drydock.semver import is_semver

API_VERSION = "drydock.dev/v1"
KIND = "Device"
OWNERS = frozenset({"scene", "guest", "const"})


@dataclass(frozen=True)
class Region:
    """One owned span of the register map. ``end`` is inclusive."""

    start: int
    end: int
    owner: str
    forward: bool


@dataclass(frozen=True)
class Bus:
    """Register plane of a device: an I2C chip and its register map."""

    type: str
    addresses: tuple[int, ...]
    default_address: int
    size: int
    reset: tuple[int, ...]
    regions: tuple[Region, ...]


@dataclass(frozen=True)
class Driver:
    """Guest driver declared by a package that has a register plane."""

    kconfig: str | None
    module: str | None
    i2c_name: str
    kernel: str | None


@dataclass(frozen=True)
class Port:
    """A named topic contract between the scene component and the body code."""

    name: str
    direction: str
    msg: str
    required: bool


@dataclass(frozen=True)
class Scene:
    """Python system the package runs inside the vessel model."""

    module: str
    path: str
    values: dict[str, Any]
    ports: tuple[Port, ...]


@dataclass(frozen=True)
class Stream:
    """Large-data plane. ``format`` is checked for the types this spec defines."""

    type: str
    format: dict[str, Any]


@dataclass(frozen=True)
class DevicePackage:
    """The parts of a device package other drydock code can rely on.

    """

    api_version: str
    kind: str
    name: str
    version: str
    description: str | None
    scene: Scene
    bus: Bus | None = None
    driver: Driver | None = None
    stream: Stream | None = None


def validate_manifest(data: Mapping[str, Any]) -> DevicePackage:
    """Check general manifest fields. ``data`` is an already parsed mapping."""

    if not isinstance(data, Mapping):
        raise PackageError("device.yaml must be a mapping")
    api_version = _require_string(data, "apiVersion")
    if api_version != API_VERSION:
        raise PackageError(f"unsupported apiVersion {api_version!r}; expected {API_VERSION}")
    kind = _require_string(data, "kind")
    if kind != KIND:
        raise PackageError(f"unsupported kind {kind!r}; expected {KIND}")
    name = _require_string(data, "name")
    if name == "":
        raise PackageError("name must not be empty")
    version = _require_string(data, "version")
    if not is_semver(version):
        raise PackageError(f"version {version!r} is not a semantic version")
    description = _optional_string(data, "description")
    bus = _parse_bus(data)
    stream = _parse_stream(data)
    driver = _parse_driver(data, required=bus is not None)
    if bus is None and stream is None:
        raise PackageError("a package needs a bus, a stream, or both")
    if bus is None and driver is not None:
        raise PackageError("a stream-only package must not declare a driver")
    return DevicePackage(
        api_version=api_version,
        kind=kind,
        name=name,
        version=version,
        description=description,
        scene=_parse_scene(data),
        bus=bus,
        driver=driver,
        stream=stream,
    )


def load_package(path: str | Path) -> DevicePackage:
    """Open a ``.ddpkg`` archive and return its checked manifest.

    The archive is not unpacked. Only a zip whose name ends in ``.ddpkg`` and
    whose root contains ``device.yaml`` is accepted. Every entry must stay
    inside the archive: an absolute path, a ``..`` segment, or a symlink that
    points outside is rejected.
    """

    archive_path = Path(path)
    if archive_path.suffix != ".ddpkg":
        raise PackageError(f"{archive_path} is not a .ddpkg archive")
    if not archive_path.is_file() or not zipfile.is_zipfile(archive_path):
        raise PackageError(f"{archive_path} is not a zip archive")
    try:
        with zipfile.ZipFile(archive_path) as archive:
            _reject_escaping_entries(archive)
            names = {_entry_name(info.filename) for info in archive.infolist()}
            manifest = _manifest_entry(archive)
            raw = archive.read(manifest)
    except zipfile.BadZipFile as exc:
        raise PackageError(f"{archive_path} is not a zip archive") from exc
    try:
        data = yaml.safe_load(raw)
    except yaml.YAMLError as exc:
        raise PackageError(f"device.yaml is not valid YAML: {exc}") from exc
    package = validate_manifest(data)
    _require_driver_files(package, names)
    if package.scene.path not in names:
        raise PackageError(f"{package.scene.path} is missing from the archive")
    return package


def default_cache_root() -> Path:
    """Cache root from the specification: ``~/.cache/drydock``."""

    return Path.home() / ".cache" / "drydock"


def unpack_package(path: str | Path, cache_root: Path | None = None) -> DevicePackage:
    """Check ``path`` and unpack it to ``<cache>/packages/<name>-<version>``.

    An existing directory for the same name and version is replaced entirely.
    A package that fails the check does not change the cache.
    """

    archive_path = Path(path)
    package = load_package(archive_path)
    if not _is_cache_name(package.name):
        raise PackageError(f"name {package.name!r} cannot be used as a cache directory")
    root = Path(cache_root) if cache_root is not None else default_cache_root()
    destination = root / "packages" / f"{package.name}-{package.version}"
    _extract_replacing(archive_path, destination)
    return package


def entry_name_is_inside(name: str) -> bool:
    """True when a zip entry name cannot leave the archive root."""

    if name == "" or "\\" in name:
        return False
    if name.startswith("/"):
        return False
    return ".." not in posixpath.normpath(name).split("/")


def _is_cache_name(name: str) -> bool:
    return name not in ("", ".", "..") and "/" not in name and "\\" not in name and ".." not in name


def _reject_escaping_entries(archive: zipfile.ZipFile) -> None:
    for info in archive.infolist():
        if not entry_name_is_inside(info.filename):
            raise PackageError(f"archive entry {info.filename!r} is outside the package")
        if not _is_symlink(info):
            continue
        target = archive.read(info).decode("utf-8", "surrogateescape")
        if _symlink_escapes(info.filename, target):
            raise PackageError(f"symlink {info.filename!r} points outside the package")


def _is_symlink(info: zipfile.ZipInfo) -> bool:
    mode = info.external_attr >> 16
    return stat.S_ISLNK(mode)


def _symlink_escapes(entry: str, target: str) -> bool:
    if target == "" or target.startswith("/") or "\\" in target:
        return True
    parent = posixpath.dirname(entry.rstrip("/"))
    resolved = posixpath.normpath(posixpath.join(parent, target))
    return resolved == ".." or resolved.startswith("../") or resolved.startswith("/")


def _extract_replacing(archive_path: Path, destination: Path) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=f".{destination.name}.", dir=destination.parent))
    try:
        with zipfile.ZipFile(archive_path) as archive:
            for info in archive.infolist():
                _extract_entry(archive, info, staging)
        if destination.exists():
            shutil.rmtree(destination)
        os.rename(staging, destination)
    except Exception:
        shutil.rmtree(staging, ignore_errors=True)
        raise


def _extract_entry(archive: zipfile.ZipFile, info: zipfile.ZipInfo, root: Path) -> None:
    name = _entry_name(info.filename)
    if name == "":
        return
    target = root / name
    if name.endswith("/"):
        target.mkdir(parents=True, exist_ok=True)
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    if _is_symlink(info):
        link = archive.read(info).decode("utf-8", "surrogateescape")
        target.symlink_to(link)
        return
    target.write_bytes(archive.read(info))


_DIRECTIONS = frozenset({"produces", "consumes"})
_KERNEL_CONSTRAINT = re.compile(r"^(>=|<=|>|<|==|=)\s*\d+(?:\.\d+)*$")


def _parse_scene(data: Mapping[str, Any]) -> Scene:
    scene = data.get("scene")
    if not isinstance(scene, Mapping):
        raise PackageError("scene.module is required")
    module = scene.get("module")
    path = _scene_module_path(module)
    values = scene.get("values", {})
    if values is None:
        values = {}
    if not isinstance(values, Mapping):
        raise PackageError("scene.values must be a mapping")
    _check_values(values, "scene.values")
    ports = _parse_ports(scene.get("ports", {}))
    return Scene(module, path, dict(values), ports)


def _scene_module_path(module: Any) -> str:
    if (
        not isinstance(module, str)
        or module == ""
        or "/" in module
        or "\\" in module
        or ".." in module
        or module.startswith(".")
    ):
        raise PackageError("scene.module is outside the package")
    return f"scene/{module}.py"


def _check_values(values: Mapping[str, Any], label: str) -> None:
    for key, value in values.items():
        if not isinstance(key, str):
            raise PackageError(f"{label} keys must be strings")
        _check_value(value, f"{label}.{key}")


def _check_value(value: Any, label: str) -> None:
    if isinstance(value, Mapping):
        _check_values(value, label)
        return
    if isinstance(value, list):
        if any(isinstance(item, (list, Mapping)) for item in value):
            raise PackageError(f"{label} must be a list of scalars")
        kinds = {_scalar_kind(item) for item in value}
        if None in kinds or len(kinds) > 1:
            raise PackageError(f"{label} must be a list of scalars of one type")
        if any(isinstance(item, str) and any(character.isspace() for character in item) for item in value):
            raise PackageError(f"{label} list elements must not contain whitespace")
        return
    if _scalar_kind(value) is None:
        raise PackageError(f"{label} must be a scalar, a list of scalars, or a nested mapping")


def _scalar_kind(value: Any) -> str | None:
    if isinstance(value, bool):
        return "bool"
    if isinstance(value, int):
        return "int"
    if isinstance(value, float):
        return "float"
    if isinstance(value, str):
        return "str"
    return None


def _parse_ports(value: Any) -> tuple[Port, ...]:
    if value is None:
        return ()
    if not isinstance(value, Mapping):
        raise PackageError("scene.ports must be a mapping")
    known = known_gz_messages()
    ports: list[Port] = []
    for name, port in value.items():
        if not isinstance(name, str) or not isinstance(port, Mapping):
            raise PackageError("a scene port must be a mapping")
        direction = port.get("direction")
        if direction not in _DIRECTIONS:
            raise PackageError("a port direction must be produces or consumes")
        required = port.get("required")
        if not isinstance(required, bool):
            raise PackageError("port required must be a boolean")
        msg = port.get("msg")
        if not isinstance(msg, str) or msg not in known:
            raise PackageError(f"port msg {msg!r} is not a gz.msgs type")
        ports.append(Port(name, direction, msg, required))
    return tuple(ports)


def _parse_driver(data: Mapping[str, Any], *, required: bool) -> Driver | None:
    if "driver" not in data or data["driver"] is None:
        if required:
            raise PackageError("driver.kconfig or driver.module is required")
        return None
    driver = data["driver"]
    if not isinstance(driver, Mapping):
        raise PackageError("driver must be a mapping")
    kconfig = driver.get("kconfig")
    module = driver.get("module")
    if kconfig is None and module is None:
        raise PackageError("driver.kconfig or driver.module is required")
    if kconfig is not None:
        kconfig = _path_inside(kconfig, "driver.kconfig")
    if module is not None:
        module = _path_inside(module, "driver.module")
    if "i2c_name" not in driver or driver["i2c_name"] is None:
        raise PackageError("driver.i2c_name is required")
    i2c_name = driver["i2c_name"]
    if not isinstance(i2c_name, str) or i2c_name == "":
        raise PackageError("driver.i2c_name must be a string")
    kernel = driver.get("kernel")
    if kernel is not None:
        kernel = _kernel_range(kernel)
    return Driver(kconfig, module, i2c_name, kernel)


def _path_inside(value: Any, label: str) -> str:
    if not isinstance(value, str) or value == "" or not entry_name_is_inside(value):
        raise PackageError(f"{label} is outside the package")
    return value


def _kernel_range(value: Any) -> str:
    if not isinstance(value, str):
        raise PackageError("driver.kernel must be a version range")
    parts = [part.strip() for part in value.split(",") if part.strip() != ""]
    if not parts or any(_KERNEL_CONSTRAINT.fullmatch(part) is None for part in parts):
        raise PackageError(f"driver.kernel {value!r} is not a version range")
    return value


def _require_driver_files(package: DevicePackage, names: set[str]) -> None:
    driver = package.driver
    if driver is None:
        return
    if driver.kconfig is not None and driver.kconfig not in names:
        raise PackageError(f"{driver.kconfig} is missing from the archive")
    if driver.module is not None and f"{driver.module.rstrip('/')}/Kbuild" not in names:
        raise PackageError(f"{driver.module} must contain Kbuild")


def _entry_name(name: str) -> str:
    while name.startswith("./"):
        name = name[2:]
    return name


def _manifest_entry(archive: zipfile.ZipFile) -> zipfile.ZipInfo:
    for info in archive.infolist():
        if _entry_name(info.filename) == "device.yaml" and not info.filename.endswith("/"):
            return info
    raise PackageError("device.yaml must be at the root of the archive")


_VIDEO_PIXELS = frozenset({"rgb8", "yuyv", "grey"})
_AUDIO_TYPES = frozenset({"audio/capture", "audio/playback"})


def _parse_stream(data: Mapping[str, Any]) -> Stream | None:
    if "stream" not in data or data["stream"] is None:
        return None
    stream = data["stream"]
    if not isinstance(stream, Mapping):
        raise PackageError("stream must be a mapping")
    stream_type = stream.get("type")
    fmt = stream.get("format")
    if not isinstance(stream_type, str) or stream_type == "" or not isinstance(fmt, Mapping):
        raise PackageError("stream type and format are required")
    if stream_type == "video/capture":
        _check_video_format(fmt)
    elif stream_type in _AUDIO_TYPES:
        _check_audio_format(fmt)
    return Stream(stream_type, dict(fmt))


def _check_video_format(fmt: Mapping[str, Any]) -> None:
    if fmt.get("pixel") not in _VIDEO_PIXELS:
        raise PackageError("video pixel format must be rgb8, yuyv, or grey")
    for field in ("width", "height", "fps"):
        _positive_int(fmt.get(field), f"video {field}")


def _check_audio_format(fmt: Mapping[str, Any]) -> None:
    for field in ("rate", "channels", "period_ms"):
        _positive_int(fmt.get(field), f"audio {field}")
    if "sample" not in fmt:
        raise PackageError("audio sample is required")
    if fmt.get("sample") != "s16le":
        raise PackageError("audio sample format must be s16le")


def _positive_int(value: Any, label: str) -> None:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise PackageError(f"{label} must be a positive integer")


def _parse_bus(data: Mapping[str, Any]) -> Bus | None:
    if "bus" not in data or data["bus"] is None:
        return None
    bus = data["bus"]
    if not isinstance(bus, Mapping):
        raise PackageError("bus must be a mapping")
    bus_type = bus.get("type")
    if bus_type != "i2c":
        raise PackageError("bus.type must be i2c")
    if "addresses" not in bus or bus["addresses"] is None:
        raise PackageError("bus.addresses is required")
    addresses = _addresses(bus["addresses"])
    if "default_address" not in bus or bus["default_address"] is None:
        raise PackageError("bus.default_address is required")
    default_address = _byte(bus["default_address"], "bus.default_address")
    if default_address not in addresses:
        raise PackageError("bus.default_address must be one of bus.addresses")
    size, reset, regions = _parse_registers(data)
    return Bus(bus_type, addresses, default_address, size, reset, regions)


def _addresses(value: Any) -> tuple[int, ...]:
    if not isinstance(value, list) or not value:
        raise PackageError("bus.addresses must list at least one address")
    return tuple(_byte(item, "bus address") for item in value)


def _parse_registers(data: Mapping[str, Any]) -> tuple[int, tuple[int, ...], tuple[Region, ...]]:
    registers = data.get("registers")
    if not isinstance(registers, Mapping) or "size" not in registers:
        raise PackageError("registers.size is required")
    size = registers["size"]
    if isinstance(size, bool) or not isinstance(size, int) or not 1 <= size <= 256:
        raise PackageError("registers.size must be from 1 to 256")
    reset = _parse_reset(registers.get("reset"), size)
    regions = _parse_regions(registers.get("regions"), size)
    return size, reset, regions


def _parse_reset(value: Any, size: int) -> tuple[int, ...]:
    if value is None:
        return tuple(0 for _ in range(size))
    if not isinstance(value, Mapping):
        raise PackageError("registers.reset must be a mapping")
    registers = [0] * size
    for key, byte in value.items():
        if isinstance(key, bool) or not isinstance(key, int) or key < 0 or key >= size:
            raise PackageError(f"registers.reset key {key!r} is outside the register map")
        registers[key] = _byte(byte, f"registers.reset[{key}]")
    return tuple(registers)


def _parse_regions(value: Any, size: int) -> tuple[Region, ...]:
    if value is None:
        return ()
    if not isinstance(value, list):
        raise PackageError("registers.regions must be a list")
    regions: list[Region] = []
    covered: set[int] = set()
    for region in value:
        if not isinstance(region, Mapping):
            raise PackageError("a register region must be a mapping")
        span = region.get("range")
        if (
            not isinstance(span, list)
            or len(span) != 2
            or any(isinstance(item, bool) or not isinstance(item, int) for item in span)
        ):
            raise PackageError("a region range must be two register addresses")
        start, end = span
        if start < 0 or end >= size or start > end:
            raise PackageError("a region range is outside the register map")
        owner = region.get("owner")
        if owner not in OWNERS:
            raise PackageError("a region owner must be scene, guest, or const")
        forward = region.get("forward", False)
        if not isinstance(forward, bool):
            raise PackageError("region forward must be a boolean")
        overlap = covered.intersection(range(start, end + 1))
        if overlap:
            raise PackageError("register regions overlap")
        covered.update(range(start, end + 1))
        regions.append(Region(start, end, owner, forward))
    return tuple(regions)


def _byte(value: Any, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 255:
        raise PackageError(f"{label} must fit in an unsigned byte")
    return value


def _require_string(data: Mapping[str, Any], field: str) -> str:
    if field not in data or data[field] is None:
        raise PackageError(f"{field} is required")
    value = data[field]
    if not isinstance(value, str):
        raise PackageError(f"{field} must be a string")
    return value


def _optional_string(data: Mapping[str, Any], field: str) -> str | None:
    if field not in data or data[field] is None:
        return None
    value = data[field]
    if not isinstance(value, str):
        raise PackageError(f"{field} must be a string")
    return value
