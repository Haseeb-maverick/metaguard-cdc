<p align="center"><img src="docs/img/banner.svg" alt="MetaGuard: open-source CDC/RDC verification for Verilog and SystemVerilog, by Syed Haseeb Ahmed" width="100%"></p>

# MetaGuard: open-source CDC/RDC verification for Verilog/SystemVerilog

Author: Syed Haseeb Ahmed ([@Haseeb-maverick](https://github.com/Haseeb-maverick)), NED University of Engineering & Technology

[![ci](https://github.com/Haseeb-maverick/metaguard-cdc/actions/workflows/ci.yml/badge.svg)](https://github.com/Haseeb-maverick/metaguard-cdc/actions/workflows/ci.yml)

MetaGuard finds **clock-domain-crossing (CDC)** and **reset-domain-crossing (RDC)** bugs in
Verilog and SystemVerilog. These bugs pass ordinary simulation and fail at random in hardware.
It uses only free tools.

**On CDC-Bench (62 cases, 82 labelled bugs): 82 found, 6 false alarms, 0 missed** ([results](#results)).

![MetaGuard HTML report for the cdc_bugs example](docs/img/report.png)

<sub>Regenerate with `python scripts/screenshot_report.py` (needs Yosys and Chrome or Edge).</sub>

| Stage | What it does | Engine |
|---|---|---|
| Structural analysis | Infers clock and reset domains, recognises synchronizers, flags unsafe crossings | Yosys netlist + Python |
| Triage | Groups bit-level findings by root cause, then clusters similar groups | Rules, TF-IDF clustering |
| Explain and fix | Explains each group and suggests RTL fixes | Offline templates, or an LLM |
| Formal | Proves or refutes Gray coding of synchronized buses | SymbiYosys |
| Assertions | Writes a `bind` file of CDC checks for your testbench | Questa, Verilator, VCS, Xcelium |
| Metastability injection | Re-runs your testbench with random synchronizer delays | Icarus, Verilator, Questa |

The LLM never decides whether a crossing is safe. Its edits are applied to copies and re-analysed.
An edit is accepted only if the finding is gone, no new warning or error appears, and the crossing still
exists in a form MetaGuard recognises as safe. Deleting the logic does not count as a fix.

## 60-second quick start

Ubuntu 24.04 or WSL:

```bash
sudo apt install yosys iverilog
git clone https://github.com/Haseeb-maverick/metaguard-cdc && cd metaguard-cdc
python3 -m venv .venv && . .venv/bin/activate && pip install -e .

metaguard analyze examples/cdc_bugs/cdc_bugs.v -t cdc_bugs -c examples/cdc_bugs/metaguard.yaml -o out
# open out/report.html
```

On your own design:

```bash
metaguard init my_design.v -t my_top --write cfg.yaml    # detects clocks, resets, inputs: review it
metaguard analyze my_design.v -t my_top -c cfg.yaml -o out
```

The exit code is 1 if errors are found, so it can gate CI. [`examples/`](examples/README.md) lists
every design in the repository and what MetaGuard should report on it.

<details><summary>Other installs: Windows, formal tools, SystemVerilog</summary>

- **Windows:** install the [OSS CAD Suite](https://github.com/YosysHQ/oss-cad-suite-build/releases) and put its `bin` and `lib` folders on `PATH`.
- **Formal proofs:** the OSS CAD Suite includes everything. On Ubuntu, run `pip install yices-solver click` and install [sby](https://github.com/YosysHQ/sby) with the tag that matches your Yosys version.
- **Heavier SystemVerilog:** use `--frontend slang`. It needs the yosys-slang plugin, which the OSS CAD Suite includes.
- **No Yosys:** `pip install yowasp-yosys`.

</details>

## More commands

```bash
# prove Gray coding and write simulation assertions
metaguard analyze examples/async_fifo/async_fifo.v -t async_fifo \
    -c examples/async_fifo/metaguard.yaml -o out --formal --sva

# read the clocks from an SDC file instead of the YAML config
metaguard analyze my_design.v -t my_top --sdc my_design.sdc -o out

# run your own testbench with random synchronizer delays (--sim iverilog|verilator|questa)
metaguard sim examples/reconvergence/reconv.v -t reconv -c examples/reconvergence/metaguard.yaml \
    --tb examples/reconvergence/tb_reconv.v --seeds 20 -o out_sim

# LLM explanations; suggested fixes are re-checked
metaguard analyze my_design.v -t my_top -c cfg.yaml --llm anthropic --validate-fixes

# benchmark
metaguard bench generate --dir cdc_bench && metaguard bench evaluate --dir cdc_bench --formal
```

Also: `-D DEF`, `-I dir`, `-P PARAM=VALUE`, `--fail-on error|warning|never`, `--show-info`,
`--expand` (open the first error in the HTML report).

## Configuration

```yaml
clocks:                      # clocks with the same group are synchronous
  wclk: {group: W}
  rclk: {group: R}
resets:
  rst_n: {synchronized: false}     # true = already synchronized outside this block
inputs:                      # the clock each input is synchronous to, or async
  wdata: wclk
  irq_n: async
derived_clocks_synchronous: true   # clocks made by flops (dividers) join their parent group
min_sync_stages: 2
waivers:
  - {rule: RECONVERGENCE, dst: "status_*", reason: "independent status bits"}
```

Without a config, every clock is its own asynchronous domain, and inputs with no declared domain are
not checked.

With `--sdc`, MetaGuard reads `create_clock` on ports and `set_clock_groups -asynchronous`, and
ignores everything else. A clock that is in no asynchronous group while others are is checked as
asynchronous.

## Rules

| Rule | Severity | Meaning |
|---|---|---|
| NO_SYNC | ERROR | Asynchronous signal captured without a multi-flop synchronizer |
| COMB_BEFORE_SYNC | ERROR | Combinational logic in front of the first synchronizer flop |
| SYNC_FANOUT | ERROR | The first, possibly metastable, synchronizer stage drives logic |
| SYNC_STAGES | ERROR | Fewer stages than `min_sync_stages` |
| FIFO_UNSYNC | ERROR | Memory read across domains without synchronized pointers both ways |
| RESET_DOMAIN_MISMATCH | ERROR | Flops reset by a reset synchronized to another clock |
| GRAY_VIOLATION | ERROR | Formal counterexample: several bits of a synchronized bus change at once |
| MULTIBIT_SYNC | WARNING | Bus synchronized bit by bit. A `--formal` proof waives it |
| RECONVERGENCE | WARNING | Separately synchronized signals recombined, up to 2 flops after the synchronizers |
| SYNC_DIVERGENCE | WARNING | One source synchronized more than once |
| ASYNC_RESET_UNSYNC | WARNING | Asynchronous reset released without synchronization |
| RESET_COMB | WARNING | Asynchronous reset driven by combinational logic |
| RDC_CROSSING | WARNING | Same clock, different asynchronous resets |
| CLOCK_MUX | WARNING | Flops on a mux of asynchronous clocks |

Safe structures (SYNC_OK, MUX_SYNC, FIFO_SYNC, RESET_SYNC_OK and others) are listed with `--show-info`.

## Results

CDC-Bench has 62 cases with 82 labelled bugs: 16 designs, plus 46 mutants made by breaking a correct
synchronizer or reset on purpose.

**Headline, full bench (62 cases, waivers ignored): 82 found, 6 false alarms, 0 missed.**
Command: `metaguard bench evaluate`. This is the number used in every comparison below.

Underneath, from the same harness:

| MetaGuard on | Command | Found | False alarms | Missed |
|---|---|---|---|---|
| Full bench, documented waivers applied | `metaguard bench evaluate --with-waivers` | 82 | 0 | 0 |
| CI bench, 61 cases: the Ethernet MAC is left out because it needs the yosys-slang plugin | `metaguard bench evaluate`, as run in CI | 80 | 0 | 0 |

All 6 false alarms of the headline are the documented RECONVERGENCE findings in the Ethernet MAC, a known
limitation that is waived in its config. Applying the waivers removes exactly these six and hides no labelled bug;
a test checks this for every example. The CI bench has no false alarms only because the MAC, the one design that has
any, is not in it.

| Location-level score | Found | False alarms | Missed | Precision | Recall |
|---|---|---|---|---|---|
| **MetaGuard** | 82 | 6 | 0 | 0.93 | 1.00 |
| Quartus Prime 17.1 Design Assistant, adjusted | 66 | 47 | 16 | 0.58 | 0.81 |
| Quartus Prime 17.1 Design Assistant, raw | 71 | 190 | 11 | 0.27 | 0.87 |
| cdc-auto-tool 5.0.3, best case (one declaration per line) | 7 | 36 | 75 | 0.16 | 0.09 |
| cdc-auto-tool 5.0.3, files unchanged | 3 | 14 | 79 | 0.18 | 0.04 |
| "Every crossing is a bug" baseline | 42 | 211 | 40 | 0.17 | 0.51 |

Comparison, full bench with waivers ignored. With `--formal` the totals are the same. The cdc-auto-tool rows
count its `--check` findings. Adding its edge-case detector adds false alarms only (37 and 67), with no further bugs found.

**Designs written by other people** are the fairer test, because most other cases were built by
MetaGuard's own author:

| 6 third-party designs | Found | False alarms | Missed |
|---|---|---|---|
| **MetaGuard** | 5 | 6 | 0 |
| Quartus, adjusted | 3 | 6 | 2 |
| cdc-auto-tool, best case | 2 | 17 | 3 |

All 6 false alarms come from one design, the Ethernet MAC. They are
[harmless reconvergence, waived in its config](examples/forencich_eth_mac_1g/README.md#ethernet-mac-findings);
the benchmark ignores waivers and still counts them. The real findings include an SPI slave whose
first synchronizer flop drives logic, and a 2-bit speed status in the MAC that can be read wrong for a cycle.

Notes on these numbers:

- **Labels.** All labels were written by the MetaGuard project. For three designs (the SPI slave, the
  Ethernet MAC and one FIFO), the expected findings were
  [written down before the tool ran](docs/results/predictions_before_analysis.md). The labels for false alarms
  in the MAC were added after reviewing the output.
- **Quartus.** It is a general design checker, not a dedicated CDC tool, and it saw the same clock
  information as MetaGuard. "Adjusted" ignores reset findings that an SDC file cannot express and accepts
  a reconvergence report that names the synchronizers. The 47 false alarms left after that were reviewed by hand, and none
  was a real bug. The other 143 raw ones were not reviewed one by one: 139 are resets that the config declares
  as already synchronized, and 4 are reconvergence reports.
  See the [full table](docs/results/quartus_comparison.txt).
- **cdc-auto-tool** reads the source text with regular expressions, one top module at a time. It does not
  recognise escaped names, so it finds 2 of the 66 bugs in the mutants, which Yosys writes as flattened Verilog.
  Its 36 unmatched findings were reviewed, and we found none to be a real bug. They are mostly stages of correct
  synchronizers and data behind handshakes. Method, evidence and the full review:
  [cdc_auto_tool_review.md](docs/results/cdc_auto_tool_review.md).
- **Not compared:** Vivado `report_cdc` (not installed here), Questa CDC and SpyGlass.

**Metastability injection.** On `reconvergence`, normal simulation passes and 20 of 20 injected seeds fail.
On the correct FIFO, pulse synchronizer, UART and FIR designs, all 20 seeds pass.

**Speed.** The largest configuration tried, the Ethernet MAC with a 64-bit bus, takes about 0.6 s of CPU after Yosys.

## Related open-source tools

MetaGuard is not the first open-source CDC checker. The tools below were read or run on 2026-12-11.
"Measured here" is on CDC-Bench, the 62 cases above.

| Tool | Input | Synchronizer recognition | Reset checks | Formal | Fixes | Published accuracy | Measured here |
|---|---|---|---|---|---|---|---|
| [cdc-auto-tool](https://pypi.org/project/cdc-auto-tool/) 5.0.3 | Regular expressions on the source, top module only | Instances named `cdc_synchronizer`, fixed register names, or an attribute | Async reset, by reset name only | No | Inserts bridges and constraints. In the published wheel, the fix-verification modules fail to import | None | 3 to 7 of 82 found |
| [Bedrock `cdc_snitch`](https://berkeleylab.github.io/Bedrock/_gen_md/build-tools/cdc_snitch_md.html) (LBNL) | Yosys JSON netlist | None: intentional crossings are marked with an attribute, and their design is not checked | Flops with asynchronous inputs are not checked | No | No | None | Not run |
| [OpenCDC](https://fossunited.org/hack/fosshack26/p/6r2q817j82) ([repo](https://github.com/aashishniranjanb/OpenCDC)), FOSS Hack 2026 | Yosys JSON netlist | None yet: `checker.py` reports every direct flop-to-flop net between two clocks; README status "initial scaffold" | Listed on the hackathon page, not in the code | No | No | None | Not run |
| [Vivado `report_cdc`](https://docs.amd.com/r/2025.2-English/ug906-vivado-design-analysis/Understanding-the-Clock-Domain-Crossings-Report-Rules) (closed source) | Vivado design | Yes: rules CDC-1 to CDC-26 | Async clear/preset synchronization (CDC-7 to CDC-9) | No | No | None | Not run (not installed) |
| Quartus Prime 17.1 Design Assistant (closed source) | Quartus synthesis netlist | D101 to D103 | R101 to R105 | No | No | None | 66 of 82, 47 false alarms (adjusted) |
| **MetaGuard** | Yosys netlist | Chains, handshakes, FIFOs, reset synchronizers | Unsynchronized release, domain mismatch, reset from logic, RDC | SymbiYosys | Suggested by an LLM, accepted only after re-analysis | This table | 82 of 82, 6 false alarms |

**What is distinctive** is the combination, not any single part:
- analysis of the Yosys netlist rather than the source text;
- SymbiYosys proofs of Gray coding, run as PDR, BMC and a cover check;
- reset-domain-crossing rules;
- LLM fixes accepted only after MetaGuard re-analyses them;
- a labelled benchmark with measured precision and recall, on which other tools are scored the same way.

## How it works

1. **Elaboration.** Yosys flattens the design and writes a JSON netlist. `opt_merge` is skipped, because it would merge duplicate synchronizers and hide the bug.
2. **Bit graph** (`netlist.py`). Every flop, latch and memory bit becomes a node, with exact per-bit dependencies.
3. **Domains** (`analysis.py`). Each clock pin is traced back to a port or a flop, then mapped to a group.
4. **Synchronizers.** A flop fed directly from another domain, followed by flops wired D to Q, is a synchronizer. Data captured under a synchronized enable is a handshake.
5. **Formal** (`formal.py`). A checker is added to the netlist and run through ABC PDR, BMC, k-induction and a cover check, which catches proofs that hold only because nothing happens.
6. **Injection** (`metainject.py`). A cell in front of every synchronizer randomly delivers the old value for one cycle.

## Limitations

- **Reconvergence** is checked up to 2 flops after the synchronizers. For deeper cases, use `metaguard sim`.
- **Harmless reconvergence** is reported too. MetaGuard sees that two synchronized signals meet, but not whether the logic tolerates one arriving late. Review these findings, and waive the safe ones with a reason, as in [the Ethernet MAC](examples/forencich_eth_mac_1g/README.md#ethernet-mac-findings).
- **Independent bits** (INDEPENDENT_BITS) are assumed not to be combined outside the analysed design, when they leave on separate outputs.
- **Black boxes** that drive nothing are deleted by Yosys unless marked `(* keep *)`, so crossings into them are not seen.
- **Resets:** only asynchronous resets are checked. Data sent before a synchronized reset has released is not detected.
- **Formal** checks skip buses driven straight from inputs. On the Ethernet MAC, the FIFO pointers give VACUOUS (no conclusion): within the bound (`--formal-depth`, 30 steps by default, 24 in the benchmark) the cover check never sees them move, because they only move after a whole frame.
- **SDC:** variables, port wildcards and generated clocks are not supported.
- **`CDC_STABLE` assertions** miss a source change that comes and goes between two destination clock edges.
- **Questa** needs the generated wrapper as a second top: `vsim -c tb mg_cdc_bind_<top>`.
- **`inject` and `sim`** use fixed parameters, so testbenches must not override them.
- **Open review findings**, including FIFO pointers that are not tied to the memory, buses whose stages have
  different names, and several clocks from one black box: [docs/KNOWN_ISSUES.md](docs/KNOWN_ISSUES.md).

## Cite

```bibtex
@software{metaguard,
  title  = {MetaGuard: open-source CDC and RDC verification for Verilog},
  author = {Ahmed, Syed Haseeb},
  year   = {2026},
  url    = {https://github.com/Haseeb-maverick/metaguard-cdc}
}
```

## Licence

MIT. Third-party designs in `examples/` keep their own MIT or Apache 2.0 licences.
