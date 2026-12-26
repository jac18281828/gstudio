"""Check what a bare gstudio lists.

usage: uv run python -I -m unittest discover -s tests
"""

import unittest

from support import ANIM, ProjectCase


class ListingTest(ProjectCase):
    def lines(self):
        before = sorted(self.root.rglob("*"))
        done = self.run_gstudio()
        self.assertRegex(done.stdout, r"(?m)^commands:\n(.*\n)* +render +render an animation")
        self.assertEqual((done.returncode, done.stderr), (0, ""))
        self.assertEqual(sorted(self.root.rglob("*")), before)
        self.assertTrue(done.stdout.startswith("usage: gstudio "))
        return done.stdout.rpartition("\n\n")[2].splitlines()

    def test_each_animation_is_a_command_with_its_length(self):
        self.write_anim("walk")
        self.write_anim("spin", anim={**ANIM, "fps": 24, "seconds": 5})
        self.assertEqual(
            self.lines(),
            [
                "this project's animations:",
                "  gstudio render spin  120 frames, 24 fps, 5 s",
                "  gstudio render walk  8 frames, 4 fps, 2 s",
            ],
        )

    def test_a_name_like_an_option_is_listed_as_a_command_that_runs(self):
        self.write_anim("-j")
        self.assertIn("gstudio render -- -j  8 frames", self.lines()[1])
        self.assertEqual(self.run_gstudio("render", "--", "-j").returncode, 0)

    def test_names_line_up(self):
        self.write_anim("a")
        self.write_anim("longer")
        self.assertEqual(
            [line.index("8 frames") for line in self.lines()[1:]],
            [len("  gstudio render longer  ")] * 2,
        )

    def test_a_broken_animation_says_why_and_hides_no_other(self):
        self.write_anim("good")
        self.write_anim("bad", anim={**ANIM, "fps": 0})
        (self.root / "anims/empty").mkdir()
        bad, empty, good = self.lines()[1:]
        self.assertRegex(bad, r"^  gstudio render bad    cannot render: .*anim\.json.*fps")
        self.assertRegex(empty, r"^  gstudio render empty  cannot render: .*anim\.json")
        self.assertIn("8 frames", good)

    def test_a_template_that_fails_on_any_frame_cannot_render(self):
        self.write_anim("late", template="${ROT} ${sqrt(1 - time)}\n")
        self.write_anim("typo", template="${ROT} ${ROTT}\n")
        late, typo = self.lines()[1:]
        self.assertRegex(late, "cannot render: frame 6: ")
        self.assertRegex(typo, "cannot render: frame 1: .*ROTT")

    def test_an_odd_file_neither_ends_the_list_nor_spreads_over_lines(self):
        self.write_anim("deep")
        self.write_anim("good")
        (self.root / "anims/deep/anim.json").write_text("[" * 200000)
        deep, good = self.lines()[1:]
        self.assertIn("cannot render: ", deep)
        self.assertIn("8 frames", good)

    def test_an_unreadable_anims_directory_is_one_line(self):
        self.write_anim("spin")
        anims = self.root / "anims"
        anims.chmod(0)
        self.addCleanup(anims.chmod, 0o755)
        done = self.run_gstudio()
        self.assertRegex(done.stdout, r"(?m)^commands:\n(.*\n)* +render +render an animation")
        self.assertEqual(done.returncode, 1)
        self.assertRegex(done.stderr, r"^gstudio: .*Permission denied.*\n$")

    def test_only_directories_that_can_name_an_animation_are_listed(self):
        self.write_anim("spin")
        (self.root / "anims/.hidden").mkdir()
        (self.root / "anims/two words").mkdir()
        (self.root / "anims/notes").write_text("x")
        self.assertEqual(len(self.lines()), 2)

    def test_a_missing_project_file_is_named(self):
        self.write_anim("spin")
        (self.root / "gstudio.json").unlink()
        self.assertRegex(self.lines()[1], "cannot render: gstudio.json: not found")

    def test_outside_a_project_it_says_where_to_run(self):
        [line] = self.lines()
        self.assertRegex(line, "^no animations here: run gstudio from a project's root")


if __name__ == "__main__":
    unittest.main()
