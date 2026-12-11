#!/usr/bin/env python3
"""Score cdc-auto-tool (https://pypi.org/project/cdc-auto-tool/) on CDC-Bench, the same way
scripts/compare_quartus.py scores Quartus: location-level, against the same expected.yaml labels.

    python -m venv <venv> && <venv>/bin/pip install cdc-auto-tool==5.0.3
    python scripts/compare_cdc_auto_tool.py --bench <bench dir> --python <venv python> --work <dir>

For each case, its files are concatenated into <work>/<case>/<top>.v (the tool reads one file
and prefers the module whose name matches the file name), and scripts/cdc_auto_tool_runner.py
is run with the venv's Python. The tool has no configuration for clock groups or asynchronous
inputs; it treats every distinctly named clock in an `always @(posedge clk)` as its own domain.

Two rows are reported:
  parser     : CDCParser.violations, the findings `cdc-auto-tool --check` gates on;
  + edge     : plus the EdgeCaseDetector issues (async reset, mux, comb after sync, ...).
A finding is (rule, destination register); see the runner for how registers are found.
A finding that names no register is counted as one false alarm ('<unmapped>').
Scoring is location-level (rule names differ between tools), as for Quartus.

--split-decls rewrites `reg [7:0] a, b;` as one declaration per line first. The tool's
declaration regex only accepts one name per statement, so this is its best case; the default
run uses the files unchanged.
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from metaguard.bench import _base, _prf, _score, load_case  # noqa: E402

RUNNER = ROOT / "scripts" / "cdc_auto_tool_runner.py"


DECL = re.compile(r"^(\s*)(reg|wire|logic)\s+(\[[^\]]*\]\s*)?([\w\s,]+);", re.M)


def split_decls(text: str) -> str:
    def one(m):
        ind, kind, rng = m.group(1), m.group(2), m.group(3) or ""
        return "\n".join(f"{ind}{kind} {rng}{n.strip()};" for n in m.group(4).split(",") if n.strip())
    return DECL.sub(one, text)


def run_case(d: Path, work: Path, py: str, split: bool = False) -> dict:
    case = load_case(str(d))
    wd = work / d.name
    wd.mkdir(parents=True, exist_ok=True)
    src = wd / f"{case['top']}.v"
    text = "\n".join((d / f).read_text(errors="replace") for f in case["files"])
    src.write_text(split_decls(text) if split else text)
    out = wd / "cdc_auto_tool.json"
    r = subprocess.run([py, "-I", str(RUNNER), str(src), str(out)], cwd=wd,
                       capture_output=True, text=True, timeout=600)
    if r.returncode or not out.exists():
        tail = (r.stderr or r.stdout).strip().splitlines()[-1:] or ["no output"]
        return {"case": d.name, "error": tail[0]}
    res = json.loads(out.read_text())

    def findings(items, rule_key):
        f = set()
        for i, it in enumerate(items):
            regs = it["dst_regs"] or [f"<unmapped {rule_key}:{i}>"]
            f |= {(it.get("type", "CROSSING"), _base(x)) for x in regs}
        return sorted(f)

    parser = findings(res["violations"], "violation")
    edge = sorted(set(parser) | set(findings(res["edge_cases"], "edge")))
    return {"case": d.name, "operator": case.get("operator", "hand-written"),
            "top_seen": res["top"], "raw_violations": len(res["violations"]),
            "raw_edge_cases": len(res["edge_cases"]),
            "parser": _score(parser, case, False), "edge": _score(edge, case, False)}


def totals(rows, key):
    ok = [r for r in rows if "error" not in r]
    tp, fp, fn = (sum(r[key][k] for r in ok) for k in ("tp", "fp", "fn"))
    return tp, fp, fn, *_prf(tp, fp, fn)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--bench", required=True)
    ap.add_argument("--python", required=True, help="Python of the venv with cdc-auto-tool")
    ap.add_argument("--work", required=True)
    ap.add_argument("--split-decls", action="store_true",
                    help="one declaration per line first (the tool's best case)")
    a = ap.parse_args(argv)
    work = Path(a.work)
    cases = sorted(p for p in Path(a.bench).iterdir() if (p / "expected.yaml").exists())
    rows = []
    for d in cases:
        try:
            rows.append(run_case(d, work, a.python, a.split_decls))
        except Exception as e:  # report, never hide
            rows.append({"case": d.name, "error": f"{type(e).__name__}: {e}"})
    (work / "cdc_auto_tool_results.json").write_text(json.dumps(rows, indent=1))
    err = [r for r in rows if "error" in r]
    print(f"CDC-Bench: {len(rows)} cases ({len(err)} errors), split-decls={'on' if a.split_decls else 'off'}")
    for r in err:
        print(f"  ERROR {r['case']}: {r['error']}")
    print(f"{'tool / metric (location-level)':40s} {'TP':>4} {'FP':>4} {'FN':>4} "
          f"{'prec':>7} {'recall':>7} {'F1':>7}")
    for key, label in (("parser", "cdc-auto-tool 5.0.3 (parser, --check)"),
                       ("edge", "cdc-auto-tool 5.0.3 (+ edge cases)")):
        tp, fp, fn, p, rc, f = totals(rows, key)
        print(f"{label:40s} {tp:4d} {fp:4d} {fn:4d} {p:7.3f} {rc:7.3f} {f:7.3f}")
    by: dict = {}
    for r in rows:
        if "error" in r:
            continue
        o = by.setdefault(r["operator"], [0, 0, 0, 0])
        o[0] += 1
        for i, k in enumerate(("tp", "fp", "fn"), 1):
            o[i] += r["edge"][k]
    print("per operator (+ edge cases): cases TP FP FN")
    for op, (n, tp, fp, fn) in sorted(by.items()):
        print(f"  {op:14s} {n:4d} {tp:4d} {fp:4d} {fn:4d}")
    print("hand-written / third-party cases (+ edge cases):")
    for r in rows:
        if "error" not in r and r["operator"] == "hand-written":
            e = r["edge"]
            print(f"  {r['case']:34s} top={r['top_seen']:22s} TP {e['tp']} FP {e['fp']} FN {e['fn']}"
                  f"  missed={e['missed']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
