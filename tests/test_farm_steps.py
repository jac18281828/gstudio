"""Check that a worker runs the steps of its own frames.

usage: uv run python -I -m unittest discover -s tests
"""

import io
import shlex
import signal
import socket
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from support import ANIM, StepCase
from test_farm import KEY, FarmCase

from gstudio import wire
from gstudio.bundle import manifest
from gstudio.errors import GstudioError
from gstudio.farm import Farm
from gstudio.render import render
from gstudio.steps import Steps
from gstudio.wire import WORKER, Lost, open_channel
from gstudio.worker import Worker, cache_directory

SHORT = (
    "import gstudio.farm, gstudio.wire, gstudio.worker; "
    "gstudio.wire.SILENCE = 1.0; "
    "gstudio.wire.BEAT = gstudio.farm.BEAT = gstudio.worker.BEAT = 0.2; "
)


class FarmStepsCase(FarmCase, StepCase):
    def walk_project(self, keys, step_run=None, frames_there=6):
        self.write_poses()
        step = self.pose_step
        if step_run:
            step["run"] = step_run
        hold = (
            f"n=0; until [ $(grep -c there {self.log}) -ge {frames_there} ] || [ $n = 300 ]; "
            "do sleep 0.05; n=$((n+1)); done"
        )
        command = (
            f"case $PWD in *there*) echo there {{frame}} >> {self.log};; "
            f"*) echo here {{frame}} >> {self.log}; [ {{frame}} = 1 ] || {{{{ {hold}; }}}};; "
            f"esac; {self.command}"
        )
        self.step_project(step, render=command)
        anim = {**ANIM, "channels": {"POSE": {"keys": keys, "hold": True}}}
        self.write_anim(template='ReadArchive "../../${pose}"\n', anim=anim)

    def posed(self, place):
        made = [
            call
            for call in self.step_calls("pose")
            if ("there" in Path(call["cwd"]).parts) == (place == "there")
        ]
        return sorted(call["argv"][0] for call in made)

    def cache_copy(self):
        identity = Farm.identity(mock.Mock(root=self.root.resolve()))
        cache = cache_directory({"HOME": str(self.there)})
        return cache / f"{identity['name']}-{identity['id']}"

    def render_and_work(self, jobs="2", first=""):
        worker = self.start(self.there, "worker", "-j", jobs, "localhost", first=first)
        process = self.start(self.here, "render", "-j", "1", "--farm", "spin", first=first)
        code, output = self.finish(process)
        self.assertEqual(code, 0, output)
        return worker, output


class WorkerStepsTest(FarmStepsCase):
    def test_a_worker_poses_its_own_frames_once_per_pose_across_its_slots(self):
        self.walk_project({"0": "walk_a", "1": "walk_b"})
        self.configure_steps(pose={"sleep": 0.5})
        _, output = self.render_and_work()
        self.assertEqual(self.posed("there"), ["walk_a", "walk_b"])
        self.assertEqual(self.posed("here"), ["walk_a"])
        self.assertEqual(sorted(frame for _, frame in self.where()), list(range(1, 9)))
        self.assertNotIn("left:", output)

    def test_a_slot_waiting_for_a_step_longer_than_the_silence_keeps_its_connection(self):
        self.walk_project({"0": "walk_a"})
        self.configure_steps(pose={"sleep": 2.2})
        worker, output = self.render_and_work(first=SHORT)
        self.assertEqual(self.posed("there"), ["walk_a"])
        self.assertNotIn("left:", output)
        self.assertGreaterEqual([place for place, _ in self.where()].count("there"), 6)
        self.assertIsNone(worker.poll())

    def test_a_step_that_fails_on_a_worker_stops_it_and_its_frames_render_here(self):
        runs = shlex.quote(str(self.tools / "runs"))
        failing = f"case $PWD in *there*) echo run >> {runs}; sleep 1; exit 7;; esac; "
        self.walk_project({"0": "walk_a"}, failing + self.step_run("pose", "{POSE.from}"), 9)
        self.step_project(
            {**self.pose_step, "run": failing + self.step_run("pose", "{POSE.from}")},
            render=f"echo here {{frame}} >> {self.log}; "
            f"[ {{frame}} = 1 ] || until [ -e {runs} ]; do sleep 0.05; done; {self.command}",
        )
        worker, output = self.render_and_work()
        self.assertEqual((self.tools / "runs").read_text(), "run\n")
        self.assertIn("the pose step exited 7", output)
        self.assertEqual(sorted(frame for _, frame in self.where()), list(range(1, 9)))
        code, output = self.finish(worker)
        self.assertEqual(code, 1)
        self.assertRegex(output, r"(?m)^gstudio: frame [2-8]: the pose step exited 7$")

    def test_a_worker_drops_its_own_outputs_and_takes_none_from_here(self):
        self.walk_project({"0": "walk_a"})
        (self.root / "build/steps/other/pose").mkdir(parents=True)
        (self.root / "build/steps/other/pose/local").write_text("here")
        stale = self.cache_copy() / "build/steps/spin/pose/stale"
        (stale / "locked").mkdir(parents=True)
        (stale / "locked/file").write_text("old")
        (stale / "locked").chmod(0o500)
        self.render_and_work()
        self.assertFalse(stale.exists())
        for left in (self.cache_copy() / "build/steps").glob("*.partial/pose/stale/locked"):
            left.chmod(0o700)
        self.assertFalse((self.cache_copy() / "build/steps/other").exists())
        self.assertNotIn("build/steps/other/pose/local", manifest(self.root))

    def test_a_worker_shows_what_a_step_prints_only_when_it_fails_or_verbose(self):
        said = self.tools / "said"
        for end, args, shown in (("", (), False), ("", ("-v",), True), ("exit 7", (), True)):
            with self.subTest(end=end, args=args):
                said.unlink(missing_ok=True)
                self.run_gstudio("clean", "spin")
                step = (
                    f"case $PWD in *there*) echo chat; touch {shlex.quote(str(said))}; "
                    f"{end or ':'};; esac; {self.step_run('pose', '{POSE.from}')}"
                )
                self.walk_project({"0": "walk_a"})
                self.step_project(
                    {**self.pose_step, "run": step},
                    render=f"case $PWD in *there*) ;; *) [ {{frame}} = 1 ] || "
                    f"until [ -e {shlex.quote(str(said))} ]; do sleep 0.05; done;; esac; "
                    f"{self.command}",
                )
                worker = self.start(self.there, "worker", "-j", "1", *args, "localhost")
                render = self.start(self.here, "render", "-j", "1", "--farm", "spin")
                code, output = self.finish(render)
                self.assertEqual(code, 0, output)
                self.assertNotIn("chat", output)
                if not end:
                    worker.send_signal(signal.SIGINT)
                _, output = self.finish(worker)
                self.assertEqual("chat\n" in output, shown, output)

    def test_a_worker_shows_a_failure_the_render_is_not_there_to_hear(self):
        (self.there / ".config/gstudio/farm.key").write_text(KEY + "\n")
        worker = Worker("localhost", 1, {"HOME": str(self.there)}, io.StringIO())
        copy = Path(self.tmp.name) / "copy"
        copy.mkdir()
        worker.steps = Steps(copy)
        channel = mock.Mock()
        channel.send.side_effect = Lost("gone")
        job = {
            "frame": 1,
            "command": "echo chat; exit 9",
            "input": "build/frames/a.pending.rib",
            "output": "renders/a.png",
            "text": "",
        }
        with mock.patch("sys.stderr", io.StringIO()) as stderr:
            with self.assertRaises(Lost):
                worker.render(channel, copy, job)
        self.assertEqual(stderr.getvalue(), "chat\n")

    def test_a_worker_refuses_a_step_output_outside_the_project(self):
        (self.there / ".config/gstudio/farm.key").write_text(KEY + "\n")
        worker = Worker("localhost", 1, {"HOME": str(self.there)}, io.StringIO())
        copy = Path(self.tmp.name) / "copy"
        copy.mkdir()
        worker.steps = Steps(copy)
        channel = mock.Mock()
        job = {
            "frame": 1,
            "command": "true",
            "input": "build/frames/a.pending.rib",
            "output": "renders/a.png",
            "text": "",
            "steps": [{"name": "pose", "run": ["touch ", ""], "output": "../escaped"}],
        }
        with self.assertRaisesRegex(GstudioError, '"../escaped" is outside the project'):
            worker.render(channel, copy, job)
        self.assertEqual(list(copy.iterdir()), [])
        channel.send.assert_not_called()


class OlderWorkerTest(FarmStepsCase):
    def serve(self, **hello):
        heard = []
        acted = self.tools / "acted"
        hold = (
            f"n=0; until [ {{frame}} = 1 ] || [ -e {shlex.quote(str(acted))} ] || [ $n = 200 ]; "
            "do sleep 0.05; n=$((n+1)); done"
        )
        command = f"{hold}; {self.command}"
        if hello.pop("steps_project"):
            self.write_poses()
            self.step_project(self.pose_step, render=command)
            anim = {**ANIM, "channels": {"POSE": {"keys": {"0": "walk_a"}}}}
            self.write_anim(template='ReadArchive "../../${pose}"\n', anim=anim)
        else:
            self.write_project(render=command)
            self.write_anim()
        environ = {"HOME": str(self.here), "GSTUDIO_FARM_PORT": str(self.port)}
        out = io.StringIO()

        def pretend():
            deadline = time.monotonic() + 20
            while time.monotonic() < deadline:
                try:
                    connection = socket.create_connection(("127.0.0.1", self.port))
                    break
                except OSError:
                    time.sleep(0.02)
            try:
                with open_channel(connection, KEY.encode(), WORKER, hello) as channel:
                    message = channel.receive(20)
                    heard.append(message)
                    if "files" in message:
                        channel.send({"get": None})
                        channel.receive(20)
                        channel.send({"ready": True})
                        while "frame" not in (job := channel.receive(20)):
                            pass
                        heard.append(job)
            except wire.Lost:
                pass
            finally:
                acted.touch()

        thread = threading.Thread(target=pretend, daemon=True)
        thread.start()
        with Farm(environ, out) as farm:
            render(self.root, "spin", environ, out, 1, farm)
        thread.join(10)
        return heard, out.getvalue()

    def test_a_worker_that_runs_no_steps_is_refused_by_a_render_with_steps(self):
        heard, output = self.serve(host="older", sync=True, cleans=True, steps_project=True)
        self.assertEqual(heard, [{"refused": "renders with steps: install a newer gstudio here"}])
        self.assertIn("refused older: it runs an older gstudio", output)

    def test_it_is_served_by_a_render_without_steps(self):
        heard, output = self.serve(host="older", sync=True, steps_project=False)
        self.assertEqual(len(heard), 2, output)
        self.assertIn("files", heard[0])
        self.assertIn("command", heard[1])

    def test_a_worker_that_runs_steps_is_served_them(self):
        heard, output = self.serve(host="newer", sync=True, steps=True, steps_project=True)
        [step] = heard[1]["steps"]
        self.assertEqual(step["name"], "pose")
        self.assertRegex(step["output"], r"^build/steps/spin/pose/[0-9a-f]{16}$")


if __name__ == "__main__":
    unittest.main()
