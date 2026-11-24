"""Unit tests for general manifest fields. No archive and no filesystem."""

import pytest

from drydock.errors import PackageError
from drydock.package import entry_name_is_inside, validate_manifest


def test_u1_api_version_and_kind(manifest):
    package = validate_manifest(manifest)
    assert package.api_version == "drydock.dev/v1"
    assert package.kind == "Device"

    for field, bad in (
        ("apiVersion", "drydock.dev/v2"),
        ("kind", "Base"),
    ):
        broken = dict(manifest)
        broken[field] = bad
        with pytest.raises(PackageError):
            validate_manifest(broken)
        removed = dict(manifest)
        del removed[field]
        with pytest.raises(PackageError):
            validate_manifest(removed)


def test_u2_name_version_and_description(manifest):
    for field in ("name", "version"):
        broken = dict(manifest)
        del broken[field]
        with pytest.raises(PackageError):
            validate_manifest(broken)

    for version in ("1.0", "v1.0.0", "abc"):
        broken = dict(manifest)
        broken["version"] = version
        with pytest.raises(PackageError):
            validate_manifest(broken)

    for version in ("1.0.0", "1.0.0-rc.1"):
        accepted = dict(manifest)
        accepted["version"] = version
        assert validate_manifest(accepted).version == version

    without_description = dict(manifest)
    del without_description["description"]
    assert validate_manifest(without_description).description is None


def test_u4_bus_type_and_addresses(bus_manifest):
    assert validate_manifest(bus_manifest).bus.addresses == (0x68, 0x69)

    wrong_type = dict(bus_manifest)
    wrong_type["bus"] = dict(bus_manifest["bus"])
    wrong_type["bus"]["type"] = "spi"
    with pytest.raises(PackageError):
        validate_manifest(wrong_type)

    missing_addresses = dict(bus_manifest)
    missing_addresses["bus"] = dict(bus_manifest["bus"])
    del missing_addresses["bus"]["addresses"]
    with pytest.raises(PackageError):
        validate_manifest(missing_addresses)

    wide = dict(bus_manifest)
    wide["bus"] = dict(bus_manifest["bus"], addresses=[0xFF], default_address=0xFF)
    assert validate_manifest(wide).bus.default_address == 0xFF

    for address in (0x100, -1):
        broken = dict(bus_manifest)
        broken["bus"] = dict(bus_manifest["bus"], addresses=[address], default_address=address)
        with pytest.raises(PackageError):
            validate_manifest(broken)

    unknown_default = dict(bus_manifest)
    unknown_default["bus"] = dict(bus_manifest["bus"], default_address=0x10)
    with pytest.raises(PackageError):
        validate_manifest(unknown_default)


def test_u5_register_map_size_and_reset(bus_manifest):
    without_size = dict(bus_manifest)
    del without_size["registers"]
    with pytest.raises(PackageError):
        validate_manifest(without_size)

    full = dict(bus_manifest)
    full["registers"] = {"size": 256}
    assert validate_manifest(full).bus.size == 256

    too_big = dict(bus_manifest)
    too_big["registers"] = {"size": 257}
    with pytest.raises(PackageError):
        validate_manifest(too_big)

    size = bus_manifest["registers"]["size"]
    edge = dict(bus_manifest)
    edge["registers"] = {"size": size, "reset": {size - 1: 1}}
    assert validate_manifest(edge).bus.reset[size - 1] == 1

    for reset in ({size: 0}, {0: 256}, {0: -1}):
        broken = dict(bus_manifest)
        broken["registers"] = {"size": size, "reset": reset}
        with pytest.raises(PackageError):
            validate_manifest(broken)


def test_u6_missing_reset_values_are_zero(bus_manifest):
    package = validate_manifest(bus_manifest)
    assert package.bus.reset == tuple(0 for _ in range(package.bus.size))

    with_const = dict(bus_manifest)
    with_const["registers"] = {
        "size": 16,
        "regions": [{"range": [0, 1], "owner": "const"}],
    }
    package = validate_manifest(with_const)
    assert package.bus.reset[0] == 0
    assert package.bus.reset[1] == 0


def test_u7_region_range_owner_and_forward(bus_manifest):
    outside = dict(bus_manifest)
    outside["registers"] = {
        "size": 16,
        "regions": [{"range": [0, 16], "owner": "scene"}],
    }
    with pytest.raises(PackageError):
        validate_manifest(outside)

    bad_owner = dict(bus_manifest)
    bad_owner["registers"] = {
        "size": 16,
        "regions": [{"range": [0, 1], "owner": "host"}],
    }
    with pytest.raises(PackageError):
        validate_manifest(bad_owner)

    bad_forward = dict(bus_manifest)
    bad_forward["registers"] = {
        "size": 16,
        "regions": [{"range": [0, 1], "owner": "guest", "forward": "yes"}],
    }
    with pytest.raises(PackageError):
        validate_manifest(bad_forward)


def test_u8_regions_must_not_overlap(bus_manifest):
    def regions(*spans: tuple[int, int]):
        data = dict(bus_manifest)
        data["registers"] = {
            "size": 16,
            "regions": [{"range": list(span), "owner": "scene"} for span in spans],
        }
        return data

    for spans in (((0x00, 0x03), (0x03, 0x05)), ((0x00, 0x05), (0x01, 0x02))):
        with pytest.raises(PackageError):
            validate_manifest(regions(*spans))

    package = validate_manifest(regions((0x00, 0x03), (0x04, 0x07)))
    assert [(region.start, region.end) for region in package.bus.regions] == [
        (0x00, 0x03),
        (0x04, 0x07),
    ]


def test_u9_driver_fields(bus_manifest):
    missing = dict(bus_manifest)
    missing["driver"] = {}
    with pytest.raises(PackageError):
        validate_manifest(missing)
    del missing["driver"]
    with pytest.raises(PackageError):
        validate_manifest(missing)

    for driver in (
        {"kconfig": "driver/kconfig", "i2c_name": "sample"},
        {"module": "driver/module", "i2c_name": "sample"},
        {"kconfig": "driver/kconfig", "module": "driver/module", "i2c_name": "sample"},
    ):
        accepted = dict(bus_manifest)
        accepted["driver"] = driver
        package = validate_manifest(accepted)
        assert package.driver.i2c_name == "sample"

    no_name = dict(bus_manifest)
    no_name["driver"] = {"kconfig": "driver/kconfig"}
    with pytest.raises(PackageError):
        validate_manifest(no_name)

    ranged = dict(bus_manifest)
    ranged["driver"] = {"kconfig": "driver/kconfig", "i2c_name": "sample", "kernel": ">=6.18"}
    assert validate_manifest(ranged).driver.kernel == ">=6.18"

    broken = dict(bus_manifest)
    broken["driver"] = {"kconfig": "driver/kconfig", "i2c_name": "sample", "kernel": "abc"}
    with pytest.raises(PackageError):
        validate_manifest(broken)


def test_u18_driver_paths_stay_inside(bus_manifest):
    for field, path in (("kconfig", "../../etc/kconfig"), ("module", "/abs")):
        broken = dict(bus_manifest)
        broken["driver"] = {"i2c_name": "sample", field: path}
        with pytest.raises(PackageError):
            validate_manifest(broken)


def test_u10_scene_module_is_required(manifest):
    missing = dict(manifest)
    del missing["scene"]
    with pytest.raises(PackageError):
        validate_manifest(missing)

    without_module = dict(manifest)
    without_module["scene"] = {}
    with pytest.raises(PackageError):
        validate_manifest(without_module)


def test_u11_scene_value_types(manifest):
    accepted = dict(manifest)
    accepted["scene"] = {
        "module": "sample",
        "values": {
            "link": "base_link",
            "publish_hz": 100,
            "enabled": True,
            "joints": ["rotor_0", "rotor_1"],
            "filters": {"lowpass": 10},
        },
    }
    values = validate_manifest(accepted).scene.values
    assert values["joints"] == ["rotor_0", "rotor_1"]
    assert values["filters"] == {"lowpass": 10}

    for bad in (
        {"joints": ["rotor 0"]},
        {"rows": [[1, 2]]},
        {"mixed": [1, "a"]},
    ):
        broken = dict(manifest)
        broken["scene"] = {"module": "sample", "values": bad}
        with pytest.raises(PackageError):
            validate_manifest(broken)


def test_u12_scene_ports(manifest):
    def with_port(**port: object):
        data = dict(manifest)
        data["scene"] = {
            "module": "sample",
            "ports": {"motor_cmd": port},
        }
        return data

    package = validate_manifest(
        with_port(direction="produces", msg="gz.msgs.Double_V", required=True)
    )
    assert package.scene.ports[0].msg == "gz.msgs.Double_V"

    with pytest.raises(PackageError):
        validate_manifest(with_port(direction="sideways", msg="gz.msgs.Double_V", required=True))
    with pytest.raises(PackageError):
        validate_manifest(with_port(direction="produces", msg="gz.msgs.Double_V", required="yes"))
    with pytest.raises(PackageError):
        validate_manifest(with_port(direction="produces", msg="gz.msgs.NoSuchType", required=True))


def test_u18_scene_module_stays_inside(manifest):
    broken = dict(manifest)
    broken["scene"] = {"module": "../evil"}
    with pytest.raises(PackageError):
        validate_manifest(broken)


def test_u3_a_package_needs_a_bus_or_a_stream(manifest, bus_manifest):
    assert validate_manifest(manifest).stream.type == "video/capture"
    assert validate_manifest(manifest).bus is None

    bus_only = dict(manifest)
    del bus_only["stream"]
    bus_only["bus"] = {"type": "i2c", "addresses": [0x68], "default_address": 0x68}
    bus_only["registers"] = {"size": 16}
    bus_only["driver"] = {"kconfig": "driver/kconfig", "i2c_name": "sample"}
    assert validate_manifest(bus_only).bus.type == "i2c"
    assert validate_manifest(bus_only).stream is None

    both = validate_manifest(bus_manifest)
    assert both.bus is not None and both.stream is not None

    neither = dict(manifest)
    del neither["stream"]
    with pytest.raises(PackageError):
        validate_manifest(neither)


def test_u13_video_capture_format(manifest):
    for pixel in ("rgb8", "yuyv", "grey"):
        data = dict(manifest)
        data["stream"] = {
            "type": "video/capture",
            "format": {"pixel": pixel, "width": 640, "height": 480, "fps": 30},
        }
        assert validate_manifest(data).stream.format["pixel"] == pixel

    bad_pixel = dict(manifest)
    bad_pixel["stream"] = {
        "type": "video/capture",
        "format": {"pixel": "bayer", "width": 640, "height": 480, "fps": 30},
    }
    with pytest.raises(PackageError):
        validate_manifest(bad_pixel)

    for field in ("pixel", "width", "height", "fps"):
        fmt = {"pixel": "rgb8", "width": 640, "height": 480, "fps": 30}
        del fmt[field]
        broken = dict(manifest)
        broken["stream"] = {"type": "video/capture", "format": fmt}
        with pytest.raises(PackageError):
            validate_manifest(broken)


def test_u14_audio_format(manifest):
    for stream_type in ("audio/capture", "audio/playback"):
        data = dict(manifest)
        data["stream"] = {
            "type": stream_type,
            "format": {"rate": 48000, "channels": 1, "sample": "s16le", "period_ms": 20},
        }
        assert validate_manifest(data).stream.type == stream_type

    for field in ("rate", "channels", "sample", "period_ms"):
        fmt = {"rate": 48000, "channels": 1, "sample": "s16le", "period_ms": 20}
        del fmt[field]
        broken = dict(manifest)
        broken["stream"] = {"type": "audio/capture", "format": fmt}
        with pytest.raises(PackageError):
            validate_manifest(broken)


def test_u15_unknown_stream_type_is_not_checked_here(manifest):
    data = dict(manifest)
    data["stream"] = {"type": "lidar/scan", "format": {"beams": 32}}
    package = validate_manifest(data)
    assert package.stream.type == "lidar/scan"
    assert package.stream.format == {"beams": 32}


def test_u16_stream_and_bus_combinations(manifest, bus_manifest):
    with_driver = dict(manifest)
    with_driver["driver"] = {"kconfig": "driver/kconfig", "i2c_name": "sample"}
    with pytest.raises(PackageError):
        validate_manifest(with_driver)

    bad_bus = dict(manifest)
    bad_bus["bus"] = {"type": "spi", "addresses": [0x68], "default_address": 0x68}
    bad_bus["registers"] = {"size": 16}
    bad_bus["driver"] = {"kconfig": "driver/kconfig", "i2c_name": "sample"}
    with pytest.raises(PackageError):
        validate_manifest(bad_bus)

    bad_stream = dict(bus_manifest)
    bad_stream["stream"] = {
        "type": "video/capture",
        "format": {"pixel": "bayer", "width": 640, "height": 480, "fps": 30},
    }
    with pytest.raises(PackageError):
        validate_manifest(bad_stream)


def test_u17_archive_entry_names_stay_inside():
    assert entry_name_is_inside("scene/a.py")
    assert entry_name_is_inside("driver/module/Kbuild")
    assert not entry_name_is_inside("/etc/passwd")
    assert not entry_name_is_inside("../x")
    assert not entry_name_is_inside("scene/../../x")
