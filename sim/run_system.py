"""Drive framed UART bytes through the loader and VM, with TX backpressure."""

import json
from pathlib import Path
import shutil
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
BUILD = ROOT / "build" / "system"


def build_simulator(native=False):
    build = ROOT / "build" / ("cpython_system" if native else "system")
    top = "cpython_system" if native else "fpga_system"
    sources = [ROOT / "rtl" / name for name in
               (("cpython_vm.v", "serial_loader.v", "cpython_system.v") if native else
                ("fpga_vm.v", "serial_loader.v", "fpga_system.v"))]
    sources.append(ROOT / "sim" / "system_main.cpp")
    executable = build / "system_sim"
    if executable.exists() and all(
        path.stat().st_mtime_ns <= executable.stat().st_mtime_ns for path in sources
    ):
        return executable
    if shutil.which("verilator") is None:
        raise RuntimeError("Verilator is required for system simulation")
    build.mkdir(parents=True, exist_ok=True)
    command = [
        "verilator", "--cc", "--exe", "--build", "--top-module", top,
        "--Mdir", str(build), "-o", "system_sim", "-Wall", "-Wno-fatal",
        "-GFRAME_TIMEOUT_CYCLES=256", *(str(path) for path in sources),
    ]
    if native:
        command.extend(["-CFLAGS", "-DCPYTHON_CORE"])
    result = subprocess.run(command, cwd=ROOT, capture_output=True, text=True)
    if result.returncode:
        raise RuntimeError(f"Verilator build failed:\n{result.stdout}\n{result.stderr}")
    return executable


def run_actions(actions, native=False):
    """Drive send/wait/reset/error, ready (-1=auto), and assert_idle actions."""
    lines = []
    for kind, value in actions:
        if kind == "send":
            if value:
                lines.append(f"SEND {value.hex()}")
        elif kind == "wait":
            if type(value) is not int or not 0 <= value <= 10000000:
                raise ValueError("wait cycles must be from 0 to 10000000")
            lines.append(f"WAIT {value}")
        elif kind == "ready":
            if type(value) is not int or value not in (-1, 0, 1):
                raise ValueError("ready must be -1 (auto), 0, or 1")
            lines.append(f"READY {value}")
        elif kind in ("reset", "error", "assert_idle"):
            lines.append(kind.upper())
        else:
            raise ValueError(f"unknown action: {kind}")
    executable = build_simulator(native)
    with tempfile.TemporaryDirectory(prefix="fpvm-system-") as directory:
        script = Path(directory) / "actions.txt"
        script.write_text("\n".join(lines) + "\n")
        result = subprocess.run([str(executable), str(script)], capture_output=True,
                                text=True, timeout=60)
    if result.returncode:
        raise RuntimeError(f"system simulation failed: {result.stderr.strip()}")
    return json.loads(result.stdout)
