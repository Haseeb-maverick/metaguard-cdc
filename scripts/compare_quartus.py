#!/usr/bin/env python3
"""Run Intel Quartus Prime (Design Assistant, post-synthesis) on every CDC-Bench case and
score it against the same expected.yaml labels as MetaGuard.

    python scripts/compare_quartus.py --bench <bench dir> --work <work dir> [--jobs 3]

For each case:
  1. An SDC is written from the case's metaguard.yaml: one create_clock per clock port,
     set_clock_groups -asynchronous with one group per MetaGuard clock group, a virtual
     clock in its own group for every input declared 'async', set_input_delay for inputs
     declared synchronous to a clock. Quartus thus gets the same information as MetaGuard.
  2. scripts/quartus_cdc.tcl runs Analysis & Synthesis + Design Assistant (+ TimeQuest).
  3. <top>.drc.rpt is parsed. CDC/RDC rules (D101-D103, R101-R105) become findings
     (rule, destination register):
       D101 -> the destination node(s); D103 -> the first synchronizer node;
       D102 -> every synchronizer node; R10x -> every reset destination node.
     Quartus node names are mapped to MetaGuard register names
     ('inst_type:u_a|reg[3]~reg0' -> 'u_a.reg'). A register often has several names
     (a port, a wire in a child instance); every alias in the netlist is resolved, so
     Quartus is not marked down for choosing a different one.
  4. Scoring is location-level, exactly like MetaGuard's 'location' metric in
     `metaguard bench evaluate`:
       strict  : the finding's register must be an expected/allowed register;
       relaxed : additionally (a) for RECONVERGENCE / SYNC_DIVERGENCE labels the stages of
                 the synchronizers that feed the labelled register count as that label
                 (D102 names synchronizers, not the recombination point), and
                 (b) R10x findings on a reset the config declares `synchronized: true` are
                 dropped (SDC cannot express that).
Writes <work>/quartus_results.json and prints a table; every Quartus finding that matches
no label is listed for hand review.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from metaguard.bench import (_base, _prf, _score, _write_verilog, analyze_case,  # noqa: E402
                             load_case)
from metaguard.config import Config  # noqa: E402

DEFAULT_QUARTUS = r"C:\intelFPGA_lite\17.1\quartus\bin64\quartus_sh.exe"
CDC_RULES = ("D101", "D102", "D103", "R101", "R102", "R103", "R104", "R105")
PERIODS = [10.0, 13.0, 17.0, 23.0, 29.0, 31.0, 37.0, 41.0]


# ----------------------------------------------------------------------------- SDC
def write_sdc(res, cfg: Config, path: Path) -> dict:
    """SDC equivalent of the MetaGuard config. Returns a summary for the log."""
    ports = {p.split("[")[0] for p in (pb.label for pb in res.netlist.in_ports.values())}
    clock_ports = sorted({r[5:].split("[")[0] for d in res.analysis.domains.values()
                          for r in d.roots if r.startswith("port:")} & ports)
    groups: dict = {}
    lines = []
    for i, c in enumerate(clock_ports):
        lines.append(f"create_clock -name {c} -period {PERIODS[i % len(PERIODS)]:.3f} "
                     f"[get_ports {{{c}}}]")
        groups.setdefault(cfg.clock_group(c) or c, []).append(c)
    for port, spec in sorted(cfg.inputs.items()):
        base = port.split("[")[0]
        if base not in ports or base in clock_ports:
            continue
        sel = f"[get_ports {{{base} {base}[*]}}]"
        if spec == "async":
            v = f"mg_async_{base}"
            lines.append(f"create_clock -name {v} -period 7.000")
            groups.setdefault(f"async:{base}", []).append(v)
            lines.append(f"set_input_delay -clock {v} 1.0 {sel}")
        else:
            clk = spec if spec in clock_ports else next(
                (c for c in clock_ports if (cfg.clock_group(c) or c) == spec), None)
            if clk:
                lines.append(f"set_input_delay -clock {clk} 1.0 {sel}")
    if len(groups) > 1:
        lines.append("set_clock_groups -asynchronous " + " ".join(
            "-group [get_clocks {" + " ".join(g) + "}]" for g in groups.values()))
    path.write_text("\n".join(lines) + "\n")
    return {"clocks": clock_ports, "groups": list(groups)}


# ----------------------------------------------------------------------------- report
def alias_map(nl) -> dict:
    """Every RTL name of a register bit (and its bus name) -> MetaGuard register base name."""
    out = {}
    for net, info in nl.module["netnames"].items():
        net = net.lstrip("\\")
        for i, b in enumerate(info["bits"]):
            f = nl.q_of.get(b) if not isinstance(b, str) else None
            if f is not None:
                out.setdefault(f"{net}[{i}]", f.base)
                out.setdefault(net, f.base)
    return out


def quartus_text(verilog: str) -> str:
    """Quartus 17.1 crashes on escaped names that contain brackets (`\\u.coef[0] `), which
    Yosys writes for flattened arrays: use <0> there. qname() maps the names back."""
    return re.sub(r"\\\S+", lambda m: m[0].replace("[", "<").replace("]", ">"), verilog)


def qname(node: str, alias: dict) -> str:
    """Quartus node name -> MetaGuard register base name."""
    n = node.strip().replace(" (Bus)", "")
    n = n.split("~")[0]
    parts = [p.split(":", 1)[1] if ":" in p else p for p in n.split("|")]
    n = ".".join(parts).replace("\\", "").replace("<", "[").replace(">", "]").strip()
    return alias.get(n) or alias.get(_base(n)) or _base(n)


def parse_drc(rpt: Path) -> list:
    """List of dicts {rule, role, node, reset}. Only the violation tables are parsed."""
    out = []
    if not rpt.exists():
        return out
    rule, reset = None, None
    in_tables = False
    for line in rpt.read_text(errors="replace").splitlines():
        if re.match(r"; (Critical|High|Medium|Low|Information only) Violations", line):
            in_tables = True
            continue
        if line.startswith("+---") or not line.startswith(";"):
            if "Design Assistant Messages" in line:
                in_tables = False
            continue
        if not in_tables:
            continue
        cells = [c.strip() for c in line.strip().strip(";").split(";")]
        if len(cells) < 2:
            continue
        head, name = cells[0], cells[1]
        m = re.match(r"Rule ([A-Z]\d{3}):", head)
        if m:
            rule = m.group(1)
            reset = name or None
            continue
        if rule is None or not name:
            continue
        out.append({"rule": rule, "role": head, "node": name, "reset": reset})
    return out


def findings_from(entries: list, alias: dict) -> list:
    """(rule, register) pairs from parsed Design Assistant entries."""
    found = []
    for i, e in enumerate(entries):
        r, role = e["rule"], e["role"].lower()
        if r not in CDC_RULES:
            continue
        reg = qname(e["node"], alias)
        if r == "D101" and role.startswith("destination"):
            found.append((r, reg, e["reset"]))
        elif r == "D103" and role.startswith("synchronizer"):
            # first synchronizer node of each structure (stage 1)
            prev = entries[i - 1]["role"].lower() if i else ""
            if not prev.startswith("synchronizer"):
                found.append((r, reg, e["reset"]))
        elif r == "D102" and role.startswith("synchronizer"):
            found.append((r, reg, e["reset"]))
        elif r.startswith("R") and ("destination" in role or "node" in role):
            found.append((r, reg, e["reset"]))
    return found


# ----------------------------------------------------------------------------- per case
def relaxed_case(res, case: dict) -> dict:
    """Labels where RECONVERGENCE / SYNC_DIVERGENCE items also accept the synchronizer
    stages that feed the labelled register (a structural fact from the netlist)."""
    an, nl = res.analysis, res.netlist
    out = {"expected": [], "allowed": []}
    for key in ("expected", "allowed"):
        for item in case[key]:
            rules = item["rule"] if isinstance(item["rule"], list) else [item["rule"]]
            dsts = list(item["dst"]) if isinstance(item["dst"], list) else [item["dst"]]
            if set(rules) & {"RECONVERGENCE", "SYNC_DIVERGENCE"}:
                for v in an.violations:
                    if v.rule in ("RECONVERGENCE", "SYNC_DIVERGENCE") and _base(v.dst_name) in dsts:
                        ids = list(v.srcs) + [s for c in v.extra.get("chains", [])
                                              for s in an.chains[c].stages]
                        for s in ids:
                            c = an.chain_of.get(s)
                            stages = an.chains[c[0]].stages if c else [s]
                            dsts += [_base(nl.flops[u].name) for u in stages if u in nl.flops]
            out[key].append({"rule": item["rule"], "dst": sorted(set(dsts))})
    return out


def run_case(d: Path, work: Path, quartus: str, reuse: bool) -> dict:
    case = load_case(str(d))
    cfg = Config.load(str(d / case["config"])) if case.get("config") else Config()
    files = [str(d / f) for f in case["files"]]
    res = analyze_case(case)
    mg_found = sorted({(g.rule, g.dst_base) for g in res.groups
                       if g.severity != "INFO" and not g.waived})
    wd = work / d.name
    wd.mkdir(parents=True, exist_ok=True)
    sdc = wd / "clocks.sdc"
    sdc_info = write_sdc(res, cfg, sdc)
    rpt = wd / f"{case['top']}.drc.rpt"
    flat = wd / "flat.v"
    if not (reuse and rpt.exists()):
        def synth(srcs, params):
            cmd = [quartus, "-t", str(ROOT / "scripts" / "quartus_cdc.tcl"), str(wd), case["top"],
                   str(sdc)] + srcs + [f"{k}={v}" for k, v in params.items()]
            p = subprocess.run(cmd, capture_output=True, text=True, cwd=wd)
            (wd / "quartus.log").write_text(p.stdout + p.stderr)
            return p.stdout + p.stderr

        def flatten():
            _write_verilog(res.netlist.module, case["top"], str(flat))
            flat.write_text(quartus_text(flat.read_text()))
            return synth([str(flat)], {})

        ok = "Analysis & Synthesis was successful"
        if d.name.startswith("mut_"):            # already a Yosys netlist
            log = flatten()
        else:
            log = synth([str(Path(f).resolve()) for f in files], case.get("params") or {})
            if ok not in log:                    # RTL that Quartus rejects: same design, flattened
                shutil.rmtree(wd / "db", ignore_errors=True)
                (wd / f"{case['top']}.qsf").unlink(missing_ok=True)
                (wd / f"{case['top']}.qpf").unlink(missing_ok=True)
                log = flatten()
        if ok not in log:
            return {"case": d.name, "error": "Quartus synthesis failed: " +
                    " | ".join(ln for ln in log.splitlines() if "Error" in ln)[:400]}
    entries = parse_drc(rpt)
    alias = alias_map(res.netlist)
    qf = findings_from(entries, alias)
    strict = _score(sorted({(r, x) for r, x, _ in qf}), case, False)
    sync_resets = {r for r in cfg.resets if cfg.reset_synchronized(r)}
    qf_rel = [(r, x) for r, x, rst in qf
              if not (r.startswith("R") and rst and qname(rst, {}) in sync_resets)]
    rc = relaxed_case(res, case)
    relaxed = _score(sorted(set(qf_rel)), {**case, **rc}, False)
    mg = _score(mg_found, case, False)
    other = sorted({e["rule"] for e in entries if e["rule"] not in CDC_RULES})
    return {"case": d.name, "flattened": flat.exists(), "operator": case.get("operator", "hand-written"), "sdc": sdc_info,
            "quartus_findings": sorted({f"{r}:{x}" for r, x, _ in qf}),
            "quartus_other_rules": other,
            "strict": strict, "relaxed": relaxed, "metaguard": mg}


def totals(rows: list, key: str) -> dict:
    ok = [r for r in rows if "error" not in r]
    tp = sum(r[key]["tp"] for r in ok)
    fp = sum(r[key]["fp"] for r in ok)
    fn = sum(r[key]["fn"] for r in ok)
    p, rec, f = _prf(tp, fp, fn)
    return {"tp": tp, "fp": fp, "fn": fn, "precision": p, "recall": rec, "f1": f}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--bench", required=True)
    ap.add_argument("--work", required=True)
    ap.add_argument("--quartus", default=os.environ.get("QUARTUS_SH", DEFAULT_QUARTUS))
    ap.add_argument("--jobs", type=int, default=3)
    ap.add_argument("--only", help="only cases whose name contains this text")
    ap.add_argument("--reuse", action="store_true", help="re-parse existing reports, do not re-run Quartus")
    a = ap.parse_args(argv)
    bench, work = Path(a.bench), Path(a.work)
    work.mkdir(parents=True, exist_ok=True)
    dirs = sorted(d for d in bench.iterdir() if (d / "expected.yaml").exists()
                  and (not a.only or a.only in d.name))
    with ThreadPoolExecutor(max_workers=a.jobs) as ex:
        rows = list(ex.map(lambda d: _safe(d, work, a.quartus, a.reuse), dirs))
    out = {"quartus": a.quartus, "cases": rows,
           "totals": {k: totals(rows, k) for k in ("metaguard", "strict", "relaxed")},
           "errors": [r for r in rows if "error" in r]}
    (work / "quartus_results.json").write_text(json.dumps(out, indent=2))
    print(f"{len(rows)} cases, {len(out['errors'])} errors")
    print(f"{'tool / metric (location-level)':40s} {'TP':>4} {'FP':>4} {'FN':>4} {'prec':>7} {'recall':>7} {'F1':>7}")
    for k, label in (("metaguard", "MetaGuard"), ("strict", "Quartus Design Assistant (strict)"),
                     ("relaxed", "Quartus Design Assistant (relaxed)")):
        t = out["totals"][k]
        print(f"{label:40s} {t['tp']:4d} {t['fp']:4d} {t['fn']:4d} {t['precision']:7.3f} "
              f"{t['recall']:7.3f} {t['f1']:7.3f}")
    print("\nper case (relaxed Quartus vs MetaGuard):")
    for r in rows:
        if "error" in r:
            print(f"  {r['case']:44s} ERROR {r['error'][:100]}")
            continue
        q, m = r["relaxed"], r["metaguard"]
        print(f"  {r['case']:44s} Q tp{q['tp']} fp{q['fp']} fn{q['fn']}   MG tp{m['tp']} fp{m['fp']} fn{m['fn']}"
              + (f"   Q-missed {q['missed']}" if q["missed"] else "")
              + (f"   Q-extra {q['false']}" if q["false"] else ""))
    return 0


def _safe(d, work, quartus, reuse):
    try:
        return run_case(d, work, quartus, reuse)
    except Exception as exc:  # keep going; report the case as an error
        return {"case": d.name, "error": f"{type(exc).__name__}: {exc}"[:400]}


if __name__ == "__main__":
    sys.exit(main())
