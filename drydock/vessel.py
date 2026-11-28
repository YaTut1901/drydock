"""Check a vessel config against device packages that have already been opened."""

from __future__ import annotations

import copy
import re
import shutil
import subprocess
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import yaml

from drydock.buildroot import BASE_SYMBOLS, RELEASES, field_symbols, header_symbol
from drydock.errors import PackageError
from drydock.manifest import _check_value, kernel_matches
from drydock.model import DeviceInstance, DevicePackage, GuestOs, GuestQemu, Program, Vessel
from drydock.package import unpack_package

_API_VERSION = "drydock.dev/v1"
_KIND = "Vessel"
_TOP_LEVEL = {"apiVersion", "kind", "body", "guest", "devices", "program"}
_DEVICE_KEYS = {"id", "package", "address", "values", "ports"}
_INSTANCE_ID = re.compile(r"^[a-z][a-z0-9_]*$")
_KERNEL_VERSION = re.compile(r"^\d+\.\d+\.\d+$")
_TOPIC = re.compile(r"^[a-z0-9_]+(?:/[a-z0-9_]+)*$")
_HOSTNAME = re.compile(r"^[a-z0-9][a-z0-9-]{0,62}$")
_ROOTFS_SIZE = re.compile(r"^[1-9]\d*[KMG]$")
_EXTRA_KEY = re.compile(r"^BR2_[A-Z0-9_]+$")
_OS_KEYS = {"type", "version", "arch", "kernel", "hostname", "rootfs_size", "extra"}
_QEMU_KEYS = {"machine", "cpu", "cpus", "memory_mb"}
_PROGRAM_KEYS = {"image", "exec", "args"}
_QEMU_BINARIES = {"aarch64": "qemu-system-aarch64"}
_SQUASHFS_MAGIC = b"hsqs"


def validate_vessel(
    data: Mapping[str, Any],
    packages: Mapping[str, DevicePackage],
    *,
    base: Path | None = None,
) -> Vessel:
    """Check a vessel mapping. ``packages`` is keyed by the ``package`` string in the config."""

    if not isinstance(data, Mapping):
        raise PackageError("vessel config must be a mapping")
    _require_exact(data, "apiVersion", _API_VERSION)
    _require_exact(data, "kind", _KIND)
    unknown = set(data) - _TOP_LEVEL
    if unknown:
        name = sorted(unknown)[0]
        raise PackageError(f"unknown field {name}")
    if "guest" not in data:
        raise PackageError("guest is required")
    if not isinstance(data["guest"], Mapping):
        raise PackageError("guest must be a mapping")
    if "body" in data and not isinstance(data["body"], Mapping):
        raise PackageError("body must be a mapping")
    if "program" in data and data["program"] is not None and not isinstance(data["program"], Mapping):
        raise PackageError("program must be a mapping")
    os_config, qemu = _parse_guest(data["guest"])
    program = _parse_program(data.get("program"), base)
    instances = _instances(data.get("devices", []), packages)
    _reject_same_name(instances)
    _reject_streams(instances)
    _assign_addresses(instances)
    _check_kernels(instances, os_config.kernel)
    return Vessel(
        api_version=_API_VERSION,
        kind=_KIND,
        os=os_config,
        qemu=qemu,
        program=program,
        instances=tuple(
            DeviceInstance(
                instance.id,
                instance.package,
                instance.address,
                _merge_values(instance.package, instance.values),
                _bind_ports(instance.package, instance.ports),
            )
            for instance in instances
        ),
    )


def load_vessel(path: str | Path, cache_root: Path | None = None) -> Vessel:
    """Read a vessel file, unpack each package next to it, and check the config.

    A ``package`` path is resolved from the directory that contains the vessel
    file. A package that fails its own check is named in the error, and a
    failed check does not leave that package in the cache.
    """

    vessel_path = Path(path)
    try:
        data = yaml.safe_load(vessel_path.read_text())
    except yaml.YAMLError as exc:
        raise PackageError(f"{vessel_path} is not valid YAML: {exc}") from exc
    if not isinstance(data, Mapping):
        raise PackageError("vessel config must be a mapping")
    packages: dict[str, DevicePackage] = {}
    devices = data.get("devices", [])
    if isinstance(devices, list):
        for device in devices:
            if not isinstance(device, Mapping):
                continue
            raw = device.get("package")
            if not isinstance(raw, str) or raw in packages:
                continue
            archive = raw if Path(raw).is_absolute() else vessel_path.parent / raw
            try:
                packages[raw] = unpack_package(archive, cache_root)
            except PackageError as exc:
                raise PackageError(f"package {raw}: {exc}") from exc
    vessel = validate_vessel(data, packages, base=vessel_path.parent)
    _check_qemu(vessel.qemu, vessel.os.arch)
    return vessel


class _Draft:
    def __init__(
        self,
        id: str,
        package: DevicePackage,
        address: int | None,
        values: Any,
        ports: Any,
    ) -> None:
        self.id = id
        self.package = package
        self.address = address
        self.values = values
        self.ports = ports


def _instances(value: Any, packages: Mapping[str, DevicePackage]) -> list[_Draft]:
    if not isinstance(value, list):
        raise PackageError("devices must be a list")
    drafts: list[_Draft] = []
    seen: set[str] = set()
    for device in value:
        if not isinstance(device, Mapping):
            raise PackageError("a device instance must be a mapping")
        unknown = set(device) - _DEVICE_KEYS
        if unknown:
            name = sorted(unknown)[0]
            raise PackageError(f"unknown device field {name}")
        instance_id = device.get("id")
        if not isinstance(instance_id, str) or _INSTANCE_ID.fullmatch(instance_id) is None:
            raise PackageError(f"id {instance_id!r} is not a device instance id")
        if instance_id in seen:
            raise PackageError(f"id {instance_id!r} is repeated")
        seen.add(instance_id)
        if "package" not in device or device["package"] is None:
            raise PackageError(f"{instance_id} is missing package")
        key = device["package"]
        if not isinstance(key, str) or key not in packages:
            raise PackageError(f"package {key!r} is not available")
        address = device.get("address")
        if address is not None and (isinstance(address, bool) or not isinstance(address, int)):
            raise PackageError(f"address of {instance_id} must be an integer")
        drafts.append(
            _Draft(instance_id, packages[key], address, device.get("values"), device.get("ports"))
        )
    return drafts


def _reject_same_name(instances: list[_Draft]) -> None:
    by_name: dict[str, DevicePackage] = {}
    for instance in instances:
        previous = by_name.get(instance.package.name)
        if previous is None:
            by_name[instance.package.name] = instance.package
            continue
        if previous != instance.package:
            raise PackageError(
                f"two packages declare name {instance.package.name!r}"
            )


def _reject_streams(instances: list[_Draft]) -> None:
    for instance in instances:
        stream = instance.package.stream
        if stream is not None:
            raise PackageError(
                f"package {instance.package.name} has stream {stream.type}, "
                "which this build does not support"
            )


def _assign_addresses(instances: list[_Draft]) -> None:
    used: set[int] = set()
    for instance in instances:
        bus = instance.package.bus
        if bus is None:
            if instance.address is not None:
                raise PackageError(f"{instance.id} has an address but its package has no bus")
            continue
        address = bus.default_address if instance.address is None else instance.address
        if address not in bus.addresses:
            raise PackageError(
                f"address {address:#x} of {instance.id} is not one of {instance.package.name}'s addresses"
            )
        if address in used:
            raise PackageError(f"address {address:#x} is used by two devices")
        used.add(address)
        instance.address = address


def _check_kernels(instances: list[_Draft], kernel: str | None) -> None:
    for instance in instances:
        driver = instance.package.driver
        if driver is None or driver.kernel is None:
            continue
        if kernel is None:
            raise PackageError(
                f"package {instance.package.name} requires kernel {driver.kernel}, "
                "but guest.os.kernel is missing"
            )
        if not kernel_matches(kernel, driver.kernel):
            raise PackageError(
                f"package {instance.package.name} requires kernel {driver.kernel}, "
                f"guest kernel is {kernel}"
            )


def _merge_values(package: DevicePackage, override: Any) -> dict[str, Any]:
    if override is None:
        return copy.deepcopy(package.scene.values)
    if not isinstance(override, Mapping):
        raise PackageError("values of a device must be a mapping")
    return _merge_mapping(package.scene.values, override, "values")


def _merge_mapping(base: Mapping[str, Any], override: Mapping[str, Any], label: str) -> dict[str, Any]:
    merged = copy.deepcopy(dict(base))
    for key, value in override.items():
        if not isinstance(key, str) or key not in base:
            raise PackageError(f"unknown value {label}.{key}")
        _check_value(value, f"{label}.{key}")
        current = base[key]
        if isinstance(current, Mapping) and isinstance(value, Mapping):
            merged[key] = _merge_mapping(current, value, f"{label}.{key}")
        else:
            merged[key] = copy.deepcopy(value)
    return merged


def _bind_ports(package: DevicePackage, raw: Any) -> tuple[tuple[str, str], ...]:
    if raw is None:
        raw = {}
    if not isinstance(raw, Mapping):
        raise PackageError("ports must be a mapping")
    known = {port.name: port for port in package.scene.ports}
    bound: list[tuple[str, str]] = []
    for name, topic in raw.items():
        if name not in known:
            raise PackageError(f"unknown port {name}")
        if not isinstance(topic, str) or _TOPIC.fullmatch(topic) is None:
            raise PackageError(f"port {name} topic {topic!r} is not a relative topic")
        bound.append((name, topic))
    for port in package.scene.ports:
        if port.required and port.name not in raw:
            raise PackageError(f"port {port.name} is required")
    return tuple(bound)


def _parse_guest(guest: Mapping[str, Any]) -> tuple[GuestOs, GuestQemu]:
    unknown = set(guest) - {"os", "qemu"}
    if unknown:
        raise PackageError(f"unknown guest field {sorted(unknown)[0]}")
    if "os" not in guest or "qemu" not in guest:
        raise PackageError("guest.os and guest.qemu are required")
    return _parse_os(guest["os"]), _parse_qemu(guest["qemu"])


def _parse_os(value: Any) -> GuestOs:
    if not isinstance(value, Mapping):
        raise PackageError("guest.os must be a mapping")
    unknown = set(value) - _OS_KEYS
    if unknown:
        raise PackageError(f"unknown guest.os field {sorted(unknown)[0]}")
    if value.get("type") != "buildroot":
        raise PackageError(f"unsupported guest.os.type {value.get('type')!r}; expected 'buildroot'")
    version = value.get("version")
    if version not in RELEASES:
        raise PackageError(f"unsupported buildroot version {version!r}")
    if value.get("arch") != "aarch64":
        raise PackageError(f"unsupported guest.os.arch {value.get('arch')!r}; expected 'aarch64'")
    kernel = value.get("kernel")
    if not isinstance(kernel, str) or _KERNEL_VERSION.fullmatch(kernel) is None:
        raise PackageError(f"guest.os.kernel {kernel!r} is not a kernel version")
    hostname = value.get("hostname", "drydock")
    if not isinstance(hostname, str) or _HOSTNAME.fullmatch(hostname) is None:
        raise PackageError(f"guest.os.hostname {hostname!r} is not a hostname")
    rootfs_size = value.get("rootfs_size", "128M")
    if not isinstance(rootfs_size, str) or _ROOTFS_SIZE.fullmatch(rootfs_size) is None:
        raise PackageError(f"guest.os.rootfs_size {rootfs_size!r} is not a rootfs size")
    return GuestOs(
        "buildroot",
        version,
        "aarch64",
        kernel,
        hostname,
        rootfs_size,
        _parse_extra(value.get("extra"), "aarch64", kernel),
    )


def _parse_extra(value: Any, arch: str, kernel: str) -> tuple[tuple[str, str], ...]:
    if value is None:
        return ()
    if not isinstance(value, Mapping):
        raise PackageError("guest.os.extra must be a mapping")
    reserved = BASE_SYMBOLS | field_symbols(arch) | {header_symbol(kernel)}
    parsed: list[tuple[str, str]] = []
    for key, raw in value.items():
        if not isinstance(key, str) or _EXTRA_KEY.fullmatch(key) is None:
            raise PackageError(f"extra symbol {key!r} is not a Buildroot symbol")
        if key in reserved:
            raise PackageError(f"extra cannot set {key}")
        parsed.append((key, _extra_value(key, raw)))
    return tuple(parsed)


def _extra_value(key: str, value: Any) -> str:
    if isinstance(value, bool):
        return "y" if value else "n"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, str) and value in ("y", "n"):
        return value
    if isinstance(value, str) and "\n" not in value and '"' not in value:
        return value
    raise PackageError(f"extra value of {key} is not allowed")


def _parse_qemu(value: Any) -> GuestQemu:
    if not isinstance(value, Mapping):
        raise PackageError("guest.qemu must be a mapping")
    unknown = set(value) - _QEMU_KEYS
    if unknown:
        raise PackageError(f"unknown guest.qemu field {sorted(unknown)[0]}")
    machine = _qemu_token(value.get("machine"), "machine")
    cpu = _qemu_token(value.get("cpu"), "cpu")
    cpus = _positive(value.get("cpus", 1), "guest.qemu.cpus")
    memory = _positive(value.get("memory_mb", 512), "guest.qemu.memory_mb")
    return GuestQemu(machine, cpu, cpus, memory)


def _qemu_token(value: Any, label: str) -> str:
    if not isinstance(value, str) or value == "" or " " in value:
        raise PackageError(f"guest.qemu.{label} must be a word")
    return value


def _positive(value: Any, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise PackageError(f"{label} must be a positive integer")
    return value


def _parse_program(value: Any, base: Path | None) -> Program | None:
    if value is None:
        return None
    if not isinstance(value, Mapping):
        raise PackageError("program must be a mapping")
    unknown = set(value) - _PROGRAM_KEYS
    if unknown:
        raise PackageError(f"unknown program field {sorted(unknown)[0]}")
    for field in ("image", "exec"):
        if field not in value or value[field] is None:
            raise PackageError(f"program.{field} is required")
    image = value["image"]
    if not isinstance(image, str) or image == "":
        raise PackageError("program.image must be a path")
    exec_path = value["exec"]
    if not isinstance(exec_path, str) or not exec_path.startswith("/"):
        raise PackageError(f"program.exec {exec_path!r} must be an absolute path")
    args = value.get("args", [])
    if not isinstance(args, list) or any(not isinstance(item, str) or "\n" in item for item in args):
        raise PackageError("program.args must be a list of strings without newlines")
    if base is not None:
        _require_squashfs(image, base)
    return Program(image, exec_path, tuple(args))


def _require_squashfs(image: str, base: Path) -> None:
    path = Path(image) if Path(image).is_absolute() else base / image
    if not path.is_file():
        raise PackageError(f"program.image {image} does not exist")
    with path.open("rb") as handle:
        magic = handle.read(4)
    if magic != _SQUASHFS_MAGIC:
        raise PackageError(f"program.image {image} is not a squashfs")


def _check_qemu(qemu: GuestQemu, arch: str) -> None:
    binary = _QEMU_BINARIES[arch]
    if shutil.which(binary) is None:
        raise PackageError(f"{binary} was not found")
    machines = _qemu_help(binary, "-machine")
    cpus = _qemu_help(binary, "-cpu")
    if qemu.machine not in machines.split():
        raise PackageError(f"machine {qemu.machine!r} is not supported by {binary}")
    if qemu.cpu not in cpus.split():
        raise PackageError(f"cpu {qemu.cpu!r} is not supported by {binary}")


def _qemu_help(binary: str, flag: str) -> str:
    completed = subprocess.run([binary, flag, "help"], capture_output=True, text=True, check=False)
    return completed.stdout + completed.stderr


def _require_exact(data: Mapping[str, Any], field: str, expected: str) -> None:
    if field not in data or data[field] is None:
        raise PackageError(f"{field} is required")
    value = data[field]
    if not isinstance(value, str):
        raise PackageError(f"{field} must be a string")
    if value != expected:
        raise PackageError(f"unsupported {field} {value!r}; expected {expected}")
