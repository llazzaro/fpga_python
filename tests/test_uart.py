"""Digital UART tests. These do not establish board or analog timing behavior."""
import pathlib
import shutil
import subprocess
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]


@unittest.skipUnless(shutil.which("iverilog") and shutil.which("vvp"), "requires Icarus Verilog")
class UartTests(unittest.TestCase):
    def simulate(self, top, sources, defines=()):
        with tempfile.TemporaryDirectory() as directory:
            executable = pathlib.Path(directory) / "sim"
            subprocess.run(["iverilog", "-g2001", "-Wall", "-s", top,
                            *defines, "-o", str(executable),
                            *(str(ROOT / source) for source in sources)], check=True,
                           capture_output=True, text=True)
            result = subprocess.run(["vvp", str(executable)], check=True,
                                    capture_output=True, text=True, timeout=30)
            self.assertIn("PASS", result.stdout)

    def test_uart(self):
        for ticks in (16, 868):
            with self.subTest(ticks=ticks):
                self.simulate("uart_tb", ["sim/uart/uart_tb.v", "rtl/uart_rx.v", "rtl/uart_tx.v"],
                              [f"-DBIT_TICKS={ticks}"])

    def test_board_echo(self):
        self.simulate("echo_tb", ["sim/uart/echo_tb.v", "rtl/uart_rx.v", "rtl/uart_tx.v",
                                 "boards/atlys/reset_conditioner.v", "boards/atlys/atlys_uart_echo.v"])


if __name__ == "__main__":
    unittest.main()
