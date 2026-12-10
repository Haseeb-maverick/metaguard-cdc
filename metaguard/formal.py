"""Formal confirmation of multi-bit synchronizers with SymbiYosys.

For every MULTIBIT_SYNC group MetaGuard writes a copy of the *same* netlist it
analysed, appends a checker and runs SymbiYosys in multiclock mode:

    assert property: at most one bit of the source bus changes per step  ($onehot0(x ^ $past(x)))

Assumptions: the source register's resets (asynchronous and synchronous) are asserted
in the first step; every clock input toggles at least once every `clock_period` steps
(needed for k-induction to converge; it does not restrict clock ratios). Checking
starts once the source register has actually been reset, and steps in which a reset
is (or was) active are excluded: a pointer jumping to zero during reset is not a bug.

Result per group:
    PROVEN         unbounded proof (ABC PDR or k-induction) -> MULTIBIT_SYNC is waived
    BOUNDED_PASS   no counterexample up to `depth` steps (induction inconclusive)
    VACUOUS        the bus cannot change outside reset (cover failed): no conclusion
    FAIL           counterexample found           -> GRAY_VIOLATION (ERROR) + VCD trace
    INCONCLUSIVE   solver time limits reached
    ERROR          tool problem (message in detail)
"""
from __future__ import annotations

import json
import os
import re
import shutil
import signal
import subprocess
from typing import List, Optional

from .analysis import Violation
from .yosys import run_yosys_script, workdir, ys_path


def _vid(name: str) -> str:
    """Verilog identifier for a (possibly hierarchical/escaped) net name."""
    if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_$]*", name):
        return name
    return "\\" + name + " "


def _bit_ref(label: str) -> str:
    m = re.fullmatch(r"(.*)\[(\d+)\]", label)
    if m:
        return f"{_vid(m.group(1))}[{m.group(2)}]"
    return _vid(label)


def find_sby() -> Optional[str]:
    for n in ("sby", "yowasp-sby"):
        p = shutil.which(n)
        if p:
            return p
    return None


def find_solver() -> Optional[str]:
    for n in ("yices-smt2", "boolector", "bitwuzla", "z3"):
        if shutil.which(n):
            return {"yices-smt2": "yices", "boolector": "boolector", "bitwuzla": "bitwuzla",
                    "z3": "z3"}[n]
    return None


def netlist_to_verilog(res, out_v: str) -> None:
    js = out_v + ".json"
    with open(js, "w") as fh:
        json.dump({"creator": "metaguard", "modules": {res.top: res.netlist.module}}, fh)
    # -norename keeps tool-generated net names, so the checker can reference them
    run_yosys_script(f"read_json {ys_path(js)}\n"
                     f"write_verilog -noattr -norename {ys_path(out_v)}\n")


def _reset_info(res, flop_uids: List[str]):
    """Reset conditions of the source flops: list of (net, active level, 'async'|'sync')."""
    nl = res.netlist
    out = []
    seen = set()
    for uid in flop_uids:
        f = nl.flops.get(uid)
        if not f:
            continue
        cands = [(b, lvl, "async") for b, lvl in f.arst]
        if f.srst is not None:
            cands.append((f.srst, f.srst_pol, "sync"))
        for bit, lvl, kind in cands:
            if isinstance(bit, str) or bit in seen:
                continue
            name = nl.names.get(bit)
            if name:
                seen.add(bit)
                out.append((name, lvl, kind))
    return out


def _src_clock(res, flop_uids: List[str]):
    nl = res.netlist
    for uid in flop_uids:
        f = nl.flops.get(uid)
        if f and f.clk is not None and not isinstance(f.clk, str) and nl.names.get(f.clk):
            return nl.names[f.clk], f.clk_pol
    return None


def _clock_ports(res) -> List[str]:
    clocks = set()
    for d in res.analysis.domains.values():
        for r in d.roots:
            if r.startswith("port:"):
                clocks.add(r[5:])
    return sorted(clocks)


def build_checker(res, group_violation: Violation, clock_period: int = 3):
    """Return (checker Verilog text, has_reset)."""
    nl = res.netlist
    srcs = group_violation.srcs
    flops = [s for s in srcs if not s.startswith("in:")]
    bits = [_bit_ref(nl.label(s)) for s in srcs]
    w = len(bits)
    vec = "{" + ", ".join(reversed(bits)) + "}"
    resets = _reset_info(res, flops)
    sclk = _src_clock(res, flops)
    has_async = any(k == "async" for _, _, k in resets)
    lines = ["", "  // ---------------- MetaGuard formal checker (generated)",
             "  reg mg_init = 1'b1;",
             "  always @($global_clock) mg_init <= 1'b0;"]
    for i, c in enumerate(_clock_ports(res)):
        ref = _bit_ref(c)
        lines += [f"  reg mg_cp{i}; reg [3:0] mg_cc{i} = 4'd0;",
                  f"  always @($global_clock) begin mg_cp{i} <= {ref}; "
                  f"mg_cc{i} <= ({ref} != mg_cp{i}) ? 4'd0 : mg_cc{i} + 4'd1; end",
                  f"  always @* assume(mg_cc{i} < 4'd{clock_period});"]
    if resets:
        conds = " || ".join(f"({_bit_ref(n)} == 1'b{lvl})" for n, lvl, _ in resets)
        lines += [f"  wire mg_rst_now = {conds};",
                  "  always @* if (mg_init) assume(mg_rst_now);",
                  "  reg mg_rst_prev = 1'b1;",
                  "  always @($global_clock) mg_rst_prev <= mg_rst_now;"]
        if has_async or sclk is None:
            lines += ["  wire mg_apply = mg_rst_now;"]
        else:  # synchronous reset takes effect at a source clock edge
            cref, pol = _bit_ref(sclk[0]), sclk[1]
            lines += ["  reg mg_sclk_prev = 1'b0;",
                      f"  always @($global_clock) mg_sclk_prev <= {cref};",
                      f"  wire mg_apply = mg_rst_now && ({cref} == 1'b{pol}) && (mg_sclk_prev != 1'b{pol});"]
        lines += ["  reg mg_armed = 1'b0;   // set once the source register has been reset",
                  "  always @($global_clock) if (mg_apply) mg_armed <= 1'b1;",
                  "  wire mg_quiet = mg_armed && !mg_rst_now && !mg_rst_prev;"]
    else:
        lines += ["  wire mg_quiet = 1'b1;"]
    lines += [f"  reg [{w - 1}:0] mg_prev;",
              f"  always @($global_clock) mg_prev <= {vec};",
              f"  always @* if (!mg_init && mg_quiet) assert($onehot0({vec} ^ mg_prev));",
              "  // non-vacuity: the bus must be able to change outside reset",
              f"  always @* if (!mg_init && mg_quiet) cover({vec} != mg_prev);",
              "  // ---------------- end of checker", ""]
    return "\n".join(lines), bool(resets)


def _inject(verilog: str, top: str, checker: str) -> str:
    m = re.search(r"\bmodule\s+\\?" + re.escape(top) + r"\b", verilog)
    if not m:
        raise RuntimeError(f"module {top} not found in flattened Verilog")
    end = verilog.find("endmodule", m.end())
    return verilog[:end] + checker + "\n" + verilog[end:]


def _sby_file_entry(design_v: str, dirpath: str) -> str:
    """[files] line. sby splits it on whitespace (two tokens = 'dest src'), so a path with a
    space must be given relative to the .sby file's directory."""
    if os.path.dirname(os.path.abspath(design_v)) == os.path.abspath(dirpath):
        return os.path.basename(design_v)
    path = os.path.abspath(design_v)
    if any(c.isspace() for c in path):
        raise RuntimeError(f"sby cannot take a path with spaces: {path}")
    return path


def _run_sby(dirpath: str, name: str, design_v: str, top: str, mode: str, depth: int,
             solver: str, timeout: int, engine: Optional[str] = None, tag: str = "") -> dict:
    sby = find_sby()
    # sby runs with cwd=dirpath, so a relative dirpath would be applied twice (`-o out --formal`)
    dirpath = os.path.abspath(dirpath)
    engine = engine or f"smtbmc {solver}"
    cfg = f"""[options]
mode {mode}
depth {depth}
multiclock on

[engines]
{engine}

[script]
read -formal {os.path.basename(design_v)}
prep -top {top}
# cone-of-influence reduction: only logic feeding the checker is kept
delete -output {top}/o:*
opt_clean

[files]
{_sby_file_entry(design_v, dirpath)}
"""
    job = f"{name}_{mode}{tag}"
    sbyfile = os.path.join(dirpath, f"{job}.sby")
    with open(sbyfile, "w") as fh:
        fh.write(cfg)
    proc = subprocess.Popen([sby, "-f", sbyfile], cwd=dirpath, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, text=True, start_new_session=True)
    try:
        log, _ = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        # kill sby *and* its solver processes (own process group)
        try:
            if hasattr(os, "killpg"):
                os.killpg(proc.pid, signal.SIGKILL)
            else:  # Windows has no process groups: kill the process tree
                subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                               capture_output=True)
        except ProcessLookupError:
            pass
        proc.communicate()
        return {"status": "TIMEOUT", "log": "", "trace": None}
    status = "ERROR"
    for line in log.splitlines()[::-1]:
        m = re.search(r"DONE \((PASS|FAIL|UNKNOWN|ERROR|TIMEOUT)", line)
        if m:
            status = m.group(1)
            break
    trace = None
    tdir = os.path.join(dirpath, job)
    for root, _, files in os.walk(tdir):
        for f in files:
            if f.endswith(".vcd"):
                trace = os.path.join(root, f)
    return {"status": status, "log": log[-3000:], "trace": trace}


def check_multibit(res, depth: int = 24, clock_period: int = 3, bmc_timeout: int = 120,
                   prove_timeout: int = 900, outdir: Optional[str] = None) -> List[dict]:
    """Run the Gray-code check for every MULTIBIT_SYNC violation. Updates violations.

    Flow per bus: unbounded proof with ABC PDR -> BMC (readable counterexample, or
    bounded evidence) -> k-induction if still open -> cover check against vacuity."""
    results = []
    mbs = [v for v in res.analysis.violations if v.rule == "MULTIBIT_SYNC"]
    if not mbs:
        return results
    sby, solver = find_sby(), find_solver()
    if not sby or not solver:
        for v in mbs:
            results.append({"check": f"gray:{v.extra.get('bus')}", "status": "ERROR",
                            "detail": "SymbiYosys or an SMT solver (yices/boolector/z3) not found"})
        return results
    have_abc = shutil.which("yosys-abc") is not None or shutil.which("yowasp-yosys-abc") is not None
    base = outdir or workdir("mg_formal_")
    os.makedirs(base, exist_ok=True)
    flat = os.path.join(base, "design_flat.v")
    netlist_to_verilog(res, flat)
    verilog = open(flat).read()
    for k, v in enumerate(mbs):
        bus = v.extra.get("bus", f"bus{k}")
        entry = {"check": f"gray:{bus}", "bus": bus, "src": v.extra.get("src_bases"), "depth": depth}
        if any(s.startswith("in:") for s in v.srcs):
            entry.update(status="SKIPPED",
                         detail="source is a primary input; Gray property depends on the environment")
            results.append(entry)
            continue
        checker, has_rst = build_checker(res, v, clock_period)
        name = f"gray{k}"
        dv = os.path.join(base, f"{name}.v")
        with open(dv, "w") as fh:
            # default_nettype none: a misspelt reference in the checker is an error,
            # never a silently created floating wire
            fh.write("`default_nettype none\n" + _inject(verilog, res.top, checker)
                     + "\n`default_nettype wire\n")
        verdict, trace, bmc_status = None, None, "NOT_RUN"
        # 1) unbounded proof with ABC PDR (IC3): fast on pointer logic, also finds bugs
        if have_abc:
            pdr = _run_sby(base, name, dv, res.top, "prove", depth, solver, prove_timeout,
                           engine="abc pdr", tag="_pdr")
            if pdr["status"] == "PASS":
                verdict = "PROVEN"
            elif pdr["status"] == "FAIL":
                verdict, trace = "FAIL", pdr.get("trace")
        # 2) BMC: short readable counterexample, or bounded evidence if PDR gave up
        if verdict != "PROVEN" and (verdict is None or trace is None):
            bmc = _run_sby(base, name, dv, res.top, "bmc", depth, solver, bmc_timeout)
            bmc_status = bmc["status"]
            if bmc_status == "ERROR" and verdict is None:
                entry.update(status="ERROR", detail="sby error: " +
                             " ".join(bmc["log"].splitlines()[-5:])[:400])
                results.append(entry)
                continue
            if bmc_status == "FAIL":
                verdict, trace = "FAIL", bmc["trace"]
        # 3) k-induction as a second unbounded attempt
        if verdict is None:
            kind = _run_sby(base, name, dv, res.top, "prove", depth, solver, prove_timeout)
            if kind["status"] == "PASS":
                verdict = "PROVEN"
            elif kind["status"] == "FAIL":
                verdict, trace = "FAIL", kind.get("trace")
            elif bmc_status == "PASS":
                verdict = "BOUNDED_PASS"
            else:
                verdict = "INCONCLUSIVE"
        if verdict == "FAIL":
            entry.update(status="FAIL", trace=trace,
                         detail=f"more than one bit of {', '.join(v.extra.get('src_bases', []))} "
                                f"changes in one cycle" + ("" if has_rst else
                                                           " (no reset found: may be spurious)"))
            res.analysis.violations.append(Violation(
                rule="GRAY_VIOLATION", dst=v.dst, dst_name=v.dst_name, srcs=v.srcs,
                src_names=v.src_names, src_domain=v.src_domain, dst_domain=v.dst_domain,
                message=f"formal counterexample: bus '{bus}' is not Gray coded (trace: {trace})",
                file=v.file, line=v.line,
                extra={"bus": bus, "trace": trace, "width": v.extra.get("width", 1)}))
            # the warning is superseded by the proven error
            res.analysis.violations.remove(v)
            results.append(entry)
            continue
        if verdict == "INCONCLUSIVE":
            entry.update(status="INCONCLUSIVE",
                         detail=f"solver time limits reached (bmc {bmc_status}); no conclusion")
            results.append(entry)
            continue
        cover = _run_sby(base, name, dv, res.top, "cover", depth, solver, bmc_timeout)
        if cover["status"] != "PASS":
            entry.update(status="VACUOUS",
                         detail="the source bus was not seen to change outside reset within "
                                f"{depth} steps; the check proves nothing (sby cover {cover['status']})")
            results.append(entry)
            continue
        if verdict == "PROVEN":
            entry.update(status="PROVEN", detail="unbounded proof: at most one bit changes per cycle")
            v.waived = True
            v.waiver_reason = "formally proven Gray-coded (MetaGuard formal)"
        else:
            entry.update(status="BOUNDED_PASS",
                         detail=f"no counterexample within {depth} steps; unbounded proof inconclusive")
        res.analysis.violations.append(Violation(
            rule="GRAY_VERIFIED", dst=v.dst, dst_name=v.dst_name, srcs=v.srcs,
            src_names=v.src_names, src_domain=v.src_domain, dst_domain=v.dst_domain,
            message=f"bus '{bus}': {entry['status']} - {entry['detail']}", file=v.file,
            line=v.line, extra={"bus": bus, "status": entry["status"],
                                "width": v.extra.get("width", 1)}))
        results.append(entry)
    return results
