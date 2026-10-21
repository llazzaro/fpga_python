"""Build and run the Verilated core against version 1 binary images."""

import argparse
import json
from pathlib import Path
import shutil
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
BUILD = ROOT / "build" / "vm"


def build_simulator():
    sources = [ROOT / "rtl" / "fpga_vm.v", ROOT / "sim" / "vm_main.cpp"]
    executable = BUILD / "vm_sim"
    if executable.exists() and all(
        path.stat().st_mtime_ns <= executable.stat().st_mtime_ns for path in sources
    ):
        return executable
    if shutil.which("verilator") is None:
        raise RuntimeError("Verilator is required for RTL simulation")
    BUILD.mkdir(parents=True, exist_ok=True)
    command = [
        "verilator", "--cc", "--exe", "--build", "--top-module", "fpga_vm",
        "--Mdir", str(BUILD), "-o", "vm_sim", "-Wall", "-Wno-fatal",
        *(str(path) for path in sources),
    ]
    result = subprocess.run(command, cwd=ROOT, capture_output=True, text=True)
    if result.returncode:
        raise RuntimeError(f"Verilator build failed:\n{result.stdout}\n{result.stderr}")
    return executable


def run_image(image, instruction_budget=100_000, stall_cycles=0, repeat=1):
    for name, value in (("instruction_budget", instruction_budget),
                        ("stall_cycles", stall_cycles), ("repeat", repeat)):
        if type(value) is not int or not 0 <= value <= 0xFFFFFFFF:
            raise ValueError(f"{name} must be an unsigned 32-bit integer")
    if repeat == 0:
        raise ValueError("repeat must be positive")
    executable = build_simulator()
    result = subprocess.run(
        [str(executable), str(Path(image).resolve()), str(instruction_budget),
         str(stall_cycles), str(repeat)],
        capture_output=True, text=True, timeout=60,
    )
    if result.returncode:
        raise RuntimeError(f"RTL simulation failed: {result.stderr.strip()}")
    return json.loads(result.stdout)


def run_program(program, instruction_budget=100_000, stall_cycles=0, repeat=1):
    with tempfile.TemporaryDirectory(prefix="fpvm-sim-") as directory:
        image = Path(directory) / "program.bin"
        image.write_bytes(program.to_bytes())
        return run_image(image, instruction_budget, stall_cycles, repeat)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("image", type=Path)
    parser.add_argument("--budget", type=int, default=100_000)
    parser.add_argument("--stall-cycles", type=int, default=0)
    parser.add_argument("--repeat", type=int, default=1)
    args = parser.parse_args()
    try:
        result = run_image(args.image, args.budget, args.stall_cycles, args.repeat)
    except (ValueError, RuntimeError, subprocess.TimeoutExpired) as error:
        parser.exit(1, f"{error}\n")
    print(json.dumps(result))


if __name__ == "__main__":
    main()
