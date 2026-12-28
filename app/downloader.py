"""High-speed audio downloader and MP3 converter using yt-dlp Python API + live FFmpeg progress."""

from __future__ import annotations

import shutil
import subprocess
import threading
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

import yt_dlp

from .config import AppConfig
from .logger import get_logger
from .probe import _friendly_error
from .utils import format_duration, move_file_safely, sanitize_filename

log = get_logger("downloader")


class DownloadCancelled(Exception):
    """Raised inside yt-dlp hooks or FFmpeg loop when the user cancels a job."""


@dataclass
class ProgressUpdate:
    """Normalized progress snapshot emitted to the UI."""

    job_id: str
    stage: str  # analyzing | downloading | converting | finalizing | done | error | cancelled
    stage_label: str
    percent: float  # 0..100
    speed_bps: float | None = None
    eta_seconds: float | None = None
    downloaded_bytes: int | None = None
    total_bytes: int | None = None
    output_path: str = ""
    error_message: str = ""


@dataclass
class DownloadResult:
    """Final outcome of a single audio download job."""

    ok: bool
    cancelled: bool = False
    output_path: str = ""
    title: str = ""
    size_bytes: int = 0
    elapsed_seconds: float = 0.0
    error_message: str = ""


def _mp3_quality_args(quality: str) -> list[str]:
    """Map user-friendly quality preset to FFmpeg libmp3lame flags."""
    if quality == "low":
        return ["-q:a", "7"]
    if quality == "medium":
        return ["-q:a", "4"]
    if quality == "high":
        return ["-q:a", "2"]
    if quality == "best":
        return ["-b:a", "320k"]
    return ["-q:a", "4"]


def _find_final_file(work_dir: Path, quality: str) -> Path | None:
    """Locate the finished audio file inside the isolated job temp folder."""
    if not work_dir.exists():
        return None
    files = [
        p for p in work_dir.iterdir()
        if p.is_file() and not p.name.endswith((".part", ".ytdl", ".temp", ".webp", ".jpg", ".png"))
    ]
    if not files:
        return None
    if quality != "original":
        mp3s = [p for p in files if p.suffix.lower() == ".mp3"]
        if mp3s:
            mp3s.sort(key=lambda p: p.stat().st_size, reverse=True)
            return mp3s[0]
    files.sort(key=lambda p: p.stat().st_size, reverse=True)
    return files[0]


def _find_thumbnail_file(work_dir: Path) -> Path | None:
    """Locate a downloaded thumbnail image if embed_thumbnail is enabled."""
    if not work_dir.exists():
        return None
    for ext in (".jpg", ".jpeg", ".png", ".webp"):
        matches = list(work_dir.glob(f"*{ext}"))
        if matches:
            matches.sort(key=lambda p: p.stat().st_size, reverse=True)
            return matches[0]
    return None


def _parse_ffmpeg_speed(raw: str) -> float | None:
    """Parse FFmpeg speed strings like '42.3x' into a float multiplier."""
    text = (raw or "").strip().lower().rstrip("x").strip()
    if not text or text == "n/a":
        return None
    try:
        val = float(text)
        return val if val > 0 else None
    except ValueError:
        return None


def _parse_out_time_us(raw: str) -> float | None:
    """Parse FFmpeg out_time_us (microseconds) into seconds."""
    text = (raw or "").strip()
    if not text or text == "N/A":
        return None
    try:
        return max(0.0, int(text) / 1_000_000.0)
    except ValueError:
        return None


def _safe_disk_check(target_dir: Path, min_free_mb: int = 50) -> None:
    """Raise a readable error if disk space is critically low."""
    probe = target_dir if target_dir.exists() else target_dir.anchor or target_dir.parent
    try:
        usage = shutil.disk_usage(probe)
        free_mb = usage.free / (1024 * 1024)
        if free_mb < min_free_mb:
            raise RuntimeError(
                f"Espaço em disco insuficiente ({free_mb:.0f} MB livres). Libere ao menos {min_free_mb} MB."
            )
    except RuntimeError:
        raise
    except Exception:
        pass


def _convert_to_mp3_live(
    *,
    ffmpeg_path: str,
    input_file: Path,
    output_file: Path,
    quality: str,
    duration_sec: float | None,
    metadata: dict[str, str],
    thumbnail_file: Path | None,
    cancel_event: threading.Event,
    on_tick: Callable[[float, str, float | None], None],
) -> None:
    """Run FFmpeg directly with -progress pipe:1 to stream live percentage, speed, and instant cancel."""
    cmd: list[str] = [
        ffmpeg_path,
        "-y",
        "-hide_banner",
        "-loglevel", "error",
        "-progress", "pipe:1",
        "-nostats",
        "-i", str(input_file),
    ]

    if thumbnail_file and thumbnail_file.is_file():
        cmd.extend([
            "-i", str(thumbnail_file),
            "-map", "0:a:0",
            "-map", "1:v:0",
            "-c:v", "mjpeg",
            "-disposition:v:0", "attached_pic",
        ])
    else:
        cmd.extend(["-vn", "-sn", "-dn"])

    cmd.extend([
        "-threads", "0",
        "-codec:a", "libmp3lame",
        *_mp3_quality_args(quality),
    ])

    if metadata:
        cmd.extend(["-id3v2_version", "3"])
        for key, value in metadata.items():
            if value:
                cmd.extend(["-metadata", f"{key}={value}"])

    cmd.append(str(output_file))

    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    conv_start = time.perf_counter()
    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        creationflags=creationflags,
    )

    last_emit = 0.0
    cur_sec = 0.0
    cur_speed: float | None = None

    def stop_proc() -> None:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                proc.kill()

    try:
        assert proc.stdout is not None
        for line in proc.stdout:
            if cancel_event.is_set():
                stop_proc()
                raise DownloadCancelled("Download cancelado pelo usuário.")

            line = line.strip()
            if not line or "=" not in line:
                continue
            k, v = line.split("=", 1)
            if k in ("out_time_us", "out_time_ms"):
                parsed = _parse_out_time_us(v)
                if parsed is not None:
                    cur_sec = parsed
            elif k == "speed":
                cur_speed = _parse_ffmpeg_speed(v)
            elif k == "progress":
                now = time.perf_counter()
                if (now - last_emit) >= 0.25 or v == "end":
                    last_emit = now
                    elapsed = now - conv_start
                    parts = ["Convertendo para MP3"]
                    eta: float | None = None
                    if duration_sec and duration_sec > 0:
                        frac = max(0.0, min(1.0, cur_sec / duration_sec))
                        pct = 30.0 + (frac * 66.0)  # 30% -> 96% (conversion is the longest phase)
                        parts.append(f"{frac * 100:.0f}%")
                        if cur_speed and cur_speed > 0 and cur_sec < duration_sec:
                            eta = (duration_sec - cur_sec) / cur_speed
                    else:
                        pct = 60.0
                        parts.append(format_duration(cur_sec))

                    if cur_speed:
                        parts.append(f"{cur_speed:.1f}x")
                    if eta is not None and eta > 0:
                        parts.append(f"ETA {format_duration(eta)}")
                    else:
                        parts.append(f"decorrido {format_duration(elapsed)}")

                    on_tick(pct, " · ".join(parts), eta)

        rc = proc.wait()
        if cancel_event.is_set():
            raise DownloadCancelled("Download cancelado pelo usuário.")
        if rc != 0:
            err = (proc.stderr.read() if proc.stderr else "").strip()
            raise RuntimeError(err[-300:] or f"FFmpeg falhou (código {rc}).")
    except DownloadCancelled:
        stop_proc()
        raise
    except Exception:
        stop_proc()
        raise


def download_audio(
    *,
    job_id: str,
    url: str,
    cfg: AppConfig,
    ffmpeg_path: str,
    node_path: str,
    quality: str | None = None,
    title_hint: str = "",
    subfolder: str = "",
    file_prefix: str = "",
    cancel_event: threading.Event | None = None,
    conversion_semaphore: threading.Semaphore | None = None,
    on_progress: Callable[[ProgressUpdate], None] | None = None,
) -> DownloadResult:
    """Download audio stream and optionally convert it to MP3 with real-time progress and cancellation."""
    started = time.perf_counter()
    selected_quality = quality or cfg.default_quality
    dest_dir = Path(cfg.output_dir)
    if subfolder:
        dest_dir = dest_dir / sanitize_filename(subfolder, max_len=120)
    temp_root = Path(cfg.temp_dir)
    work_dir = temp_root / f"job_{job_id}_{uuid.uuid4().hex[:6]}"
    cancel = cancel_event or threading.Event()

    def emit(
        stage: str,
        label: str,
        percent: float,
        *,
        speed_bps: float | None = None,
        eta_seconds: float | None = None,
        downloaded_bytes: int | None = None,
        total_bytes: int | None = None,
        output_path: str = "",
        error_message: str = "",
    ) -> None:
        if on_progress:
            on_progress(
                ProgressUpdate(
                    job_id=job_id,
                    stage=stage,
                    stage_label=label,
                    percent=max(0.0, min(100.0, percent)),
                    speed_bps=speed_bps,
                    eta_seconds=eta_seconds,
                    downloaded_bytes=downloaded_bytes,
                    total_bytes=total_bytes,
                    output_path=output_path,
                    error_message=error_message,
                )
            )

    if selected_quality != "original" and not ffmpeg_path:
        msg = "FFmpeg não encontrado. Instale o FFmpeg ou configure o caminho em Configurações."
        emit("error", "Erro", 0, error_message=msg)
        return DownloadResult(ok=False, error_message=msg, title=title_hint)

    try:
        _safe_disk_check(dest_dir)
        _safe_disk_check(temp_root)
        work_dir.mkdir(parents=True, exist_ok=True)
    except Exception as exc:
        msg = str(exc)
        emit("error", "Erro", 0, error_message=msg)
        return DownloadResult(ok=False, error_message=msg, title=title_hint)

    emit("analyzing", "Preparando download...", 3.0)

    def check_cancelled() -> None:
        if cancel.is_set():
            raise DownloadCancelled("Download cancelado pelo usuário.")

    def progress_hook(d: dict[str, Any]) -> None:
        check_cancelled()
        status = d.get("status")
        if status == "downloading":
            downloaded = d.get("downloaded_bytes") or 0
            total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
            frac = (downloaded / total) if total > 0 else 0.0
            pct = 5.0 + (frac * 25.0)  # 5% -> 30% (download is usually fast)
            emit(
                "downloading",
                "Baixando áudio...",
                pct,
                speed_bps=d.get("speed"),
                eta_seconds=d.get("eta"),
                downloaded_bytes=downloaded,
                total_bytes=total or None,
            )
        elif status == "finished":
            emit("converting", "Áudio baixado, preparando conversão...", 30.0)

    class _Logger:
        def debug(self, msg: str) -> None:
            pass

        def warning(self, msg: str) -> None:
            if msg:
                log.debug("[%s] yt-dlp warn: %s", job_id, msg)

        def error(self, msg: str) -> None:
            if msg:
                log.warning("[%s] yt-dlp err: %s", job_id, msg)

    js_runtimes = {"node": {"path": node_path}} if node_path else {"node": {}}

    ydl_opts: dict[str, Any] = {
        "format": "bestaudio[ext=m4a]/bestaudio[ext=webm]/bestaudio/best",
        "outtmpl": str(work_dir / cfg.filename_template),
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
        "restrictfilenames": False,
        "windowsfilenames": True,
        "concurrent_fragment_downloads": cfg.concurrent_fragments,
        "http_chunk_size": cfg.http_chunk_mb * 1024 * 1024,
        "retries": 5,
        "fragment_retries": 5,
        "socket_timeout": 25,
        "js_runtimes": js_runtimes,
        "progress_hooks": [progress_hook],
        "writethumbnail": bool(cfg.embed_thumbnail and selected_quality != "original"),
        "logger": _Logger(),
    }
    if ffmpeg_path:
        ydl_opts["ffmpeg_location"] = str(Path(ffmpeg_path).parent)

    sem_acquired = False
    try:
        check_cancelled()
        log.info("[%s] Starting download url=%s quality=%s", job_id, url, selected_quality)
        final_title = title_hint or "Áudio do YouTube"

        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(url, download=True) or {}
        final_title = info.get("title") or final_title
        duration_sec = float(info["duration"]) if info.get("duration") else None

        check_cancelled()
        downloaded_file = _find_final_file(work_dir, "original")
        if not downloaded_file:
            raise RuntimeError("Não foi possível localizar o áudio baixado.")

        if selected_quality == "original":
            produced = downloaded_file
        else:
            if conversion_semaphore is not None:
                emit("converting", "Aguardando fila de conversão...", 30.0)
                while not conversion_semaphore.acquire(timeout=0.25):
                    check_cancelled()
                sem_acquired = True

            output_mp3 = downloaded_file.with_suffix(".mp3")
            metadata: dict[str, str] = {}
            if cfg.embed_metadata:
                metadata["title"] = final_title
                artist = info.get("artist") or info.get("uploader") or info.get("channel") or ""
                if artist:
                    metadata["artist"] = artist
                if info.get("album"):
                    metadata["album"] = str(info["album"])

            thumb_file = _find_thumbnail_file(work_dir) if cfg.embed_thumbnail else None

            _convert_to_mp3_live(
                ffmpeg_path=ffmpeg_path,
                input_file=downloaded_file,
                output_file=output_mp3,
                quality=selected_quality,
                duration_sec=duration_sec,
                metadata=metadata,
                thumbnail_file=thumb_file,
                cancel_event=cancel,
                on_tick=lambda pct, label, eta: emit(
                    "converting", label, pct, eta_seconds=eta
                ),
            )
            produced = output_mp3

        check_cancelled()
        emit("finalizing", "Movendo arquivo para a pasta de destino...", 97.0)
        if not produced.exists():
            raise RuntimeError("Não foi possível localizar o arquivo de áudio gerado.")

        safe_stem = sanitize_filename(f"{file_prefix}{produced.stem}")
        if safe_stem != produced.stem:
            renamed = produced.with_name(f"{safe_stem}{produced.suffix}")
            produced.rename(renamed)
            produced = renamed

        final_path = move_file_safely(produced, dest_dir)
        size_bytes = final_path.stat().st_size
        elapsed = time.perf_counter() - started
        emit("done", "Concluído", 100.0, output_path=str(final_path))
        log.info("[%s] Done in %.1fs -> %s (%d bytes)", job_id, elapsed, final_path, size_bytes)
        return DownloadResult(
            ok=True,
            output_path=str(final_path),
            title=final_title,
            size_bytes=size_bytes,
            elapsed_seconds=elapsed,
        )
    except DownloadCancelled:
        log.info("[%s] Cancelled by user", job_id)
        emit("cancelled", "Cancelado", 0.0)
        return DownloadResult(
            ok=False,
            cancelled=True,
            title=title_hint,
            elapsed_seconds=time.perf_counter() - started,
        )
    except Exception as exc:
        msg = _friendly_error(exc)
        log.warning("[%s] Download failed: %s", job_id, exc)
        emit("error", "Erro", 0.0, error_message=msg)
        return DownloadResult(
            ok=False,
            title=title_hint,
            elapsed_seconds=time.perf_counter() - started,
            error_message=msg,
        )
    finally:
        if sem_acquired and conversion_semaphore is not None:
            conversion_semaphore.release()
        shutil.rmtree(work_dir, ignore_errors=True)
