"""Load and validate the stage-1 drydock config."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import yaml

ALLOWED_FIELDS = ("angular_velocity", "orientation", "propeller_rpm")
_TOP_KEYS = ("scene", "guest", "binding", "logger")
_SCENE_KEYS = ("path", "mode")
_GUEST_KEYS = ("image", "cpus", "memory_mb")
_BINDING_KEYS = ("object", "rate_hz", "devices")
_DEVICE_KEYS = ("id", "fields")
_LOGGER_KEYS = ("unit", "path")


class ConfigError(Exception):
    """The config file is missing, unreadable, or does not match the contract."""


@dataclass(frozen=True)
class DeviceBinding:
    id: str
    fields: tuple[str, ...]


@dataclass(frozen=True)
class Config:
    config_path: Path
    scene_path: Path
    mode: str
    image_path: Path
    cpus: int
    memory_mb: int
    object_name: str
    rate_hz: float
    devices: tuple[DeviceBinding, ...]
    logger_unit: str
    logger_path: str


def load_config(path: Path) -> Config:
    """Read YAML at `path` and return a config with paths resolved beside that file."""
    config_path = path.expanduser()
    if not config_path.is_file():
        raise ConfigError(f"config file not found: {config_path}")

    try:
        raw = yaml.safe_load(config_path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise ConfigError(f"config is not valid YAML: {exc}") from exc
    except OSError as exc:
        raise ConfigError(f"cannot read config file: {exc}") from exc

    data = _mapping(raw, "config", _TOP_KEYS)
    base = config_path.resolve().parent
    scene = _mapping(data["scene"], "scene", _SCENE_KEYS)
    guest = _mapping(data["guest"], "guest", _GUEST_KEYS)
    binding = _mapping(data["binding"], "binding", _BINDING_KEYS)
    logger = _mapping(data["logger"], "logger", _LOGGER_KEYS)

    mode = _text(scene["mode"], "scene.mode")
    if mode == "headless":
        raise ConfigError("scene.mode 'headless' is reserved and is not available in this version")
    if mode != "gui":
        raise ConfigError("scene.mode must be 'gui'")

    scene_path = _existing_scene(_resolve(base, scene["path"], "scene.path"))
    image_path = _existing_image(_resolve(base, guest["image"], "guest.image"))
    devices = _devices(binding["devices"])

    return Config(
        config_path=config_path.resolve(),
        scene_path=scene_path,
        mode=mode,
        image_path=image_path,
        cpus=_positive_int(guest["cpus"], "guest.cpus"),
        memory_mb=_positive_int(guest["memory_mb"], "guest.memory_mb"),
        object_name=_text(binding["object"], "binding.object"),
        rate_hz=_positive_number(binding["rate_hz"], "binding.rate_hz"),
        devices=devices,
        logger_unit=_text(logger["unit"], "logger.unit"),
        logger_path=_guest_path(logger["path"], "logger.path"),
    )


def _mapping(value: object, label: str, allowed: tuple[str, ...]) -> dict:
    if not isinstance(value, dict):
        raise ConfigError(f"{label} must be a mapping")
    unknown = sorted(set(value) - set(allowed))
    if unknown:
        raise ConfigError(f"unknown key '{label}.{unknown[0]}'")
    for key in allowed:
        if key not in value:
            raise ConfigError(f"missing key '{label}.{key}'")
    return value


def _resolve(base: Path, value: object, label: str) -> Path:
    text = _text(value, label)
    path = Path(text).expanduser()
    if not path.is_absolute():
        path = base / path
    return path


def _existing_scene(path: Path) -> Path:
    if path.is_file() or path.is_dir():
        return path.resolve()
    raise ConfigError(f"scene path not found: {path}")


def _existing_image(path: Path) -> Path:
    if path.is_file():
        return path.resolve()
    if path.is_dir():
        raise ConfigError(f"guest image must be a file: {path}")
    raise ConfigError(f"guest image not found: {path}")


def _devices(value: object) -> tuple[DeviceBinding, ...]:
    if not isinstance(value, list) or not value:
        raise ConfigError("binding.devices must be a non-empty list")
    devices: list[DeviceBinding] = []
    seen_ids: set[str] = set()
    seen_fields: set[str] = set()
    for index, item in enumerate(value):
        label = f"binding.devices[{index}]"
        raw = _mapping(item, label, _DEVICE_KEYS)
        device_id = _text(raw["id"], f"{label}.id")
        if device_id in seen_ids:
            raise ConfigError(f"duplicate device id '{device_id}'")
        seen_ids.add(device_id)
        fields = _fields(raw["fields"], f"{label}.fields", seen_fields)
        devices.append(DeviceBinding(id=device_id, fields=fields))
    return tuple(devices)


def _fields(value: object, label: str, seen_fields: set[str]) -> tuple[str, ...]:
    if not isinstance(value, list) or not value:
        raise ConfigError(f"{label} must be a non-empty list")
    fields: list[str] = []
    for item in value:
        if not isinstance(item, str) or not item.strip():
            raise ConfigError(f"{label} entries must be field names")
        if item not in ALLOWED_FIELDS:
            allowed = ", ".join(ALLOWED_FIELDS)
            raise ConfigError(f"unknown field '{item}' in {label} (allowed: {allowed})")
        if item in seen_fields:
            raise ConfigError(f"field '{item}' is listed more than once")
        seen_fields.add(item)
        fields.append(item)
    return tuple(fields)


def _text(value: object, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ConfigError(f"{label} must be a non-empty string")
    return value.strip()


def _guest_path(value: object, label: str) -> str:
    text = _text(value, label)
    if not text.startswith("/"):
        raise ConfigError(f"{label} must be an absolute path inside the guest")
    return text


def _positive_int(value: object, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ConfigError(f"{label} must be an integer >= 1")
    return value


def _positive_number(value: object, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
        raise ConfigError(f"{label} must be a number > 0")
    return float(value)
