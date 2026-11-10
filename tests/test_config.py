import contextlib
import os
import tempfile
import textwrap
import unittest
from pathlib import Path
from unittest import mock

from drydock.config import ConfigError, load_config
from drydock.cli import main

EXAMPLE = textwrap.dedent(
    """\
    scene:
      path: scenes/drone
      mode: gui
    guest:
      image: images/guest.qcow2
      cpus: 2
      memory_mb: 512
    binding:
      object: drone_body
      rate_hz: 50
      devices:
        - id: imu0
          fields: [angular_velocity]
        - id: airframe0
          fields: [propeller_rpm, orientation]
    logger:
      unit: drydock-logger.service
      path: /var/log/drydock/sensors.log
    """
)


class ConfigTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.state = tempfile.TemporaryDirectory()
        self._old_state = os.environ.get("XDG_STATE_HOME")
        os.environ["XDG_STATE_HOME"] = self.state.name
        self.scene = self.root / "scenes" / "drone"
        self.scene.mkdir(parents=True)
        self.image = self.root / "images" / "guest.qcow2"
        self.image.parent.mkdir()
        self.image.write_bytes(b"")
        self.config_path = self.root / "sim.yaml"
        self.config_path.write_text(EXAMPLE, encoding="utf-8")

    def tearDown(self) -> None:
        if self._old_state is None:
            os.environ.pop("XDG_STATE_HOME", None)
        else:
            os.environ["XDG_STATE_HOME"] = self._old_state
        self.state.cleanup()
        self.tmp.cleanup()

    def test_example_config_is_accepted(self) -> None:
        config = load_config(self.config_path)
        self.assertEqual(config.scene_path, self.scene.resolve())
        self.assertEqual(config.image_path, self.image.resolve())
        self.assertEqual(config.object_name, "drone_body")
        self.assertEqual(config.rate_hz, 50.0)
        self.assertEqual(config.devices[0].id, "imu0")
        self.assertEqual(config.devices[1].fields, ("propeller_rpm", "orientation"))

    def test_scene_file_is_accepted(self) -> None:
        world = self.root / "world.sdf"
        world.write_text("<sdf/>", encoding="utf-8")
        self._replace("path: scenes/drone", "path: world.sdf")
        config = load_config(self.config_path)
        self.assertEqual(config.scene_path, world.resolve())

    def test_relative_paths_follow_the_config_file_not_the_cwd(self) -> None:
        other = self.root / "elsewhere"
        other.mkdir()
        with contextlib.chdir(other):
            config = load_config(self.config_path)
        self.assertEqual(config.scene_path, self.scene.resolve())
        self.assertEqual(config.image_path, self.image.resolve())

    def test_missing_scene_is_an_error(self) -> None:
        self.scene.rmdir()
        with self.assertRaisesRegex(ConfigError, "scene path not found"):
            load_config(self.config_path)

    def test_missing_image_is_an_error(self) -> None:
        self.image.unlink()
        with self.assertRaisesRegex(ConfigError, "guest image not found"):
            load_config(self.config_path)

    def test_image_directory_is_an_error(self) -> None:
        self.image.unlink()
        self.image.mkdir()
        with self.assertRaisesRegex(ConfigError, "guest image must be a file"):
            load_config(self.config_path)

    def test_headless_is_reserved(self) -> None:
        self._replace("mode: gui", "mode: headless")
        with self.assertRaisesRegex(ConfigError, "reserved"):
            load_config(self.config_path)

    def test_unknown_field_is_an_error(self) -> None:
        self._replace("angular_velocity", "temperature")
        with self.assertRaisesRegex(ConfigError, "unknown field 'temperature'"):
            load_config(self.config_path)

    def test_duplicate_field_is_an_error(self) -> None:
        text = self.config_path.read_text(encoding="utf-8").replace(
            "fields: [propeller_rpm, orientation]",
            "fields: [angular_velocity]",
        )
        self.config_path.write_text(text, encoding="utf-8")
        with self.assertRaisesRegex(ConfigError, "listed more than once"):
            load_config(self.config_path)

    def test_unknown_key_is_an_error(self) -> None:
        self._replace("memory_mb: 512", "memory_mb: 512\n  build: yocto")
        with self.assertRaisesRegex(ConfigError, "unknown key 'guest.build'"):
            load_config(self.config_path)

    def test_up_prints_ok_and_down_is_idle(self) -> None:
        with mock.patch("drydock.cli.launch_scene", return_value=0) as launch:
            self.assertEqual(main(["up", str(self.config_path)]), 0)
        launch.assert_called_once()
        self.assertEqual(main(["down"]), 0)

    def test_up_rejects_a_scene_directory_without_a_world(self) -> None:
        self.assertEqual(main(["up", str(self.config_path)]), 1)

    def test_up_returns_nonzero_for_a_broken_path(self) -> None:
        self.image.unlink()
        self.assertEqual(main(["up", str(self.config_path)]), 1)

    def _replace(self, old: str, new: str) -> None:
        text = self.config_path.read_text(encoding="utf-8")
        self.assertIn(old, text)
        self.config_path.write_text(text.replace(old, new, 1), encoding="utf-8")


if __name__ == "__main__":
    unittest.main()
