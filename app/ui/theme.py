"""Design tokens and Windows appearance helpers for YToMp3."""

from __future__ import annotations

import ctypes
import sys

# Clean neutral surfaces (light, dark) with a single deliberate cobalt accent
COLORS = {
    "bg": ("#F5F7FA", "#101216"),
    "surface": ("#FFFFFF", "#181B21"),
    "surface_alt": ("#EEF1F6", "#20242C"),
    "border": ("#DDE2EA", "#2A2F3A"),
    "text": ("#111827", "#F3F4F6"),
    "text_muted": ("#5B6472", "#9CA3AF"),
    "accent": ("#2563EB", "#3B82F6"),
    "accent_hover": ("#1D4ED8", "#2563EB"),
    "success": ("#059669", "#10B981"),
    "warning": ("#D97706", "#F59E0B"),
    "error": ("#DC2626", "#EF4444"),
    "neutral_btn": ("#E5E9F0", "#252A34"),
    "neutral_btn_hover": ("#D7DCE6", "#303744"),
}

FONT_FAMILY = "Segoe UI" if sys.platform == "win32" else "Helvetica"

FONT_BRAND = (FONT_FAMILY, 22, "bold")
FONT_HEADING = (FONT_FAMILY, 15, "bold")
FONT_BODY = (FONT_FAMILY, 13)
FONT_BODY_BOLD = (FONT_FAMILY, 13, "bold")
FONT_META = (FONT_FAMILY, 12)
FONT_META_BOLD = (FONT_FAMILY, 12, "bold")


def enable_windows_polish(app_id: str = "YToMp3.Desktop.1") -> None:
    """Enable crisp DPI scaling and proper taskbar identity on Windows."""
    if sys.platform != "win32":
        return
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(app_id)
    except Exception:
        pass
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass
