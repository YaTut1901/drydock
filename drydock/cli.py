"""Command line entry for the drydock orchestrator."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from drydock.config import Config, ConfigError, load_config
from drydock.runtime import SceneError, launch_scene, stop_session


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="drydock")
    sub = parser.add_subparsers(dest="command", required=True)

    up = sub.add_parser("up", help="start the scene, the guest, and the bridge")
    up.add_argument("config", type=Path)

    sub.add_parser("down", help="stop the scene, the guest, and the bridge")

    args = parser.parse_args(argv)
    if args.command == "down":
        return stop_session()
    try:
        config = load_config(args.config)
    except ConfigError as exc:
        print(f"drydock: {exc}", file=sys.stderr)
        return 1
    _print_summary(config)
    try:
        return launch_scene(config)
    except SceneError as exc:
        print(f"drydock: {exc}", file=sys.stderr)
        return 1


def _print_summary(config: Config) -> None:
    scene_kind = "directory" if config.scene_path.is_dir() else "file"
    devices = ", ".join(f"{device.id} [{', '.join(device.fields)}]" for device in config.devices)
    print("drydock: config ok", flush=True)
    print(f"  scene: {config.scene_path} ({scene_kind}, mode {config.mode})", flush=True)
    print(f"  guest: {config.image_path} ({config.cpus} cpus, {config.memory_mb} MB)", flush=True)
    print(f"  binding: {config.object_name} @ {config.rate_hz:g} Hz -> {devices}", flush=True)
    print(f"  logger: {config.logger_unit} -> {config.logger_path}", flush=True)


if __name__ == "__main__":
    raise SystemExit(main())
