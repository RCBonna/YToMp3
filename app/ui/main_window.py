"""Main desktop window for YToMp3 built with CustomTkinter."""

from __future__ import annotations

import io
import queue
import threading
import time
import urllib.request
from pathlib import Path
from tkinter import messagebox
from typing import Any

import customtkinter as ctk
from PIL import Image

from .. import __app_name__, __version__
from ..config import (
    APP_ROOT,
    AppConfig,
    append_history,
    clear_history,
    load_config,
    load_history,
    load_queue,
    save_config,
    save_queue,
)
from ..deps import DependencyStatus, check_dependencies
from ..logger import get_logger
from ..player import AudioPlayer, find_sibling_tool
from ..probe import QUALITY_LABELS, ProbeResult, probe_url
from ..queue_manager import ACTIVE_STATES, INTERRUPTED, QueueJob, QueueManager
from ..utils import (
    format_bytes,
    format_duration,
    format_speed,
    is_youtube_url,
    open_in_explorer,
    play_file_default,
    send_windows_toast,
)
from .settings_dialog import SettingsDialog
from .theme import (
    COLORS,
    FONT_BODY,
    FONT_BODY_BOLD,
    FONT_BRAND,
    FONT_HEADING,
    FONT_META,
    FONT_META_BOLD,
)

log = get_logger("ui")


class MainWindow(ctk.CTk):
    """Primary application window."""

    def __init__(self) -> None:
        super().__init__()
        self._config: AppConfig = load_config()
        ctk.set_appearance_mode(self._config.theme)
        ctk.set_default_color_theme("blue")

        self.title(f"{__app_name__} v{__version__} — Extrator de Áudio YouTube")
        self.geometry("900x700")
        self.minsize(740, 560)
        self.configure(fg_color=COLORS["bg"])

        icon_path = APP_ROOT / "assets" / "ytomp3.ico"
        if icon_path.exists():
            try:
                self.iconbitmap(str(icon_path))
            except Exception:
                pass

        self._deps: DependencyStatus = check_dependencies(self._config)
        self._player = AudioPlayer(
            ffplay_path=find_sibling_tool(self._deps.ffmpeg_path, "ffplay"),
            ffprobe_path=find_sibling_tool(self._deps.ffmpeg_path, "ffprobe"),
        )
        self._ui_queue: queue.Queue[tuple[str, Any]] = queue.Queue()
        self._queue_mgr = QueueManager(
            get_config=lambda: self._config,
            get_deps=lambda: self._deps,
            on_event=self._on_queue_event,
        )

        self._current_probe: ProbeResult | None = None
        self._thumb_ctk: ctk.CTkImage | None = None
        self._job_widgets: dict[str, dict[str, Any]] = {}
        self._history: list[dict[str, Any]] = load_history()
        self._last_clipboard_seen = ""
        self._probing = False
        self._probe_seq = 0
        self._probe_timeout_id: str | None = None
        self._queue_dirty = False
        self._last_queue_save = 0.0
        self._closing = False

        self._quality_key_by_label = {v: k for k, v in QUALITY_LABELS.items()}

        self._build_ui()
        self._refresh_deps_banner()
        self._render_history()
        self._restore_saved_queue()

        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.bind("<Escape>", lambda _e: self._clear_input_focus())
        self.bind("<Control-q>", lambda _e: self._on_close())

        # Poll worker events cleanly on the UI thread
        self.after(80, self._drain_ui_queue)
        if self._config.auto_paste_clipboard:
            self.after(300, self._check_clipboard)

    # ------------------------------------------------------------------ layout
    def _build_ui(self) -> None:
        root = ctk.CTkFrame(self, fg_color="transparent")
        root.pack(fill="both", expand=True, padx=24, pady=(18, 18))

        # Top header
        header = ctk.CTkFrame(root, fg_color="transparent")
        header.pack(fill="x", pady=(0, 14))

        title_col = ctk.CTkFrame(header, fg_color="transparent")
        title_col.pack(side="left")
        title_row = ctk.CTkFrame(title_col, fg_color="transparent")
        title_row.pack(anchor="w")
        ctk.CTkLabel(
            title_row, text=__app_name__, font=FONT_BRAND, text_color=COLORS["text"]
        ).pack(side="left")
        ctk.CTkLabel(
            title_row,
            text=f"Versão {__version__}",
            font=FONT_META,
            text_color=COLORS["text_muted"],
        ).pack(side="left", padx=(12, 0), pady=(6, 0))
        self._dest_label = ctk.CTkLabel(
            title_col,
            text=f"Destino: {self._config.output_dir}",
            font=FONT_META,
            text_color=COLORS["text_muted"],
        )
        self._dest_label.pack(anchor="w")

        header_actions = ctk.CTkFrame(header, fg_color="transparent")
        header_actions.pack(side="right", pady=6)

        ctk.CTkButton(
            header_actions,
            text="Abrir pasta",
            command=lambda: open_in_explorer(Path(self._config.output_dir)),
            font=FONT_META_BOLD,
            fg_color=COLORS["neutral_btn"],
            hover_color=COLORS["neutral_btn_hover"],
            text_color=COLORS["text"],
            width=102,
            height=34,
        ).pack(side="left", padx=(0, 8))

        ctk.CTkButton(
            header_actions,
            text="Configurações",
            command=self._open_settings,
            font=FONT_META_BOLD,
            fg_color=COLORS["neutral_btn"],
            hover_color=COLORS["neutral_btn_hover"],
            text_color=COLORS["text"],
            width=118,
            height=34,
        ).pack(side="left")

        ctk.CTkButton(
            header_actions,
            text="Sair",
            command=self._on_close,
            font=FONT_META_BOLD,
            fg_color="transparent",
            border_width=1,
            border_color=COLORS["error"],
            hover_color=COLORS["neutral_btn_hover"],
            text_color=COLORS["error"],
            width=72,
            height=34,
        ).pack(side="left", padx=(8, 0))

        # Dependency warning bar (only visible if FFmpeg/yt-dlp missing)
        self._deps_banner = ctk.CTkFrame(
            root,
            fg_color=COLORS["surface"],
            border_width=1,
            border_color=COLORS["warning"],
            corner_radius=8,
        )
        self._deps_banner_text = ctk.CTkLabel(
            self._deps_banner,
            text="",
            font=FONT_META_BOLD,
            text_color=COLORS["warning"],
        )
        self._deps_banner_text.pack(side="left", padx=14, pady=8)

        # URL input card
        input_card = ctk.CTkFrame(
            root,
            fg_color=COLORS["surface"],
            border_width=1,
            border_color=COLORS["border"],
            corner_radius=12,
        )
        input_card.pack(fill="x", pady=(0, 12))

        input_row = ctk.CTkFrame(input_card, fg_color="transparent")
        input_row.pack(fill="x", padx=14, pady=14)

        self._url_var = ctk.StringVar()
        self._url_entry = ctk.CTkEntry(
            input_row,
            textvariable=self._url_var,
            placeholder_text="Cole aqui o link do YouTube (vídeo ou playlist)...",
            font=FONT_BODY,
            height=40,
            border_color=COLORS["border"],
        )
        self._url_entry.pack(side="left", fill="x", expand=True, padx=(0, 8))
        self._url_entry.bind("<Return>", lambda _e: self._start_probe())

        ctk.CTkButton(
            input_row,
            text="Colar",
            command=self._paste_from_clipboard,
            font=FONT_META_BOLD,
            fg_color=COLORS["neutral_btn"],
            hover_color=COLORS["neutral_btn_hover"],
            text_color=COLORS["text"],
            width=74,
            height=40,
        ).pack(side="left", padx=(0, 8))

        self._probe_btn = ctk.CTkButton(
            input_row,
            text="Analisar",
            command=self._start_probe,
            font=FONT_BODY_BOLD,
            fg_color=COLORS["accent"],
            hover_color=COLORS["accent_hover"],
            text_color="#FFFFFF",
            width=112,
            height=40,
        )
        self._probe_btn.pack(side="left")

        self._status_line = ctk.CTkLabel(
            input_card,
            text="",
            font=FONT_META,
            text_color=COLORS["text_muted"],
            anchor="w",
        )
        self._status_line.pack(fill="x", padx=16, pady=(0, 10))
        self._status_line.pack_forget()

        # Preview card (shown after successful probe)
        self._preview_card = ctk.CTkFrame(
            root,
            fg_color=COLORS["surface"],
            border_width=1,
            border_color=COLORS["border"],
            corner_radius=12,
        )
        self._build_preview_contents(self._preview_card)

        # Tabs: Fila / Histórico
        self._tabs = ctk.CTkTabview(
            root,
            fg_color=COLORS["surface"],
            border_width=1,
            border_color=COLORS["border"],
            corner_radius=12,
            segmented_button_selected_color=COLORS["accent"],
            segmented_button_selected_hover_color=COLORS["accent_hover"],
            segmented_button_unselected_color=COLORS["surface_alt"],
            segmented_button_unselected_hover_color=COLORS["neutral_btn_hover"],
            text_color=COLORS["text"],
        )
        self._tabs.pack(fill="both", expand=True, pady=(4, 0))

        self._tab_queue = self._tabs.add("Fila")
        self._tab_history = self._tabs.add("Histórico")

        # Queue toolbar + scrollable list
        q_bar = ctk.CTkFrame(self._tab_queue, fg_color="transparent")
        q_bar.pack(fill="x", padx=8, pady=(2, 6))
        self._queue_summary = ctk.CTkLabel(
            q_bar, text="Nenhum item na fila", font=FONT_META, text_color=COLORS["text_muted"]
        )
        self._queue_summary.pack(side="left")
        ctk.CTkButton(
            q_bar,
            text="Limpar concluídos",
            command=self._queue_mgr.clear_finished,
            font=FONT_META,
            fg_color="transparent",
            hover_color=COLORS["surface_alt"],
            text_color=COLORS["text_muted"],
            width=120,
            height=26,
        ).pack(side="right")

        self._queue_list = ctk.CTkScrollableFrame(self._tab_queue, fg_color="transparent")
        self._queue_list.pack(fill="both", expand=True, padx=4, pady=(0, 4))
        self._queue_empty_label = ctk.CTkLabel(
            self._queue_list,
            text="Cole um link do YouTube acima e clique em Analisar para começar.",
            font=FONT_BODY,
            text_color=COLORS["text_muted"],
        )
        self._queue_empty_label.pack(pady=42)

        # History toolbar + scrollable list
        h_bar = ctk.CTkFrame(self._tab_history, fg_color="transparent")
        h_bar.pack(fill="x", padx=8, pady=(2, 6))
        self._history_summary = ctk.CTkLabel(
            h_bar, text="0 downloads recentes", font=FONT_META, text_color=COLORS["text_muted"]
        )
        self._history_summary.pack(side="left")
        ctk.CTkButton(
            h_bar,
            text="Limpar histórico",
            command=self._clear_history,
            font=FONT_META,
            fg_color="transparent",
            hover_color=COLORS["surface_alt"],
            text_color=COLORS["text_muted"],
            width=120,
            height=26,
        ).pack(side="right")

        self._history_list = ctk.CTkScrollableFrame(self._tab_history, fg_color="transparent")
        self._history_list.pack(fill="both", expand=True, padx=4, pady=(0, 4))

        # Compact single-track audio player bar (visible only when a track is loaded)
        self._player_bar = ctk.CTkFrame(
            root,
            fg_color=COLORS["surface"],
            border_width=1,
            border_color=COLORS["border"],
            corner_radius=12,
        )
        self._build_player_bar(self._player_bar)

    def _build_player_bar(self, bar: ctk.CTkFrame) -> None:
        top = ctk.CTkFrame(bar, fg_color="transparent")
        top.pack(fill="x", padx=14, pady=(10, 4))

        self._player_title = ctk.CTkLabel(
            top,
            text="",
            font=FONT_BODY_BOLD,
            text_color=COLORS["text"],
            anchor="w",
        )
        self._player_title.pack(side="left", fill="x", expand=True)

        self._player_time = ctk.CTkLabel(
            top,
            text="0:00 / --:--",
            font=FONT_META,
            text_color=COLORS["text_muted"],
            anchor="e",
        )
        self._player_time.pack(side="right", padx=(12, 0))

        bottom = ctk.CTkFrame(bar, fg_color="transparent")
        bottom.pack(fill="x", padx=14, pady=(0, 10))

        self._player_pause_btn = ctk.CTkButton(
            bottom,
            text="Pausar",
            command=self._toggle_pause,
            font=FONT_META_BOLD,
            fg_color=COLORS["accent"],
            hover_color=COLORS["accent_hover"],
            text_color="#FFFFFF",
            width=82,
            height=28,
        )
        self._player_pause_btn.pack(side="left", padx=(0, 6))

        ctk.CTkButton(
            bottom,
            text="Parar",
            command=self._stop_playback,
            font=FONT_META,
            fg_color=COLORS["neutral_btn"],
            hover_color=COLORS["neutral_btn_hover"],
            text_color=COLORS["text"],
            width=66,
            height=28,
        ).pack(side="left", padx=(0, 12))

        self._player_slider = ctk.CTkSlider(
            bottom,
            from_=0.0,
            to=1.0,
            command=self._on_player_seek,
            progress_color=COLORS["accent"],
            button_color=COLORS["accent"],
            button_hover_color=COLORS["accent_hover"],
            fg_color=COLORS["border"],
            height=16,
        )
        self._player_slider.set(0.0)
        self._player_slider.pack(side="left", fill="x", expand=True)
        self._player_seeking = False

    def _build_preview_contents(self, card: ctk.CTkFrame) -> None:
        inner = ctk.CTkFrame(card, fg_color="transparent")
        inner.pack(fill="x", padx=14, pady=14)

        self._thumb_label = ctk.CTkLabel(
            inner,
            text="",
            width=168,
            height=94,
            fg_color=COLORS["surface_alt"],
            corner_radius=8,
        )
        self._thumb_label.pack(side="left", padx=(0, 14), anchor="n")

        info = ctk.CTkFrame(inner, fg_color="transparent")
        info.pack(side="left", fill="x", expand=True)

        self._prev_title = ctk.CTkLabel(
            info,
            text="",
            font=FONT_HEADING,
            text_color=COLORS["text"],
            anchor="w",
            justify="left",
            wraplength=540,
        )
        self._prev_title.pack(fill="x")

        self._prev_meta = ctk.CTkLabel(
            info,
            text="",
            font=FONT_META,
            text_color=COLORS["text_muted"],
            anchor="w",
        )
        self._prev_meta.pack(fill="x", pady=(2, 8))

        controls = ctk.CTkFrame(info, fg_color="transparent")
        controls.pack(fill="x")

        self._quality_var = ctk.StringVar(
            value=QUALITY_LABELS.get(self._config.default_quality, QUALITY_LABELS["medium"])
        )
        self._quality_menu = ctk.CTkOptionMenu(
            controls,
            variable=self._quality_var,
            values=list(QUALITY_LABELS.values()),
            command=lambda _v: self._update_estimate_text(),
            font=FONT_META_BOLD,
            fg_color=COLORS["surface_alt"],
            button_color=COLORS["neutral_btn"],
            button_hover_color=COLORS["neutral_btn_hover"],
            text_color=COLORS["text"],
            height=34,
            width=235,
        )
        self._quality_menu.pack(side="left", padx=(0, 10))

        self._playlist_mode_var = ctk.StringVar(value="Só este vídeo")
        self._playlist_switch = ctk.CTkSegmentedButton(
            controls,
            values=["Só este vídeo", "Playlist inteira"],
            variable=self._playlist_mode_var,
            command=self._on_playlist_mode_change,
            font=FONT_META,
            selected_color=COLORS["accent"],
            selected_hover_color=COLORS["accent_hover"],
            unselected_color=COLORS["surface_alt"],
            height=34,
            width=260,
            dynamic_resizing=False,
        )

        self._download_btn = ctk.CTkButton(
            controls,
            text="Extrair áudio",
            command=self._start_download_from_preview,
            font=FONT_BODY_BOLD,
            fg_color=COLORS["accent"],
            hover_color=COLORS["accent_hover"],
            text_color="#FFFFFF",
            height=34,
            width=142,
        )
        self._download_btn.pack(side="right")

        self._estimate_label = ctk.CTkLabel(
            info, text="", font=FONT_META, text_color=COLORS["text_muted"], anchor="w"
        )
        self._estimate_label.pack(fill="x", pady=(6, 0))

    # ------------------------------------------------------------- actions
    def _clear_input_focus(self) -> None:
        self.focus_set()

    def _set_status(self, message: str, is_error: bool = False) -> None:
        if not message:
            self._status_line.pack_forget()
            return
        self._status_line.configure(
            text=message,
            text_color=COLORS["error"] if is_error else COLORS["text_muted"],
        )
        self._status_line.pack(fill="x", padx=16, pady=(0, 10))

    def _refresh_deps_banner(self) -> None:
        if self._deps.all_ready:
            self._deps_banner.pack_forget()
        else:
            missing = []
            if not self._deps.yt_dlp_ok:
                missing.append("yt-dlp")
            if not self._deps.ffmpeg_ok:
                missing.append("FFmpeg")
            self._deps_banner_text.configure(
                text=f"Dependência ausente: {', '.join(missing)}. Abra Configurações para ajustar ou use o modo Original (M4A/Opus)."
            )
            self._deps_banner.pack(fill="x", pady=(0, 10), after=self._dest_label.master.master)

    def _check_clipboard(self) -> None:
        try:
            clip = self.clipboard_get().strip()
        except Exception:
            return
        if clip and clip != self._last_clipboard_seen and is_youtube_url(clip):
            self._last_clipboard_seen = clip
            if not self._url_var.get().strip():
                self._url_var.set(clip)
                self._set_status("Link do YouTube detectado na área de transferência. Clique em Analisar.")

    def _paste_from_clipboard(self) -> None:
        try:
            text = self.clipboard_get().strip()
        except Exception:
            self._set_status("Área de transferência vazia.", is_error=True)
            return
        if text:
            self._url_var.set(text)
            self._last_clipboard_seen = text
            self._set_status("")
            if is_youtube_url(text):
                self._start_probe()

    def _start_probe(self, *, allow_playlist: bool = False) -> None:
        if self._probing:
            return
        url = self._url_var.get().strip()
        if not url:
            self._set_status("Cole um link do YouTube antes de analisar.", is_error=True)
            return
        if not is_youtube_url(url):
            self._set_status("Link inválido. Use uma URL do YouTube (youtube.com ou youtu.be).", is_error=True)
            return

        self._probing = True
        self._probe_seq += 1
        seq = self._probe_seq
        self._probe_btn.configure(state="disabled", text="Analisando...")
        self._set_status("Verificando disponibilidade e metadados no YouTube...")

        if self._probe_timeout_id is not None:
            try:
                self.after_cancel(self._probe_timeout_id)
            except Exception:
                pass
        self._probe_timeout_id = self.after(45000, lambda s=seq: self._on_probe_timeout(s))

        node_path = self._deps.node_path

        def worker() -> None:
            try:
                res = probe_url(url, allow_playlist=allow_playlist, node_path=node_path)
            except Exception as exc:
                log.exception("Unexpected error during probe")
                res = ProbeResult(
                    ok=False,
                    url=url,
                    error_message=f"Erro ao analisar link: {exc}",
                )
            self._ui_queue.put(("probe_done", (seq, res)))

        threading.Thread(target=worker, daemon=True).start()

    def _on_probe_timeout(self, seq: int) -> None:
        if not self._probing or seq != self._probe_seq:
            return
        self._probing = False
        self._probe_timeout_id = None
        self._probe_btn.configure(state="normal", text="Analisar")
        self._set_status("A análise demorou mais de 45s e foi liberada. Tente novamente.", is_error=True)

    def _on_playlist_mode_change(self, value: str) -> None:
        if not self._current_probe:
            return
        want_playlist = value == "Playlist inteira"
        if want_playlist != self._current_probe.is_playlist:
            self._start_probe(allow_playlist=want_playlist)

    def _on_probe_done(self, payload: tuple[int, ProbeResult]) -> None:
        seq, res = payload
        if seq != self._probe_seq:
            return
        if self._probe_timeout_id is not None:
            try:
                self.after_cancel(self._probe_timeout_id)
            except Exception:
                pass
            self._probe_timeout_id = None
        self._probing = False
        self._probe_btn.configure(state="normal", text="Analisar")

        if not res.ok:
            self._preview_card.pack_forget()
            self._set_status(res.error_message, is_error=True)
            return

        self._current_probe = res
        self._set_status("")
        self._prev_title.configure(text=res.title)

        meta_parts = []
        if res.channel:
            meta_parts.append(res.channel)
        if res.is_playlist:
            meta_parts.append(f"{res.playlist_count} vídeos")
        if res.duration:
            meta_parts.append(format_duration(res.duration))
        self._prev_meta.configure(text=" · ".join(meta_parts))

        if res.has_list_param and not res.is_playlist:
            self._playlist_mode_var.set("Só este vídeo")
            self._playlist_switch.pack(side="left", padx=(0, 10))
        elif res.is_playlist and "v=" in res.url:
            self._playlist_mode_var.set("Playlist inteira")
            self._playlist_switch.pack(side="left", padx=(0, 10))
        else:
            self._playlist_switch.pack_forget()

        if res.is_playlist:
            self._download_btn.configure(text=f"Baixar {res.playlist_count} áudios")
        else:
            self._download_btn.configure(text="Extrair áudio")

        self._update_estimate_text()
        self._preview_card.pack(fill="x", pady=(0, 12), before=self._tabs)

        # Load thumbnail asynchronously (keep previous image until the new one is ready)
        if not res.thumbnail_url:
            self._show_thumbnail(Image.new("RGB", (168, 94), (40, 44, 52)))
            self._thumb_label.configure(text="Sem capa")
        if res.thumbnail_url:
            threading.Thread(target=self._fetch_thumb, args=(res.thumbnail_url,), daemon=True).start()

    def _fetch_thumb(self, url: str) -> None:
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=8) as resp:
                raw = resp.read()
            img = Image.open(io.BytesIO(raw)).convert("RGB")
            img.thumbnail((168, 94), Image.Resampling.LANCZOS)
            self._ui_queue.put(("thumb_ready", img))
        except Exception:
            self._ui_queue.put(("thumb_failed", None))

    def _update_estimate_text(self) -> None:
        res = self._current_probe
        if not res:
            return
        q_key = self._quality_key_by_label.get(self._quality_var.get(), self._config.default_quality)
        est = res.estimate_for(q_key)
        if q_key == "original":
            note = "Sem conversão (muito mais rápido, mantém áudio original)."
        else:
            note = f"Conversão MP3 com FFmpeg ({self._config.concurrent_fragments} fragmentos paralelos)."
        if est:
            self._estimate_label.configure(text=f"Tamanho estimado: {format_bytes(est)} · {note}")
        else:
            self._estimate_label.configure(text=note)

    def _start_download_from_preview(self) -> None:
        res = self._current_probe
        if not res:
            return
        q_key = self._quality_key_by_label.get(self._quality_var.get(), self._config.default_quality)
        if q_key != "original" and not self._deps.ffmpeg_ok:
            messagebox.showwarning(
                "FFmpeg não encontrado",
                "Instale o FFmpeg ou configure o caminho em Configurações.\n"
                "Você também pode escolher 'Original sem conversão (M4A/Opus)'.",
                parent=self,
            )
            return

        if res.is_playlist and res.playlist_items:
            total = len(res.playlist_items)
            digits = max(2, len(str(total)))
            subfolder = res.title if self._config.playlist_subfolder else ""
            for item in res.playlist_items:
                prefix = f"{item.index:0{digits}d} - " if self._config.playlist_numbering and item.index else ""
                self._queue_mgr.enqueue(
                    item.url,
                    title=item.title,
                    quality=q_key,
                    channel=item.channel,
                    duration=item.duration,
                    subfolder=subfolder,
                    file_prefix=prefix,
                )
        else:
            self._queue_mgr.enqueue(
                res.url,
                title=res.title,
                quality=q_key,
                channel=res.channel,
                duration=res.duration,
            )

        self._tabs.set("Fila")
        self._set_status("Adicionado à fila de extração.")

    # ------------------------------------------------------------- queue UI
    def _on_queue_event(self, event: str, job: QueueJob) -> None:
        self._ui_queue.put((f"job_{event}", job))

    def _drain_ui_queue(self) -> None:
        """Process worker events on the UI thread. Never lets one bad event stop the loop."""
        try:
            for _ in range(200):
                try:
                    kind, payload = self._ui_queue.get_nowait()
                except queue.Empty:
                    break
                try:
                    self._handle_ui_event(kind, payload)
                except Exception:
                    log.exception("UI event handler failed (kind=%s)", kind)
            try:
                self._update_queue_summary()
            except Exception:
                log.exception("Queue summary update failed")
            try:
                self._update_player_bar()
            except Exception:
                log.exception("Player bar update failed")
            if self._queue_dirty and not self._closing and (time.monotonic() - self._last_queue_save) >= 1.5:
                self._save_queue_now()
        finally:
            # Always reschedule, otherwise the whole screen freezes silently
            self.after(80, self._drain_ui_queue)

    def _handle_ui_event(self, kind: str, payload: Any) -> None:
        if kind.startswith("job_"):
            self._queue_dirty = True
        if kind == "probe_done":
            self._on_probe_done(payload)
        elif kind == "thumb_ready":
            self._show_thumbnail(payload)
        elif kind == "thumb_failed":
            self._show_thumbnail(Image.new("RGB", (168, 94), (40, 44, 52)))
            self._thumb_label.configure(text="Sem capa")
        elif kind in ("job_added", "job_updated", "job_failed"):
            self._upsert_job_row(payload)
        elif kind == "job_finished":
            self._upsert_job_row(payload)
            self._record_history(payload)
            if self._config.toast_notifications:
                send_windows_toast("YToMp3 — Concluído", payload.title[:90])
        elif kind == "job_cleared":
            self._rebuild_queue_list()

    def _show_thumbnail(self, img: Image.Image) -> None:
        # Set the new image on the label BEFORE dropping the old reference.
        # Dropping the old CTkImage first deletes its Tk photo while the label still
        # points to it -> TclError 'image "pyimageN" doesn't exist'.
        new_img = ctk.CTkImage(light_image=img, dark_image=img, size=img.size)
        self._thumb_label.configure(image=new_img, text="")
        self._thumb_ctk = new_img

    def report_callback_exception(self, exc: type, val: BaseException, tb: Any) -> None:  # type: ignore[override]
        """Log Tk callback errors (pythonw has no console, so they were invisible)."""
        log.error("Tk callback exception", exc_info=(exc, val, tb))

    def _rebuild_queue_list(self) -> None:
        for widgets in self._job_widgets.values():
            widgets["frame"].destroy()
        self._job_widgets.clear()
        jobs = self._queue_mgr.list_jobs()
        if not jobs:
            self._queue_empty_label.pack(pady=42)
            return
        self._queue_empty_label.pack_forget()
        for job in jobs:
            self._upsert_job_row(job)

    def _upsert_job_row(self, job: QueueJob) -> None:
        self._queue_empty_label.pack_forget()
        if job.job_id not in self._job_widgets:
            frame = ctk.CTkFrame(
                self._queue_list,
                fg_color=COLORS["surface_alt"],
                border_width=1,
                border_color=COLORS["border"],
                corner_radius=10,
            )
            frame.pack(fill="x", pady=(0, 8), padx=2)

            top = ctk.CTkFrame(frame, fg_color="transparent")
            top.pack(fill="x", padx=12, pady=(10, 4))

            title_lbl = ctk.CTkLabel(
                top,
                text=job.title,
                font=FONT_BODY_BOLD,
                text_color=COLORS["text"],
                anchor="w",
            )
            title_lbl.pack(side="left", fill="x", expand=True)

            pct_lbl = ctk.CTkLabel(
                top,
                text="0%",
                font=FONT_META_BOLD,
                text_color=COLORS["text_muted"],
                width=50,
                anchor="e",
            )
            pct_lbl.pack(side="right")

            bar = ctk.CTkProgressBar(
                frame,
                height=7,
                progress_color=COLORS["accent"],
                fg_color=COLORS["border"],
            )
            bar.pack(fill="x", padx=12, pady=(2, 6))
            bar.set(0)

            bottom = ctk.CTkFrame(frame, fg_color="transparent")
            bottom.pack(fill="x", padx=12, pady=(0, 10))

            stage_lbl = ctk.CTkLabel(
                bottom,
                text=job.stage_label,
                font=FONT_META,
                text_color=COLORS["text_muted"],
                anchor="w",
            )
            stage_lbl.pack(side="left", fill="x", expand=True)

            btn_box = ctk.CTkFrame(bottom, fg_color="transparent")
            btn_box.pack(side="right")

            self._job_widgets[job.job_id] = {
                "frame": frame,
                "title": title_lbl,
                "pct": pct_lbl,
                "bar": bar,
                "stage": stage_lbl,
                "btn_box": btn_box,
                "last_state": None,
            }

        w = self._job_widgets[job.job_id]
        w["title"].configure(text=job.title)
        w["bar"].set(max(0.0, min(1.0, job.percent / 100.0)))
        w["pct"].configure(text=f"{job.percent:.0f}%")

        # Compose stage line with speed & ETA when downloading
        parts = [job.stage_label]
        if job.status == "downloading":
            sp = format_speed(job.speed_bps)
            if sp:
                parts.append(sp)
            if job.eta_seconds is not None and job.eta_seconds > 0:
                parts.append(f"ETA {format_duration(job.eta_seconds)}")
        elif job.status == "done" and job.size_bytes:
            parts.append(format_bytes(job.size_bytes))
        elif job.status == "error" and job.error_message:
            parts = [job.error_message]
        elif job.status == INTERRUPTED:
            parts = ["Interrompido (o app foi fechado). Clique em Retomar para baixar de novo."]

        stage_color = COLORS["text_muted"]
        bar_color = COLORS["accent"]
        if job.status == "done":
            stage_color = COLORS["success"]
            bar_color = COLORS["success"]
        elif job.status == "error":
            stage_color = COLORS["error"]
            bar_color = COLORS["error"]
        elif job.status == "cancelled":
            bar_color = COLORS["text_muted"]
        elif job.status == INTERRUPTED:
            stage_color = COLORS["warning"]
            bar_color = COLORS["text_muted"]

        w["stage"].configure(text=" · ".join(parts), text_color=stage_color)
        w["bar"].configure(progress_color=bar_color)

        # Rebuild action buttons only when job state category changes
        if job.status in ("queued", "analyzing", "downloading", "converting", "finalizing"):
            cat = "active"
        else:
            cat = job.status

        if w["last_state"] != cat:
            w["last_state"] = cat
            for child in w["btn_box"].winfo_children():
                child.destroy()
            if cat == "active":
                ctk.CTkButton(
                    w["btn_box"],
                    text="Cancelar",
                    command=lambda jid=job.job_id: self._queue_mgr.cancel(jid),
                    font=FONT_META,
                    fg_color=COLORS["neutral_btn"],
                    hover_color=COLORS["neutral_btn_hover"],
                    text_color=COLORS["text"],
                    width=76,
                    height=26,
                ).pack(side="left")
            elif cat == "done":
                ctk.CTkButton(
                    w["btn_box"],
                    text="Reproduzir",
                    command=lambda p=job.output_path, t=job.title: self._play_track(p, t),
                    font=FONT_META,
                    fg_color=COLORS["neutral_btn"],
                    hover_color=COLORS["neutral_btn_hover"],
                    text_color=COLORS["text"],
                    width=84,
                    height=26,
                ).pack(side="left", padx=(0, 6))
                ctk.CTkButton(
                    w["btn_box"],
                    text="Abrir pasta",
                    command=lambda p=job.output_path: open_in_explorer(Path(p)),
                    font=FONT_META,
                    fg_color=COLORS["neutral_btn"],
                    hover_color=COLORS["neutral_btn_hover"],
                    text_color=COLORS["text"],
                    width=84,
                    height=26,
                ).pack(side="left")
            elif cat in ("error", "cancelled", INTERRUPTED):
                ctk.CTkButton(
                    w["btn_box"],
                    text="Retomar" if cat == INTERRUPTED else "Tentar novamente",
                    command=lambda jid=job.job_id: self._queue_mgr.resume(jid),
                    font=FONT_META,
                    fg_color=COLORS["neutral_btn"],
                    hover_color=COLORS["neutral_btn_hover"],
                    text_color=COLORS["text"],
                    width=118,
                    height=26,
                ).pack(side="left", padx=(0, 6))
                ctk.CTkButton(
                    w["btn_box"],
                    text="Remover",
                    command=lambda jid=job.job_id: self._queue_mgr.remove(jid),
                    font=FONT_META,
                    fg_color=COLORS["neutral_btn"],
                    hover_color=COLORS["neutral_btn_hover"],
                    text_color=COLORS["text"],
                    width=76,
                    height=26,
                ).pack(side="left")

    def _update_queue_summary(self) -> None:
        jobs = self._queue_mgr.list_jobs()
        if not jobs:
            self._queue_summary.configure(text="Nenhum item na fila")
            return
        active = sum(1 for j in jobs if j.status in ACTIVE_STATES)
        done = sum(1 for j in jobs if j.status == "done")
        interrupted = sum(1 for j in jobs if j.status == INTERRUPTED)
        text = f"{len(jobs)} itens · {active} em andamento · {done} concluídos"
        if interrupted:
            text += f" · {interrupted} interrompidos"
        self._queue_summary.configure(text=text)

    # ------------------------------------------------------- queue persistence
    def _save_queue_now(self) -> None:
        try:
            save_queue(self._queue_mgr.to_records())
            self._queue_dirty = False
            self._last_queue_save = time.monotonic()
        except Exception:
            log.exception("Failed to save queue.json")

    def _restore_saved_queue(self) -> None:
        records = load_queue()
        if not records:
            return
        interrupted = self._queue_mgr.restore(records)
        self._rebuild_queue_list()
        self._update_queue_summary()
        log.info("Restored %d queue items (%d interrupted)", len(records), interrupted)
        if interrupted:
            self.after(600, lambda n=interrupted: self._ask_resume(n))

    def _ask_resume(self, count: int) -> None:
        if messagebox.askyesno(
            "Retomar downloads",
            f"{count} item(ns) não terminaram na última vez que o app foi fechado.\n\n"
            "Deseja retomar agora?\n(Você também pode retomar depois pelo botão Retomar de cada item.)",
            parent=self,
        ):
            self._queue_mgr.resume_interrupted()
            self._set_status(f"Retomando {count} item(ns) da sessão anterior.")
        else:
            self._set_status(f"{count} item(ns) interrompidos aguardando na fila.")

    # ------------------------------------------------------------ history UI
    def _record_history(self, job: QueueJob) -> None:
        entry = {
            "title": job.title,
            "url": job.url,
            "output_path": job.output_path,
            "size_bytes": job.size_bytes,
            "quality": job.quality,
            "created_at": job.created_at,
        }
        self._history = append_history(entry)
        self._render_history()

    def _clear_history(self) -> None:
        clear_history()
        self._history = []
        self._render_history()

    def _render_history(self) -> None:
        for child in self._history_list.winfo_children():
            child.destroy()
        self._history_summary.configure(text=f"{len(self._history)} downloads recentes")
        if not self._history:
            ctk.CTkLabel(
                self._history_list,
                text="Seus downloads concluídos aparecerão aqui.",
                font=FONT_BODY,
                text_color=COLORS["text_muted"],
            ).pack(pady=42)
            return

        for item in self._history:
            card = ctk.CTkFrame(
                self._history_list,
                fg_color=COLORS["surface_alt"],
                border_width=1,
                border_color=COLORS["border"],
                corner_radius=10,
            )
            card.pack(fill="x", pady=(0, 8), padx=2)

            left = ctk.CTkFrame(card, fg_color="transparent")
            left.pack(side="left", fill="x", expand=True, padx=12, pady=10)
            ctk.CTkLabel(
                left,
                text=item.get("title", "Áudio"),
                font=FONT_BODY_BOLD,
                text_color=COLORS["text"],
                anchor="w",
            ).pack(fill="x")
            meta = f"{item.get('created_at', '')} · {format_bytes(item.get('size_bytes'))}"
            ctk.CTkLabel(
                left,
                text=meta,
                font=FONT_META,
                text_color=COLORS["text_muted"],
                anchor="w",
            ).pack(fill="x")

            right = ctk.CTkFrame(card, fg_color="transparent")
            right.pack(side="right", padx=12)
            out_path = item.get("output_path", "")
            ctk.CTkButton(
                right,
                text="Reproduzir",
                command=lambda p=out_path, t=item.get("title", "Áudio"): self._play_track(p, t),
                font=FONT_META,
                fg_color=COLORS["neutral_btn"],
                hover_color=COLORS["neutral_btn_hover"],
                text_color=COLORS["text"],
                width=84,
                height=28,
            ).pack(side="left", padx=(0, 6))
            ctk.CTkButton(
                right,
                text="Pasta",
                command=lambda p=out_path: open_in_explorer(Path(p)),
                font=FONT_META,
                fg_color=COLORS["neutral_btn"],
                hover_color=COLORS["neutral_btn_hover"],
                text_color=COLORS["text"],
                width=64,
                height=28,
            ).pack(side="left")

    # ------------------------------------------------------------ player UI
    def _play_track(self, file_path: str, title: str = "") -> None:
        if not file_path:
            return
        path = Path(file_path)
        if not path.is_file():
            self._set_status("Arquivo não encontrado no disco.", is_error=True)
            return
        if not self._player.available:
            play_file_default(path)
            return
        try:
            self._player.play(path, title=title or path.stem)
            self._player_title.configure(text=self._player.title)
            self._player_pause_btn.configure(text="Pausar")
            self._player_slider.set(0.0)
            self._player_bar.pack(fill="x", pady=(10, 0))
        except Exception as exc:
            log.exception("Failed to start in-app player")
            self._set_status(f"Falha ao reproduzir: {exc}", is_error=True)

    def _toggle_pause(self) -> None:
        if not self._player.is_loaded:
            return
        self._player.toggle_pause()
        self._player_pause_btn.configure(text="Continuar" if self._player.paused else "Pausar")

    def _stop_playback(self) -> None:
        self._player.stop()
        self._player_bar.pack_forget()

    def _on_player_seek(self, value: float) -> None:
        if not self._player.is_loaded or not self._player.duration:
            return
        self._player.seek(value * self._player.duration)

    def _update_player_bar(self) -> None:
        if not self._player.is_loaded:
            return
        if self._player.finished():
            self._stop_playback()
            return
        pos = self._player.position()
        dur = self._player.duration
        if dur and dur > 0:
            self._player_time.configure(text=f"{format_duration(pos)} / {format_duration(dur)}")
            self._player_slider.set(max(0.0, min(1.0, pos / dur)))
        else:
            self._player_time.configure(text=f"{format_duration(pos)} / --:--")

    # -------------------------------------------------------------- settings
    def _open_settings(self) -> None:
        SettingsDialog(self, self._config, self._deps, self._apply_settings)

    def _apply_settings(self, new_cfg: AppConfig, new_deps: DependencyStatus) -> None:
        save_config(new_cfg)
        self._config = new_cfg
        self._deps = new_deps
        self._player.ffplay_path = find_sibling_tool(new_deps.ffmpeg_path, "ffplay")
        self._player.ffprobe_path = find_sibling_tool(new_deps.ffmpeg_path, "ffprobe")
        ctk.set_appearance_mode(new_cfg.theme)
        self._dest_label.configure(text=f"Destino: {new_cfg.output_dir}")
        self._quality_var.set(QUALITY_LABELS.get(new_cfg.default_quality, QUALITY_LABELS["medium"]))
        self._update_estimate_text()
        self._refresh_deps_banner()
        self._set_status("Configurações salvas em config.json.")

    def _on_close(self) -> None:
        if self._closing:
            return
        active = self._queue_mgr.active_count()
        if active and not messagebox.askyesno(
            "Sair do YToMp3",
            f"Há {active} item(ns) em andamento ou aguardando na fila.\n\n"
            "Eles ficarão salvos como interrompidos e você poderá retomá-los ao abrir o app de novo.\n\n"
            "Deseja sair?",
            parent=self,
        ):
            return
        self._closing = True
        self._player.stop()
        # Save BEFORE shutdown, so active items are stored as 'interrupted' (not 'cancelled')
        self._save_queue_now()
        self._queue_mgr.shutdown()
        self.destroy()
