"""Errors raised while checking a device package."""


class PackageError(Exception):
    """The package archive or its manifest breaks a device-package rule."""
