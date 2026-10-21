import unittest

from fpga_python.bytecode import Instruction, Op
from fpga_python.compiler import CompileError, compile_source


class CompilerTests(unittest.TestCase):
    def test_integer_boundaries(self):
        program = compile_source("print(-2147483648)\nprint(2147483647)")
        self.assertEqual(program.instructions, (
            Instruction(Op.PUSH, -2147483648), Instruction(Op.PRINT_INT),
            Instruction(Op.PUSH, 2147483647), Instruction(Op.PRINT_INT),
            Instruction(Op.HALT),
        ))

    def test_loop_is_executable(self):
        program = compile_source("i = 0\nwhile i < 3:\n i = i + 1\nprint(i)")
        instructions = program.instructions
        self.assertEqual(instructions[5], Instruction(Op.JUMP_IF_FALSE, 11))
        self.assertEqual(instructions[10], Instruction(Op.JUMP, 2))
        self.assertEqual(instructions[11], Instruction(Op.LOAD, 0))
        self.assertEqual(instructions[-1], Instruction(Op.HALT))

    def test_expression_order(self):
        self.assertEqual(compile_source("print(1 + (2 < 3))").instructions, (
            Instruction(Op.PUSH, 1), Instruction(Op.PUSH, 2),
            Instruction(Op.PUSH, 3), Instruction(Op.LT), Instruction(Op.ADD),
            Instruction(Op.PRINT_INT), Instruction(Op.HALT),
        ))

    def test_empty_source(self):
        self.assertEqual(compile_source("").instructions, (Instruction(Op.HALT),))

    def test_reject_unsupported_syntax(self):
        sources = [
            "import os", "pass", "1", "x: int = 1", "x = y = 1",
            "x, y = 1, 2", "x = True", "x = False", "x = 1.0",
            "x = '1'", "x = None", "x = []", "x = 2 * 3", "x = 2 - 1",
            "x = +1", "x = --1", "x = -(1 + 2)", "print = 1",
            "print()", "print(1, 2)", "print(1, end='')", "print(*[1])",
            "x = print(1)", "len(1)", "x = 1 < 2 < 3", "x = 1 == 2",
            "while 1:\n print(1)", "while 1 < 2:\n break",
            "while 1 < 2:\n print(1)\nelse:\n print(2)",
            "for x in range(3):\n print(x)", "if 1 < 2:\n print(1)",
            "print(2147483648)", "print(-2147483649)", "print(x)",
            "x = x + 1", "x = 0\nx += 1", "x = 0\nprint(-x)",
        ]
        for source in sources:
            with self.subTest(source=source):
                with self.assertRaises(CompileError):
                    compile_source(source)

    def test_loop_definite_assignment(self):
        with self.assertRaisesRegex(CompileError, "not initialized"):
            compile_source("while 1 < 0:\n x = 1\nprint(x)")
        compile_source("x = 0\nwhile x < 1:\n y = 1\n print(y)\n x = x + 1\nprint(x)")
        with self.assertRaises(CompileError):
            compile_source("while 1 < 2:\n print(x)\n x = 1")
        with self.assertRaises(CompileError):
            compile_source("while 1 < 2:\n while 1 < 0:\n  x = 1\n print(x)")

    def test_source_location(self):
        with self.assertRaisesRegex(CompileError, r"demo.py:2:7:"):
            compile_source("x = 1\nprint(missing)", "demo.py")
        with self.assertRaisesRegex(CompileError, r"bad.py:1:"):
            compile_source("x =", "bad.py")

    def test_variable_limit(self):
        source = "\n".join(f"v{i} = {i}" for i in range(16))
        compile_source(source)
        with self.assertRaisesRegex(CompileError, "16 variables"):
            compile_source(source + "\nv16 = 0")

    def test_instruction_limit_includes_halt(self):
        # 124 assignments + seven-instruction loop + HALT = 256.
        source = "x = 0\n" * 124 + "while 1 < 0:\n print(1)"
        self.assertEqual(len(compile_source(source).instructions), 256)
        with self.assertRaisesRegex(CompileError, "256 instructions"):
            compile_source(source + "\nprint(2)")

    def test_stack_limit(self):
        def nested(count):
            return "1 + (" * (count - 1) + "1" + ")" * (count - 1)
        compile_source(f"print({nested(32)})")
        with self.assertRaisesRegex(CompileError, "32 stack entries"):
            compile_source(f"print({nested(33)})")


if __name__ == "__main__":
    unittest.main()
