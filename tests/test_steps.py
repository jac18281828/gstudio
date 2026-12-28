"""Check a project's steps: when they run, what names their outputs and what removes them.

usage: uv run python -I -m unittest discover -s tests
"""

import io
import os
import shlex
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
import unittest
from unittest import mock

from support import ANIM, POSES, TEMPLATE, WALK_KEYS, StepCase

from gstudio import bundle, steps
from gstudio.clean import clean
from gstudio.errors import GstudioError
from gstudio.listing import listing
from gstudio.render import load_shot, render_one
from gstudio.summary import summary

FRAMES = 24


def free_port():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


class WalkTest(StepCase):
    def test_a_walk_poses_each_frame_between_the_two_poses_either_side(self):
        self.walk()
        self.render("walk")
        self.assertEqual(len(self.step_calls("pose")), FRAMES)
        self.assertEqual(self.read_by(1)[1]["argv"], ["walk_a", "walk_a", "0"])
        self.assertEqual(self.read_by(5)[1]["argv"], ["walk_b", "walk_b", "0"])
        self.assertEqual(self.read_by(6)[1]["argv"], ["walk_b", "walk_c", "0.25"])
        self.assertEqual(len(self.outputs()), FRAMES)
        for output in self.outputs():
            self.assertRegex(output, r"^build/steps/walk/pose/[0-9a-f]{16}$")

    def test_a_held_pose_is_made_once(self):
        self.walk(hold=True)
        self.render("walk")
        self.assertEqual(len(self.step_calls("pose")), len(POSES))

    def test_frames_wanting_one_missing_pose_at_once_make_it_once(self):
        self.walk(hold=True)
        self.configure_steps(pose={"sleep": 0.2})
        self.render("walk", jobs=4)
        self.assertEqual(len(self.step_calls("pose")), len(POSES))
        self.assertEqual(self.read_by(8)[1]["argv"], ["walk_b", "walk_b", "0"])

    def test_a_turntable_around_one_pose_poses_once(self):
        self.write_poses()
        self.step_project(self.pose_step)
        channels = {"POSE": {"keys": {"0": "walk_a"}}, "ROT": {"from": 0, "to": 360}}
        self.write_anim(
            template='Rotate ${ROT} 0 1 0\nReadArchive "../../${pose}"\n',
            anim={**ANIM, "channels": channels},
        )
        self.configure_steps(pose={"sleep": 0.3})
        self.render(jobs=4)
        self.assertEqual(len(self.step_calls("pose")), 1)
        self.assertEqual(len(self.calls()), 8)

    def test_a_number_channel_reaches_a_step_as_the_template_writes_numbers(self):
        step = {"name": "pose", "run": self.step_run("pose", "{ROT} {frame} {name}")}
        self.step_project(step)
        self.write_anim(
            template='Rotate ${ROT} 0 1 0\nReadArchive "../../${pose}"\n',
            anim={"fps": 3, "seconds": 1, "channels": {"ROT": {"keys": {"0": 0, "1": 1}}}},
        )
        self.render()
        self.assertEqual(
            [call["argv"] for call in self.step_calls()],
            [["0", "1", "spin"], ["0.333333333333", "2", "spin"], ["0.666666666667", "3", "spin"]],
        )


class RerunTest(StepCase):
    def setUp(self):
        super().setUp()
        self.walk()
        self.render("walk")

    def made(self):
        steps_before, frames_before = len(self.step_calls()), len(self.calls())
        self.render("walk")
        return len(self.step_calls()) - steps_before, self.frame_numbers(
            self.calls()[frames_before:]
        )

    def test_a_second_render_runs_no_step_and_no_frame(self):
        self.assertEqual(self.made(), (0, []))

    def test_a_changed_pose_renders_again_only_the_frames_that_read_it(self):
        (self.root / "poses/walk_c.json").write_text('{"changed": true}')
        self.assertEqual(self.made(), (7, list(range(6, 13))))


class ProjectReadsTest(StepCase):
    def setUp(self):
        super().setUp()
        self.write_poses()
        (self.root / "lights").mkdir()
        (self.root / "lights/key.rib").write_text("one")
        self.step_project(self.pose_step, reads=["lights"])
        self.write_walk()
        self.render("walk")

    def made(self):
        steps_before, frames_before = len(self.step_calls()), len(self.calls())
        self.render("walk")
        return len(self.step_calls()) - steps_before, len(self.calls()) - frames_before

    def test_a_changed_file_renders_every_frame_and_runs_no_step(self):
        self.assertEqual(self.made(), (0, 0))
        (self.root / "lights/key.rib").write_text("two")
        self.assertEqual(self.made(), (0, FRAMES))
        self.assertEqual(self.made(), (0, 0))

    def test_an_added_file_renders_every_frame(self):
        (self.root / "lights/fill.rib").write_text("fill")
        self.assertEqual(self.made(), (0, FRAMES))

    def test_hidden_files_caches_and_linked_directories_are_left_out(self):
        (self.root / "elsewhere").mkdir()
        (self.root / "elsewhere/x").write_text("x")
        (self.root / "lights/.hidden").write_text("x")
        (self.root / "lights/__pycache__").mkdir()
        (self.root / "lights/__pycache__/a.pyc").write_text("x")
        (self.root / "lights/linked").symlink_to(self.root / "elsewhere")
        self.assertEqual(self.made(), (0, 0))

    def test_a_link_to_a_file_is_read_as_the_file(self):
        target = self.root / "target"
        target.write_text("one")
        (self.root / "lights/linked.rib").symlink_to(target)
        self.assertEqual(self.made(), (0, FRAMES))
        target.write_text("two")
        self.assertEqual(self.made(), (0, FRAMES))

    def test_clean_removes_the_record_of_the_reads(self):
        self.assertTrue((self.root / "build/frames/walk_f0001.reads").is_file())
        clean(self.root, "walk", io.StringIO())
        self.assertEqual(list((self.root / "build/frames").iterdir()), [])

    def test_a_failed_frame_keeps_no_record_of_the_reads(self):
        (self.root / "lights/key.rib").write_text("two")
        self.configure_stub(fail_frames=[3])
        with self.assertRaises(GstudioError):
            self.render("walk")
        self.assertFalse((self.root / "build/frames/walk_f0003.reads").exists())


class ChainTest(StepCase):
    def setUp(self):
        super().setUp()
        self.write_poses()
        adjust = {"name": "adjust", "run": self.step_run("adjust", "{pose}")}
        self.step_project(self.pose_step, adjust)
        self.write_walk(
            template=TEMPLATE.replace("assets/thing.rib", "${adjust}").replace(
                "Rotate ${ROT} 0 1 0\n", ""
            )
        )

    def adjusted(self, frame):
        path, made = self.read_by(frame)
        [pose] = made["argv"]
        return pose, made["inputs"][pose]

    def test_a_step_receives_the_finished_output_of_an_earlier_one(self):
        self.configure_steps(pose={"sleep": 0.1, "linger": 0.1})
        self.render("walk", jobs=4)
        pose, text = self.adjusted(6)
        self.assertRegex(pose, r"^build/steps/walk/pose/[0-9a-f]{16}$")
        self.assertIn('"argv": ["walk_b", "walk_c", "0.25"]', text)
        self.assertEqual(text, (self.root / pose).read_text())

    def test_a_changed_pose_runs_both_steps_again(self):
        self.render("walk")
        before = self.adjusted(9)[0]
        (self.root / "poses/walk_c.json").write_text('{"changed": true}')
        calls = len(self.step_calls())
        self.render("walk")
        again = [call["step"] for call in self.step_calls()[calls:]]
        self.assertEqual((again.count("pose"), again.count("adjust")), (7, 7))
        self.assertNotEqual(self.adjusted(9)[0], before)

    def test_a_step_that_reads_no_changed_file_keeps_its_output_name(self):
        self.render("walk")
        before = self.outputs()
        (self.root / "poses/walk_c.json").write_text('{"changed": true}')
        self.render("walk")
        kept = set(before) & set(self.outputs())
        self.assertEqual(len(kept), 2 * (FRAMES - 7))


class OutputNameTest(StepCase):
    def test_a_changed_command_names_another_output(self):
        self.walk()
        self.render("walk")
        before = self.outputs()
        self.step_project({**self.pose_step, "run": self.step_run("pose", "{POSE.from} x")})
        self.render("walk")
        self.assertFalse(set(before) & set(self.outputs()))

    def test_a_step_may_make_a_directory(self):
        self.walk(hold=True)
        self.configure_steps(pose={"directory": True})
        self.write_walk(template='ReadArchive "../../${pose}/made.json"\n', hold=True)
        self.render("walk")
        self.assertEqual(self.read_by(5)[0].rsplit("/", 1)[1], "made.json")
        self.assertEqual(self.read_by(5)[1]["argv"], ["walk_b", "walk_b", "0"])

    def test_the_render_command_may_name_a_step_and_a_step_may_use_a_parameter(self):
        self.write_poses()
        step = {**self.pose_step, "run": self.step_run("pose", "{POSE.from} {LOOK}")}
        self.step_project(step, render=f"{self.command} {{pose}}", parameters={"LOOK": "a b"})
        self.write_walk(template="Display ${output}\n")
        self.render("walk")
        self.assertEqual(self.step_calls()[0]["argv"], ["walk_a", "a b"])
        first = self.calls()[0]["argv"]
        self.assertRegex(first[2], r"^build/steps/walk/pose/[0-9a-f]{16}$")
        self.assertEqual(
            (self.root / "build/frames/walk_f0001.rib").read_text(),
            "Display renders/walk/frames/walk_f0001.png\n",
        )

    def test_each_file_is_hashed_once_a_run(self):
        self.walk()
        with mock.patch.object(steps, "digest", wraps=bundle.digest) as digest:
            self.render("walk")
        read = [call.args[0].name for call in digest.call_args_list]
        self.assertEqual(sorted(read), sorted(f"{name}.json" for name in POSES))

    def test_a_listing_hashes_each_file_once_for_all_animations(self):
        self.walk()
        self.write_walk("again")
        with mock.patch.object(steps, "digest", wraps=bundle.digest) as digest:
            listing(self.root, {}, io.StringIO())
        self.assertEqual(digest.call_count, len(POSES))


class FrameTest(StepCase):
    def test_one_frame_runs_its_steps_only_when_their_outputs_are_missing(self):
        self.walk()
        for count in (1, 1):
            render_one(self.root, "walk", {}, 6, io.StringIO())
            self.assertEqual(len(self.step_calls()), count)
        self.assertEqual(len(self.calls()), 2)
        shutil.rmtree(self.root / "build/steps")
        render_one(self.root, "walk", {}, 6, io.StringIO())
        self.assertEqual((len(self.step_calls()), len(self.calls())), (2, 3))

    def test_one_frame_prunes_nothing(self):
        self.walk()
        self.render("walk")
        render_one(self.root, "walk", {}, 6, io.StringIO())
        self.assertEqual(len(self.outputs()), FRAMES)

    def test_a_frames_seconds_include_its_steps(self):
        self.walk()
        self.configure_steps(pose={"sleep": 0.6})
        render_one(self.root, "walk", {}, 1, io.StringIO())
        self.assertGreater(float((self.root / "build/frames/walk_f0001.time").read_text()), 0.6)

    def test_summary_and_the_listing_run_no_step_and_write_nothing(self):
        self.walk()
        before = sorted(self.root.rglob("*"))
        out = io.StringIO()
        summary(self.root, "walk", {}, out)
        listing(self.root, {}, out)
        self.assertIn("24 to render", out.getvalue())
        self.assertIn("gstudio render walk  24 frames", out.getvalue())
        self.assertEqual(sorted(self.root.rglob("*")), before)
        self.assertEqual(self.step_calls(), [])


class FailureTest(StepCase):
    def setUp(self):
        super().setUp()
        self.walk(hold=True)

    def left(self):
        return list((self.root / "build/steps/walk/pose").iterdir())

    def assert_fails_and_leaves_nothing(self, pattern, **pose):
        self.configure_steps(pose=pose)
        with self.assertRaisesRegex(GstudioError, pattern):
            self.render("walk")
        self.assertEqual(self.left(), [])
        self.assertEqual(self.calls(), [])
        self.configure_steps()
        before = len(self.step_calls())
        self.render("walk")
        self.assertEqual(len(self.step_calls()) - before, len(POSES))
        self.assertEqual(self.read_by(1)[1]["argv"], ["walk_a", "walk_a", "0"])

    def test_a_step_that_fails(self):
        self.assert_fails_and_leaves_nothing("^frame 1: the pose step exited 2$", mode="fail")

    def test_a_step_that_fails_and_leaves_what_cannot_be_deleted(self):
        locked = "mkdir {output} && touch {output}/a && chmod 500 {output}; exit 4"
        self.step_project({**self.pose_step, "run": f": {{POSE.from}}; {locked}"})
        with self.assertRaisesRegex(GstudioError, "the pose step exited 4"):
            self.render("walk")
        for path in self.outputs():
            (self.root / path).chmod(0o700)

    def test_a_step_that_writes_nothing(self):
        self.assert_fails_and_leaves_nothing(
            "^frame 1: the pose step wrote no build/steps/walk/pose/[0-9a-f]{16}$", mode="silent"
        )

    def test_a_step_killed_half_way(self):
        self.assert_fails_and_leaves_nothing(
            r"^frame 1: the pose step exited (-9|137)$", mode="kill"
        )

    def test_what_a_step_prints_shows_only_when_it_fails_or_verbose(self):
        said = {**self.pose_step, "run": f"echo posing; echo odd >&2; {self.pose_step['run']}"}
        self.step_project(said)
        quiet = self.run_gstudio("render", "walk", "--frame", "1")
        self.assertEqual((quiet.returncode, quiet.stderr), (0, ""))
        self.assertNotIn("posing", quiet.stdout)
        self.run_gstudio("clean", "walk")
        verbose = self.run_gstudio("render", "walk", "--frame", "1", "-v")
        self.assertEqual((verbose.returncode, verbose.stderr), (0, "odd\n"))
        self.assertIn("posing\n", verbose.stdout)
        self.run_gstudio("clean", "walk")
        for mode, why in (("fail", "exited 2"), ("silent", "wrote no build/steps/walk/pose/")):
            with self.subTest(mode=mode):
                self.configure_steps(pose={"mode": mode})
                failed = self.run_gstudio("render", "walk", "--frame", "1")
                self.assertEqual((failed.returncode, failed.stdout), (1, ""))
                *shown, error = failed.stderr.splitlines()
                self.assertEqual(shown, ["posing", "odd"])
                self.assertIn(f"gstudio: frame 1: the pose step {why}", error)

    def test_a_step_that_cannot_run(self):
        real = subprocess.run

        def run(command, **kwargs):
            if "pose walk_a" in command[-1]:
                raise OSError("no shell")
            return real(command, **kwargs)

        with mock.patch.object(steps.subprocess, "run", run):
            with self.assertRaisesRegex(GstudioError, "^frame 1: the pose step failed: no shell$"):
                self.render("walk")
        self.assertEqual(self.outputs(), [])

    def test_a_failure_later_in_a_run_names_its_frame(self):
        self.configure_steps(pose={"mode": "fail", "only": "walk_b", "sleep": 0.5})
        with self.assertRaisesRegex(GstudioError, "^frame 5: the pose step exited 2$"):
            self.render("walk", jobs=4)
        made = [call["argv"][0] for call in self.step_calls()]
        self.assertEqual(made.count("walk_b"), 1)
        self.assertEqual(len(self.outputs()), 1)

    def test_a_frame_that_needs_no_output_still_finishes(self):
        self.walk()
        self.configure_steps(pose={"mode": "fail", "only": "walk_b", "sleep": 0.2})
        with self.assertRaisesRegex(GstudioError, "^frame 5: the pose step exited 2$"):
            self.render("walk", jobs=4)
        self.assertEqual(sorted(self.frame_numbers(self.calls()))[:4], [1, 2, 3, 4])


class InterruptTest(StepCase):
    def start(self, run, jobs, *options):
        self.step_project({"name": "pose", "run": run})
        self.write_anim(
            template='${frame} ReadArchive "../../${pose}"\n', anim={"fps": 4, "seconds": 2}
        )
        process = subprocess.Popen(
            [
                sys.executable,
                "-I",
                "-c",
                "import gstudio; gstudio.main()",
                "render",
                "-j",
                jobs,
                *options,
                "spin",
            ],
            cwd=self.root,
            env={**os.environ, "HOME": str(self.tools), "GSTUDIO_FARM_PORT": str(free_port())},
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
            preexec_fn=lambda: signal.signal(signal.SIGINT, signal.SIG_DFL),
        )
        self.addCleanup(process.wait)
        self.addCleanup(process.kill)
        return process

    def wait_for(self, *paths):
        deadline = time.monotonic() + 20
        while not all((self.tools / path).exists() for path in paths):
            self.assertLess(time.monotonic(), deadline, f"never saw {paths}")
            time.sleep(0.05)

    def finished(self):
        return [path for path in self.outputs("spin") if not path.endswith(".partial")]

    def test_an_interrupted_step_publishes_nothing_even_if_it_exits_0(self):
        self.interrupt_two_steps()

    def test_an_interrupted_farm_render_publishes_nothing_either(self):
        self.interrupt_two_steps("--farm")

    def interrupt_two_steps(self, *options):
        ready = shlex.quote(str(self.tools / "ready"))
        nap = "n=0; while [ $n -lt 300 ]; do sleep 0.1; n=$((n+1)); done"
        hang = f"trap 'sleep 0.3; exit 0' INT; touch {ready}{{frame}}; {nap}"
        process = self.start(
            f"echo half > {{output}}; [ {{frame}} = 1 ] || {{{{ {hang}; }}}}", "2", *options
        )
        self.wait_for("ready2", "ready3")
        os.killpg(process.pid, signal.SIGINT)
        self.assertNotEqual(process.wait(timeout=20), 0)
        self.assertEqual(len(self.finished()), 1)

    def test_a_killed_gstudio_leaves_no_output_a_later_render_trusts(self):
        ready = shlex.quote(str(self.tools / "ready"))
        runs = shlex.quote(str(self.tools / "runs"))
        slow = (
            f"echo half > {{output}}; echo run >> {runs}; touch {ready}; "
            f"[ -e {ready}.again ] || sleep 60"
        )
        process = self.start(slow, "1")
        self.wait_for("ready")
        os.killpg(process.pid, signal.SIGKILL)
        process.wait()
        self.assertEqual(self.finished(), [])
        [left] = self.outputs("spin")
        self.assertTrue(left.endswith(".partial"))
        (self.tools / "ready.again").touch()
        self.render()
        self.assertEqual((self.tools / "runs").read_text(), "run\nrun\n")
        self.assertEqual(self.outputs("spin"), self.finished())
        self.assertEqual(len(self.finished()), 1)


class RemovalCase(StepCase):
    keys = {"0": "walk_a", "0.2": "walk_b"}
    seconds = 0.2
    frames = 4

    def setUp(self):
        super().setUp()
        self.walk()
        self.write_walk("other")
        self.render("walk")
        self.render("other")
        self.home = self.root / "build/steps/walk"
        self.outside = self.tools / "outside"
        (self.outside / "pose").mkdir(parents=True)
        (self.outside / "pose/kept").write_text("kept")


class PruneTest(RemovalCase):
    def outside_holds(self):
        return sorted(path.name for path in self.outside.rglob("*"))

    def test_a_changed_animation_loses_the_outputs_it_no_longer_names(self):
        other = self.outputs("other")
        before = self.outputs("walk")
        (self.home / "pose/link").symlink_to(self.outside)
        (self.home / "pose/stray.partial").mkdir()
        (self.home / "stray").symlink_to(self.outside)
        (self.home / "old/deeper").mkdir(parents=True)
        (self.home / "old/deeper/link").symlink_to(self.outside)
        self.write_walk(hold=True)
        self.render("walk")
        named = sorted({self.read_by(frame)[0] for frame in range(1, self.frames + 1)})
        self.assertEqual(self.outputs("walk"), named)
        self.assertLess(len(set(named) & set(before)), len(before))
        self.assertEqual([path.name for path in self.home.iterdir()], ["pose"])
        self.assertEqual(self.outputs("other"), other)
        self.assertEqual(self.outside_holds(), ["kept", "pose"])

    def test_a_project_that_drops_its_steps_loses_their_outputs(self):
        self.write_config({"render": self.command, "template": "shot.ribt"})
        self.write_anim("walk", template="${frame}\n", anim={"fps": 20, "seconds": self.seconds})
        self.render("walk")
        self.assertEqual(list(self.home.iterdir()), [])
        self.assertEqual(len(self.outputs("other")), self.frames)

    def assert_behind_a_link_nothing_goes(self, link):
        moved = self.tools / "moved"
        link.rename(moved)
        link.symlink_to(moved)
        stray = moved / ("walk/pose/stray" if link.name == "steps" else "pose/stray")
        stray.write_text("stray")
        self.render("walk")
        self.assertEqual(stray.read_text(), "stray")
        self.assertTrue(link.is_symlink())

    def test_a_step_directory_that_is_a_link_is_not_followed(self):
        moved = self.tools / "moved"
        (self.home / "pose").rename(moved)
        (self.home / "pose").symlink_to(moved)
        (moved / "stray").write_text("stray")
        self.render("walk")
        self.assertEqual((moved / "stray").read_text(), "stray")
        self.assertTrue((self.home / "pose").is_symlink())

    def test_an_animation_directory_that_is_a_link_is_not_followed(self):
        self.assert_behind_a_link_nothing_goes(self.home)

    def test_a_steps_directory_that_is_a_link_is_not_followed(self):
        self.assert_behind_a_link_nothing_goes(self.home.parent)


class CleanStepsTest(RemovalCase):
    def cleaned(self):
        out = io.StringIO()
        clean(self.root, "walk", out)
        self.assertEqual((self.outside / "pose/kept").read_text(), "kept")
        self.assertEqual(len(self.outputs("other")), self.frames)
        return out.getvalue()

    def test_clean_removes_the_animations_outputs_and_counts_them(self):
        (self.home / "pose/link").symlink_to(self.outside)
        (self.home / "made").mkdir()
        (self.home / "made/file").write_text("x")
        self.assertEqual(self.cleaned(), f"walk: removed {5 * self.frames + 2} files\n")
        self.assertFalse(self.home.exists())

    def test_clean_removes_a_link_and_not_what_it_leads_to(self):
        shutil.rmtree(self.home)
        self.home.symlink_to(self.outside)
        self.assertEqual(self.cleaned(), f"walk: removed {4 * self.frames + 1} files\n")
        self.assertFalse(self.home.is_symlink())

    def test_clean_follows_no_link_to_the_steps_directory(self):
        moved = self.tools / "moved"
        self.home.parent.rename(moved)
        self.home.parent.symlink_to(moved)
        clean(self.root, "walk", io.StringIO())
        self.assertEqual(len(list((moved / "walk/pose").iterdir())), self.frames)


class TornRemovalTest(StepCase):
    keys = {"0": "walk_a", "0.2": "walk_b"}
    seconds = 0.2

    def setUp(self):
        super().setUp()
        self.walk()
        self.configure_steps(pose={"directory": True})
        self.render("walk")

    def interrupted(self, act):
        def tear(path, **_):
            next(path.rglob("made.json")).unlink()
            raise KeyboardInterrupt

        with mock.patch.object(steps.shutil, "rmtree", tear), self.assertRaises(KeyboardInterrupt):
            act()

    def assert_the_next_render_is_whole(self):
        shutil.rmtree(self.root / "renders/walk/frames", ignore_errors=True)
        self.write_walk()
        self.render("walk")
        self.assertEqual(len(self.outputs()), 4)
        for output in self.outputs():
            self.assertTrue((self.root / output / "made.json").is_file(), output)

    def test_a_clean_stopped_part_way_leaves_no_output_a_render_trusts(self):
        self.interrupted(lambda: clean(self.root, "walk", io.StringIO()))
        self.assert_the_next_render_is_whole()
        self.assertEqual([path.name for path in (self.root / "build/steps").iterdir()], ["walk"])

    def test_a_pruning_stopped_part_way_leaves_no_output_a_render_trusts(self):
        self.write_walk(hold=True)
        self.interrupted(lambda: self.render("walk"))
        self.assert_the_next_render_is_whole()

    def test_a_worker_drops_links_and_files_and_not_what_a_link_leads_to(self):
        home, outside = self.root / "build/steps", self.tools / "outside"
        outside.mkdir()
        (outside / "kept").write_text("kept")
        (home / "link").symlink_to(outside)
        (home / "file").write_text("x")
        steps.drop_all(self.root)
        self.assertEqual(list(home.iterdir()), [])
        home.rmdir()
        home.symlink_to(outside)
        steps.drop_all(self.root)
        self.assertFalse(home.is_symlink())
        self.assertEqual((outside / "kept").read_text(), "kept")

    def test_a_worker_that_cannot_delete_an_output_does_not_trust_it(self):
        output = self.root / self.outputs()[0]
        output.chmod(0o500)
        steps.drop_all(self.root)
        [left] = (self.root / "build/steps").iterdir()
        self.addCleanup((left / output.relative_to(self.root / "build/steps/walk")).chmod, 0o700)
        self.assertFalse(output.exists())
        self.assertTrue(left.name.endswith(".partial"))


class ErrorTest(StepCase):
    def setUp(self):
        super().setUp()
        self.write_poses()

    def refused(
        self,
        pattern,
        *steps_,
        template='ReadArchive "../../${pose}"\n',
        channels=None,
        **changes,
    ):
        shutil.rmtree(self.root / "anims", ignore_errors=True)
        self.step_project(*(steps_ or (self.pose_step,)), **changes)
        if channels is None:
            channels = {"POSE": {"keys": WALK_KEYS}}
        anim = {"fps": 20, "seconds": 1.2, "channels": channels}
        self.write_anim("walk", template=template, anim=anim)
        with self.assertRaisesRegex(GstudioError, pattern):
            self.render("walk")
        self.assertEqual(self.step_calls() + self.calls(), [])
        self.assertFalse((self.root / "build").exists())

    def step(self, **changes):
        return {
            key: value for key, value in {**self.pose_step, **changes}.items() if value is not None
        }

    def test_the_shape_of_a_step(self):
        for value, pattern in (
            ({"steps": {}}, '"steps" is a list'),
            ({"steps": ["pose"]}, "a step is an object"),
        ):
            with self.subTest(value=value):
                self.refused(pattern, **value)
        self.refused('unknown key "when"', self.step(when="always"))
        for run in (None, "", 3):
            with self.subTest(run=run):
                self.refused('step "pose": "run" is a non-blank string', self.step(run=run))
        self.refused('"run" never names {output}', self.step(run="true"))
        self.refused('step "pose": "run": "}" at column', self.step(run="x } {output}"))

    def test_the_name_of_a_step(self):
        for name in (None, "Pose", "1pose", "po-se", "", 3):
            with self.subTest(name=name):
                self.refused(r'a "name" matches', self.step(name=name))
        for name in ("time", "lerp", "range", "input", "output", "frame", "name", "sin"):
            with self.subTest(name=name):
                self.refused(f'step "{name}" takes a name', self.step(name=name))
        self.refused('two steps are named "pose"', self.pose_step, self.pose_step)

    def test_a_placeholder_of_a_step(self):
        for name in ("a b", "POSE.other", "time", "", "output.from"):
            with self.subTest(name=name):
                run = self.step_run("pose", f"{{{name}}}")
                self.refused("unknown placeholder", self.step(run=run))
        later = {"name": "adjust", "run": self.step_run("adjust", "{pose}")}
        self.refused(
            "{adjust} names a step that does not run before",
            self.step(run=self.step_run("pose", "{adjust}")),
            later,
        )
        self.refused(
            "{pose} names a step that does not run before",
            self.step(run=self.step_run("pose", "{pose}")),
        )

    def test_a_placeholder_naming_a_channel_and_a_parameter(self):
        for name in ("{POSE.from}", "{POSE}"):
            with self.subTest(name=name):
                self.refused(
                    "names both a channel and a parameter",
                    self.step(run=self.step_run("pose", name), reads=None),
                    parameters={"POSE": "x"},
                )

    def test_a_channel_a_step_reads_and_the_animation_lacks(self):
        for field in ("run", "reads"):
            with self.subTest(field=field):
                changes = {
                    "run": {"run": self.step_run("pose", "{POSE.from} {TWIST}"), "reads": None},
                    "reads": {"reads": ["poses/{TWIST}.json"]},
                }[field]
                self.refused(
                    r'anims/walk/anim\.json: step "pose" reads channel "TWIST", which walk lacks',
                    self.step(**changes),
                )

    def test_a_channel_read_as_the_wrong_kind(self):
        numbers = {"POSE": {"from": 0, "to": 1}}
        self.refused('channel "POSE" is a number', channels=numbers)
        self.refused(
            'channel "POSE" holds names',
            self.step(run=self.step_run("pose", "{POSE}"), reads=None),
        )

    def test_a_template_reading_a_channel_of_names(self):
        self.refused('reads "POSE", a channel of names', template="${POSE} ReadArchive ${pose}\n")

    def test_a_channel_nothing_reads(self):
        channels = {"POSE": {"keys": WALK_KEYS}, "ROT": {"from": 0, "to": 1}}
        self.refused('never reads channel "ROT"', channels=channels)

    def test_a_channel_with_a_taken_name(self):
        for name in ("output", "pose", "name"):
            with self.subTest(name=name):
                channels = {"POSE": {"keys": WALK_KEYS}, name: {"from": 0, "to": 1}}
                self.refused(f'channel "{name}" is a name gstudio already uses', channels=channels)

    def test_a_channel_named_output_in_a_project_without_steps(self):
        self.write_project()
        self.write_anim(anim={**ANIM, "channels": {"output": {"from": 0, "to": 1}}})
        with self.assertRaisesRegex(GstudioError, 'channel "output" is a name'):
            load_shot(self.root, "spin", {})

    def test_a_step_nothing_reads(self):
        self.refused('nothing reads the output of step "pose"', template="x ${POSE_X}\n")
        adjust = {"name": "adjust", "run": self.step_run("adjust", "{POSE.from}")}
        self.refused('nothing reads the output of step "adjust"', self.pose_step, adjust)
        self.refused(
            'nothing reads the output of step "pose"',
            self.pose_step,
            adjust,
            template='ReadArchive "../../${adjust}"\n',
        )

    def test_a_parameter_nothing_uses(self):
        self.refused('parameter "AA" is never used in "render" or a step', parameters={"AA": "x"})

    def test_the_shape_of_reads(self):
        for reads in ("lights", [1], [""], ["a", "  "]):
            with self.subTest(reads=reads):
                self.refused('step "pose": "reads" is a list of paths', self.step(reads=reads))
                self.refused('"reads" is a list of paths', reads=reads)

    def test_reads_of_a_steps_own_output_or_an_earlier_one(self):
        self.refused("{output} is what the step writes", self.step(reads=["{output}"]))
        adjust = {"name": "adjust", "run": self.step_run("adjust", "{pose}"), "reads": ["{pose}"]}
        self.refused(
            'step "adjust": "reads": {pose} is already part of the hash',
            self.pose_step,
            adjust,
            template='ReadArchive "../../${adjust}"\n',
        )

    def test_reads_outside_the_project(self):
        for path in ("../x", "/etc/hosts", "poses/../../x"):
            with self.subTest(path=path):
                pattern = f'step "pose": "{path}" is outside the project'
                self.refused(pattern, self.step(reads=[path]))
                self.refused(f'gstudio.json: "reads": "{path}" is outside', reads=[path])

    def test_reads_matching_no_file(self):
        (self.root / "empty").mkdir()
        (self.root / ".hidden").write_text("x")
        (self.root / "renders").mkdir()
        (self.root / "renders/x.png").write_text("x")
        (self.root / "linked").symlink_to(self.root / "poses")
        for path in ("none", "poses/*.json", "empty", ".hidden", "renders/x.png", "linked"):
            with self.subTest(path=path):
                self.refused(
                    f'frame 1: step "pose": "{path.replace("*", ".")}" matches no file',
                    self.step(reads=[path]),
                )
                self.refused('gstudio.json: "reads": .* matches no file', reads=[path])
        self.refused(
            'frame 6: step "pose": "poses/walk_x.json" matches no file',
            channels={"POSE": {"keys": {"0": "walk_a", "0.2": "walk_a", "0.4": "walk_x"}}},
        )

    def test_reads_of_the_project_take_parameters_only(self):
        for name in ("POSE", "frame", "name", "output"):
            with self.subTest(name=name):
                self.refused(
                    f'"reads": unknown placeholder {{{name}}}', reads=[f"poses/{{{name}}}"]
                )


class WaitingTest(StepCase):
    def setUp(self):
        super().setUp()
        self.made = steps.Steps(self.root)
        self.call = steps.StepCall("pose", ("touch ", ""), "build/steps/x/pose/0123")
        self.running, self.release = threading.Event(), threading.Event()

    def first(self, end):
        def run(command, output):
            self.running.set()
            self.release.wait(10)
            raise end

        def make():
            try:
                self.made.make(self.call, 1, run)
            except Exception:
                pass

        thread = threading.Thread(target=make)
        thread.start()
        self.addCleanup(thread.join, 10)
        self.addCleanup(self.release.set)
        self.running.wait(10)

    def second(self, **kwargs):
        threading.Timer(0.3, self.release.set).start()
        self.made.make(self.call, 2, **kwargs)

    def test_a_waiter_runs_a_step_that_ended_without_an_output(self):
        self.first(RuntimeError("lost"))
        self.second()
        self.assertTrue((self.root / self.call.output).is_file())

    def test_a_waiter_does_not_run_it_when_stopping(self):
        self.first(RuntimeError("lost"))

        def waiting():
            if self.release.is_set():
                raise RuntimeError("stopping")

        with self.assertRaisesRegex(RuntimeError, "stopping"):
            self.second(waiting=waiting)
        self.assertFalse((self.root / self.call.output).exists())

    def test_a_waiter_does_not_run_a_step_that_failed(self):
        self.first(steps.CommandFailed(1, "the pose step exited 2"))
        with self.assertRaisesRegex(steps.CommandFailed, "^frame 1: the pose step exited 2$"):
            self.second()
        self.assertFalse((self.root / self.call.output).exists())


class OlderRecordsTest(StepCase):
    def test_a_project_without_steps_or_reads_skips_the_frames_it_skipped_before(self):
        self.write_anim()
        (self.root / "build/frames").mkdir(parents=True)
        (self.root / "renders/spin/frames").mkdir(parents=True)
        for frame in range(1, 9):
            stem = f"spin_f{frame:04d}"
            text = TEMPLATE.replace("${ROT}", str(45 * (frame - 1)))
            record = self.root / f"build/frames/{stem}.rib"
            record.write_text(text)
            command = (
                f"{shlex.quote(str(self.stub))} build/frames/{stem}.pending.rib "
                f"renders/spin/frames/{stem}.png"
            )
            (self.root / f"build/frames/{stem}.cmd").write_text(command)
            png = f"renders/spin/frames/{stem}.png"
            subprocess.run([self.stub, record, png], cwd=self.root, check=True)
        (self.tools / "calls.log").unlink()
        _, output = self.render()
        self.assertIn("8 frames, 0 rendered, 8 skipped", output)
        self.assertEqual(self.calls(), [])
        self.assertFalse(list((self.root / "build/frames").glob("*.reads")))
        self.assertFalse((self.root / "build/steps").exists())


if __name__ == "__main__":
    unittest.main()
