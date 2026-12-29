"""Check the progress lines and their estimate against a fixed clock.

usage: uv run python -I -m unittest discover -s tests
"""

import io
import time
import unittest
from unittest import mock

from gstudio.progress import Progress, duration


class ProgressTest(unittest.TestCase):
    def test_duration(self):
        self.assertEqual(duration(4.4), "0:04")
        self.assertEqual(duration(286), "4:46")
        self.assertEqual(duration(3725), "1:02:05")

    def test_the_estimate_averages_this_run_over_the_frames_left_to_render(self):
        out = io.StringIO()
        with mock.patch("time.monotonic", side_effect=[0.0, 2.0, 6.0]):
            progress = Progress(frames=10, stale=4, jobs=1, out=out)
            progress.report(7, 2.0)
            progress.report(8, 4.0)
        lines = out.getvalue().splitlines()
        self.assertEqual(lines[0], "frame 7  7/10 done  2.0 s  elapsed 0:02  left 0:06")
        self.assertEqual(lines[1], "frame 8  8/10 done  4.0 s  elapsed 0:06  left 0:06")

    def test_the_estimate_gives_the_local_time_the_last_frame_should_finish(self):
        out = io.StringIO()
        now = time.mktime((2026, 12, 25, 14, 30, 0, 0, 0, -1))
        with mock.patch("time.time", return_value=now):
            Progress(frames=10, stale=4, jobs=1, out=out).report(7, 1200.0)
        self.assertTrue(out.getvalue().endswith("left 1:00:00  ETA Fri 15:30\n"))

    def test_the_finishing_time_shows_only_while_the_time_left_reads_a_minute_or_more(self):
        now = time.mktime((2026, 12, 25, 14, 30, 40, 0, 0, -1))
        for seconds, end in ((59.4, "left 0:59\n"), (59.6, "left 1:00  ETA Fri 14:31\n")):
            with self.subTest(seconds=seconds), mock.patch("time.time", return_value=now):
                out = io.StringIO()
                Progress(frames=2, stale=2, jobs=1, out=out).report(1, seconds)
                self.assertTrue(out.getvalue().endswith(end), out.getvalue())

    def test_the_estimate_shares_the_frames_left_among_the_jobs(self):
        out = io.StringIO()
        progress = Progress(frames=10, stale=10, jobs=2, out=out)
        progress.report(1, 4.0)
        self.assertIn("left 0:18", out.getvalue())

    def test_the_last_frame_is_not_shared_among_idle_jobs(self):
        out = io.StringIO()
        Progress(frames=3, stale=2, jobs=4, out=out).report(1, 8.0)
        self.assertIn("left 0:08", out.getvalue())
