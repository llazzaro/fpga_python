import struct
import unittest

from fpga_python.bytecode import Status
from fpga_python.compiler import compile_source
from fpga_python.transport import (
    DONE, OUTPUT, REPLY, RESET, RUN, UPLOAD, Decoder, Frame, ProtocolError, Session,
    encode_frame,
)


class FakePort:
    def __init__(self, reject=None, partial=False, silent=False, done_status=0):
        self.pending = bytearray()
        self.decoder = Decoder()
        self.commands = []
        self.reject = reject
        self.partial = partial
        self.silent = silent
        self.done_status = done_status

    def write(self, raw):
        if self.partial:
            return 1
        for frame in self.decoder.feed(raw):
            self.commands.append(frame)
            if self.silent:
                continue
            status = 8 if frame.kind == self.reject else 0
            self.pending.extend(encode_frame(Frame(REPLY, frame.sequence, bytes((frame.kind, status)))))
            if frame.kind == RUN and status == 0:
                self.pending.extend(encode_frame(Frame(OUTPUT, frame.sequence, struct.pack("<i", -55))))
                self.pending.extend(encode_frame(Frame(DONE, frame.sequence, struct.pack("<BQQ", self.done_status, 141, 301))))
        return len(raw)

    def read(self, count):
        chunk = bytes(self.pending[:count])
        del self.pending[:count]
        return chunk


class FramingTests(unittest.TestCase):
    def test_roundtrip_chunked_and_escaped(self):
        frame = Frame(UPLOAD, 0x7D7E, bytes(range(256)) * 8)
        raw = encode_frame(frame)
        self.assertIn(b"\x7d\x5e", raw)
        decoder = Decoder()
        result = []
        for byte in raw:
            result.extend(decoder.feed(bytes((byte,))))
        self.assertEqual(result, [frame])
        self.assertEqual(decoder.errors, 0)

    def test_corruption_bounded_buffer_and_recovery(self):
        good = encode_frame(Frame(RESET, 1))
        bad_crc = bytearray(good)
        bad_crc[-2] ^= 1
        for raw in (bytes(bad_crc), b"\x7e\x01\x7d\x7e",
                    b"\x7e" + b"x" * 3000 + b"\x7e",
                    b"\x7e\x7d\x00\x7e", b"\x7e\x01\x7e"):
            with self.subTest(raw=raw[:20]):
                decoder = Decoder()
                self.assertEqual(decoder.feed(raw + good), [Frame(RESET, 1)])
                self.assertEqual(decoder.errors, 1)
                self.assertLessEqual(len(decoder.buffer), 2070)
        with self.assertRaises(ProtocolError):
            encode_frame(Frame(UPLOAD, 1, b"x" * 2061))

    def test_host_session_preserves_coalesced_events(self):
        port = FakePort()
        image = compile_source("print(55)").to_bytes()
        result = Session(port).run_image(image)
        self.assertEqual(result.outputs, (-55,))
        self.assertEqual(result.status, Status.HALTED)
        self.assertEqual((result.instructions, result.cycles), (141, 301))
        self.assertEqual([frame.kind for frame in port.commands], [RESET, UPLOAD, RUN])
        self.assertEqual(port.commands[1].payload, image)

    def test_rejection_partial_write_and_wall_timeout(self):
        image = compile_source("print(1)").to_bytes()
        for port in (FakePort(reject=UPLOAD), FakePort(partial=True)):
            with self.assertRaises(ProtocolError):
                Session(port).run_image(image)
        with self.assertRaises(TimeoutError):
            Session(FakePort(silent=True), timeout=0.001).run_image(image)
        port = FakePort()
        with self.assertRaises(ValueError):
            Session(port).run_image(b"bad")
        self.assertEqual(port.commands, [])

    def test_wrong_reply_and_unknown_done_status(self):
        class BadPort(FakePort):
            def read(self, count):
                if self.pending:
                    self.pending.clear()
                    return encode_frame(Frame(REPLY, 1, bytes((RUN, 0))))
                return b""
        with self.assertRaises(ProtocolError):
            Session(BadPort()).command(RESET)
        with self.assertRaises(ProtocolError):
            Session(FakePort(done_status=99)).run_image(compile_source("print(1)").to_bytes())
