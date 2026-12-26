"""Check that a channel refuses what the key did not sign and never waits for ever.

usage: uv run python -I -m unittest discover -s tests
"""

import socket
import threading
import time
import unittest
from unittest import mock

from gstudio import wire
from gstudio.errors import GstudioError
from gstudio.wire import RENDER, WORKER, Channel, Lost, WrongKey, open_channel

KEY = b"0123456789abcdef01234567"


class ChannelTest(unittest.TestCase):
    def sockets(self):
        ends = socket.socketpair()
        for end in ends:
            self.addCleanup(end.close)
        return ends

    def open(self, keys=(KEY, KEY), roles=(RENDER, WORKER)):
        ends = self.sockets()
        results = [None, None]

        def run(at):
            try:
                results[at] = open_channel(ends[at], keys[at], roles[at], {"end": at})
            except Exception as error:
                results[at] = error

        threads = [threading.Thread(target=run, args=(at,)) for at in (0, 1)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(10)
        return results

    def test_messages_and_bytes_cross_both_ways(self):
        render, worker = self.open()
        self.assertEqual((render.peer, worker.peer), ({"end": 1}, {"end": 0}))
        big = bytes(range(256)) * 20000
        sender = threading.Thread(target=worker.send_bytes, args=(big,))
        sender.start()
        self.assertEqual(render.receive_bytes(), big)
        sender.join()
        render.send({"command": "make"})
        self.assertEqual(worker.receive(), {"command": "make"})

    def test_another_key_is_refused_by_both_ends(self):
        for result in self.open(keys=(KEY, b"f" * 24)):
            self.assertIsInstance(result, WrongKey)

    def test_two_workers_reflected_at_each_other_are_refused(self):
        for result in self.open(roles=(WORKER, WORKER)):
            self.assertIsInstance(result, WrongKey)

    def test_a_worker_reflected_at_itself_is_refused(self):
        near, far = self.sockets()

        def echo():
            while data := far.recv(65536):
                far.sendall(data)

        threading.Thread(target=echo, daemon=True).start()
        with self.assertRaises(WrongKey):
            open_channel(near, KEY, WORKER, {"end": 0})

    def record(self, role):
        ends = [self.sockets(), self.sockets()]
        taped = bytearray()

        def carry(source, target, tape):
            while data := source.recv(65536):
                if tape is not None:
                    tape += data
                target.sendall(data)

        other = WORKER if role == RENDER else RENDER
        for source, target, tape in (
            (ends[0][1], ends[1][1], taped),
            (ends[1][1], ends[0][1], None),
        ):
            threading.Thread(target=carry, args=(source, target, tape), daemon=True).start()
        opener = threading.Thread(target=open_channel, args=(ends[1][0], KEY, other, {}))
        opener.start()
        open_channel(ends[0][0], KEY, role, {})
        opener.join(10)
        return bytes(taped)

    def test_one_sessions_messages_are_refused_in_the_next(self):
        for role, victim in ((RENDER, WORKER), (WORKER, RENDER)):
            with self.subTest(replayed=role):
                near, far = self.sockets()
                far.sendall(self.record(role))
                with self.assertRaises(WrongKey):
                    open_channel(near, KEY, victim, {})

    def test_the_wrong_key_is_always_what_both_ends_hear(self):
        for _ in range(300):
            for result in self.open(keys=(KEY, b"f" * 24)):
                self.assertIsInstance(result, WrongKey)

    def tampered(self, change):
        render, worker = self.open()
        near, far = self.sockets()
        genuine, render.connection = render.connection, near
        render.send({"command": "make frame"})
        render.send({"command": "make movie"})
        data = far.recv(65536)
        genuine.sendall(change(data))
        return worker

    def test_an_altered_command_is_refused(self):
        worker = self.tampered(lambda data: data.replace(b"make frame", b"rm -rf /tm"))
        with self.assertRaisesRegex(Lost, "bad signature"):
            worker.receive()

    def test_an_altered_size_is_refused_before_its_bytes_are_read(self):
        worker = self.tampered(lambda data: b"\x7f" + data[1:])
        with self.assertRaisesRegex(Lost, "bad signature"):
            worker.receive()

    def test_a_repeated_command_is_refused(self):
        length = len(b'{"command": "make frame"}') + 8 + 2 * wire.TAG
        worker = self.tampered(lambda data: data[:length] * 2)
        self.assertEqual(worker.receive(), {"command": "make frame"})
        with self.assertRaisesRegex(Lost, "bad signature"):
            worker.receive()

    def test_a_dropped_command_is_noticed(self):
        length = len(b'{"command": "make frame"}') + 8 + 2 * wire.TAG
        worker = self.tampered(lambda data: data[length:])
        with self.assertRaisesRegex(Lost, "bad signature"):
            worker.receive()

    def test_a_message_that_stops_half_way_is_lost(self):
        render, worker = self.open()
        near, far = self.sockets()
        genuine, worker.connection = worker.connection, near
        worker.send_bytes(b"x" * 1000)
        genuine.sendall(far.recv(500))
        started = time.monotonic()
        with mock.patch.object(wire, "SILENCE", 0.3), self.assertRaisesRegex(Lost, "silent"):
            render.receive_bytes()
        self.assertLess(time.monotonic() - started, 5)

    def test_an_end_that_stops_reading_is_lost(self):
        render, _ = self.open()
        with mock.patch.object(wire, "SILENCE", 0.3), self.assertRaisesRegex(Lost, "read nothing"):
            render.send_bytes(b"x" * 20_000_000)

    def test_a_nan_neither_leaves_nor_arrives(self):
        render, worker = self.open()
        with self.assertRaises(ValueError):
            worker.send({"seconds": float("nan")})
        worker.send_bytes(b'{"seconds": NaN}')
        with self.assertRaisesRegex(Lost, "not JSON"):
            render.receive()

    def test_a_stranger_is_told_apart_from_another_version(self):
        for greeting, kind in ((b"gstudio farm 1\n", GstudioError), (b"GET / HTTP/1.1\n", Lost)):
            with self.subTest(greeting=greeting):
                near, far = self.sockets()
                far.sendall(greeting)
                with self.assertRaises(kind):
                    open_channel(near, KEY, RENDER, {})

    def test_a_channel_closes_with_its_context(self):
        near, _ = self.sockets()
        with Channel(near):
            pass
        self.assertEqual(near.fileno(), -1)


if __name__ == "__main__":
    unittest.main()
