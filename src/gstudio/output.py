"""Keep what a command prints out of the way unless it fails.

usage: with shown_on_failure(verbose, failure) as output:
           subprocess.run(command, stdout=output, stderr=output)

output is a temporary file, or None when verbose, so the command prints to the terminal itself. If
the block raises failure, everything the command printed goes to stderr, in the order it came. Any
other exception, such as an interrupt, shows nothing.
"""

import sys
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from typing import IO


@contextmanager
def shown_on_failure(verbose: bool, failure: type[Exception]) -> Iterator[IO[bytes] | None]:
    if verbose:
        yield None
        return
    with tempfile.TemporaryFile() as output:
        try:
            yield output
        except failure:
            output.seek(0)
            if text := output.read().decode(errors="replace"):
                sys.stderr.write(text if text.endswith("\n") else text + "\n")
                sys.stderr.flush()
            raise
