"""Physical CALL regression checks; requires the updated native FPGA image."""
import argparse
import json,random,struct,time
from pathlib import Path
import serial
from fpga_python.cpython import compile_function,compile_module
from fpga_python.transport import CPythonSession,RESET,UPLOAD,RUN,REPLY,Frame,encode_frame


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port',required=True,help='UART device for the configured native bitstream')
    parser.add_argument('--output',type=Path,default=Path('build/hardware/calls-results.json'))
    args=parser.parse_args()
    source=Path('examples/function_call.py').read_text()
    bundle=compile_module(source)
    records=[]
    def record(check,**values):
     item={'check':check,**values};records.append(item);print(json.dumps(item),flush=True)
    def result_fields(result):
     return {'outputs':result.outputs,'status':result.status.name,'instructions':result.instructions,'cycles':result.cycles}
    with serial.Serial(args.port,115200,timeout=.02,write_timeout=3,xonxoff=False,rtscts=False,dsrdtr=False) as port:
     session=CPythonSession(port,3);session.command(RESET);session.upload(bundle.to_bytes())
     record('unchanged_bundle',image_hex=bundle.to_bytes().hex(),entry=bundle.entry,function_code_hex=[f.code.hex() for f in bundle.functions],global_maps=bundle.globals_maps)
     pairs=[(20,22),(-7,12),(125,126),(-(1<<31),0),((1<<31)-1,0),(0,0)]
     rng=random.Random(523144);pairs += [(rng.randrange(-10000,10000),rng.randrange(-10000,10000)) for _ in range(20)]
     for a,b in pairs:
      begin=time.monotonic();result=session.call(a,b);elapsed=(time.monotonic()-begin)*1000
      assert result.outputs==(a+b,) and result.status==0 and result.instructions==9,result
      record('same_upload_call',a=a,b=b,**result_fields(result),host_run_ms=round(elapsed,3))
     variants=[('nested_argument_evaluation','''def first(a,b): return a
    def second(a,b): return b
    def add(a,b): return a+b
    def entry(a,b): return a + add(first(b,a),second(a,b)) + b
    '''),('four_active_frames','''def bottom(a,b): return a+b
    def third(a,b): return bottom(b,a)+a
    def second(a,b): return third(a,b)+b
    def entry(a,b): return second(a,b)+a
    ''')]
     for name,code in variants:
      namespace={};exec(code,namespace)
      program=compile_module(code);session.upload(program.to_bytes())
      for a,b in [(8,3),(-7,12),(125,126)]:
       expected=namespace['entry'](a,b);result=session.call(a,b)
       assert result.outputs==(expected,) and result.status==0,result
       record(name,a=a,b=b,**result_fields(result),function_code_hex=[f.code.hex() for f in program.functions])
     recursive=compile_module('def entry(a,b): return entry(a,b)')
     session.upload(recursive.to_bytes());result=session.call(1,2,1000)
     assert result.status==5 and not result.outputs,result
     record('recursive_frame_limit',**result_fields(result))
     result=session.call(1,2,4);assert result.status==7 and result.instructions==4 and not result.outputs,result
     record('nested_instruction_budget',**result_fields(result))
     session.command(RESET);session.upload(bundle.to_bytes())
     for a,b in [((1<<31)-1,1),(-(1<<31),-1)]:
      result=session.call(a,b);assert result.status==1 and not result.outputs,result
      record('callee_overflow',a=a,b=b,**result_fields(result))
     simple=compile_function(Path('examples/add.py').read_text())
     for program in [simple,bundle,simple,bundle]:
      session.upload(program.to_bytes());result=session.call(20,22)
      assert result.outputs==(42,) and result.status==0,result
      assert result.instructions==(4 if program is simple else 9)
      record('image_replacement',magic=program.to_bytes()[:4].decode(),**result_fields(result))
     invalid=bytearray(bundle.to_bytes());invalid[20:22]=b'\0\0'
     session.command(UPLOAD,bytes(invalid));result=session.call(20,22)
     assert result.status==8 and not result.outputs,result
     record('invalid_function_extent_rejected',**result_fields(result))
     session.upload(bundle.to_bytes())
     seq=(session.sequence+1)&65535;session.sequence=seq
     raw=bytearray(encode_frame(Frame(UPLOAD,seq,bundle.to_bytes())));raw[7]^=1;port.write(raw)
     frame=session._read(seq,time.monotonic()+3);assert frame.kind==REPLY and frame.payload==bytes([UPLOAD,5]),frame
     seq=session._send(RUN,struct.pack('<Iii',1000,20,22));frame=session._read(seq,time.monotonic()+3)
     assert frame.kind==REPLY and frame.payload==bytes([RUN,7]),frame
     record('corrupt_bundle_disables_stale_code',upload_status=5,run_status=7)
     session.command(RESET);session.upload(bundle.to_bytes());result=session.call(20,22)
     assert result.outputs==(42,) and result.status==0 and result.instructions==9,result
     record('reset_upload_recovery',**result_fields(result))
     assert session.decoder.errors==0
    record('summary',same_upload_pairs=len(pairs),decoder_errors=0,passed=True)
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(json.dumps(records,indent=2)+'\n')


if __name__ == "__main__":
    main()
