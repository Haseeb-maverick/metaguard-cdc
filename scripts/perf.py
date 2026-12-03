#!/usr/bin/env python3
"""Measure MetaGuard's analysis speed on one CDC-Bench design (flop bits per CPU second).

    python scripts/perf.py [example folder] [PARAM=VALUE ...]

Yosys runs once and is not timed. Reports the mean of 20 runs."""
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from metaguard.analysis import Analysis  # noqa: E402
from metaguard.bench import load_case  # noqa: E402
from metaguard.config import Config  # noqa: E402
from metaguard.netlist import Netlist  # noqa: E402
from metaguard.yosys import elaborate  # noqa: E402


def main() -> None:
    name = sys.argv[1] if len(sys.argv) > 1 else "forencich_eth_mac_1g"
    d = ROOT / "examples" / name
    case = load_case(str(d))
    params = dict(case.get("params") or {}, **dict(a.split("=", 1) for a in sys.argv[2:]))
    mod = elaborate([str(d / f) for f in case["files"]], case["top"], params=params,
                    frontend=case.get("frontend", "verilog"))
    cfg = Config.load(str(d / case["config"]))
    runs = 20
    t0 = time.process_time()
    for _ in range(runs):
        nl = Netlist(mod, case["top"])
    t1 = time.process_time()
    for _ in range(runs):
        an = Analysis(Netlist(mod, case["top"]), cfg).run()
    t2 = time.process_time()
    build = (t1 - t0) / runs
    total = (t2 - t1) / runs
    n = len(nl.flops)
    print(f"{name} {params}: {n} flop bits, {len(nl.cells)} cells, {len(an.violations)} findings")
    print(f"netlist {build:.3f} s + analysis {total - build:.3f} s = {total:.3f} s CPU "
          f"-> {n / total:.0f} flops/s")


if __name__ == "__main__":
    main()
