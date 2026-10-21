import contextlib
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from fpga_python.bytecode import Program
from fpga_python.cli import main
from fpga_python.compiler import compile_source
from fpga_python.vm import run


ROOT = Path(__file__).resolve().parents[1]


class CLITests(unittest.TestCase):
    def invoke(self, args):
        stdout, stderr = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            code = main(args)
        return code, stdout.getvalue(), stderr.getvalue()

    def test_compile_inspect_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            image = Path(tmp) / "sum.fpvm"
            source = str(ROOT / "examples/sum_to_ten.py")
            self.assertEqual(self.invoke(["compile", source, "-o", str(image)]), (0, "", ""))
            self.assertEqual(len(Program.from_bytes(image.read_bytes()).instructions), 20)
            code, output, _ = self.invoke(["disassemble", str(image)])
            self.assertEqual(code, 0)
            self.assertIn("016  JUMP", output)
            self.assertEqual(self.invoke(["run", str(image), "--image"]), (0, "55\n", ""))
            code, output, _ = self.invoke(["run", source, "--json"])
            self.assertEqual(code, 0)
            self.assertEqual(json.loads(output)["instructions"], 141)

    def test_errors_and_timeout(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "bad.py"
            source.write_text("import os\n")
            self.assertEqual(self.invoke(["run", str(source)])[0], 1)
            self.assertEqual(self.invoke(["run", str(source), "--image"])[0], 1)
            source.write_text("print(1)\n")
            code, _, error = self.invoke(["run", str(source), "--budget", "0"])
            self.assertEqual(code, 1)
            self.assertIn("TIMEOUT", error)
            self.assertEqual(self.invoke(["run", str(source), "--budget", "-1"])[0], 1)
        self.assertEqual(self.invoke(["run", "/nonexistent/fpga_python.py"])[0], 1)

    def test_shared_fixtures(self):
        fixtures = json.loads((ROOT / "tests/fixtures/programs.json").read_text())
        for fixture in fixtures:
            with self.subTest(fixture=fixture["name"]):
                program = compile_source(fixture["source"])
                # Exercise precisely the image format consumed by the hardware loader.
                result = run(Program.from_bytes(program.to_bytes()), fixture["budget"])
                self.assertEqual(list(result.outputs), fixture["outputs"])
                self.assertEqual(result.status.name, fixture["status"])
                if fixture["status"] == "HALTED":
                    reference = subprocess.run([sys.executable, "-c", fixture["source"]],
                                               text=True, capture_output=True, check=True, timeout=5)
                    # The documented subset represents comparison results as integer 0/1.
                    values = [{"True": 1, "False": 0}[line] if line in ("True", "False")
                              else int(line) for line in reference.stdout.splitlines()]
                    self.assertEqual(values, list(result.outputs))
