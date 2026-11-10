"""Copy Gazebo object state into the emulated I2C registers."""

from __future__ import annotations

import math
import re
import socket
import struct
import sys
import time

# inv-mpu6050 default full-scale is ±2000 dps. The IIO scale is this many rad/s per LSB.
_GYRO_SCALE = 1064724e-9
_MPU_ADDR = 0x68
_MPU_GYRO = 0x43
_AIRFRAME_ADDR = 0x69

_STATE = re.compile(
    r"angular_velocity=([-0-9.eE]+),([-0-9.eE]+),([-0-9.eE]+)\s+"
    r"orientation=([-0-9.eE]+),([-0-9.eE]+),([-0-9.eE]+),([-0-9.eE]+)\s+"
    r"propeller_rpm=([-0-9.eE]+),([-0-9.eE]+),([-0-9.eE]+),([-0-9.eE]+)"
)


def frame_from_line(line: str) -> list[bytes] | None:
    match = _STATE.search(line)
    if match is None:
        return None
    gx, gy, gz, w, x, y, z, r0, r1, r2, r3 = (float(item) for item in match.groups())
    gyro = struct.pack(">hhh", _lsb(gx), _lsb(gy), _lsb(gz))
    heading = _clamp(round(_yaw_deg(w, x, y, z) * 100.0))
    air = struct.pack(
        ">hhhhh",
        _clamp(round(r0)),
        _clamp(round(r1)),
        _clamp(round(r2)),
        _clamp(round(r3)),
        heading,
    )
    return [_packet(_MPU_ADDR, _MPU_GYRO, gyro), _packet(_AIRFRAME_ADDR, 0, air)]


def main(argv: list[str]) -> int:
    if len(argv) != 3:
        print("usage: bridge.py OBJECT_NAME CONTROL_SOCKET", file=sys.stderr)
        return 2
    object_name, socket_path = argv[1], argv[2]
    from gz.msgs10.stringmsg_pb2 import StringMsg
    from gz.transport13 import Node

    topic = f"/drydock/{object_name}/state"
    out = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
    node = Node()

    def on_message(msg: StringMsg) -> None:
        packets = frame_from_line(msg.data)
        if packets is None:
            return
        for packet in packets:
            out.sendto(packet, socket_path)

    if not node.subscribe(StringMsg, topic, on_message):
        print(f"drydock: cannot subscribe to {topic}", file=sys.stderr)
        return 1
    print(f"drydock: bridge watching {topic}", flush=True)
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        return 130


def _packet(addr: int, reg: int, payload: bytes) -> bytes:
    return bytes((addr, reg, len(payload))) + payload


def _lsb(rad_s: float) -> int:
    return _clamp(round(rad_s / _GYRO_SCALE))


def _clamp(value: int) -> int:
    return max(-32768, min(32767, value))


def _yaw_deg(w: float, x: float, y: float, z: float) -> float:
    siny = 2.0 * (w * z + x * y)
    cosy = 1.0 - 2.0 * (y * y + z * z)
    return math.degrees(math.atan2(siny, cosy))


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
