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
| Verilator | **not usable** (see open issues) | — |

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
