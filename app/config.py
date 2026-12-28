"""Atomic JSON configuration and download history management."""

from __future__ import annotations

import json
import os
import tempfile
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

APP_ROOT = Path(__file__).resolve().parent.parent
CONFIG_PATH = APP_ROOT / "config.json"
HISTORY_PATH = APP_ROOT / "history.json"
QUEUE_PATH = APP_ROOT / "queue.json"
TEMP_DOWNLOAD_DIR = APP_ROOT / ".tmp_downloads"
LOGS_DIR = APP_ROOT / "logs"

CONFIG_VERSION = 1
MAX_HISTORY_ITEMS = 50


def default_output_dir() -> str:
    """Return a clean default MP3 output folder."""
    music = Path.home() / "Music" / "YToMp3"
    return str(music)


@dataclass
class AppConfig:
    """Persistent user configuration saved in config.json."""

    version: int = CONFIG_VERSION
    output_dir: str = field(default_factory=default_output_dir)
    temp_dir: str = str(TEMP_DOWNLOAD_DIR)
    ffmpeg_path: str = ""
    node_path: str = ""
    default_quality: str = "medium"  # low | medium | high | best | original
    embed_thumbnail: bool = False
    embed_metadata: bool = True
    filename_template: str = "%(title)s [%(id)s].%(ext)s"
    concurrent_fragments: int = 8
    max_parallel_downloads: int = 2
    max_parallel_conversions: int = 1
    http_chunk_mb: int = 10
    auto_paste_clipboard: bool = True
    toast_notifications: bool = True
    playlist_subfolder: bool = True
    playlist_numbering: bool = True
    theme: str = "system"  # system | dark | light

    def normalized(self) -> "AppConfig":
        """Clamp numeric fields and normalize enums to safe values."""
        valid_qualities = {"low", "medium", "high", "best", "original"}
        if self.default_quality not in valid_qualities:
            self.default_quality = "medium"
        valid_themes = {"system", "dark", "light"}
        if self.theme not in valid_themes:
            self.theme = "system"
        self.concurrent_fragments = max(1, min(16, int(self.concurrent_fragments)))
        self.max_parallel_downloads = max(1, min(4, int(self.max_parallel_downloads)))
        self.max_parallel_conversions = max(1, min(4, int(self.max_parallel_conversions)))
        self.http_chunk_mb = max(1, min(32, int(self.http_chunk_mb)))
        if not self.output_dir.strip():
            self.output_dir = default_output_dir()
        if not self.temp_dir.strip():
            self.temp_dir = str(TEMP_DOWNLOAD_DIR)
        if not self.filename_template.strip():
            self.filename_template = "%(title)s [%(id)s].%(ext)s"
        self.version = CONFIG_VERSION
        return self


def _atomic_write_json(path: Path, data: Any) -> None:
    """Write JSON atomically using a temporary file in the same directory."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def load_config(path: Path = CONFIG_PATH) -> AppConfig:
    """Load config.json safely, filling missing keys with defaults."""
    if not path.exists():
        cfg = AppConfig().normalized()
        save_config(cfg, path)
        return cfg

    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            raise ValueError("config root must be an object")
    except Exception:
        cfg = AppConfig().normalized()
        save_config(cfg, path)
        return cfg

    defaults = asdict(AppConfig())
    merged = {k: raw.get(k, v) for k, v in defaults.items()}
    try:
        cfg = AppConfig(**merged).normalized()
    except Exception:
        cfg = AppConfig().normalized()
    return cfg


def save_config(cfg: AppConfig, path: Path = CONFIG_PATH) -> None:
    """Persist AppConfig atomically."""
    _atomic_write_json(path, asdict(cfg.normalized()))


def load_history(path: Path = HISTORY_PATH) -> list[dict[str, Any]]:
    """Load recent download history entries."""
    if not path.exists():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, list):
            return [item for item in data if isinstance(item, dict)][:MAX_HISTORY_ITEMS]
    except Exception:
        pass
    return []


def append_history(entry: dict[str, Any], path: Path = HISTORY_PATH) -> list[dict[str, Any]]:
    """Prepend a download record and keep at most MAX_HISTORY_ITEMS entries."""
    items = load_history(path)
    items.insert(0, entry)
    items = items[:MAX_HISTORY_ITEMS]
    _atomic_write_json(path, items)
    return items


def clear_history(path: Path = HISTORY_PATH) -> None:
    """Clear saved download history."""
    _atomic_write_json(path, [])


def load_queue(path: Path = QUEUE_PATH) -> list[dict[str, Any]]:
    """Load the saved queue (items from the previous session)."""
    if not path.exists():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, list):
            return [item for item in data if isinstance(item, dict)]
    except Exception:
        pass
    return []


def save_queue(records: list[dict[str, Any]], path: Path = QUEUE_PATH) -> None:
    """Persist the queue atomically."""
    _atomic_write_json(path, records)
