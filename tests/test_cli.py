import os
import subprocess
import sys
import unittest

from support import ANIM, ProjectCase


class CommandLineTest(ProjectCase):
    def run_gstudio(self, *args, **env):
        base = {key: value for key, value in os.environ.items() if key not in ("GMAN", "RENDERER")}
        return subprocess.run(
            [sys.executable, "-I", "-c", "import sys, gstudio; sys.exit(gstudio.main())", *args],
            cwd=self.root,
            env={**base, "GMAN": str(self.gman), **env},
            capture_output=True,
            text=True,
        )

    def test_usage_for_any_other_command_line(self):
        for args in ((), ("render",), ("render", "a", "b"), ("play", "a"), ("--help",)):
            with self.subTest(args=args):
                done = self.run_gstudio(*args)
                self.assertEqual(done.returncode, 2)
                self.assertEqual(done.stderr, "usage: gstudio render NAME\n")
                self.assertEqual(done.stdout, "")

    def test_success_writes_the_movie(self):
        self.write_anim()
        done = self.run_gstudio("render", "spin")
        self.assertEqual((done.returncode, done.stderr), (0, ""))
        self.assertTrue((self.root / "renders/spin/spin_v001.mp4").is_file())
        self.assertIn("8 frames, 8 rendered, 0 skipped", done.stdout)

    def test_renderer_defaults_to_the_path_tracer_and_env_overrides_it(self):
        self.write_anim()
        self.run_gstudio("render", "spin")
        self.run_gstudio("render", "spin", RENDERER="gmanraytracer")
        renderers = [call["renderer"] for call in self.calls()]
        self.assertEqual(renderers, ["gmanpathtracer"] * 8 + ["gmanraytracer"] * 8)

    def assert_one_line_error(self, done, pattern):
        self.assertEqual(done.returncode, 1)
        self.assertEqual(len(done.stderr.splitlines()), 1)
        self.assertRegex(done.stderr, pattern)
        self.assertEqual(done.stderr[-1], "\n")

    def test_missing_animation(self):
        self.assert_one_line_error(self.run_gstudio("render", "nope"), "^gstudio: no animation")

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

    def test_failed_gman_exits_non_zero_naming_the_frame(self):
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
