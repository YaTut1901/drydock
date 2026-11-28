"""QEMU launch description. No QEMU process is started."""

from pathlib import Path

from drydock.launch import describe_launch
from drydock.model import GuestOs, GuestQemu, Program, Vessel


def _vessel(program: Program | None) -> Vessel:
    return Vessel(
        "drydock.dev/v1",
        "Vessel",
        GuestOs("buildroot", "2026.08", "aarch64", "6.18.7", "drone", "256M", ()),
        GuestQemu("virt", "cortex-a53", 2, 512),
        program,
        (),
    )


def test_u18_launch_description_comes_from_the_image_and_the_config(tmp_path: Path):
    image = tmp_path / "image"
    disk = tmp_path / "overlay.qcow2"
    program = Program("program/autopilot.squashfs", "/usr/bin/autopilot", ("--mode", "test"))
    launch = describe_launch(_vessel(program), image, disk)
    argv = launch.argv()

    assert argv[0] == "qemu-system-aarch64"
    assert argv[argv.index("-machine") + 1] == "virt"
    assert argv[argv.index("-cpu") + 1] == "cortex-a53"
    assert argv[argv.index("-smp") + 1] == "2"
    assert argv[argv.index("-m") + 1] == "512"
    assert argv[argv.index("-kernel") + 1] == str(image / "Image")
    assert argv[argv.index("-append") + 1] == "root=/dev/vda rootwait console=ttyAMA0"
    assert f"file={disk},readonly=off" in argv
    assert "file=program/autopilot.squashfs,readonly=on" in argv
    assert launch.fw_cfg[0].name == "opt/drydock/program"
    assert launch.fw_cfg[0].content == "/usr/bin/autopilot\n--mode\ntest\n"

    bare = describe_launch(_vessel(None), image, disk)
    assert len(bare.drives) == 1
    assert bare.drives[0].path == str(disk)
    assert bare.fw_cfg == ()
    assert "-fw_cfg" not in bare.argv()
