"""CDC-Bench: a labelled benchmark of CDC/RDC bugs, and the evaluation harness.

Cases come from two sources:
  1. hand-written designs in examples/*/ with an `expected.yaml` ground truth;
  2. mutants: a clean synchronizer / reset structure of a hand-written design is
     broken by a mutation operator at netlist level and written back to Verilog
     (tool-independent: any CDC tool can be run on the mutant .v files).

Mutation operators (label = what a correct tool must report)
  REMOVE_STAGE  2-flop synchronizer loses its first flop            -> NO_SYNC
  ADD_COMB      XOR with another source-domain flop before stage 1 -> COMB_BEFORE_SYNC
  TAP_STAGE1    first synchronizer flop also drives a new output     -> SYNC_FANOUT
  DUP_SYNC      source synchronized twice, copies XOR-ed in a flop  -> SYNC_DIVERGENCE + RECONVERGENCE
  RAW_RESET     register reset from the raw reset, bypassing its reset synchronizer -> ASYNC_RESET_UNSYNC

Metrics
  rule-level   : a finding matches an expected item if rule AND destination register match
  location-level: only the destination register must match (lets us compare with a
                 naive "every cross-domain capture is a violation" baseline)
"""
from __future__ import annotations

import copy
import json
import os
import random
import re
import shutil
from pathlib import Path
from typing import Dict, List, Optional

import yaml

from .api import analyze, regroup
from .config import Config
from .yosys import have_slang, run_yosys_script, ys_path

EXAMPLES = Path(__file__).resolve().parent.parent / "examples"
OPERATORS = ["REMOVE_STAGE", "ADD_COMB", "TAP_STAGE1", "DUP_SYNC", "RAW_RESET"]


# ----------------------------------------------------------------------------- utils
def _as_list(x) -> List[str]:
    return list(x) if isinstance(x, (list, tuple)) else [x]


def load_case(d: str) -> dict:
    with open(os.path.join(d, "expected.yaml")) as fh:
        case = yaml.safe_load(fh)
    case["dir"] = d
    case.setdefault("expected", [])
    case.setdefault("allowed", [])
    return case


def analyze_case(case: dict, keep_waivers: bool = False):
    """Run the analysis exactly as the case's expected.yaml describes it.

    Hand-written waivers are ignored by default: the score must measure the tool, not our
    waivers. keep_waivers=True gives the result a user sees with the documented waivers."""
    d = Path(case["dir"])
    cfg = Config.load(str(d / case["config"])) if case.get("config") else Config()
    if not keep_waivers:
        cfg.waivers = []
    return analyze([str(d / f) for f in case["files"]], case["top"], cfg,
                   params=case.get("params"), frontend=case.get("frontend", "verilog"))


def _base(name: str) -> str:
    return re.sub(r"\[\d+\]$", "", name)


class _Mod:
    """Small helper to edit a Yosys JSON module."""

    def __init__(self, module: dict):
        self.m = copy.deepcopy(module)
        bits = [b for c in self.m["cells"].values() for v in c["connections"].values()
                for b in v if isinstance(b, int)]
        bits += [b for n in self.m["netnames"].values() for b in n["bits"] if isinstance(b, int)]
        bits += [b for p in self.m["ports"].values() for b in p["bits"] if isinstance(b, int)]
        self.next = max(bits + [1]) + 1
        self.k = 0

    def bit(self, name: Optional[str] = None) -> int:
        b = self.next
        self.next += 1
        if name:
            self.m["netnames"][name] = {"hide_name": 0, "bits": [b], "attributes": {}}
        return b

    def cell(self, ctype: str, conns: dict, params: dict, dirs: dict) -> str:
        name = f"mg_mut_{self.k}"
        self.k += 1
        self.m["cells"][name] = {"hide_name": 0, "type": ctype, "parameters": params,
                                 "attributes": {}, "port_directions": dirs, "connections": conns}
        return name

    def output(self, name: str, bit: int):
        self.m["ports"][name] = {"direction": "output", "bits": [bit]}

    def dff_like(self, proto: dict, index: int, d: int, q: int) -> str:
        """1-bit copy of bit `index` of flop cell `proto` (same clock/reset) with new D/Q."""
        c = copy.deepcopy(proto)
        c["connections"]["D"] = [d]
        c["connections"]["Q"] = [q]
        p = c["parameters"]
        p["WIDTH"] = format(1, "032b")
        for k in ("ARST_VALUE", "SRST_VALUE"):
            if k in p:
                v = str(p[k])[::-1]          # Yosys stores MSB first
                p[k] = v[index] if index < len(v) else "0"
        for k in ("SET", "CLR"):
            if k in c["connections"]:
                c["connections"][k] = [c["connections"][k][index]]
        name = f"mg_mut_{self.k}"
        self.k += 1
        self.m["cells"][name] = c
        return name


def an_is_bridge(res, chain) -> bool:
    f = res.netlist.flops.get(chain.src)
    return f is not None and res.analysis._is_reset_chain(chain.cid)


def _dedup(items: list) -> list:
    out, seen = [], set()
    for it in items:
        key = json.dumps(it, sort_keys=True)
        if key not in seen:
            seen.add(key)
            out.append(it)
    return out


def _w32(v: int) -> str:
    return format(v, "032b")


def _write_verilog(module: dict, top: str, out_v: str) -> None:
    js = out_v + ".json"
    with open(js, "w") as fh:
        json.dump({"creator": "metaguard-bench", "modules": {top: module}}, fh)
    run_yosys_script(f"read_json {ys_path(js)}\nopt_clean\n"
                     f"write_verilog -noattr {ys_path(out_v)}\n")
    os.unlink(js)


# ----------------------------------------------------------------------------- mutations
def _clean_sites(res, case) -> dict:
    """Synchronizer chains and reset-synchronized registers not involved in any label."""
    nl, an = res.netlist, res.analysis
    labelled = set()
    for item in case["expected"] + case["allowed"]:
        labelled |= set(_as_list(item["dst"]))
    mb = {cid for cids in an.multibit_groups.values() for cid in cids}
    # chains whose outputs take part in a labelled finding (e.g. a RECONVERGENCE) are not
    # mutated: breaking them would change that finding, not add a new, separate bug
    involved = set()
    for v in an.violations:
        if v.severity == "INFO":
            continue
        if any(_match(it, v.rule, _base(v.dst_name), False) for it in case["expected"] + case["allowed"]):
            involved |= set(v.srcs)
    chains = []
    for c in an.chains:
        if not c.ok or c.cid in mb or c.src.startswith("in:") or len(c.stages) != 2:
            continue
        names = {_base(nl.flops[u].name) for u in c.stages}
        if names & labelled or set(c.stages) & involved:
            continue
        chains.append(c)
    regs = {}
    for f in nl.flops.values():
        if not f.arst or f.uid in an.reset_member or f.kind != "ff":
            continue
        if _base(f.name) in labelled:
            continue
        bit = f.arst[0][0]
        src = nl.q_of.get(bit)
        if src is None or src.uid not in an.reset_member:
            continue
        regs.setdefault(f.cell, f)
    return {"chains": chains, "regs": list(regs.values())}


def _mutate(res, op: str, site) -> Optional[tuple]:
    nl, an = res.netlist, res.analysis
    M = _Mod(nl.module)
    cells = M.m["cells"]
    if op in ("REMOVE_STAGE", "ADD_COMB", "TAP_STAGE1", "DUP_SYNC"):
        c = site
        s1, s2 = nl.flops[c.stages[0]], nl.flops[c.stages[1]]
        src_bit = s1.d[0]
        if op == "REMOVE_STAGE":
            cells[s2.cell]["connections"]["D"][s2.index] = src_bit
            return M.m, [{"rule": "NO_SYNC", "dst": _base(s2.name)}]
        if op == "ADD_COMB":
            sg = c.src_group
            other = [f for f in nl.flops.values() if f.kind == "ff" and f.uid != c.src
                     and an.dom_group(f.uid) == sg and not isinstance(f.q, str)]
            if not other:
                return None
            o = sorted(other, key=lambda f: f.uid)[0]
            y = M.bit()
            M.cell("$xor", {"A": [src_bit], "B": [o.q], "Y": [y]},
                   {"A_SIGNED": _w32(0), "B_SIGNED": _w32(0), "A_WIDTH": _w32(1),
                    "B_WIDTH": _w32(1), "Y_WIDTH": _w32(1)},
                   {"A": "input", "B": "input", "Y": "output"})
            cells[s1.cell]["connections"]["D"][s1.index] = y
            return M.m, [{"rule": "COMB_BEFORE_SYNC", "dst": _base(s1.name)}]
        if op == "TAP_STAGE1":
            M.output("mg_mut_tap", s1.q)
            return M.m, [{"rule": "SYNC_FANOUT", "dst": _base(s1.name)}]
        if op == "DUP_SYNC":
            proto1 = cells[s1.cell]
            proto2 = cells[s2.cell]
            q1 = M.bit("mg_dup_s1")
            q2 = M.bit("mg_dup_s2")
            M.dff_like(proto1, s1.index, src_bit, q1)
            M.dff_like(proto2, s2.index, q1, q2)
            x = M.bit()
            M.cell("$xor", {"A": [s2.q], "B": [q2], "Y": [x]},
                   {"A_SIGNED": _w32(0), "B_SIGNED": _w32(0), "A_WIDTH": _w32(1),
                    "B_WIDTH": _w32(1), "Y_WIDTH": _w32(1)},
                   {"A": "input", "B": "input", "Y": "output"})
            qd = M.bit("mg_dup_cmp")
            M.dff_like(proto2, s2.index, x, qd)
            M.output("mg_mut_dup", qd)
            labels = [{"rule": "SYNC_DIVERGENCE", "dst": [_base(s1.name), "mg_dup_s1"]}]
            if not an._is_reset_chain(c.cid):
                # recombining two copies of a *reset* synchronizer is not reported as data
                # reconvergence (by design), so it is only expected for data synchronizers
                labels.append({"rule": "RECONVERGENCE", "dst": "mg_dup_cmp"})
            return M.m, labels
    if op == "RAW_RESET":
        f = site
        bit = f.arst[0][0]
        rs = nl.q_of[bit]
        chain = an.reset_chains[an.reset_member[rs.uid]]
        raw = nl.flops[chain[0]].arst[0][0]
        cells[f.cell]["connections"]["ARST"] = [raw]
        return M.m, [{"rule": "ASYNC_RESET_UNSYNC", "dst": _base(f.name)}]
    return None


# ----------------------------------------------------------------------------- generate
def generate_bench(outdir: str, seed: int = 1, per_op: int = 4,
                   src: Optional[str] = None) -> int:
    rng = random.Random(seed)
    src = Path(src) if src else EXAMPLES
    if os.path.exists(outdir):
        shutil.rmtree(outdir)
    os.makedirs(outdir)
    n = 0
    for d in sorted(p for p in src.iterdir() if (p / "expected.yaml").exists()):
        case = load_case(str(d))
        if case.get("frontend") == "slang" and not have_slang():
            print(f"skipping {d.name}: needs the yosys-slang plugin")
            continue
        dst = os.path.join(outdir, f"hand_{d.name}")
        shutil.copytree(d, dst)
        n += 1
        if not case.get("mutate", True):
            continue
        res = analyze_case(case)
        sites = _clean_sites(res, case)
        for op in OPERATORS:
            pool = sites["regs"] if op == "RAW_RESET" else sites["chains"]
            pool = sorted(pool, key=lambda x: getattr(x, "uid", None) or str(getattr(x, "cid", "")))
            for k, site in enumerate(rng.sample(pool, min(per_op, len(pool)))):
                out = _mutate(res, op, site)
                if out is None:
                    continue
                module, labels = out
                allowed = list(case["allowed"])
                if op != "RAW_RESET" and an_is_bridge(res, site):
                    # breaking the synchronizer behind a reset bridge leaves the bridge flop's
                    # async reset unsynchronized: a correct consequence
                    allowed.append({"rule": "ASYNC_RESET_UNSYNC",
                                    "dst": _base(res.netlist.flops[site.src].name)})
                if op != "RAW_RESET":
                    # captures qualified by this synchronizer (handshake / MCP data) lose
                    # their qualifier: reporting them as NO_SYNC is a correct consequence
                    for v in res.analysis.violations:
                        if v.rule == "MUX_SYNC" and site.cid in v.extra.get("qualifiers", []):
                            allowed.append({"rule": "NO_SYNC", "dst": _base(v.dst_name)})
                mdir = os.path.join(outdir, f"mut_{d.name}_{op.lower()}_{k}")
                os.makedirs(mdir)
                _write_verilog(module, case["top"], os.path.join(mdir, "design.v"))
                if case.get("config"):
                    shutil.copy(d / case["config"], os.path.join(mdir, "metaguard.yaml"))
                exp = {"top": case["top"], "files": ["design.v"],
                       "config": "metaguard.yaml" if case.get("config") else None,
                       "operator": op, "base": d.name,
                       "expected": case["expected"] + labels, "allowed": _dedup(allowed)}
                with open(os.path.join(mdir, "expected.yaml"), "w") as fh:
                    yaml.safe_dump(exp, fh, sort_keys=False)
                n += 1
    return n


# ----------------------------------------------------------------------------- evaluate
def _match(item, rule: str, dst: str, rule_level: bool) -> bool:
    if dst not in _as_list(item["dst"]):
        return False
    return (not rule_level) or rule in _as_list(item["rule"])


def _score(found, case, rule_level: bool) -> dict:
    exp, allowed = case["expected"], case["allowed"]
    matched = [False] * len(exp)
    fp = []
    for rule, dst in found:
        hit = False
        for i, item in enumerate(exp):
            if _match(item, rule, dst, rule_level):
                matched[i] = True
                hit = True
        if not hit and not any(_match(a, rule, dst, rule_level) for a in allowed):
            fp.append(f"{rule}:{dst}")
    if not rule_level:
        fp = sorted(set(fp))
    return {"tp": sum(matched), "fn": len(exp) - sum(matched), "fp": len(fp),
            "missed": [f"{_as_list(e['rule'])[0]}:{_as_list(e['dst'])[0]}" for e, m in
                       zip(exp, matched) if not m], "false": fp}


def naive_findings(res) -> List[tuple]:
    """Baseline: every flop that captures a signal from another clock group is a violation."""
    an, nl = res.analysis, res.netlist
    out = set()
    for f in nl.flops.values():
        if f.uid not in an.flop_domain or f.kind == "mem":
            continue
        data, ctrl = an._flop_sources(f)
        if an._async(f, data | ctrl):
            out.add(("NAIVE", _base(f.name)))
    return sorted(out)


def evaluate(benchdir: str, formal: bool = False, waivers: bool = False) -> dict:
    cases = []
    for d in sorted(Path(benchdir).iterdir()):
        if not (d / "expected.yaml").exists():
            continue
        case = load_case(str(d))
        try:
            res = analyze_case(case, keep_waivers=waivers)
            if formal:
                from .formal import check_multibit
                res.formal = check_multibit(res, outdir=str(d / "formal_run"))
                regroup(res)
        except Exception as exc:
            cases.append({"case": d.name, "error": str(exc)[:300]})
            continue
        found = sorted({(g.rule, g.dst_base) for g in res.groups
                        if g.severity != "INFO" and not g.waived})
        cases.append({
            "case": d.name, "operator": case.get("operator", "hand-written"),
            "expected": len(case["expected"]),
            "rule": _score(found, case, True),
            "location": _score([(r, x) for r, x in found], case, False),
            "naive": _score(naive_findings(res), case, False),
            "raw_findings": res.summary["raw_violations"], "groups": res.summary["groups"],
        })
    return {"cases": cases, "formal": formal, "waivers": waivers, "totals": _totals(cases)}


def _prf(tp, fp, fn):
    p = tp / (tp + fp) if tp + fp else 1.0
    r = tp / (tp + fn) if tp + fn else 1.0
    f = 2 * p * r / (p + r) if p + r else 0.0
    return round(p, 3), round(r, 3), round(f, 3)


def _totals(cases) -> dict:
    out = {}
    ok = [c for c in cases if "error" not in c]
    for key in ("rule", "location", "naive"):
        tp = sum(c[key]["tp"] for c in ok)
        fp = sum(c[key]["fp"] for c in ok)
        fn = sum(c[key]["fn"] for c in ok)
        p, r, f = _prf(tp, fp, fn)
        out[key] = {"tp": tp, "fp": fp, "fn": fn, "precision": p, "recall": r, "f1": f}
    raw = sum(c["raw_findings"] for c in ok)
    grp = sum(c["groups"] for c in ok)
    out["review_reduction"] = round(raw / grp, 2) if grp else None
    out["cases"] = len(cases)
    out["errors"] = len(cases) - len(ok)
    by_op: Dict[str, dict] = {}
    for c in ok:
        o = by_op.setdefault(c["operator"], {"cases": 0, "tp": 0, "fn": 0, "fp": 0})
        o["cases"] += 1
        for k in ("tp", "fn", "fp"):
            o[k] += c["rule"][k]
    out["by_operator"] = by_op
    return out


def format_table(out: dict) -> str:
    t = out["totals"]
    lines = [f"CDC-Bench: {t['cases']} cases ({t['errors']} errors), formal={'on' if out['formal'] else 'off'}"
             + (", documented waivers applied" if out.get("waivers") else ""),
             f"{'metric':<22}{'TP':>5}{'FP':>5}{'FN':>5}{'prec':>8}{'recall':>8}{'F1':>7}"]
    for key, label in (("rule", "MetaGuard rule-level"), ("location", "MetaGuard location"),
                       ("naive", "naive baseline (loc.)")):
        r = t[key]
        lines.append(f"{label:<22}{r['tp']:>5}{r['fp']:>5}{r['fn']:>5}{r['precision']:>8.3f}"
                     f"{r['recall']:>8.3f}{r['f1']:>7.3f}")
    lines.append(f"review reduction (raw findings / groups): {t['review_reduction']}x")
    lines.append("per operator (rule-level):")
    for op, o in sorted(t["by_operator"].items()):
        lines.append(f"  {op:<14} cases {o['cases']:>3}  TP {o['tp']:>3}  FN {o['fn']:>3}  FP {o['fp']:>3}")
    bad = [c for c in out["cases"] if "error" not in c and (c["rule"]["fn"] or c["rule"]["fp"])]
    for c in bad[:20]:
        lines.append(f"  ! {c['case']}: missed {c['rule']['missed']} false {c['rule']['false']}")
    for c in out["cases"]:
        if "error" in c:
            lines.append(f"  ERROR {c['case']}: {c['error']}")
    return "\n".join(lines)
