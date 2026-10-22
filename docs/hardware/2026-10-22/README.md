# Physical Atlys verification — 22 October 2026

The physical board ran `sum_to_ten.py` and `sum_to_five.py`, producing `55` and
`15` without reconfiguring the FPGA between programs. Implementation commit:
`d22ecda7dab74fe94f1e8f5145d241374644bf5a`.

## Setup and evidence

[metadata.json](metadata.json) records versions, USB IDs, programming mode and
bitstream SHA256 values. The user reports chip marking `XC6SLX45 CSG324C`;
speed grade and PCB revision remain unknown. Builds conservatively target
`xc6slx45-2-csg324`, with a 100 MHz clock constraint. Clock frequency was not
independently measured. Programming was volatile; no SPI flash was written.

Adept reported successful programming of heartbeat, echo and VM. The user
confirmed heartbeat LED/reset behavior. External power remained on while one
USB cable moved between Adept and J17 UART.

[echo.json](echo.json) records three successful 256-byte echo rounds at 115200
8N1: ascending bytes, descending bytes, and repeated `00 FF 7D 7E`. All 768
received bytes matched. Echo-specific BTNC reset/reconnect remains untested.

## Python execution

Run from the repository root after programming the VM:

```sh
.venv/bin/fpga-python hardware examples/sum_to_ten.py --port /dev/ttyUSB0 --json
.venv/bin/fpga-python hardware examples/sum_to_five.py --port /dev/ttyUSB0 --json
```

Observed terminal output:

```json
{"outputs": [55], "status": "HALTED", "instructions": 141, "cycles": 112866}
{"outputs": [15], "status": "HALTED", "instructions": 76, "cycles": 112866}
```

[vm.json](vm.json) retains three repetitions of both examples, a rerun without
uploading, STATUS, bad-CRC rejection, incomplete-upload timeout, prevention of
stale-image execution, host-timeout recovery, RESET aborting an active loop,
zero instruction budget, all 256 staging addresses with execution of the final
three slots, and serial close/reopen recovery. All passed, with no decoder
errors. [verify_vm.py](verify_vm.py) is the physical-check harness, run with the
project environment from the repository root; it requires the VM configuration
and writes new results under `build/hardware/`.

A separate local clone of commit `d22ecda`, with a fresh virtual environment,
passed all 63 tests and ran both software and hardware commands above. Retained
temporary checkout: `/tmp/fpga-python-clean-bE2BjO/repo` (not a permanent setup
dependency). Remote software and RTL CI also passed for that implementation.

## Measurement boundaries

[measurements.json](measurements.json) records separate host phases using a
20 ms serial read timeout:

| Program | Instructions | Hardware cycles | Reset ms | Upload/ACK ms | RUN/DONE ms | Total ms |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Sum to ten | 141 | 112866 | 20.135 | 20.121 | 20.106 | 60.361 |
| Sum to five | 76 | 112866 | 20.097 | 20.093 | 20.117 | 60.307 |

Hardware cycle counters include output backpressure while the RUN reply is
serialized. Both programs finish computing before that reply completes, which
explains their equal elapsed counts. At the design's 100 MHz rate, 112866 cycles
represent 1.12866 ms, excluding upload and host polling. Unstalled core simulations
take 424 and 229 cycles. Host phase timings include buffering and read-timeout
overhead; they do not isolate raw wire latency. These are different measurement
boundaries and provide no CPU speedup claim.

## Build reports and remaining checks

The checked-in `*-timing.twr` and `*-routed.par` reports retain complete timing
and routed utilization. All three meet the 10 ns constraint. The VM uses 4718
LUTs, 2485 registers and four RAMB8BWER blocks, with minimum period 9.690 ns.
See [the bring-up guide](../../atlys.md) for warning review and setup details.

The Python demonstration is physically verified. Full checklist closure still
requires the PCB revision/speed grade and the additional echo reset/reconnect
observations tracked in GitLab issue #14.
