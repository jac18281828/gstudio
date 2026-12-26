"""What gstudio render --farm and gstudio worker share: the key, the port and the messages.

usage: send(connection, message), receive(connection, seconds), farm_key(environ)

A message is a JSON object, sent as bytes and never pickled. Both ends prove they hold the key when
they connect; nothing after that is encrypted.
"""

import json
import os
import re
import secrets
import socket
from collections.abc import Mapping
from multiprocessing.connection import Connection
from pathlib import Path

from gstudio.errors import GstudioError

PROTOCOL = 1
DEFAULT_PORT = 47810
BEAT = 5.0
SILENCE = 20.0
KEY = re.compile(r"[A-Za-z0-9_-]{16,}")


class Lost(Exception):
    """The other end went away or stopped answering."""


def host_name() -> str:
    return socket.gethostname().split(".")[0]


def farm_port(environ: Mapping[str, str]) -> int:
    text = environ.get("GSTUDIO_FARM_PORT", str(DEFAULT_PORT))
    if not re.fullmatch(r"[1-9][0-9]{0,4}", text) or int(text) > 65535:
        raise GstudioError(f'GSTUDIO_FARM_PORT: "{text}" is not a port')
    return int(text)


def key_path(environ: Mapping[str, str]) -> Path:
    return Path(environ.get("HOME") or Path.home()) / ".config" / "gstudio" / "farm.key"


def read_key(environ: Mapping[str, str]) -> bytes | None:
    path = key_path(environ)
    if not path.is_file():
        return None
    text = path.read_text().strip()
    if not KEY.fullmatch(text):
        raise GstudioError(f"{path}: not a farm key; delete it to start over")
    return text.encode()


def save_key(environ: Mapping[str, str], text: str) -> bytes:
    if not KEY.fullmatch(text):
        raise GstudioError("that is not a farm key")
    path = key_path(environ)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f:
        f.write(text + "\n")
    return text.encode()


def new_key() -> str:
    return secrets.token_hex(12)


def send(connection: Connection, message: dict) -> None:
    send_bytes(connection, json.dumps(message).encode())


def send_bytes(connection: Connection, data: bytes) -> None:
    try:
        connection.send_bytes(data)
    except (OSError, ValueError) as error:
        raise Lost(str(error)) from error


def receive_bytes(connection: Connection, seconds: float = SILENCE) -> bytes:
    try:
        if not connection.poll(seconds):
            raise Lost(f"silent for {seconds:.0f} s")
        return connection.recv_bytes()
    except (OSError, EOFError) as error:
        raise Lost(str(error) or "connection closed") from error


def receive(connection: Connection, seconds: float = SILENCE) -> dict:
    try:
        message = json.loads(receive_bytes(connection, seconds))
    except ValueError as error:
        raise Lost("sent a message that is not JSON") from error
    if not isinstance(message, dict):
        raise Lost("sent a message that is not an object")
    return message
