"""Check that what a failed command printed survives a child that is still printing.

usage: uv run python -I -m unittest discover -s tests
"""

import os
import tempfile
import unittest

from gstudio.output import printed


class PrintedTest(unittest.TestCase):
    def test_reading_leaves_the_position_a_child_shares_where_it_was(self):
        text = "first\n" * 200_000
        with tempfile.TemporaryFile() as output:
            output.write(text.encode())
            output.flush()
            os.lseek(output.fileno(), 5, os.SEEK_SET)
            self.assertEqual(printed(output), text)
            self.assertEqual(os.lseek(output.fileno(), 0, os.SEEK_CUR), 5)


if __name__ == "__main__":
    unittest.main()
