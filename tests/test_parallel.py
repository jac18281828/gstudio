"""Check how many frames render at once and what a failure leaves behind.

usage: uv run python -I -m unittest discover -s tests
"""

import shlex
import unittest

from support import ProjectCase

from gstudio.errors import GstudioError

FRAMES = 8


class ParallelTest(ProjectCase):
    def events(self, jobs):
        log = self.tools / f"events{jobs}.log"
        mark = f">> {shlex.quote(str(log))}"
        self.write_project(
            render=f"echo start {{frame}} {mark}; sleep 0.3; {self.command}; "
            f"echo end {{frame}} {mark}"
        )
        self.write_anim()
        self.render(jobs=jobs)
        return [line.split() for line in log.read_text().splitlines()]

    def test_as_many_frames_as_jobs_run_at_once_after_frame_one(self):
        for jobs in (1, 2, 4):
            with self.subTest(jobs=jobs):
                events = self.events(jobs)
                self.assertEqual(events[:2], [["start", "1"], ["end", "1"]])
                running = peak = 0
                for kind, _ in events:
                    running += 1 if kind == "start" else -1
                    peak = max(peak, running)
                self.assertEqual(peak, jobs)
                self.assertEqual(len(events), 2 * FRAMES)

    def test_a_failure_starts_no_more_frames_and_keeps_the_one_in_flight(self):
        self.write_project(render=f"[ {{frame}} != 3 ] || sleep 0.5; {self.command}")
        self.write_anim()
        self.configure_stub(fail_frames=[2])
        with self.assertRaisesRegex(GstudioError, "^frame 2:"):
            self.render(jobs=2)
        self.assertEqual(sorted(self.frame_numbers(self.calls())), [1, 2, 3])
        self.assertTrue((self.root / "build/frames/spin_f0003.cmd").is_file())
        self.assertFalse((self.root / "build/frames/spin_f0002.cmd").exists())


if __name__ == "__main__":
    unittest.main()
