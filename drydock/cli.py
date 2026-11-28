"""Command line client. Each verb is a strategy. ``build`` picks a target the same way."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from drydock.build import build_vessel
from drydock.errors import PackageError
from drydock.package import default_cache_root, unpack_package
from drydock.registry import select
from drydock.vessel import load_vessel


class PackageArchive:
    """``drydock build`` target for a ``.ddpkg`` archive."""

    def matches(self, path: Path) -> bool:
        return path.suffix == ".ddpkg"

    def run(self, path: Path) -> str | None:
        package = unpack_package(path)
        return f"{package.name} {package.version}"


class VesselConfig:
    """``drydock build`` target for a vessel config. Prints the image directory itself."""

    def matches(self, path: Path) -> bool:
        return path.suffix in {".yaml", ".yml"}

    def run(self, path: Path) -> str | None:
        cache = default_cache_root()
        build_vessel(load_vessel(path, cache), cache)
        return None


BUILD_TARGETS = (PackageArchive(), VesselConfig())


class Build:
    """Check a package archive, or build the image for a vessel config."""

    name = "build"

    def add_parser(self, subparsers: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
        parser = subparsers.add_parser("build", help="check a .ddpkg archive, or build a vessel image")
        parser.add_argument("path", help="path to a .ddpkg archive or a vessel config")
        parser.set_defaults(handler=self)

    def run(self, args: argparse.Namespace) -> int:
        path = Path(args.path)
        target = select(BUILD_TARGETS, path, "build target")
        produced = target.run(path)
        if produced is not None:
            print(produced)
        return 0


COMMANDS = (Build(),)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="drydock")
    commands = parser.add_subparsers(dest="command", required=True)
    for command in COMMANDS:
        command.add_parser(commands)
    args = parser.parse_args(argv)
    try:
        return args.handler.run(args)
    except PackageError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
