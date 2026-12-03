"""Bounded serial framing and the host side of the version 1 loader protocol."""

from collections import deque
from dataclasses import dataclass
import struct
import time
import zlib
import math

from .bytecode import Program, Status

VERSION = 1
MAX_PAYLOAD = 2060
MAX_BODY = MAX_PAYLOAD + 10
RESET, UPLOAD, RUN, GET_STATUS = 1, 2, 3, 4
UPLOAD_CONSTANTS = 5
HEAP_ALLOC, HEAP_READ, HEAP_WRITE, HEAP_RELEASE, HEAP_TYPE = 6, 7, 8, 9, 10
HEAP_BOX, HEAP_UNBOX, HEAP_RETAIN = 11, 12, 13
REPLY, OUTPUT, DONE = 0x81, 0x82, 0x83
HEADER = struct.Struct("<BBHH")


class ProtocolError(ValueError):
    pass


@dataclass(frozen=True)
class Frame:
    kind: int
    sequence: int
    payload: bytes = b""


def encode_frame(frame: Frame) -> bytes:
    if len(frame.payload) > MAX_PAYLOAD:
        raise ProtocolError("frame payload exceeds 2060 bytes")
    body = HEADER.pack(VERSION, frame.kind, frame.sequence, len(frame.payload)) + frame.payload
    body += struct.pack("<I", zlib.crc32(body))
    escaped = bytearray(b"\x7e")
    for byte in body:
        if byte in (0x7E, 0x7D):
            escaped.extend((0x7D, byte ^ 0x20))
        else:
            escaped.append(byte)
    escaped.append(0x7E)
    return bytes(escaped)


class Decoder:
    """Incremental decoder; a delimiter also recovers from a malformed frame."""

    def __init__(self):
        self.buffer = bytearray()
        self.started = False
        self.escaped = False
        self.discard = False
        self.errors = 0

    def feed(self, data: bytes) -> list[Frame]:
        frames = []
        for byte in data:
            if byte == 0x7E:
                frame = self._delimiter()
                if frame is not None:
                    frames.append(frame)
            elif self.started and not self.discard:
                self._body_byte(byte)
        return frames

    def _delimiter(self):
        frame = None
        if self.started and (self.buffer or self.escaped or self.discard):
            frame = self._finish_frame()
        self.buffer.clear()
        self.started = True
        self.escaped = self.discard = False
        return frame

    def _finish_frame(self):
        if self.escaped or self.discard:
            self.errors += 1
            return None
        try:
            return self._decode(bytes(self.buffer))
        except ProtocolError:
            self.errors += 1
            return None

    def _body_byte(self, byte):
        if self.escaped:
            if byte not in (0x5E, 0x5D):
                self.discard = True
            else:
                self.buffer.append(byte ^ 0x20)
            self.escaped = False
        elif byte == 0x7D:
            self.escaped = True
        else:
            self.buffer.append(byte)
        if len(self.buffer) > MAX_BODY:
            self.buffer.clear()
            self.discard = True

    @staticmethod
    def _decode(body: bytes) -> Frame:
        if len(body) < 10:
            raise ProtocolError("truncated frame")
        version, kind, sequence, length = HEADER.unpack_from(body)
        if version != VERSION or length > MAX_PAYLOAD or len(body) != length + 10:
            raise ProtocolError("invalid frame version or length")
        checksum, = struct.unpack_from("<I", body, len(body) - 4)
        if zlib.crc32(body[:-4]) != checksum:
            raise ProtocolError("frame checksum mismatch")
        return Frame(kind, sequence, body[6:-4])


@dataclass(frozen=True)
class HardwareResult:
    outputs: tuple[int, ...]
    status: Status
    instructions: int
    cycles: int


class Session:
    """One synchronous client per serial port; no automatic command replay."""

    def __init__(self, port, timeout: float = 10.0):
        if not math.isfinite(timeout) or timeout <= 0:
            raise ValueError("timeout must be finite and positive")
        self.port = port
        self.timeout = timeout
        self.decoder = Decoder()
        self.pending = deque()
        self.sequence = 0

    def _send(self, kind: int, payload=b"") -> int:
        self.sequence = (self.sequence + 1) & 0xFFFF
        raw = encode_frame(Frame(kind, self.sequence, payload))
        if self.port.write(raw) != len(raw):
            raise ProtocolError("partial serial write; reset the connection before retrying")
        return self.sequence

    def _read(self, sequence: int, deadline: float) -> Frame:
        while time.monotonic() < deadline:
            if self.pending:
                frame = self.pending.popleft()
                if frame.sequence == sequence:
                    return frame
                continue  # Old run events may precede a reset acknowledgment.
            data = self.port.read(4096)
            self.pending.extend(self.decoder.feed(data))
        raise TimeoutError("serial response timed out; board state is unknown; reset before retrying")

    def _ack(self, command: int, sequence: int, deadline: float) -> bytes:
        frame = self._read(sequence, deadline)
        if frame.kind != REPLY or len(frame.payload) < 2 or frame.payload[0] != command:
            raise ProtocolError("expected command acknowledgment")
        if frame.payload[1] != 0:
            raise ProtocolError(f"board rejected command {command}: transport status {frame.payload[1]}")
        return frame.payload[2:]

    def command(self, kind: int, payload=b"") -> bytes:
        sequence = self._send(kind, payload)
        return self._ack(kind, sequence, time.monotonic() + self.timeout)

    def run_image(self, image: bytes, budget: int = 100_000) -> HardwareResult:
        Program.from_bytes(image)  # Reject malformed images before touching hardware.
        if type(budget) is not int or not 0 <= budget <= 0xFFFFFFFF:
            raise ValueError("budget must fit unsigned 32 bits")
        self.command(RESET)
        self.command(UPLOAD, image)
        return self._run(struct.pack("<I", budget))

    def _run(self, payload):
        sequence = self._send(RUN, payload)
        deadline = time.monotonic() + self.timeout
        self._ack(RUN, sequence, deadline)
        outputs = []
        while True:
            frame = self._read(sequence, deadline)
            if frame.kind == OUTPUT and len(frame.payload) == 4:
                outputs.append(struct.unpack("<i", frame.payload)[0])
            elif frame.kind == DONE and len(frame.payload) == 17:
                status, instructions, cycles = struct.unpack("<BQQ", frame.payload)
                try:
                    status = Status(status)
                except ValueError as exc:
                    raise ProtocolError("unknown VM completion status") from exc
                return HardwareResult(tuple(outputs), status, instructions, cycles)
            else:
                raise ProtocolError("unexpected execution response")


class CPythonSession(Session):
    """Native CP14 bitstream client; arguments travel in RUN, never in code."""

    def upload(self, image: bytes):
        from .cpython import load_image
        load_image(image)
        self.command(UPLOAD, image)

    def upload_constants(self, envelope) -> bytes:
        """Load a signed-int32 typed-constant envelope transactionally on device.

        The envelope validates on the host before any byte is written to the
        port. One frame carries at most (MAX_PAYLOAD - 12) // 9 records; larger
        tables need splitting, which version 1 does not define, so they are
        rejected here instead of silently truncated on the wire.
        """
        from .constants import ConstantEnvelope
        if not isinstance(envelope, ConstantEnvelope):
            raise ValueError("upload_constants requires a ConstantEnvelope")
        payload = envelope.to_bytes()
        if len(payload) > MAX_PAYLOAD:
            raise ValueError(
                f"constant envelope needs {len(payload)} payload bytes; one frame "
                f"carries at most {MAX_PAYLOAD}, i.e. "
                f"{(MAX_PAYLOAD - 12) // 9} records"
            )
        return self.command(UPLOAD_CONSTANTS, payload)

    def call(self, a: int, b: int, budget: int = 100_000):
        from .cpython import integer_argument, require_version
        require_version()
        integer_argument(a)
        integer_argument(b)
        if type(budget) is not int or not 0 <= budget <= 0xFFFFFFFF:
            raise ValueError("budget must fit unsigned 32 bits")
        return self._run(struct.pack("<Iii", budget, a, b))


def run_cpython_on_port(device, image, a, b, budget=100_000, timeout=10.0):
    from .cpython import load_image, integer_argument
    load_image(image)
    integer_argument(a)
    integer_argument(b)
    if type(budget) is not int or not 0 <= budget <= 0xFFFFFFFF:
        raise ValueError("budget must fit unsigned 32 bits")
    if not math.isfinite(timeout) or timeout <= 0:
        raise ValueError("timeout must be finite and positive")
    try:
        import serial
    except ImportError as exc:
        raise ProtocolError("install serial support with: pip install '.[serial]'") from exc
    with serial.Serial(device, baudrate=115200, timeout=min(0.1, timeout),
                       write_timeout=timeout, xonxoff=False, rtscts=False,
                       dsrdtr=False) as port:
        session = CPythonSession(port, timeout)
        session.command(RESET)
        session.upload(image)
        return session.call(a, b, budget)


def run_on_port(device: str, image: bytes, budget=100_000, timeout=10.0) -> HardwareResult:
    if not math.isfinite(timeout) or timeout <= 0:
        raise ValueError("timeout must be finite and positive")
    try:
        import serial
    except ImportError as exc:
        raise ProtocolError("install serial support with: pip install '.[serial]'") from exc
    with serial.Serial(device, baudrate=115200, bytesize=8, parity="N", stopbits=1,
                       timeout=min(0.1, timeout), write_timeout=timeout,
                       xonxoff=False, rtscts=False, dsrdtr=False) as port:
        return Session(port, timeout).run_image(image, budget)
