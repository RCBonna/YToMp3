"""Thread-safe download queue manager with parallel downloads and bounded conversions."""

from __future__ import annotations

import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime
from typing import Callable

from .config import AppConfig
from .deps import DependencyStatus
from .downloader import DownloadResult, ProgressUpdate, download_audio


@dataclass
class QueueJob:
    """Represents a queued, active, or finished download item."""

    job_id: str
    url: str
    title: str
    quality: str
    channel: str = ""
    duration: int | None = None
    status: str = "queued"  # queued | analyzing | downloading | converting | finalizing | done | error | cancelled
    stage_label: str = "Aguardando..."
    percent: float = 0.0
    speed_bps: float | None = None
    eta_seconds: float | None = None
    output_path: str = ""
    size_bytes: int = 0
    error_message: str = ""
    created_at: str = field(default_factory=lambda: datetime.now().strftime("%d/%m/%Y %H:%M"))
    cancel_event: threading.Event = field(default_factory=threading.Event, repr=False)


class QueueManager:
    """Schedules concurrent audio downloads while bounding CPU-heavy FFmpeg jobs."""

    def __init__(
        self,
        get_config: Callable[[], AppConfig],
        get_deps: Callable[[], DependencyStatus],
        on_event: Callable[[str, QueueJob], None],
    ) -> None:
        self._get_config = get_config
        self._get_deps = get_deps
        self._on_event = on_event
        self._lock = threading.Lock()
        self._jobs: dict[str, QueueJob] = {}
        self._order: list[str] = []

        cfg = get_config()
        self._executor = ThreadPoolExecutor(
            max_workers=max(1, cfg.max_parallel_downloads),
            thread_name_prefix="ytomp3-dl",
        )
        self._conv_semaphore = threading.Semaphore(max(1, cfg.max_parallel_conversions))
        self._shutdown = False

    def list_jobs(self) -> list[QueueJob]:
        with self._lock:
            return [self._jobs[jid] for jid in self._order if jid in self._jobs]

    def get_job(self, job_id: str) -> QueueJob | None:
        with self._lock:
            return self._jobs.get(job_id)

    def enqueue(
        self,
        url: str,
        *,
        title: str = "",
        quality: str | None = None,
        channel: str = "",
        duration: int | None = None,
    ) -> QueueJob:
        cfg = self._get_config()
        job = QueueJob(
            job_id=uuid.uuid4().hex[:8],
            url=url.strip(),
            title=title.strip() or url.strip(),
            quality=quality or cfg.default_quality,
            channel=channel,
            duration=duration,
        )
        with self._lock:
            self._jobs[job.job_id] = job
            self._order.insert(0, job.job_id)

        self._on_event("added", job)
        self._executor.submit(self._run_job, job)
        return job

    def cancel(self, job_id: str) -> None:
        with self._lock:
            job = self._jobs.get(job_id)
        if not job:
            return
        if job.status in ("done", "error", "cancelled"):
            return
        job.cancel_event.set()
        if job.status == "queued":
            job.status = "cancelled"
            job.stage_label = "Cancelado"
            job.percent = 0.0
            self._on_event("updated", job)

    def cancel_all(self) -> None:
        for job in self.list_jobs():
            self.cancel(job.job_id)

    def retry(self, job_id: str) -> QueueJob | None:
        job = self.get_job(job_id)
        if not job:
            return None
        return self.enqueue(
            job.url,
            title=job.title,
            quality=job.quality,
            channel=job.channel,
            duration=job.duration,
        )

    def clear_finished(self) -> None:
        with self._lock:
            keep = [
                jid for jid in self._order
                if self._jobs[jid].status in ("queued", "analyzing", "downloading", "converting", "finalizing")
            ]
            removed = set(self._order) - set(keep)
            for jid in removed:
                self._jobs.pop(jid, None)
            self._order = keep
        if removed:
            dummy = QueueJob(job_id="", url="", title="", quality="medium")
            self._on_event("cleared", dummy)

    def _run_job(self, job: QueueJob) -> None:
        if job.cancel_event.is_set() or self._shutdown:
            job.status = "cancelled"
            job.stage_label = "Cancelado"
            self._on_event("updated", job)
            return

        cfg = self._get_config()
        deps = self._get_deps()

        def on_progress(upd: ProgressUpdate) -> None:
            job.status = upd.stage
            job.stage_label = upd.stage_label
            job.percent = upd.percent
            job.speed_bps = upd.speed_bps
            job.eta_seconds = upd.eta_seconds
            if upd.output_path:
                job.output_path = upd.output_path
            if upd.error_message:
                job.error_message = upd.error_message
            self._on_event("updated", job)

        result: DownloadResult = download_audio(
            job_id=job.job_id,
            url=job.url,
            cfg=cfg,
            ffmpeg_path=deps.ffmpeg_path,
            node_path=deps.node_path,
            quality=job.quality,
            title_hint=job.title,
            cancel_event=job.cancel_event,
            conversion_semaphore=self._conv_semaphore,
            on_progress=on_progress,
        )

        if result.ok:
            job.status = "done"
            job.stage_label = "Concluído"
            job.percent = 100.0
            job.output_path = result.output_path
            job.size_bytes = result.size_bytes
            if result.title:
                job.title = result.title
            self._on_event("finished", job)
        elif result.cancelled:
            job.status = "cancelled"
            job.stage_label = "Cancelado"
            self._on_event("updated", job)
        else:
            job.status = "error"
            job.stage_label = "Erro"
            job.error_message = result.error_message
            self._on_event("failed", job)

    def shutdown(self) -> None:
        self._shutdown = True
        self.cancel_all()
        self._executor.shutdown(wait=False, cancel_futures=True)
