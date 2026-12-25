"""Check the progress lines and their estimate against a fixed clock.

usage: uv run python -I -m unittest discover -s tests
"""

import io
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
            progress = Progress(frames=10, stale=4, out=out)
            progress.report(7, 2.0)
            progress.report(8, 4.0)
        lines = out.getvalue().splitlines()
        self.assertTrue(lines[0].startswith("frame 7/10  2.0 s  elapsed 0:02  left 0:06  ETA "))
        self.assertTrue(lines[1].startswith("frame 8/10  4.0 s  elapsed 0:06  left 0:06  ETA "))
