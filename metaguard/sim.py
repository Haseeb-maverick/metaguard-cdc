"""Run a user testbench against the metastability-injected netlist over many seeds."""
from __future__ import annotations

import os
import re
import shutil
import subprocess
from typing import List, Optional


def _build(sim: str, files: List[str], tb_top: str, outdir: str) -> str:
    if sim == "iverilog":
        exe = os.path.join(outdir, "sim.vvp")
        cmd = ["iverilog", "-g2012", "-s", tb_top, "-o", exe] + files
    elif sim == "verilator":
        exe = os.path.join(outdir, "obj", "V" + tb_top)
        cmd = ["verilator", "--binary", "--timing", "-Wno-fatal", "-Wno-lint", "-Wno-style",
               "--top-module", tb_top, "-Mdir", os.path.join(outdir, "obj"), "-j", "0"] + files
    elif sim == "questa":
        # Questa needs a library; the executable "handle" is the work dir + top name(s)
        for tool in ("vlib", "vlog", "vsim"):
            if not shutil.which(tool):
                raise RuntimeError(f"{tool} not found in PATH (Questa)")
        lib = os.path.join(outdir, "mg_work")
        shutil.rmtree(lib, ignore_errors=True)
        p = subprocess.run(["vlib", "mg_work"], capture_output=True, text=True, cwd=outdir)
        if p.returncode != 0:
            raise RuntimeError(f"vlib failed:\n{(p.stdout + p.stderr)[-3000:]}")
        # relative library name: vopt mis-parses "-lib C:/..." (drive colon) on Windows
        cmd = ["vlog", "-sv", "-quiet", "-work", "mg_work"] + files
        exe = outdir + "|" + tb_top
    else:
        raise ValueError("simulator must be 'iverilog', 'verilator' or 'questa'")
    if not shutil.which(cmd[0]):
        raise RuntimeError(f"{cmd[0]} not found in PATH")
    p = subprocess.run(cmd, capture_output=True, text=True, cwd=outdir)
    if p.returncode != 0:
        raise RuntimeError(f"{sim} build failed:\n{(p.stdout + p.stderr)[-3000:]}")
    return exe


def _run(sim: str, exe: str, plusargs: List[str], timeout: int) -> str:
    if sim == "questa":
        cwd, top = exe.split("|", 1)
        cmd = (["vsim", "-c", "-quiet", "-onfinish", "exit", "-lib", "mg_work"] + top.split()
               + plusargs + ["-do", "run -all; quit -f"])
    else:
        cwd = None
        cmd = (["vvp", "-n", exe] if sim == "iverilog" else [exe]) + plusargs
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, cwd=cwd)
        return p.stdout + p.stderr + f"\n__exit={p.returncode}"
    except subprocess.TimeoutExpired:
        return "__timeout"


def campaign(tb_files: List[str], netlist: str, lib: str, tb_top: str = "tb",
             seeds: int = 20, sim: str = "iverilog", pass_regex: str = r"TEST PASSED",
             fail_regex: str = r"TEST FAILED|\bERROR\b|Assertion failed|\$error|%Error|\*\* (?:Error|Fatal)",
             outdir: Optional[str] = None, timeout: int = 600) -> dict:
    """Baseline run (+mg_meta_off) and `seeds` injected runs. A run passes if the pass
    regex matches, the fail regex does not, and the simulator exited normally."""
    outdir = outdir or os.path.join(os.path.dirname(os.path.abspath(netlist)), "sim")
    os.makedirs(outdir, exist_ok=True)
    files = [os.path.abspath(f) for f in tb_files] + [os.path.abspath(netlist), os.path.abspath(lib)]
    exe = _build(sim, files, tb_top, outdir)
    pr, fr = re.compile(pass_regex), re.compile(fail_regex)

    def verdict(out: str) -> str:
        if out == "__timeout":
            return "TIMEOUT"
        ok_exit = "__exit=0" in out
        if fr.search(out) or not pr.search(out) or not ok_exit:
            return "FAIL"
        return "PASS"

    runs = []
    base_out = _run(sim, exe, ["+mg_meta_off"], timeout)
    runs.append({"seed": None, "verdict": verdict(base_out), "log_tail": base_out[-600:]})
    for s in range(1, seeds + 1):
        out = _run(sim, exe, [f"+mg_seed={s}"], timeout)
        runs.append({"seed": s, "verdict": verdict(out), "log_tail": out[-600:]})
    inj = [r for r in runs if r["seed"] is not None]
    fails = [r["seed"] for r in inj if r["verdict"] != "PASS"]
    baseline = runs[0]["verdict"]
    if baseline != "PASS":
        conclusion = "BASELINE_FAILS: the testbench fails even without injection; fix that first"
    elif fails:
        conclusion = (f"METASTABILITY_SENSITIVE: {len(fails)}/{len(inj)} injected seeds fail "
                      f"(first failing seed {fails[0]}); baseline passes")
    else:
        conclusion = f"ROBUST: all {len(inj)} injected seeds pass"
    return {"simulator": sim, "baseline": baseline, "seeds": len(inj), "failing_seeds": fails,
            "conclusion": conclusion, "runs": runs}
