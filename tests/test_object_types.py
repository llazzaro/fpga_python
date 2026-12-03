"""Registry and domain validation for builtin heap object types (#160)."""

import unittest

from fpga_python.object_types import (
    BOOL, BUILTIN_TYPES, INTEGER, MAX_TYPE_ID, NONE, type_payload_domain,
)


class ObjectTypeRegistryTests(unittest.TestCase):
    def test_registry_ids_are_stable_and_pinned(self):
        # The registry mirrors the #155 value domain under pinned CPython
        # 3.14.4: INTEGER, BOOL (int(True)/int(False)) and NONE. Later
        # children of epic #148 append float/complex/bigint with the next
        # free IDs, so these assignments must stay stable.
        self.assertEqual(BUILTIN_TYPES, (INTEGER, BOOL, NONE))
        self.assertEqual((INTEGER, BOOL, NONE), (0, 1, 2))
        self.assertEqual(MAX_TYPE_ID, 2)
        self.assertEqual((int(True), int(False)), (1, 0))

    def test_payload_domain_mirrors_the_device_contract(self):
        admitted = ((INTEGER, -7), (INTEGER, -2147483648), (INTEGER, 0),
                    (INTEGER, 2147483647), (BOOL, 0), (BOOL, 1), (NONE, 0))
        refused = ((MAX_TYPE_ID + 1, 0), (7, 0), (255, -1),
                   (BOOL, 7), (BOOL, -1), (NONE, 1), (NONE, -2147483648),
                   (INTEGER, 2**31), (INTEGER, -(2**31 + 1)),
                   (True, 0), (0, 1.5), (0, None), ("INTEGER", 0))
        for type_id, value in admitted:
            with self.subTest(admitted=(type_id, value)):
                self.assertTrue(type_payload_domain(type_id, value))
        for type_id, value in refused:
            with self.subTest(refused=(type_id, value)):
                self.assertFalse(type_payload_domain(type_id, value))


if __name__ == "__main__":
    unittest.main()
