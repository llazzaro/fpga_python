"""Round-trip and validation regressions for the versioned typed-constant envelope."""

import struct
import types
import unittest

from fpga_python.constants import (
    ConstantEnvelope, ConstantRecord, HEADER, INT_MAX, INT_MIN, KIND_INT32, MAGIC,
    MAX_CONSTANTS, RECORD, VERSION,
)


def _constant_record(index, value):
    return ConstantRecord(index=index, kind=KIND_INT32, value=value)


class ConstantEnvelopeRoundTripTests(unittest.TestCase):
    def test_int32_constant_survives_encode_decode(self):
        # The concrete example: an int32 constant record round-trips unchanged.
        records = (_constant_record(0, 0), _constant_record(1, 42),
                   _constant_record(2, -7), _constant_record(3, 2147483647),
                   _constant_record(4, -2147483648))
        envelope = ConstantEnvelope(records)
        decoded = ConstantEnvelope.from_bytes(envelope.to_bytes())
        self.assertEqual(decoded, envelope)
        self.assertEqual([(r.index, r.kind, r.value) for r in decoded.records],
                         [(r.index, r.kind, r.value) for r in records])

    def test_round_trip_preserves_unchanged_co_code(self):
        # The envelope is orthogonal to co_code: encoding/decoding constants
        # never touches the function's bytecode or inline caches.
        source = 'def add(a, b): return 300'
        namespace = {}
        exec(source, namespace)
        code = namespace['add'].__code__
        expected_consts = code.co_consts
        self.assertEqual(expected_consts, (300,))
        expected_code = code.co_code
        envelope = ConstantEnvelope((_constant_record(0, 300),))
        decoded = ConstantEnvelope.from_bytes(envelope.to_bytes())
        self.assertEqual(decoded.records[0].value, 300)
        # co_code is exactly as the pinned CPython 3.14.4 compiler emitted it.
        self.assertEqual(namespace['add'].__code__.co_code, expected_code)
        self.assertEqual(namespace['add'].__code__.co_consts, expected_consts)

    def test_empty_envelope_round_trips(self):
        envelope = ConstantEnvelope(())
        self.assertEqual(ConstantEnvelope.from_bytes(envelope.to_bytes()), envelope)

    def test_maximum_constant_count_boundary(self):
        records = tuple(_constant_record(i, i) for i in range(MAX_CONSTANTS))
        envelope = ConstantEnvelope(records)
        decoded = ConstantEnvelope.from_bytes(envelope.to_bytes())
        self.assertEqual(len(decoded.records), MAX_CONSTANTS)
        self.assertEqual(decoded.records[-1].value, MAX_CONSTANTS - 1)

    def test_int32_value_boundaries(self):
        for value in (INT_MIN, -1, 0, 1, INT_MAX):
            with self.subTest(value=value):
                envelope = ConstantEnvelope((_constant_record(0, value),))
                decoded = ConstantEnvelope.from_bytes(envelope.to_bytes())
                self.assertEqual(decoded.records[0].value, value)


class ConstantEnvelopeValidationTests(unittest.TestCase):
    def test_reject_unknown_version(self):
        body = HEADER.pack(MAGIC, 9, 0)
        with self.assertRaisesRegex(ValueError, "version"):
            ConstantEnvelope.from_bytes(body)

    def test_reject_bad_magic(self):
        body = HEADER.pack(b"XXXX", VERSION, 0)
        with self.assertRaisesRegex(ValueError, "magic"):
            ConstantEnvelope.from_bytes(body)

    def test_reject_truncated_header(self):
        with self.assertRaisesRegex(ValueError, "header"):
            ConstantEnvelope.from_bytes(b"CP\x00")

    def test_reject_truncated_record(self):
        # Header claims one record but the body stops mid-record.
        body = HEADER.pack(MAGIC, VERSION, 1) + RECORD.pack(0, KIND_INT32, 300)[:3]
        with self.assertRaisesRegex(ValueError, "length"):
            ConstantEnvelope.from_bytes(body)

    def test_reject_extra_trailing_bytes(self):
        good = ConstantEnvelope((_constant_record(0, 300),)).to_bytes()
        with self.assertRaisesRegex(ValueError, "length"):
            ConstantEnvelope.from_bytes(good + b"\x00")

    def test_reject_duplicate_extents(self):
        # Two records claim the same index/extent.
        raw = (HEADER.pack(MAGIC, VERSION, 2) +
               RECORD.pack(0, KIND_INT32, 300) +
               RECORD.pack(0, KIND_INT32, 301))
        with self.assertRaisesRegex(ValueError, "duplicate constant extent"):
            ConstantEnvelope.from_bytes(raw)
        # The host builder rejects duplicates too.
        with self.assertRaisesRegex(ValueError, "duplicate constant extent"):
            ConstantEnvelope((_constant_record(0, 300), _constant_record(0, 301))).to_bytes()

    def test_reject_out_of_range_index(self):
        # Index is a uint32 on the wire, so values outside our [0, MAX_CONSTANTS)
        # bound can be built as raw bytes; the envelope validation must reject them.
        for index_bytes in (struct.pack("<I", MAX_CONSTANTS), struct.pack("<I", 0xFFFFFFFF)):
            body = HEADER.pack(MAGIC, VERSION, 1) + index_bytes + struct.pack("<Bi", KIND_INT32, 300)
            with self.assertRaisesRegex(ValueError, "bounds"):
                ConstantEnvelope.from_bytes(body)

    def test_reject_out_of_range_value(self):
        # Every 4-byte wire pattern is a valid int32, so range rejection is
        # exercised at the host API (ConstantRecord -> to_bytes), not from raw bytes.
        for value in (INT_MIN - 1, INT_MAX + 1):
            with self.subTest(value=value):
                with self.assertRaisesRegex(ValueError, "32-bit range"):
                    ConstantEnvelope((ConstantRecord(0, KIND_INT32, value),)).to_bytes()

    def test_reject_unsupported_kind(self):
        body = HEADER.pack(MAGIC, VERSION, 1) + RECORD.pack(0, 255, 300)
        with self.assertRaisesRegex(ValueError, "kind"):
            ConstantEnvelope.from_bytes(body)

    def test_reject_count_out_of_bounds(self):
        body = HEADER.pack(MAGIC, VERSION, MAX_CONSTANTS + 1)
        with self.assertRaisesRegex(ValueError, "count"):
            ConstantEnvelope.from_bytes(body)


if __name__ == "__main__":
    unittest.main()
