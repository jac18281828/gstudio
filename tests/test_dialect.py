import tempfile
import unittest
from pathlib import Path

from gstudio.animation import Animation, lerp
from gstudio.dialect import ShotTemplate
from gstudio.errors import GstudioError


def compile_source(source):
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "shot.ribt"
        path.write_text(source)
        (Path(tmp) / "other.ribt").write_text("INCLUDED\n")
        return ShotTemplate(path, "anims/x/shot.ribt")


def render(source, **context):
    return compile_source(source).render(context)


class SubstitutionTest(unittest.TestCase):
    def test_plain_substitution(self):
        self.assertEqual(render("Rotate ${ANGLE} 0 1 0\n", ANGLE=30), "Rotate 30 0 1 0\n")

    def test_expression(self):
        self.assertEqual(
            render("T ${ lerp(0, 10, time / seconds) } 0\n", time=1, seconds=4, lerp=lerp),
            "T 2.5 0\n",
        )

    def test_dict_literal_inside_a_value(self):
        self.assertEqual(render("${ {'a': 7}['a'] }"), "7")

    def test_jinja_braces_are_not_a_delimiter(self):
        self.assertEqual(render("{{ NAME }} ${NAME}", NAME=5), "{{ NAME }} 5")

    def test_color_triple(self):
        self.assertEqual(render("[${r} 0.5 0.5]", r=1), "[1 0.5 0.5]")

    def test_trailing_newline_is_kept(self):
        self.assertEqual(render("a\n\n"), "a\n\n")


def animation_context():
    return Animation(fps=1, seconds=1, frames=1, channels={}).context(1)


def render_with_math(source):
    return compile_source(source).render(animation_context())


class MathTest(unittest.TestCase):
    def test_each_name_renders_its_value_at_a_known_point(self):
        known = {
            "sin(0.5)": "0.479425538604",
            "cos(0.5)": "0.87758256189",
            "tan(0.5)": "0.546302489844",
            "asin(0.5)": "0.523598775598",
            "acos(0.25)": "1.31811607165",
            "atan(0.5)": "0.463647609001",
            "atan2(2, 1)": "1.10714871779",
            "sqrt(2)": "1.41421356237",
            "hypot(3, 4)": "5",
            "radians(90)": "1.57079632679",
            "degrees(1)": "57.2957795131",
            "pi": "3.14159265359",
        }
        for expression, text in known.items():
            with self.subTest(expression=expression):
                self.assertEqual(render_with_math(f"${{ {expression} }}"), text)

    def test_angles_are_radians(self):
        self.assertEqual(render_with_math("${ sin(pi / 6) }"), "0.5")
        self.assertEqual(render_with_math("${ degrees(atan2(1, 1)) }"), "45")

    def test_a_rotation_converts_for_rib(self):
        source = "Rotate ${ degrees(atan2(dz, dx)) } 0 1 0\n"
        context = {**animation_context(), "dx": 0, "dz": 2}
        self.assertEqual(compile_source(source).render(context), "Rotate 90 0 1 0\n")

    def test_a_math_error_names_the_line(self):
        with self.assertRaisesRegex(GstudioError, r"anims/x/shot.ribt:2: math domain error"):
            render_with_math("a\n${ sqrt(-1) }\n")


class StatementTest(unittest.TestCase):
    def test_false_if_drops_its_lines(self):
        source = "a\n% if time < 2.5\nb\n% endif\nc\n"
        self.assertEqual(render(source, time=1), "a\nb\nc\n")
        self.assertEqual(render(source, time=3), "a\nc\n")

    def test_chained_comparison(self):
        self.assertEqual(render("% if 1 <= time < 3\nx\n% endif\n", time=2), "x\n")

    def test_indented_line_statement_and_for(self):
        self.assertEqual(render("  % for i in range(2)\nL ${i}\n  % endfor\n"), "L 0\nL 1\n")

    def test_rib_comments_pass_through(self):
        source = "# one\n## two ${ value }\n##Shot\n"
        self.assertEqual(render(source, value=3), "# one\n## two 3\n##Shot\n")
        self.assertEqual(render("# plain\n## plain 2\n"), "# plain\n## plain 2\n")

    def test_template_comment_vanishes(self):
        self.assertEqual(render("a{# note #}b\n"), "ab\n")


class StrictnessTest(unittest.TestCase):
    def test_undefined_name_is_an_error_naming_the_line(self):
        with self.assertRaisesRegex(GstudioError, r"anims/x/shot.ribt:2: 'typo' is undefined"):
            render("a\n${ typo }\n")

    def test_sandbox_blocks_python_internals(self):
        with self.assertRaisesRegex(GstudioError, "anims/x/shot.ribt:1: .*unsafe"):
            render("${ ''.__class__.__mro__ }")

    def test_include_is_an_error(self):
        with self.assertRaisesRegex(GstudioError, "anims/x/shot.ribt:2: no loader"):
            render('a\n{% include "other.ribt" %}\n')

    def test_syntax_error_names_file_and_line(self):
        with self.assertRaisesRegex(GstudioError, "anims/x/shot.ribt:2: "):
            compile_source("a\n${ 1 + }\n")

    def test_names_lists_what_the_template_reads(self):
        self.assertEqual(compile_source("${ a + b }\n% if c\n% endif\n").names(), {"a", "b", "c"})


class WhitespaceControlTest(unittest.TestCase):
    def test_leading_dash_is_an_error_naming_the_line(self):
        with self.assertRaisesRegex(GstudioError, r"anims/x/shot.ribt:2: .*\$\{-"):
            compile_source("a\nTranslate ${-X} 0 0\n")

    def test_trailing_dash_is_an_error_naming_the_line(self):
        with self.assertRaisesRegex(GstudioError, "anims/x/shot.ribt:3: .*-}"):
            compile_source("a\nb\nTranslate ${X-} 0 0\n")

    def test_the_line_is_counted_as_jinja2_counts_it(self):
        with self.assertRaisesRegex(GstudioError, r"anims/x/shot.ribt:2: .*\$\{-"):
            compile_source("a\fb\nTranslate ${-X} 0 0\n")

    def test_a_negative_is_written_with_spaces(self):
        self.assertEqual(render("Translate ${ -X } 0 0\n", X=5), "Translate -5 0 0\n")
        self.assertEqual(render("[${ - X } ${ 1 - X }]", X=5), "[-5 -4]")


class FormattingTest(unittest.TestCase):
    def test_no_exponent(self):
        self.assertEqual(render("${ v }", v=1e-05), "0.00001")
        self.assertEqual(render("${ v }", v=1e20), "100000000000000000000")

    def test_float_noise_is_rounded(self):
        self.assertEqual(render("${ 0.1 + 0.2 }"), "0.3")

    def test_whole_numbers(self):
        self.assertEqual(render("${ v }", v=357.0), "357")
        self.assertEqual(render("${ v }", v=357), "357")
        self.assertEqual(render("${ v }", v=-0.0), "0")

    def test_precision_survives(self):
        self.assertEqual(render("${ v }", v=123.456789), "123.456789")

    def test_strings_pass_through(self):
        self.assertEqual(render('"${ s }"', s="a.rib"), '"a.rib"')

    def test_nan_and_inf_are_errors(self):
        for value in (float("nan"), float("inf"), float("-inf")):
            with self.assertRaisesRegex(GstudioError, "not a number RIB can hold"):
                render("${ v }", v=value)


if __name__ == "__main__":
    unittest.main()
