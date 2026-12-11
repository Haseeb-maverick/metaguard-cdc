# MetaGuard: finding clock-domain-crossing bugs in RTL

## 1. Problem and motivation

A digital design often has several clocks that are not related to each other. When a signal crosses from
one clock to another, the receiving flip-flop can sample it exactly while it changes. The flip-flop may then
become *metastable*: its output takes an unpredictable time to settle, and settles to either value.

Designers handle this with known structures, such as two-flop synchronizers, Gray-coded pointers and
request/acknowledge handshakes. A missing or broken structure is a clock-domain-crossing (CDC) bug. Resets
have the same problem when they are released (reset-domain crossing, RDC).

These bugs are hard to find for two reasons:

- **Simulation hides them.** RTL simulation has no setup or hold times, so a flip-flop always captures a clean value.
- **Hardware shows them rarely.** A failure depends on clock phase, temperature and voltage, so it looks random.

Commercial CDC checkers exist, but they are expensive. A few open-source checkers exist too (section 2.1). MetaGuard
builds on free tools, and its contribution is the combination described in section 2.2, not being the first.

## 2. Related work

<<PASTE LITERATURE SURVEY HERE>>

### 2.1 Open-source and vendor CDC tools

These tools were read or run on 2026-12-11. Only pages that were opened are cited.

- **cdc-auto-tool 5.0.3** ([PyPI](https://pypi.org/project/cdc-auto-tool/)). A Python tool that finds crossings and
  inserts synchronizer "bridges". Its source (the PyPI wheel; the GitHub repository it links to returns 404) shows that
  it reads the source text with regular expressions, one top module at a time. It treats every distinctly named clock as
  asynchronous. It recognises a synchronizer only as an instance named `cdc_synchronizer`, a register from a fixed list
  of names, or an attribute. Its Gray-code check is based on signal names. It has no formal check and no
  reset-domain-crossing rules. In the published wheel, the fix-verification modules fail to import, so its CLI does
  not re-check its own fixes. It publishes no accuracy
  figures. Section 5.3 scores it on CDC-Bench; the details are in
  [cdc_auto_tool_review.md](results/cdc_auto_tool_review.md).
- **Bedrock `cdc_snitch`** ([documentation](https://berkeleylab.github.io/Bedrock/_gen_md/build-tools/cdc_snitch_md.html)),
  from Lawrence Berkeley National Laboratory. A Python script that reads Yosys's JSON netlist and labels each register
  OK1, OKX/CDC or BAD. Intentional crossings are marked with an attribute. The page states that the tool cannot know
  whether those crossings are designed correctly, that flops with asynchronous inputs are not checked, and that
  dual-port memories are ignored.
- **OpenCDC** ([FOSS Hack 2026 page](https://fossunited.org/hack/fosshack26/p/6r2q817j82),
  [repository](https://github.com/aashishniranjanb/OpenCDC)). A hackathon project that also reads Yosys JSON netlists.
  The page lists missing synchronizers and async reset crossings as targets. At the time of reading, the repository
  README said "Initial scaffold complete". Its `checker.py` reports every net that goes directly from a flop in one
  clock to a flop in another, with no synchronizer recognition yet.
- **Vivado `report_cdc`**
  ([UG906, report rules](https://docs.amd.com/r/2025.2-English/ug906-vivado-design-analysis/Understanding-the-Clock-Domain-Crossings-Report-Rules)).
  A closed-source, structural CDC report with rules CDC-1 to CDC-26. Among them are unsynchronized single- and multi-bit
  crossings, unsynchronized async clear/preset, combinational logic and fanout around synchronizers, and mux-controlled
  crossings. It was not available for this work.
- **Quartus Prime Design Assistant.** A closed-source checker with CDC rules D101 to D103 and reset rules R101 to R105
  in the Lite 17.1 version used here (section 5.2).

### 2.2 MetaGuard's contribution

None of the parts is new on its own. The distinctive part is that they are combined and measured:
- the analysis works on the Yosys netlist, not on the source text;
- Gray coding of synchronized buses is proven with SymbiYosys (PDR, then BMC and a cover check);
- it has reset-domain-crossing rules;
- LLM-suggested fixes are accepted only after MetaGuard re-analyses them;
- a labelled benchmark measures precision and recall, and other tools are scored on it the same way.

## 3. Architecture

```mermaid
flowchart TD
  RTL[Verilog / SystemVerilog] --> Y[Yosys: elaborate and flatten]
  CFG[YAML config or SDC clocks] --> A
  Y --> N[Bit-level netlist graph]
  N --> A[Structural CDC and RDC analysis]
  A --> T[Root-cause grouping]
  T --> R[HTML and JSON report]
  A --> F[Formal Gray-code check]
  F --> T
  A --> S[Assertions for simulation]
  A --> I[Metastability injection]
  T --> L[Explanations, optional LLM]
  L -->|suggested edits are re-analysed| A
```

Every decision about safety comes from the structural analysis, a formal proof or a simulation. The optional
LLM only writes explanations and suggests edits. An edit is accepted only if re-analysis shows three things: the
finding is gone, there is no new warning or error, and the same pair of clock domains still has a crossing that is now
recognised as safe. Without the last condition, deleting the crossing or moving it to the source clock would count as a fix.

## 4. Algorithms

### 4.1 Domain inference

Each clock pin is traced backwards through buffers, inverters, gates and muxes to its source: an input port or
a flip-flop (a divided clock). Sources are mapped to clock groups from the configuration. Two clocks in
different groups are treated as asynchronous. A mux of asynchronous clocks becomes a domain of its own.

### 4.2 Synchronizer recognition

A flip-flop is the first stage of a synchronizer if its data input is a direct wire from another domain. The
chain continues while each stage drives a flip-flop of the same domain, D to Q. The chain is safe if it has
enough stages and only its last required stage drives logic.

Data that is captured under an enable from a safe synchronizer is a handshake (MUX_SYNC). A memory read across
domains is an asynchronous FIFO if pointers are synchronized in both directions.

### 4.3 Rules

Every remaining crossing becomes a finding, such as NO_SYNC, COMB_BEFORE_SYNC or SYNC_FANOUT. The README lists
all rules. Two rules need more than one crossing:

- **RECONVERGENCE:** two separately synchronized signals are combined. Each can arrive one cycle late on its
  own, so their combination can be wrong for a cycle. MetaGuard follows each signal for up to 2 flip-flops after its
  synchronizer, as long as they depend on that signal alone.
- **SYNC_DIVERGENCE:** one signal is synchronized twice, so the two copies can differ for a cycle.

### 4.4 Formal check

A bus synchronized bit by bit is safe if at most one bit changes at a time. MetaGuard writes this as an
assertion on the real netlist and runs, in order: ABC PDR (an unbounded proof), bounded model checking,
k-induction, and a cover check that the bus really does change.

Assumptions of the proof:

- the source register is reset at the start;
- every clock changes at least once every 3 steps of the model;
- checking starts once the reset has taken effect.

### 4.5 Metastability injection

A cell is placed in front of every synchronizer. When the incoming signal changes, the cell randomly passes the
new value or the previous one, so the crossing takes one extra cycle at random. The designer's own testbench then runs with many
random seeds. A test that passes without injection and fails with it depends on synchronizer timing.

## 5. Evaluation

Every number comes from a command recorded in [PROGRESS.md](PROGRESS.md).

### 5.1 CDC-Bench

CDC-Bench has 62 cases with 82 labelled bugs: 16 designs, and 46 mutants made by breaking a correct structure.

| Location-level score | Found | False alarms | Missed | Precision | Recall |
|---|---|---|---|---|---|
| MetaGuard | 82 | 6 | 0 | 0.93 | 1.00 |
| Quartus Design Assistant, adjusted | 66 | 47 | 16 | 0.58 | 0.81 |
| Quartus Design Assistant, raw | 71 | 190 | 11 | 0.27 | 0.87 |
| cdc-auto-tool 5.0.3, best case (one declaration per line) | 7 | 36 | 75 | 0.16 | 0.09 |
| cdc-auto-tool 5.0.3, files unchanged | 3 | 14 | 79 | 0.18 | 0.04 |
| "Every crossing is a bug" baseline | 42 | 211 | 40 | 0.17 | 0.51 |

The table is the full bench with waivers ignored. With `--formal` the totals are the same.

**Three MetaGuard numbers, measured with the same harness:**

| MetaGuard on | Command | Found | False alarms | Missed |
|---|---|---|---|---|
| Full bench, 62 cases, waivers ignored (the score used in the comparison) | `metaguard bench evaluate` | 82 | 6 | 0 |
| Full bench, 62 cases, documented waivers applied | `metaguard bench evaluate --with-waivers` | 82 | 0 | 0 |
| CI bench, 61 cases: without the yosys-slang plugin the Ethernet MAC is left out | `metaguard bench evaluate`, as in CI | 80 | 0 | 0 |

All 6 false alarms of the full bench are the documented, waived RECONVERGENCE findings in the Ethernet MAC, a known
limitation. Applying the waivers removes exactly these six and hides no labelled bug; a test checks this for every
example. The 80 / 0 / 0 in CI is lower only because the MAC, the one design with false alarms, needs slang.

### 5.2 Comparison with Quartus

Vivado was not available, so the comparison uses the Design Assistant in Quartus Prime Lite 17.1. It has three
CDC rules (D101 to D103) and five reset rules (R101 to R105). Each case got an SDC file with the same clock information as MetaGuard.

- **Quartus missed:** duplicated synchronizers, some reset-domain crossings, the clock mux, and crossings that start at an input pin.
- **Quartus false alarms:** mostly data protected by a handshake or a FIFO, which it does not recognise.
- **MetaGuard missed:** nothing that Quartus found, among the 47 adjusted findings reviewed by hand. The other 143
  raw findings were excluded by rule, not reviewed one by one. 139 of them are resets that the configuration declares as
  already synchronized, so they depend on that declaration being right.

On the Ethernet MAC, Quartus raised fewer false alarms (4 against 6) but found 1 of the 2 real issues.

### 5.3 Comparison with cdc-auto-tool

`scripts/compare_cdc_auto_tool.py` runs cdc-auto-tool 5.0.3 from its own virtual environment and scores it in the same
way as Quartus:
- location-level matching against the same labels;
- the tool's crossing (a source signal and two clock names) mapped to the registers that read the signal in a
  destination-clock block.

The tool skips declarations that list several names (`reg [7:0] a, b;`), so a second run rewrites these one per line
first. That run is its best case.

- **Mutants:** 2 of 66 found. Yosys writes them as flattened Verilog with escaped names, which its regular expressions
  do not match.
- **Hand-written and third-party designs:** best case 5 of 21 labels found, for example both issues in the SPI slave.
  It has no rules for synchronizer fan-out, duplicated synchronizers, reconvergence or reset-domain mismatch.
- **Unmatched findings:** all 36 in the best case were checked against the RTL, and we found none to be a real bug. Most are
  stages of correct synchronizers or data behind a handshake. One comes from a clock name that appears only in a
  comment.
- **Where it could beat MetaGuard:** it found no labelled bug that MetaGuard missed. It does more than MetaGuard in
  one respect: it inserts synchronizers and writes timing constraints, which MetaGuard leaves to the designer.

### 5.4 Designs written by other people

| Design | Real findings | False alarms |
|---|---|---|
| SPI slave (nandland) | 2 | 0 |
| UART (Forencich), `rxd` wired to a pin | 1 | 0 |
| Ethernet MAC (Forencich) | 2 | 6 |
| 3 asynchronous FIFOs (Forencich, Gisselquist, Pretet) | 0 | 0 |

Testing on these designs also exposed three bugs in MetaGuard, all now fixed and tested:

- a clock used only through a mux was ignored, so its crossings were missed;
- the verdict on a handshake could depend on the order of cells in the netlist;
- unrelated bits that only shared a register name were treated as a bus.

**Ethernet MAC findings.** MetaGuard first raised 7 false alarms on this design:

- `rx_sync_reg_2`, MULTIBIT_SYNC: MetaGuard bug, fixed. The two bits are separate event toggles.
- `wr_ptr_sync_commit_reg`, RECONVERGENCE (TX and RX FIFO): limitation, waived. It is loaded only after an acknowledge.
- `wr_ptr_update_reg`, RECONVERGENCE (TX and RX FIFO): limitation, waived. A late acknowledge only delays the next request.
- `wr_ptr_update_valid_reg`, RECONVERGENCE (TX and RX FIFO): limitation, waived. It only remembers a pending update.

The last six remain false alarms in the score, because the benchmark ignores waivers. A general rule to excuse them would
be unsafe: a small test design with the same structure has a real bug.

### 5.5 The UART and the FIR filter

Both original designs have one clock, so two-clock versions were built around the unchanged source files.

| Design | CDC findings | Formal | 20 injection seeds |
|---|---|---|---|
| `uart_2clk` | 0 | No multi-bit buses | All pass |
| `fir_2clk` | 0 | Both FIFO pointers proven | All pass |

The FIR testbench found one real bug that MetaGuard has no rule for: the first sample was lost if it arrived
before the FIFO's synchronized reset had released. The design now has a ready output.

### 5.6 Threats to validity

- The labels were written by the MetaGuard project. Only three designs had their expected findings written down before the tool ran.
- The mutants break the same structures that MetaGuard looks for, which favours it.
- Quartus Design Assistant is a general checker, and cdc-auto-tool is a regex-based tool. A mature dedicated CDC
  tool, such as Vivado `report_cdc` or Questa CDC, would be a stronger comparison.
- The mapping of cdc-auto-tool's findings to registers was written for this comparison. A different mapping could
  change its numbers slightly. Its recall is limited mainly by what it parses, not by the mapping.

## 6. Limitations

- Reconvergence deeper than 2 flip-flops needs the injection simulation.
- Logic that tolerates a late signal by design is still reported as RECONVERGENCE.
- Synchronous resets are not checked, nor is data that arrives before a reset has released.
- The formal check can be inconclusive on large designs, as on the Ethernet MAC's FIFO pointers.

## 7. Future work

- Compare with a dedicated CDC tool, such as Vivado `report_cdc` or Questa CDC.
- Ask independent engineers to label the benchmark.
- Prove formally that logic tolerates late signals, which would remove the 6 known false alarms.
- Add a rule for data sent before a synchronized reset has released.
