"""Entry point for the YToMp3 desktop application."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.logger import get_logger
from app.ui.theme import enable_windows_polish


def main() -> int:
    enable_windows_polish()
    log = get_logger("main")
    try:
        from app.ui.main_window import MainWindow

        app = MainWindow()
        app.mainloop()
        return 0
    except Exception:
        log.exception("Fatal error in YToMp3")
        try:
            import tkinter as tk
            from tkinter import messagebox

            r = tk.Tk()
            r.withdraw()
            messagebox.showerror(
                "YToMp3 — Erro inesperado",
                "Ocorreu um erro ao iniciar o aplicativo.\n"
                "Verifique o arquivo logs\\ytomp3.log para detalhes.",
            )
            r.destroy()
        except Exception:
            pass
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
