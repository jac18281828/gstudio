import unittest

from support import ProjectCase

from gstudio.errors import GstudioError


class CleanCase(ProjectCase):
    def plant(self, *paths, text="x"):
        for path in paths:
            target = self.root / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text)

    def files(self):
        return sorted(
            str(path.relative_to(self.root))
            for path in self.root.rglob("*")
            if path.is_file() or path.is_symlink()
        )

    def clean(self, name="spin"):
        done = self.run_gstudio("clean", name)
        self.assertEqual((done.returncode, done.stderr), (0, ""), done.stdout)
        return done

    def interrupted_render(self):
        self.write_anim()
        self.render()
        self.write_anim(template="Format 100 100 1\nRotate ${ROT} 1 0 0\n")
        self.configure_stub(fail_frames=[3])
        with self.assertRaises(GstudioError):
            self.render()
        self.configure_stub()
        self.plant("renders/spin/.spin_v002.partial.mp4")


class RemovalTest(CleanCase):
    def test_removes_every_record_command_record_pending_rib_png_and_partial_movie(self):
        self.interrupted_render()
        names = self.files()
        self.assertIn("build/frames/spin_f0003.pending.rib", names)
        self.assertIn("build/frames/spin_f0002.cmd", names)
        self.assertIn("renders/spin/.spin_v002.partial.mp4", names)
        self.assertEqual(self.clean().stdout, "spin: removed 31 files\n")
        self.assertEqual(
            self.files(),
            [
                "anims/spin/anim.json",
                "anims/spin/shot.ribt",
                "gstudio.json",
                "renders/spin/spin_v001.mp4",
            ],
        )

    def test_the_next_render_renders_every_frame(self):
        self.interrupted_render()
        self.clean()
        before = len(self.calls())
        self.render()
        self.assertEqual(self.frame_numbers(self.calls()[before:]), list(range(1, 9)))

    def test_a_symlink_is_removed_and_its_target_stays(self):
        self.plant("keep.txt")
        (self.root / "build/frames").mkdir(parents=True)
        (self.root / "build/frames/spin_f0001.rib").symlink_to(self.root / "keep.txt")
        (self.root / "build/frames/spin_f0002.rib").symlink_to(self.root / "dangling")
        self.assertEqual(self.clean().stdout, "spin: removed 2 files\n")
        self.assertEqual(self.files(), ["keep.txt"])

    def test_a_directory_of_a_matching_name_stays(self):
        self.plant("build/frames/spin_f0009.rib/inner", "renders/spin/frames/spin_f0009.png/inner")
        self.assertEqual(self.clean().stdout, "spin: removed 0 files\n")
        self.assertEqual(len(self.files()), 2)

    def test_removes_nothing_when_nothing_exists_and_creates_nothing(self):
        self.assertEqual(self.clean().stdout, "spin: removed 0 files\n")
        self.assertEqual(self.files(), [])
        self.assertFalse((self.root / "build").exists())
        self.assertFalse((self.root / "renders").exists())

    def test_one_file_is_counted_in_the_plural_form(self):
        self.plant("build/frames/spin_f0001.rib")
        self.assertEqual(self.clean().stdout, "spin: removed 1 files\n")


class WholeNameTest(CleanCase):
    def test_other_animations_and_lookalikes_stay(self):
        stay = [
            "build/frames/spin_x_f0001.rib",
            "build/frames/spin_x_f0001.pending.rib",
            "build/frames/spi_f0001.rib",
            "build/frames/xspin_f0001.rib",
            "build/frames/spin_f.rib",
            "build/frames/spin_f0001.rib.bak",
            "build/frames/spin_f0001x.rib",
            "build/frames/spin_f0001.pending.pending.rib",
            "build/frames/spin_f0001.png",
            "build/frames/spin_x_f0001.cmd",
            "build/frames/spi_f0001.cmd",
            "build/frames/xspin_f0001.cmd",
            "build/frames/spin_f.cmd",
            "build/frames/spin_f0001.cmd.bak",
            "build/frames/spin_f0001x.cmd",
            "build/frames/spin_f0001.pending.cmd",
            "build/frames/spin_f0001.cmd.cmd",
            "build/frames/spin_f٠٠١.rib",
            "renders/spin_x/frames/spin_x_f0001.png",
            "renders/spi/frames/spi_f0001.png",
            "renders/spin/frames/xspin_f0001.png",
            "renders/spin/frames/spin_f0001.png.tmp",
            "renders/spin/frames/spin_f0001.jpg",
            "renders/spin/frames/spin_f.png",
            "renders/spin/frames/spin_f0001.rib",
            "renders/spin/frames/notes.txt",
            "renders/spin/.spin_v001.mp4",
            "renders/spin/spin_v001.partial.mp4",
            "renders/spin/.spin_v.partial.mp4",
            "renders/spin/.spin_v001.partial.mp4.bak",
            "renders/spin/.spin_v001.partial.avif.bak",
            "renders/spin/.spin_v001.partial.webm",
            "renders/spin/spin_v001.avif",
            "renders/spin/.xspin_v001.partial.mp4",
            "renders/spin/frames/.spin_v001.partial.mp4",
            "renders/spin_x/.spin_x_v001.partial.mp4",
            "renders/spi/.spi_v001.partial.mp4",
            "build/.spin_v001.partial.mp4",
            "spin_f0001.rib",
        ]
        self.plant(*stay)
        self.plant(
            "build/frames/spin_f0001.rib",
            "build/frames/spin_f0001.pending.rib",
            "build/frames/spin_f0001.cmd",
            "renders/spin/frames/spin_f0001.png",
            "renders/spin/.spin_v001.partial.mp4",
            "renders/spin/.spin_v001.partial.avif",
        )
        self.assertEqual(self.clean().stdout, "spin: removed 6 files\n")
        self.assertEqual(self.files(), sorted(stay))


class WidthTest(CleanCase):
    def test_a_frame_of_any_width_is_stale(self):
        self.plant(
            "build/frames/spin_f1.rib",
            "build/frames/spin_f00001.rib",
            "build/frames/spin_f000001.pending.rib",
            "build/frames/spin_f1.cmd",
            "build/frames/spin_f00001.cmd",
            "build/frames/spin_f000001.cmd",
            "renders/spin/frames/spin_f1.png",
            "renders/spin/frames/spin_f00001.png",
            "renders/spin/frames/spin_f0001.png",
        )
        self.assertEqual(self.clean().stdout, "spin: removed 9 files\n")
        self.assertEqual(self.files(), [])


class MoviesTest(CleanCase):
    def test_every_movie_version_stays(self):
        self.write_anim()
        self.render()
        self.render()
        self.assertEqual(self.clean().stdout, "spin: removed 32 files\n")
        self.assertEqual(
            self.files(),
            [
                "anims/spin/anim.json",
                "anims/spin/shot.ribt",
                "gstudio.json",
                "renders/spin/spin_v001.mp4",
                "renders/spin/spin_v002.mp4",
            ],
        )


class FramesDirectoryTest(CleanCase):
    def test_an_emptied_directory_is_removed_and_the_movie_directory_stays(self):
        self.plant("renders/spin/frames/spin_f0001.png", "renders/spin/spin_v001.mp4")
        self.clean()
        self.assertFalse((self.root / "renders/spin/frames").exists())
        self.assertTrue((self.root / "renders/spin").is_dir())

    def test_an_already_empty_directory_is_removed(self):
        (self.root / "renders/spin/frames").mkdir(parents=True)
        self.clean()
        self.assertFalse((self.root / "renders/spin/frames").exists())

    def test_a_directory_holding_another_file_stays_with_it(self):
        self.plant("renders/spin/frames/spin_f0001.png", "renders/spin/frames/notes.txt")
        self.clean()
        self.assertEqual(self.files(), ["renders/spin/frames/notes.txt"])

    def test_a_symlinked_empty_directory_stays(self):
        (self.root / "renders/spin").mkdir(parents=True)
        (self.root / "elsewhere").mkdir()
        (self.root / "renders/spin/frames").symlink_to(self.root / "elsewhere")
        self.clean()
        self.assertTrue((self.root / "renders/spin/frames").is_symlink())

    def test_the_shared_record_directory_stays(self):
        self.plant("build/frames/spin_f0001.rib")
        self.clean()
        self.assertTrue((self.root / "build/frames").is_dir())


class NameRuleTest(CleanCase):
    def test_a_bad_name_removes_nothing_and_fails(self):
        self.plant("x_f0001.rib", "build/x_f0001.rib", "build/frames/spin_f0001.rib")
        before = self.files()
        for name in ("../x", "..", "a/b", "spin x", "", "build/frames/spin"):
            with self.subTest(name=name):
                done = self.run_gstudio("clean", name)
                self.assertEqual(done.returncode, 1)
                self.assertEqual(done.stdout, "")
                self.assertEqual(
                    done.stderr,
                    f'gstudio: "{name}" is not an animation name: use letters, digits, _ and -\n',
                )
                self.assertEqual(self.files(), before)

    def test_the_error_text_is_the_render_error_text(self):
        clean = self.run_gstudio("clean", "../x").stderr
        render = self.run_gstudio("render", "../x").stderr
        self.assertEqual(clean, render)


class NoAnimationTest(CleanCase):
    def test_a_deleted_animation_is_cleaned_up_after(self):
        self.write_anim()
        self.render()
        for path in (self.root / "anims" / "spin").iterdir():
            path.unlink()
        (self.root / "anims" / "spin").rmdir()
        self.assertEqual(self.clean().stdout, "spin: removed 32 files\n")
        self.assertEqual(self.files(), ["gstudio.json", "renders/spin/spin_v001.mp4"])


class OutputTest(CleanCase):
    def test_a_failed_removal_names_the_path_and_stops(self):
        self.plant("build/frames/spin_f0001.rib", "renders/spin/frames/spin_f0001.png")
        locked = self.root / "build" / "frames"
        locked.chmod(0o500)
        self.addCleanup(locked.chmod, 0o700)
        done = self.run_gstudio("clean", "spin")
        self.assertEqual(done.returncode, 1)
        self.assertRegex(done.stderr, r"^gstudio: cannot remove build/frames/spin_f0001\.rib: ")
        self.assertEqual(len(done.stderr.splitlines()), 1)
        self.assertEqual(done.stdout, "")
        self.assertTrue((self.root / "renders/spin/frames/spin_f0001.png").exists())

    def test_environment_variables_play_no_part(self):
        self.plant("build/frames/spin_f0001.rib")
        done = self.run_gstudio("clean", "spin", GSTUDIO_TEST_OPT="none")
        self.assertEqual((done.returncode, done.stdout), (0, "spin: removed 1 files\n"))


class NoProjectFileTest(CleanCase):
    def test_clean_needs_no_gstudio_json(self):
        self.write_anim()
        self.render()
        (self.root / "gstudio.json").unlink()
        self.assertEqual(self.clean().stdout, "spin: removed 32 files\n")

    def test_clean_ignores_an_invalid_gstudio_json(self):
        self.write_anim()
        self.render()
        self.write_config("{not json")
        self.assertEqual(self.clean().stdout, "spin: removed 32 files\n")


if __name__ == "__main__":
    unittest.main()
