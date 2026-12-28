"""Settings and dependency diagnostics dialog for YToMp3."""

from __future__ import annotations

import threading
from tkinter import filedialog, messagebox
from typing import Callable

import customtkinter as ctk

from ..config import AppConfig
from ..deps import DependencyStatus, check_dependencies, upgrade_yt_dlp
from ..probe import QUALITY_LABELS
from .theme import COLORS, FONT_BODY, FONT_BODY_BOLD, FONT_HEADING, FONT_META, FONT_META_BOLD


class SettingsDialog(ctk.CTkToplevel):
    """Modal dialog to edit config.json and verify/update dependencies."""

    def __init__(
        self,
        parent: ctk.CTk,
        config: AppConfig,
        deps: DependencyStatus,
        on_save: Callable[[AppConfig, DependencyStatus], None],
    ) -> None:
        super().__init__(parent)
        self.title("Configurações")
        self.geometry("640x680")
        self.minsize(580, 560)
        self.configure(fg_color=COLORS["bg"])
        self.transient(parent)
        self.grab_set()

        self._config = config
        self._deps = deps
        self._on_save = on_save
        self._updating = False

        self._quality_key_by_label = {v: k for k, v in QUALITY_LABELS.items()}
        self._theme_labels = {"system": "Sistema", "dark": "Escuro", "light": "Claro"}
        self._theme_key_by_label = {v: k for k, v in self._theme_labels.items()}

        self._build_ui()
        self.after(50, self.focus_force)

    def _build_ui(self) -> None:
        container = ctk.CTkScrollableFrame(self, fg_color="transparent")
        container.pack(fill="both", expand=True, padx=22, pady=(18, 12))

        ctk.CTkLabel(
            container, text="Configurações do aplicativo", font=FONT_HEADING, text_color=COLORS["text"]
        ).pack(anchor="w", pady=(0, 12))

        # --- Paths section ---
        paths = self._section(container, "Pastas e arquivos")
        self._out_var = ctk.StringVar(value=self._config.output_dir)
        self._temp_var = ctk.StringVar(value=self._config.temp_dir)
        self._tpl_var = ctk.StringVar(value=self._config.filename_template)
        self._ffmpeg_var = ctk.StringVar(value=self._config.ffmpeg_path)

        self._path_row(paths, "Pasta de saída (MP3)", self._out_var, self._pick_dir)
        self._path_row(paths, "Pasta temporária", self._temp_var, self._pick_dir)
        self._path_row(
            paths,
            "FFmpeg (opcional, autodetectado)",
            self._ffmpeg_var,
            self._pick_ffmpeg,
        )

        ctk.CTkLabel(paths, text="Padrão do nome do arquivo", font=FONT_META, text_color=COLORS["text_muted"]).pack(
            anchor="w", padx=14, pady=(8, 2)
        )
        ctk.CTkEntry(
            paths, textvariable=self._tpl_var, font=FONT_BODY, height=34, border_color=COLORS["border"]
        ).pack(fill="x", padx=14, pady=(0, 12))

        # --- Audio & behavior section ---
        audio = self._section(container, "Áudio e comportamento")

        row_top = ctk.CTkFrame(audio, fg_color="transparent")
        row_top.pack(fill="x", padx=14, pady=(4, 10))
        row_top.grid_columnconfigure((0, 1), weight=1)

        q_col = ctk.CTkFrame(row_top, fg_color="transparent")
        q_col.grid(row=0, column=0, sticky="ew", padx=(0, 8))
        ctk.CTkLabel(q_col, text="Qualidade padrão", font=FONT_META, text_color=COLORS["text_muted"]).pack(
            anchor="w", pady=(0, 4)
        )
        self._quality_var = ctk.StringVar(
            value=QUALITY_LABELS.get(self._config.default_quality, QUALITY_LABELS["medium"])
        )
        ctk.CTkOptionMenu(
            q_col,
            variable=self._quality_var,
            values=list(QUALITY_LABELS.values()),
            font=FONT_BODY,
            fg_color=COLORS["surface_alt"],
            button_color=COLORS["neutral_btn"],
            button_hover_color=COLORS["neutral_btn_hover"],
            text_color=COLORS["text"],
            height=34,
        ).pack(fill="x")

        t_col = ctk.CTkFrame(row_top, fg_color="transparent")
        t_col.grid(row=0, column=1, sticky="ew", padx=(8, 0))
        ctk.CTkLabel(t_col, text="Tema da janela", font=FONT_META, text_color=COLORS["text_muted"]).pack(
            anchor="w", pady=(0, 4)
        )
        self._theme_var = ctk.StringVar(value=self._theme_labels.get(self._config.theme, "Sistema"))
        ctk.CTkOptionMenu(
            t_col,
            variable=self._theme_var,
            values=list(self._theme_labels.values()),
            font=FONT_BODY,
            fg_color=COLORS["surface_alt"],
            button_color=COLORS["neutral_btn"],
            button_hover_color=COLORS["neutral_btn_hover"],
            text_color=COLORS["text"],
            height=34,
        ).pack(fill="x")

        self._meta_var = ctk.BooleanVar(value=self._config.embed_metadata)
        self._thumb_var = ctk.BooleanVar(value=self._config.embed_thumbnail)
        self._autopaste_var = ctk.BooleanVar(value=self._config.auto_paste_clipboard)
        self._toast_var = ctk.BooleanVar(value=self._config.toast_notifications)
        self._pl_folder_var = ctk.BooleanVar(value=self._config.playlist_subfolder)
        self._pl_number_var = ctk.BooleanVar(value=self._config.playlist_numbering)

        for label, var in (
            ("Gravar metadados ID3 (título e artista)", self._meta_var),
            ("Incorporar capa do vídeo no MP3 (um pouco mais lento)", self._thumb_var),
            ("Detectar link do YouTube na área de transferência ao abrir", self._autopaste_var),
            ("Mostrar notificação do Windows ao concluir", self._toast_var),
            ("Playlist: criar subpasta com o nome da playlist", self._pl_folder_var),
            ("Playlist: numerar arquivos pela ordem (01 - , 02 - ...)", self._pl_number_var),
        ):
            ctk.CTkSwitch(
                audio,
                text=label,
                variable=var,
                font=FONT_BODY,
                text_color=COLORS["text"],
                progress_color=COLORS["accent"],
            ).pack(anchor="w", padx=14, pady=5)

        ctk.CTkFrame(audio, height=8, fg_color="transparent").pack()

        # --- Performance section ---
        perf = self._section(container, "Desempenho e fila")
        grid = ctk.CTkFrame(perf, fg_color="transparent")
        grid.pack(fill="x", padx=14, pady=(4, 14))
        grid.grid_columnconfigure((0, 1, 2), weight=1)

        self._frag_var = ctk.StringVar(value=str(self._config.concurrent_fragments))
        self._dl_var = ctk.StringVar(value=str(self._config.max_parallel_downloads))
        self._conv_var = ctk.StringVar(value=str(self._config.max_parallel_conversions))

        self._mini_select(grid, 0, "Fragmentos paralelos", self._frag_var, ["1", "2", "4", "8", "12", "16"])
        self._mini_select(grid, 1, "Downloads simultâneos", self._dl_var, ["1", "2", "3", "4"])
        self._mini_select(grid, 2, "Conversões simultâneas", self._conv_var, ["1", "2", "3", "4"])

        # --- Diagnostics section ---
        diag = self._section(container, "Diagnóstico de dependências")
        self._diag_label = ctk.CTkLabel(
            diag,
            text="\n".join(self._deps.summary_lines()),
            font=FONT_META,
            text_color=COLORS["text_muted"],
            justify="left",
            anchor="w",
        )
        self._diag_label.pack(fill="x", padx=14, pady=(4, 10))

        diag_actions = ctk.CTkFrame(diag, fg_color="transparent")
        diag_actions.pack(fill="x", padx=14, pady=(0, 14))

        self._recheck_btn = ctk.CTkButton(
            diag_actions,
            text="Verificar novamente",
            command=self._recheck_deps,
            font=FONT_META_BOLD,
            fg_color=COLORS["neutral_btn"],
            hover_color=COLORS["neutral_btn_hover"],
            text_color=COLORS["text"],
            height=32,
        )
        self._recheck_btn.pack(side="left", padx=(0, 8))

        self._update_btn = ctk.CTkButton(
            diag_actions,
            text="Atualizar yt-dlp",
            command=self._run_upgrade,
            font=FONT_META_BOLD,
            fg_color=COLORS["neutral_btn"],
            hover_color=COLORS["neutral_btn_hover"],
            text_color=COLORS["text"],
            height=32,
        )
        self._update_btn.pack(side="left")

        self._upgrade_status = ctk.CTkLabel(
            diag_actions, text="", font=FONT_META, text_color=COLORS["text_muted"]
        )
        self._upgrade_status.pack(side="left", padx=(10, 0))

        # --- Footer ---
        footer = ctk.CTkFrame(self, fg_color="transparent")
        footer.pack(fill="x", padx=22, pady=(4, 18))

        ctk.CTkButton(
            footer,
            text="Cancelar",
            command=self.destroy,
            font=FONT_BODY,
            fg_color=COLORS["neutral_btn"],
            hover_color=COLORS["neutral_btn_hover"],
            text_color=COLORS["text"],
            width=110,
            height=36,
        ).pack(side="right", padx=(8, 0))

        ctk.CTkButton(
            footer,
            text="Salvar configurações",
            command=self._save,
            font=FONT_BODY_BOLD,
            fg_color=COLORS["accent"],
            hover_color=COLORS["accent_hover"],
            text_color="#FFFFFF",
            width=170,
            height=36,
        ).pack(side="right")

    def _section(self, parent: ctk.CTkBaseClass, title: str) -> ctk.CTkFrame:
        card = ctk.CTkFrame(
            parent,
            fg_color=COLORS["surface"],
            border_width=1,
            border_color=COLORS["border"],
            corner_radius=10,
        )
        card.pack(fill="x", pady=(0, 12))
        ctk.CTkLabel(card, text=title, font=FONT_BODY_BOLD, text_color=COLORS["text"]).pack(
            anchor="w", padx=14, pady=(12, 4)
        )
        return card

    def _path_row(
        self,
        parent: ctk.CTkBaseClass,
        label: str,
        var: ctk.StringVar,
        picker: Callable[[ctk.StringVar], None],
    ) -> None:
        ctk.CTkLabel(parent, text=label, font=FONT_META, text_color=COLORS["text_muted"]).pack(
            anchor="w", padx=14, pady=(6, 2)
        )
        row = ctk.CTkFrame(parent, fg_color="transparent")
        row.pack(fill="x", padx=14)
        ctk.CTkEntry(
            row, textvariable=var, font=FONT_BODY, height=34, border_color=COLORS["border"]
        ).pack(side="left", fill="x", expand=True, padx=(0, 8))
        ctk.CTkButton(
            row,
            text="Procurar...",
            command=lambda: picker(var),
            font=FONT_META_BOLD,
            fg_color=COLORS["neutral_btn"],
            hover_color=COLORS["neutral_btn_hover"],
            text_color=COLORS["text"],
            width=96,
            height=34,
        ).pack(side="right")

    def _mini_select(
        self,
        parent: ctk.CTkBaseClass,
        col: int,
        label: str,
        var: ctk.StringVar,
        values: list[str],
    ) -> None:
        box = ctk.CTkFrame(parent, fg_color="transparent")
        box.grid(row=0, column=col, sticky="ew", padx=(0 if col == 0 else 6, 0 if col == 2 else 6))
        ctk.CTkLabel(box, text=label, font=FONT_META, text_color=COLORS["text_muted"]).pack(
            anchor="w", pady=(0, 4)
        )
        ctk.CTkOptionMenu(
            box,
            variable=var,
            values=values,
            font=FONT_BODY,
            fg_color=COLORS["surface_alt"],
            button_color=COLORS["neutral_btn"],
            button_hover_color=COLORS["neutral_btn_hover"],
            text_color=COLORS["text"],
            height=34,
        ).pack(fill="x")

    def _pick_dir(self, var: ctk.StringVar) -> None:
        chosen = filedialog.askdirectory(initialdir=var.get() or None, parent=self)
        if chosen:
            var.set(chosen)

    def _pick_ffmpeg(self, var: ctk.StringVar) -> None:
        chosen = filedialog.askopenfilename(
            title="Selecionar ffmpeg.exe",
            filetypes=[("Executável FFmpeg", "ffmpeg.exe"), ("Executáveis", "*.exe")],
            parent=self,
        )
        if chosen:
            var.set(chosen)

    def _recheck_deps(self) -> None:
        temp_cfg = self._build_config_from_form()
        self._deps = check_dependencies(temp_cfg)
        self._diag_label.configure(text="\n".join(self._deps.summary_lines()))
        self._upgrade_status.configure(text="Verificado")

    def _run_upgrade(self) -> None:
        if self._updating:
            return
        self._updating = True
        self._update_btn.configure(state="disabled", text="Atualizando...")
        self._upgrade_status.configure(text="Executando pip install --upgrade yt-dlp...")

        def worker() -> None:
            ok, info = upgrade_yt_dlp()
            new_deps = check_dependencies(self._build_config_from_form())
            self.after(0, lambda: self._on_upgrade_done(ok, info, new_deps))

        threading.Thread(target=worker, daemon=True).start()

    def _on_upgrade_done(self, ok: bool, info: str, new_deps: DependencyStatus) -> None:
        self._updating = False
        self._deps = new_deps
        self._diag_label.configure(text="\n".join(new_deps.summary_lines()))
        self._update_btn.configure(state="normal", text="Atualizar yt-dlp")
        if ok:
            self._upgrade_status.configure(text=f"Atualizado ({info})")
        else:
            self._upgrade_status.configure(text="Falha ao atualizar")
            messagebox.showwarning("Atualização do yt-dlp", info, parent=self)

    def _build_config_from_form(self) -> AppConfig:
        return AppConfig(
            output_dir=self._out_var.get().strip(),
            temp_dir=self._temp_var.get().strip(),
            ffmpeg_path=self._ffmpeg_var.get().strip(),
            node_path=self._config.node_path,
            default_quality=self._quality_key_by_label.get(self._quality_var.get(), "medium"),
            embed_thumbnail=bool(self._thumb_var.get()),
            embed_metadata=bool(self._meta_var.get()),
            filename_template=self._tpl_var.get().strip(),
            concurrent_fragments=int(self._frag_var.get()),
            max_parallel_downloads=int(self._dl_var.get()),
            max_parallel_conversions=int(self._conv_var.get()),
            http_chunk_mb=self._config.http_chunk_mb,
            auto_paste_clipboard=bool(self._autopaste_var.get()),
            toast_notifications=bool(self._toast_var.get()),
            playlist_subfolder=bool(self._pl_folder_var.get()),
            playlist_numbering=bool(self._pl_number_var.get()),
            theme=self._theme_key_by_label.get(self._theme_var.get(), "system"),
        ).normalized()

    def _save(self) -> None:
        new_cfg = self._build_config_from_form()
        new_deps = check_dependencies(new_cfg)
        self._on_save(new_cfg, new_deps)
        self.destroy()
