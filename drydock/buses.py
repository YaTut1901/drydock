"""Register-plane strategies, selected by ``bus.type``."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from drydock.errors import PackageError
from drydock.model import Bus, Region
from drydock.registry import select

_REGISTERS = "registers"


class I2cBus:
    """I2C chip. Register owners are part of this plane, not of every future bus."""

    type = "i2c"
    owners = ("scene", "guest", "const")

    def matches(self, key: str) -> bool:
        return key == self.type

    def parse(self, bus: Mapping[str, Any], registers: Any) -> Bus:
        if "addresses" not in bus or bus["addresses"] is None:
            raise PackageError("bus.addresses is required")
        addresses = _addresses(bus["addresses"])
        if "default_address" not in bus or bus["default_address"] is None:
            raise PackageError("bus.default_address is required")
        default_address = _byte(bus["default_address"], "bus.default_address")
        if default_address not in addresses:
            raise PackageError("bus.default_address must be one of bus.addresses")
        size, reset, regions = _parse_registers(registers)
        return Bus(self.type, addresses, default_address, size, reset, regions)


BUSES = (I2cBus(),)


def parse_bus(data: Mapping[str, Any]) -> Bus | None:
    """Parse the register plane, or return ``None`` when the package has none."""

    if "bus" not in data or data["bus"] is None:
        return None
    bus = data["bus"]
    if not isinstance(bus, Mapping):
        raise PackageError("bus must be a mapping")
    bus_type = bus.get("type")
    if not isinstance(bus_type, str):
        raise PackageError(f"unsupported bus.type {bus_type!r}")
    parser = select(BUSES, bus_type, "bus.type")
    return parser.parse(bus, data.get(_REGISTERS))


def _addresses(value: Any) -> tuple[int, ...]:
    if not isinstance(value, list) or not value:
        raise PackageError("bus.addresses must list at least one address")
    return tuple(_byte(item, "bus address") for item in value)


def _parse_registers(registers: Any) -> tuple[int, tuple[int, ...], tuple[Region, ...]]:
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
    owners = I2cBus.owners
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
        if owner not in owners:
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
