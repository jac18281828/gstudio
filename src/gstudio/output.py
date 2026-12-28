"""Keep what a command prints out of the way unless it fails.

usage: with shown_on_failure(verbose) as output:
           subprocess.run(command, stdout=output, stderr=output)

output is a temporary file, or None when verbose, so the command prints to the terminal itself. If
the block raises a GstudioError, everything the command printed goes to stderr, in the order it
came. Interrupted, and any other exception, shows nothing. A child the command left behind may still
be printing, so the file is read without moving the position they share.
"""

import os
import sys
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from typing import IO

from gstudio.errors import GstudioError, Interrupted

CHUNK = 1 << 20


def printed(output: IO[bytes]) -> str:
    number = output.fileno()
    size = os.fstat(number).st_size
    parts = [os.pread(number, min(CHUNK, size - at), at) for at in range(0, size, CHUNK)]
    return b"".join(parts).decode(errors="replace")


@contextmanager
def shown_on_failure(verbose: bool) -> Iterator[IO[bytes] | None]:
    if verbose:
        yield None
        return
    with tempfile.TemporaryFile() as output:
        try:
            yield output
        except Interrupted:
            raise
        except GstudioError:
            if text := printed(output):
                sys.stderr.write(text if text.endswith("\n") else text + "\n")
                sys.stderr.flush()
            raise
