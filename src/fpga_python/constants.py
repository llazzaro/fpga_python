"""Versioned typed-constant envelope for CPython 3.14.4 co_consts transport.

The envelope carries typed constants separately from a function's `co_code`.
`co_code` and its inline caches are never modified, executed, or folded by this
codec; it only describes the constant pool that `LOAD_CONST` indexes into.

Format (version 1):

    Header  <4sII>: magic "CPCT", version = 1, record count N
    Records <IBi> x N: index (uint32 extent), kind (uint8), value (int32)

Only signed 32-bit integer constants (kind `KIND_INT32`) are supported in this
task; bool, None, floats, strings and other CPython constant kinds are
explicitly excluded and rejected. The envelope is a host-side container: no RTL
loading, no `LOAD_CONST` execution, and no object-return UART format are added
here.

The format is versioned so future constant kinds or record layouts can be
introduced without breaking version-1 readers: unknown versions are rejected,
and legacy readers continue to accept version-1 envelopes.
"""

from dataclasses import dataclass
import struct

MAGIC = b"CPCT"
VERSION = 1
MAX_CONSTANTS = 256
INT_MIN = -(1 << 31)
INT_MAX = (1 << 31) - 1

# Constant kind tags. Only KIND_INT32 is implemented; every other kind is
# rejected so unsupported constant types are never silently enabled.
KIND_INT32 = 0

HEADER = struct.Struct("<4sII")   # magic, version, count
RECORD = struct.Struct("<IBi")    # index (extent), kind, int32 value
RECORD_SIZE = RECORD.size


@dataclass(frozen=True)
class ConstantRecord:
    """One typed constant: its index/extent, kind tag, and int32 value."""

    index: int
    kind: int
    value: int


@dataclass(frozen=True)
class ConstantEnvelope:
    """A versioned bundle of typed constants, round-trippable to bytes."""

    records: tuple[ConstantRecord, ...]

    def to_bytes(self) -> bytes:
        """Serialize the envelope, validating bounds and duplicate extents."""
        if not 0 <= len(self.records) <= MAX_CONSTANTS:
            raise ValueError(f"constant count must be between 0 and {MAX_CONSTANTS}")
        seen = set()
        body = bytearray()
        for record in self.records:
            if record.index in seen:
                raise ValueError(f"duplicate constant extent at index {record.index}")
            seen.add(record.index)
            if not 0 <= record.index < MAX_CONSTANTS:
                raise ValueError(f"constant index {record.index} out of bounds")
            if record.kind != KIND_INT32:
                raise ValueError(f"unsupported constant kind {record.kind}")
            if not INT_MIN <= record.value <= INT_MAX:
                raise ValueError(f"constant value {record.value} outside signed 32-bit range")
            body.extend(RECORD.pack(record.index, record.kind, record.value))
        return HEADER.pack(MAGIC, VERSION, len(self.records)) + bytes(body)

    @classmethod
    def from_bytes(cls, data: bytes) -> "ConstantEnvelope":
        """Deserialize and strictly validate a constant envelope."""
        if len(data) < HEADER.size:
            raise ValueError("truncated constant envelope header")
        magic, version, count = HEADER.unpack_from(data)
        if (magic, version) != (MAGIC, VERSION):
            raise ValueError("unsupported constant envelope magic or version")
        if not 0 <= count <= MAX_CONSTANTS:
            raise ValueError(f"constant count {count} out of bounds")
        if len(data) != HEADER.size + count * RECORD_SIZE:
            raise ValueError("constant envelope length does not match record count")
        records = []
        seen = set()
        for i in range(count):
            offset = HEADER.size + i * RECORD_SIZE
            index, kind, value = RECORD.unpack_from(data, offset)
            if index in seen:
                raise ValueError(f"duplicate constant extent at index {index}")
            seen.add(index)
            if not 0 <= index < MAX_CONSTANTS:
                raise ValueError(f"constant index {index} out of bounds")
            if kind != KIND_INT32:
                raise ValueError(f"unsupported constant kind {kind}")
            if not INT_MIN <= value <= INT_MAX:
                raise ValueError(f"constant value {value} outside signed 32-bit range")
            records.append(ConstantRecord(index, kind, value))
        return cls(tuple(records))
