"""Single-track in-app audio player built on ffplay (ships with FFmpeg).

Only one track plays at a time: starting a new one always stops the previous.
Pause/seek are implemented by stopping ffplay and restarting it at the saved position.
"""

from __future__ import annotations

import subprocess
import threading
import time
from pathlib import Path

from .logger import get_logger

log = get_logger("player")
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def find_sibling_tool(ffmpeg_path: str, name: str) -> str:
    """Return ffplay.exe / ffprobe.exe from the same folder as ffmpeg.exe, if present."""
    if not ffmpeg_path:
        return ""
    candidate = Path(ffmpeg_path).with_name(f"{name}.exe")
    return str(candidate) if candidate.is_file() else ""


def probe_duration(ffprobe_path: str, file_path: Path) -> float | None:
    """Read audio duration in seconds via ffprobe."""
    if not ffprobe_path:
        return None
    try:
        out = subprocess.run(
            [ffprobe_path, "-v", "error", "-show_entries", "format=duration",
             "-of", "default=noprint_wrappers=1:nokey=1", str(file_path)],
            capture_output=True, text=True, timeout=10, creationflags=_NO_WINDOW,
        ).stdout.strip()
        return float(out) if out else None
    except Exception:
        return None


class AudioPlayer:
    """Controls a single ffplay process."""

    def __init__(self, ffplay_path: str, ffprobe_path: str = "") -> None:
        self.ffplay_path = ffplay_path
        self.ffprobe_path = ffprobe_path
        self._lock = threading.Lock()
        self._proc: subprocess.Popen | None = None
        self.file: Path | None = None
        self.title = ""
        self.duration: float | None = None
        self._offset = 0.0          # position where the current ffplay run started
        self._started_at = 0.0      # monotonic time of current run start
        self.paused = False
        self._paused_pos = 0.0

    @property
    def available(self) -> bool:
        return bool(self.ffplay_path and Path(self.ffplay_path).is_file())

    @property
    def is_loaded(self) -> bool:
        return self.file is not None

    @property
    def is_playing(self) -> bool:
        return self._proc is not None and self._proc.poll() is None and not self.paused

    def position(self) -> float:
        if self.paused:
            return self._paused_pos
        if self._proc is None:
            return 0.0
        pos = self._offset + (time.monotonic() - self._started_at)
        if self.duration:
            pos = min(pos, self.duration)
        return pos

    def finished(self) -> bool:
        """True when the track reached the end naturally (not paused/stopped)."""
        return self.file is not None and not self.paused and self._proc is not None and self._proc.poll() is not None

    def _kill(self) -> None:
        proc, self._proc = self._proc, None
        if proc and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                proc.kill()

    def _spawn(self, start: float) -> None:
        assert self.file is not None
        cmd = [self.ffplay_path, "-nodisp", "-autoexit", "-loglevel", "quiet"]
        if start > 0.5:
            cmd += ["-ss", f"{start:.2f}"]
        cmd += ["-i", str(self.file)]
        self._proc = subprocess.Popen(
            cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, creationflags=_NO_WINDOW,
        )
        self._offset = start
        self._started_at = time.monotonic()
        self.paused = False

    def play(self, file_path: Path, title: str = "") -> None:
        """Stop whatever is playing and start this file from the beginning."""
        with self._lock:
            self._kill()
            self.file = Path(file_path)
            self.title = title or self.file.stem
            self.duration = probe_duration(self.ffprobe_path, self.file)
            self._spawn(0.0)
            log.info("Playing %s", self.file.name)

    def toggle_pause(self) -> None:
        with self._lock:
            if not self.file:
                return
            if self.paused:
                self._spawn(self._paused_pos)
            else:
                self._paused_pos = self.position()
                self._kill()
                self.paused = True

    def seek(self, seconds: float) -> None:
        with self._lock:
            if not self.file:
                return
            target = max(0.0, seconds)
            if self.duration:
                target = min(target, max(0.0, self.duration - 1))
            if self.paused:
                self._paused_pos = target
            else:
                self._kill()
                self._spawn(target)

    def stop(self) -> None:
        with self._lock:
            self._kill()
            self.file = None
            self.title = ""
            self.duration = None
            self.paused = False
            self._paused_pos = 0.0
