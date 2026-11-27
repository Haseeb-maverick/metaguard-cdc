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
