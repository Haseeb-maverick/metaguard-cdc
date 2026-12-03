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

Commercial CDC checkers exist, but they are expensive. MetaGuard does the same kind of analysis with free tools.

## 2. Related work

> **Placeholder.** Insert the separate literature survey here.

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
LLM only writes explanations and suggests edits, and an edit is accepted only if re-analysis shows the finding
gone and no new error.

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
| "Every crossing is a bug" baseline | 42 | 211 | 40 | 0.17 | 0.51 |

With `--formal` the totals are the same.

### 5.2 Comparison with Quartus

Vivado was not available, so the comparison uses the Design Assistant in Quartus Prime Lite 17.1. It has three
CDC rules (D101 to D103) and five reset rules (R101 to R105). Each case got an SDC file with the same clock information as MetaGuard.

- **Quartus missed:** duplicated synchronizers, some reset-domain crossings, the clock mux, and crossings that start at an input pin.
- **Quartus false alarms:** mostly data protected by a handshake or a FIFO, which it does not recognise.
- **MetaGuard missed:** nothing that Quartus found, among the 47 adjusted findings reviewed by hand. The other 143
  raw findings were excluded by rule, not reviewed one by one. 139 of them are resets that the configuration declares as
  already synchronized, so they depend on that declaration being right.

On the Ethernet MAC, Quartus raised fewer false alarms (4 against 6) but found 1 of the 2 real issues.

### 5.3 Designs written by other people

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

### 5.4 The UART and the FIR filter

Both original designs have one clock, so two-clock versions were built around the unchanged source files.

| Design | CDC findings | Formal | 20 injection seeds |
|---|---|---|---|
| `uart_2clk` | 0 | No multi-bit buses | All pass |
| `fir_2clk` | 0 | Both FIFO pointers proven | All pass |

The FIR testbench found one real bug that MetaGuard has no rule for: the first sample was lost if it arrived
before the FIFO's synchronized reset had released. The design now has a ready output.

### 5.5 Threats to validity

- The labels were written by the MetaGuard project. Only three designs had their expected findings written down before the tool ran.
- The mutants break the same structures that MetaGuard looks for, which favours it.
- Quartus Design Assistant is a general checker. A dedicated CDC tool would be a stronger comparison.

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
