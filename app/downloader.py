"""High-speed audio downloader and MP3 converter using yt-dlp Python API."""

from __future__ import annotations

import shutil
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
from .utils import move_file_safely, sanitize_filename

log = get_logger("downloader")


class DownloadCancelled(Exception):
    """Raised inside yt-dlp hooks when the user cancels a job."""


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


def _mp3_quality_args(quality: str) -> tuple[str, list[str]]:
    """Map user-friendly quality preset to yt-dlp FFmpegExtractAudio quality + extra args."""
    if quality == "low":
        return "7", ["-q:a", "7"]
    if quality == "medium":
        return "4", ["-q:a", "4"]
    if quality == "high":
        return "2", ["-q:a", "2"]
    if quality == "best":
        return "320K", ["-b:a", "320k"]
    return "4", ["-q:a", "4"]


def _build_postprocessors(cfg: AppConfig, quality: str) -> list[dict[str, Any]]:
    pps: list[dict[str, Any]] = []
    if quality != "original":
        preferred_q, _ = _mp3_quality_args(quality)
        pps.append(
            {
                "key": "FFmpegExtractAudio",
                "preferredcodec": "mp3",
                "preferredquality": preferred_q,
            }
        )
    if cfg.embed_metadata:
        pps.append({"key": "FFmpegMetadata", "add_metadata": True})
    if cfg.embed_thumbnail and quality != "original":
        pps.append({"key": "EmbedThumbnail"})
    return pps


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


def download_audio(
    *,
    job_id: str,
    url: str,
    cfg: AppConfig,
    ffmpeg_path: str,
    node_path: str,
    quality: str | None = None,
    title_hint: str = "",
    cancel_event: threading.Event | None = None,
    conversion_semaphore: threading.Semaphore | None = None,
    on_progress: Callable[[ProgressUpdate], None] | None = None,
) -> DownloadResult:
    """Download audio stream and optionally convert it to MP3 with real cancellation."""
    started = time.perf_counter()
    selected_quality = quality or cfg.default_quality
    dest_dir = Path(cfg.output_dir)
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
            # Map download progress to 5% .. 78%
            pct = 5.0 + (frac * 73.0)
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
            emit("converting", "Áudio baixado, preparando conversão...", 79.0)

    def postprocessor_hook(d: dict[str, Any]) -> None:
        check_cancelled()
        status = d.get("status")
        pp_name = (d.get("postprocessor") or "").lower()
        if status == "started":
            if "extractaudio" in pp_name:
                emit("converting", "Convertendo para MP3...", 82.0)
            elif "metadata" in pp_name:
                emit("converting", "Gravando tags ID3...", 92.0)
            elif "thumbnail" in pp_name:
                emit("converting", "Incorporando capa...", 94.0)
        elif status == "processing":
            emit("converting", "Convertendo para MP3...", 88.0)
        elif status == "finished":
            emit("finalizing", "Finalizando arquivo...", 96.0)

    class _Logger:
        def debug(self, msg: str) -> None:
            pass

        def warning(self, msg: str) -> None:
            if msg:
                log.debug("[%s] yt-dlp warn: %s", job_id, msg)

        def error(self, msg: str) -> None:
            if msg:
                log.warning("[%s] yt-dlp err: %s", job_id, msg)

    ffmpeg_args = ["-threads", "0", "-vn", "-sn", "-dn"]
    if selected_quality != "original":
        _, q_args = _mp3_quality_args(selected_quality)
        ffmpeg_args.extend(q_args)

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
        "postprocessor_hooks": [postprocessor_hook],
        "postprocessors": _build_postprocessors(cfg, selected_quality),
        "writethumbnail": bool(cfg.embed_thumbnail and selected_quality != "original"),
        "postprocessor_args": {"ffmpeg": ffmpeg_args},
        "logger": _Logger(),
    }
    if ffmpeg_path:
        ydl_opts["ffmpeg_location"] = str(Path(ffmpeg_path).parent)

    sem_acquired = False
    try:
        check_cancelled()
        log.info("[%s] Starting download url=%s quality=%s", job_id, url, selected_quality)
        final_title = title_hint or "Áudio do YouTube"

        if conversion_semaphore is not None and selected_quality != "original":
            # Single YouTube extraction: download audio first without holding CPU semaphore
            dl_opts = dict(ydl_opts)
            dl_opts["postprocessors"] = []
            dl_opts["writethumbnail"] = bool(cfg.embed_thumbnail)
            with yt_dlp.YoutubeDL(dl_opts) as dl_ydl:
                info = dl_ydl.extract_info(url, download=True)
                if info:
                    final_title = info.get("title") or final_title
            check_cancelled()

            # Find downloaded raw audio file inside isolated work_dir
            downloaded_file = _find_final_file(work_dir, "original")
            if not downloaded_file:
                raise RuntimeError("Não foi possível localizar o áudio baixado.")

            emit("converting", "Aguardando fila de conversão...", 79.0)
            while not conversion_semaphore.acquire(timeout=0.25):
                check_cancelled()
            sem_acquired = True

            emit("converting", "Convertendo para MP3...", 82.0)
            pp_info = dict(info or {})
            pp_info["filepath"] = str(downloaded_file)
            pp_info["_filename"] = str(downloaded_file)
            pp_info["ext"] = downloaded_file.suffix.lstrip(".")
            with yt_dlp.YoutubeDL(ydl_opts) as pp_ydl:
                pp_ydl.post_process(str(downloaded_file), pp_info)
        else:
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                info = ydl.extract_info(url, download=True)
                if info:
                    final_title = info.get("title") or final_title

        check_cancelled()
        emit("finalizing", "Movendo arquivo para a pasta de destino...", 97.0)
        produced = _find_final_file(work_dir, selected_quality)
        if not produced:
            raise RuntimeError("Não foi possível localizar o arquivo de áudio gerado.")

        # Guarantee clean Windows filename
        safe_stem = sanitize_filename(produced.stem)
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
