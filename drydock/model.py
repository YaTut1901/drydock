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
class DeviceInstance:
    """One package attached to a vessel.

    ``values`` are the package defaults with the instance overrides merged in.
    ``ports`` binds each declared port name to a relative topic.
    """

    id: str
    package: DevicePackage
    address: int | None
    values: dict[str, Any]
    ports: tuple[tuple[str, str], ...]


@dataclass(frozen=True)
class GuestOs:
    """Guest operating system described in the vessel config, with defaults filled in."""

    type: str
    version: str
    arch: str
    kernel: str
    hostname: str
    rootfs_size: str
    extra: tuple[tuple[str, str], ...]


@dataclass(frozen=True)
class GuestQemu:
    """The part of the QEMU command the vessel author chooses."""

    machine: str
    cpu: str
    cpus: int
    memory_mb: int


@dataclass(frozen=True)
class Program:
    """Central process. ``image`` is the path as written in the config."""

    image: str
    exec: str
    args: tuple[str, ...]


@dataclass(frozen=True)
class Vessel:
    """A checked vessel config."""

    api_version: str
    kind: str
    os: GuestOs
    qemu: GuestQemu
    program: Program | None
    instances: tuple[DeviceInstance, ...]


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
