"""Unit tests for YToMp3 core logic (config, utils, deps, probe estimates)."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from app.config import AppConfig, append_history, clear_history, load_config, load_history, save_config
from app.deps import check_dependencies
from app.probe import _compute_estimates, _friendly_error
from app.utils import (
    format_bytes,
    format_duration,
    format_speed,
    has_playlist_param,
    is_playlist_only_url,
    is_youtube_url,
    sanitize_filename,
    unique_destination_path,
)


class TestUtils(unittest.TestCase):
    def test_youtube_url_validation(self) -> None:
        self.assertTrue(is_youtube_url("https://www.youtube.com/watch?v=idRGElE6dnI"))
        self.assertTrue(is_youtube_url("https://youtu.be/idRGElE6dnI"))
        self.assertTrue(is_youtube_url("https://www.youtube.com/shorts/abc123"))
        self.assertTrue(is_youtube_url("https://www.youtube.com/playlist?list=PL12345"))
        self.assertTrue(is_youtube_url("https://music.youtube.com/watch?v=idRGElE6dnI"))
        self.assertFalse(is_youtube_url("https://example.com/watch?v=123"))
        self.assertFalse(is_youtube_url("not a url"))
        self.assertFalse(is_youtube_url(""))

    def test_playlist_detection(self) -> None:
        mixed = "https://www.youtube.com/watch?v=idRGElE6dnI&list=RDidRGElE6dnI&start_radio=1"
        pure = "https://www.youtube.com/playlist?list=PL12345"
        single = "https://www.youtube.com/watch?v=idRGElE6dnI"
        self.assertTrue(has_playlist_param(mixed))
        self.assertFalse(is_playlist_only_url(mixed))
        self.assertTrue(is_playlist_only_url(pure))
        self.assertFalse(has_playlist_param(single))

    def test_sanitize_filename_windows(self) -> None:
        self.assertEqual(sanitize_filename('A/B\\C:D*E?F"G<H>I|J'), "A B C D E F G H I J")
        self.assertEqual(sanitize_filename("CON"), "_CON")
        self.assertEqual(sanitize_filename("   ...  "), "audio")
        self.assertLessEqual(len(sanitize_filename("a" * 300, max_len=120)), 120)

    def test_formatting(self) -> None:
        self.assertEqual(format_duration(65), "1:05")
        self.assertEqual(format_duration(4074), "1:07:54")
        self.assertEqual(format_duration(None), "--:--")
        self.assertEqual(format_bytes(1024 * 1024 * 5), "5.0 MB")
        self.assertEqual(format_speed(2 * 1024 * 1024), "2.0 MB/s")
        self.assertEqual(format_speed(512 * 1024), "512 KB/s")

    def test_unique_destination_path(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            p1 = base / "song.mp3"
            p1.write_bytes(b"1")
            p2 = unique_destination_path(base, "song.mp3")
            self.assertEqual(p2.name, "song (1).mp3")


class TestConfigAndHistory(unittest.TestCase):
    def test_atomic_config_roundtrip_and_clamp(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "config.json"
            cfg = AppConfig(
                output_dir=str(Path(tmp) / "out"),
                default_quality="invalid_value",
                concurrent_fragments=99,
                max_parallel_downloads=0,
                theme="neon",
            )
            save_config(cfg, cfg_path)
            loaded = load_config(cfg_path)
            self.assertEqual(loaded.default_quality, "medium")
            self.assertEqual(loaded.concurrent_fragments, 16)
            self.assertEqual(loaded.max_parallel_downloads, 1)
            self.assertEqual(loaded.theme, "system")

    def test_history_append_and_clear(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            h_path = Path(tmp) / "history.json"
            append_history({"title": "First"}, h_path)
            append_history({"title": "Second"}, h_path)
            items = load_history(h_path)
            self.assertEqual([i["title"] for i in items], ["Second", "First"])
            clear_history(h_path)
            self.assertEqual(load_history(h_path), [])


class TestProbeAndDeps(unittest.TestCase):
    def test_estimates(self) -> None:
        est = _compute_estimates(60, 900_000)
        self.assertIn("medium", est)
        self.assertGreater(est["best"], est["medium"])
        self.assertGreater(est["medium"], est["low"])
        self.assertEqual(est["original"], 900_000)

    def test_friendly_errors(self) -> None:
        self.assertIn("privado", _friendly_error(RuntimeError("ERROR: Private video")).lower())
        self.assertIn("idade", _friendly_error(RuntimeError("Sign in to confirm your age")).lower())
        self.assertIn("rede", _friendly_error(RuntimeError("urlopen error timed out")).lower())

    def test_dependency_detection_finds_environment_tools(self) -> None:
        status = check_dependencies()
        self.assertTrue(status.yt_dlp_ok, "yt-dlp should be detected")
        self.assertTrue(status.ffmpeg_ok, "ffmpeg should be auto-detected from WinGet")
        self.assertTrue(status.node_ok, "node should be auto-detected from fnm/PATH")


if __name__ == "__main__":
    unittest.main()
