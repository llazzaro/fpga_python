"""Hand-written bytecode tests independent of the compiler."""

import unittest

from fpga_python.bytecode import (
    INT_MAX, INT_MIN, MAX_INSTRUCTIONS, MAX_STACK, MAX_VARIABLES,
    Instruction, Op, Program, Status,
)
from fpga_python.vm import run


def program(*instructions):
    return Program(tuple(Instruction(op, operand) for op, operand in instructions))


class VmTests(unittest.TestCase):
    def test_sum_loop(self):
        code = program(
            (Op.PUSH, 0), (Op.STORE, 0),
            (Op.PUSH, 1), (Op.STORE, 1),
            (Op.LOAD, 1), (Op.PUSH, 11), (Op.LT, 0), (Op.JUMP_IF_FALSE, 17),
            (Op.LOAD, 0), (Op.LOAD, 1), (Op.ADD, 0), (Op.STORE, 0),
            (Op.LOAD, 1), (Op.PUSH, 1), (Op.ADD, 0), (Op.STORE, 1),
            (Op.JUMP, 4), (Op.LOAD, 0), (Op.PRINT_INT, 0), (Op.HALT, 0),
        )
        actual = run(code)
        self.assertEqual(actual.outputs, (55,))
        self.assertEqual(actual.status, Status.HALTED)
        self.assertEqual(actual.instructions, 141)
        self.assertEqual(actual.pc, 19)

    def test_signed_comparison_and_addition(self):
        actual = run(program(
            (Op.PUSH, -7), (Op.PUSH, 2), (Op.ADD, 0), (Op.PRINT_INT, 0),
            (Op.PUSH, INT_MIN), (Op.PUSH, INT_MAX), (Op.LT, 0),
            (Op.PRINT_INT, 0), (Op.HALT, 0),
        ))
        self.assertEqual(actual.outputs, (-5, 1))
        self.assertEqual(actual.status, Status.HALTED)

    def test_nonzero_branch_condition_and_zero_branch(self):
        for condition, output in ((-5, 9), (0, 4)):
            with self.subTest(condition=condition):
                actual = run(program(
                    (Op.PUSH, condition), (Op.JUMP_IF_FALSE, 4),
                    (Op.PUSH, 9), (Op.JUMP, 5), (Op.PUSH, 4),
                    (Op.PRINT_INT, 0), (Op.HALT, 0),
                ))
                self.assertEqual(actual.outputs, (output,))

    def test_overflow_both_directions(self):
        for left, right in ((INT_MAX, 1), (INT_MIN, -1)):
            with self.subTest(left=left):
                actual = run(program((Op.PUSH, left), (Op.PUSH, right), (Op.ADD, 0)))
                self.assertEqual(actual.status, Status.OVERFLOW)
                self.assertEqual((actual.pc, actual.instructions), (2, 3))

    def test_stack_underflow(self):
        for op in (Op.ADD, Op.LT, Op.STORE, Op.JUMP_IF_FALSE, Op.PRINT_INT):
            with self.subTest(op=op):
                actual = run(program((op, 0)))
                self.assertEqual(actual.status, Status.STACK_UNDERFLOW)
                self.assertEqual(actual.instructions, 1)

    def test_binary_operation_needs_two_operands(self):
        for op in (Op.ADD, Op.LT):
            self.assertEqual(run(program((Op.PUSH, 1), (op, 0))).status,
                             Status.STACK_UNDERFLOW)

    def test_stack_capacity(self):
        code = program(*([(Op.PUSH, 1)] * MAX_STACK), (Op.HALT, 0))
        self.assertEqual(run(code).status, Status.HALTED)
        code = program(*([(Op.PUSH, 1)] * (MAX_STACK + 1)))
        actual = run(code)
        self.assertEqual(actual.status, Status.STACK_OVERFLOW)
        self.assertEqual(actual.instructions, MAX_STACK + 1)

    def test_load_stack_overflow(self):
        code = program((Op.PUSH, 9), (Op.STORE, 0),
                       *([(Op.PUSH, 1)] * MAX_STACK), (Op.LOAD, 0))
        self.assertEqual(run(code).status, Status.STACK_OVERFLOW)

    def test_outputs_survive_later_fault(self):
        actual = run(program((Op.PUSH, 8), (Op.PRINT_INT, 0), (Op.ADD, 0)))
        self.assertEqual(actual.outputs, (8,))
        self.assertEqual(actual.status, Status.STACK_UNDERFLOW)
        self.assertEqual(actual.instructions, 3)

    def test_uninitialized_and_reset_between_runs(self):
        self.assertEqual(run(program((Op.LOAD, 0))).status, Status.UNINITIALIZED)
        setter = program((Op.PUSH, 7), (Op.STORE, 0), (Op.HALT, 0))
        self.assertEqual(run(setter).status, Status.HALTED)
        self.assertEqual(run(program((Op.LOAD, 0))).status, Status.UNINITIALIZED)
        printer = program((Op.PUSH, 7), (Op.PRINT_INT, 0), (Op.HALT, 0))
        self.assertEqual(run(printer), run(printer))
        self.assertEqual(run(program((Op.HALT, 0))).outputs, ())

    def test_invalid_opcode_and_reserved_operand(self):
        for op, operand in ((99, 0), (Op.HALT, 1), (Op.ADD, 1),
                            (Op.LT, 1), (Op.PRINT_INT, 1)):
            with self.subTest(op=op):
                self.assertEqual(run(program((op, operand))).status, Status.INVALID_OPCODE)

    def test_bad_addresses_including_untaken_branch(self):
        for op in (Op.LOAD, Op.STORE):
            for address in (-1, MAX_VARIABLES):
                self.assertEqual(run(program((op, address))).status, Status.INVALID_ADDRESS)
        for op in (Op.JUMP, Op.JUMP_IF_FALSE):
            for address in (-1, 3):
                actual = run(program((Op.PUSH, 1), (op, address), (Op.HALT, 0)))
                self.assertEqual(actual.status, Status.INVALID_ADDRESS)

    def test_invalid_fallthrough(self):
        actual = run(program((Op.PUSH, 3)))
        self.assertEqual(actual.status, Status.INVALID_ADDRESS)
        self.assertEqual((actual.pc, actual.instructions), (1, 1))

    def test_instruction_budget(self):
        loop = program((Op.JUMP, 0))
        for budget in (0, 1, 10):
            actual = run(loop, budget)
            self.assertEqual(actual.status, Status.TIMEOUT)
            self.assertEqual(actual.instructions, budget)
        halt = program((Op.HALT, 0))
        self.assertEqual(run(halt, 1).status, Status.HALTED)
        for budget in (-1, 2**32, True, 1.5, None):
            with self.subTest(budget=budget):
                with self.assertRaises(ValueError):
                    run(halt, budget)

    def test_invalid_image(self):
        for code in (program(), program(*([(Op.HALT, 0)] * (MAX_INSTRUCTIONS + 1))),
                     program((Op.PUSH, INT_MIN - 1)), program((Op.PUSH, INT_MAX + 1))):
            self.assertEqual(run(code).status, Status.INVALID_IMAGE)

    def test_maximum_image_and_last_variable_slot(self):
        code = program(*([(Op.JUMP, MAX_INSTRUCTIONS - 1)] * (MAX_INSTRUCTIONS - 1)),
                       (Op.HALT, 0))
        self.assertEqual(run(code).status, Status.HALTED)
        actual = run(program((Op.PUSH, INT_MIN), (Op.STORE, MAX_VARIABLES - 1),
                             (Op.LOAD, MAX_VARIABLES - 1), (Op.PRINT_INT, 0), (Op.HALT, 0)))
        self.assertEqual(actual.outputs, (INT_MIN,))


if __name__ == "__main__":
    unittest.main()
