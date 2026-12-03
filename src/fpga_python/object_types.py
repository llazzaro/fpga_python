"""Builtin heap-object type registry (issue #160, epic #148).

The registry pins the builtin heap-object types the bounded runtime admits,
mirroring the pinned CPython 3.14.4 value domain from issue #155: INTEGER,
BOOL and NONE. The device keeps the same IDs in its allocator headers
(rtl/heap.v) and rejects every other type byte with BAD_HANDLE's sibling
status BAD_TYPE.

IDs are append-only metadata: later children of epic #148 register float,
complex and arbitrary-precision integer types with the next free IDs
(#164-#166). Payload semantics per type arrive with those children; today a
slot's payload is the fixed 32-bit word described here:

    INTEGER (0)  the signed 32-bit value itself
    BOOL   (1)   int(True)/int(False) under pinned CPython, i.e. 0 or 1
    NONE   (2)   reserved zero, a placeholder for the none singleton

INTEGER is the one boxed-int32 object type (issue #161): HEAP_BOX constructs
a fresh boxed object from an int32 value and HEAP_UNBOX is its type-checked
access. Every box is a distinct object — this runtime makes no CPython
small-int interning compatibility claim, even for the -5..256 range CPython
interns.
"""

from .bytecode import INT_MAX, INT_MIN

INTEGER = 0
BOOL = 1
NONE = 2

BUILTIN_TYPES = (INTEGER, BOOL, NONE)
MAX_TYPE_ID = NONE


def type_payload_domain(type_id, value):
    """Host-side mirror of the device's alloc validation (issue #160).

    A typed allocation is admitted only when the type ID is registered, the
    payload is an exact int, and the payload fits that type's domain; the
    device checks the same contract before any header or payload is written.
    """
    if type(type_id) is not int or not 0 <= type_id <= MAX_TYPE_ID:
        return False
    if type(value) is not int:
        return False
    if not INT_MIN <= value <= INT_MAX:
        return False
    if type_id == BOOL:
        return value in (0, 1)
    if type_id == NONE:
        return value == 0
    return True
