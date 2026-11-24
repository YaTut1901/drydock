"""Descriptions of a checked device package. Parsing lives elsewhere."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class NeededFile:
    """An archive entry a parsed package part requires, and the error when it is absent."""

    path: str
    missing: str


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
    """Guest driver declared by a package that has a register plane.

    The kconfig fragment and the kernel module are independent parts. Each one
    names the archive file it needs.
    """

    kconfig: str | None
    module: str | None
    i2c_name: str
    kernel: str | None

    def needed_files(self) -> tuple[NeededFile, ...]:
        files: list[NeededFile] = []
        if self.kconfig is not None:
            files.append(NeededFile(self.kconfig, f"{self.kconfig} is missing from the archive"))
        if self.module is not None:
            kbuild = f"{self.module.rstrip('/')}/Kbuild"
            files.append(NeededFile(kbuild, f"{self.module} must contain Kbuild"))
        return tuple(files)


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

    def needed_files(self) -> tuple[NeededFile, ...]:
        return (NeededFile(self.path, f"{self.path} is missing from the archive"),)


@dataclass(frozen=True)
class Stream:
    """Large-data plane. ``format`` is checked by the strategy for ``type``."""

    type: str
    format: dict[str, Any]


@dataclass(frozen=True)
class DevicePackage:
    """The parts of a device package other drydock code can rely on."""

    api_version: str
    kind: str
    name: str
    version: str
    description: str | None
    scene: Scene
    bus: Bus | None = None
    driver: Driver | None = None
    stream: Stream | None = None

    def needed_files(self) -> tuple[NeededFile, ...]:
        files = list(self.scene.needed_files())
        if self.driver is not None:
            files.extend(self.driver.needed_files())
        return tuple(files)
