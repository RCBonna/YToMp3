"""Shared utilities: URL parsing, Windows filename sanitization, formatting."""

from __future__ import annotations

import re
import shutil
import subprocess
import sys
from pathlib import Path
from urllib.parse import parse_qs, urlparse

_YOUTUBE_HOSTS = {
    "youtube.com",
    "www.youtube.com",
    "m.youtube.com",
    "music.youtube.com",
    "youtu.be",
    "www.youtu.be",
}

_INVALID_WIN_CHARS = re.compile(r'[\\/:*?"<>|\x00-\x1f]')
_WHITESPACE = re.compile(r"\s+")
_RESERVED_WIN_NAMES = {
    "CON", "PRN", "AUX", "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}


def is_youtube_url(text: str) -> bool:
    """Return True if text looks like a valid YouTube video or playlist URL."""
    if not text:
        return False
    candidate = text.strip()
    if not candidate.startswith(("http://", "https://")):
        return False
    try:
        parsed = urlparse(candidate)
    except Exception:
        return False
    host = (parsed.hostname or "").lower()
    if host not in _YOUTUBE_HOSTS:
        return False
    if host.endswith("youtu.be"):
        return bool(parsed.path.strip("/"))
    qs = parse_qs(parsed.query)
    if parsed.path.startswith("/shorts/"):
        return len(parsed.path.strip("/").split("/")) >= 2
    if parsed.path.startswith("/live/"):
        return len(parsed.path.strip("/").split("/")) >= 2
    if parsed.path.startswith("/playlist"):
        return bool(qs.get("list"))
    return bool(qs.get("v")) or bool(qs.get("list"))


def has_playlist_param(url: str) -> bool:
    """Return True when the URL contains a playlist/radio parameter (list=)."""
    try:
        parsed = urlparse(url.strip())
        qs = parse_qs(parsed.query)
        return bool(qs.get("list"))
    except Exception:
        return False


def is_playlist_only_url(url: str) -> bool:
    """Return True when URL points strictly to a playlist (no single video id)."""
    try:
        parsed = urlparse(url.strip())
        qs = parse_qs(parsed.query)
        return parsed.path.startswith("/playlist") and bool(qs.get("list")) and not qs.get("v")
    except Exception:
        return False


def sanitize_filename(name: str, max_len: int = 180) -> str:
    """Sanitize a string so it is safe as a Windows filename stem."""
    cleaned = _INVALID_WIN_CHARS.sub(" ", name or "audio")
    cleaned = _WHITESPACE.sub(" ", cleaned).strip(" .")
    if not cleaned:
        cleaned = "audio"
    if cleaned.upper() in _RESERVED_WIN_NAMES:
        cleaned = f"_{cleaned}"
    if len(cleaned) > max_len:
        cleaned = cleaned[:max_len].rstrip(" .")
    return cleaned


def format_duration(seconds: int | float | None) -> str:
    """Format seconds as HH:MM:SS or MM:SS."""
    if seconds is None or seconds < 0:
        return "--:--"
    total = int(round(seconds))
    hrs, rem = divmod(total, 3600)
    mins, secs = divmod(rem, 60)
    if hrs > 0:
        return f"{hrs}:{mins:02d}:{secs:02d}"
    return f"{mins}:{secs:02d}"


def format_bytes(num_bytes: int | float | None) -> str:
    """Format byte count into human-readable MB/KB/GB."""
    if num_bytes is None or num_bytes <= 0:
        return "~?"
    value = float(num_bytes)
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024 or unit == "GB":
            if unit in ("B", "KB"):
                return f"{value:.0f} {unit}"
            return f"{value:.1f} {unit}"
        value /= 1024.0
    return f"{value:.1f} GB"


def format_speed(bytes_per_sec: float | None) -> str:
    """Format download speed in MB/s or KB/s."""
    if not bytes_per_sec or bytes_per_sec <= 0:
        return ""
    if bytes_per_sec >= 1024 * 1024:
        return f"{bytes_per_sec / (1024 * 1024):.1f} MB/s"
    return f"{bytes_per_sec / 1024:.0f} KB/s"


def unique_destination_path(dest_dir: Path, filename: str) -> Path:
    """Avoid overwriting existing files by appending (1), (2), etc."""
    dest_dir.mkdir(parents=True, exist_ok=True)
    target = dest_dir / filename
    if not target.exists():
        return target
    stem = target.stem
    suffix = target.suffix
    counter = 1
    while True:
        candidate = dest_dir / f"{stem} ({counter}){suffix}"
        if not candidate.exists():
            return candidate
        counter += 1


def move_file_safely(src: Path, dest_dir: Path) -> Path:
    """Move src into dest_dir safely (works across drives)."""
    dest_dir.mkdir(parents=True, exist_ok=True)
    target = unique_destination_path(dest_dir, src.name)
    shutil.move(str(src), str(target))
    return target


def open_in_explorer(path: Path) -> None:
    """Open file location in Windows Explorer (or parent folder)."""
    try:
        if sys.platform == "win32":
            if path.is_file():
                subprocess.Popen(["explorer", "/select,", str(path)])
            elif path.exists():
                subprocess.Popen(["explorer", str(path)])
        else:
            folder = path.parent if path.is_file() else path
            subprocess.Popen(["xdg-open", str(folder)])
    except Exception:
        pass


def play_file_default(path: Path) -> None:
    """Open audio file with the default system player."""
    try:
        if sys.platform == "win32" and path.exists():
            import os

            os.startfile(str(path))  # type: ignore[attr-defined]
    except Exception:
        pass


def send_windows_toast(title: str, message: str) -> None:
    """Show a lightweight Windows toast notification via PowerShell if available."""
    if sys.platform != "win32":
        return
    safe_title = title.replace("'", "''")
    safe_msg = message.replace("'", "''")
    ps_script = (
        "[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] | Out-Null;"
        "$template = [Windows.UI.Notifications.ToastNotificationManager]::GetTemplateContent([Windows.UI.Notifications.ToastTemplateType]::ToastText02);"
        f"$textNodes = $template.GetElementsByTagName('text');"
        f"$textNodes.Item(0).AppendChild($template.CreateTextNode('{safe_title}')) | Out-Null;"
        f"$textNodes.Item(1).AppendChild($template.CreateTextNode('{safe_msg}')) | Out-Null;"
        "$toast = [Windows.UI.Notifications.ToastNotification]::new($template);"
        "$notifier = [Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier('YToMp3');"
        "$notifier.Show($toast);"
    )
    try:
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        subprocess.Popen(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps_script],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=creationflags,
        )
    except Exception:
        pass
