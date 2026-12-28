"""Fast YouTube metadata probing with in-memory caching and friendly errors."""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from typing import Any

import yt_dlp

from .logger import get_logger
from .utils import has_playlist_param, is_playlist_only_url, is_youtube_url

log = get_logger("probe")

# Approximate average bitrates (kbps) used to estimate final file size
QUALITY_KBPS: dict[str, int] = {
    "low": 100,
    "medium": 145,
    "high": 195,
    "best": 320,
    "original": 130,
}

QUALITY_LABELS: dict[str, str] = {
    "low": "Baixa (~100 kbps VBR)",
    "medium": "Média (~145 kbps VBR)",
    "high": "Alta (~195 kbps VBR)",
    "best": "Máxima (320 kbps CBR)",
    "original": "Original sem conversão (M4A/Opus)",
}


@dataclass
class PlaylistItem:
    """Lightweight entry from a playlist probe."""

    url: str
    title: str
    duration: int | None = None
    channel: str = ""
    index: int = 0


@dataclass
class ProbeResult:
    """Result returned by probing a YouTube URL."""

    ok: bool
    url: str
    title: str = ""
    channel: str = ""
    duration: int | None = None
    thumbnail_url: str = ""
    video_id: str = ""
    is_playlist: bool = False
    playlist_count: int = 0
    has_list_param: bool = False
    source_ext: str = ""
    source_size_bytes: int | None = None
    estimated_sizes: dict[str, int] = field(default_factory=dict)
    playlist_items: list[PlaylistItem] = field(default_factory=list)
    error_message: str = ""
    raw_info: dict[str, Any] = field(default_factory=dict, repr=False)
    cached_at: float = field(default_factory=time.time)

    def estimate_for(self, quality: str) -> int | None:
        return self.estimated_sizes.get(quality)


def _friendly_error(exc: Exception) -> str:
    msg = str(exc)
    low = msg.lower()
    if "private video" in low:
        return "Este vídeo é privado e não pode ser baixado."
    if "video unavailable" in low or "has been removed" in low or "deleted" in low:
        return "Vídeo indisponível ou removido do YouTube."
    if "sign in to confirm your age" in low or "age-restricted" in low:
        return "Vídeo com restrição de idade (exige login)."
    if "live event" in low or "is live" in low:
        return "Transmissão ao vivo ainda em andamento; aguarde o encerramento."
    if "urlopen error" in low or "timed out" in low or "connection" in low:
        return "Falha de rede ao consultar o YouTube. Verifique sua conexão."
    if "unsupported url" in low:
        return "Link não suportado. Use uma URL válida do YouTube."
    if "ffmpeg" in low:
        return "FFmpeg não encontrado ou inacessível. Verifique as Configurações."
    if "copyright" in low:
        return "Vídeo bloqueado por direitos autorais nesta região."
    if "members-only" in low or "join this channel" in low:
        return "Vídeo exclusivo para membros do canal."
    clean = msg.replace("ERROR: ", "").strip()
    return clean[:240] if clean else "Não foi possível analisar este link."


def _compute_estimates(duration: int | None, source_size: int | None) -> dict[str, int]:
    estimates: dict[str, int] = {}
    if duration and duration > 0:
        for key, kbps in QUALITY_KBPS.items():
            if key == "original" and source_size and source_size > 0:
                estimates[key] = int(source_size)
            else:
                # kbps * 1000 / 8 bytes per second
                estimates[key] = int(duration * (kbps * 1000 / 8))
    elif source_size and source_size > 0:
        estimates["original"] = int(source_size)
    return estimates


def _build_js_runtimes(node_path: str) -> dict[str, dict[str, str]]:
    if node_path:
        return {"node": {"path": node_path}}
    return {"node": {}}


class _SilentLogger:
    def debug(self, msg: str) -> None:
        pass

    def warning(self, msg: str) -> None:
        pass

    def error(self, msg: str) -> None:
        pass


_cache_lock = threading.Lock()
_probe_cache: dict[tuple[str, bool], ProbeResult] = {}
_CACHE_TTL_SEC = 600


def clear_probe_cache() -> None:
    with _cache_lock:
        _probe_cache.clear()


def probe_url(
    url: str,
    *,
    allow_playlist: bool = False,
    node_path: str = "",
    use_cache: bool = True,
) -> ProbeResult:
    """Inspect a YouTube link without downloading media."""
    cleaned = (url or "").strip()
    if not is_youtube_url(cleaned):
        return ProbeResult(
            ok=False,
            url=cleaned,
            error_message="Cole um link válido do YouTube (youtube.com ou youtu.be).",
        )

    effective_playlist = allow_playlist or is_playlist_only_url(cleaned)
    cache_key = (cleaned, effective_playlist)

    if use_cache:
        with _cache_lock:
            cached = _probe_cache.get(cache_key)
            if cached and (time.time() - cached.cached_at) < _CACHE_TTL_SEC:
                log.info("Probe cache hit: %s", cleaned)
                return cached

    opts: dict[str, Any] = {
        "skip_download": True,
        "quiet": True,
        "no_warnings": True,
        "noplaylist": not effective_playlist,
        "extract_flat": "in_playlist" if effective_playlist else False,
        "socket_timeout": 20,
        "logger": _SilentLogger(),
        "js_runtimes": _build_js_runtimes(node_path),
        "format": "bestaudio[ext=m4a]/bestaudio[ext=webm]/bestaudio/best",
    }

    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(cleaned, download=False)
        if not info:
            return ProbeResult(
                ok=False,
                url=cleaned,
                error_message="Nenhum dado retornado pelo YouTube para este link.",
            )

        if info.get("_type") == "playlist" or (effective_playlist and info.get("entries")):
            entries_raw = [e for e in (info.get("entries") or []) if e]
            items: list[PlaylistItem] = []
            first_thumb = ""
            for e in entries_raw:
                entry_url = e.get("url") or ""
                if entry_url and not entry_url.startswith("http"):
                    entry_url = f"https://www.youtube.com/watch?v={entry_url}"
                elif not entry_url and e.get("id"):
                    entry_url = f"https://www.youtube.com/watch?v={e['id']}"
                if not entry_url:
                    continue
                if not first_thumb:
                    thumbs = e.get("thumbnails") or []
                    if thumbs and thumbs[-1].get("url"):
                        first_thumb = thumbs[-1]["url"]
                    elif e.get("id"):
                        first_thumb = f"https://i.ytimg.com/vi/{e['id']}/hqdefault.jpg"
                items.append(
                    PlaylistItem(
                        url=entry_url,
                        title=e.get("title") or "Vídeo sem título",
                        duration=e.get("duration"),
                        channel=e.get("channel") or e.get("uploader") or "",
                        index=len(items) + 1,
                    )
                )
            total_duration = sum(i.duration or 0 for i in items) or None
            result = ProbeResult(
                ok=bool(items),
                url=cleaned,
                title=info.get("title") or "Playlist do YouTube",
                channel=info.get("uploader") or info.get("channel") or "",
                duration=total_duration,
                thumbnail_url=first_thumb,
                is_playlist=True,
                playlist_count=len(items),
                has_list_param=True,
                estimated_sizes=_compute_estimates(total_duration, None),
                playlist_items=items,
                error_message="" if items else "A playlist está vazia ou indisponível.",
                raw_info={},
            )
        else:
            duration = info.get("duration")
            source_size = info.get("filesize") or info.get("filesize_approx")
            if not source_size and info.get("requested_formats"):
                source_size = sum(
                    (f.get("filesize") or f.get("filesize_approx") or 0)
                    for f in info["requested_formats"]
                ) or None
            source_ext = info.get("ext") or ""
            result = ProbeResult(
                ok=True,
                url=cleaned,
                title=info.get("title") or "Áudio do YouTube",
                channel=info.get("channel") or info.get("uploader") or "",
                duration=int(duration) if duration is not None else None,
                thumbnail_url=info.get("thumbnail") or "",
                video_id=info.get("id") or "",
                is_playlist=False,
                has_list_param=has_playlist_param(cleaned),
                source_ext=source_ext,
                source_size_bytes=int(source_size) if source_size else None,
                estimated_sizes=_compute_estimates(
                    int(duration) if duration is not None else None,
                    int(source_size) if source_size else None,
                ),
                raw_info=info,
            )

        with _cache_lock:
            _probe_cache[cache_key] = result
        log.info("Probe ok: %s | playlist=%s | title=%s", cleaned, result.is_playlist, result.title)
        return result
    except Exception as exc:
        log.warning("Probe failed for %s: %s", cleaned, exc)
        return ProbeResult(
            ok=False,
            url=cleaned,
            error_message=_friendly_error(exc),
        )
