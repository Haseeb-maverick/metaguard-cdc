# MetaGuard — open-source, AI-assisted CDC/RDC verification

MetaGuard finds **clock-domain-crossing (CDC)** and **reset-domain-crossing (RDC)** bugs in
Verilog/SystemVerilog RTL. It is entirely software and uses only free tools.

| Stage | What it does | Engine |
|---|---|---|
| 1. Structural analysis | Infers clock and reset domains, recognises synchronizers, and flags unsafe crossings | Yosys netlist + Python graph analysis |
| 2. Triage | Collapses bit-level findings into root-cause groups, then clusters them into families | rules + TF-IDF / agglomerative clustering |
| 3. Explain / fix | Explains each group and proposes RTL fixes. LLM fixes are **re-verified** before they are accepted | offline templates, or any LLM (Anthropic API, Ollama, OpenAI-compatible) |
| 4. Formal | Proves or refutes Gray coding of every multi-bit synchronizer | SymbiYosys (ABC PDR, BMC, k-induction, cover) |
| 5. Simulation SVA | Emits a `bind` file of CDC assertions for your testbench | Questa / VCS / Xcelium / Verilator |
| 6. Metastability injection | Re-runs your own testbench with random one-cycle synchronizer delays to expose reconvergence bugs | Icarus Verilog / Verilator |
| 7. CDC-Bench | A labelled benchmark of hand-written and mutated designs, with a precision/recall harness | Python |

The LLM never decides whether a crossing is safe. Structural analysis finds the crossing,
and formal proof or simulation confirms it. The LLM only explains, and its edits are
applied to copies and re-checked before they are accepted.

---

## Install (Ubuntu / WSL)

```bash
sudo apt install yosys iverilog verilator          # Yosys >= 0.33
# Formal (optional): SymbiYosys + a solver. Easiest is the OSS CAD Suite:
#   https://github.com/YosysHQ/oss-cad-suite-build/releases  (contains yosys, sby, yices, abc)
# or: pip install yices-solver  and install sby from https://github.com/YosysHQ/sby
git clone <this repo> && cd metaguard
pip install -e .            # installs the `metaguard` command
pytest -q                   # 29 tests; formal/simulation tests skip if a tool is missing
```

No Yosys at all? Run `pip install yowasp-yosys` (WebAssembly build). MetaGuard finds it
automatically.

## Quick start

```bash
# 1. starter config: detected clocks, resets, and which domain each input feeds
metaguard init examples/soc_lite/soc_lite.v -t soc_lite --write soc_lite.yaml

# 2. analysis + HTML/JSON report (exit code 1 if errors -> usable in CI)
metaguard analyze examples/cdc_bugs/cdc_bugs.v -t cdc_bugs -c examples/cdc_bugs/metaguard.yaml -o out
#   open out/report.html

# 3. also prove Gray coding formally and write simulation assertions
metaguard analyze examples/async_fifo/async_fifo.v -t async_fifo \
    -c examples/async_fifo/metaguard.yaml -o out --formal --sva

# 4. metastability-injection simulation with YOUR testbench
metaguard sim examples/reconvergence/reconv.v -t reconv -c examples/reconvergence/metaguard.yaml \
    --tb examples/reconvergence/tb_reconv.v --seeds 20 -o out_sim   # --sim iverilog|verilator|questa
#   -> baseline PASS; METASTABILITY_SENSITIVE: k/20 injected seeds fail

# 5. LLM explanations (optional) with automatic fix validation
export ANTHROPIC_API_KEY=...            # or a local model: --llm openai --llm-url http://localhost:11434/v1
metaguard analyze design.v -t top -c cfg.yaml --llm anthropic --validate-fixes

# 6. benchmark
metaguard bench generate --dir cdc_bench && metaguard bench evaluate --dir cdc_bench --formal
```

Other options: `-D DEF`, `-I incdir`, `-P PARAM=VALUE` (top-level parameter override),
`--frontend slang` (if the yosys-slang plugin is installed, for heavier SystemVerilog),
`--fail-on error|warning|never`, `--show-info`.

## Configuration (`metaguard.yaml`)

```yaml
clocks:                      # clocks with the same group are synchronous
  wclk: {group: W}
  rclk: {group: R}
resets:
  rst_n: {synchronized: false}     # true = already synchronized outside this block
inputs:                      # clock each primary input is synchronous to, or async
  wdata: wclk
  irq_n: async
derived_clocks_synchronous: true   # clocks made by flops (dividers) join their parent group
min_sync_stages: 2
waivers:
  - {rule: RECONVERGENCE, dst: "status_*", reason: "independent status bits"}
```

Without a config, every clock input is treated as its own asynchronous domain, and inputs
with no declared domain are not checked. `init` writes a starting config for you.

## Rules

| Rule | Severity | Meaning |
|---|---|---|
| NO_SYNC | ERROR | Async signal captured without a multi-flop synchronizer (single flop, or through logic) |
| COMB_BEFORE_SYNC | ERROR | Combinational logic in front of the first synchronizer flop (glitch capture) |
| SYNC_FANOUT | ERROR | First, possibly metastable, synchronizer stage drives logic |
| SYNC_STAGES | ERROR | Fewer stages than `min_sync_stages` |
| FIFO_UNSYNC | ERROR | Memory read across domains without synchronized pointers both ways |
| RESET_DOMAIN_MISMATCH | ERROR | Flops reset by a reset synchronized to another clock |
| GRAY_VIOLATION | ERROR | Formal counterexample: >1 bit of a synchronized bus changes per cycle (VCD trace) |
| MULTIBIT_SYNC | WARNING | Bus synchronized bit-by-bit. Run `--formal`; a proof waives it automatically |
| RECONVERGENCE | WARNING | Independently synchronized signals recombined |
| SYNC_DIVERGENCE | WARNING | One source synchronized more than once |
| ASYNC_RESET_UNSYNC | WARNING | Async reset deassertion not synchronized to the flop's clock |
| RESET_COMB | WARNING | Async reset driven by combinational logic |
| RDC_CROSSING | WARNING | Same clock, different async resets between source and destination flops |
| CLOCK_MUX | WARNING | Flops on a mux of asynchronous clocks |
| SYNC_OK, MUX_SYNC, FIFO_SYNC, RESET_SYNC_OK, GRAY_VERIFIED, CLOCK_GATING, DERIVED_CLOCK, UNCONSTRAINED_INPUT | INFO | Recognised structures / notes |

## Results

**CDC-Bench** (`metaguard bench`): 47 cases. 9 are hand-written designs, including an
unmodified production async FIFO by Alex Forencich (MIT). The other 38 are mutants made by 5
operators (REMOVE_STAGE, ADD_COMB, TAP_STAGE1, DUP_SYNC, RAW_RESET), with 69 labelled bugs in total.

| | TP | FP | FN | Precision | Recall |
|---|---|---|---|---|---|
| MetaGuard (rule + location must match) | 69 | 0 | 0 | 1.00 | 1.00 |
| Naive "every cross-domain capture is a bug" baseline | 37 | 153 | 32 | 0.20 | 0.54 |

Root-cause grouping cuts the review load by 2.2–2.7× on these small designs. The reduction
grows with bus width.

**Real-world design**, `forencich_axis_async_fifo` (verilog-axis), unmodified:
- default configuration: 2 MULTIBIT_SYNC warnings (the Gray pointers), 0 errors; 8 safe structures recognised (pointer synchronizers, the reset bridge, the FIFO memory read);
- `--formal`: both pointers PROVEN (unbounded, ABC PDR), so **0 open findings**;
- `-P FRAME_FIFO=1`: the commit-pointer handshake is recognised as MUX_SYNC, and 3 RECONVERGENCE warnings (status signals combined) are flagged for review.

**Metastability injection.** On `reconvergence/`, zero-delay simulation passes, while
injected runs fail on several seeds (iverilog and Verilator). On the correct async FIFO and
pulse synchronizer, every injected seed passes, so there are no false alarms.

**Be honest about these numbers.** CDC-Bench labels were written by the same author as the
tool, so a perfect score shows internal consistency, not general accuracy. The useful next
steps are to run other tools on the mutant `.v` files (for example Vivado `report_cdc` or
Questa CDC) and to add designs written by other people.

## How it works

1. **Elaboration.** Yosys runs `proc; flatten; opt_dff; memory -nomap` and writes a JSON
   netlist. `opt_merge` is deliberately skipped, because it would merge duplicate
   synchronizers and hide divergence.
2. **Bit graph** (`netlist.py`). Every flop, latch and memory bit becomes a storage node.
   Combinational cells become per-bit dependencies, kept precise for bitwise operators and
   muxes. `sources(bit)` walks back to storage elements and inputs.
3. **Domains** (`analysis.py`). Each clock pin is traced through buffers, inverters, gating
   and muxes to a root port, or to a flop for derived clocks. The root is then mapped to a
   group from the config.
4. **Synchronizers.** A flop whose D is a direct wire from another domain, followed by
   same-domain flops wired D-to-Q, forms a chain. Captures enabled by a synchronized
   qualifier are classified as MUX_SYNC.
5. **Formal** (`formal.py`). The same netlist is written back to Verilog with
   `-norename` and `default_nettype none`, and a checker is appended. Checker assumptions:
   the source register is reset at start, and every clock toggles at least every 3 steps.
   Checking starts once the reset has actually been applied. Engines run in this order:
   ABC PDR, then BMC, then k-induction, then a cover check for vacuity.
6. **Injection** (`metainject.py`). An `mg_meta_inj` cell is inserted in front of every
   first synchronizer stage. In each cycle it randomly passes either the new value or
   the previous cycle's value (`+mg_seed=N`, `+mg_meta_off`).

## Limitations (v0.1)

- Reconvergence is checked combinationally, in the cycle where signals recombine. Deeper
  sequential reconvergence needs metastability-injection simulation.
- Reset checks cover asynchronous resets. Glitch analysis of synchronous resets is not done.
- No SDC import. Clock relationships come from the YAML file.
- SystemVerilog support is limited by Yosys's `read_verilog -sv`. Use `--frontend slang` for
  interfaces and packages.
- The SVA bind file is tested with Questa Sim 2024.1 (and Verilator). In Questa the bind
  lives in a wrapper module, which must be given to vsim as a second top, otherwise no
  assertion is elaborated:
  `vlog -sv rtl.v top_cdc_checks.sv tb.sv; vsim -c tb mg_cdc_bind_<top> -do "run -all"`.
- `CDC_STABLE` samples the source on the destination clock. A source change that comes and
  goes entirely between two destination edges is invisible to it (on the fast-pulse test it
  fired 11 times while 60 of 100 pulses were lost).
- Formal checks are skipped for buses driven straight from primary inputs.
- The netlist is elaborated with fixed parameters (`-P`), so testbenches used with
  `inject`/`sim` must not override them.

## Layout

```
metaguard/   yosys.py netlist.py analysis.py triage.py explain.py formal.py sva.py
             metainject.py sim.py bench.py report.py api.py cli.py config.py
examples/    9 designs, each with metaguard.yaml + expected.yaml (+ testbenches)
tests/       pytest suite
```

License: MIT (`examples/forencich_axis_async_fifo` keeps its own MIT notice).
