"""Physical CALL regression checks; requires the updated native FPGA image."""
import argparse
import json,random,struct,time
from pathlib import Path
from fpga_python.cpython import compile_function,compile_module
from fpga_python.transport import CPythonSession,RESET,UPLOAD,RUN,REPLY,Frame,encode_frame


def result_fields(result):
    return {'outputs': result.outputs, 'status': result.status.name, 'instructions': result.instructions, 'cycles': result.cycles}


def _same_upload(session, bundle, record):
    session.command(RESET)
    session.upload(bundle.to_bytes())
    record('unchanged_bundle', image_hex=bundle.to_bytes().hex(), entry=bundle.entry, function_code_hex=[f.code.hex() for f in bundle.functions], global_maps=bundle.globals_maps)
    pairs = [(20, 22), (-7, 12), (125, 126), (-(1 << 31), 0), ((1 << 31) - 1, 0), (0, 0)]
    rng = random.Random(523144)
    pairs += [(rng.randrange(-10000, 10000), rng.randrange(-10000, 10000)) for _ in range(20)]
    for a, b in pairs:
        begin = time.monotonic()
        result = session.call(a, b)
        elapsed = (time.monotonic() - begin) * 1000
        assert result.outputs == (a + b,) and result.status == 0 and (result.instructions == 9), result
        record('same_upload_call', a=a, b=b, **result_fields(result), host_run_ms=round(elapsed, 3))
    return len(pairs)


def _variants(session, record):
    variants = [('nested_argument_evaluation', 'def first(a,b): return a\ndef second(a,b): return b\ndef add(a,b): return a+b\ndef entry(a,b): return a + add(first(b,a),second(a,b)) + b\n    '), ('four_active_frames', 'def bottom(a,b): return a+b\ndef third(a,b): return bottom(b,a)+a\ndef second(a,b): return third(a,b)+b\ndef entry(a,b): return second(a,b)+a\n    ')]
    for name, code in variants:
        namespace = {}
        exec(code, namespace)
        program = compile_module(code)
        session.upload(program.to_bytes())
        for a, b in [(8, 3), (-7, 12), (125, 126)]:
            expected = namespace['entry'](a, b)
            result = session.call(a, b)
            assert result.outputs == (expected,) and result.status == 0, result
            record(name, a=a, b=b, **result_fields(result), function_code_hex=[f.code.hex() for f in program.functions])


def _limits(session, record):
    recursive = compile_module('def entry(a,b): return entry(a,b)')
    session.upload(recursive.to_bytes())
    result = session.call(1, 2, 1000)
    assert result.status == 5 and (not result.outputs), result
    record('recursive_frame_limit', **result_fields(result))
    result = session.call(1, 2, 4)
    assert result.status == 7 and result.instructions == 4 and (not result.outputs), result
    record('nested_instruction_budget', **result_fields(result))


def _overflow(session, bundle, record):
    session.command(RESET)
    session.upload(bundle.to_bytes())
    for a, b in [((1 << 31) - 1, 1), (-(1 << 31), -1)]:
        result = session.call(a, b)
        assert result.status == 1 and (not result.outputs), result
        record('callee_overflow', a=a, b=b, **result_fields(result))


def _replacement(session, bundle, record):
    simple = compile_function(Path('examples/add.py').read_text())
    for program in [simple, bundle, simple, bundle]:
        session.upload(program.to_bytes())
        result = session.call(20, 22)
        assert result.outputs == (42,) and result.status == 0, result
        assert result.instructions == (4 if program is simple else 9)
        record('image_replacement', magic=program.to_bytes()[:4].decode(), **result_fields(result))


def _invalid_extent(session, bundle, record):
    invalid = bytearray(bundle.to_bytes())
    invalid[20:22] = b'\x00\x00'
    session.command(UPLOAD, bytes(invalid))
    result = session.call(20, 22)
    assert result.status == 8 and (not result.outputs), result
    record('invalid_function_extent_rejected', **result_fields(result))


def _corrupt_upload(session, bundle, record):
    port = session.port
    session.upload(bundle.to_bytes())
    seq = session.sequence + 1 & 65535
    session.sequence = seq
    raw = bytearray(encode_frame(Frame(UPLOAD, seq, bundle.to_bytes())))
    raw[7] ^= 1
    port.write(raw)
    frame = session._read(seq, time.monotonic() + 3)
    assert frame.kind == REPLY and frame.payload == bytes([UPLOAD, 5]), frame
    seq = session._send(RUN, struct.pack('<Iii', 1000, 20, 22))
    frame = session._read(seq, time.monotonic() + 3)
    assert frame.kind == REPLY and frame.payload == bytes([RUN, 7]), frame
    record('corrupt_bundle_disables_stale_code', upload_status=5, run_status=7)


def _recovery(session, bundle, record):
    session.command(RESET)
    session.upload(bundle.to_bytes())
    result = session.call(20, 22)
    assert result.outputs == (42,) and result.status == 0 and (result.instructions == 9), result
    record('reset_upload_recovery', **result_fields(result))
    assert session.decoder.errors == 0


def _run_checks(session, record):
    bundle = compile_module(Path('examples/function_call.py').read_text())
    pairs = _same_upload(session, bundle, record)
    _variants(session, record)
    _limits(session, record)
    _overflow(session, bundle, record)
    _replacement(session, bundle, record)
    _invalid_extent(session, bundle, record)
    _corrupt_upload(session, bundle, record)
    _recovery(session, bundle, record)
    return pairs


def main():
    import serial
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', required=True, help='UART device for the configured native bitstream')
    parser.add_argument('--output', type=Path, default=Path('build/hardware/calls-results.json'))
    args = parser.parse_args()
    records = []

    def record(check, **values):
        item = {'check': check, **values}
        records.append(item)
        print(json.dumps(item), flush=True)

    with serial.Serial(args.port, 115200, timeout=.02, write_timeout=3,
                       xonxoff=False, rtscts=False, dsrdtr=False) as port:
        pairs = _run_checks(CPythonSession(port, 3), record)
    record('summary', same_upload_pairs=pairs, decoder_errors=0, passed=True)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(records, indent=2)+'\n')


if __name__ == '__main__':
    main()
