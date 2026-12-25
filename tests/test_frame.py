"""Check rendering a single frame and summarizing an animation.

usage: uv run python -I -m unittest discover -s tests
"""

import unittest

from support import ProjectCase

FRAMES = 8


class SingleFrameTest(ProjectCase):
    def test_renders_only_that_frame_and_no_movie(self):
        self.write_anim()
        done = self.run_gstudio("render", "--frame", "3", "spin")
        self.assertEqual((done.returncode, done.stderr), (0, ""))
        self.assertRegex(done.stdout, r"^renders/spin/frames/spin_f0003\.png \(\d+\.\d s\)\n$")
        self.assertEqual(self.frame_numbers(self.calls()), [3])
        self.assertEqual(list((self.root / "renders/spin").glob("*.mp4")), [])

    def test_the_frame_is_skipped_once_rendered_here_or_by_a_full_render(self):
        self.write_anim()
        self.run_gstudio("render", "spin", "--frame", "3")
        again = self.run_gstudio("render", "spin", "--frame", "3")
        self.assertIn("(up to date)", again.stdout)
        _, output = self.render()
        self.assertIn("7 to render, 1 up to date", output)

    def test_a_frame_past_the_end_renders_nothing(self):
        self.write_anim()
        done = self.run_gstudio("render", "spin", "--frame", "9")
        self.assertEqual(done.returncode, 1)
        self.assertEqual(done.stderr, "gstudio: spin has frames 1 to 8, not 9\n")
        self.assertEqual(self.calls(), [])


class SummaryTest(ProjectCase):
    def summary(self):
        done = self.run_gstudio("summary", "spin")
        self.assertEqual((done.returncode, done.stderr), (0, ""))
        return done.stdout.splitlines()

    def test_before_any_render_it_counts_frames_and_runs_and_writes_nothing(self):
        self.write_anim()
        lines = self.summary()
        self.assertEqual(lines[0], f"spin: {FRAMES} frames, 4 fps, 2 s")
        self.assertEqual(lines[1], f"render: 0 up to date, {FRAMES} to render")
        self.assertIn("no frame has been timed", lines[2])
        self.assertEqual(lines[3], "disk: 0 frames 0 B; 0 movies 0 B")
        self.assertEqual(self.calls(), [])
        self.assertFalse((self.root / "renders").exists())
        self.assertFalse((self.root / "build").exists())

    def test_it_estimates_from_recorded_times_and_measures_the_disk(self):
        self.write_anim()
        self.render()
        for frame in range(1, FRAMES + 1):
            (self.root / f"build/frames/spin_f{frame:04d}.time").write_text("10.000")
        for frame in (7, 8):
            (self.root / f"renders/spin/frames/spin_f{frame:04d}.png").unlink()
        png = (self.root / "renders/spin/frames/spin_f0001.png").stat().st_size
        lines = self.summary()
        self.assertEqual(lines[1], "render: 6 up to date, 2 to render")
        self.assertEqual(lines[2], "time: 10.0 s a frame, about 0:10 for the 2 left, 2 at once")
        self.assertTrue(lines[3].startswith(f"disk: 6 frames {6 * png} B, about "), lines[3])
        self.assertIn("for all 8; 1 movies ", lines[3])


if __name__ == "__main__":
    unittest.main()
