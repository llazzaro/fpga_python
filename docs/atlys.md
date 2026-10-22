# Atlys bring-up

The repository provides independent heartbeat and UART echo designs and an
integrated VM design. Digital simulations pass, and all three designs have
complete ISE builds meeting the 100 MHz clock constraint. Heartbeat programming
succeeded and the user confirmed the LED/reset check on the physical board.
Binary UART echo and both Python examples have also passed on the physical
board using the same VM configuration; see the [hardware record](hardware/2026-10-22/README.md). The VM's initial area and timing issues were resolved as
recorded below. Issues #5 and #8 retain outstanding acceptance checks.

## Pin provenance and target

Digilent's [Atlys reference manual, August 5, 2013](https://digilent.com/reference/_media/atlys:atlys:atlys_rm_v2.pdf)
applies to Rev C. It identifies a 100 MHz clock at L15 (p15), USB-UART at J17
with A16 receiving bridge TX and B16 driving bridge RX (p16), BTNC at F5 and
LD0..LD3 at U18/M14/N14/L14 (p19). LEDs and BTNC are active high.

Electrical standards were checked against the Digilent-authored
[Rev C.2 schematic, June 11, 2010, document 500-178](https://hwlab.fit.cvut.cz/_media/pripravky/fpga/atlys/atlys_sch.pdf),
hosted by CTU because the legacy publisher schematic URL was unavailable.
Sheets 2/5/9 identify button, UART and FPGA wiring; sheet 10 connects banks 0/1
to VCC3V3. All selected ports therefore use LVCMOS33. The constraints do not use
bank 2, whose voltage is jumper-selected. The schematic labels a `-2` FPGA while
the newer manual specifies `-3`: inspect the physical FPGA marking and PCB
revision before relying on the supplied `xc6slx45-3-csg324` default. For a `-2`
device, set `ATLYS_PART=xc6slx45-2-csg324`. Match constraints to the physical
revision; the user's actual board revision remains unconfirmed.

Use BTNC as the design reset button, not the red BRST button. Its synchronized
input must remain stable for 10 ms before reset changes. Configuration initializes
reset asserted, and release is synchronous. The clock remains one 100 MHz domain.
Heartbeat bit 25 has a nominal 1.342-second complete blink period.

## Tools and build

Install ISE 14.7 with Spartan-6 support on a supported host or a suitable legacy
VM. Vivado does not replace this build flow. Source your installation's
`ISE_DS/settings64.sh`, then run from the repository root:

```sh
bash boards/atlys/build.sh heartbeat
bash boards/atlys/build.sh uart_echo
bash boards/atlys/build.sh vm
```

The script checks tool availability, invokes XST, NGDBuild, MAP, PAR, TRCE and
BitGen, and writes artifacts to `build/atlys/<design>/`. Check `synthesis.log`,
`routed.par`, and `timing.twr`, resolve all errors and review warnings before
programming. The script removes stale bitstreams before rebuilding and requires
TRCE's successful constraint summary before BitGen; this also catches timing
failures when TRCE exits with status zero. Review the reports before programming.
The 10 ns clock period is constrained; asynchronous button/UART inputs enter
two-flop synchronizers and do not have synchronous external timing relationships.
The script requests a JTAG startup clock and leaves unused pins unpulled.

Use the Adept USB programming connector for volatile FPGA programming with
Digilent Adept, or iMPACT with its Digilent cable plugin. Enumerate the JTAG chain,
verify the device identity, select the generated `.bit` file, and program the
FPGA. The [manual's configuration section](https://digilent.com/reference/_media/atlys:atlys:atlys_rm_v2.pdf)
describes these programming paths. Leave persistent flash programming for later.

For heartbeat, LD0 must blink and LD1 must light after reset release. Holding
BTNC for more than 10 ms clears the counter and turns LD1 off. For echo, the
same LEDs apply; LD2 indicates queued output and LD3 is a sticky framing/queue
overflow fault, cleared by BTNC reset. This is a byte echo, with an eight-byte
queue, not a terminal with local line editing.

The `vm` design connects UART RX/TX to the framed loader and processor. LD0 means
a valid image is loaded and the VM is idle, LD1 means executing, LD2 means the
last run completed, and LD3 means the completed run faulted. A fault lights both
LD2 and LD3. These represent VM state, not transport parser errors. BTNC resets
both the parser and VM and removes the runnable image. UART divisors default to
868 oscillator clocks per bit (115207 baud); the modules support a configurable
clock frequency with a rounded integer divisor of at least four clocks per bit.
The wrapper derives a 100 ms parser timeout from its CLOCK_HZ parameter. Build
the board at the physical 100 MHz oscillator rate unless using dedicated clocking
resources and updating timing constraints and UART configuration together.

## UART check

Connect a second USB cable to J17 marked UART; identify its serial device using
`ls /dev/serial/by-id/`. Disable terminal local echo and software/hardware flow
control. Use 115200 8N1. For an exact binary test, install pyserial and substitute
the discovered path:

```python
import serial

with serial.Serial('/dev/ttyACM0', 115200, timeout=2,
                   xonxoff=False, rtscts=False, dsrdtr=False) as port:
    port.reset_input_buffer()
    expected = bytes(range(256))
    port.write(expected)
    port.flush()
    actual = bytearray()
    while len(actual) < len(expected):
        chunk = port.read(len(expected) - len(actual))
        if not chunk:
            break
        actual.extend(chunk)
    assert actual == expected, (len(actual), actual)
```

This checks control characters and all byte values. The echo queue is bounded;
slower host baud or sustained clock mismatch can overflow eventually. Sticky
fault indication makes loss visible. The final loader needs request framing,
integrity checks and VM output backpressure, specified in
[serial_protocol.md](serial_protocol.md).

## Verification record and remaining physical checks

On the workspace Linux x86_64 host, ISE/XST, iMPACT and Adept's `djtgcfg` were
not on PATH, and no `/dev/ttyUSB*`, `/dev/ttyACM*` or `/dev/serial/by-id` device
was visible during the initial read-only check. No hardware programming was
attempted. Icarus Verilog 12 was subsequently installed for simulation.

Run `python3 tests/test_uart.py` to check every RX/TX byte at 16 clocks/bit and
the production 868 clocks/bit, back-to-back RX frames, false starts, framing
errors, break recovery, reset, and queued board echo. Run
`PYTHONPATH=src python3 tests/test_atlys_build.py` for full-top Verilog-2001
elaboration, missing-tool diagnostics, and a UART-pin simulation of uploading
and executing the two compiled loop examples, producing `55` and then `15`
without reconfiguration. The latter shortens the simulated clock/baud ratio and
reset debounce interval. These are digital tests;
they do not establish pad voltage, metastability MTBF, baud tolerance, ISE
compatibility or physical communication.

Record physical PCB revision and FPGA marking, host OS, ISE version, driver and
programmer versions, synthesis utilization, timing report, LED observations,
binary echo transcript, and reset/reconnect behavior when the board is available.
Then integrate the loader/core and capture both program outputs without changing
the FPGA configuration. Do not close issues requiring those measurements until
the evidence exists.

### Connection check on 22 October 2026

The host enumerated `1443:0007 Digilent Development board JTAG` on USB after the
board was connected. This establishes visibility of the USB programming
interface; the FPGA JTAG chain, physical PCB revision, and device marking have
not yet been verified. No USB-UART serial device was visible during this check.

`bash boards/atlys/build.sh heartbeat` stopped at the preflight check with
`Missing xst; source ISE 14.7 settings64.sh first.` No ISE or Adept installation
was found in the checked host locations. Downloads of the official Adept
packages returned HTTP 403, and an attempt through Chrome was blocked by the
browser. No programming utility was installed and no FPGA programming or flash
write was attempted. Resume with ISE and Adept available, confirm the board
marking and constraints, and complete the physical checks in issue #14.

### Environment preparation and JTAG verification on 22 October 2026

A subsequent browser download through Digilent's reference download pages
succeeded. Adept runtime 2.30.1 and utilities 2.6.1 were installed on the host.
`djtgcfg enum` identified the board as Atlys. `djtgcfg init -d Atlys` found one
XC6SLX45 with JTAG ID `34008093`; `djtgcfg loop -d Atlys -i 0 -c 20` completed
20 successful ID reads. This verifies communication through the programming
interface, but does not determine the PCB revision or FPGA speed grade. No FPGA
bitstream or flash programming has been performed.

The host system disk had about 12 GB free. Toolchain downloads are staged at
`/home/lcubo/nas/docker/fpga-python-toolchain/downloads` on the NAS, which had
about 296 GB available. The bare NAS share cannot create Linux symlinks, so a
dedicated 48 GiB sparse ext4 image was created at
`/home/lcubo/nas/docker/fpga-python-toolchain/ise-linux.ext4` and mounted at
`/home/lcubo/.local/share/fpga-python/toolchain`. Native executable files and
symlinks were verified on that volume. It contains `installer/`, `Xilinx/`, and
`tmp/`; source its `env.sh` to direct temporary files there.

The toolchain mount is session-only. After reboot, first ensure the NAS share
is mounted, then remount the existing image without formatting it:

```sh
sudo mount -o loop /home/lcubo/nas/docker/fpga-python-toolchain/ise-linux.ext4 /home/lcubo/.local/share/fpga-python/toolchain
source /home/lcubo/.local/share/fpga-python/toolchain/env.sh
```

Stop toolchain processes and unmount the Linux volume before disconnecting the
NAS. The ISE Linux installer, `Xilinx_ISE_DS_Lin_14.7_1015_1.tar`, is listed as
6.09 GB on AMD's official download page. Its download currently awaits the
user's AMD account sign-in in Chrome. ISE is not installed, and the heartbeat
build remains blocked by missing `xst`.

### ISE installer downloaded and prepared

After AMD account sign-in and address verification, the Linux installer was
downloaded directly from the user's signed AMD link. The complete archive is
stored in the NAS download directory, with size 6,538,618,880 bytes and SHA256
`cee0b046c1bbcfafcae59a96c7596c55c5477628c39bafefff8992cb8d33adaa`.
This is the recorded local digest; it has not been compared with a separately
published AMD digest. The signed URL is not stored in the repository.

All 391 archive entries were extracted under the Linux volume's `installer/`
directory. The setup binary requires `libncurses.so.5`, which is absent from the
host. Official Ubuntu packages `libncurses5` and `libtinfo5`, version
`6.3-2ubuntu0.3`, were extracted privately into `compat/`; system libraries were
not replaced. With that private library path, installer help and generation of
a sample batch configuration both succeeded.

The prepared `ise-webpack.batch` selects the free ISE WebPACK edition, the
volume's `Xilinx/` destination, and no cable-driver installation because Adept
already handles programming. Run the batch installer with an interactive
terminal: it still presents license prompts, and closed standard input causes
repeated prompts. Installation is currently paused before Xilinx EULA
acceptance, awaiting the user's decision. No ISE tools or bitstreams have been
installed or generated yet.

### ISE installation completed; activation pending

The user accepted the Xilinx and bundled third-party licenses. The interactive
WebPACK installation completed successfully under
`/home/lcubo/.local/share/fpga-python/toolchain/Xilinx/14.7/ISE_DS`.
About 24 GiB remains free on the toolchain volume. To start the tools:

```sh
source /home/lcubo/.local/share/fpga-python/toolchain/env.sh
export LD_LIBRARY_PATH="$FPGA_COMPAT_LIB${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
source "$FPGA_TOOLCHAIN_ROOT/Xilinx/14.7/ISE_DS/settings64.sh"
```

ISE reports release 14.7, build P.20131013. Heartbeat and UART echo passed XST
synthesis and NGDBuild using the conservative `xc6slx45-2-csg324` target while
the physical speed grade remains unconfirmed. Preliminary synthesis counts
were 50 registers / 75 LUTs for heartbeat and 122 registers / 199 LUTs for echo;
these are not final mapped utilization or timing results.

Both builds stopped at MAP with `Security:9c`: no `ISE` or `WebPack` feature
version 2013.10 was available (FLEXnet error -5,357). Accepting the installer
agreements does not supply this activation key. The official
[AMD licensing site](https://account.amd.com/en/forms/license/license-form.html)
requires account name/address verification before license generation. A valid
free WebPACK license must be installed before completing the builds.

The user reports connecting J17 UART, but a subsequent USB and serial-device
check still found only the Digilent programming interface, with no UART device
or `/dev/ttyUSB*` / `/dev/ttyACM*`. No bitstream has been generated or programmed;
physical heartbeat, echo, and Python execution remain unverified.

### Activation and first complete ISE builds

After the user completed AMD verification, a no-charge ISE WebPACK license
with host ID `ANY` was generated. The user's downloaded `Xilinx.lic` was
installed privately at `~/.Xilinx/Xilinx.lic` (mode 0600); license contents and
account details are not repository artifacts. Activation now succeeds.

On Ubuntu 26.04.1 LTS / Linux 7.0.0-38-generic, complete builds for
`xc6slx45-2-csg324` produced these results:

| Design | Registers | LUTs | Minimum period | 10 ns constraint |
| --- | ---: | ---: | ---: | --- |
| Heartbeat | 50 | 74 | 4.323 ns | Met |
| UART echo | 122 | 165 | 5.581 ns | Met |

Both have zero setup/hold timing score and generated `.bit` files under their
respective `build/atlys/` directories. Heartbeat bitgen DRC reported no errors
or warnings. Echo bitgen reported no errors and one `PhysDesignRules:367`
warning for an unused inferred FIFO RAM output. These results do not establish
physical LED or UART behavior.

After reconnecting the UART cable, USB enumerated `04e2:1410` (Exar XR21V1410).
The kernel's `xr_serial` driver created `/dev/ttyUSB0`, also accessible through
`/dev/serial/by-id/usb-04e2_1410-if00-port0`. Pyserial 3.5 was installed in the
project virtual environment and the port opened successfully at 115200 8N1,
without transmitting bytes. A session-local ACL grants the current user access
to this device; re-enumeration may require reapplying device access. At this
point the Digilent programming device was disconnected: both USB connections
are needed for programming followed by serial testing.

The first VM synthesis completed but exceeded capacity: 52,255 LUTs (191%) and
19,139 registers. The upload frame's many asynchronous read ports caused a
large register/multiplexer implementation. This requires an RTL memory change
before the VM can be considered deployable, despite passing simulation.

### VM area and timing closure

The loader now packs received instruction bytes into a 256-by-64-bit staging
RAM with a synchronous read port, retaining only the fixed header in registers.
CRC and structural validation still complete before instruction RAM is written.
The new regression uploads a maximum-size image with escaped bytes, executes
its last three instruction slots, and checks large/small/large image replacement.

The first area fix alone still missed 100 MHz (17.622 ns minimum period).
The VM now samples stack operands during FETCH, registers validation and results
during DECODE, and writes during EXECUTE. No-backpressure simulations produce
`55` with 141 instructions / 424 cycles, and `15` with 76 instructions / 229
cycles. Fault precedence and instruction counts remain unchanged. All 63 tests
pass, including differential VM checks, framed transport, and UART-pin simulation.

The final full ISE build for `xc6slx45-2-csg324` exited successfully:

| Metric | Routed VM result |
| --- | ---: |
| Slice registers | 2,485 / 54,576 (4%) |
| Slice LUTs | 4,718 / 27,288 (17%) |
| RAMB8BWER | 4 / 232 |
| Minimum period | 9.690 ns |
| 10 ns clock constraint | Met |
| Timing errors / score | 0 / 0 |

Bitgen reported zero DRC errors and six warnings: five unused distributed
variable-RAM output nets (`PhysDesignRules:367`) and a Spartan-6 RAMB8
initialization warning (`PhysDesignRules:2410`). The design does not depend on
power-up RAM data: upload staging and instruction words are written before an
image becomes executable, and variable reads require initialized flags.
Physical verification remains necessary.

Generated bitstream SHA256 values (local build artifacts, excluded from Git):

```text
f54d431c89f010aa3cf1f960167bb03decaf621d63d65bc67e1475d3d27cd91a  heartbeat/atlys_heartbeat.bit
9410959cb4aba4c49f2d6c77603acf8788c7c2dbb0ff0bd76c11eab1b969b986  uart_echo/atlys_uart_echo.bit
9fbd4a107b3e57e258ed174128d5a553fa6fa8085145b57b1b7f494043b5428a  vm/atlys_vm.bit
```

The build script now permits repeated MAP runs, removes stale bitstreams before
rebuilding, and requires TRCE's successful constraint summary before generating
a new bitstream. A regression checks that failed or empty timing reports prevent
BitGen, including removal of an old programming artifact.

At the final connection check, UART remained visible but the Adept programming
USB device was absent. Reconnect Adept to program the heartbeat first. If only
one USB cable is available, keep external board power on while moving the cable
from Adept to J17 after programming; two simultaneous cables are convenient but
not required. No physical programming, LED observation, binary echo, or Python
execution has been claimed.

### Physical heartbeat verified

After the programming cable was reconnected, `djtgcfg init -d Atlys` again
identified one XC6SLX45 with JTAG ID `34008093`.

```text
djtgcfg prog -d Atlys -i 0 -f build/atlys/heartbeat/atlys_heartbeat.bit
Programming succeeded.
```

The user answered "yes, I can see it . confirm it works" to the requested
LD0 blink, LD1 illumination, and BTNC reset/release observation. This is the
first physical design verification, based on programmer success and the user's
visual confirmation; blink timing was not instrumented.

The UART echo bitstream was then programmed successfully with the same Adept
command and its `uart_echo/atlys_uart_echo.bit` path. At this point it awaits
the USB cable moving to J17 while external board power stays on. No UART bytes
or VM program results have yet been collected from hardware.

### Physical UART and Python execution verified

The UART echo test passed all 768 bytes across ascending, descending and escaped
byte patterns. The VM was then programmed successfully. With external power
maintained, the USB cable moved back to J17. The hardware CLI returned `55`
with HALTED / 141 instructions and `15` with HALTED / 76 instructions, using
the same FPGA configuration. Repeated runs, rejected corrupt/incomplete uploads,
stale-image prevention, reset/abort, host-timeout recovery, maximum-size staging,
and serial close/reopen all passed. A fresh checkout passed 63 tests and both
hardware commands. The user reports chip marking `XC6SLX45 CSG324C`; the speed
grade and PCB revision remain unrecorded.

The [physical evidence record](hardware/2026-10-22/README.md) includes transcripts,
measurement boundaries, bitstream identities, timing/resource reports and the
hardware check harness. Remaining checklist items concern board identification
and additional echo reset/reconnect observations, not the demonstrated execution
of the two Python examples.
