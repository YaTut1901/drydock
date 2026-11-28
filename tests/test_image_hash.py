"""OS hash, image hash and the bind list. No archives and no Buildroot."""

from pathlib import Path

from drydock.build import bind_list, image_hash, os_hash
from drydock.model import (
    Bus,
    DeviceInstance,
    DevicePackage,
    Driver,
    GuestOs,
    GuestQemu,
    Port,
    Program,
    Scene,
    Stream,
    Vessel,
)
from drydock.vessel import validate_vessel


def _data(kernel: str = "6.18.7", hostname: str | None = None, extra: dict | None = None) -> dict:
    os_config: dict = {
        "type": "buildroot",
        "version": "2026.08",
        "arch": "aarch64",
        "kernel": kernel,
    }
    if hostname is not None:
        os_config["hostname"] = hostname
    if extra is not None:
        os_config["extra"] = extra
    return {
        "apiVersion": "drydock.dev/v1",
        "kind": "Vessel",
        "guest": {"os": os_config, "qemu": {"machine": "virt", "cpu": "cortex-a53"}},
    }


def test_u15_os_hash_follows_the_normalized_guest_and_the_service_version(monkeypatch):
    monkeypatch.setattr("drydock.build.service_version", lambda: "services-v1")
    implied = os_hash(validate_vessel(_data(), {}).os)
    explicit = os_hash(validate_vessel(_data(hostname="drydock"), {}).os)
    assert implied == explicit
    assert implied != os_hash(validate_vessel(_data(kernel="6.18.8"), {}).os)
    assert implied != os_hash(validate_vessel(_data(extra={"BR2_PACKAGE_HTOP": "y"}), {}).os)

    monkeypatch.setattr("drydock.build.service_version", lambda: "services-v2")
    assert os_hash(validate_vessel(_data(), {}).os) != implied


def _os() -> GuestOs:
    return GuestOs("buildroot", "2026.08", "aarch64", "6.18.7", "drydock", "128M", ())


def _package() -> DevicePackage:
    return DevicePackage(
        "drydock.dev/v1",
        "Device",
        "imu",
        "1.0.0",
        None,
        Scene("imu", "scene/imu.py", {"publish_hz": 100}, (Port("cmd", "produces", "gz.msgs.Double_V", False),)),
        Bus("i2c", (0x68, 0x69), 0x68, 256, (), ()),
        Driver("driver/kconfig", "driver/module", "mpu6050", None),
    )


def _files(cache: Path, source: bytes = b"int probe(void) { return 0; }\n", name: str = "airframe.c") -> None:
    root = cache / "packages" / "imu-1.0.0"
    (root / "driver").mkdir(parents=True, exist_ok=True)
    (root / "driver" / "kconfig").write_bytes(b"CONFIG_INV_MPU6050_I2C=y\n")
    module = root / "driver" / "module"
    module.mkdir(exist_ok=True)
    (module / name).write_bytes(source)
    (module / "Kbuild").write_text("obj-m := airframe.o\n")


def _vessel(package: DevicePackage, **changes: object) -> Vessel:
    instance = changes.pop("instance", None)
    return Vessel(
        "drydock.dev/v1",
        "Vessel",
        changes.pop("os", _os()),  # type: ignore[arg-type]
        changes.pop("qemu", GuestQemu("virt", "cortex-a53", 1, 512)),  # type: ignore[arg-type]
        changes.pop("program", None),  # type: ignore[arg-type]
        (instance or DeviceInstance("imu0", package, 0x68, {"publish_hz": 100}, ()),),  # type: ignore[arg-type]
    )


def test_u16_image_hash_ignores_everything_but_the_drivers_and_the_os(tmp_path: Path):
    cache = tmp_path / "cache"
    _files(cache)
    package = _package()
    original = image_hash(_vessel(package), cache)

    assert image_hash(_vessel(package, instance=DeviceInstance("imu0", package, 0x68, {"publish_hz": 50}, ())), cache) == original
    assert image_hash(
        _vessel(package, instance=DeviceInstance("imu0", package, 0x68, {"publish_hz": 100}, (("cmd", "motors/cmd"),))),
        cache,
    ) == original
    assert image_hash(_vessel(package, program=Program("program.squashfs", "/bin/auto", ("--mode",))), cache) == original
    assert image_hash(_vessel(package, qemu=GuestQemu("virt", "cortex-a53", 4, 256)), cache) == original

    bare = {"apiVersion": "drydock.dev/v1", "kind": "Vessel", "guest": _data()["guest"]}
    first = validate_vessel({**bare, "body": {"model": "body/one.sdf"}}, {})
    second = validate_vessel({**bare, "body": {"model": "body/two.sdf"}}, {})
    assert image_hash(first, cache) == image_hash(second, cache)

    moved = image_hash(
        _vessel(package, instance=DeviceInstance("imu0", package, 0x69, {"publish_hz": 100}, ())),
        cache,
    )
    assert moved != original

    (cache / "packages" / "imu-1.0.0" / "driver" / "kconfig").write_text("CONFIG_OTHER=y\n")
    assert image_hash(_vessel(package), cache) != original
    (cache / "packages" / "imu-1.0.0" / "driver" / "kconfig").write_text("CONFIG_INV_MPU6050_I2C=y\n")

    module = cache / "packages" / "imu-1.0.0" / "driver" / "module"
    (module / "airframe.c").write_text("int probe(void) { return 1; }\n")
    changed_source = image_hash(_vessel(package), cache)
    assert changed_source != original
    (module / "airframe.c").unlink()
    (module / "chip.c").write_text("int probe(void) { return 1; }\n")
    assert image_hash(_vessel(package), cache) != changed_source

    other_os = _vessel(package, os=GuestOs("buildroot", "2026.08", "aarch64", "6.19.0", "drydock", "128M", ()))
    _files(cache)
    assert image_hash(other_os, cache) != image_hash(_vessel(package), cache)


def test_u17_bind_list_is_the_bus_instances_in_order():
    imu = DevicePackage(
        "drydock.dev/v1", "Device", "imu-mpu6050", "1.0.0", None,
        Scene("imu", "scene/imu.py", {}, ()),
        Bus("i2c", (0x68, 0x69), 0x68, 256, (), ()),
        Driver("driver/kconfig", None, "mpu6050", None),
    )
    airframe = DevicePackage(
        "drydock.dev/v1", "Device", "airframe", "1.0.0", None,
        Scene("airframe", "scene/airframe.py", {}, ()),
        Bus("i2c", (0x69,), 0x69, 256, (), ()),
        Driver(None, "driver/module", "airframe", None),
    )
    camera = DevicePackage(
        "drydock.dev/v1", "Device", "camera", "1.0.0", None,
        Scene("camera", "scene/camera.py", {}, ()),
        None, None, Stream("video/capture", {}),
    )
    guest = _os()
    qemu = GuestQemu("virt", "cortex-a53", 1, 512)
    vessel = Vessel(
        "drydock.dev/v1", "Vessel", guest, qemu, None,
        (
            DeviceInstance("imu0", imu, 0x68, {}, ()),
            DeviceInstance("airframe0", airframe, 0x69, {}, ()),
            DeviceInstance("cam0", camera, None, {}, ()),
        ),
    )
    assert bind_list(vessel) == "mpu6050 0x68\nairframe 0x69\n"
    wide = Vessel(
        "drydock.dev/v1", "Vessel", guest, qemu, None,
        (DeviceInstance("imu0", imu, 0x0A, {}, ()),),
    )
    assert bind_list(wide) == "mpu6050 0x0a\n"
