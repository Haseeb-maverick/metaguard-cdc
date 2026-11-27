#!/usr/bin/env bash
# Compile and run RTL + a MetaGuard SVA bind file + a testbench in Questa (vlib/vlog/vsim -c).
# usage: scripts/questa_sva.sh <workdir> "<tb_top> [mg_cdc_bind_<dut>]" <file>...
# Prints the vsim transcript; the last lines summarise how many MetaGuard assertions fired.
set -euo pipefail
work="$1"; top="$2"; shift 2
mkdir -p "$work"
files=()
for f in "$@"; do files+=("$(cd "$(dirname "$f")" && pwd -W 2>/dev/null || pwd)/$(basename "$f")"); done
cd "$work"
rm -rf work
vlib work >/dev/null
vlog -sv -quiet "${files[@]}"
vsim -c -quiet -voptargs=+acc -assertdebug -onfinish stop $top -do "run -all; assertion report -recursive /*; quit -f" | tee vsim.log
echo "--- MetaGuard assertion failures: $(grep -c 'MetaGuard CDC_' vsim.log || true)"
