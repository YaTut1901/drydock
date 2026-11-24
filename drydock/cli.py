"""Command line client. ``build`` checks a package and unpacks it without a daemon."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from drydock.errors import PackageError
from drydock.package import unpack_package


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="drydock")
    commands = parser.add_subparsers(dest="command", required=True)
    build = commands.add_parser("build", help="check a .ddpkg archive and unpack it into the cache")
    build.add_argument("path", help="path to a .ddpkg archive")
    args = parser.parse_args(argv)
    if args.command == "build":
        return _build(Path(args.path))
    return 2


def _build(path: Path) -> int:
    try:
        package = unpack_package(path)
    except PackageError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(f"{package.name} {package.version}")
    return 0
