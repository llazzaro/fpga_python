"""Simulate unchanged CPython function bytes through the native framed loader."""

import argparse
import json
from pathlib import Path
import struct

from fpga_python.bytecode import Status
from fpga_python.cpython import CPythonImage, compile_function, integer_argument
from fpga_python.transport import Decoder, Frame, encode_frame, UPLOAD, RUN, REPLY, OUTPUT, DONE
from sim.run_system import run_actions


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('input',type=Path)
    parser.add_argument('--image',action='store_true')
    parser.add_argument('--function',default='add')
    parser.add_argument('--a',type=int,required=True)
    parser.add_argument('--b',type=int,required=True)
    parser.add_argument('--budget',type=int,default=100000)
    args=parser.parse_args()
    try:
        integer_argument(args.a)
        integer_argument(args.b)
        if not 0 <= args.budget <= 0xffffffff:
            raise ValueError('budget must fit unsigned 32 bits')
        image=(CPythonImage.from_bytes(args.input.read_bytes()) if args.image else
               compile_function(args.input.read_text(),args.function,str(args.input)))
        actions=[]
        for seq,(kind,payload) in enumerate(((UPLOAD,image.to_bytes()),
                (RUN,struct.pack('<Iii',args.budget,args.a,args.b))),1):
            actions += [('send',encode_frame(Frame(kind,seq,payload))),('wait',2000)]
        result=run_actions(actions,native=True)
        decoder=Decoder()
        frames=decoder.feed(bytes.fromhex(result['tx_hex']))
        if decoder.errors:
            raise ValueError('corrupt simulator response')
        for seq,command in ((1,UPLOAD),(2,RUN)):
            replies=[f for f in frames if f.kind==REPLY and f.sequence==seq]
            if len(replies)!=1 or replies[0].payload!=bytes([command,0]):
                raise ValueError(f'command {command} rejected: {replies}')
        completed=[f for f in frames if f.kind==DONE and f.sequence==2]
        if len(completed)!=1:
            raise ValueError('missing native completion')
        status,instructions,cycles=struct.unpack('<BQQ',completed[0].payload)
        values=[struct.unpack('<i',f.payload)[0] for f in frames if f.kind==OUTPUT and f.sequence==2]
        print(json.dumps({'outputs':values,'status':Status(status).name,
                          'instructions':instructions,'cycles':cycles,
                          'bytecode':'CPython 3.14.4','code_hex':image.code.hex()}))
        return int(status!=0)
    except (OSError,ValueError,RuntimeError,SyntaxError) as error:
        parser.exit(1,f'{error}\n')


if __name__=='__main__':
    raise SystemExit(main())
