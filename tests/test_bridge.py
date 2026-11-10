import struct
import unittest

from drydock.bridge import frame_from_line


class BridgeFrameTests(unittest.TestCase):
    def test_state_line_becomes_register_writes(self) -> None:
        line = (
            "t=0.001 angular_velocity=0.00000,0.44000,0.00000 "
            "orientation=0.70711,0.00000,0.00000,0.70711 "
            "propeller_rpm=4500.0,1000.0,2000.0,3000.0"
        )
        gyro, air = frame_from_line(line)
        self.assertEqual(gyro[:3], bytes((0x68, 0x43, 6)))
        self.assertEqual(struct.unpack(">hhh", gyro[3:]), (0, 413, 0))
        self.assertEqual(air[:3], bytes((0x69, 0x00, 10)))
        self.assertEqual(struct.unpack(">hhhhh", air[3:]), (4500, 1000, 2000, 3000, 9000))

    def test_unrelated_text_is_ignored(self) -> None:
        self.assertIsNone(frame_from_line("not a state line"))


if __name__ == "__main__":
    unittest.main()
