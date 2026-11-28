"""Unit tests for a vessel config. Packages are descriptions, not archives."""

import pytest

from drydock.errors import PackageError
from drydock.model import Bus, DevicePackage, Driver, Port, Scene, Stream
from drydock.vessel import validate_vessel


def _scene(
    values: dict | None = None,
    ports: tuple[Port, ...] = (),
) -> Scene:
    return Scene("sample", "scene/sample.py", {} if values is None else values, ports)


def _bus(addresses: tuple[int, ...] = (0x68, 0x69), default: int = 0x68) -> Bus:
    return Bus("i2c", addresses, default, 256, (), ())


def _package(
    name: str = "imu",
    *,
    version: str = "1.0.0",
    with_bus: bool = True,
    stream: Stream | None = None,
    kernel: str | None = None,
    values: dict | None = None,
    ports: tuple[Port, ...] = (),
) -> DevicePackage:
    bus = _bus() if with_bus else None
    driver = None
    if bus is not None:
        driver = Driver("driver/kconfig", None, name, kernel)
    return DevicePackage(
        "drydock.dev/v1", "Device", name, version, None, _scene(values, ports), bus, driver, stream
    )


def _guest(kernel: str = "6.18.7") -> dict:
    return {
        "os": {
            "type": "buildroot",
            "version": "2026.08",
            "arch": "aarch64",
            "kernel": kernel,
        },
        "qemu": {"machine": "virt", "cpu": "cortex-a53"},
    }


def _vessel(**overrides: object) -> dict:
    data: dict = {
        "apiVersion": "drydock.dev/v1",
        "kind": "Vessel",
        "guest": _guest(),
    }
    data.update(overrides)
    return data


def test_u1_api_version_kind_and_top_level():
    vessel = validate_vessel(_vessel(), {})
    assert vessel.api_version == "drydock.dev/v1"
    assert vessel.kind == "Vessel"
    assert vessel.instances == ()

    for field, bad in (
        ("apiVersion", "drydock.dev/v2"),
        ("kind", "Device"),
    ):
        broken = _vessel()
        broken[field] = bad
        with pytest.raises(PackageError):
            validate_vessel(broken, {})

    missing_guest = _vessel()
    del missing_guest["guest"]
    with pytest.raises(PackageError):
        validate_vessel(missing_guest, {})

    extra = _vessel(name="drone")
    with pytest.raises(PackageError):
        validate_vessel(extra, {})

    for body in ("hull", ["not", "a", "map"]):
        broken = _vessel(body=body)
        with pytest.raises(PackageError):
            validate_vessel(broken, {})

    assert validate_vessel(_vessel(body={"model": "body/model.sdf"}), {}).instances == ()


def test_u2_instance_ids_and_package_names():
    package = _package()
    packages = {"imu.ddpkg": package}
    two = _vessel(
        devices=[
            {"id": "imu0", "package": "imu.ddpkg", "address": 0x68},
            {"id": "imu1", "package": "imu.ddpkg", "address": 0x69},
        ]
    )
    vessel = validate_vessel(two, packages)
    assert [instance.id for instance in vessel.instances] == ["imu0", "imu1"]
    assert all(instance.package == package for instance in vessel.instances)

    repeated = _vessel(
        devices=[
            {"id": "imu0", "package": "imu.ddpkg"},
            {"id": "imu0", "package": "imu.ddpkg", "address": 0x69},
        ]
    )
    with pytest.raises(PackageError):
        validate_vessel(repeated, packages)

    for bad_id in ("Imu0", "0imu", "imu-0"):
        broken = _vessel(devices=[{"id": bad_id, "package": "imu.ddpkg"}])
        with pytest.raises(PackageError):
            validate_vessel(broken, packages)

    missing_package = _vessel(devices=[{"id": "imu0"}])
    with pytest.raises(PackageError):
        validate_vessel(missing_package, packages)

    other = _package(version="2.0.0")
    clash = _vessel(
        devices=[
            {"id": "imu0", "package": "a.ddpkg", "address": 0x68},
            {"id": "imu1", "package": "b.ddpkg", "address": 0x69},
        ]
    )
    with pytest.raises(PackageError, match="imu"):
        validate_vessel(clash, {"a.ddpkg": package, "b.ddpkg": other})


def test_u3_addresses_come_from_the_package_and_stay_unique():
    package = _package()
    packages = {"imu.ddpkg": package}

    defaulted = validate_vessel(_vessel(devices=[{"id": "imu0", "package": "imu.ddpkg"}]), packages)
    assert defaulted.instances[0].address == 0x68

    outside = _vessel(devices=[{"id": "imu0", "package": "imu.ddpkg", "address": 0x50}])
    with pytest.raises(PackageError):
        validate_vessel(outside, packages)

    shared = _vessel(
        devices=[
            {"id": "imu0", "package": "imu.ddpkg"},
            {"id": "imu1", "package": "imu.ddpkg"},
        ]
    )
    with pytest.raises(PackageError):
        validate_vessel(shared, packages)

    split = _vessel(
        devices=[
            {"id": "imu0", "package": "imu.ddpkg", "address": 0x68},
            {"id": "imu1", "package": "imu.ddpkg", "address": 0x69},
        ]
    )
    vessel = validate_vessel(split, packages)
    assert [instance.address for instance in vessel.instances] == [0x68, 0x69]


def test_u4_a_stream_package_is_rejected():
    video = Stream("video/capture", {"pixel": "rgb8", "width": 640, "height": 480, "fps": 30})
    for package in (
        _package(name="camera", with_bus=False, stream=video),
        _package(name="camera", stream=video),
    ):
        config = _vessel(devices=[{"id": "cam0", "package": "camera.ddpkg"}])
        with pytest.raises(PackageError, match="video/capture"):
            validate_vessel(config, {"camera.ddpkg": package})


def test_u7_driver_kernel_must_accept_the_guest_kernel():
    ranged = _package(kernel=">=6.18")
    packages = {"imu.ddpkg": ranged}

    def config(kernel: str) -> dict:
        return _vessel(guest=_guest(kernel), devices=[{"id": "imu0", "package": "imu.ddpkg"}])

    assert validate_vessel(config("6.18.7"), packages).instances[0].package == ranged

    with pytest.raises(PackageError, match=r"imu.*>=6\.18.*6\.17\.2"):
        validate_vessel(config("6.17.2"), packages)

    plain = _package()
    for kernel in ("6.17.2", "6.18.7"):
        accepted = validate_vessel(
            _vessel(guest=_guest(kernel), devices=[{"id": "imu0", "package": "imu.ddpkg"}]),
            {"imu.ddpkg": plain},
        )
        assert accepted.instances[0].address == 0x68


def test_u5_values_merge_over_the_package_defaults():
    package = _package(
        values={
            "publish_hz": 100,
            "link": "base_link",
            "filters": {"lowpass": 10, "highpass": 1},
            "rotor_joints": ["rotor_0_joint", "rotor_1_joint"],
        }
    )
    packages = {"imu.ddpkg": package}

    def instance(values: dict) -> dict:
        return {"id": "imu0", "package": "imu.ddpkg", "values": values}

    replaced = validate_vessel(_vessel(devices=[instance({"publish_hz": 200})]), packages)
    assert replaced.instances[0].values["publish_hz"] == 200
    assert replaced.instances[0].values["link"] == "base_link"
    assert replaced.instances[0].values["filters"] == {"lowpass": 10, "highpass": 1}
    assert replaced.instances[0].values["rotor_joints"] == ["rotor_0_joint", "rotor_1_joint"]

    nested = validate_vessel(_vessel(devices=[instance({"filters": {"lowpass": 20}})]), packages)
    assert nested.instances[0].values["filters"] == {"lowpass": 20, "highpass": 1}

    listed = validate_vessel(
        _vessel(devices=[instance({"rotor_joints": ["only_joint"]})]),
        packages,
    )
    assert listed.instances[0].values["rotor_joints"] == ["only_joint"]

    for values in (
        {"no_such": 1},
        {"filters": {"no_such": 1}},
        {"rotor_joints": ["has a space"]},
    ):
        with pytest.raises(PackageError):
            validate_vessel(_vessel(devices=[instance(values)]), packages)


def test_u6_ports_bind_to_relative_topics():
    required = Port("motor_cmd", "produces", "gz.msgs.Double_V", True)
    optional = Port("status", "consumes", "gz.msgs.StringMsg", False)
    package = _package(ports=(required, optional))
    packages = {"motor.ddpkg": package}

    bound = validate_vessel(
        _vessel(devices=[{"id": "motor0", "package": "motor.ddpkg", "ports": {"motor_cmd": "motors/cmd"}}]),
        packages,
    )
    assert bound.instances[0].ports == (("motor_cmd", "motors/cmd"),)

    for topic in ("/motors/cmd", "motors//cmd", "motors/../cmd", "Motors/cmd"):
        broken = _vessel(
            devices=[{"id": "motor0", "package": "motor.ddpkg", "ports": {"motor_cmd": topic}}]
        )
        with pytest.raises(PackageError):
            validate_vessel(broken, packages)

    unknown = _vessel(
        devices=[{"id": "motor0", "package": "motor.ddpkg", "ports": {"no_such": "motors/cmd"}}]
    )
    with pytest.raises(PackageError):
        validate_vessel(unknown, packages)

    missing = _vessel(devices=[{"id": "motor0", "package": "motor.ddpkg"}])
    with pytest.raises(PackageError):
        validate_vessel(missing, packages)

    only_optional = _package(ports=(optional,))
    unbound = validate_vessel(
        _vessel(devices=[{"id": "motor0", "package": "motor.ddpkg"}]),
        {"motor.ddpkg": only_optional},
    )
    assert unbound.instances[0].ports == ()


def test_u8_guest_requires_os_and_qemu():
    for guest in (
        {"qemu": {"machine": "virt", "cpu": "cortex-a53"}},
        {"os": _guest()["os"]},
        {**_guest(), "console": "ttyAMA0"},
    ):
        with pytest.raises(PackageError):
            validate_vessel(_vessel(guest=guest), {})


def test_u9_os_fields_and_defaults():
    vessel = validate_vessel(_vessel(), {})
    assert vessel.os.hostname == "drydock"
    assert vessel.os.rootfs_size == "128M"
    assert vessel.os.kernel == "6.18.7"

    for os_config in (
        {**_guest()["os"], "type": "yocto"},
        {**_guest()["os"], "version": "1999.01"},
        {**_guest()["os"], "arch": "x86_64"},
        {**_guest()["os"], "kernel": "6.18"},
        {**_guest()["os"], "kernel": "v6.18.7"},
        {**_guest()["os"], "hostname": "-drone"},
        {**_guest()["os"], "hostname": "Drone"},
        {**_guest()["os"], "rootfs_size": "256"},
        {**_guest()["os"], "rootfs_size": "256MB"},
        {**_guest()["os"], "board": "virt"},
    ):
        guest = _guest()
        guest["os"] = os_config
        with pytest.raises(PackageError):
            validate_vessel(_vessel(guest=guest), {})


def test_u10_extra_symbols_cannot_override_generated_ones():
    guest = _guest()
    guest["os"]["extra"] = {"BR2_PACKAGE_HTOP": "y"}
    vessel = validate_vessel(_vessel(guest=guest), {})
    assert vessel.os.extra == (("BR2_PACKAGE_HTOP", "y"),)

    for key, value in (
        ("PACKAGE_HTOP", "y"),
        ("BR2_PACKAGE_HTOP", 'say "hi"'),
        ("BR2_PACKAGE_HTOP", "line\nbreak"),
        ("BR2_PACKAGE_HTOP", ["y"]),
        ("BR2_TARGET_GENERIC_HOSTNAME", "y"),
        ("BR2_LINUX_KERNEL", "y"),
    ):
        broken = _guest()
        broken["os"]["extra"] = {key: value}
        with pytest.raises(PackageError, match=key):
            validate_vessel(_vessel(guest=broken), {})


def test_u11_qemu_fields_and_defaults():
    vessel = validate_vessel(_vessel(), {})
    assert vessel.qemu.cpus == 1
    assert vessel.qemu.memory_mb == 512

    for qemu in (
        {"cpu": "cortex-a53"},
        {"machine": "virt"},
        {"machine": "", "cpu": "cortex-a53"},
        {"machine": "virt ", "cpu": "cortex-a53"},
        {"machine": "virt", "cpu": "cortex a53"},
        {"machine": "virt", "cpu": "cortex-a53", "cpus": 0},
        {"machine": "virt", "cpu": "cortex-a53", "memory_mb": -1},
        {"machine": "virt", "cpu": "cortex-a53", "bios": "none"},
    ):
        guest = _guest()
        guest["qemu"] = qemu
        with pytest.raises(PackageError):
            validate_vessel(_vessel(guest=guest), {})


def test_u12_program_fields():
    program = {"image": "program/hello.squashfs", "exec": "/hello"}
    vessel = validate_vessel(_vessel(program=program), {})
    assert vessel.program is not None
    assert vessel.program.args == ()

    for broken in (
        {"image": "program/hello.squashfs", "exec": "autopilot"},
        {"image": "program/hello.squashfs", "exec": "/hello", "args": ["--mode", 1]},
        {"image": "program/hello.squashfs", "exec": "/hello", "args": ["line\nbreak"]},
        {"exec": "/hello"},
        {"image": "program/hello.squashfs"},
        {"image": "program/hello.squashfs", "exec": "/hello", "env": {}},
    ):
        with pytest.raises(PackageError):
            validate_vessel(_vessel(program=broken), {})
