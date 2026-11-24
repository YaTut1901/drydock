"""Command line client. Each verb is a strategy. ``build`` picks a target the same way."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from drydock.errors import PackageError
from drydock.package import unpack_package
from drydock.registry import select


class PackageArchive:
    """``drydock build`` target for a ``.ddpkg`` archive."""

    def matches(self, path: Path) -> bool:
        return path.suffix == ".ddpkg"

    def run(self, path: Path) -> str:
        package = unpack_package(path)
        return f"{package.name} {package.version}"


BUILD_TARGETS = (PackageArchive(),)


class Build:
    """Check a package archive and unpack it. Vessel and session configs join the target registry."""

    name = "build"

    def add_parser(self, subparsers: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
        parser = subparsers.add_parser("build", help="check a .ddpkg archive and unpack it into the cache")
        parser.add_argument("path", help="path to a .ddpkg archive")
        parser.set_defaults(handler=self)

    def run(self, args: argparse.Namespace) -> int:
        path = Path(args.path)
        target = select(BUILD_TARGETS, path, "build target")
        print(target.run(path))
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
