"""Stream-plane strategies, selected by ``stream.type``.

``video/capture`` and the two audio types that share one format come first.
Anything else is accepted by the last strategy without checking ``format``.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from drydock.errors import PackageError
from drydock.model import Stream
from drydock.registry import select


class VideoCapture:
    """RGB, YUYV and grey frames share width, height and fps."""

    type = "video/capture"
    pixels = ("rgb8", "yuyv", "grey")

    def matches(self, key: str) -> bool:
        return key == self.type

    def parse(self, stream_type: str, fmt: Mapping[str, Any]) -> Stream:
        if fmt.get("pixel") not in self.pixels:
            raise PackageError(f"video pixel format must be {', '.join(self.pixels)}")
        for field in ("width", "height", "fps"):
            _positive_int(fmt.get(field), f"video {field}")
        return Stream(stream_type, dict(fmt))


class AudioStream:
    """Capture and playback use the same PCM format, so they are one strategy."""

    types = ("audio/capture", "audio/playback")

    def matches(self, key: str) -> bool:
        return key in self.types

    def parse(self, stream_type: str, fmt: Mapping[str, Any]) -> Stream:
        for field in ("rate", "channels", "period_ms"):
            _positive_int(fmt.get(field), f"audio {field}")
        if "sample" not in fmt:
            raise PackageError("audio sample is required")
        if fmt.get("sample") != "s16le":
            raise PackageError("audio sample format must be s16le")
        return Stream(stream_type, dict(fmt))


class UncheckedStream:
    """A stream type this version does not describe. Compatibility belongs to the base."""

    def matches(self, key: str) -> bool:
        return True

    def parse(self, stream_type: str, fmt: Mapping[str, Any]) -> Stream:
        return Stream(stream_type, dict(fmt))


STREAMS = (VideoCapture(), AudioStream(), UncheckedStream())


def parse_stream(data: Mapping[str, Any]) -> Stream | None:
    """Parse the stream plane, or return ``None`` when the package has none."""

    if "stream" not in data or data["stream"] is None:
        return None
    stream = data["stream"]
    if not isinstance(stream, Mapping):
        raise PackageError("stream must be a mapping")
    stream_type = stream.get("type")
    fmt = stream.get("format")
    if not isinstance(stream_type, str) or stream_type == "" or not isinstance(fmt, Mapping):
        raise PackageError("stream type and format are required")
    parser = select(STREAMS, stream_type, "stream.type")
    return parser.parse(stream_type, fmt)


def _positive_int(value: Any, label: str) -> None:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise PackageError(f"{label} must be a positive integer")
