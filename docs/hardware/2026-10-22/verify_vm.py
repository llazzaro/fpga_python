"""Physical VM checks used for this record; configure the VM bitstream first.
Run from the repository root with serial support installed.
"""
import json
from pathlib import Path
import struct
import time

import serial
from fpga_python.compiler import compile_source
from fpga_python.transport import Session, Frame, encode_frame, RESET, UPLOAD, RUN, GET_STATUS, REPLY, OUTPUT, DONE

DEVICE = '/dev/serial/by-id/usb-04e2_1410-if00-port0'
Path("build/hardware").mkdir(parents=True, exist_ok=True)
records = []

def record(check, **values):
    item = {'check': check, **values}
    records.append(item)
    print(json.dumps(item), flush=True)

def expect_reply(session, command, status, raw=None, payload=b''):
    if raw is None:
        sequence = session._send(command, payload)
    else:
        session.sequence = (session.sequence + 1) & 65535
        sequence = session.sequence
        session.port.write(raw(sequence))
    response = session._read(sequence, time.monotonic() + 3)
    assert response.kind == REPLY and response.payload[:2] == bytes([command,status]), response
    return response

def run_existing(session, budget=100000):
    sequence = session._send(RUN, struct.pack('<I',budget))
    deadline = time.monotonic()+3
    session._ack(RUN,sequence,deadline)
    values=[]
    while True:
        response=session._read(sequence,deadline)
        if response.kind==OUTPUT:
            values.append(struct.unpack('<i',response.payload)[0])
        else:
            assert response.kind==DONE, response
            status,instructions,cycles=struct.unpack('<BQQ',response.payload)
            return values,status,instructions,cycles

def open_port():
    return serial.Serial(DEVICE,115200,timeout=0.02,write_timeout=3,
                         xonxoff=False,rtscts=False,dsrdtr=False)

ten=compile_source(Path('examples/sum_to_ten.py').read_text()).to_bytes()
five=compile_source(Path('examples/sum_to_five.py').read_text()).to_bytes()
with open_port() as port:
    session=Session(port,3)
    for repetition in range(3):
        for name,image,expected,count in [('sum_to_ten',ten,55,141),('sum_to_five',five,15,76)]:
            started=time.monotonic()
            result=session.run_image(image)
            elapsed=(time.monotonic()-started)*1000
            assert result.outputs==(expected,) and result.status==0 and result.instructions==count,result
            record('example',name=name,repetition=repetition+1,outputs=result.outputs,
                   status=result.status.name,instructions=result.instructions,cycles=result.cycles,
                   reset_upload_run_host_ms=round(elapsed,3))
    values,status,instructions,cycles=run_existing(session)
    assert (values,status,instructions)==([15],0,76)
    record('rerun_without_upload',outputs=values,status=status,instructions=instructions,cycles=cycles)
    state=struct.unpack('<BBBBIQQ',session.command(GET_STATUS))
    assert state[:4]==(3,1,0,0) and state[5]==76,state
    record('status_after_completion',fields=state)

    def bad_crc(sequence):
        raw=bytearray(encode_frame(Frame(UPLOAD,sequence,ten)))
        raw[7]^=1
        return raw
    expect_reply(session,UPLOAD,5,raw=bad_crc)
    expect_reply(session,RUN,7,payload=struct.pack('<I',100000))
    record('corrupt_upload_rejected',transport_status=5,subsequent_run_status=7)

    expect_reply(session,UPLOAD,9,raw=lambda sequence: encode_frame(Frame(UPLOAD,sequence,ten))[:20])
    expect_reply(session,RUN,7,payload=struct.pack('<I',100000))
    record('incomplete_upload_timeout',transport_status=9,subsequent_run_status=7)

    # The caller times out before the board's 100ms inter-byte deadline, then
    # explicitly resets; replies belonging to the stale sequence are ignored.
    session.sequence=(session.sequence+1)&65535
    timed_out_sequence=session.sequence
    port.write(encode_frame(Frame(UPLOAD,timed_out_sequence,ten))[:20])
    try:
        session._read(timed_out_sequence,time.monotonic()+0.03)
    except TimeoutError as error:
        record('expected_host_timeout',sequence=timed_out_sequence,error=str(error))
    else:
        raise AssertionError('expected a host timeout')
    session.command(RESET)
    assert struct.unpack('<BBBBIQQ',session.command(GET_STATUS))[:2]==(0,0)
    record('host_timeout_reset_recovery',passed=True)

    loop=compile_source('i = 0\nwhile i < 1:\n i = i + 0\n').to_bytes()
    session.command(UPLOAD,loop)
    session.command(RUN,struct.pack('<I',0xffffffff))
    session.command(RESET)
    assert struct.unpack('<BBBBIQQ',session.command(GET_STATUS))[:2]==(0,0)
    record('reset_aborts_running_program',passed=True)

    session.command(UPLOAD,ten)
    values,status,instructions,cycles=run_existing(session,0)
    assert (values,status,instructions)==([],7,0)
    record('zero_instruction_budget',status=status,instructions=instructions,cycles=cycles)

    # Exercise all 256 staging addresses and execute slots 253..255.
    code=[(99,(index*0x01020305)&0xffffffff) for index in range(256)]
    value=0x7d7e0180
    code[0]=(6,253)
    code[253:]=[(1,value),(8,0),(0,0)]
    image=struct.pack('<4sII',b'FPVM',1,256)+b''.join(struct.pack('<II',*op) for op in code)
    result=session.run_image(image)
    assert result.outputs==(value,) and result.status==0 and result.instructions==4,result
    record('maximum_image_last_slots',outputs=result.outputs,status=result.status.name,
           instructions=result.instructions,cycles=result.cycles)
    assert session.decoder.errors==0,session.decoder.errors

# Reopening the UART must not require reconfiguring the FPGA.
with open_port() as port:
    result=Session(port,3).run_image(ten)
    assert result.outputs==(55,) and result.status==0,result
    record('serial_close_reopen_recovery',outputs=result.outputs,status=result.status.name,
           instructions=result.instructions,cycles=result.cycles)

Path('build/hardware/vm.json').write_text(json.dumps(records,indent=2)+'\n')
