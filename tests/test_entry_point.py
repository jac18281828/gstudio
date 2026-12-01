import unittest
from importlib.metadata import entry_points


class EntryPointTest(unittest.TestCase):
    def test_gstudio_command_resolves_to_a_callable(self):
        (command,) = entry_points(group="console_scripts", name="gstudio")
        self.assertEqual(command.value, "gstudio:main")
        self.assertTrue(callable(command.load()))


if __name__ == "__main__":
    unittest.main()
