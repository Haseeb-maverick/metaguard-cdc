# MetaGuard progress log

Running log of the validation / publication work. Every number here was produced by the
command shown next to it, on the machine described in Step 1.

## Step 1 — Environment check (2026-11-27)

Machine: Windows 11 Home (10.0.26300), Git Bash. Not Ubuntu: commands below are run in
Git Bash with the OSS CAD Suite and the Python `Scripts` folder put on `PATH`:

```bash
export PATH="/c/Users/<user>/AppData/Local/Programs/Python/Python311/Scripts:/c/Users/<user>/AppData/Local/Programs/Python/Python311:/c/oss-cad-suite/bin:/c/oss-cad-suite/lib:$PATH"
```

| Tool | Version (command: `<tool> --version` / `-V`) | Location |
|---|---|---|
| Python | 3.11.9 | Python311 |
| Yosys | 0.70+360 (git 5e740962d) | OSS CAD Suite 20261107 |
| Icarus Verilog | 14.0 (devel) s20260301 | OSS CAD Suite |
| SymbiYosys | present (`sby --help`) | OSS CAD Suite |
| yices-smt2 | 2.7.0 | OSS CAD Suite |
| boolector | 3.2.4 | OSS CAD Suite |
| z3 | 4.15.5 | OSS CAD Suite |
| Questa Sim | vsim 2024.1 (2024.02) | C:/questasim64_2024.1/win64 |
| Quartus Prime | **Lite 17.1.0 Build 590** | C:/intelFPGA_lite/17.1 (the `24.1std` folder only has licences, no binaries) |
| Vivado | **not installed** | — |
| Verilator | not on Windows; 5.020 in WSL Ubuntu 24.04 (found in Step 7) | WSL |

Install: `pip install -e ".[test]"` (ok).

Tests: `python -m pytest -q -rs`
```
28 passed, 1 skipped in 45.70s
SKIPPED [1] tests\test_metaguard.py:219: verilator not installed
```

Bench: `metaguard bench generate --dir $B && metaguard bench evaluate --dir $B --formal`
(`$B` = a scratch directory; Windows has no `/tmp` for native Python)
```
CDC-Bench: 47 cases (0 errors), formal=on
metric                   TP   FP   FN    prec  recall     F1
MetaGuard rule-level     69    0    0   1.000   1.000  1.000
MetaGuard location       69    0    0   1.000   1.000  1.000
naive baseline (loc.)    37  153   32   0.195   0.536  0.286
review reduction (raw findings / groups): 2.67x
```
Runtime 5 min 50 s with `--formal`.

Git: the folder was not a repository. `git init -b main` + initial commit `dcb654b`
(v0.1 imported unchanged), with the user's approval.

### Open issues after Step 1
- **Verilator unavailable.** The OSS CAD Suite's `verilator` is a Perl wrapper; under Git
  Bash it fails (`Can't locate Pod/Usage.pm`), and `verilator --binary` would also need a
  C++ compiler + make, which the Windows suite does not include. WSL Ubuntu-22.04 has
  g++/make but no Verilator, and its apt package (4.038) predates `--binary` (needs >= 5.0).
  To fix (user action, needs sudo): in WSL run
  `sudo apt install -y help2man perl flex bison libfl-dev zlib1g-dev ccache autoconf && git clone https://github.com/verilator/verilator && cd verilator && git checkout stable && autoconf && ./configure && make -j$(nproc) && sudo make install`,
  or use WSL `Ubuntu` (24.04, apt verilator 5.020). Until then the one Verilator test skips.
- No Vivado: Step 4 will use Quartus Prime Lite 17.1.

## Step 2 — Questa validation of the generated SVA (2026-11-27)

Script: `scripts/questa_sva.sh <workdir> "<tops>" <files...>` runs
`vlib work; vlog -sv -quiet <files>; vsim -c -quiet -voptargs=+acc -assertdebug -onfinish stop <tops> -do "run -all; assertion report -recursive /*; quit -f"`.
SVA files come from `metaguard analyze <rtl> -t <top> -c <cfg> -o <dir> --sva`.

### Bug found: the bind was silently ignored by Questa
First run with v0.1's `sva.py` (pulse_sync, fast testbench): the testbench printed
`TEST FAILED: sent 100 received 40` but **no assertion fired**, and
`assertion report` said `(vsim-4075) No assertions found in "/*"`. Compiling the bind file
alone gave the cause:
```
** Warning: (vlog-2650) 'bind' found in compilation unit scope. Please use -mfcu -cuname to ensure that 'bind' gets elaborated.
```
A `bind` at `$unit` scope is legal SV (and works in Verilator), but Questa's default
separate-compilation mode drops it. The README's suggested Questa command had the same
problem. **Verdict: MetaGuard bug.**

Fix (`metaguard/sva.py`): under `` `ifdef QUESTA `` (predefined by Questa's vlog) or
`+define+MG_BIND_MODULE`, the bind is wrapped in `module mg_cdc_bind_<top>`, which is
passed to vsim as a second top (`vsim tb mg_cdc_bind_<top>`). Other simulators still get
the `$unit` bind unchanged. The file header explains this.

### Results after the fix (Questa Sim 2024.1)
`assertion report` columns: Failure / Pass / Vacuous / Disable / Attempt.

| Design + testbench | Testbench | MetaGuard assertion | Fail | Pass | Expected |
|---|---|---|---|---|---|
| pulse_sync + tb_pulse_sync.v | TEST PASSED (100 pulses) | CDC_STABLE_0_tog_a | 0 | 100 | no fire ✔ |
| pulse_sync + tb_pulse_sync_fast.v (new, pulses 1 cycle apart) | TEST FAILED: sent 100 received 40 | CDC_STABLE_0_tog_a | 11 | 29 | fires ✔ |
| async_fifo + tb_async_fifo.v | TEST PASSED (400 words) | CDC_GRAY_0_u_r2w_meta | 0 | 15869 | no fire ✔ |
| | | CDC_GRAY_1_u_w2r_meta | 0 | 24384 | |
| async_fifo_binary + tb_async_fifo_binary.v (random traffic) | TEST PASSED (400 words) | CDC_GRAY_0_u_r2w_meta | 200 | 15669 | fires ✔ |
| | | CDC_GRAY_1_u_w2r_meta | 200 | 24184 | |

Notes:
- The binary FIFO's zero-delay scoreboard passes, so only the assertion exposes the bug.
  200 = half of the 400 binary increments of a 5-bit pointer (every odd->even step flips
  >= 2 bits).
- Without `-voptargs=+acc`, Questa reports pass counts of 1 (vsim-8492, assertdebug has no
  accessible objects); with it, the counts above.
- **Limitation found:** CDC_STABLE samples on the destination clock, so a source toggle that
  comes and goes between two destination edges is invisible. It fired 11 times while 60
  pulses were lost. Documented in the README.

### `metaguard sim --sim questa`
New backend in `metaguard/sim.py`: `vlib mg_work`, `vlog -sv -work mg_work`,
`vsim -c -quiet -onfinish exit -lib mg_work <tops> +mg_seed=N|+mg_meta_off -do "run -all; quit -f"`.
`** Error` / `** Fatal` were added to the default fail regex. A first version passed
`-lib C:/...`; vopt mis-parsed the drive colon (`vopt-2253 No module name found`), so the
library is now relative to the run directory.

`metaguard sim <rtl> -t <top> -c <cfg> --tb <tb> --seeds 20 --sim {questa,iverilog} -o <dir>`:

| Example | iverilog | questa |
|---|---|---|
| reconvergence | baseline PASS; METASTABILITY_SENSITIVE: 20/20 injected seeds fail | baseline PASS; METASTABILITY_SENSITIVE: 20/20 injected seeds fail |
| async_fifo | baseline PASS; ROBUST: all 20 injected seeds pass | baseline PASS; ROBUST: all 20 injected seeds pass |
| pulse_sync | baseline PASS; ROBUST: all 20 injected seeds pass | baseline PASS; ROBUST: all 20 injected seeds pass |

### Tests / bench after Step 2
- `python -m pytest -q -rs` -> `30 passed, 1 skipped` (new: `test_sva_bind_questa`,
  `test_metastability_injection_questa`, skipped when `vsim` is not on PATH; the skip is
  still Verilator).
- `metaguard bench generate/evaluate` (no formal) -> 69 TP / 0 FP / 0 FN, unchanged.

### Open
- The Verilator SVA test could not be re-run here (no Verilator). The `$unit` bind path it
  uses is unchanged except for the surrounding `` `ifdef ``.

## Step 3a — Bugs found while pointing MetaGuard at the user's designs (2026-11-27)

The user's UART lives in `Downloads/UART_QuestaSim OELFINAL/...` (spaces in the path).

1. **Paths with spaces broke every Yosys call** (MetaGuard bug).
   `metaguard init ".../UART_QuestaSim OELFINAL/.../baud_gen.sv" ...` ->
   ``ERROR: File `C:\Users\<user>\Downloads\UART_QuestaSim' not found or is a directory``.
   Paths were pasted unquoted into the Yosys script. Fix: `yosys.ys_path()` quotes every path
   (read_verilog/read_slang/read_json/write_json/write_verilog in yosys.py, bench.py,
   formal.py, metainject.py); include dirs use `-I "<dir>"` (a quoted `"-I<dir>"` token is
   not recognised as an option, which the new test caught). sby `[files]` splits on
   whitespace, so the design file is given relative to the .sby directory.
   Check: `metaguard analyze examples/async_fifo/... -o "<scratch>/formal with space" --formal`
   -> `[('gray:u_r2w.meta', 'PROVEN'), ('gray:u_w2r.meta', 'PROVEN')]`.
2. **`os.killpg` does not exist on Windows** (MetaGuard bug): a formal timeout would have
   raised AttributeError. Now uses `taskkill /F /T` there.
3. **`init` guessed `rx_serial_in: clk`** for the UART, although the RTL comment and its
   2-flop synchronizer show it is asynchronous. `init` now proposes `async` for an input that
   feeds a 2-flop chain (flop -> same-domain flop, D-to-Q, nothing else). On the repo's
   examples this reproduces the hand-written configs (`soc_lite: io_irq_n: async`,
   `cdc_bugs: ext_async: async`); a test asserts the soc_lite case.
4. Line endings: some edits had turned LF files into CRLF (Python text mode on Windows);
   all files are LF again and `.gitattributes` (`* text=auto eol=lf`) prevents a repeat.
   `metaguard/sim.py` from the Step 2 commit is renormalised in this commit.

Original single-clock UART (read in place, unchanged), `metaguard init` + `analyze`:
19 ASYNC_RESET_UNSYNC warnings, all on the port `reset`. **Correct for the block on its own**:
`uart_top` has no reset synchronizer. The user's board top
(`DE10_UART/fpga_top.sv:43-61`) does synchronize the button (async assert, 2-flop release),
so at system level the right config is `reset: {synchronized: true}`.

Tests: `31 passed, 1 skipped` (new `test_paths_with_spaces`). Bench (no formal):
69 TP / 0 FP / 0 FN.

## Step 3b — The user's UART and FIR as two-clock designs (2026-11-27)

Sources (unchanged; copied byte-for-byte, md5 checked):
`UART_QuestaSim OELFINAL/UART_QuestaSim/rtl/{baud_gen,uart_tx,uart_rx}.sv` and
`fir_project/rtl/fir_filter.v`. Both originals are single-clock, so new tops were written:
`examples/uart_2clk/uart_2clk.sv` (system clock + 14.7456 MHz baud clock, async RX line,
toggle handshakes, per-domain reset synchronizers) and `examples/fir_2clk/fir_2clk.v`
(ADC clock -> MetaGuard's Gray async FIFO -> DSP clock -> fir_filter). See each folder's
README.

### Config review (`metaguard init`)
Both generated configs were correct and needed no edits: two unrelated clock groups, raw
reset `synchronized: false` (it is synchronized inside), and every input in the right
domain. For the UART this relies on the Step 3a `init` fix (`rx_serial_in: async`).

### `metaguard analyze <files> -t <top> -c metaguard.yaml --formal --sva --show-info`
| Design | Findings | Safe structures | Formal |
|---|---|---|---|
| uart_2clk | 0 | 9: SYNC_OK x5 (RX line, tx_req, tx_ack, rx_tog, err_tog), MUX_SYNC x2 (tx_hold->tx_byte, rx_hold->rx_data), RESET_SYNC_OK x2 | no multi-bit buses |
| fir_2clk | 0 open (2 MULTIBIT_SYNC waived by proof) | 10: FIFO_SYNC, SYNC_OK x2, RESET_SYNC_OK x5 (one is rdy_q, see below), GRAY_VERIFIED x2 | both pointers PROVEN (ABC PDR, unbounded) |

Every structure was checked against the RTL (listed in each `expected.yaml`). Verdicts:
- **No false positives, no CDC misses found** in either design.
- **MetaGuard limitation (INFO only):** `rdy_q` in fir_2clk (a 2-flop ready delay line,
  constant D + async reset) is labelled RESET_SYNC_OK; it is structurally identical to a
  reset synchronizer. Not changed: requiring the output to drive reset pins would also
  misclassify real reset synchronizers whose output leaves the block.
- **SVA generator limitation:** the two CDC_HOLD checks for the UART MUX_SYNC captures were not
  generated because their enable is an expression (`req_s ^ req_d`), not a named signal.
- **Reviewed, safe:** arst_n is synchronized twice into clk_dsp (FIFO read side and FIR);
  the releases may differ by 1 cycle, but a sample needs >= 3 cycles to reach the read side.

### Real design bug found (in my fir_2clk top, by the testbench, not by MetaGuard)
First Questa run of `tb_fir_2clk.sv`:
```
# mismatch at 7: got 12155 expected 5356
# mismatch at 8: got 19533 expected 12155
# TEST FAILED: errors=299 sent=300 got=299 overflow=0
```
Output n equalled model n+1, and 299 of 300 samples arrived, so sample 0 was lost. Cause:
the testbench offered samples as soon as `arst_n` rose, while the FIFO write side was
still held by its internal reset synchronizer (`async_fifo.v:17-21`). The write went into
`mem[0]`, `wbin` stayed 0, and the next sample overwrote it. Nothing flagged it. Fix in
`fir_2clk.v`: an `adc_ready` output that rises 2 clk_adc cycles after the ADC reset
synchronizer (both synchronizers release within 1 cycle of each other); samples offered
while not ready set `overflow`. **MetaGuard limitation:** no rule for "input accepted before
the synchronized reset released" (reset sequencing).

### Simulation (Questa RTL + generated SVA bind, `scripts/questa_sva.sh`)
| Design | Testbench result | Assertions (fail / pass) |
|---|---|---|
| uart_2clk | TEST PASSED (tx 12 bytes, rx 12 bytes) | CDC_STABLE x5: 0 failures; tx_req/tx_ack/rx_tog 12 passes each, rx_serial_in 64, err_tog 0 (no errors sent) |
| fir_2clk (after fix) | TEST PASSED (300 samples), bit-exact vs model | CDC_GRAY r2w 0/2648, w2r 0/659 |

### Metastability injection, `metaguard sim ... --seeds 20 --sim {iverilog,questa}`
| Design | Injectors | iverilog | questa |
|---|---|---|---|
| uart_2clk | 5 | baseline PASS; ROBUST: all 20 injected seeds pass | baseline PASS; ROBUST: all 20 injected seeds pass |
| fir_2clk | 10 | baseline PASS; ROBUST: all 20 injected seeds pass | baseline PASS; ROBUST: all 20 injected seeds pass |

### Tests / bench after Step 3
- `python -m pytest -q` -> `33 passed, 1 skipped` (the per-example tests now include both designs).
- `metaguard bench generate && evaluate` (no formal): **57 cases (was 47), 77 TP / 0 FP / 0 FN**
  (was 69). The UART and FIR add 2 hand-written cases + 8 RAW_RESET mutants. They add no
  synchronizer mutants: the mutators only use 2-stage chains (removing a stage from my 3-stage
  toggle synchronizers would still leave a valid synchronizer), and the other chains are an
  input or Gray buses.

## Step 4 — Comparison with Quartus (2026-12-03)

**What Quartus Prime Lite 17.1 has:** Design Assistant with CDC rules D101 (not synchronized), D102 (several
synchronized bits may not be aligned), D103 (incorrectly synchronized) and reset rules R101 to R105. No dedicated CDC tool.

Command, where `<bench>` is the output of `metaguard bench generate` (13 min 17 s, 62 cases, 0 errors):
```
python scripts/compare_quartus.py --bench <bench> --work <dir> --jobs 6
tool / metric (location-level)             TP   FP   FN    prec  recall      F1
MetaGuard                                  82    7    0   0.921   1.000   0.959
Quartus Design Assistant (strict)          71  190   11   0.272   0.866   0.414
Quartus Design Assistant (relaxed)         66   47   16   0.584   0.805   0.677
```
Full output: `docs/results/quartus_comparison.txt`. The scoring rules are at the top of the script.

The first complete run was **wrong and is not used** (strict: 42 of 65 found, 13 cases not run). Both causes were in our script:
- **Names.** Quartus may report a register under another of its names (`u_r2w.d` for `rptr`). That scored a correct
  hit as a miss plus a false alarm. Every alias is now resolved.
- **Crashes.** Quartus stops with an internal error on names with brackets, such as `\u_fir.coef[0] `, which Yosys
  writes for arrays. The script now renames them. (First guess, per-bit memory writes, was wrong: removed.)

The SPI slave and the Ethernet MAC contain Verilog that Quartus rejects, so it got the same design flattened by Yosys.

**Review of the 47 relaxed Quartus findings that match no label: none is a real bug.** 35 are data behind a handshake or
FIFO, 10 are reset synchronizer stages in the Forencich FIFO, 1 is a 3-flop synchronizer behind a clock mux, and 1 is a
two-toggle status bus that MetaGuard also flags wrongly.

The other 143 strict findings were excluded by rule, **not reviewed one by one**: 139 R102 on resets that the config declares
`synchronized: true`, and 4 D102 that name the synchronizers of a labelled RECONVERGENCE.

**What Quartus missed (16):** SYNC_DIVERGENCE 5, RECONVERGENCE 5, RDC_CROSSING 3, NO_SYNC from an input pin 2, CLOCK_MUX 1.

## Step 5 — Designs written by other people (2026-12-03)

Added unmodified, each with source, commit and licence: `zipcpu_afifo`, `dpretet_async_fifo`, `nandland_spi_slave`,
`forencich_uart`, `forencich_eth_mac_1g`. Verdicts on every finding are in each folder's README.

Expected findings for the dpretet FIFO, the SPI slave and the MAC were written before running MetaGuard
(`docs/results/predictions_before_analysis.md`). The other two had been analysed in the previous session.

**MetaGuard bugs found by these designs, all fixed with a test:**
1. A clock that reaches flops only through a mux was dropped, so CLOCK_MUX and its crossings were missed (Ethernet MAC).
2. The verdict depended on netlist cell order: a safe handshake became NO_SYNC if its data register came first (MAC, with slang).
   SYNC_DIVERGENCE also named a different copy.
3. `init` took an SPI shift register for a synchronizer and proposed `async`.
4. `--frontend slang` never loaded the plugin and read files one by one.

**Known false alarms: 7, all in the Ethernet MAC.** They are listed as `known_false`, count as false positives in the score,
and the tests fail if any other false alarm appears.

```
metaguard bench generate --dir <b> && metaguard bench evaluate --dir <b>
CDC-Bench: 62 cases (0 errors), formal=off
MetaGuard rule-level     82    7    0   0.921   1.000  0.959
naive baseline (loc.)    42  211   40   0.166   0.512  0.251
```
With `--formal`:
```
CDC-Bench: 62 cases (0 errors), formal=on
metric                   TP   FP   FN    prec  recall     F1
MetaGuard rule-level     82    7    0   0.921   1.000  0.959
MetaGuard location       82    7    0   0.921   1.000  0.959
naive baseline (loc.)    42  211   40   0.166   0.512  0.251
(7 min 51 s)
```

## Step 6 — Limitations (2026-12-03)

a) **Sequential reconvergence.** RECONVERGENCE now follows a synchronized signal for up to 2 flops, while they depend on that
   signal alone. No new finding on any example.
b) **SDC import.** `--sdc file.sdc` (`metaguard/sdc.py`). The final review found that `-async` (short form) and groups split over
   several lines were silently ignored, which would have hidden crossings. Fixed, with tests that failed first.
c) **Performance**, `scripts/perf.py forencich_eth_mac_1g AXIS_DATA_WIDTH=64 TX_FIFO_DEPTH=4096 RX_FIFO_DEPTH=4096`
   (1100 flop bits, mean of 20 runs, Yosys not included):

   | | CPU time | Flops/s |
   |---|---|---|
   | Before | 0.69 s, 0.74 s | 1605, 1488 |
   | Fully memoised `sources()`, as planned | 0.72 s, 0.72 s | 1530, 1522 |
   | Per-flop cache only | 0.66 s, 0.69 s | 1666, 1602 |
   | Both of these | 0.70 s, 0.71 s | 1573, 1552 |
   | Per-cell cache in `_flop_sources()` (kept) | 0.56 s, 0.57 s, 0.55 s | 1966, 1942, 2017 |

   Memoising `sources()` did not help. The time went into repeating the same walk for every bit of a memory.
   On smaller designs the speed is unchanged.

## Step 7 — Publish-ready repository (2026-12-03)

- **CI would have failed on GitHub.** Its commands were run in WSL Ubuntu 24.04 (Yosys 0.33, Verilator 5.020), from a clean copy:
  - the generated SVA file had a comment starting with "Verilator", which Verilator reads as a command (introduced in Step 2);
  - `sby` needs the Python package `click`, which CI did not install.

  Both are fixed. Result: `49 passed, 4 skipped` (no Questa or slang there). This also closes the open Verilator item from Step 1.
  That run was before the last SDC fix (2 more tests). On Windows, the final code gives `54 passed, 1 skipped` (Verilator).
- The HTML report was not written as UTF-8 on Windows, which garbled "…". Fixed.
- `ruff check .` passes and runs in CI. It checks for real errors only; nothing was reformatted.
- Added the README, `examples/README.md`, the badge and a screenshot (taken with headless Edge).

## Step 8 — Write-up (2026-12-03)

`docs/report_chapter.md`, `docs/demo_script.md` and `docs/interview_notes.md`. Every demo command was run and gave the stated result.
The literature survey is a placeholder in the report.

## Task 1 — The 7 Ethernet MAC false alarms (2026-12-04)

Verdicts, with RTL lines and reasons: `examples/forencich_eth_mac_1g/README.md`, "Ethernet MAC findings".
(a) is a MetaGuard bug and (d) is a limitation.

| Finding | Verdict |
|---|---|
| MULTIBIT_SYNC `rx_sync_reg_2` | (a) fixed: new INFO result INDEPENDENT_BITS |
| RECONVERGENCE `wr_ptr_sync_commit_reg`, `wr_ptr_update_reg`, `wr_ptr_update_valid_reg`, in both FIFOs (6) | (d) waived in the config, still counted by the benchmark |

**Fix.** Bits synchronized side by side are no longer called a bus if each source bit keeps its own state, they share no driver,
and they never meet again downstream. Before the fix, 1 of the 11 new tests failed (the false alarm). The other 10 are unsafe variants
that must stay reported. One of those first failed after the fix, because Yosys deletes a black box that drives nothing: the test
now marks it `(* keep *)`, and the README lists this as a limitation.

**The label for `rx_sync_reg_2` was removed from `known_false`** because MetaGuard no longer reports it. No other label changed.

**Scoring change.** The benchmark used to skip waived findings, so the six new waivers would have hidden six false alarms.
`analyze_case()` now ignores hand-written waivers.

**Evidence that the six are harmless**, with random synchronizer delays:
```
metaguard sim examples/forencich_eth_mac_1g/axis_async_fifo.v -t axis_async_fifo -c examples/forencich_axis_async_fifo/metaguard.yaml
    -P DEPTH=16 -P FRAME_FIFO=1 -P DROP_BAD_FRAME=1 --tb examples/forencich_eth_mac_1g/tb_frame_fifo.v --seeds 50 -o <dir>
17 injector(s); baseline PASS; ROBUST: all 50 injected seeds pass          (same with -P DROP_WHEN_FULL=1, the RX variant)
```
Controls: a FIFO that ignores the acknowledge fails, even without injection. Two other changes, a binary read pointer and a binary commit
pointer without a handshake, also passed, so the simulation supports the argument but does not prove it.

**Evidence that no general rule is safe.** `tests/rtl/ack_status.v` has the same structure and a real bug:
```
metaguard sim tests/rtl/ack_status.v -t ack_status --tb tests/rtl/tb_ack_status.v --seeds 20 -o <dir>
3 injector(s); baseline PASS; METASTABILITY_SENSITIVE: 19/20 injected seeds fail (first failing seed 1); baseline passes
```

**Results.** `python -m pytest -q`: `66 passed, 1 skipped` (Verilator). `metaguard bench evaluate`, without and with `--formal` (8 min 10 s), gives the same totals:
```
CDC-Bench: 62 cases (0 errors)
MetaGuard rule-level     82    6    0   0.932   1.000  0.965
naive baseline (loc.)    42  211   40   0.166   0.512  0.251
```
`docs/results/quartus_comparison.txt` is from before this fix, so its MetaGuard row still shows 7 false alarms. The Quartus rows are unaffected.

## Task 2 — CI run locally (2026-12-04)

The steps of `.github/workflows/ci.yml`, taken from the file itself, were run in WSL Ubuntu 24.04 on a fresh clone of `0653d01`,
in a new virtual environment (`/tmp/ci_venv`) with no Windows tools on `PATH`.

| Step | Result |
|---|---|
| EDA tools | ok. `sudo` needs a password there, so `apt-get -s install` was run instead and confirmed that nothing new would be installed |
| Tool versions | Python 3.12.3, Yosys 0.33, Icarus 12.0, Verilator 5.020, yices, sby |
| `pip install -e .[test] ruff` | ok |
| `ruff check .` | All checks passed |
| `pytest -q` | 62 passed, 5 skipped (2 Questa, 3 slang plugin) |
| `metaguard bench generate` and `evaluate` | 61 cases, 80 found, 0 false alarms, 0 missed. The Ethernet MAC needs slang, so it is left out |

Changes to `ci.yml`: Python 3.12 (as in Ubuntu 24.04), `sby` installed without `sudo`, and a step that prints tool versions.

## Ethernet MAC false alarms: re-check (2026-12-11)

Already done in `360d5c1` (above). Re-verified:
```
python -m pytest -q                      -> 66 passed, 1 skipped
metaguard bench evaluate --dir <bench>   -> MetaGuard rule-level 82 6 0 0.932 1.000 0.965
```

## Related tools: cdc-auto-tool (2026-12-11)

`pip download cdc-auto-tool --no-deps` gave `cdc_auto_tool-5.0.3-py3-none-any.whl`. It was read, then installed only
into its own venv. Its PyPI homepage (`github.com/RKPratibha/cdc_auto_tool`) returns 404. Findings, with file:line
evidence: `docs/results/cdc_auto_tool_review.md`. In short:
- it reads the source with regular expressions, top module only, and treats every distinctly named clock as asynchronous;
- it recognises synchronizers only by instance or register name, and its Gray-code check goes by name;
- no RDC rules and no formal check;
- in the published wheel, the fix-verification modules (`injector.py`, `meta_emulator.py`) fail to import (non-package imports), so the CLI does not re-check its fixes;
- it publishes no accuracy figures.

```
python scripts/compare_cdc_auto_tool.py --bench <bench> --python <venv python> --work <w> [--split-decls]
                                           TP   FP   FN    prec  recall
files unchanged, parser (--check)           3   14   79   0.176   0.037
files unchanged, + edge cases               3   37   79   0.075   0.037
one declaration per line, parser            7   36   75   0.163   0.085
one declaration per line, + edge cases      7   67   75   0.095   0.085
```
(`PYTHONIOENCODING=utf-8`: its CLI prints emoji, which raises `UnicodeEncodeError` on the default Windows console.)
All 36 unmatched parser findings of the best case were checked against the RTL; we found none to be a real bug. It found no labelled bug that MetaGuard
missed. Full output: `docs/results/cdc_auto_tool_comparison.txt`.

Also read: the Bedrock `cdc_snitch` documentation, the OpenCDC FOSS Hack 2026 page and its repository (`checker.py`), and
Vivado UG906's report_cdc rules. The Intel Design Assistant documentation URL redirected to a 404 page, so the Quartus
row cites our own run only. README and report: new "Related open-source tools" table and contribution statement, and
report section 2 now holds the placeholder `<<PASTE LITERATURE SURVEY HERE>>` plus section 2.1. No "first" claim
existed, but report section 1 implied one, and it was reworded.

`python -m ruff check .` -> All checks passed. `python -m pytest -q` -> 66 passed, 1 skipped.

## Vivado (2026-12-11)

Not installed: `which vivado` finds nothing, nor do `C:/Xilinx`, `C:/AMD`, `/tools/Xilinx` or `/opt/Xilinx` (Windows and
WSL Ubuntu); the uninstall registry has only "Xilinx ECM driver". The Vivado comparison is skipped. Whether the free
Vivado ML Standard edition includes `report_cdc` was not confirmed from AMD's pages.

## Independent code review (2026-12-11)

A fresh agent that had not seen this work reviewed `analysis.py`, `formal.py`, `netlist.py` and `explain.py`, and
reported 15 issues. Each kept issue was reproduced here before acting on it. A reviewer guide for a person is in
`docs/REVIEW_GUIDE.md`.

**Fixed, each with a test that fails on the old code** (10 of the 12 new tests failed before the fixes; the other 2 are
positive cases):

| # | Issue | Fix |
|---|---|---|
| 1 | Bit names were Yosys list positions, so `reg [3:1] r` was named `r[0..2]` and the formal checker proved the wrong bits. A binary counter in `r[3:2]` was reported PROVEN Gray | `netlist.py` uses the netname's `offset`/`upto`. Now `FAIL` and GRAY_VIOLATION |
| 3 | MUX_SYNC accepted any synchronized bit in the data cone as a qualifier, so `q <= a_reg ^ s2` was "safe" | The qualifier must gate the data: an enable, a mux select, or AND/OR (`Netlist.gating_sources`). It may not be a synchronized copy of the data it qualifies |
| 4 | Fix validation accepted a bitwise synchronizer on a binary bus (new MULTIBIT_SYNC), a deleted crossing (`q <= 0`) and a crossing moved to the source clock | Reject any new WARNING or ERROR. For crossing rules, the same domain pair must still have a crossing that is recognised as safe |
| 8 | A waiver with `src:` waived a finding if *any* source matched, hiding `fast_reg` in `cfg_reg & fast_reg` | All sources must match |
| 10 | A `posedge` then `negedge` chain (half a cycle to resolve) was SYNC_OK | Stages must use the same clock edge |
| 11 | `--formal` with a relative `-o` (the README's own `-o out --formal`) gave ERROR on every bus | `_run_sby` makes the folder absolute |
| 15 | Fix edits were read and written in the platform encoding (cp1252 on Windows), and rejected fixes left temp folders | UTF-8 with `newline=""`; a rejected fix's folder is removed |

**Logged, not fixed:** `docs/KNOWN_ISSUES.md` K1 to K9. FIFO_SYNC does not tie the pointers to the memory (K1); a bus
whose stages have different names gets no MULTIBIT_SYNC (K2); several clocks from one black box share a domain (K3);
a reset port captured by one flop (K4); `synchronized: true` resets are trusted in every domain (K5); unclocked storage
(K6); memory port details (K7); chain-split rule name (K8); formal is not re-run on fixes (K9). K1 to K5 were
reproduced with the reviewer's designs on the fixed code.

```
python -m ruff check .                        -> All checks passed!
python -m pytest -q                           -> 78 passed, 1 skipped (Verilator)   (was 66 passed)
metaguard bench evaluate --dir <b>            -> MetaGuard rule-level 82 6 0 0.932 1.000 0.965 (unchanged)
metaguard bench generate (fresh) + evaluate --formal -> MetaGuard rule-level 82 6 0 0.932 1.000 0.965 (real 11m5.604s)
```

## CI run locally, final (2026-12-11)

The steps of `.github/workflows/ci.yml` were run in WSL Ubuntu 24.04 on a fresh clone of `98acfa2`, in a new venv
(`/tmp/ci_venv`), with no Windows tools on `PATH`:

| Step | Result |
|---|---|
| EDA tools | `apt-get -s install yosys iverilog verilator`: 0 newly installed (`sudo` needs a password, so simulated). `yices-solver click` installed; sby `yosys-0.33` built to `/tmp/sby_install` |
| Tool versions | Python 3.12.3, Yosys 0.33, Icarus 12.0, Verilator 5.020, yices-smt2 found, `sby ok` |
| `pip install -e .[test] ruff` | ok |
| `ruff check .` | All checks passed! |
| `pytest -q` | 74 passed, 5 skipped (Questa x2, yosys-slang x3) |
| `metaguard bench generate` and `evaluate` | 61 cases (0 errors), MetaGuard rule-level 80 0 0. The Ethernet MAC needs slang, so it is left out |

No test needs Questa, Quartus, Vivado or a local path. Each tool is found with `shutil.which` and its tests skip
when it is missing.

## Before merging: formal re-run, labelled numbers, neutral wording (2026-12-11)

**Formal on every example** (the bus-bit fix changes formal checkers). Command: a script that runs
`analyze_case` + `check_multibit` per example:
```
async_fifo:                gray:u_r2w.meta=PROVEN, gray:u_w2r.meta=PROVEN
async_fifo_binary:         gray:u_r2w.meta=FAIL, gray:u_w2r.meta=FAIL
cdc_bugs:                  gray:m_s1=FAIL
dpretet_async_fifo:        gray:sync_r2w.wq1_rptr=PROVEN, gray:sync_w2r.rq1_wptr=PROVEN
fir_2clk:                  gray:u_fifo.u_r2w.meta=PROVEN, gray:u_fifo.u_w2r.meta=PROVEN
forencich_axis_async_fifo: gray:rd_ptr_gray_sync1_reg=PROVEN, gray:wr_ptr_gray_sync1_reg=PROVEN
forencich_eth_mac_1g:      gray:speed_sync_reg_1=FAIL, tx_fifo...rd_ptr_gray_sync1_reg=VACUOUS, rx_fifo...rd_ptr_gray_sync1_reg=VACUOUS
zipcpu_afifo:              gray:wgray_cross=PROVEN, gray:rgray_cross=PROVEN
(other 8 examples: no multi-bit buses)
```
Every result matches the existing claims: all example buses are `[n:0]`, so the fix changes none of them. The README
now says VACUOUS for the MAC FIFO pointers instead of "could not be proven".

**Labelled bench numbers.** New option `metaguard bench evaluate --with-waivers` (default unchanged: waivers ignored):
```
metaguard bench evaluate --dir <b>                 -> 62 cases, MetaGuard rule-level 82 6 0 0.932 1.000 0.965
metaguard bench evaluate --dir <b> --with-waivers  -> 62 cases, documented waivers applied, 82 0 0 1.000 1.000 1.000
CI (no slang, MAC left out), see the final CI run   -> 61 cases, 80 0 0
```
New test `test_documented_waivers_remove_only_known_false_alarms`: with each example's waivers, no miss and no false
alarm. README and report section 5.1 show all three numbers with labels.

**cdc-auto-tool wording** made neutral ("in the published wheel, the fix-verification modules fail to import";
no "crash", "wrong reason" or "coincidence").

`python -m ruff check .` -> All checks passed. `python -m pytest -q` -> 94 passed, 1 skipped.

## Open issues
- The GitHub account to publish under needs confirming: `gh` is logged in as `Haseeb-maverick`, and the README uses that name.
- No comparison with a mature dedicated CDC tool (Vivado not installed). cdc-auto-tool was compared.
- On the Ethernet MAC, the formal check of the FIFO pointers is inconclusive.
- Review findings K1 to K9 in `docs/KNOWN_ISSUES.md`.
