import unittest
from importlib.metadata import version

from support import ANIM, ProjectCase


class CommandLineTest(ProjectCase):
    def test_a_wrong_command_line_says_what_is_wrong(self):
        lines = (
            (("play", "a"), "gstudio: error: .*invalid choice: 'play'"),
            (("--farm",), "gstudio: error: unrecognized arguments: --farm"),
            (("--vers",), "gstudio: error: unrecognized arguments: --vers"),
            (("render",), "gstudio render: error: .*required: NAME"),
            (("render", "a", "b"), "error: unrecognized arguments: b"),
            (("render", "a", "-j"), "render: error: argument -j: expected one argument"),
            (("render", "-j", "a"), "render: error: argument -j: invalid int value: 'a'"),
            (("render", "-j", "0", "a"), "render: error: argument -j: invalid choice: '?0"),
            (("render", "-j", "5", "a"), "render: error: argument -j: invalid choice: '?5"),
            (("render", "a", "--frame"), "render: error: argument --frame: expected one"),
            (("render", "--frame", "0", "a"), 'argument --frame: "0" is not a frame number'),
            (("render", "--frame", "x", "a"), 'argument --frame: "x" is not a frame number'),
            (("render", "--frame", "1", "-j", "2", "a"), "render: error: --frame renders one"),
            (("render", "--frame", "1", "--farm", "a"), "render: error: --frame renders one"),
            (("render", "--frame", "1", "--loop", "a"), "render: error: --frame renders one"),
            (("render", "--far", "a"), "error: unrecognized arguments: --far"),
            (("summary",), "gstudio summary: error: .*required: NAME"),
            (("clean",), "gstudio clean: error: .*required: NAME"),
            (("clean", "a", "b"), "error: unrecognized arguments: b"),
            (("clean", "-j", "2", "a"), "error: unrecognized arguments: "),
            (("worker",), "gstudio worker: error: .*required: HOST"),
            (("worker", "--frame", "1", "a"), "error: unrecognized arguments: "),
            (("worker", "-j", "2", "clean"), "gstudio worker: error: clean takes no -j"),
            (("worker", "-v", "clean"), "gstudio worker: error: clean takes no -v"),
            (("farm",), "gstudio farm: error: .*required: clean"),
            (("farm", "play"), "gstudio farm: error: argument clean: invalid choice: 'play'"),
        )
        for args, pattern in lines:
            with self.subTest(args=args):
                done = self.run_gstudio(*args)
                self.assertEqual((done.returncode, done.stdout), (2, ""))
                self.assertTrue(done.stderr.startswith("usage: gstudio "), done.stderr)
                self.assertRegex(done.stderr.splitlines()[-1], pattern)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_every_command_has_help(self):
        whole = self.run_gstudio("--help")
        self.assertEqual((whole.returncode, whole.stderr), (0, ""))
        for command, says in (
            ("render", "--farm"),
            ("summary", "NAME"),
            ("clean", "NAME"),
            ("worker", "HOST"),
            ("farm", "clean"),
        ):
            with self.subTest(command=command):
                self.assertRegex(whole.stdout, rf"(?m)^ +{command} +\w")
                done = self.run_gstudio(command, "--help")
                self.assertEqual((done.returncode, done.stderr), (0, ""))
                self.assertTrue(done.stdout.startswith(f"usage: gstudio {command} "))
                self.assertIn(says, done.stdout)

    def test_version(self):
        done = self.run_gstudio("--version")
        self.assertEqual((done.returncode, done.stdout), (0, f"gstudio {version('gstudio')}\n"))

    def test_success_writes_the_movie(self):
        self.write_anim()
        done = self.run_gstudio("render", "spin")
        self.assertEqual((done.returncode, done.stderr), (0, ""))
        self.assertTrue((self.root / "renders/spin/spin_v001.mp4").is_file())
        self.assertIn("8 frames, 8 rendered, 0 skipped", done.stdout)

    def test_the_job_count_may_come_before_or_after_the_name(self):
        self.write_anim()
        for args in (("-j", "4", "spin"), ("spin", "-j", "1")):
            with self.subTest(args=args):
                done = self.run_gstudio("render", *args)
                self.assertEqual((done.returncode, done.stderr), (0, ""))

    def test_environment_reaches_a_declared_parameter(self):
        self.write_project(
            render=f"{self.command} {{GSTUDIO_TEST_OPT}}",
            parameters={"GSTUDIO_TEST_OPT": "default"},
        )
        self.write_anim()
        self.run_gstudio("render", "spin")
        self.run_gstudio("render", "spin", GSTUDIO_TEST_OPT="other")
        values = [call["argv"][2] for call in self.calls()]
        self.assertEqual(values, ["default"] * 8 + ["other"] * 8)

    def test_a_command_that_succeeds_shows_nothing_it_printed(self):
        self.write_anim()
        self.configure_stub(chatter=True)
        for args in (("--frame", "2"), ("-j", "1"), ("-j", "4")):
            with self.subTest(args=args):
                done = self.run_gstudio("render", "spin", *args)
                self.assertEqual((done.returncode, done.stderr), (0, ""))
                self.assertNotIn("stub", done.stdout)

    def test_a_command_that_fails_shows_what_it_printed_then_the_error(self):
        self.write_anim()
        for how, why in (
            ("fail_frames", "the render command exited 3"),
            ("silent_frames", "the render command wrote no renders/spin/frames/spin_f0003.png"),
        ):
            for args in (("--frame", "3"), ("-j", "1")):
                with self.subTest(how=how, args=args):
                    self.configure_stub(chatter=True, **{how: [3]})
                    done = self.run_gstudio("render", "spin", *args)
                    self.assertEqual(done.returncode, 1)
                    self.assertNotIn("stub", done.stdout)
                    self.assertEqual(
                        done.stderr.splitlines(),
                        ["stub says 3", "stub warns 3", f"gstudio: frame 3: {why}"],
                    )

    def test_a_failure_shown_when_verbose_is_shown_once(self):
        self.write_anim()
        self.configure_stub(chatter=True, fail_frames=[3])
        done = self.run_gstudio("render", "spin", "--frame", "3", "--verbose")
        self.assertEqual(done.stdout.splitlines(), ["stub says 3"])
        self.assertEqual(
            done.stderr.splitlines(),
            ["stub warns 3", "gstudio: frame 3: the render command exited 3"],
        )

    def test_a_failure_shows_output_that_is_not_text(self):
        self.write_project(render=r"printf 'odd \377 end'; exit 5; : {input} {output}")
        self.write_anim()
        done = self.run_gstudio("render", "spin")
        self.assertEqual(
            done.stderr.splitlines(),
            ["odd \ufffd end", "gstudio: frame 1: the render command exited 5"],
        )

    def test_verbose_passes_the_command_output_through_in_order(self):
        self.write_anim()
        self.configure_stub(chatter=True)
        done = self.run_gstudio("render", "-v", "-j", "1", "spin")
        self.assertEqual(done.returncode, 0, done.stderr)
        lines = done.stdout.splitlines()
        self.assertEqual(lines[1], "stub says 1")
        self.assertRegex(lines[2], r"^frame 1  1/8 done  ")
        self.assertEqual(lines[3], "stub says 2")
        self.assertEqual(done.stderr.splitlines(), [f"stub warns {n}" for n in range(1, 9)])

    def assert_one_line_error(self, done, pattern):
        self.assertEqual(done.returncode, 1)
        self.assertEqual(len(done.stderr.splitlines()), 1)
        self.assertRegex(done.stderr, pattern)
        self.assertEqual(done.stderr[-1], "\n")

    def test_missing_animation(self):
        self.write_project()
        self.assert_one_line_error(self.run_gstudio("render", "nope"), "^gstudio: no animation")

    def test_missing_gstudio_json(self):
        self.assert_one_line_error(self.run_gstudio("render", "nope"), r"^gstudio: gstudio\.json")

    def test_include_is_a_line_not_a_traceback(self):
        self.write_anim(template='${ROT}\n{% include "x" %}\n')
        done = self.run_gstudio("render", "spin")
        self.assert_one_line_error(done, r"^gstudio: .*anims/spin/shot.ribt:2: .*no loader")
        self.assertNotIn("Traceback", done.stderr)

    def test_syntax_error_names_file_and_line(self):
        self.write_anim(template="${ROT}\n\n${ 1 + }\n")
        self.assert_one_line_error(
            self.run_gstudio("render", "spin"), r"^gstudio: anims/spin/shot.ribt:3: "
        )

    def test_bad_channel_file(self):
        self.write_anim(anim={**ANIM, "fps": 4.5})
        self.assert_one_line_error(self.run_gstudio("render", "spin"), r'^gstudio: .*"fps"')

    def test_failed_command_exits_non_zero_naming_the_frame(self):
        self.write_anim()
        self.configure_stub(fail_frames=[2])
        self.assert_one_line_error(self.run_gstudio("render", "spin"), "^gstudio: frame 2:")

    def test_a_raw_oserror_becomes_one_line(self):
        self.write_anim()
        (self.root / "renders").mkdir()
        (self.root / "renders/spin").write_text("a file, not a directory")
        self.assert_one_line_error(self.run_gstudio("render", "spin"), r"^gstudio: .*renders/spin")

    def test_odd_size(self):
        self.write_anim()
        self.configure_stub(size=(7, 8))
        self.assert_one_line_error(self.run_gstudio("render", "spin"), "7x8 is odd")


if __name__ == "__main__":
    unittest.main()
