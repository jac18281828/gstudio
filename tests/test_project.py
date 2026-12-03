import json
import unittest
from pathlib import Path

from support import ProjectCase

from gstudio.errors import GstudioError
from gstudio.project import Placeholder, load_project

RENDER = "stub {input} {output}"


def config(**changes):
    base = {"render": RENDER, "template": "shot.ribt"}
    base.update(changes)
    return {key: value for key, value in base.items() if value is not None}


class ConfigurationErrorTest(ProjectCase):
    def assert_refused(self, text, pattern):
        self.write_anim()
        self.write_config(text if isinstance(text, str) else json.dumps(text))
        done = self.run_gstudio("render", "spin")
        self.assertEqual(done.returncode, 1, done.stdout)
        self.assertEqual(len(done.stderr.splitlines()), 1, done.stderr)
        self.assertRegex(done.stderr, rf"^gstudio: gstudio\.json: .*{pattern}")
        self.assertEqual(done.stdout, "")
        self.assertEqual(self.calls(), [])
        self.assertFalse((self.root / "renders").exists())

    def test_no_gstudio_json(self):
        self.write_anim()
        (self.root / "gstudio.json").unlink()
        done = self.run_gstudio("render", "spin")
        self.assertEqual(done.returncode, 1)
        self.assertRegex(done.stderr, r"^gstudio: gstudio\.json: not found")
        self.assertEqual(len(done.stderr.splitlines()), 1)
        self.assertEqual(self.calls(), [])

    def test_invalid_json(self):
        self.assert_refused("{not json", "Expecting")

    def test_not_an_object(self):
        for text in ("[]", '"render"', "3", "null"):
            with self.subTest(text=text):
                self.assert_refused(text, "JSON object")

    def test_unknown_key(self):
        self.assert_refused(config(renderer="x"), '"renderer"')

    def test_render_missing_or_blank_or_not_a_string(self):
        for value in (None, "", "  \t", 3, ["a"]):
            with self.subTest(render=value):
                self.assert_refused(config(render=value), '"render"')

    def test_template_missing_blank_or_not_one_path_component(self):
        for value in (
            None,
            "",
            "  ",
            3,
            "a/b",
            "/shot.ribt",
            "../shot.ribt",
            "..",
            ".",
            "a/",
            "a\0b",
        ):
            with self.subTest(template=value):
                self.assert_refused(config(template=value), '"template"')

    def test_parameters_not_an_object(self):
        for value in ([], "A", 3):
            with self.subTest(parameters=value):
                self.assert_refused(config(parameters=value), '"parameters"')

    def test_parameter_name_breaks_the_pattern(self):
        for name in ("lower", "1A", "_A", "A-B", "A B", "", "Ab", "É"):
            with self.subTest(name=name):
                self.assert_refused(
                    config(render=f"{RENDER} {{{name}}}", parameters={name: "x"}), "does not match"
                )

    def test_parameter_default_is_not_a_string(self):
        for value in (1, None, True, ["a"], {"a": "b"}):
            with self.subTest(default=value):
                self.assert_refused(
                    config(render=RENDER + " {AA}", parameters={"AA": value}), '"AA"'
                )

    def test_unused_parameter(self):
        self.assert_refused(config(parameters={"AA": "x"}), r'"AA".*never used')

    def test_unknown_placeholder_names_the_placeholder(self):
        self.assert_refused(config(render=RENDER + " {path}"), r"unknown placeholder \{path\}")

    def test_lone_braces(self):
        self.assert_refused(config(render=RENDER + " {"), r'"\{" at column')
        self.assert_refused(config(render=RENDER + " }"), r'"\}" at column')

    def test_every_check_runs_before_the_first_frame(self):
        self.assert_refused(config(render=RENDER + " {frame} {nope}"), "nope")


class LoadProjectTest(ProjectCase):
    def test_fields(self):
        self.write_config(config(render="r {input} {A_1}", parameters={"A_1": "d"}))
        project = load_project(self.root, {})
        self.assertEqual(project.template, "shot.ribt")
        self.assertEqual(project.parameters, {"A_1": "d"})
        self.assertEqual(project.command, ("r ", Placeholder("input"), " ", Placeholder("A_1")))

    def test_environment_replaces_a_default_and_nothing_else(self):
        self.write_config(config(render="r {A}", parameters={"A": "d"}))
        self.assertEqual(load_project(self.root, {"A": "e", "B": "f"}).parameters, {"A": "e"})
        self.assertEqual(load_project(self.root, {"A": ""}).parameters, {"A": ""})

    def test_expansion_quotes_every_value(self):
        self.write_config(config(render="r {input} {name} {frame} {A}", parameters={"A": "d"}))
        project = load_project(self.root, {"A": "a b'c"})
        line = project.command_line(Path("in put"), Path("out"), 7, "x$y")
        self.assertEqual(line, "r 'in put' 'x$y' 7 'a b'\"'\"'c'")

    def test_an_error_is_a_gstudio_error(self):
        self.write_config("[]")
        with self.assertRaises(GstudioError):
            load_project(self.root, {})


if __name__ == "__main__":
    unittest.main()
