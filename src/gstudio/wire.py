"""The signed channel between gstudio render --farm and gstudio worker, and the key they share.

usage: open_channel(socket, key, RENDER or WORKER, hello), then send(message) and receive()

Each end sends a random nonce, and each direction signs with its own key, an HMAC-SHA256 of the
shared key and both nonces. Every message carries its number and two tags, one over its size and one
over its bytes, so a message that is forged, altered, repeated, reordered or sent back to its sender
is refused. Nothing is encrypted. A message is a JSON object or plain bytes, never a pickle.

No wait is unbounded: an end that stops sending or reading for SILENCE seconds is lost.
"""

import hmac
import json
import os
import re
import secrets
import socket
from collections.abc import Mapping
from pathlib import Path

from gstudio.errors import GstudioError

MAGIC = b"gstudio farm "
GREETING = MAGIC + b"2\n"
NONCE = 32
TAG = 32
CHUNK = 1 << 20
RENDER = b"render"
WORKER = b"worker"
DEFAULT_PORT = 47810
BEAT = 5.0
SILENCE = 20.0
PATIENCE = 600.0
KEY = re.compile(r"[A-Za-z0-9_-]{16,}")


class Lost(Exception):
    """The other end went away, stopped answering or broke the protocol."""


class WrongKey(Lost):
    """The other end does not hold the key."""


def host_name() -> str:
    return socket.gethostname().split(".")[0]


def farm_port(environ: Mapping[str, str]) -> int:
    text = environ.get("GSTUDIO_FARM_PORT", str(DEFAULT_PORT))
    if not re.fullmatch(r"[1-9][0-9]{0,4}", text) or int(text) > 65535:
        raise GstudioError(f'GSTUDIO_FARM_PORT: "{text}" is not a port')
    return int(text)


def key_path(environ: Mapping[str, str]) -> Path:
    return Path(environ.get("HOME") or Path.home()) / ".config" / "gstudio" / "farm.key"


def check_key(text: str, source: str) -> bytes:
    if not KEY.fullmatch(text):
        raise GstudioError(f"{source}: not a farm key")
    return text.encode()


def read_key(environ: Mapping[str, str]) -> bytes | None:
    path = key_path(environ)
    return check_key(path.read_text().strip(), str(path)) if path.is_file() else None


def save_key(environ: Mapping[str, str], key: bytes) -> None:
    path = key_path(environ)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "wb") as f:
        f.write(key + b"\n")


def new_key() -> bytes:
    return secrets.token_hex(12).encode()


def refuse_constant(name: str):
    raise ValueError(f"{name} is not a number")


class Channel:
    def __init__(self, connection: socket.socket):
        self.connection = connection
        self.sending = self.receiving = b""
        self.sent = self.received = 0
        self.peer: dict = {}

    def __enter__(self) -> "Channel":
        return self

    def __exit__(self, *_) -> None:
        self.close()

    def close(self) -> None:
        self.connection.close()

    def write(self, data: bytes) -> None:
        view = memoryview(data)
        try:
            self.connection.settimeout(SILENCE)
            while view:
                view = view[self.connection.send(view[:CHUNK]) :]
        except TimeoutError as error:
            raise Lost(f"read nothing for {SILENCE:.0f} s") from error
        except OSError as error:
            raise Lost(error.strerror or "connection closed") from error

    def read(self, size: int, patience: float | None = None) -> bytes:
        data = bytearray()
        limit = patience or SILENCE
        try:
            while len(data) < size:
                self.connection.settimeout(limit)
                part = self.connection.recv(min(CHUNK, size - len(data)))
                if not part:
                    raise Lost("connection closed")
                data += part
                limit = SILENCE
        except TimeoutError as error:
            raise Lost(f"silent for {limit:.0f} s") from error
        except OSError as error:
            raise Lost(error.strerror or "connection closed") from error
        return bytes(data)

    def tag(self, key: bytes, number: int, part: bytes, data: bytes) -> bytes:
        signer = hmac.new(key, number.to_bytes(8) + part, "sha256")
        signer.update(data)
        return signer.digest()

    def send_bytes(self, data: bytes) -> None:
        size = len(data).to_bytes(8)
        head = size + self.tag(self.sending, self.sent, b"size", size)
        self.write(head)
        self.write(data)
        self.write(self.tag(self.sending, self.sent, b"data", data))
        self.sent += 1

    def verify(self, part: bytes, data: bytes, tag: bytes) -> None:
        if not hmac.compare_digest(self.tag(self.receiving, self.received, part, data), tag):
            if self.received == 0:
                raise WrongKey("it holds another key")
            raise Lost("sent a message with a bad signature")

    def receive_bytes(self, patience: float | None = None) -> bytes:
        head = self.read(8 + TAG, patience)
        self.verify(b"size", head[:8], head[8:])
        data = self.read(int.from_bytes(head[:8]))
        self.verify(b"data", data, self.read(TAG))
        self.received += 1
        return data

    def send(self, message: dict) -> None:
        self.send_bytes(json.dumps(message, allow_nan=False).encode())

    def receive(self, patience: float | None = None) -> dict:
        try:
            message = json.loads(self.receive_bytes(patience), parse_constant=refuse_constant)
        except ValueError as error:
            raise Lost("sent a message that is not JSON") from error
        if not isinstance(message, dict):
            raise Lost("sent a message that is not an object")
        return message


def open_channel(connection: socket.socket, key: bytes, role: bytes, hello: dict) -> Channel:
    channel = Channel(connection)
    mine = secrets.token_bytes(NONCE)
    channel.write(GREETING + mine)
    greeting = channel.read(len(GREETING))
    if greeting != GREETING:
        if greeting.startswith(MAGIC):
            raise GstudioError("the other end runs another version of gstudio")
        raise Lost("it is not gstudio")
    theirs = channel.read(NONCE)
    nonces = mine + theirs if role == RENDER else theirs + mine
    keys = {side: hmac.digest(key, side + nonces, "sha256") for side in (RENDER, WORKER)}
    channel.sending = keys[role]
    channel.receiving = keys[WORKER if role == RENDER else RENDER]
    channel.send(hello)
    channel.peer = channel.receive()
    return channel
