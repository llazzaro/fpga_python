"""Check board elaboration and useful build preflight errors without ISE."""
import os
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class AtlysBuildTests(unittest.TestCase):
    def test_timing_failure_prevents_bitgen(self):
        # ISE TRCE can return success with unmet constraints. Check the actual
        # report before allowing the programming artifact to be generated.
        for report, expected in (("All constraints were met.", 0),
                                 ("1 constraint not met.", 1), ("", 1)):
            with self.subTest(report=report), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                board = root / "boards/atlys"
                board.mkdir(parents=True)
                for name in ("build.sh", "revc_common.ucf"):
                    shutil.copy(ROOT / "boards/atlys" / name, board / name)
                build = root / "build/atlys/heartbeat"
                build.mkdir(parents=True)
                stale_bitstream = build / "atlys_heartbeat.bit"
                stale_bitstream.write_bytes(b"previous build")
                binaries = root / "bin"
                binaries.mkdir()
                for name in ("xst", "ngdbuild", "map", "par", "trce", "bitgen"):
                    body = "#!/bin/sh\n"
                    if name == "trce":
                        body += 'printf "%s\\n" "$TIMING_REPORT" > timing.twr\n'
                    elif name == "bitgen":
                        body += 'touch "$BITGEN_MARKER"\n'
                    else:
                        body += "exit 0\n"
                    executable = binaries / name
                    executable.write_text(body)
                    executable.chmod(0o755)
                marker = root / "bitgen-called"
                result = subprocess.run(
                    ["bash", str(board / "build.sh"), "heartbeat"],
                    env={**os.environ, "PATH": f"{binaries}:{os.environ['PATH']}",
                         "TIMING_REPORT": report, "BITGEN_MARKER": str(marker)},
                    capture_output=True, text=True)
                self.assertEqual(result.returncode, expected, result.stderr)
                self.assertEqual(marker.exists(), expected == 0)
                self.assertFalse(stale_bitstream.exists())
                if expected:
                    self.assertIn("Timing closure not established", result.stderr)

    def test_missing_ise_explains_setup(self):
        with tempfile.TemporaryDirectory() as directory:
            # Make dirname available, but intentionally hide all ISE tools.
            Path(directory, "dirname").symlink_to(shutil.which("dirname"))
            result = subprocess.run(
                ["/bin/bash", str(ROOT / "boards/atlys/build.sh"), "vm"],
                env={**os.environ, "PATH": directory}, capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Missing xst", result.stderr)
        self.assertIn("settings64.sh", result.stderr)

    @unittest.skipUnless(shutil.which("iverilog"), "requires Icarus Verilog")
    def test_full_board_elaborates_as_verilog_2001(self):
        sources = ["boards/atlys/atlys_vm.v", "boards/atlys/reset_conditioner.v",
                   "rtl/uart_rx.v", "rtl/uart_tx.v", "rtl/serial_loader.v",
                   "rtl/fpga_system.v", "rtl/fpga_vm.v"]
        with tempfile.TemporaryDirectory() as directory:
            result = subprocess.run(
                ["iverilog", "-g2001", "-Wall", "-s", "atlys_vm", "-o",
                 str(Path(directory) / "top"), *(str(ROOT / name) for name in sources)],
                capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    @unittest.skipUnless(shutil.which("iverilog") and shutil.which("vvp"), "requires Icarus Verilog")
    def test_program_runs_through_uart_pins(self):
        from fpga_python.transport import Decoder, Frame, encode_frame
        from fpga_python.compiler import compile_source
        from fpga_python.vm import run

        # Actual compiled loops through UART pins, with no board reconfiguration.
        program = compile_source((ROOT / "examples/sum_to_ten.py").read_text())
        second_program = compile_source((ROOT / "examples/sum_to_five.py").read_text())
        commands = [(1, b""), (2, program.to_bytes()), (3, struct.pack("<I", 10000)),
                    (2, second_program.to_bytes()), (3, struct.pack("<I", 10000))]
        stimulus = []
        for sequence, (kind, payload) in enumerate(commands, 1):
            stimulus.extend(f"send(8'h{value:02x});" for value in
                            encode_frame(Frame(kind, sequence, payload)))
            stimulus.append("repeat(12000) @(negedge clk);")
        bench = """
`timescale 1ns/1ps
module board_smoke;
  reg clk=0, button=1, rx=1;
  wire tx; wire [3:0] led;
  wire [7:0] received; wire valid, framing_error;
  always #5 clk=~clk;
  atlys_vm #(1843200,115200) dut(clk,button,rx,tx,led);
  defparam dut.conditioning.DEBOUNCE_TICKS=8;
  uart_rx #(1843200,115200) monitor(clk,button,tx,received,valid,framing_error);
  always @(posedge clk) begin
    if(valid) $display("BYTE %02x",received);
    if(framing_error) $fatal(1,"output UART framing error");
  end
  task send;
    input [7:0] data;
    integer b;
    begin
      rx=0; repeat(16) @(negedge clk);
      for(b=0;b<8;b=b+1) begin rx=data[b]; repeat(16) @(negedge clk); end
      rx=1; repeat(16) @(negedge clk);
    end
  endtask
  initial begin
    repeat(12) @(negedge clk); button=0;
    repeat(20) @(negedge clk);
    STIMULUS
    repeat(20000) @(negedge clk);
    if(led!==4'b0101) $fatal(1,"unexpected ready/done/fault LEDs %b",led);
    $finish;
  end
endmodule
""".replace("STIMULUS", "\n".join(stimulus))
        sources = ["boards/atlys/atlys_vm.v", "boards/atlys/reset_conditioner.v",
                   "rtl/uart_rx.v", "rtl/uart_tx.v", "rtl/serial_loader.v",
                   "rtl/fpga_system.v", "rtl/fpga_vm.v"]
        with tempfile.TemporaryDirectory() as directory:
            testbench = Path(directory) / "board_smoke.v"
            testbench.write_text(bench)
            executable = Path(directory) / "smoke"
            subprocess.run(["iverilog", "-g2001", "-s", "board_smoke", "-o",
                            str(executable), str(testbench),
                            *(str(ROOT / name) for name in sources)],
                           check=True, capture_output=True, text=True)
            result = subprocess.run(["vvp", str(executable)], check=True,
                                    capture_output=True, text=True, timeout=30)
        received = bytes(int(line.split()[1], 16) for line in result.stdout.splitlines()
                         if line.startswith("BYTE "))
        decoder = Decoder()
        frames = decoder.feed(received)
        self.assertEqual(decoder.errors, 0)
        self.assertEqual([(f.kind, f.sequence, f.payload) for f in frames[:3]],
                         [(0x81, 1, b"\x01\x00"), (0x81, 2, b"\x02\x00"),
                          (0x81, 3, b"\x03\x00")])
        self.assertEqual(frames[3], Frame(0x82, 3, struct.pack("<i", 55)))
        self.assertEqual(frames[4].kind, 0x83)
        status, instructions, _ = struct.unpack("<BQQ", frames[4].payload)
        self.assertEqual((status, instructions), (0, run(program).instructions))
        self.assertEqual(frames[5], Frame(0x81, 4, b"\x02\x00"))
        self.assertEqual(frames[6], Frame(0x81, 5, b"\x03\x00"))
        self.assertEqual(frames[7], Frame(0x82, 5, struct.pack("<i", 15)))
        self.assertEqual((frames[8].kind, frames[8].sequence), (0x83, 5))
        self.assertEqual(struct.unpack("<BQQ", frames[8].payload)[:2],
                         (0, run(second_program).instructions))
        self.assertEqual(len(frames), 9)


if __name__ == "__main__":
    unittest.main()
