# Review guide

For a teacher or classmate reviewing MetaGuard. An automated reviewer has already read four modules (see
[KNOWN_ISSUES.md](KNOWN_ISSUES.md) and [PROGRESS.md](PROGRESS.md)). That does not replace a person reading the code:
please be sceptical, especially of the numbers.

Line numbers are for the commit this guide was written in. If they have moved, search for the function name.

## Run everything in 15 minutes

Needs Python 3.10 or newer, Yosys, Icarus Verilog, and for formal checks SymbiYosys with a solver. On Ubuntu 24.04 or
WSL: `sudo apt install yosys iverilog`, then the sby step from `.github/workflows/ci.yml`. On Windows: the OSS CAD
Suite, with `bin` and `lib` on `PATH`.

| Min | Command | What you should see |
|---|---|---|
| 1 | `python -m venv .venv && . .venv/bin/activate && pip install -e .[test] ruff` | installs |
| 1 | `ruff check .` | `All checks passed!` |
| 4 | `pytest -q` | all pass. Questa, Verilator and slang tests skip when the tool is missing |
| 1 | `metaguard bench generate --dir b && metaguard bench evaluate --dir b` | `MetaGuard rule-level 82 6 0`. Without the slang plugin, the Ethernet MAC is left out: `80 0 0` |
| 1 | `metaguard analyze examples/cdc_bugs/cdc_bugs.v -t cdc_bugs -c examples/cdc_bugs/metaguard.yaml -o out --show-info` | the 8 bugs listed in `examples/cdc_bugs/expected.yaml`, then open `out/report.html` |
| 2 | `metaguard analyze examples/async_fifo_binary/async_fifo_binary.v -t async_fifo_binary -c examples/async_fifo_binary/metaguard.yaml -o outf --formal` | two `GRAY_VIOLATION` with counterexample traces. Run the same on `examples/async_fifo/` and both pointers are `PROVEN` |
| 1 | `metaguard sim examples/reconvergence/reconv.v -t reconv -c examples/reconvergence/metaguard.yaml --tb examples/reconvergence/tb_reconv.v --seeds 20 -o out_sim` | `baseline PASS; METASTABILITY_SENSITIVE: 20/20 injected seeds fail` |
| 4 | Pick one design in `examples/`, read its RTL, write down what you expect, then run it | Do you agree with MetaGuard and with `expected.yaml`? |

The full benchmark with `--formal` takes 8 to 11 minutes, and the Quartus comparison needs Quartus. Neither is needed
for the review.

## The 10 most important things to check

1. **Labels are honest.** `examples/*/expected.yaml` is the ground truth for every number in the README. Were labels
   written to fit the tool? Only three designs had predictions written before the tool ran
   (`docs/results/predictions_before_analysis.md`). Check a few labels against the RTL yourself, for example
   `examples/nandland_spi_slave/` and `examples/forencich_eth_mac_1g/README.md`.
2. **The score ignores waivers.** `metaguard/bench.py:62` (`cfg.waivers = []`) clears hand-written waivers before
   scoring. `tests/test_metaguard.py:45-51` fails if any false alarm appears that is not listed as `known_false`.
3. **Bit indices.** `metaguard/netlist.py:131-136` maps Yosys bit positions to RTL indices (`offset`, `upto`). This was
   wrong until the review: formal proofs on `reg [3:1]` checked the wrong bits. Test:
   `test_bit_names_follow_rtl_indices`.
4. **Synchronizer recognition.** `metaguard/analysis.py:399` (`_build_chain`). A chain is flops in the same domain,
   wired D to Q, on the same clock edge, where only the last required stage drives logic. Try a 3-flop chain, a chain
   with an inverter, and a chain whose first stage also drives logic.
5. **Handshakes (MUX_SYNC).** `metaguard/analysis.py:487-505`. Data is accepted as safe if a synchronized qualifier
   gates it: an enable, a mux select or AND/OR (`metaguard/netlist.py:373`, `gating_sources`). Before the review, an XOR
   with any synchronized bit was enough. This is the rule most likely to hide a real bug. The data is assumed to be
   held stable until the qualifier arrives, and that is **not** checked.
6. **FIFOs.** `metaguard/analysis.py:505` (`ok_fifo`). This is known to be too permissive (KNOWN_ISSUES K1): the
   synchronized pointers are not tied to the memory. Decide whether this should block publication.
7. **Domains.** `metaguard/analysis.py:145` (`_trace`) and `:307` (`group_of`). Clock pins are traced through buffers,
   gates and muxes. Black boxes with several clock outputs are wrong (K3). Inputs with no domain in the config are not
   checked.
8. **Resets.** `metaguard/analysis.py:710` (`_resets`), and `:761` for the `synchronized: true` shortcut. That
   declaration is trusted in every domain (K5), and 139 Quartus findings were excluded because of it.
9. **Formal proofs are not vacuous.** `metaguard/formal.py:115` (`build_checker`) writes the assertion, and
   `:240` (`check_multibit`) runs PDR, then BMC, k-induction, and the cover check at `:329`. Read the assumptions in
   `docs/report_chapter.md` section 4.4. Are "reset first" and "every clock ticks within 3 steps" reasonable? Could a
   proof pass because the bus never moves? The cover check is meant to catch that.
10. **LLM fixes.** `metaguard/explain.py:238` (`validate_edits`). A fix is accepted only if the finding is gone, no new
    warning or error appears, and the same pair of domains still has a crossing recognised as safe. Try to write an
    edit that removes the finding without fixing the bug and see whether it is accepted; the tests at
    `test_fix_validation_rejects_non_fixes` show three such attempts. Formal is not re-run on fixes (K9).

Also worth a look: the comparisons with other tools, `scripts/compare_quartus.py` and
`scripts/compare_cdc_auto_tool.py`. They decide how another tool's report is mapped to a register. A mapping that is
unfair to the other tool would inflate MetaGuard's lead.

## Sign-off checklist

Reviewer: ____________________   Date: ____________   Commit: ____________

- [ ] I installed it from a clean clone and `ruff check .` and `pytest -q` passed (count: ____ passed, ____ skipped).
- [ ] `metaguard bench evaluate` gave the numbers in the README (TP ____ FP ____ FN ____).
- [ ] I checked at least 3 labels in `expected.yaml` against the RTL, and they are correct.
- [ ] I read items 4, 5 and 8 above and found no rule that hides a real bug, apart from those in KNOWN_ISSUES.md.
- [ ] I tried one design of my own, or a changed example, and the result was right.
- [ ] I tried to make `validate_edits` accept a non-fix, and it refused.
- [ ] The README claims (results, comparison table, limitations) match what I saw.
- [ ] Issues I found (or "none"): ______________________________________________

Signature: ____________________
