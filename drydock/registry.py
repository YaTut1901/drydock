"""One way to pick a strategy by the key the manifest or the command line names."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any, Protocol

from drydock.errors import PackageError


class Variant(Protocol):
    def matches(self, key: Any) -> bool:
        """True when this strategy owns ``key``."""


def select(variants: Sequence[Variant], key: Any, label: str) -> Any:
    """Return the first strategy that owns ``key``.

    Registries are ordered. A strategy that accepts any remaining key stays last.
    """

    for variant in variants:
        if variant.matches(key):
            return variant
    raise PackageError(f"unsupported {label} {key!r}")
