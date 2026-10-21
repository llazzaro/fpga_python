"""Compile the deliberately small Python MVP language to stack bytecode."""

import ast

from .bytecode import (
    INT_MAX, INT_MIN, MAX_INSTRUCTIONS, MAX_STACK, MAX_VARIABLES,
    Instruction, Op, Program,
)


class CompileError(ValueError):
    """Invalid source, with a filename, line and column in its message."""


class _Compiler:
    def __init__(self, filename):
        self.filename = filename
        self.instructions = []
        self.slots = {}
        self.assigned = set()
        self.depth = 0

    def error(self, node, message):
        line = getattr(node, "lineno", 1)
        column = getattr(node, "col_offset", 0) + 1
        raise CompileError(f"{self.filename}:{line}:{column}: {message}")

    def emit(self, node, opcode, operand=0, change=0):
        if len(self.instructions) >= MAX_INSTRUCTIONS:
            self.error(node, f"program exceeds {MAX_INSTRUCTIONS} instructions (including HALT)")
        self.depth += change
        if self.depth > MAX_STACK:
            self.error(node, f"expression exceeds {MAX_STACK} stack entries")
        self.instructions.append(Instruction(opcode, operand))
        return len(self.instructions) - 1

    def expression(self, node):
        if isinstance(node, ast.Constant):
            self.literal(node, node.value)
        elif (isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub)
              and isinstance(node.operand, ast.Constant)
              and type(node.operand.value) is int):
            self.literal(node, -node.operand.value)
        elif isinstance(node, ast.Name):
            if node.id not in self.assigned:
                self.error(node, f"variable {node.id!r} is not initialized")
            self.emit(node, Op.LOAD, self.slots[node.id], change=1)
        elif isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
            self.expression(node.left)
            self.expression(node.right)
            self.emit(node, Op.ADD, change=-1)
        elif (isinstance(node, ast.Compare) and len(node.ops) == 1
              and isinstance(node.ops[0], ast.Lt)):
            self.expression(node.left)
            self.expression(node.comparators[0])
            self.emit(node, Op.LT, change=-1)
        else:
            self.error(node, f"unsupported expression: {type(node).__name__}")

    def literal(self, node, value):
        if type(value) is not int:
            self.error(node, "only signed 32-bit integer literals are supported")
        if not INT_MIN <= value <= INT_MAX:
            self.error(node, "integer literal is outside signed 32-bit range")
        self.emit(node, Op.PUSH, value, change=1)

    def statement(self, node):
        if isinstance(node, ast.Assign):
            if len(node.targets) != 1 or not isinstance(node.targets[0], ast.Name):
                self.error(node, "assignment requires exactly one variable name")
            name = node.targets[0].id
            if name == "print":
                self.error(node.targets[0], "print is reserved and cannot be assigned")
            self.expression(node.value)
            if name not in self.slots:
                if len(self.slots) >= MAX_VARIABLES:
                    self.error(node, f"program exceeds {MAX_VARIABLES} variables")
                self.slots[name] = len(self.slots)
            self.emit(node, Op.STORE, self.slots[name], change=-1)
            self.assigned.add(name)
        elif isinstance(node, ast.While):
            if node.orelse:
                self.error(node, "while else clauses are unsupported")
            if not (isinstance(node.test, ast.Compare) and len(node.test.ops) == 1
                    and isinstance(node.test.ops[0], ast.Lt)):
                self.error(node.test, "while condition must be a single < comparison")
            start = len(self.instructions)
            self.expression(node.test)
            jump = self.emit(node.test, Op.JUMP_IF_FALSE, change=-1)
            before = self.assigned.copy()
            for child in node.body:
                self.statement(child)
            self.emit(node, Op.JUMP, start)
            self.instructions[jump] = Instruction(Op.JUMP_IF_FALSE, len(self.instructions))
            self.assigned = before
        elif isinstance(node, ast.Expr) and isinstance(node.value, ast.Call):
            call = node.value
            if not (isinstance(call.func, ast.Name) and call.func.id == "print"
                    and len(call.args) == 1 and not call.keywords):
                self.error(node, "only print(integer_expression) calls are supported")
            self.expression(call.args[0])
            self.emit(node, Op.PRINT_INT, change=-1)
        else:
            self.error(node, f"unsupported statement: {type(node).__name__}")


def compile_source(source: str, filename: str = "<string>") -> Program:
    """Validate source and compile it without executing or folding expressions."""
    try:
        tree = ast.parse(source, filename=filename)
    except SyntaxError as exc:
        raise CompileError(
            f"{filename}:{exc.lineno or 1}:{exc.offset or 1}: {exc.msg}"
        ) from exc
    compiler = _Compiler(filename)
    for statement in tree.body:
        compiler.statement(statement)
    compiler.emit(tree.body[-1] if tree.body else tree, Op.HALT)
    return Program(tuple(compiler.instructions))
