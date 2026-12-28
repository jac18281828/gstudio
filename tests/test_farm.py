"""Check that a render shares its frames with a worker and survives a bad one.

usage: uv run python -I -m unittest discover -s tests
"""

import io
import os
import shlex
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from support import ProjectCase

from gstudio import farm_clean, wire
from gstudio.bundle import manifest, update
from gstudio.errors import GstudioError
from gstudio.farm import Farm
from gstudio.render import render
from gstudio.wire import WORKER, open_channel
from gstudio.worker import alone, cache_directory

FRAMES = 8
KEY = "0123456789abcdef01234567"
MAIN = "import sys, gstudio; sys.exit(gstudio.main())"


class FarmCase(ProjectCase):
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

    def start(self, home, *args, typed=None, ignore=None, first=""):
        def prepare():
            signal.signal(signal.SIGINT, signal.SIG_DFL)
            if ignore:
                signal.signal(ignore, signal.SIG_IGN)

        process = subprocess.Popen(
            [sys.executable, "-I", "-c", first + MAIN, *args],
            cwd=self.root,
            env={**os.environ, "HOME": str(home), "GSTUDIO_FARM_PORT": str(self.port)},
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            start_new_session=True,
            preexec_fn=prepare,
        )
        process.stdin.write(typed or "")
        process.stdin.close()
        process.stdin = None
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


class FarmTest(FarmCase):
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

    def test_a_worker_shows_what_a_command_prints_only_when_it_fails_or_verbose(self):
        hold = f"until grep -q there {self.log}; do sleep 0.05; done"
        for there, args, shown in (
            ("echo chat", (), False),
            ("echo chat", ("-v",), True),
            ("echo chat; exit 9", (), True),
        ):
            with self.subTest(there=there, args=args):
                (self.tools / "where.log").unlink(missing_ok=True)
                self.run_gstudio("clean", "spin")
                self.project(there=there, here=f"[ {{frame}} = 1 ] || {{{{ {hold}; }}}}")
                worker = self.start(self.there, "worker", "-j", "1", *args, "localhost")
                render = self.start(self.here, "render", "-j", "1", "--farm", "spin")
                code, output = self.finish(render)
                self.assertEqual(code, 0, output)
                self.assertNotIn("chat", output)
                if "exit" not in there:
                    worker.send_signal(signal.SIGINT)
                _, output = self.finish(worker)
                self.assertEqual("chat\n" in output, shown, output)
                if "exit" in there:
                    self.assertRegex(output, r"chat\ngstudio: frame \d: .* exited 9\n$")

    def test_verbose_shows_the_commands_of_a_farm_render_here(self):
        self.project(here="echo chat")
        for args, times in (((), 0), (("-v",), FRAMES)):
            with self.subTest(args=args):
                self.run_gstudio("clean", "spin")
                render = self.start(self.here, "render", *args, "--farm", "spin")
                code, output = self.finish(render)
                self.assertEqual((code, output.count("chat\n")), (0, times), output)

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


class FarmFailureTest(FarmCase):
    HOLD = "until grep -q there {log}; do sleep 0.05; done"

    def held(self, there):
        hold = self.HOLD.format(log=self.log)
        self.project(there=there, here=f"[ {{frame}} = 1 ] || {{{{ {hold}; }}}}")

    def dial(self):
        deadline = time.monotonic() + 20
        while True:
            try:
                connection = socket.create_connection(("127.0.0.1", self.port))
                self.addCleanup(connection.close)
                return connection
            except OSError:
                self.assertLess(time.monotonic(), deadline)
                time.sleep(0.02)

    def render_with(self, act, sync=False):
        mark = shlex.quote(str(self.tools / "acted"))
        self.write_project(
            render=f"n=0; until [ {{frame}} = 1 ] || [ -e {mark} ]"
            f" || [ $n = 200 ]; do sleep 0.05; n=$((n+1)); done; {self.command}"
        )
        self.write_anim()
        environ = {"HOME": str(self.here), "GSTUDIO_FARM_PORT": str(self.port)}
        out = io.StringIO()

        def pretend():
            try:
                hello = {"host": "pretender", "sync": sync}
                act(open_channel(self.dial(), KEY.encode(), WORKER, hello))
            finally:
                (self.tools / "acted").touch()

        with mock.patch.object(wire, "SILENCE", 1.0):
            thread = threading.Thread(target=pretend, daemon=True)
            thread.start()
            with Farm(environ, out) as farm:
                movie = render(self.root, "spin", environ, out, 1, farm)
            thread.join(10)
        self.assertTrue(movie.is_file())
        self.assertEqual(sorted(self.frame_numbers(self.calls())), list(range(1, FRAMES + 1)))
        return out.getvalue()

    def take_a_frame(self, channel):
        channel.send({"ready": True})
        while "frame" not in channel.receive():
            pass

    def test_a_worker_frozen_half_way_through_a_png_gives_its_frame_back(self):
        def freeze(channel):
            self.take_a_frame(channel)
            channel.send({"seconds": 1.0})
            size = (1000).to_bytes(8)
            channel.write(size + channel.tag(channel.sending, channel.sent, b"size", size) + b"x")

        self.assertIn("pretender left: silent", self.render_with(freeze))

    def test_a_time_that_is_no_time_gives_the_frame_back(self):
        for seconds in ("-1", "1e999", '"2"'):
            with self.subTest(seconds=seconds):

                def lie(channel, seconds=seconds):
                    self.take_a_frame(channel)
                    channel.send_bytes(f'{{"seconds": {seconds}}}'.encode())
                    channel.send_bytes(b"png")

                self.assertIn("pretender left: sent no time", self.render_with(lie))
                self.run_gstudio("clean", "spin")
                (self.tools / "calls.log").unlink()
                (self.tools / "acted").unlink()

    def test_a_worker_hears_that_a_listed_file_is_gone(self):
        (self.root / "asset.rib").write_text("x")
        answers = []

        def ask(channel):
            files = channel.receive()["files"]
            (self.root / "asset.rib").unlink()
            channel.send({"get": "asset.rib"})
            answers.append(("asset.rib" in files, channel.receive()))

        self.render_with(ask, sync=True)
        self.assertEqual(answers, [(True, {"gone": True})])

    def test_an_unreadable_project_file_stops_the_worker_and_not_the_render(self):
        self.project(there="true", here="sleep 0.4")
        secret = self.root / "secret.rib"
        secret.write_text("x")
        secret.chmod(0)
        worker = self.start(self.there, "worker", "-j", "1", "localhost")
        code, output = self.finish(self.start(self.here, "render", "-j", "1", "--farm", "spin"))
        self.assertEqual(code, 0, output)
        code, output = self.finish(worker)
        self.assertEqual(code, 1)
        self.assertRegex(output, "cannot read .*secret.rib: Permission denied")

    def test_a_worker_that_cannot_write_its_cache_says_so_and_stops(self):
        self.project(there="true", here="sleep 0.4")
        (self.there / "Library").write_text("in the way")
        (self.there / ".cache").write_text("in the way")
        worker = self.start(self.there, "worker", "-j", "1", "localhost")
        code, output = self.finish(self.start(self.here, "render", "-j", "1", "--farm", "spin"))
        self.assertEqual(code, 0, output)
        code, output = self.finish(worker)
        self.assertEqual(code, 1)
        self.assertRegex(output, "gstudio: .*(Not a directory|File exists)")

    def test_a_worker_told_to_ignore_a_hangup_keeps_waiting(self):
        worker = self.start(self.there, "worker", "localhost", ignore=signal.SIGHUP)
        self.assertIn("waiting for a render", worker.stdout.readline())
        worker.send_signal(signal.SIGHUP)
        time.sleep(0.5)
        self.assertIsNone(worker.poll())
        worker.send_signal(signal.SIGTERM)
        self.assertEqual(self.finish(worker)[0], 0)

    def test_a_flood_of_silent_clients_ends_no_render(self):
        self.project(here="true")
        limit = "import resource; resource.setrlimit(resource.RLIMIT_NOFILE, (80, 80)); "
        hold = f"[ {{frame}} = 1 ] && until [ -e {shlex.quote(str(self.tools / 'flooded'))} ]"
        self.write_project(render=f"{hold}; do sleep 0.05; done; {self.command}")
        process = self.start(self.here, "render", "-j", "1", "--farm", "spin", first=limit)
        clients = [self.dial() for _ in range(120)]
        (self.tools / "flooded").touch()
        code, output = self.finish(process)
        self.assertEqual((code, len(clients)), (0, 120), output)

    def test_a_client_that_says_nothing_keeps_no_worker_out(self):
        self.held(there="true")
        process = self.start(self.here, "render", "-j", "1", "--farm", "spin")
        self.dial()
        started = time.monotonic()
        self.start(self.there, "worker", "-j", "1", "localhost")
        code, output = self.finish(process)
        self.assertEqual(code, 0, output)
        self.assertIn("there", [place for place, _ in self.where()])
        self.assertLess(time.monotonic() - started, wire.SILENCE - 5)

    def test_stopping_a_worker_stops_its_command(self):
        for number in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT):
            with self.subTest(signal=number.name):
                (self.tools / "where.log").unlink(missing_ok=True)
                pid = self.tools / f"pid{number}"
                self.held(there=f"echo $$ > {shlex.quote(str(pid))}; sleep 60")
                worker = self.start(self.there, "worker", "-j", "1", "localhost")
                process = self.start(self.here, "render", "-j", "1", "--farm", "spin")
                self.wait_for("there")
                deadline = time.monotonic() + 10
                while not (pid.exists() and pid.read_text().strip()):
                    self.assertLess(time.monotonic(), deadline)
                    time.sleep(0.02)
                worker.send_signal(number)
                code, output = self.finish(worker)
                self.assertEqual(code, 0, output)
                with self.assertRaises(ProcessLookupError):
                    os.kill(int(pid.read_text()), 0)
                self.assertEqual(self.finish(process)[0], 0)
                self.run_gstudio("clean", "spin")

    def test_a_second_worker_process_leaves_the_first_alone(self):
        self.held(there="sleep 3")
        first = self.start(self.there, "worker", "-j", "1", "localhost")
        process = self.start(self.here, "render", "-j", "1", "--farm", "spin")
        self.wait_for("there")
        code, output = self.finish(self.start(self.there, "worker", "-j", "1", "localhost"))
        self.assertEqual(code, 1)
        self.assertIn("is in use by another gstudio here", output)
        self.assertEqual(self.finish(process)[0], 0)
        self.assertIsNone(first.poll())

    def test_a_typed_key_is_kept_only_once_it_works(self):
        self.held(there="true")
        new = Path(self.tmp.name) / "newthere"
        new.mkdir()
        saved = new / ".config/gstudio/farm.key"
        code, output = self.finish(self.start(new, "worker", "localhost", typed="short\n"))
        self.assertEqual((code, saved.exists()), (1, False))
        code, output = self.finish(self.start(new, "worker", "localhost"))
        self.assertIn("no key: put it in", output)
        process = self.start(self.here, "render", "-j", "1", "--farm", "spin")
        code, output = self.finish(self.start(new, "worker", "localhost", typed="f" * 24 + "\n"))
        self.assertIn("has another key", output)
        self.assertFalse(saved.exists())
        self.start(new, "worker", "localhost", typed=KEY + "\n")
        self.wait_for("there")
        self.assertEqual(saved.read_text(), KEY + "\n")
        self.assertEqual(saved.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.finish(process)[0], 0)


class CleanCacheTest(FarmCase):
    def setUp(self):
        super().setUp()
        self.environ = {"HOME": str(self.there)}
        self.cache = cache_directory(self.environ)

    def copy(self, name):
        path = self.cache / name
        (path / "build").mkdir(parents=True)
        (path / "build/a.tex").write_bytes(b"x" * 2_000_000)
        return path

    def clean(self):
        return self.finish(self.start(self.there, "worker", "clean"))

    def test_it_empties_the_cache_and_touches_nothing_outside_it(self):
        copies = [self.copy("robot-0123abcd"), self.copy("my.shot-89abcdef")]
        strays = [self.copy("notes"), self.cache / "file", self.cache / ".DS_Store"]
        links = [self.cache / "link-0123abcd", copies[0] / "directory", copies[0] / "file"]
        beside = self.cache.parent / "other-0123abcd"
        for path in (strays[1], strays[2], beside):
            path.write_text("x")
        links[0].symlink_to(self.root)
        links[1].symlink_to(self.root)
        links[2].symlink_to(beside)
        before = sorted(self.root.rglob("*"))
        code, output = self.clean()
        self.assertEqual(code, 0, output)
        self.assertIn(f"removed {copies[0]} (2 MB)\n", output)
        self.assertEqual([p.name for p in self.cache.iterdir() if p.suffix != ".lock"], [])
        self.assertEqual((sorted(self.root.rglob("*")), beside.read_text()), (before, "x"))
        self.assertTrue((self.there / ".config/gstudio/farm.key").is_file())
        code, output = self.clean()
        self.assertEqual((code, output), (0, f"nothing to remove in {self.cache}\n"))

    def test_a_copy_in_use_stays_and_the_others_go(self):
        used, idle = self.copy("a-0123abcd"), self.copy("b-0123abcd")
        with alone(self.cache, used.name):
            code, output = self.clean()
        self.assertEqual(code, 1)
        self.assertIn("a-0123abcd is in use by another gstudio here", output)
        self.assertEqual((used.exists(), idle.exists()), (True, False))

    def test_a_copy_it_cannot_remove_stays_and_the_others_go(self):
        stuck, idle = [self.copy("a-0123abcd"), self.copy("c-0123abcd")], self.copy("b-0123abcd")
        for path in stuck:
            (path / "build").chmod(0o500)
            self.addCleanup((path / "build").chmod, 0o700)
        code, output = self.clean()
        self.assertEqual(code, 1)
        denied = ".*Permission denied.*"
        self.assertRegex(output, f"(?m)^gstudio: a-0123abcd: {denied}; c-0123abcd: {denied}$")
        self.assertEqual([path.exists() for path in (*stuck, idle)], [True, True, False])

    def test_a_cache_that_is_a_link_is_emptied_and_stays(self):
        self.copy("a-0123abcd")
        self.cache.rename(self.there / "disk")
        self.cache.symlink_to(self.there / "disk")
        self.assertEqual(self.clean()[0], 0)
        self.assertFalse((self.there / "disk/a-0123abcd").exists())
        self.assertTrue(self.cache.is_symlink())

    def test_a_link_into_a_closed_directory_does_not_keep_a_copy(self):
        copy, closed = self.copy("a-0123abcd"), self.there / "closed"
        (closed / "inner").mkdir(parents=True)
        (copy / "link").symlink_to(closed / "inner")
        closed.chmod(0o000)
        self.addCleanup(closed.chmod, 0o700)
        code, output = self.clean()
        self.assertEqual(code, 0, output)
        self.assertFalse(copy.exists())

    def test_a_lock_that_is_a_link_leaves_its_target_alone(self):
        self.copy("a-0123abcd")
        target = self.there / "target"
        target.write_text("kept")
        (self.cache / ".a-0123abcd.lock").symlink_to(target)
        self.assertEqual(self.clean()[0], 0)
        self.assertEqual(target.read_text(), "kept")

    def test_an_empty_cache_is_no_error(self):
        code, output = self.clean()
        self.assertEqual((code, output), (0, f"nothing to remove in {self.cache}\n"))
        self.assertFalse(self.cache.exists())


class FarmCleanTest(FarmCase):
    def setUp(self):
        super().setUp()
        self.write_project()
        self.cache = cache_directory({"HOME": str(self.there)})
        self.environ = {"HOME": str(self.here), "GSTUDIO_FARM_PORT": str(self.port)}
        name = Farm.identity(mock.Mock(root=self.root.resolve()))
        self.mine = self.cache / f"{name['name']}-{name['id']}"
        self.other = self.cache / "other-0123abcd"
        for path in (self.mine, self.other):
            path.mkdir(parents=True)
            (path / "a.tex").write_bytes(b"x" * 2_000_000)

    def clean(self, window=6.0):
        out = io.StringIO()
        error = None
        with mock.patch.object(farm_clean, "WINDOW", window):
            try:
                farm_clean.farm_clean(self.root, self.environ, out)
            except GstudioError as failure:
                error = str(failure)
        return error, out.getvalue()

    def pretend(self, act, host="pretender", cleans=True):
        def run():
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                try:
                    connection = socket.create_connection(("127.0.0.1", self.port))
                    break
                except OSError:
                    time.sleep(0.02)
            hello = {"host": host, "sync": True, **({"cleans": True} if cleans else {})}
            with open_channel(connection, KEY.encode(), WORKER, hello) as channel:
                act(channel)

        thread = threading.Thread(target=run, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 10)
        return thread

    def answering(self, answer, delay=0.0, heard=None):
        def act(channel):
            self.assertIn("clean", channel.receive())
            time.sleep(delay)
            channel.send(answer)
            while "over" not in (message := channel.receive()):
                if heard is not None:
                    heard.append(message)

        return act

    def test_a_waiting_worker_removes_this_project_once_and_waits_on(self):
        worker = self.start(self.there, "worker", "localhost")
        error, output = self.clean()
        self.assertIsNone(error)
        self.assertEqual(output.count(f"removed {self.root.name} (2 MB)"), 1, output)
        self.assertNotIn("had no copy", output)
        self.assertEqual((self.mine.exists(), self.other.exists()), (False, True))
        error, output = self.clean()
        self.assertIsNone(error)
        self.assertIn(f"had no copy of {self.root.name}", output)
        self.assertIsNone(worker.poll())
        worker.send_signal(signal.SIGINT)
        code, output = self.finish(worker)
        self.assertEqual(code, 0, output)
        self.assertNotIn("lost", output)

    def test_a_copy_that_stays_is_reported_and_the_worker_waits_on(self):
        self.mine.chmod(0o500)
        self.addCleanup(self.mine.chmod, 0o700)
        worker = self.start(self.there, "worker", "localhost")
        error, output = self.clean(3.0)
        self.assertRegex(error, "^not cleaned: ")
        self.assertIn("Permission denied", output)
        self.cache.chmod(0o600)
        error, output = self.clean(3.0)
        self.cache.chmod(0o700)
        self.assertRegex(error, "^not cleaned: ")
        with alone(self.cache, self.mine.name):
            error, output = self.clean(3.0)
        self.assertRegex(error, "^not cleaned: ")
        self.assertIn("is in use by another gstudio here", output)
        self.assertTrue(self.mine.exists())
        self.assertIsNone(worker.poll())

    def test_a_copy_that_is_a_link_goes_and_its_target_stays(self):
        self.mine.rename(self.there / "target")
        self.mine.symlink_to(self.there / "target")
        self.start(self.there, "worker", "localhost")
        self.assertIsNone(self.clean(3.0)[0])
        self.assertFalse(self.mine.is_symlink())
        self.assertTrue((self.there / "target/a.tex").is_file())

    def test_a_slow_removal_outlasts_the_window(self):
        self.pretend(self.answering({"removed": 5_000_000}, delay=1.5))
        with mock.patch.object(farm_clean, "GRACE", 0.1):
            error, output = self.clean(0.5)
        self.assertIsNone(error)
        self.assertIn("pretender removed project (5 MB)", output)

    def test_one_kept_copy_counts_whatever_else_its_host_says(self):
        first = self.pretend(self.answering({"failed": "in use"}), "twin")
        second = self.pretend(self.answering({"removed": 1_000_000}, delay=0.3), "twin")
        error, output = self.clean(1.0)
        self.assertEqual(error, "not cleaned: twin")
        self.assertIn("twin kept project: in use", output)
        self.assertIn("twin removed project (1 MB)", output)
        for thread in (first, second):
            thread.join(10)
            self.assertFalse(thread.is_alive())

    def test_a_worker_lost_before_it_answers_counts(self):
        self.pretend(lambda channel: channel.receive())
        error, output = self.clean(1.0)
        self.assertEqual(error, "not cleaned: pretender")
        self.assertIn("pretender left: connection closed", output)

    def test_a_lost_worker_that_comes_back_and_answers_is_forgiven(self):
        def leave_and_return(channel):
            channel.receive()
            channel.close()
            self.pretend(self.answering({"removed": None}))

        self.pretend(leave_and_return)
        error, output = self.clean(1.5)
        self.assertIsNone(error)
        self.assertIn("pretender left: connection closed", output)

    def test_a_waiting_worker_hears_a_beat_and_then_the_end(self):
        heard = []
        thread = self.pretend(self.answering({"removed": None}, heard=heard))
        with mock.patch.object(farm_clean, "BEAT", 0.1):
            self.assertIsNone(self.clean(1.0)[0])
        thread.join(10)
        self.assertFalse(thread.is_alive())
        self.assertGreater(len(heard), 2)

    def test_it_ends_once_every_worker_has_heard(self):
        farm = farm_clean.FarmClean(self.environ, io.StringIO())
        channel = mock.Mock(peer={"sync": True, "cleans": True})
        channel.receive.return_value = {"removed": None}
        channel.send.side_effect = lambda message: time.sleep(0.5 if "over" in message else 0)
        farm.root = self.root
        thread = threading.Thread(target=farm.attend, args=(channel, "slow"), daemon=True)
        thread.start()
        with mock.patch.object(farm_clean, "WINDOW", 0.2):
            farm.run()
        self.assertEqual(farm.attached, set())
        thread.join(10)

    def test_a_worker_that_joins_as_it_ends_gets_no_order(self):
        farm = farm_clean.FarmClean(self.environ, io.StringIO())
        farm.closing.set()
        channel = mock.Mock(peer={"sync": True, "cleans": True})
        farm.attend(channel, "late")
        channel.send.assert_not_called()

    def test_no_worker_is_an_error(self):
        self.assertRegex(self.clean(0.1)[0], "^no worker answered")

    def test_no_key_makes_none(self):
        key = self.here / ".config/gstudio/farm.key"
        key.unlink()
        self.assertRegex(self.clean(0.1)[0], "^no farm key")
        self.assertFalse(key.exists())

    def test_outside_a_project_it_asks_nobody(self):
        (self.root / "gstudio.json").unlink()
        code, output = self.finish(self.start(self.here, "farm", "clean"))
        self.assertEqual(code, 1)
        self.assertRegex(output, r"^gstudio: gstudio\.json: no such file")

    def test_a_project_name_no_worker_takes_stops_here(self):
        self.root = self.root.rename(self.root.with_name("my project"))
        error, output = self.clean(0.1)
        self.assertIn('not "my project"', error)
        self.assertEqual(output, "")
        self.write_anim()
        code, output = self.finish(self.start(self.here, "render", "--farm", "spin"))
        self.assertEqual(code, 1)
        self.assertIn('not "my project"', output)

    def test_an_older_worker_is_named_once_and_gets_no_order(self):
        seen = []

        def act(channel):
            try:
                seen.append(channel.receive())
            except wire.Lost as error:
                seen.append(str(error))

        threads = [self.pretend(act, "old", cleans=False) for _ in range(2)]
        error, output = self.clean(1.0)
        for thread in threads:
            thread.join(10)
        self.assertEqual(error, "not cleaned: old")
        self.assertEqual(output.count("old runs an older gstudio"), 1)
        self.assertEqual(seen, ["connection closed"] * 2)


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

    def test_a_file_that_went_since_the_list_was_made_is_left_out(self):
        files = manifest(self.source)
        update(self.copy, {"a.rib": files["a.rib"]}, self.fetch)
        files["a.rib"]["sha256"] = "changed"
        update(self.copy, files, lambda name: None if name == "a.rib" else self.fetch(name))
        self.assertFalse((self.copy / "a.rib").exists())
        self.assertTrue((self.copy / "build/tex/b.tex").exists())

    def test_a_directory_gives_way_to_a_file_of_its_name(self):
        update(self.copy, manifest(self.source), self.fetch)
        (self.source / "build/tex/b.tex").unlink()
        (self.source / "build/tex").rmdir()
        (self.source / "build/tex").write_text("file")
        update(self.copy, manifest(self.source), self.fetch)
        self.assertEqual((self.copy / "build/tex").read_text(), "file")

    def test_a_path_outside_the_project_is_refused(self):
        for name in ("../x", "/x", "a/../../x"):
            with self.subTest(name=name), self.assertRaises(GstudioError):
                update(self.copy, {name: {}}, self.fetch)
            self.assertFalse(self.copy.exists())


if __name__ == "__main__":
    unittest.main()
