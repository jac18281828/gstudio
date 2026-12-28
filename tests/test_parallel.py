"""Check how many frames render at once and what a failure or an interrupt leaves behind.

usage: uv run python -I -m unittest discover -s tests
"""

import os
import shlex
import shutil
import signal
import subprocess
import sys
import time
import unittest

from support import ProjectCase

from gstudio.errors import GstudioError

FRAMES = 8


class ParallelTest(ProjectCase):
    def logged(self, before=":"):
        log = self.tools / "events.log"
        log.unlink(missing_ok=True)
        shutil.rmtree(self.root / "renders", ignore_errors=True)
        mark = f">> {shlex.quote(str(log))}"
        self.write_project(
            render=f"echo start {{frame}} {mark}; {before}; {self.command}; "
            f"echo end {{frame}} {mark}"
        )
        self.write_anim()
        return log

    def events(self, log):
        return [line.split() for line in log.read_text().splitlines()]

    def peak(self, events):
        running = peak = 0
        for kind, _ in events:
            running += 1 if kind == "start" else -1
            peak = max(peak, running)
        return peak

    def test_as_many_frames_as_jobs_run_at_once_after_frame_one(self):
        for jobs in (1, 2, 4):
            with self.subTest(jobs=jobs):
                log = self.logged("sleep 0.3")
                self.render(jobs=jobs)
                events = self.events(log)
                self.assertEqual(events[:2], [["start", "1"], ["end", "1"]])
                self.assertEqual(self.peak(events), jobs)
                self.assertEqual(len(events), 2 * FRAMES)

    def test_the_command_line_renders_two_at_once_unless_told_otherwise(self):
        for args, jobs in ((("spin",), 2), (("-j", "4", "spin"), 4)):
            with self.subTest(args=args):
                log = self.logged("sleep 0.3")
                done = self.run_gstudio("render", *args)
                self.assertEqual(done.returncode, 0, done.stderr)
                self.assertEqual(self.peak(self.events(log)), jobs)

    def test_the_next_frame_starts_while_an_earlier_one_still_renders(self):
        log = self.tools / "events.log"
        started = f"grep -q 'start 4' {shlex.quote(str(log))}"
        hold = f"n=0; until {started} || [ $n = 100 ]; do sleep 0.05; n=$((n+1)); done"
        self.logged(f"[ {{frame}} != 2 ] || {{{{ {hold}; }}}}")
        self.render(jobs=2)
        events = self.events(log)
        self.assertLess(events.index(["start", "4"]), events.index(["end", "2"]))

    def test_a_failure_starts_no_more_frames_and_keeps_the_one_in_flight(self):
        second = "renders/spin/frames/spin_f0002.png"
        hold = f"while [ ! -e {second} ]; do sleep 0.05; done; sleep 0.5"
        self.write_project(render=f"[ {{frame}} != 3 ] || {{{{ {hold}; }}}}; {self.command}")
        self.write_anim()
        self.configure_stub(fail_frames=[2])
        with self.assertRaisesRegex(GstudioError, "^frame 2:"):
            self.render(jobs=2)
        self.assertEqual(sorted(self.frame_numbers(self.calls())), [1, 2, 3])
        self.assertTrue((self.root / "build/frames/spin_f0003.cmd").is_file())
        self.assertFalse((self.root / "build/frames/spin_f0002.cmd").exists())

    def test_a_newly_rendered_frame_of_another_size_stops_the_run(self):
        config = shlex.quote(str(self.tools / "stub.json"))
        resize = f"sed 's/\\[8, 8\\]/[8, 6]/' {config} > {config}.new && mv {config}.new {config}"
        self.write_project(render=f"[ {{frame}} != 3 ] || {{{{ {resize}; }}}}; {self.command}")
        self.write_anim()
        self.configure_stub(size=(8, 8))
        with self.assertRaisesRegex(GstudioError, r"spin_f0003\.png: size differs"):
            self.render()
        self.assertEqual(self.frame_numbers(self.calls()), [1, 2, 3])

    def test_an_interrupted_frame_is_not_recorded_even_if_its_command_exits_0(self):
        ready = shlex.quote(str(self.tools / "ready"))
        nap = "n=0; while [ $n -lt 300 ]; do sleep 0.1; n=$((n+1)); done"
        hang = f"trap 'exit 0' INT; touch {ready}{{frame}}; {nap}"
        self.write_project(render=f"{self.command}; [ {{frame}} = 1 ] || {{{{ {hang}; }}}}")
        self.write_anim()
        process = subprocess.Popen(
            [sys.executable, "-I", "-c", "import gstudio; gstudio.main()", "render", "spin"],
            cwd=self.root,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
            preexec_fn=lambda: signal.signal(signal.SIGINT, signal.SIG_DFL),
        )
        self.addCleanup(process.wait)
        self.addCleanup(process.kill)
        deadline = time.monotonic() + 20
        while not all((self.tools / f"ready{number}").exists() for number in (2, 3)):
            self.assertLess(time.monotonic(), deadline, "frames 2 and 3 never started")
            time.sleep(0.05)
        os.killpg(process.pid, signal.SIGINT)
        self.assertNotEqual(process.wait(timeout=20), 0)
        records = sorted(path.name for path in (self.root / "build/frames").glob("*.cmd"))
        self.assertEqual(records, ["spin_f0001.cmd"])

    def test_an_interrupted_render_shows_nothing_its_commands_printed(self):
        ready = shlex.quote(str(self.tools / "ready"))
        hang = f"echo chat; touch {ready}{{frame}}; exec sleep 30"
        self.write_project(render=f"{self.command}; [ {{frame}} = 1 ] || {{{{ {hang}; }}}}")
        self.write_anim()
        process = subprocess.Popen(
            [sys.executable, "-I", "-c", "import gstudio; gstudio.main()", "render", "spin"],
            cwd=self.root,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            start_new_session=True,
            preexec_fn=lambda: signal.signal(signal.SIGINT, signal.SIG_DFL),
        )
        self.addCleanup(process.stdout.close)
        self.addCleanup(process.wait)
        self.addCleanup(process.kill)
        deadline = time.monotonic() + 20
        while not all((self.tools / f"ready{number}").exists() for number in (2, 3)):
            self.assertLess(time.monotonic(), deadline, "frames 2 and 3 never started")
            time.sleep(0.05)
        os.killpg(process.pid, signal.SIGINT)
        output, _ = process.communicate(timeout=20)
        self.assertIn("KeyboardInterrupt", output)
        self.assertNotIn("chat\n", output)


if __name__ == "__main__":
    unittest.main()
