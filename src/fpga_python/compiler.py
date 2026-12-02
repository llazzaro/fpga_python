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
        handler = _EXPRESSIONS.get(type(node), _unsupported_expression)
        handler(self, node)

    def literal(self, node, value):
        if type(value) is not int:
            self.error(node, "only signed 32-bit integer literals are supported")
        if not INT_MIN <= value <= INT_MAX:
            self.error(node, "integer literal is outside signed 32-bit range")
        self.emit(node, Op.PUSH, value, change=1)

    def statement(self, node):
        handler = _STATEMENTS.get(type(node), _unsupported_statement)
        handler(self, node)


def _unsupported_expression(compiler, node):
    compiler.error(node, f"unsupported expression: {type(node).__name__}")


def _unsupported_statement(compiler, node):
    compiler.error(node, f"unsupported statement: {type(node).__name__}")


def _constant(compiler, node):
    compiler.literal(node, node.value)


def _negative_literal(compiler, node):
    if (not isinstance(node.op, ast.USub) or not isinstance(node.operand, ast.Constant)
            or type(node.operand.value) is not int):
        _unsupported_expression(compiler, node)
    compiler.literal(node, -node.operand.value)


def _variable(compiler, node):
    if node.id not in compiler.assigned:
        compiler.error(node, f"variable {node.id!r} is not initialized")
    compiler.emit(node, Op.LOAD, compiler.slots[node.id], change=1)


def _addition(compiler, node):
    if not isinstance(node.op, ast.Add):
        _unsupported_expression(compiler, node)
    compiler.expression(node.left)
    compiler.expression(node.right)
    compiler.emit(node, Op.ADD, change=-1)


def _is_comparison(node):
    return isinstance(node, ast.Compare) and len(node.ops) == 1 and isinstance(node.ops[0], ast.Lt)


def _comparison(compiler, node):
    if not _is_comparison(node):
        _unsupported_expression(compiler, node)
    compiler.expression(node.left)
    compiler.expression(node.comparators[0])
    compiler.emit(node, Op.LT, change=-1)


def _assignment(compiler, node):
    if len(node.targets) != 1 or not isinstance(node.targets[0], ast.Name):
        compiler.error(node, "assignment requires exactly one variable name")
    name = node.targets[0].id
    if name == "print":
        compiler.error(node.targets[0], "print is reserved and cannot be assigned")
    compiler.expression(node.value)
    if name not in compiler.slots:
        if len(compiler.slots) >= MAX_VARIABLES:
            compiler.error(node, f"program exceeds {MAX_VARIABLES} variables")
        compiler.slots[name] = len(compiler.slots)
    compiler.emit(node, Op.STORE, compiler.slots[name], change=-1)
    compiler.assigned.add(name)


def _while(compiler, node):
    if node.orelse:
        compiler.error(node, "while else clauses are unsupported")
    if not _is_comparison(node.test):
        compiler.error(node.test, "while condition must be a single < comparison")
    start = len(compiler.instructions)
    compiler.expression(node.test)
    jump = compiler.emit(node.test, Op.JUMP_IF_FALSE, change=-1)
    before = compiler.assigned.copy()
    for child in node.body:
        compiler.statement(child)
    compiler.emit(node, Op.JUMP, start)
    compiler.instructions[jump] = Instruction(Op.JUMP_IF_FALSE, len(compiler.instructions))
    compiler.assigned = before


def _print_statement(compiler, node):
    if not isinstance(node.value, ast.Call):
        _unsupported_statement(compiler, node)
    call = node.value
    if not (isinstance(call.func, ast.Name) and call.func.id == "print"
            and len(call.args) == 1 and not call.keywords):
        compiler.error(node, "only print(integer_expression) calls are supported")
    compiler.expression(call.args[0])
    compiler.emit(node, Op.PRINT_INT, change=-1)


_EXPRESSIONS = {
    ast.Constant: _constant, ast.UnaryOp: _negative_literal, ast.Name: _variable,
    ast.BinOp: _addition, ast.Compare: _comparison,
}
_STATEMENTS = {ast.Assign: _assignment, ast.While: _while, ast.Expr: _print_statement}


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
