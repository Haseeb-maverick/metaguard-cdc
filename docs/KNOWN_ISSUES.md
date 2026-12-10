# Known issues

These were found in an independent review on 2026-12-11 and are **not fixed**. Each one was reproduced with a small
design. The issues the same review found that are fixed (bit indices, MUX_SYNC qualifiers, fix validation, partial
waivers, mixed clock edges, relative `-o` with `--formal`, UTF-8 edits) are listed in [PROGRESS.md](PROGRESS.md),
together with their tests.

Severity: **high** can hide a real bug; **medium** gives a wrong result in a plausible case; **low** is an edge case or
a false alarm.

## High

### K1. FIFO_SYNC does not check that the pointers belong to the memory
`metaguard/analysis.py`, `_classify_crossings` (the `ok_fifo` test). A memory read across domains is accepted as an
async FIFO if *any* correct synchronizer exists in each direction between the two domains. Whether those synchronizers
carry the memory's read and write pointers is never checked.

Reproduced: a RAM is written on `clka` and read on `clkb` with a free-running local address, and two unrelated 1-bit
status synchronizers run A→B and B→A. Result: 4× `INFO FIFO_SYNC`, no FIFO_UNSYNC.

Possible fix: require the read-address cone (through flop enables) to contain a synchronized pointer from the write
domain, and the reverse for the write side.

### K2. A bus synchronized through differently named stages gets no MULTIBIT_SYNC
`metaguard/analysis.py`, `_multibit`. Bits are grouped into a bus by the base name of the first stage (`Flop.base`
removes only a trailing `[n]`).

Reproduced: a binary `cnt[1:0]` synchronized through `m0/s0` and `m1/s1` gives two `SYNC_OK` and no warning. A generate
loop of per-bit synchronizer instances (`g[0].u.meta`, `g[1].u.meta`) has the same problem.

Possible fix: group by the base name of the *source* register, then keep the INDEPENDENT_BITS test that already
exists for unrelated bits.

### K3. Several clock outputs of one black box share one domain
`metaguard/analysis.py`, `_trace` returns `logic:<cell>` and not the output pin. As a result, `tx_clk` and `rx_clk` from
the same transceiver or PLL get the same domain, and config entries for them are not used.

Reproduced: an unsynchronized `rx_clk → tx_clk` crossing through such a black box is reported as
`SYNC_OK d -> q_rx -> q_tx`.

Workaround: bring each clock in through a top-level port, or write a wrapper with a port per clock.

## Medium

### K4. A reset port captured by a single flop is not reported
`metaguard/analysis.py`, `group_of` reads only `inputs:` in the config. A reset port listed under `resets:` has no
domain as data. A flop that samples `rst_n` once and drives asynchronous resets is accepted.

Reproduced: `rq <= rst_n` driving the reset of `q`, with `rst_n: {synchronized: false}`, gives no finding.
`metaguard init` on the same design lists `rst_n` as an input on `clk`.

### K5. `synchronized: true` resets are accepted in every clock domain
`metaguard/analysis.py`, reset checks. A reset synchronized outside the block belongs to one clock, but the config
cannot say which.

Reproduced: such a reset on flops of both `clka` and `clkb` gives no RESET_DOMAIN_MISMATCH. `examples/cdc_bugs`
declares its reset this way. Its labels do not depend on it, but a real mismatch there would be missed.

Possible fix: an optional `clock:` key for a synchronized reset.

### K6. Storage without a clock is not checked
`metaguard/netlist.py` and `metaguard/analysis.py`. `$sr`, `$ff`, latches with a constant enable and memories with an
asynchronous write get no domain, so they are neither a source nor a destination of a crossing. A note is written,
except for memories. Suspected from reading, not reproduced.

## Low

### K7. Memories: only the first write clock is used, and read-port resets are ignored
`metaguard/netlist.py`, memory handling. For a true dual-port RAM, the second write port's inputs can show as false
NO_SYNC findings. `RD_ARST`/`RD_SRST` of read ports are not added to the read flops, so their reset crossings are not
checked. Suspected from reading.

### K8. A first stage that feeds two second stages is reported as NO_SYNC
`metaguard/analysis.py`, `_build_chain`. The finding is still reported, but under the wrong rule: SYNC_DIVERGENCE or
SYNC_FANOUT would describe it better. An inverter between stages also ends the chain. False alarms only; suspected
from reading.

### K9. Formal checks are not re-run on suggested fixes
`metaguard/explain.py`, `validate_edits`. A fix that would need a Gray-code proof is rejected because it adds a
MULTIBIT_SYNC warning (safe), but a correct Gray-coded fix is therefore rejected too. Running `--formal` on the
patched copy would accept it.
