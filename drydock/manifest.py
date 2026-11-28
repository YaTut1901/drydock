"""Assemble a ``Device`` manifest from the bus and stream registries."""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

from drydock.archive import entry_name_is_inside
from drydock.buses import parse_bus
from drydock.errors import PackageError
from drydock.model import DevicePackage, Driver, Port, Scene
from drydock.msgs import known_gz_messages
from drydock.registry import select
from drydock.semver import is_semver
from drydock.streams import parse_stream

_KERNEL_RANGE = re.compile(r"^(>=|<=|>|<|==|=)\s*\d+(?:\.\d+)*$")


class DeviceManifest:
    """Parser for ``kind: Device``. The version it accepts is its own."""

    api_version = "drydock.dev/v1"
    kind = "Device"

    def matches(self, key: str) -> bool:
        return key == self.kind

    def parse(self, data: Mapping[str, Any]) -> DevicePackage:
        api_version = _require_string(data, "apiVersion")
        if api_version != self.api_version:
            raise PackageError(f"unsupported apiVersion {api_version!r}; expected {self.api_version}")
        name = _require_string(data, "name")
        if name == "":
            raise PackageError("name must not be empty")
        version = _require_string(data, "version")
        if not is_semver(version):
            raise PackageError(f"version {version!r} is not a semantic version")
        description = _optional_string(data, "description")
        bus = parse_bus(data)
        stream = parse_stream(data)
        driver = _parse_driver(data, required=bus is not None)
        if bus is None and stream is None:
            raise PackageError("a package needs a bus, a stream, or both")
        if bus is None and driver is not None:
            raise PackageError("a stream-only package must not declare a driver")
        return DevicePackage(
            api_version=api_version,
            kind=self.kind,
            name=name,
            version=version,
            description=description,
            scene=_parse_scene(data),
            bus=bus,
            driver=driver,
            stream=stream,
        )


MANIFESTS = (DeviceManifest(),)


def validate_manifest(data: Mapping[str, Any]) -> DevicePackage:
    """Check a manifest mapping. ``kind`` selects the parser."""

    if not isinstance(data, Mapping):
        raise PackageError("device.yaml must be a mapping")
    kind = _require_string(data, "kind")
    parser = select(MANIFESTS, kind, "kind")
    return parser.parse(data)


def require_archive_files(package: DevicePackage, names: set[str]) -> None:
    """Each parsed part names the archive entries it needs."""

    for needed in package.needed_files():
        if needed.path not in names:
            raise PackageError(needed.missing)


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
    return Scene(str(module), path, dict(values), ports)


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
    directions = ("produces", "consumes")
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
        if direction not in directions:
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
    if not parts or any(_KERNEL_RANGE.fullmatch(part) is None for part in parts):
        raise PackageError(f"driver.kernel {value!r} is not a version range")
    return value


def kernel_matches(version: str, spec: str) -> bool:
    """True when a ``major.minor.patch`` kernel satisfies a ``driver.kernel`` range."""

    got = _version_tuple(version)
    for part in spec.split(","):
        part = part.strip()
        if part == "":
            continue
        for operator in (">=", "<=", "==", ">", "<", "="):
            if part.startswith(operator):
                want = _version_tuple(part[len(operator):].strip())
                if not _compare(got, operator, want):
                    return False
                break
    return True


def _version_tuple(value: str) -> tuple[int, ...]:
    return tuple(int(part) for part in value.split("."))


def _compare(got: tuple[int, ...], operator: str, want: tuple[int, ...]) -> bool:
    width = max(len(got), len(want))
    left = got + (0,) * (width - len(got))
    right = want + (0,) * (width - len(want))
    if operator in ("==", "="):
        return left == right
    if operator == ">=":
        return left >= right
    if operator == "<=":
        return left <= right
    if operator == ">":
        return left > right
    return left < right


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
