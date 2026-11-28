"""The part of a QEMU command that comes from a built image and a vessel config.

Whoever launches the guest adds the disk overlay, vhost-user devices and the
fw_cfg file. This description only carries what the image and the config decide.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from drydock.errors import PackageError
from drydock.model import Program, Vessel

# Binary and console are properties of the architecture, not of the config.
_ARCH = {"aarch64": ("qemu-system-aarch64", "ttyAMA0")}


@dataclass(frozen=True)
class Drive:
    """One disk. The first is the caller's path; a program image is read-only."""

    path: str
    read_only: bool


@dataclass(frozen=True)
class FwCfg:
    """One fw_cfg record. ``content`` is the text the launcher writes to a file."""

    name: str
    content: str


@dataclass(frozen=True)
class Launch:
    """QEMU command derived from an image and a vessel."""

    binary: str
    machine: str
    cpu: str
    cpus: int
    memory_mb: int
    kernel: Path
    append: str
    drives: tuple[Drive, ...]
    fw_cfg: tuple[FwCfg, ...]

    def argv(self) -> tuple[str, ...]:
        command = [
            self.binary,
            "-machine",
            self.machine,
            "-cpu",
            self.cpu,
            "-smp",
            str(self.cpus),
            "-m",
            str(self.memory_mb),
            "-kernel",
            str(self.kernel),
            "-append",
            self.append,
        ]
        for drive in self.drives:
            mode = "on" if drive.read_only else "off"
            command.extend(["-drive", f"file={drive.path},readonly={mode}"])
        for record in self.fw_cfg:
            command.extend(["-fw_cfg", f"name={record.name},string={record.content}"])
        return tuple(command)


def describe_launch(vessel: Vessel, image: Path, root_disk: Path) -> Launch:
    """Build the launch description. ``root_disk`` is the first disk, supplied by the caller."""

    try:
        binary, console = _ARCH[vessel.os.arch]
    except KeyError as exc:
        raise PackageError(f"no QEMU target for arch {vessel.os.arch}") from exc
    drives = [Drive(str(root_disk), False)]
    records: list[FwCfg] = []
    if vessel.program is not None:
        drives.append(Drive(vessel.program.image, True))
        records.append(FwCfg("opt/drydock/program", program_record(vessel.program)))
    return Launch(
        binary=binary,
        machine=vessel.qemu.machine,
        cpu=vessel.qemu.cpu,
        cpus=vessel.qemu.cpus,
        memory_mb=vessel.qemu.memory_mb,
        kernel=image / "Image",
        append=f"root=/dev/vda rootwait console={console}",
        drives=tuple(drives),
        fw_cfg=tuple(records),
    )


def program_record(program: Program) -> str:
    """fw_cfg text: the executable on the first line, then one argument per line."""

    return "\n".join((program.exec, *program.args)) + "\n"
