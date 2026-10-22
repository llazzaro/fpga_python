"""Direct CPython export, native decoder, framed calls, and board regressions."""

import contextlib
import dis
import io
from pathlib import Path
import random
import shutil
import struct
import subprocess
import tempfile
import types
import unittest
from unittest.mock import patch

from fpga_python.cli import main
from fpga_python.cpython import CPythonImage, compile_function, integer_argument, VERSION_WORD
from fpga_python.transport import Decoder, Frame, encode_frame, RESET, UPLOAD, RUN, REPLY, OUTPUT, DONE
from sim.run_system import run_actions

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "examples/add.py").read_text()


class ExportTests(unittest.TestCase):
    def test_code_is_exact_cpython_output_with_caches(self):
        module = compile(SOURCE, "add.py", "exec", dont_inherit=True, optimize=0)
        code = next(value for value in module.co_consts if isinstance(value, types.CodeType))
        image = compile_function(SOURCE)
        self.assertEqual(image.code, code.co_code)
        self.assertEqual(image.to_bytes()[12:12+len(code.co_code)], code.co_code)
        self.assertEqual(CPythonImage.from_bytes(image.to_bytes()), image)
        self.assertEqual([i.opname for i in dis.get_instructions(code)],
                         ["RESUME", "LOAD_FAST_BORROW_LOAD_FAST_BORROW", "BINARY_OP", "RETURN_VALUE"])
        binary = next(i for i in dis.get_instructions(code) if i.opname == 'BINARY_OP')
        self.assertEqual(code.co_code[binary.offset+2:binary.offset+12], bytes(10))
        self.assertEqual(len(code.co_code),18)
        self.assertIn("CACHE", image.disassemble())

    def test_export_never_executes_source(self):
        with patch('builtins.print') as output:
            image = compile_function("print('must not run on host')\n" + SOURCE)
            output.assert_not_called()
        self.assertEqual(image.code, compile_function(SOURCE).code)

    def test_unsupported_functions_and_version_fail_explicitly(self):
        for source in ("def add(a,b): return a*b", "def add(a,b): return str(a)",
                       "def add(a,b,c): return a+b", "async def add(a,b): return a+b",
                       "def add(a,b):\n c=a+b\n return c", "def other(a,b): return a+b"):
            with self.subTest(source=source), self.assertRaises(ValueError):
                compile_function(source)
        with patch("fpga_python.cpython.sys.version_info", (3,14,5)):
            with self.assertRaisesRegex(ValueError, "3.14.4 exactly"):
                compile_function(SOURCE)
        for value in (True, 1.0, -(1<<31)-1, 1<<31):
            with self.subTest(value=value), self.assertRaises(ValueError):
                integer_argument(value)

    def test_bad_images_and_cache_layout_rejected(self):
        image = compile_function(SOURCE).to_bytes()
        mutations = [image[:5], b"FPVM"+image[4:], image[:4]+struct.pack('<I',1)+image[8:],
                     image[:-1], image[:-1]+b'\x01']
        bad_cache = bytearray(image); bad_cache[18] = 1; mutations.append(bytes(bad_cache))
        for data in mutations:
            with self.subTest(data=data.hex()), self.assertRaises(ValueError):
                CPythonImage.from_bytes(data)

    def test_cli_export_and_disassemble(self):
        with tempfile.TemporaryDirectory() as directory:
            target=Path(directory)/'add.cp14'
            self.assertEqual(main(['cpython-compile',str(ROOT/'examples/add.py'),'-o',str(target)]),0)
            output=io.StringIO()
            with contextlib.redirect_stdout(output):
                self.assertEqual(main(['cpython-disassemble',str(target)]),0)
            self.assertIn('BINARY_OP',output.getvalue())
            self.assertIn('RETURN_VALUE',output.getvalue())

    def test_host_sends_arguments_and_returns_device_result(self):
        from fpga_python.transport import CPythonSession
        from tests.test_transport import FakePort
        port=FakePort()
        session=CPythonSession(port)
        image=compile_function(SOURCE).to_bytes()
        session.upload(image)
        self.assertEqual(session.call(20,22).outputs,(-55,))
        self.assertEqual(session.call(-7,12).outputs,(-55,))
        self.assertEqual(port.commands[0].payload,image)
        self.assertEqual(port.commands[1].payload,struct.pack('<Iii',100000,20,22))
        self.assertEqual(port.commands[2].payload,struct.pack('<Iii',100000,-7,12))
        before=len(port.commands)
        for a,b in [(True,1),(0,1<<31)]:
            with self.assertRaises(ValueError):session.call(a,b)
        self.assertEqual(len(port.commands),before)


@unittest.skipUnless(shutil.which('verilator'), 'requires Verilator')
class NativeSystemTests(unittest.TestCase):
    def command(self, kind, sequence, payload=b''):
        return [('send',encode_frame(Frame(kind,sequence,payload))),('wait',2000)]

    def simulate(self, actions):
        result=run_actions(actions,native=True)
        decoder=Decoder();frames=decoder.feed(bytes.fromhex(result['tx_hex']))
        self.assertEqual(decoder.errors,0)
        return frames,result

    def reply(self,frames,sequence,command,status=0):
        replies=[f for f in frames if f.kind==REPLY and f.sequence==sequence]
        self.assertEqual(len(replies),1,(sequence,frames))
        self.assertEqual(replies[0].payload[:2],bytes([command,status]))

    def completion(self,frames,sequence):
        events=[f for f in frames if f.sequence==sequence and f.kind!=REPLY]
        self.assertTrue(events)
        self.assertEqual(events[-1].kind,DONE)
        self.assertEqual(sum(f.kind==DONE for f in events),1)
        self.assertTrue(all(f.kind==OUTPUT for f in events[:-1]))
        return [struct.unpack('<i',f.payload)[0] for f in events[:-1]],struct.unpack('<BQQ',events[-1].payload)

    def test_many_runtime_arguments_one_unchanged_upload(self):
        image=compile_function(SOURCE)
        pairs=[(20,22),(-7,12),(0,0),(125,126),(-(1<<31),0),((1<<31)-1,0),(-100,-200)]
        rng=random.Random(3144)
        pairs += [(rng.randrange(-1000000,1000000),rng.randrange(-1000000,1000000)) for _ in range(30)]
        actions=self.command(UPLOAD,1,image.to_bytes())
        for seq,(a,b) in enumerate(pairs,2):
            actions+=self.command(RUN,seq,struct.pack('<Iii',100,a,b))
        frames,_=self.simulate(actions)
        self.reply(frames,1,UPLOAD)
        for seq,(a,b) in enumerate(pairs,2):
            self.reply(frames,seq,RUN)
            outputs,done=self.completion(frames,seq)
            self.assertEqual(outputs,[a+b],(a,b))
            self.assertEqual(done[:2],(0,4))

    def test_decoder_executes_locals_not_a_hardwired_adder(self):
        actions=[]
        functions=[('return a',8),('return b',3),('return a+a',16),('return b+b',6),('return (a+b)+a',19)]
        for seq,(body,_) in enumerate(functions):
            image=compile_function(f'def add(a,b): {body}')
            actions+=self.command(UPLOAD,seq*2+1,image.to_bytes())
            actions+=self.command(RUN,seq*2+2,struct.pack('<Iii',100,8,3))
        frames,_=self.simulate(actions)
        for seq,(_,expected) in enumerate(functions):
            self.assertEqual(self.completion(frames,seq*2+2)[0],[expected])

    def test_overflow_budget_and_rerun_recovery(self):
        actions=self.command(UPLOAD,1,compile_function(SOURCE).to_bytes())
        cases=[((1<<31)-1,1,100,1,3),(-(1<<31),-1,100,1,3),(1,2,0,7,0),(1,2,3,7,3),(1,2,100,0,4)]
        for seq,(a,b,budget,_,_) in enumerate(cases,2):
            actions+=self.command(RUN,seq,struct.pack('<Iii',budget,a,b))
        frames,_=self.simulate(actions)
        for seq,(_,_,_,status,count) in enumerate(cases,2):
            outputs,done=self.completion(frames,seq)
            self.assertEqual(done[:2],(status,count))
            self.assertEqual(outputs,[3] if status==0 else [])

    def test_native_format_and_run_length_required(self):
        from fpga_python.compiler import compile_source
        actions=self.command(UPLOAD,1,compile_source('print(42)').to_bytes())
        actions+=self.command(RUN,2,struct.pack('<Iii',100,20,22))
        actions+=self.command(UPLOAD,3,compile_function(SOURCE).to_bytes())
        actions+=self.command(RUN,4,struct.pack('<I',100))
        actions+=self.command(RESET,5)
        actions+=self.command(RUN,6,struct.pack('<Iii',100,20,22))
        frames,_=self.simulate(actions)
        for seq,command,status in [(1,UPLOAD,8),(2,RUN,7),(3,UPLOAD,0),(4,RUN,4),(5,RESET,0),(6,RUN,7)]:
            self.reply(frames,seq,command,status)

    def test_bad_native_opcode_and_stack_rejected_on_device(self):
        # Bypass host validation to exercise the hardware's own fault paths.
        codes=[(bytes([128,0,44,1,35,0]),2),
               (bytes([128,0,35,0]),4),
               (bytes([128,0,86,2,35,0]),3),
               (bytes([128,0,0,0,35,0]),2),
               (bytes([128,0,87,1,44,0,35,0]),3)]
        actions=[]
        for index,(code,_) in enumerate(codes):
            image=struct.pack('<4sII',b'CP14',VERSION_WORD,len(code))+code+bytes(-len(code)%8)
            actions+=self.command(UPLOAD,index*2+1,image)
            actions+=self.command(RUN,index*2+2,struct.pack('<Iii',100,1,2))
        frames,_=self.simulate(actions)
        for index,(_,status) in enumerate(codes):
            values,done=self.completion(frames,index*2+2)
            self.assertEqual(values,[])
            self.assertEqual(done[0],status)

    def test_native_corruption_and_partial_upload_disable_old_code(self):
        image=compile_function(SOURCE).to_bytes()
        corrupt=bytearray(encode_frame(Frame(UPLOAD,2,image)));corrupt[7]^=1
        for raw,expected in [(bytes(corrupt),5),(encode_frame(Frame(UPLOAD,2,image))[:20],9)]:
            actions=self.command(UPLOAD,1,image)
            actions += [('send',raw),('wait',2000)]
            actions += self.command(RUN,3,struct.pack('<Iii',100,20,22))
            frames,result=self.simulate(actions)
            self.reply(frames,2,UPLOAD,expected)
            self.reply(frames,3,RUN,7)
            self.assertEqual(result['image_valid'],0)

    def test_native_reset_aborts_return_under_backpressure(self):
        image=compile_function(SOURCE).to_bytes()
        actions=self.command(UPLOAD,1,image)
        actions += [('ready',0)] + self.command(RUN,2,struct.pack('<Iii',100,20,22))
        actions += self.command(RESET,3) + [('assert_idle',0),('ready',1),('wait',2000)]
        actions += self.command(RUN,4,struct.pack('<Iii',100,20,22))
        frames,result=self.simulate(actions)
        self.reply(frames,3,RESET)
        self.reply(frames,4,RUN,7)
        self.assertFalse(any(f.kind==OUTPUT for f in frames))
        self.assertEqual(result['busy'],0)

    def test_maximum_code_and_shorter_replacement(self):
        # Last native instruction lives in the last memory line; fill the
        # intervening bytes with genuine CPython NOP code units.
        code=bytes([128,0])+bytes([27,0])*125+bytes([86,1,35,0])
        self.assertEqual(len(code),256)
        image=CPythonImage(code).to_bytes()
        actions=self.command(UPLOAD,1,image)
        actions+=self.command(RUN,2,struct.pack('<Iii',200,8,126))
        actions+=self.command(UPLOAD,3,compile_function(SOURCE).to_bytes())
        actions+=self.command(RUN,4,struct.pack('<Iii',100,20,22))
        frames,_=self.simulate(actions)
        self.assertEqual(self.completion(frames,2)[0],[126])
        self.assertEqual(self.completion(frames,4)[0],[42])


@unittest.skipUnless(shutil.which('iverilog') and shutil.which('vvp'), 'requires Icarus Verilog')
class NativeBoardTests(unittest.TestCase):
    def test_native_code_and_runtime_args_through_uart_pins(self):
        image=compile_function(SOURCE).to_bytes()
        commands=[(UPLOAD,image),(RUN,struct.pack('<Iii',100,20,22)),
                  (RUN,struct.pack('<Iii',100,-7,12)),
                  (RUN,struct.pack('<Iii',100,0x7d,0x7e))]
        stimulus=[]
        for seq,(kind,payload) in enumerate(commands,1):
            stimulus += [f"send(8'h{byte:02x});" for byte in encode_frame(Frame(kind,seq,payload))]
            stimulus += ['repeat(12000) @(negedge clk);']
        bench='''
`timescale 1ns/1ps
module native_board_test;
reg clk=0, button=1, rx=1;
wire tx; wire [3:0] led;
wire [7:0] received; wire valid, framing_error;
always #5 clk=~clk;
atlys_cpython #(1843200,115200) dut(clk,button,rx,tx,led);
defparam dut.conditioning.DEBOUNCE_TICKS=8;
uart_rx #(1843200,115200) monitor(clk,button,tx,received,valid,framing_error);
always @(posedge clk) begin
 if(valid) $display("BYTE %02x",received);
 if(framing_error) $fatal(1,"UART framing error");
end
task send;
 input [7:0] data; integer b;
 begin
  rx=0; repeat(16) @(negedge clk);
  for(b=0;b<8;b=b+1) begin rx=data[b];repeat(16) @(negedge clk);end
  rx=1;repeat(16) @(negedge clk);
 end
endtask
initial begin
 repeat(12) @(negedge clk);button=0;repeat(20) @(negedge clk);
 STIMULUS
 repeat(20000) @(negedge clk);
 if(led!==4'b0101) $fatal(1,"unexpected LEDs %b",led);
 $finish;
end
endmodule
'''.replace('STIMULUS','\n'.join(stimulus))
        sources=['boards/atlys/atlys_cpython.v','boards/atlys/reset_conditioner.v',
                 'rtl/uart_rx.v','rtl/uart_tx.v','rtl/serial_loader.v',
                 'rtl/cpython_vm.v','rtl/cpython_system.v']
        with tempfile.TemporaryDirectory() as directory:
            testbench=Path(directory)/'test.v';testbench.write_text(bench)
            executable=Path(directory)/'sim'
            subprocess.run(['iverilog','-g2001','-Wall','-s','native_board_test','-o',str(executable),
                            str(testbench),*(str(ROOT/name) for name in sources)],
                           capture_output=True,text=True,check=True)
            result=subprocess.run(['vvp',str(executable)],capture_output=True,text=True,check=True,timeout=30)
        data=bytes(int(line.split()[1],16) for line in result.stdout.splitlines() if line.startswith('BYTE '))
        decoder=Decoder();frames=decoder.feed(data)
        self.assertEqual(decoder.errors,0)
        self.assertEqual([struct.unpack('<i',f.payload)[0] for f in frames if f.kind==OUTPUT],[42,5,251])
        completed=[struct.unpack('<BQQ',f.payload)[:2] for f in frames if f.kind==DONE]
        self.assertEqual(completed,[(0,4)]*3)
