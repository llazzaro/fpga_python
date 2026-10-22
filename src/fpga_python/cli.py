"""Compile, inspect, and execute the restricted Python subset."""

import argparse
import json
from pathlib import Path
import sys

from .bytecode import Program, Status
from .compiler import compile_source
from .vm import run


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="fpga-python")
    commands = parser.add_subparsers(dest="command", required=True)
    compile_cmd = commands.add_parser("compile", help="compile source into a binary image")
    compile_cmd.add_argument("source", type=Path)
    compile_cmd.add_argument("-o", "--output", type=Path, required=True)
    disasm = commands.add_parser("disassemble", help="inspect a binary image")
    disasm.add_argument("image", type=Path)
    execute = commands.add_parser("run", help="execute source or an image in the software VM")
    execute.add_argument("input", type=Path)
    execute.add_argument("--image", action="store_true", help="input is bytecode instead of source")
    execute.add_argument("--budget", type=int, default=100_000)
    execute.add_argument("--json", action="store_true", help="include status and instruction count")
    hardware = commands.add_parser("hardware", help="upload and execute on the serial FPGA loader")
    hardware.add_argument("input", type=Path)
    hardware.add_argument("--image", action="store_true")
    hardware.add_argument("--port", required=True)
    hardware.add_argument("--budget", type=int, default=100_000)
    hardware.add_argument("--timeout", type=float, default=10.0)
    hardware.add_argument("--json", action="store_true")
    native_compile = commands.add_parser("cpython-compile", help="export unchanged CPython 3.14.4 function bytecode")
    native_compile.add_argument("source", type=Path)
    native_compile.add_argument("--function", default="add")
    native_compile.add_argument("-o", "--output", type=Path, required=True)
    native_dis = commands.add_parser("cpython-disassemble", help="inspect native CP14 bytecode and caches")
    native_dis.add_argument("image", type=Path)
    native_hw = commands.add_parser("cpython-hardware", help="call a two-integer function on the native CPython core")
    native_hw.add_argument("input", type=Path)
    native_hw.add_argument("--image", action="store_true")
    native_hw.add_argument("--function", default="add")
    native_hw.add_argument("--a", type=int, required=True)
    native_hw.add_argument("--b", type=int, required=True)
    native_hw.add_argument("--port", required=True)
    native_hw.add_argument("--budget", type=int, default=100_000)
    native_hw.add_argument("--timeout", type=float, default=10.0)
    native_hw.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    try:
        if args.command.startswith("cpython-"):
            from .cpython import CPythonImage, compile_function
            if args.command == "cpython-compile":
                image = compile_function(args.source.read_text(), args.function, str(args.source))
                args.output.write_bytes(image.to_bytes())
                return 0
            if args.command == "cpython-disassemble":
                print(CPythonImage.from_bytes(args.image.read_bytes()).disassemble())
                return 0
            from .transport import run_cpython_on_port
            image = (CPythonImage.from_bytes(args.input.read_bytes()) if args.image else
                     compile_function(args.input.read_text(), args.function, str(args.input)))
            result = run_cpython_on_port(args.port, image.to_bytes(), args.a, args.b,
                                         args.budget, args.timeout)
            if args.json:
                print(json.dumps({"outputs": result.outputs, "status": result.status.name,
                                  "instructions": result.instructions, "cycles": result.cycles,
                                  "bytecode": "CPython 3.14.4", "code_hex": image.code.hex()}))
            else:
                for value in result.outputs:
                    print(value)
            if result.status != Status.HALTED:
                print(f"VM fault: {result.status.name}", file=sys.stderr)
                return 1
            return 0
        if args.command == "compile":
            program = compile_source(args.source.read_text(), str(args.source))
            args.output.write_bytes(program.to_bytes())
            return 0
        if args.command == "disassemble":
            print(Program.from_bytes(args.image.read_bytes()).disassemble())
            return 0
        program = (Program.from_bytes(args.input.read_bytes()) if args.image else
                   compile_source(args.input.read_text(), str(args.input)))
        if args.command == "hardware":
            from .transport import run_on_port
            result = run_on_port(args.port, program.to_bytes(), args.budget, args.timeout)
        else:
            result = run(program, args.budget)
        if args.json:
            record = {"outputs": result.outputs, "status": result.status.name,
                      "instructions": result.instructions}
            if args.command == "hardware":
                record["cycles"] = result.cycles
            else:
                record["pc"] = result.pc
            print(json.dumps(record))
        else:
            for value in result.outputs:
                print(value)
        if result.status != Status.HALTED:
            print(f"VM fault: {result.status.name}", file=sys.stderr)
            return 1
        return 0
    except (ValueError, OSError, TimeoutError, SyntaxError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
