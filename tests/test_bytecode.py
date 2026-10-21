import struct
import unittest

from fpga_python.bytecode import Instruction, Op, Program


class ImageTests(unittest.TestCase):
    def test_signed_roundtrip(self):
        program = Program((Instruction(Op.PUSH, -(1 << 31)), Instruction(Op.HALT)))
        raw = program.to_bytes()
        self.assertEqual(raw[:12], struct.pack("<4sII", b"FPVM", 1, 2))
        self.assertEqual(Program.from_bytes(raw), program)

    def test_reject_structural_corruption(self):
        valid = Program((Instruction(Op.HALT),)).to_bytes()
        for data in (b"", valid[:-1], valid + b"x", b"FAIL" + valid[4:],
                     struct.pack("<4sII", b"FPVM", 2, 1) + valid[12:],
                     struct.pack("<4sII", b"FPVM", 1, 0)):
            with self.subTest(data=data), self.assertRaises(ValueError):
                Program.from_bytes(data)

    def test_unknown_opcode_survives_for_vm_fault(self):
        program = Program((Instruction(999),))
        self.assertEqual(Program.from_bytes(program.to_bytes()), program)
        self.assertIn("UNKNOWN_999", program.disassemble())

    def test_no_silent_truncation(self):
        for instruction in (Instruction(Op.PUSH, 1 << 31), Instruction(1 << 32),
                            Instruction(Op.LOAD, -1)):
            with self.subTest(instruction=instruction), self.assertRaises(ValueError):
                Program((instruction,)).to_bytes()
