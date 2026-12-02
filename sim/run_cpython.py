"""Simulate unchanged CPython function bytes through the native framed loader."""

import argparse
import json
from pathlib import Path
import struct

from fpga_python.bytecode import Status
from fpga_python.cpython import load_image, compile_function, integer_argument
from fpga_python.transport import Decoder, Frame, encode_frame, UPLOAD, RUN, REPLY, OUTPUT, DONE
from sim.run_system import run_actions


def _parser():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('input',type=Path)
    parser.add_argument('--image',action='store_true')
    parser.add_argument('--function',default='add')
    parser.add_argument('--a',type=int,required=True)
    parser.add_argument('--b',type=int,required=True)
    parser.add_argument('--budget',type=int,default=100000)
    return parser


def _image(args):
    integer_argument(args.a)
    integer_argument(args.b)
    if not 0 <= args.budget <= 0xffffffff:
        raise ValueError('budget must fit unsigned 32 bits')
    if args.image:
        return load_image(args.input.read_bytes())
    return compile_function(args.input.read_text(),args.function,str(args.input))


def _frames(tx_hex):
    decoder=Decoder()
    frames=decoder.feed(bytes.fromhex(tx_hex))
    if decoder.errors:
        raise ValueError('corrupt simulator response')
    return frames


def _check_replies(frames):
    for seq,command in ((1,UPLOAD),(2,RUN)):
        replies=[f for f in frames if f.kind==REPLY and f.sequence==seq]
        if len(replies)!=1 or replies[0].payload!=bytes([command,0]):
            raise ValueError(f'command {command} rejected: {replies}')


def _completion(frames):
    completed=[f for f in frames if f.kind==DONE and f.sequence==2]
    if len(completed)!=1:
        raise ValueError('missing native completion')
    status,instructions,cycles=struct.unpack('<BQQ',completed[0].payload)
    values=[struct.unpack('<i',f.payload)[0] for f in frames if f.kind==OUTPUT and f.sequence==2]
    return {'outputs':values,'status':Status(status).name,
            'instructions':instructions,'cycles':cycles}


def simulate_call(image, a, b, budget):
    actions=[]
    for seq,(kind,payload) in enumerate(((UPLOAD,image.to_bytes()),
            (RUN,struct.pack('<Iii',budget,a,b))),1):
        actions += [('send',encode_frame(Frame(kind,seq,payload))),('wait',2000)]
    frames=_frames(run_actions(actions,native=True)['tx_hex'])
    _check_replies(frames)
    return {**_completion(frames),'bytecode':'CPython 3.14.4','code_hex':image.code.hex()}


def main():
    parser=_parser()
    args=parser.parse_args()
    try:
        result=simulate_call(_image(args),args.a,args.b,args.budget)
        print(json.dumps(result))
        return int(result['status']!='HALTED')
    except (OSError,ValueError,RuntimeError,SyntaxError) as error:
        parser.exit(1,f'{error}\n')


if __name__=='__main__':
    raise SystemExit(main())
