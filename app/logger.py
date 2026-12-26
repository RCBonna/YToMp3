"""Rotating file logger for YToMp3 (works cleanly under pythonw.exe)."""

from __future__ import annotations

import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path

from .config import LOGS_DIR

_LOGGER_NAME = "ytomp3"
_configured = False


def get_logger(name: str | None = None, log_dir: Path = LOGS_DIR) -> logging.Logger:
    """Return the shared rotating logger (or a child logger)."""
    global _configured
    root = logging.getLogger(_LOGGER_NAME)
    if not _configured:
        root.setLevel(logging.INFO)
        try:
            log_dir.mkdir(parents=True, exist_ok=True)
            handler = RotatingFileHandler(
                log_dir / "ytomp3.log",
                maxBytes=2 * 1024 * 1024,
                backupCount=3,
                encoding="utf-8",
            )
            fmt = logging.Formatter(
                "%(asctime)s | %(levelname)-7s | %(name)s | %(message)s",
                datefmt="%Y-%m-%d %H:%M:%S",
            )
            handler.setFormatter(fmt)
            root.addHandler(handler)
        except OSError:
            root.addHandler(logging.NullHandler())
        _configured = True

    if name:
        return root.getChild(name)
    return root
