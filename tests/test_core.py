"""Unit tests for YToMp3 core logic (config, utils, deps, probe estimates)."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from app import __version__
from app.config import AppConfig, append_history, clear_history, load_config, load_history, save_config
from app.deps import check_dependencies
from app.downloader import _parse_ffmpeg_speed, _parse_out_time_us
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

    def test_ffmpeg_progress_parsers(self) -> None:
        self.assertAlmostEqual(_parse_ffmpeg_speed("42.3x"), 42.3)
        self.assertIsNone(_parse_ffmpeg_speed("N/A"))
        self.assertAlmostEqual(_parse_out_time_us("15000000"), 15.0)
        self.assertIsNone(_parse_out_time_us("N/A"))

    def test_version_timestamp_format(self) -> None:
        import re

        self.assertRegex(__version__, r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$")


class TestQueuePersistence(unittest.TestCase):
    def _mgr(self, events):
        from app.queue_manager import QueueManager

        cfg = AppConfig().normalized()
        return QueueManager(get_config=lambda: cfg, get_deps=lambda: None, on_event=lambda k, j: events.append((k, j.status)))

    def test_save_and_restore_marks_unfinished_as_interrupted(self) -> None:
        from app.config import load_queue, save_queue
        from app.queue_manager import INTERRUPTED, QueueJob

        events: list = []
        mgr = self._mgr(events)
        # Inject jobs directly (no network)
        for jid, status in (("a1", "done"), ("b2", "downloading"), ("c3", "queued"), ("d4", "error")):
            job = QueueJob(job_id=jid, url=f"https://youtu.be/{jid}", title=jid, quality="medium", status=status,
                           subfolder="Minha Playlist", file_prefix="01 - ")
            mgr._jobs[jid] = job
            mgr._order.append(jid)
        with tempfile.TemporaryDirectory() as tmp:
            qp = Path(tmp) / "queue.json"
            save_queue(mgr.to_records(), qp)
            records = load_queue(qp)
        mgr.shutdown()

        self.assertEqual([r["status"] for r in records], ["done", INTERRUPTED, INTERRUPTED, "error"])
        mgr2 = self._mgr([])
        interrupted = mgr2.restore(records)
        self.assertEqual(interrupted, 2)
        jobs = mgr2.list_jobs()
        self.assertEqual([j.job_id for j in jobs], ["a1", "b2", "c3", "d4"])
        self.assertEqual(jobs[0].percent, 100.0)
        self.assertEqual(jobs[1].subfolder, "Minha Playlist")
        self.assertEqual(jobs[1].file_prefix, "01 - ")
        mgr2.clear_finished()
        self.assertEqual([j.job_id for j in mgr2.list_jobs()], ["b2", "c3"])
        mgr2.remove("b2")
        self.assertEqual([j.job_id for j in mgr2.list_jobs()], ["c3"])
        mgr2.shutdown()

    def test_stale_run_token_is_ignored(self) -> None:
        from app.queue_manager import QueueJob

        mgr = self._mgr([])
        job = QueueJob(job_id="x", url="https://youtu.be/x", title="x", quality="medium", status="queued")
        job.run_token = 2
        mgr._run_job(job, token=1)  # stale: must return without touching the job
        self.assertEqual(job.status, "queued")
        mgr.shutdown()


class TestAudioPlayer(unittest.TestCase):
    def test_find_sibling_tool_finds_ffplay_and_ffprobe(self) -> None:
        from app.player import find_sibling_tool

        deps = check_dependencies()
        ffplay = find_sibling_tool(deps.ffmpeg_path, "ffplay")
        ffprobe = find_sibling_tool(deps.ffmpeg_path, "ffprobe")
        self.assertTrue(ffplay and Path(ffplay).is_file(), "ffplay should sit beside ffmpeg")
        self.assertTrue(ffprobe and Path(ffprobe).is_file(), "ffprobe should sit beside ffmpeg")
        self.assertEqual(find_sibling_tool("", "ffplay"), "")

    def test_switch_track_stops_previous_process(self) -> None:
        from unittest.mock import MagicMock, patch
        from app.player import AudioPlayer

        player = AudioPlayer(ffplay_path="ffplay.exe", ffprobe_path="")
        p1, p2 = MagicMock(), MagicMock()
        p1.poll.return_value = None
        p2.poll.return_value = None

        with patch("app.player.subprocess.Popen", side_effect=[p1, p2]):
            player.play(Path("track1.mp3"), title="Track 1")
            self.assertEqual(player.title, "Track 1")
            player.play(Path("track2.mp3"), title="Track 2")
            p1.terminate.assert_called_once()
            self.assertEqual(player.title, "Track 2")
            player.stop()
            p2.terminate.assert_called_once()
            self.assertFalse(player.is_loaded)


if __name__ == "__main__":
    unittest.main()
