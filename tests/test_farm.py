"""Check that a render shares its frames with a worker and survives a bad one.

usage: uv run python -I -m unittest discover -s tests
"""

import os
import shlex
import signal
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from support import ProjectCase

from gstudio.bundle import manifest, update
from gstudio.errors import GstudioError

FRAMES = 8
KEY = "0123456789abcdef01234567"
MAIN = "import sys, gstudio; sys.exit(gstudio.main())"


class FarmTest(ProjectCase):
    def setUp(self):
        super().setUp()
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            self.port = probe.getsockname()[1]
        self.here = self.home("here")
        self.there = self.home("there")
        self.log = shlex.quote(str(self.tools / "where.log"))

    def home(self, name, key=KEY):
        path = Path(self.tmp.name) / name
        (path / ".config/gstudio").mkdir(parents=True)
        (path / ".config/gstudio/farm.key").write_text(key + "\n")
        return path

    def start(self, home, *args):
        process = subprocess.Popen(
            [sys.executable, "-I", "-c", MAIN, *args],
            cwd=self.root,
            env={**os.environ, "HOME": str(home), "GSTUDIO_FARM_PORT": str(self.port)},
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            start_new_session=True,
            preexec_fn=lambda: signal.signal(signal.SIGINT, signal.SIG_DFL),
        )
        self.addCleanup(process.stdout.close)
        self.addCleanup(process.wait)
        self.addCleanup(process.kill)
        return process

    def wait_for(self, text, times=1):
        log = self.tools / "where.log"
        deadline = time.monotonic() + 30
        while not log.exists() or log.read_text().count(text) < times:
            self.assertLess(time.monotonic(), deadline, f"never saw {text}")
            time.sleep(0.05)

    def project(self, there="true", here="sleep 0.4"):
        cache = shlex.quote(str(self.there))
        self.write_project(
            render=f"case $PWD in *there*) echo there {{frame}} >> {self.log}; {there};; "
            f"*) echo here {{frame}} >> {self.log}; {here};; esac; : {cache}; {self.command}"
        )
        self.write_anim()

    def finish(self, process):
        output, _ = process.communicate(timeout=60)
        return process.returncode, output

    def where(self):
        lines = (self.tools / "where.log").read_text().splitlines()
        return [(place, int(frame)) for place, frame in map(str.split, lines)]

    def test_a_worker_renders_frames_and_the_next_run_skips_them(self):
        hold = f"until grep -q there {self.log}; do sleep 0.05; done"
        self.project(here=f"[ {{frame}} = 1 ] || {{{{ {hold}; }}}}")
        self.start(self.there, "worker", "-j", "2", "localhost")
        code, output = self.finish(self.start(self.here, "render", "-j", "1", "--farm", "spin"))
        self.assertEqual(code, 0, output)
        self.assertIn("8 frames, 8 rendered, 0 skipped", output)
        where = self.where()
        self.assertEqual(sorted(frame for _, frame in where), list(range(1, FRAMES + 1)))
        self.assertIn("there", [place for place, _ in where])
        self.assertTrue((self.root / "renders/spin/spin_v001.mp4").is_file())
        code, output = self.finish(self.start(self.here, "render", "spin"))
        self.assertIn("8 frames, 0 rendered, 8 skipped", output)

    def test_a_render_without_workers_finishes_here(self):
        self.project(here="true")
        code, output = self.finish(self.start(self.here, "render", "--farm", "spin"))
        self.assertEqual(code, 0, output)
        self.assertEqual({place for place, _ in self.where()}, {"here"})

    def test_a_failing_worker_stops_and_its_frame_renders_here(self):
        hold = f"until grep -q there {self.log}; do sleep 0.05; done"
        self.project(there="exit 9", here=f"[ {{frame}} = 1 ] || {{{{ {hold}; }}}}")
        worker = self.start(self.there, "worker", "-j", "1", "localhost")
        code, output = self.finish(self.start(self.here, "render", "-j", "1", "--farm", "spin"))
        self.assertEqual(code, 0, output)
        here = sorted(frame for place, frame in self.where() if place == "here")
        self.assertEqual(here, list(range(1, FRAMES + 1)))
        code, output = self.finish(worker)
        self.assertEqual(code, 1)
        self.assertIn("the render command exited 9", output)

    def test_a_killed_workers_frame_renders_here(self):
        hold = f"until grep -q there {self.log}; do sleep 0.05; done"
        self.project(there="sleep 60", here=f"[ {{frame}} = 1 ] || {{{{ {hold}; }}}}")
        worker = self.start(self.there, "worker", "-j", "1", "localhost")
        render = self.start(self.here, "render", "-j", "1", "--farm", "spin")
        self.wait_for("there")
        worker.kill()
        code, output = self.finish(render)
        self.assertEqual(code, 0, output)
        here = sorted(frame for place, frame in self.where() if place == "here")
        self.assertEqual(here, list(range(1, FRAMES + 1)))

    def test_a_failure_here_ends_the_run(self):
        self.project(here="[ {frame} != 3 ] || exit 4")
        code, output = self.finish(self.start(self.here, "render", "-j", "1", "--farm", "spin"))
        self.assertEqual(code, 1)
        self.assertIn("gstudio: frame 3: the render command exited 4", output)

    def test_a_worker_with_another_key_is_refused(self):
        self.project(here="sleep 0.4")
        worker = self.start(self.home("there2", "f" * 24), "worker", "localhost")
        code, output = self.finish(self.start(self.here, "render", "-j", "1", "--farm", "spin"))
        self.assertEqual(code, 0, output)
        self.assertEqual({place for place, _ in self.where()}, {"here"})
        self.assertIn("refused a worker with the wrong key", output)
        code, output = self.finish(worker)
        self.assertEqual(code, 1)
        self.assertIn("another key", output)


class BundleTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.source, self.copy = Path(tmp.name) / "source", Path(tmp.name) / "copy"
        for name in ("a.rib", "build/tex/b.tex", "build/frames/c.rib", "renders/d.png", ".env"):
            path = self.source / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(name)

    def fetch(self, name):
        return (self.source / name).read_bytes()

    def test_update_copies_what_changed_and_removes_what_went(self):
        files = manifest(self.source)
        self.assertEqual(list(files), ["a.rib", "build/tex/b.tex"])
        self.assertEqual(update(self.copy, files, self.fetch)[0], 2)
        self.assertEqual(update(self.copy, files, self.fetch)[0], 0)
        (self.source / "a.rib").unlink()
        (self.source / "build/tex/b.tex").write_text("new")
        self.assertEqual(update(self.copy, manifest(self.source), self.fetch)[0], 1)
        self.assertFalse((self.copy / "a.rib").exists())
        self.assertEqual((self.copy / "build/tex/b.tex").read_text(), "new")

    def test_a_path_outside_the_project_is_refused(self):
        for name in ("../x", "/x", "a/../../x"):
            with self.subTest(name=name), self.assertRaises(GstudioError):
                update(self.copy, {name: {}}, self.fetch)
            self.assertFalse(self.copy.exists())


if __name__ == "__main__":
    unittest.main()
