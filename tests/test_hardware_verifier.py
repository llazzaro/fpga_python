"""Run the physical verification phases against the framed RTL loader."""

import shutil
import unittest

from fpga_python.transport import CPythonSession
from sim.run_system import run_actions


class SimulatorPort:
    """Replay the same byte stream to provide a serial-port seam over RTL."""

    def __init__(self):
        self.actions = []
        self.transmitted = b''
        self.pending = b''

    def write(self, data):
        self.actions += [('send', bytes(data)), ('wait', 2000)]
        result = run_actions(self.actions, native=True)
        transmitted = bytes.fromhex(result['tx_hex'])
        if not transmitted.startswith(self.transmitted):
            raise AssertionError('RTL replay changed an earlier response')
        self.pending += transmitted[len(self.transmitted):]
        self.transmitted = transmitted
        return len(data)

    def read(self, size):
        chunk, self.pending = self.pending[:size], self.pending[size:]
        return chunk


@unittest.skipUnless(shutil.which('verilator'), 'requires Verilator')
class HardwareVerifierTests(unittest.TestCase):
    def test_native_call_verification_phases_over_rtl(self):
        from tools.verify_cpython_calls import _run_checks
        records = []

        def record(check, **values):
            records.append({'check': check, **values})

        pairs = _run_checks(CPythonSession(SimulatorPort(), 30), record)
        self.assertEqual(pairs, 26)
        checks = [r['check'] for r in records]
        self.assertEqual(checks.count('same_upload_call'), 26)
        self.assertEqual(checks.count('nested_argument_evaluation'), 3)
        self.assertEqual(checks.count('four_active_frames'), 3)
        self.assertEqual(checks[-1], 'reset_upload_recovery')
        self.assertEqual(records[-1]['outputs'], (42,))
        self.assertEqual(records[-1]['instructions'], 9)
        self.assertIn('corrupt_bundle_disables_stale_code', checks)
        self.assertIn('invalid_function_extent_rejected', checks)
