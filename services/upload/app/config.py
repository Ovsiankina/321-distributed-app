import os
from pathlib import Path


class ConfigError(ValueError):
    """Variable d'environnement illisible."""


def data_dir() -> Path:
    return Path(os.environ.get("UPLOAD_DATA_DIR", "/data/videos"))


def _positive_int(name: str, default: int) -> int:
    raw = os.environ.get(name, str(default))
    try:
        value = int(raw)
    except (TypeError, ValueError) as exc:
        raise ConfigError(f"{name} doit être un entier (reçu {raw!r})") from exc
    if value <= 0:
        raise ConfigError(f"{name} doit être strictement positif")
    return value


def max_upload_bytes() -> int:
    return _positive_int("UPLOAD_MAX_BYTES", 512 * 1024 * 1024)


def transcode_timeout_seconds() -> int:
    return _positive_int("UPLOAD_TRANSCODE_TIMEOUT_SECONDS", 3600)


def amqp_url() -> str:
    return os.environ.get("UPLOAD_AMQP_URL", "").strip()
