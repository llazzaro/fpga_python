"""Compiler/image/framed transport/RTL loader/core integration tests."""

import shutil
import json
from pathlib import Path
import struct
import unittest
import zlib

from fpga_python.bytecode import Status
from fpga_python.compiler import compile_source
from fpga_python.transport import (
    Decoder, Frame, encode_frame, RESET, UPLOAD, UPLOAD_CONSTANTS,
    HEAP_ALLOC, HEAP_READ, HEAP_WRITE, HEAP_RELEASE, HEAP_TYPE,
    HEAP_BOX, HEAP_UNBOX, HEAP_RETAIN, RUN, GET_STATUS, REPLY, OUTPUT, DONE,
)
from sim.run_system import run_actions


def wire_body(body):
    """Frame arbitrary bytes, including invalid headers, with a valid CRC."""
    data = body + struct.pack("<I", zlib.crc32(body))
    return b"\x7e" + b"".join(
        bytes((0x7D, byte ^ 0x20)) if byte in (0x7D, 0x7E) else bytes((byte,))
        for byte in data
    ) + b"\x7e"


@unittest.skipUnless(shutil.which("verilator"), "Verilator is not installed")
class SystemCase(unittest.TestCase):
    def command(self, kind, sequence, payload=b"", wait=10000):
        return [("send", encode_frame(Frame(kind, sequence, payload))), ("wait", wait)]

    def simulate(self, actions, allow_partial_output=False):
        result = run_actions(actions)
        decoder = Decoder()
        frames = decoder.feed(bytes.fromhex(result["tx_hex"]))
        if not allow_partial_output:
            self.assertEqual(decoder.errors, 0, "RTL emitted a corrupt response")
        return frames, result

    def reply(self, frames, sequence, command, status=0):
        matches = [frame for frame in frames if frame.sequence == sequence and frame.kind == REPLY]
        self.assertEqual(len(matches), 1, (sequence, frames))
        self.assertEqual(matches[0].payload[:2], bytes((command, status)))
        return matches[0].payload[2:]

    def run_result(self, frames, sequence):
        events = [frame for frame in frames if frame.sequence == sequence and frame.kind != REPLY]
        self.assertTrue(events)
        self.assertEqual(events[-1].kind, DONE)
        self.assertEqual(sum(frame.kind == DONE for frame in events), 1)
        outputs = [struct.unpack("<i", frame.payload)[0] for frame in events[:-1]]
        self.assertTrue(all(frame.kind == OUTPUT for frame in events[:-1]))
        return outputs, struct.unpack("<BQQ", events[-1].payload)



class SystemExecutionTests(SystemCase):
    def test_two_programs_without_reconfiguration(self):
        def source(bound):
            return (f"total = 0\ni = 1\nwhile i < {bound}:\n"
                    " total = total + i\n i = i + 1\nprint(total)")
        actions = self.command(RESET, 1)
        for sequence, bound in ((2, 11), (4, 6)):
            actions += self.command(UPLOAD, sequence, compile_source(source(bound)).to_bytes())
            actions += self.command(RUN, sequence + 1, struct.pack("<I", 100000))
        actions += self.command(GET_STATUS, 6)
        frames, result = self.simulate(actions)
        self.reply(frames, 1, RESET)
        for sequence, value in ((3, 55), (5, 15)):
            self.reply(frames, sequence - 1, UPLOAD)
            self.reply(frames, sequence, RUN)
            outputs, completion = self.run_result(frames, sequence)
            self.assertEqual(outputs, [value])
            self.assertEqual(completion[0], int(Status.HALTED))
        state = struct.unpack("<BBBBIQQ", self.reply(frames, 6, GET_STATUS))
        self.assertEqual(state[:4], (3, 1, 0, 0))
        self.assertEqual(state[5], 76)
        self.assertEqual(result["image_valid"], 1)

    def test_escaped_outputs_order_and_zero_budget(self):
        program = compile_source("print(125)\nprint(126)\nprint(-2147483648)\nprint(2147483647)")
        actions = self.command(UPLOAD, 0x7E7D, program.to_bytes())
        actions += self.command(RUN, 2, struct.pack("<I", 100))
        actions += self.command(RUN, 3, struct.pack("<I", 0))
        frames, _ = self.simulate(actions)
        self.reply(frames, 0x7E7D, UPLOAD)
        self.assertEqual(self.run_result(frames, 2)[0], [125, 126, -2147483648, 2147483647])
        outputs, completion = self.run_result(frames, 3)
        self.assertEqual(outputs, [])
        self.assertEqual(completion[:2], (int(Status.TIMEOUT), 0))

    def test_runtime_invalid_opcode(self):
        image = struct.pack("<4sIIII", b"FPVM", 1, 1, 99, 0)
        actions = self.command(UPLOAD, 1, image)
        actions += self.command(RUN, 2, struct.pack("<I", 100))
        frames, _ = self.simulate(actions)
        self.reply(frames, 1, UPLOAD)
        self.reply(frames, 2, RUN)
        outputs, completion = self.run_result(frames, 2)
        self.assertEqual(outputs, [])
        self.assertEqual(completion[:2], (int(Status.INVALID_OPCODE), 1))

    def test_staging_ram_last_instruction_and_replacement(self):
        # Exercise every staging address with distinct bytes, including escaped
        # data, then execute the final three slots across the 255-address edge.
        code = [(99, (index * 0x01020305) & 0xFFFFFFFF) for index in range(256)]
        value = 0x7D7E0180
        code[0] = (6, 253)
        code[253:] = [(1, value), (8, 0), (0, 0)]
        image = struct.pack("<4sII", b"FPVM", 1, 256)
        image += b"".join(struct.pack("<II", *instruction) for instruction in code)
        actions = self.command(UPLOAD, 1, image)
        actions += self.command(GET_STATUS, 2)
        actions += self.command(RUN, 3, struct.pack("<I", 100))
        replacement = compile_source("print(-126)").to_bytes()
        actions += self.command(UPLOAD, 4, replacement)
        actions += self.command(RUN, 5, struct.pack("<I", 100))
        actions += self.command(UPLOAD, 6, image)
        actions += self.command(RUN, 7, struct.pack("<I", 100))
        frames, _ = self.simulate(actions)
        self.reply(frames, 1, UPLOAD)
        self.assertEqual(struct.unpack("<BBBBIQQ", self.reply(frames, 2, GET_STATUS))[4], 256)
        for sequence in (3, 7):
            outputs, completion = self.run_result(frames, sequence)
            self.assertEqual(outputs, [value])
            self.assertEqual(completion[:2], (int(Status.HALTED), 4))
        self.assertEqual(self.run_result(frames, 5)[0], [-126])

    def test_shared_programs_and_maximum_image(self):
        path = Path(__file__).parent / "fixtures" / "programs.json"
        fixtures = json.loads(path.read_text())
        fixtures.append({"name": "maximum_image", "source": "x = 0\n" * 124 +
                         "while 1 < 0:\n print(1)", "budget": 1000,
                         "outputs": [], "status": "HALTED"})
        for fixture in fixtures:
            with self.subTest(name=fixture["name"]):
                program = compile_source(fixture["source"])
                actions = self.command(UPLOAD, 1, program.to_bytes())
                actions += self.command(RUN, 2, struct.pack("<I", fixture["budget"]))
                frames, _ = self.simulate(actions)
                self.reply(frames, 1, UPLOAD)
                self.reply(frames, 2, RUN)
                outputs, completion = self.run_result(frames, 2)
                self.assertEqual(outputs, fixture["outputs"])
                self.assertEqual(completion[0], int(Status[fixture["status"]]))



class SystemUploadTests(SystemCase):
    def test_invalid_uploads_invalidate_old_image(self):
        image = compile_source("print(55)").to_bytes()
        encoded = encode_frame(Frame(UPLOAD, 2, image))
        corrupt = bytearray(encoded)
        # Corrupt magic inside the escaped body, leaving header and CRC intact.
        corrupt[7] ^= 1
        malformed = struct.pack("<4sII", b"FPVM", 2, 1) + struct.pack("<II", 0, 0)
        oversized = wire_body(struct.pack("<BBHH", 1, UPLOAD, 2, 2061) + b"x" * 2061)
        invalid_cases = [
            (bytes(corrupt), 5),
            (encode_frame(Frame(UPLOAD, 2, b"bad")), 8),
            (encode_frame(Frame(UPLOAD, 2, malformed)), 8),
            (oversized, 4),
            (encoded[:-5] + b"\x7e", 4),
            (encoded[:20] + b"\x7d\x00\x7e", 1),
        ]
        for invalid, status in invalid_cases:
            with self.subTest(status=status, invalid=invalid[:20]):
                actions = self.command(UPLOAD, 1, image)
                actions += [("send", invalid), ("wait", 10000)]
                actions += self.command(RUN, 3, struct.pack("<I", 10))
                frames, result = self.simulate(actions)
                self.reply(frames, 1, UPLOAD)
                self.reply(frames, 2, UPLOAD, status)
                self.reply(frames, 3, RUN, 7)
                self.assertEqual(result["image_valid"], 0)

    def test_partial_timeout_and_uart_error_recovery(self):
        image = compile_source("print(55)").to_bytes()
        partial = encode_frame(Frame(UPLOAD, 2, image))[:20]
        for failure in ([("wait", 512)], [("error", None), ("send", b"\x7e")]):
            with self.subTest(failure=failure):
                actions = self.command(UPLOAD, 1, image)
                actions += [("send", partial)] + failure + [("wait", 10000)]
                actions += self.command(RUN, 3, struct.pack("<I", 100))
                actions += self.command(RESET, 4)
                actions += self.command(UPLOAD, 5, image)
                actions += self.command(RUN, 6, struct.pack("<I", 100))
                frames, _ = self.simulate(actions)
                self.reply(frames, 3, RUN, 7)
                self.reply(frames, 4, RESET)
                self.assertEqual(self.run_result(frames, 6)[0], [55])

    def test_busy_upload_finishes_after_run(self):
        original = compile_source(
            "total = 0\ni = 1\nwhile i < 11:\n"
            " total = total + i\n i = i + 1\nprint(total)").to_bytes()
        replacement = compile_source("print(15)\n" + "x = 0\n" * 126).to_bytes()
        actions = self.command(UPLOAD, 1, original)
        actions += self.command(RUN, 2, struct.pack("<I", 100000), wait=60)
        # Header arrives while running; the large body outlasts that execution.
        actions += self.command(UPLOAD, 3, replacement)
        actions += self.command(RUN, 4, struct.pack("<I", 100000))
        frames, _ = self.simulate(actions)
        self.reply(frames, 3, UPLOAD, 6)
        self.reply(frames, 4, RUN)
        self.assertEqual(self.run_result(frames, 2)[0], [55])
        self.assertEqual(self.run_result(frames, 4)[0], [55])

    def test_rejected_commands_preserve_image(self):
        image = compile_source("print(55)").to_bytes()
        actions = self.command(UPLOAD, 1, image)
        actions += self.command(RESET, 2, b"unexpected")
        actions += self.command(99, 3)
        actions += [("send", wire_body(struct.pack("<BBHH", 2, GET_STATUS, 4, 0))),
                    ("wait", 10000)]
        actions += self.command(RUN, 5, b"bad")
        actions += self.command(RUN, 6, struct.pack("<I", 100))
        frames, _ = self.simulate(actions)
        self.reply(frames, 2, RESET, 4)
        self.reply(frames, 3, 99, 3)
        self.reply(frames, 4, GET_STATUS, 2)
        self.reply(frames, 5, RUN, 4)
        self.assertEqual(self.run_result(frames, 6)[0], [55])

    def test_upload_constants_stays_unknown_on_the_custom_core(self):
        # The custom-operand core has no constant table, so the native-only
        # UPLOAD_CONSTANTS command remains BAD_COMMAND on this bitstream
        # instead of being silently enabled.
        image = compile_source("print(55)").to_bytes()
        envelope = struct.pack("<4sII", b"CPCT", 1, 1) + struct.pack("<IBi", 0, 0, -1)
        actions = self.command(UPLOAD, 1, image)
        actions += self.command(UPLOAD_CONSTANTS, 2, envelope)
        actions += self.command(RUN, 3, struct.pack("<I", 100))
        frames, _ = self.simulate(actions)
        self.reply(frames, 2, UPLOAD_CONSTANTS, 3)
        self.assertEqual(self.run_result(frames, 3)[0], [55])

    def test_heap_commands_stay_unknown_on_the_custom_core(self):
        # No heap pool exists on the custom-operand bitstream: the native heap
        # service commands remain BAD_COMMAND there, with no state touched.
        image = compile_source("print(55)").to_bytes()
        heap = [(HEAP_ALLOC, struct.pack("<Bi", 0, -5)),
                (HEAP_READ, struct.pack("<I", 0)),
                (HEAP_WRITE, struct.pack("<Ii", 0, 7)),
                (HEAP_RELEASE, struct.pack("<I", 0)),
                (HEAP_TYPE, struct.pack("<I", 0)),
                (HEAP_BOX, struct.pack("<i", -7)),
                (HEAP_UNBOX, struct.pack("<I", 0)),
                (HEAP_RETAIN, struct.pack("<I", 0))]
        actions = self.command(UPLOAD, 1, image)
        for sequence, (kind, payload) in enumerate(heap, 2):
            actions += self.command(kind, sequence, payload)
        actions += self.command(RUN, 10, struct.pack("<I", 100))
        frames, _ = self.simulate(actions)
        for sequence, (kind, _) in enumerate(heap, 2):
            self.reply(frames, sequence, kind, 3)
        self.assertEqual(self.run_result(frames, 10)[0], [55])



class SystemResetTests(SystemCase):
    def test_busy_and_reset_abort(self):
        image = compile_source("i = 0\nwhile i < 1:\n i = i + 0").to_bytes()
        actions = self.command(RUN, 1, struct.pack("<I", 100))
        actions += self.command(UPLOAD, 2, image)
        actions += self.command(RUN, 3, struct.pack("<I", 0xFFFFFFFF), wait=100)
        actions += self.command(RUN, 4, struct.pack("<I", 10))
        actions += self.command(UPLOAD, 5, image)
        actions += self.command(GET_STATUS, 6)
        actions += self.command(RESET, 7)
        actions += self.command(GET_STATUS, 8)
        actions += self.command(RUN, 9, struct.pack("<I", 100))
        frames, result = self.simulate(actions)
        self.reply(frames, 1, RUN, 7)
        self.reply(frames, 4, RUN, 6)
        self.reply(frames, 5, UPLOAD, 6)
        self.assertEqual(struct.unpack("<BBBBIQQ", self.reply(frames, 6, GET_STATUS))[:2], (2, 1))
        self.reply(frames, 7, RESET)
        self.assertEqual(struct.unpack("<BBBBIQQ", self.reply(frames, 8, GET_STATUS)),
                         (0, 0, 255, 0, 0, 0, 0))
        self.reply(frames, 9, RUN, 7)
        self.assertFalse(any(frame.kind == DONE and frame.sequence == 3 for frame in frames))
        self.assertEqual(result["busy"], 0)

    def test_reset_with_pending_output(self):
        image = compile_source("while 1 < 2:\n print(126)").to_bytes()
        actions = self.command(UPLOAD, 1, image)
        actions += self.command(RUN, 2, struct.pack("<I", 0xFFFFFFFF), wait=100)
        actions += self.command(RESET, 3)
        actions += self.command(GET_STATUS, 4)
        frames, _ = self.simulate(actions, allow_partial_output=True)
        self.reply(frames, 3, RESET)
        reset_index = next(i for i, frame in enumerate(frames)
                           if frame.sequence == 3 and frame.kind == REPLY)
        self.assertFalse(any(frame.sequence == 2 for frame in frames[reset_index + 1:]))
        self.assertEqual(struct.unpack("<BBBBIQQ", self.reply(frames, 4, GET_STATUS))[:2], (0, 0))

    def test_rerun_clears_previous_completion_snapshot(self):
        image = compile_source("i = 0\nwhile i < 1000:\n i = i + 1\nprint(i)").to_bytes()
        actions = self.command(UPLOAD, 1, image)
        actions += self.command(RUN, 2, struct.pack("<I", 10))
        actions += self.command(RUN, 3, struct.pack("<I", 100000), wait=100)
        actions += self.command(GET_STATUS, 4)
        actions += self.command(RESET, 5)
        frames, _ = self.simulate(actions)
        self.assertEqual(self.run_result(frames, 2)[1][:2], (int(Status.TIMEOUT), 10))
        snapshot = struct.unpack("<BBBBIQQ", self.reply(frames, 4, GET_STATUS))
        self.assertEqual(snapshot[:4], (2, 1, 255, 0))
        self.assertEqual(snapshot[5:], (0, 0))
        self.reply(frames, 5, RESET)

    def test_reset_aborts_before_stalled_tx_is_released(self):
        image = compile_source("while 1 < 2:\n print(126)").to_bytes()
        actions = self.command(UPLOAD, 1, image)
        actions += self.command(RUN, 2, struct.pack("<I", 0xFFFFFFFF), wait=100)
        actions += [("ready", 0), ("wait", 10)]
        actions += self.command(RESET, 3, wait=100)
        actions += [("assert_idle", None), ("ready", -1), ("wait", 10000)]
        actions += self.command(GET_STATUS, 4)
        frames, result = self.simulate(actions)
        self.reply(frames, 3, RESET)
        reset_index = next(i for i, frame in enumerate(frames)
                           if frame.sequence == 3 and frame.kind == REPLY)
        self.assertFalse(any(frame.sequence == 2 for frame in frames[reset_index + 1:]))
        self.assertEqual(struct.unpack("<BBBBIQQ", self.reply(frames, 4, GET_STATUS)),
                         (0, 0, 255, 0, 0, 0, 0))
        self.assertEqual(result["busy"], 0)



if __name__ == "__main__":
    unittest.main()
