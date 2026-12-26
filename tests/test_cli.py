import unittest

from support import ANIM, ProjectCase


class CommandLineTest(ProjectCase):
    def test_usage_for_any_other_command_line(self):
        lines = (
            ("render",),
            ("render", "a", "b"),
            ("clean",),
            ("clean", "a", "b"),
            ("play", "a"),
            ("--help",),
            ("render", "-j", "a"),
            ("render", "a", "-j"),
            ("render", "-j", "0", "a"),
            ("render", "-j", "5", "a"),
            ("render", "-j", "two", "a"),
            ("clean", "-j", "2", "a"),
            ("summary",),
            ("render", "a", "--frame"),
            ("render", "--frame", "0", "a"),
            ("render", "--frame", "x", "a"),
            ("render", "--frame", "1", "-j", "2", "a"),
            ("render", "--frame", "1", "--farm", "a"),
            ("clean", "--farm", "a"),
            ("worker",),
            ("worker", "--frame", "1", "a"),
        )
        for args in lines:
            with self.subTest(args=args):
                done = self.run_gstudio(*args)
                self.assertEqual(done.returncode, 2)
                self.assertEqual(
                    done.stderr,
                    "usage: gstudio render [-j 1-4] [--farm] NAME | "
                    "gstudio render --frame N NAME | gstudio summary|clean NAME | "
                    "gstudio worker [-j 1-4] HOST | gstudio worker clean\n",
                )
                self.assertEqual(done.stdout, "")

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

    def test_the_command_output_passes_through_in_order(self):
        self.write_anim()
        self.configure_stub(chatter=True)
        done = self.run_gstudio("render", "-j", "1", "spin")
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
