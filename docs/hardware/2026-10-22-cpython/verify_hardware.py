import json,random,struct,time
from pathlib import Path
import serial
from fpga_python.cpython import compile_function,CPythonImage,VERSION_WORD
from fpga_python.transport import CPythonSession,RESET,UPLOAD,RUN,Frame,encode_frame,REPLY
source=Path('examples/add.py').read_text()
image=compile_function(source)
records=[]
def record(check,**values):
 item={'check':check,**values};records.append(item);print(json.dumps(item),flush=True)
with serial.Serial('/dev/serial/by-id/usb-04e2_1410-if00-port0',115200,timeout=.02,write_timeout=3,xonxoff=False,rtscts=False,dsrdtr=False) as port:
 session=CPythonSession(port,3)
 session.command(RESET)
 session.upload(image.to_bytes())
 record('upload',code_hex=image.code.hex(),image_hex=image.to_bytes().hex(),code_bytes=len(image.code))
 rng=random.Random(3144)
 pairs=[(20,22),(-7,12),(0,0),(125,126),(-(1<<31),0),((1<<31)-1,0),(-100,-200)]
 pairs += [(rng.randrange(-1000000,1000000),rng.randrange(-1000000,1000000)) for _ in range(30)]
 for a,b in pairs:
  begin=time.monotonic();result=session.call(a,b);elapsed=(time.monotonic()-begin)*1000
  assert result.outputs==(a+b,) and result.status==0 and result.instructions==4,result
  record('same_upload_call',a=a,b=b,outputs=result.outputs,status=result.status.name,instructions=result.instructions,cycles=result.cycles,host_call_ms=round(elapsed,3))
 for a,b in [((1<<31)-1,1),(-(1<<31),-1)]:
  result=session.call(a,b)
  assert result.status==1 and result.outputs==() and result.instructions==3,result
  record('overflow',a=a,b=b,status=result.status.name,outputs=result.outputs,instructions=result.instructions)
 for budget in [0,3]:
  result=session.call(20,22,budget)
  assert result.status==7 and result.outputs==() and result.instructions==budget,result
  record('instruction_budget',budget=budget,status=result.status.name,instructions=result.instructions)
 for body,expected in [('return a',8),('return b',3),('return a+a',16),('return b+b',6),('return (a+b)+a',19)]:
  other=compile_function('def add(a,b): '+body)
  session.upload(other.to_bytes());result=session.call(8,3)
  assert result.outputs==(expected,) and result.status==0,result
  record('native_decoder_variant',body=body,code_hex=other.code.hex(),outputs=result.outputs,instructions=result.instructions)
 session.upload(image.to_bytes())
 seq=(session.sequence+1)&65535;session.sequence=seq
 raw=bytearray(encode_frame(Frame(UPLOAD,seq,image.to_bytes())));raw[7]^=1
 port.write(raw);response=session._read(seq,time.monotonic()+3)
 assert response.kind==REPLY and response.payload==bytes([UPLOAD,5]),response
 runseq=session._send(RUN,struct.pack('<Iii',100,20,22));response=session._read(runseq,time.monotonic()+3)
 assert response.kind==REPLY and response.payload==bytes([RUN,7]),response
 record('bad_crc_disables_stale_code',upload_status=5,run_status=7)
 session.command(RESET);session.upload(image.to_bytes());result=session.call(20,22)
 assert result.outputs==(42,) and result.status==0,result
 record('reset_and_upload_recovery',outputs=result.outputs,status=result.status.name,instructions=result.instructions,cycles=result.cycles)
 assert session.decoder.errors==0
record('summary',same_upload_pairs=len(pairs),decoder_errors=0,passed=True)
Path('docs/hardware/2026-10-22-cpython/results.json').write_text(json.dumps(records,indent=2)+'\n')
