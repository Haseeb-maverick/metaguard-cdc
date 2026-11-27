"""High-level entry points used by the CLI and by tests."""
from __future__ import annotations

from dataclasses import dataclass
from typing import List, Optional

from .analysis import Analysis
from .config import Config
from .netlist import Netlist
from .triage import Group, cluster_families, group_violations, summarize
from .yosys import elaborate


@dataclass
class Result:
    files: List[str]
    top: str
    config: Config
    netlist: Netlist
    analysis: Analysis
    groups: List[Group]
    summary: dict
    formal: Optional[list] = None


def analyze(files: List[str], top: str, config: Optional[Config] = None,
            defines=(), incdirs=(), frontend: str = "verilog",
            params: Optional[dict] = None) -> Result:
    cfg = config or Config()
    module = elaborate(files, top, defines=defines, incdirs=incdirs, frontend=frontend,
                       params=params)
    nl = Netlist(module, top)
    an = Analysis(nl, cfg).run()
    groups = group_violations(an)
    cluster_families(groups)
    return Result(files=list(files), top=top, config=cfg, netlist=nl, analysis=an,
                  groups=groups, summary=summarize(an, groups))


def regroup(res: Result) -> None:
    """Recompute groups/summary after violations changed (e.g. formal results)."""
    res.groups = group_violations(res.analysis)
    cluster_families(res.groups)
    res.summary = summarize(res.analysis, res.groups)
