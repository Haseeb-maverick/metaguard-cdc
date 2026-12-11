# cdc-auto-tool: what it does, and how it scores on CDC-Bench

[cdc-auto-tool](https://pypi.org/project/cdc-auto-tool/) is an open-source Python CDC checker on PyPI. It overlaps with
MetaGuard, so it was read and run before any claim about MetaGuard's novelty was made. Checked on 2026-12-11.

## Sources

- **PyPI metadata.** The project page returned a browser check to the fetcher, so the metadata was read through
  `https://pypi.org/pypi/cdc-auto-tool/json`. Versions 5.0.0 to 5.0.3 were all uploaded on 2026-04-09. The author is
  "CDC Tool Contributors" and the licence is MIT. The listed homepage, `github.com/RKPratibha/cdc_auto_tool`, returns
  **404** (`gh api repos/RKPratibha/cdc_auto_tool`), so the only source available is the wheel.
- **Source.** `pip download cdc-auto-tool --no-deps` gave `cdc_auto_tool-5.0.3-py3-none-any.whl` (5,870 lines in total).
  It was unpacked and read, then installed only into its own virtual environment.

Paths below are inside that wheel (`cdc_auto_tool/...`).

## What it does

| Question | Answer, with evidence |
|---|---|
| Input method | **Regular expressions on the source text**, not a parser or a netlist. The clock of a block comes from `always @(posedge X)` (`cdc_parser.py:308`). A register's domain is whichever such block assigns it with `<=` (`:313`). Its README lists "Regex-based parsing" as limitation 1 and a "Pyverilog AST backend" as future work. `find_crossing.py` imports pyverilog, but no other module uses it, and pyverilog is not a dependency. |
| Scope | **Only the top module of one file** (`ModuleSlicer`, `cdc_parser.py:152-184`). The top is the module whose name matches the file name, or else the last one in the file. Submodules contribute only the clock name of their output ports (`HierarchyResolver`, `:187`), and that name is the submodule's *local* clock port name (for example `clk`). |
| Clock relationships | None. Any two differently named clocks are treated as asynchronous, and there is no notion of a clock group or of an asynchronous input. |
| What counts as a crossing | A declared signal whose name appears anywhere in a block of another clock (`_detect_crossings`, `:479`). A declaration is only recognised with **one name per statement**: `DECL_RE` (`:314`) needs `name;`, so `reg [7:0] a, b;` is skipped. |
| What counts as a synchronizer | An instance of a module literally named `cdc_synchronizer` with `.async_in(sig)` (`:320`). Otherwise a register name from a fixed list (`ff1`, `ff2`, `meta`, `meta1`, `sync_stage1`... `:44`), or a `(* async_bridge = "..." *)` attribute. A hand-written 2-flop synchronizer is not recognised as such. |
| Rules | Unprotected crossing, assign-statement crossing and output-port crossing (`:509`, `:579`). Edge-case patterns (`edge_case_detector.py`): async reset, mux, comb after sync, pointer arithmetic, cascaded sync, feedback loop and clock gating. The async-reset check only matches reset names containing `reset` (`:113`), so `rst_n` is not checked. |
| Gray-code check | **Name-based** (`fifo_pointer_validator.py:193-212`): a pointer counts as Gray if its name contains `gray` or it passes through `bin2gray`. Otherwise its encoding is `UNKNOWN`. No proof and no simulation. |
| RDC | No reset-domain-crossing rules (no RDC check, reset-domain mismatch or reset-from-logic rule). The only reset check is the name-based async-reset pattern above. |
| Formal proofs | None: no SymbiYosys or SMT solver, and no assertions. |
| Fixes, and how they are checked | The `cdc-auto-tool` CLI (`cli.py:112-119`) runs a text-substitution auto-fixer and writes `<design>_cdc_patched.v`. The CLI does not re-check the patched file. The source has a re-check, `injector.verify_patch`, which re-runs the same regex parser. In the published wheel, the fix-verification modules fail to import: `injector.py` gives `ModuleNotFoundError: No module named 'bridge_library'` and `meta_emulator.py` gives `No module named 'cdc_parser'`, because both use non-package imports. For the same reason `cdc_auto_tool.__all__` is empty. |
| `ifdef` handling | The preprocessor is imported as `from preprocessor import ...` (`cdc_parser.py:378`). In the published wheel that import fails and the raw source is used, with a debug-level log message only, so `ifdef FORMAL` blocks are analysed too. Checked: `CDCParser._preprocess(src) == src`. |
| Metastability emulation | A shim that drives `X` on a synchronizer input with 5 % probability per edge (`meta_emulator.py:41-69`). In the published wheel this module fails to import (see above). |
| Published accuracy | **None.** The PyPI text reports "62 unit tests (100% pass)" and "1 CDC crossing correctly identified in test design". It gives no precision, recall or labelled benchmark. |
| Windows | The CLI prints emoji. On the default cp1252 console this raises `UnicodeEncodeError`; `PYTHONIOENCODING=utf-8` avoids it. The HTML report is written with `write_text(html)` and no encoding (`reporter.py:240`), which raises the same error, leaving a 0-byte HTML file; the JSON report is written. The comparison below calls the library directly, so this does not affect the scores. |

## Score on CDC-Bench

Scored by `scripts/compare_cdc_auto_tool.py` in the same way Quartus was scored:
- location-level matching against the same `expected.yaml` labels;
- each case's files concatenated into `<top>.v`;
- the tool's crossing (a source signal and two clock names) mapped to the registers that read it in a destination-clock block;
- a finding that names no register counted as one false alarm.

Full output: [cdc_auto_tool_comparison.txt](cdc_auto_tool_comparison.txt).

| 62 cases, 82 labelled bugs | Found | False alarms | Missed | Precision | Recall |
|---|---|---|---|---|---|
| cdc-auto-tool, files unchanged, parser only (`--check`) | 3 | 14 | 79 | 0.18 | 0.04 |
| cdc-auto-tool, files unchanged, + edge cases | 3 | 37 | 79 | 0.08 | 0.04 |
| cdc-auto-tool, one declaration per line, parser only | 7 | 36 | 75 | 0.16 | 0.09 |
| cdc-auto-tool, one declaration per line, + edge cases | 7 | 67 | 75 | 0.09 | 0.09 |
| MetaGuard (for reference) | 82 | 6 | 0 | 0.93 | 1.00 |

"One declaration per line" (`--split-decls`) rewrites `reg [7:0] a, b;` before the tool sees it. That is the tool's best
case; the files are otherwise unchanged.

**Main reasons for these numbers:**
- The 46 mutants are flattened Verilog written by Yosys, with escaped names such as `\u_r2w.meta `. The tool's `\w+`
  patterns do not match these names, so it finds 2 of 66 mutant bugs (both ADD_COMB).
- On hand-written designs, a missing synchronizer is visible to it only when both registers are in the top module and are
  declared one per line.
- It has no rules for synchronizer fan-out, duplicated synchronizers, reconvergence, multi-bit buses without Gray coding,
  or reset-domain mismatch.

**Where it does well, or beats MetaGuard.** It found no labelled bug that MetaGuard missed (MetaGuard misses none). On
the nandland SPI slave (best case) it reports both real issues, though with 12 false alarms. In `reset_bugs` it reports
`b_tmp` (labelled reset-domain mismatch) and `qd` (labelled RDC crossing). The cause it reports differs from the labelled
one: its hierarchy resolver puts the synchronized resets `rst_a`/`rst_b` in a domain called `clk`, the submodule's port
name, and reports them as crossings into `clk_a` and `clk_b`. For the same reason it also reports `qa` and `qb`, which
are reset correctly. Location-level scoring counts `qd` as found, although the labelled cause is `qc` → `qd`.

**Review of its unmatched findings.** We found none to be a real bug:
- Third-party FIFOs and the MAC: stages of correct 2-flop synchronizers (`*_sync1_reg`, `*_sync2_reg`, `rx/tx_sync_reg_2`).
- `uart_2clk`: synchronizer first stages `ack_m`, `err_m`, `req_m` and `rxt_m`, and handshake captures `rx_data` and
  `tx_byte`. MetaGuard `--show-info` lists all of them as SYNC_OK or MUX_SYNC.
- `soc_lite`: the sources of its SYNC_OK and MUX_SYNC structures.
- `zipcpu_afifo`: async-reset and feedback patterns, including registers inside `ifdef FORMAL`. One crossing is into
  `gbl_clk`, a clock that exists only in the formal properties.
- `handshake`: `aq1`, the first stage of the acknowledge synchronizer.
- `reset_bugs`: `qa` and `qb`, the correctly reset registers (see above).
- `nandland_spi_slave`:
  - `r3_RX_Done` is the second synchronizer stage.
  - `r_Preload_MISO` is reported as crossing into `i_Bus_Clk`, a clock that this design does not have. It appears only
    in the comment `end // always @ (posedge i_Bus_Clk)`, which the regex matched. In the best-case run this is one of
    the 36 unmatched parser findings.
  - Three crossings into `i_Clk` (`r_SPI_MISO_Bit`, `r_Preload_MISO`, `w_SPI_MISO_Mux`) name no register in that
    domain that reads them.

All 36 unmatched parser findings of the best-case run were checked in this way. The extra edge-case findings (31 more)
were checked by type only: 22 are `cross_domain_feedback` with no register named (Forencich FIFO, SPI slave, `uart_2clk`), and 9 are `async_reset_crossing` in the ZipCPU FIFO. Its config declares both resets as synchronized outside the block, so, as with the Quartus R102 findings, calling these false alarms depends on that declaration.

## What this means for MetaGuard's claims

MetaGuard is not the first or only open-source CDC checker. cdc-auto-tool covers ground MetaGuard does not: it inserts
synchronizer bridges and writes XDC/SDC constraints. Its detection is regex-based, with no clock groups, no RDC rules
and no formal check. In the published wheel, the fix-verification modules fail to import, so its CLI does not re-check
its fixes. On this benchmark it finds 3 to 7 of the
82 labelled bugs.
