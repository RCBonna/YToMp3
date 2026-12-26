"""Dependency discovery and yt-dlp updater for Windows."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from .config import AppConfig
from .logger import get_logger

log = get_logger("deps")


@dataclass
class DependencyStatus:
    """Snapshot of resolved runtime dependencies."""

    python_path: str
    yt_dlp_version: str
    ffmpeg_path: str
    node_path: str
    ffmpeg_ok: bool
    node_ok: bool
    yt_dlp_ok: bool

    @property
    def all_ready(self) -> bool:
        return self.yt_dlp_ok and self.ffmpeg_ok

    def summary_lines(self) -> list[str]:
        return [
            f"Python: {self.python_path}",
            f"yt-dlp: {self.yt_dlp_version or 'não encontrado'}",
            f"FFmpeg: {self.ffmpeg_path or 'não encontrado'}",
            f"Node.js: {self.node_path or 'não encontrado (opcional para alguns vídeos)'}",
        ]


def _find_winget_ffmpeg() -> str:
    """Scan WinGet package folders for ffmpeg.exe so upgrades never break config."""
    local_app = os.environ.get("LOCALAPPDATA")
    if not local_app:
        return ""
    pkg_root = Path(local_app) / "Microsoft" / "WinGet" / "Packages"
    if not pkg_root.exists():
        return ""
    candidates: list[Path] = []
    for folder in pkg_root.glob("*FFmpeg*"):
        candidates.extend(folder.rglob("ffmpeg.exe"))
    if not candidates:
        return ""
    candidates.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    return str(candidates[0])


def _find_common_ffmpeg() -> str:
    """Check common Windows install locations for ffmpeg.exe."""
    common = [
        Path("C:/ffmpeg/bin/ffmpeg.exe"),
        Path("C:/Program Files/ffmpeg/bin/ffmpeg.exe"),
        Path("C:/ProgramData/chocolatey/bin/ffmpeg.exe"),
    ]
    for path in common:
        if path.is_file():
            return str(path)
    return _find_winget_ffmpeg()


def resolve_ffmpeg(configured_path: str = "") -> str:
    """Resolve ffmpeg.exe from config, PATH, or WinGet fallback."""
    if configured_path:
        p = Path(configured_path)
        if p.is_file():
            return str(p)
        if p.is_dir():
            exe = p / "ffmpeg.exe"
            if exe.is_file():
                return str(exe)

    in_path = shutil.which("ffmpeg")
    if in_path:
        return in_path

    return _find_common_ffmpeg()


def _find_fnm_node() -> str:
    """Find a persistent node.exe under fnm node-versions (safe outside shell)."""
    appdata = os.environ.get("APPDATA")
    if not appdata:
        return ""
    versions_dir = Path(appdata) / "fnm" / "node-versions"
    if not versions_dir.exists():
        return ""
    candidates = list(versions_dir.glob("*/installation/node.exe"))
    if not candidates:
        return ""
    candidates.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    return str(candidates[0])


def resolve_node(configured_path: str = "") -> str:
    """Resolve node.exe from config, fnm persistent folder, or PATH."""
    if configured_path and Path(configured_path).is_file():
        return configured_path

    in_path = shutil.which("node")
    if in_path and "fnm_multishells" not in in_path.lower():
        return in_path

    persistent = _find_fnm_node()
    if persistent:
        return persistent

    if in_path:
        return in_path

    for p in (
        Path("C:/Program Files/nodejs/node.exe"),
        Path("C:/Program Files (x86)/nodejs/node.exe"),
    ):
        if p.is_file():
            return str(p)
    return ""


def get_yt_dlp_version() -> str:
    """Return installed yt-dlp version string, or empty string if missing."""
    try:
        import yt_dlp

        return getattr(yt_dlp.version, "__version__", "")
    except Exception:
        return ""


def check_dependencies(cfg: AppConfig | None = None) -> DependencyStatus:
    """Inspect current runtime dependencies using optional config overrides."""
    ffmpeg = resolve_ffmpeg(cfg.ffmpeg_path if cfg else "")
    node = resolve_node(cfg.node_path if cfg else "")
    yt_ver = get_yt_dlp_version()
    status = DependencyStatus(
        python_path=sys.executable,
        yt_dlp_version=yt_ver,
        ffmpeg_path=ffmpeg,
        node_path=node,
        ffmpeg_ok=bool(ffmpeg and Path(ffmpeg).is_file()),
        node_ok=bool(node and Path(node).is_file()),
        yt_dlp_ok=bool(yt_ver),
    )
    log.info(
        "Dependencies checked: yt-dlp=%s ffmpeg=%s node=%s",
        yt_ver or "missing",
        ffmpeg or "missing",
        node or "missing",
    )
    return status


def upgrade_yt_dlp(on_output: Callable[[str], None] | None = None) -> tuple[bool, str]:
    """Upgrade yt-dlp using the current Python interpreter."""
    cmd = [sys.executable, "-m", "pip", "install", "--upgrade", "yt-dlp"]
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=180,
            creationflags=creationflags,
        )
        output = (proc.stdout + "\n" + proc.stderr).strip()
        if on_output:
            on_output(output)
        if proc.returncode == 0:
            log.info("yt-dlp upgraded successfully.")
            return True, get_yt_dlp_version() or "atualizado"
        log.error("yt-dlp upgrade failed: %s", output[-500:])
        return False, output[-300:] or f"Código de saída {proc.returncode}"
    except Exception as exc:
        log.exception("yt-dlp upgrade exception")
        return False, str(exc)
