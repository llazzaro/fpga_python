"""Differential tests using the actual Verilated load/run/output interface."""

import json
from pathlib import Path
import shutil
import random
import unittest

from fpga_python.bytecode import Instruction as I, Op, Program, Status
from fpga_python.compiler import compile_source
from fpga_python.vm import run
from sim.run_vm import run_program


@unittest.skipUnless(shutil.which("verilator"), "Verilator is not installed")
class RTLTests(unittest.TestCase):
    def compare(self, program, budget=100_000, stalls=0, repeat=1):
        expected = run(program, budget)
        actual = run_program(program, budget, stalls, repeat)
        runs = actual["runs"] if repeat > 1 else [actual]
        for result in runs:
            self.assertEqual(result["outputs"], list(expected.outputs))
            self.assertEqual(result["status"], int(expected.status))
            self.assertEqual(result["instructions"], expected.instructions)
            self.assertEqual(result["pc"], expected.pc)
            self.assertGreaterEqual(result["cycles"], result["instructions"])
        return runs[0]

    def test_shared_fixtures(self):
        path = Path(__file__).parent / "fixtures" / "programs.json"
        fixtures = json.loads(path.read_text())
        for fixture in fixtures:
            with self.subTest(name=fixture.get("name", fixture["source"])):
                result = self.compare(compile_source(fixture["source"]), fixture.get("budget", 100_000))
                self.assertEqual(result["outputs"], fixture["outputs"])
                self.assertEqual(result["status"], int(Status[fixture["status"]]))

    def test_faults_and_boundaries(self):
        cases = {
            "invalid_opcode": [I(99)],
            "nonzero_reserved_operand": [I(Op.ADD, 1)],
            "bad_load_slot": [I(Op.LOAD, 16)],
            "bad_store_slot": [I(Op.STORE, 16)],
            "bad_jump": [I(Op.JUMP, 256)],
            "bad_conditional_jump": [I(Op.PUSH, 0), I(Op.JUMP_IF_FALSE, 2)],
            "fall_off": [I(Op.PUSH, 1)],
            "empty_add": [I(Op.ADD)],
            "empty_store": [I(Op.STORE, 0)],
            "empty_print": [I(Op.PRINT_INT)],
            "empty_jump_if_false": [I(Op.JUMP_IF_FALSE, 0)],
            "uninitialized": [I(Op.LOAD, 15)],
            "stack_overflow": [I(Op.PUSH, 1)] * 33,
            "load_stack_overflow": [I(Op.PUSH, 1), I(Op.STORE, 0)]
                                   + [I(Op.PUSH, 1)] * 32 + [I(Op.LOAD, 0)],
            "positive_overflow": [I(Op.PUSH, 2147483647), I(Op.PUSH, 1), I(Op.ADD)],
            "negative_overflow": [I(Op.PUSH, -2147483648), I(Op.PUSH, -1), I(Op.ADD)],
            "last_address": [I(Op.JUMP, 255)] + [I(Op.HALT)] * 255,
            "last_variable": [I(Op.PUSH, -1), I(Op.STORE, 15), I(Op.LOAD, 15),
                              I(Op.PRINT_INT), I(Op.HALT)],
        }
        for name, code in cases.items():
            with self.subTest(name=name):
                self.compare(Program(tuple(code)))

    def test_signed_extremes(self):
        self.compare(compile_source(
            "print(-2147483648)\nprint(2147483647)\n"
            "print(-2147483648 < 2147483647)\n"
            "print(2147483647 < -2147483648)\n"
            "print(-2147483648 + 2147483647)"
        ))

    def test_timeout(self):
        program = Program((I(Op.JUMP, 0),))
        for budget in (0, 1, 37):
            with self.subTest(budget=budget):
                self.compare(program, budget)
        self.compare(Program((I(Op.HALT),)), 0)
        self.compare(Program((I(Op.HALT),)), 1)
        # Output acceptance must finish even when PRINT consumes the last budget unit.
        self.compare(Program((I(Op.PUSH, -7), I(Op.PRINT_INT), I(Op.HALT))),
                     budget=2, stalls=9)

    def test_seeded_malformed_programs(self):
        rng = random.Random(481516)
        for case in range(50):
            code = []
            for _ in range(rng.randint(1, 24)):
                opcode = rng.randrange(10)
                if opcode == Op.PUSH:
                    operand = rng.choice([-2147483648, -1, 0, 1, 2147483647])
                elif opcode in (Op.LOAD, Op.STORE):
                    operand = rng.randrange(18)
                elif opcode in (Op.JUMP, Op.JUMP_IF_FALSE):
                    operand = rng.randrange(26)
                else:
                    operand = rng.choice([0, 0, 0, 1])
                code.append(I(opcode, operand))
            with self.subTest(case=case):
                self.compare(Program(tuple(code)), budget=100, stalls=2)

    def test_output_backpressure_and_reset(self):
        program = compile_source("i = 0\nwhile i < 5:\n print(i)\n i = i + 1")
        fast = self.compare(program)
        stalled = self.compare(program, stalls=7, repeat=2)
        self.assertEqual(stalled["cycles"] - fast["cycles"], 5 * 7)


if __name__ == "__main__":
    unittest.main()
