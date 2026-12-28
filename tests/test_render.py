import json
import os
import shlex
import shutil
import stat
import subprocess
import unittest
from unittest import mock

from support import ANIM, TEMPLATE, ProjectCase

from gstudio.errors import GstudioError

FRAMES = 8
RED_LUMA_IN_BT709 = 63


def probe(movie):
    done = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-count_frames",
            "-select_streams",
            "v:0",
            "-show_entries",
            "stream=codec_name,pix_fmt,width,height,r_frame_rate,nb_read_frames,"
            "color_range,color_space,color_transfer,color_primaries",
            "-of",
            "json",
            str(movie),
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    return json.loads(done.stdout)["streams"][0]


def luma(movie):
    done = subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-i",
            str(movie),
            "-frames:v",
            "1",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "yuv420p",
            "-",
        ],
        capture_output=True,
        check=True,
    )
    return done.stdout[0]


class FrameFilesTest(ProjectCase):
    def test_frame_file_holds_the_rendered_template_and_nothing_else(self):
        self.write_anim()
        self.render()
        expected = 'Format 100 100 1\nRotate 90 0 1 0\nReadArchive "../../assets/thing.rib"\n'
        self.assertEqual((self.root / "build/frames/spin_f0003.rib").read_text(), expected)
        self.assertEqual(self.calls()[2]["text"], expected)
        for frame in range(1, FRAMES + 1):
            self.assertTrue((self.root / f"renders/spin/frames/spin_f{frame:04d}.png").is_file())
            self.assertTrue((self.root / f"build/frames/spin_f{frame:04d}.rib").is_file())
            self.assertTrue((self.root / f"build/frames/spin_f{frame:04d}.cmd").is_file())
            self.assertFalse((self.root / f"build/frames/spin_f{frame:04d}.pending.rib").exists())

    def test_no_frame_file_names_a_display_or_a_renderer(self):
        self.write_anim()
        self.render()
        for record in (self.root / "build/frames").glob("*.rib"):
            self.assertNotIn("Display", record.read_text())
            self.assertNotIn("renderer", record.read_text())

    def test_command_record_holds_the_expanded_command_line(self):
        self.write_anim()
        self.render()
        record = (self.root / "build/frames/spin_f0003.cmd").read_text()
        self.assertEqual(
            record,
            f"{shlex.quote(str(self.stub))} build/frames/spin_f0003.pending.rib "
            "renders/spin/frames/spin_f0003.png",
        )

    def test_timeline_names_reach_the_template(self):
        template = "A ${frame} ${time} ${fps} ${frames} ${seconds} ${ROT}\n"
        self.write_anim(template=template)
        self.render()
        first = (self.root / "build/frames/spin_f0001.rib").read_text()
        last = (self.root / "build/frames/spin_f0008.rib").read_text()
        self.assertEqual(first, "A 1 0 4 8 2 0\n")
        self.assertEqual(last, "A 8 1.75 4 8 2 315\n")

    def test_rib_comments_survive_into_the_frame(self):
        self.write_anim(template="## keep ${ROT}\n% if time > 100\nx\n% endif\n")
        self.render()
        text = (self.root / "build/frames/spin_f0002.rib").read_text()
        self.assertEqual(text, "## keep 45\n")

    def test_the_template_key_names_the_template_file(self):
        self.write_project(template="scene.ribt")
        self.write_anim(file="scene.ribt")
        self.render()
        self.assertEqual(len(self.calls()), FRAMES)
        (self.root / "anims/spin/shot.ribt").write_text("nothing ${ROT}\n")
        (self.root / "anims/spin/scene.ribt").unlink()
        with self.assertRaisesRegex(GstudioError, "anims/spin/scene.ribt"):
            self.render()


class CommandTest(ProjectCase):
    def test_runs_in_the_project_root_one_frame_at_a_time_in_order(self):
        self.write_anim()
        self.render()
        calls = self.calls()
        self.assertEqual(self.frame_numbers(calls), list(range(1, FRAMES + 1)))
        for call in calls:
            self.assertEqual(os.path.realpath(call["cwd"]), os.path.realpath(self.root))

    def test_placeholders_expand_to_the_frames_values(self):
        self.write_project(render=f"{self.command} {{frame}} {{name}}")
        self.write_anim()
        self.render()
        for number, call in enumerate(self.calls(), start=1):
            self.assertEqual(
                call["argv"],
                [
                    f"build/frames/spin_f{number:04d}.pending.rib",
                    f"renders/spin/frames/spin_f{number:04d}.png",
                    str(number),
                    "spin",
                ],
            )

    def test_a_value_with_a_space_and_a_dollar_arrives_as_one_unaltered_argument(self):
        self.write_project(
            render=f"{self.command} {{GSTUDIO_TEST_OPT}}",
            parameters={"GSTUDIO_TEST_OPT": "a b $HOME"},
        )
        self.write_anim()
        self.render()
        self.assertEqual({call["argv"][2] for call in self.calls()}, {"a b $HOME"})
        self.assertEqual({len(call["argv"]) for call in self.calls()}, {3})

    def test_an_environment_value_with_quotes_and_a_substitution_arrives_unaltered(self):
        value = 'it\'s "q" $(echo hi) `id` ;'
        self.write_project(
            render=f"{self.command} {{GSTUDIO_TEST_OPT}}",
            parameters={"GSTUDIO_TEST_OPT": "x"},
        )
        self.write_anim()
        self.render(environ={"GSTUDIO_TEST_OPT": value})
        self.assertEqual({call["argv"][2] for call in self.calls()}, {value})

    def test_doubled_braces_reach_the_shell_as_single_braces(self):
        self.write_project(
            render=f"{self.command} ${{{{GSTUDIO_TEST_NONE:-fallback}}}} {{{{kept}}}}"
        )
        self.write_anim()
        self.render()
        self.assertEqual(
            {tuple(call["argv"][2:]) for call in self.calls()}, {("fallback", "{kept}")}
        )

    def test_shell_syntax_around_placeholders_works(self):
        self.write_project(
            render=f"GSTUDIO_TEST_TAG={{GSTUDIO_TEST_OPT}} {self.command} && true",
            parameters={"GSTUDIO_TEST_OPT": "x"},
        )
        self.write_anim()
        self.render()
        self.assertEqual(len(self.calls()), FRAMES)

    def test_a_lone_brace_or_an_unknown_placeholder_runs_nothing(self):
        for render in (
            f"{self.command} {{",
            f"{self.command} }}",
            f"{self.command} {{x}}",
            f"{self.command} {{}}",
            f"{self.command} {{Frame}}",
            f"{self.command} {{OTHER}}",
            f"{self.command} {{{{ {{x}}",
            f"{self.command} {{frame}}}}",
        ):
            with self.subTest(render=render):
                self.write_project(render=render)
                self.write_anim()
                with self.assertRaisesRegex(GstudioError, r"^gstudio\.json: .*\"render\""):
                    self.render(environ={"OTHER": "set"})
                self.assertEqual(self.calls(), [])
                self.assertFalse((self.root / "renders").exists())

    def test_a_default_is_used_an_environment_value_replaces_it(self):
        self.write_project(
            render=f"{self.command} {{GSTUDIO_TEST_OPT}}",
            parameters={"GSTUDIO_TEST_OPT": "default"},
        )
        self.write_anim()
        self.render()
        self.assertEqual({call["argv"][2] for call in self.calls()}, {"default"})
        self.render(environ={"GSTUDIO_TEST_OPT": "other"})
        self.assertEqual({call["argv"][2] for call in self.calls()[FRAMES:]}, {"other"})

    def test_an_empty_environment_value_replaces_the_default(self):
        self.write_project(
            render=f"{self.command} {{GSTUDIO_TEST_OPT}}",
            parameters={"GSTUDIO_TEST_OPT": "default"},
        )
        self.write_anim()
        self.render(environ={"GSTUDIO_TEST_OPT": ""})
        self.assertEqual({call["argv"][2] for call in self.calls()}, {""})

    def test_an_undeclared_environment_variable_changes_nothing(self):
        self.write_project(
            render=f"{self.command} {{GSTUDIO_TEST_OPT}}",
            parameters={"GSTUDIO_TEST_OPT": "default"},
        )
        self.write_anim()
        self.render()
        before = len(self.calls())
        noise = {"GMAN": "x", "RENDERER": "y", "GSTUDIO_TEST_OTHER": "z", "name": "n"}
        _, output = self.render(environ=noise)
        self.assertEqual(len(self.calls()), before)
        self.assertIn(f"{FRAMES} skipped", output)

    def test_an_undeclared_parameter_placeholder_is_not_read_from_the_environment(self):
        self.write_project(render=f"{self.command} {{GSTUDIO_TEST_OTHER}}")
        self.write_anim()
        with self.assertRaisesRegex(GstudioError, "unknown placeholder"):
            self.render(environ={"GSTUDIO_TEST_OTHER": "z"})
        self.assertEqual(self.calls(), [])

    def test_a_declared_parameter_that_render_never_names_is_an_error(self):
        self.write_project(parameters={"GSTUDIO_TEST_OPT": "x"})
        self.write_anim()
        with self.assertRaisesRegex(GstudioError, r"GSTUDIO_TEST_OPT.*never used"):
            self.render()
        self.assertEqual(self.calls(), [])

    def test_the_output_reports_the_plan_each_frame_and_the_movie(self):
        self.write_anim()
        _, output = self.render()
        lines = output.splitlines()
        self.assertEqual(len(lines), FRAMES + 4)
        self.assertEqual(lines[0], f"spin: {FRAMES} frames, {FRAMES} to render, 0 up to date")
        for number, line in enumerate(lines[1 : FRAMES + 1], start=1):
            self.assertRegex(
                line,
                rf"^frame {number}  {number}/{FRAMES} done  \d+\.\d s  elapsed \d+:\d\d"
                r"  left \d+:\d\d  ETA \w{3} \d\d:\d\d$",
            )
        self.assertIn("left 0:00", lines[FRAMES])
        self.assertEqual(lines[FRAMES + 1], f"spin: {FRAMES} frames, {FRAMES} rendered, 0 skipped")
        self.assertEqual(lines[FRAMES + 2], f"encoding {FRAMES} frames")
        self.assertEqual(lines[FRAMES + 3], "renders/spin/spin_v001.mp4")

    def test_a_partial_rerender_reports_only_the_frames_it_renders(self):
        self.write_project(render=f"sleep 0.3; {self.command}")
        self.write_anim()
        self.render()
        for number in (3, 5, 6):
            (self.root / f"renders/spin/frames/spin_f{number:04d}.png").unlink()
        _, output = self.render()
        lines = output.splitlines()
        self.assertEqual(lines[0], f"spin: {FRAMES} frames, 3 to render, 5 up to date")
        for number, done, line in zip((3, 5, 6), (6, 7, 8), lines[1:4], strict=True):
            self.assertTrue(line.startswith(f"frame {number}  {done}/{FRAMES} done  "), line)
        self.assertNotIn("  0.0 s", lines[1])
        self.assertIn("left 0:00", lines[3])

    def test_the_job_count_reaches_the_estimate(self):
        self.write_anim()
        with mock.patch("gstudio.render.Progress") as progress:
            self.render(jobs=3)
        self.assertEqual(progress.call_args.args[2], 3)


class UpFrontErrorsTest(ProjectCase):
    def assert_fails_before_render(self, pattern):
        with self.assertRaisesRegex(GstudioError, pattern):
            self.render()
        self.assertEqual(self.calls(), [])
        self.assertFalse((self.root / "renders").exists())

    def test_unread_channel(self):
        self.write_anim(template="Format 10 10 1\n")
        self.assert_fails_before_render('never reads channel "ROT"')

    def test_misspelled_name_in_the_last_frame_only(self):
        template = "Rotate ${ROT} 0 1 0\n% if frame == frames\n${ roT }\n% endif\n"
        self.write_anim(template=template)
        self.assert_fails_before_render(r"frame 8: .*shot.ribt:3: 'roT' is undefined")

    def test_whitespace_control(self):
        self.write_anim(template="Rotate ${-ROT} 0 1 0\n")
        self.assert_fails_before_render(r"shot.ribt:1: .*whitespace control")

    def test_sandbox(self):
        self.write_anim(template="${ROT}\n${ ''.__class__.__mro__ }\n")
        self.assert_fails_before_render("unsafe")

    def test_include(self):
        self.write_anim(template='${ROT}\n{% include "x" %}\n')
        (self.root / "anims/spin/x").write_text("INCLUDED\n")
        self.assert_fails_before_render("no loader")

    def test_inf_names_the_frame(self):
        anim = {"fps": 4, "seconds": 2, "channels": {"A": {"from": 1, "to": 2}}}
        self.write_anim(template="${ A * 1e308 * 10 }\n", anim=anim)
        self.assert_fails_before_render("frame 1: .*not a number")

    def test_math_error_names_the_frame_and_line(self):
        self.write_anim(template="${ROT}\n% if frame == 3\n${ sqrt(-1) }\n% endif\n")
        self.assert_fails_before_render(r"frame 3: anims/spin/shot.ribt:3: math domain error")

    def test_missing_animation(self):
        self.write_project()
        with self.assertRaisesRegex(GstudioError, "no animation: anims/spin"):
            self.render()

    def test_bad_name(self):
        with self.assertRaisesRegex(GstudioError, "not an animation name"):
            self.render(name="../spin")

    def test_the_name_is_checked_before_gstudio_json(self):
        with self.assertRaisesRegex(GstudioError, "not an animation name"):
            self.render(name="../spin")
        self.write_config("not json")
        with self.assertRaisesRegex(GstudioError, "not an animation name"):
            self.render(name="a b")

    def test_gstudio_json_is_checked_before_the_animation_directory(self):
        with self.assertRaisesRegex(GstudioError, r"^gstudio\.json: "):
            self.render()

    def test_the_animation_directory_is_checked_before_the_template_and_anim_json(self):
        self.write_project()
        with self.assertRaisesRegex(GstudioError, "no animation"):
            self.render()
        (self.root / "anims/spin").mkdir(parents=True)
        with self.assertRaisesRegex(GstudioError, "anim.json"):
            self.render()
        (self.root / "anims/spin/anim.json").write_text(json.dumps(ANIM))
        with self.assertRaisesRegex(GstudioError, "anims/spin/shot.ribt"):
            self.render()
        self.assertEqual(self.calls(), [])


class SkipRuleTest(ProjectCase):
    def test_unchanged_rerun_runs_no_command(self):
        self.write_anim()
        self.render()
        before = len(self.calls())
        _, output = self.render()
        self.assertEqual(len(self.calls()), before)
        self.assertIn(f"{FRAMES} frames, 0 rendered, {FRAMES} skipped", output)

    def test_changed_channel_rerenders_the_frames_it_changes(self):
        self.write_anim()
        self.render()
        before = len(self.calls())
        self.write_anim(anim={**ANIM, "channels": {"ROT": {"from": 0, "to": 180}}})
        self.render()
        self.assertEqual(self.frame_numbers(self.calls()[before:]), list(range(2, FRAMES + 1)))

    def test_changed_template_rerenders_every_frame(self):
        self.write_anim()
        self.render()
        before = len(self.calls())
        self.write_anim(template=TEMPLATE + "Sphere 1 -1 1 360\n")
        self.render()
        self.assertEqual(len(self.calls()) - before, FRAMES)

    def test_changed_frame_count_rerenders_the_frames_it_changes(self):
        self.write_anim()
        self.render()
        before = len(self.calls())
        self.write_anim(anim={**ANIM, "seconds": 4})
        self.render()
        self.assertEqual(self.frame_numbers(self.calls()[before:]), list(range(2, 17)))

    def test_changed_command_rerenders_every_frame(self):
        self.write_anim()
        self.render()
        before = len(self.calls())
        self.write_project(render=f"{self.command} extra")
        self.render()
        later = self.calls()[before:]
        self.assertEqual(self.frame_numbers(later), list(range(1, FRAMES + 1)))
        self.assertTrue(all(call["argv"][2] == "extra" for call in later))

    def test_changed_parameter_rerenders_every_frame(self):
        self.write_project(
            render=f"{self.command} {{GSTUDIO_TEST_OPT}}",
            parameters={"GSTUDIO_TEST_OPT": "one"},
        )
        self.write_anim()
        self.render()
        before = len(self.calls())
        self.render(environ={"GSTUDIO_TEST_OPT": "two"})
        self.assertEqual(len(self.calls()) - before, FRAMES)
        _, output = self.render(environ={"GSTUDIO_TEST_OPT": "two"})
        self.assertIn(f"{FRAMES} skipped", output)

    def test_deleted_png_rerenders_that_frame(self):
        self.write_anim()
        self.render()
        before = len(self.calls())
        (self.root / "renders/spin/frames/spin_f0004.png").unlink()
        self.render()
        self.assertEqual(self.frame_numbers(self.calls()[before:]), [4])

    def test_deleted_command_record_rerenders_that_frame(self):
        self.write_anim()
        self.render()
        before = len(self.calls())
        (self.root / "build/frames/spin_f0005.cmd").unlink()
        self.render()
        self.assertEqual(self.frame_numbers(self.calls()[before:]), [5])

    def test_a_record_left_by_an_older_gstudio_rerenders_once(self):
        self.write_anim()
        self.render()
        for record in (self.root / "build/frames").glob("*.cmd"):
            record.unlink()
        before = len(self.calls())
        self.render()
        self.assertEqual(len(self.calls()) - before, FRAMES)
        before = len(self.calls())
        self.render()
        self.assertEqual(len(self.calls()), before)


class FailureTest(ProjectCase):
    def test_failed_command_stops_the_run_names_the_frame_and_keeps_earlier_frames(self):
        self.write_anim()
        self.configure_stub(fail_frames=[3])
        with self.assertRaisesRegex(GstudioError, "frame 3: .*exited 3"):
            self.render()
        self.assertEqual(self.frame_numbers(self.calls()), [1, 2, 3])
        self.assertEqual(list((self.root / "renders/spin").glob("*.mp4")), [])
        self.assertTrue((self.root / "build/frames/spin_f0002.rib").is_file())
        self.assertTrue((self.root / "build/frames/spin_f0002.cmd").is_file())

    def test_failed_frame_leaves_no_record_and_no_command_record(self):
        self.write_anim()
        self.configure_stub(fail_frames=[3])
        with self.assertRaises(GstudioError):
            self.render()
        self.assertFalse((self.root / "build/frames/spin_f0003.rib").exists())
        self.assertFalse((self.root / "build/frames/spin_f0003.cmd").exists())

    def test_interrupted_frame_renders_again(self):
        self.write_anim()
        self.configure_stub(fail_frames=[3])
        with self.assertRaises(GstudioError):
            self.render()
        self.assertTrue((self.root / "renders/spin/frames/spin_f0003.png").exists())
        before = len(self.calls())
        self.configure_stub()
        self.render()
        self.assertEqual(self.frame_numbers(self.calls()[before:]), [3, 4, 5, 6, 7, 8])

    def test_a_missing_command_stops_the_run_naming_the_frame_and_the_exit_code(self):
        self.write_project(render="gstudio-test-no-such-command {input} {output}")
        self.write_anim()
        with self.assertRaisesRegex(GstudioError, "frame 1: .*exited 127"):
            self.render()

    def test_a_command_that_writes_no_png_stops_the_run_naming_the_frame_and_the_path(self):
        self.write_anim()
        self.configure_stub(silent_frames=[2])
        with self.assertRaisesRegex(
            GstudioError, r"frame 2: .*wrote no renders/spin/frames/spin_f0002\.png"
        ):
            self.render()
        self.assertEqual(self.frame_numbers(self.calls()), [1, 2])
        self.assertFalse((self.root / "build/frames/spin_f0002.rib").exists())
        self.assertFalse((self.root / "build/frames/spin_f0002.cmd").exists())
        self.assertTrue((self.root / "build/frames/spin_f0001.cmd").is_file())

    def fail_a_rerender_under_a_changed_channel(self):
        self.write_anim()
        self.render()
        self.write_anim(anim={**ANIM, "channels": {"ROT": {"from": 0, "to": 180}}})
        self.configure_stub(fail_frames=[2])
        with self.assertRaisesRegex(GstudioError, "frame 2"):
            self.render()
        self.configure_stub()
        return len(self.calls())

    def test_stale_png_is_not_skipped_when_the_channel_stays_changed(self):
        before = self.fail_a_rerender_under_a_changed_channel()
        self.render()
        self.assertEqual(self.frame_numbers(self.calls()[before:]), [2, 3, 4, 5, 6, 7, 8])

    def test_stale_png_is_not_skipped_when_the_channel_is_restored(self):
        before = self.fail_a_rerender_under_a_changed_channel()
        self.write_anim()
        self.render()
        self.assertEqual(self.frame_numbers(self.calls()[before:]), [2])

    def test_a_command_that_writes_no_png_cannot_reuse_a_stale_one(self):
        self.write_anim()
        self.render()
        self.write_anim(template=TEMPLATE + "Sphere 1 -1 1 360\n")
        self.configure_stub(silent_frames=[1])
        with self.assertRaisesRegex(GstudioError, "frame 1: .*wrote no"):
            self.render()
        before = len(self.calls())
        self.assertFalse((self.root / "renders/spin/frames/spin_f0001.png").exists())
        self.assertFalse((self.root / "build/frames/spin_f0001.rib").exists())
        self.configure_stub()
        self.render()
        self.assertEqual(self.frame_numbers(self.calls()[before:]), list(range(1, FRAMES + 1)))


class MovieTest(ProjectCase):
    def test_format(self):
        self.write_anim()
        self.configure_stub(size=(16, 12))
        movie, output = self.render()
        self.assertEqual(movie, self.root / "renders/spin/spin_v001.mp4")
        self.assertIn("renders/spin/spin_v001.mp4", output)
        self.assertEqual(
            probe(movie),
            {
                "codec_name": "h264",
                "width": 16,
                "height": 12,
                "pix_fmt": "yuv420p",
                "color_range": "tv",
                "color_space": "bt709",
                "color_transfer": "iec61966-2-1",
                "color_primaries": "bt709",
                "r_frame_rate": "4/1",
                "nb_read_frames": str(FRAMES),
            },
        )

    def test_a_shortened_animation_leaves_stale_frames_out_of_the_movie(self):
        self.write_anim()
        self.render()
        self.write_anim(anim={**ANIM, "seconds": 1})
        movie, _ = self.render()
        self.assertEqual(movie.name, "spin_v002.mp4")
        self.assertEqual(probe(movie)["nb_read_frames"], "4")

    def test_a_second_run_writes_the_next_version(self):
        self.write_anim()
        first, _ = self.render()
        original = first.read_bytes()
        second, _ = self.render()
        self.assertEqual(second.name, "spin_v002.mp4")
        self.assertEqual(first.read_bytes(), original)
        self.assertEqual(self.render()[0].name, "spin_v003.mp4")

    def test_version_counts_files_of_any_extension(self):
        self.write_anim()
        (self.root / "renders/spin").mkdir(parents=True)
        (self.root / "renders/spin/spin_v001.png").write_bytes(b"")
        (self.root / "renders/spin/spin_v002.exr").write_bytes(b"")
        self.assertEqual(self.render()[0].name, "spin_v003.mp4")

    def test_straight_alpha_is_composited_over_black(self):
        self.write_anim()
        self.configure_stub(pixel=(255, 255, 255, 128))
        movie, _ = self.render()
        self.assertTrue(110 <= luma(movie) <= 140, luma(movie))

    def test_a_movie_holds_the_colours_its_tags_promise(self):
        self.write_anim()
        self.configure_stub(pixel=(255, 0, 0, 255))
        self.assertAlmostEqual(luma(self.render()[0]), RED_LUMA_IN_BT709, delta=2)

    def test_opaque_white_stays_white(self):
        self.write_anim()
        self.configure_stub(pixel=(255, 255, 255, 255))
        self.assertGreater(luma(self.render()[0]), 220)

    def test_transparent_pixels_are_black(self):
        self.write_anim()
        self.configure_stub(pixel=(255, 255, 255, 0))
        self.assertLess(luma(self.render()[0]), 20)


class OddSizeTest(ProjectCase):
    def fake_ffmpeg(self):
        marker = self.tools / "ffmpeg-ran"
        fake = self.tools / "ffmpeg"
        fake.write_text(f"#!/bin/sh\ntouch {marker}\nexit 0\n")
        fake.chmod(fake.stat().st_mode | stat.S_IXUSR)
        return marker

    def test_odd_size_stops_before_ffmpeg_and_after_the_first_frame(self):
        marker = self.fake_ffmpeg()
        self.write_anim()
        for size in ((9, 8), (8, 9)):
            with self.subTest(size=size):
                shutil.rmtree(self.root / "renders", ignore_errors=True)
                shutil.rmtree(self.root / "build", ignore_errors=True)
                self.configure_stub(size=size)
                before = len(self.calls())
                path = f"{self.tools}{os.pathsep}{os.environ['PATH']}"
                with mock.patch.dict(os.environ, {"PATH": path}):
                    with self.assertRaisesRegex(GstudioError, f"{size[0]}x{size[1]} is odd"):
                        self.render()
                self.assertFalse(marker.exists())
                self.assertEqual(self.frame_numbers(self.calls()[before:]), [1])

    def test_frames_of_differing_size_stop_before_ffmpeg(self):
        marker = self.fake_ffmpeg()
        self.write_anim()
        self.render()
        png = self.root / "renders/spin/frames/spin_f0005.png"
        stub_png = (self.root / "renders/spin/frames/spin_f0001.png").read_bytes()
        png.write_bytes(stub_png[:16] + (12).to_bytes(4, "big") + stub_png[20:])
        path = f"{self.tools}{os.pathsep}{os.environ['PATH']}"
        with mock.patch.dict(os.environ, {"PATH": path}):
            with self.assertRaisesRegex(GstudioError, "size differs"):
                self.render()
        self.assertFalse(marker.exists())


if __name__ == "__main__":
    unittest.main()
