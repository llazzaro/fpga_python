#!/usr/bin/env bash
set -euo pipefail
root=$(cd "$(dirname "$0")/../.." && pwd)
design=${1:-heartbeat}
case "$design" in heartbeat|uart_echo|vm|cpython) ;; *) echo 'usage: build.sh [heartbeat|uart_echo|vm|cpython]' >&2; exit 2;; esac
for tool in xst ngdbuild map par trce bitgen; do
    command -v "$tool" >/dev/null || { echo "Missing $tool; source ISE 14.7 settings64.sh first." >&2; exit 1; }
done
# Override only after checking physical FPGA marking. Manual specifies -3;
# older C.2 schematic labels -2, so board verification remains mandatory.
part=${ATLYS_PART:-xc6slx45-3-csg324}
build="$root/build/atlys/$design"
mkdir -p "$build"
cd "$build"
top="atlys_$design"
# A failed rebuild must not leave an older programming artifact looking current.
rm -f "$top.bit" timing.twr
cat "$root/boards/atlys/revc_common.ucf" > design.ucf
printf 'verilog work "%s"\n' "$root/boards/atlys/reset_conditioner.v" "$root/boards/atlys/$top.v" > design.prj
if [[ "$design" == uart_echo || "$design" == vm || "$design" == cpython ]]; then
    cat "$root/boards/atlys/revc_uart.ucf" >> design.ucf
    printf 'verilog work "%s"\n' "$root/rtl/uart_rx.v" "$root/rtl/uart_tx.v" >> design.prj
fi
if [[ "$design" == vm ]]; then
    printf 'verilog work "%s"\n' "$root/rtl/fpga_vm.v" "$root/rtl/serial_loader.v" "$root/rtl/fpga_system.v" >> design.prj
fi
if [[ "$design" == cpython ]]; then
    printf 'verilog work "%s"\n' "$root/rtl/cpython_vm.v" "$root/rtl/serial_loader.v" "$root/rtl/cpython_system.v" >> design.prj
fi
cat > design.xst <<EOF
run
-ifn design.prj
-ifmt mixed
-ofn design
-ofmt NGC
-p $part
-top $top
-opt_mode Speed
-opt_level 1
EOF
xst -ifn design.xst -ofn synthesis.log
ngdbuild -p "$part" -uc design.ucf design.ngc design.ngd
map -w -p "$part" -o mapped.ncd design.ngd design.pcf
par -w mapped.ncd routed.ncd design.pcf
trce -v 10 -o timing.twr routed.ncd design.pcf
if ! grep -Fq 'All constraints were met.' timing.twr; then
    echo "Timing closure not established; inspect $build/timing.twr before generating a bitstream." >&2
    exit 1
fi
bitgen -w -g StartUpClk:JtagClk -g UnusedPin:Pullnone routed.ncd "$top.bit"
echo "Review $build/timing.twr and routed.par before programming $build/$top.bit"
