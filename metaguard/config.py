"""MetaGuard design configuration (YAML).

Example:

    clocks:
      wclk: {group: W}        # clocks with the same group are synchronous
      rclk: {group: R}
      clk_div: {group: W}     # internal clock nets may be named too
    resets:
      wrst_n: {synchronized: false}   # default: external resets are asynchronous
    inputs:
      ext_irq: async          # 'async' or the name of a clock / group it is synchronous to
    derived_clocks_synchronous: true
    waivers:
      - {rule: MULTIBIT_SYNC, dst: "u_sync.*", reason: "one-hot status bits"}
"""
from __future__ import annotations

import fnmatch
from dataclasses import dataclass, field
from typing import Dict, List, Optional

import yaml


@dataclass
class Waiver:
    rule: str
    dst: str = "*"
    src: str = "*"
    reason: str = ""

    def matches(self, rule: str, dst: str, srcs: List[str]) -> bool:
        if not fnmatch.fnmatchcase(rule, self.rule):
            return False
        if not fnmatch.fnmatchcase(dst, self.dst):
            return False
        if self.src == "*":
            return True
        # every source must match: waiving cfg_reg must not also hide fast_reg in cfg_reg & fast_reg
        return bool(srcs) and all(fnmatch.fnmatchcase(s, self.src) for s in srcs)


@dataclass
class Config:
    clocks: Dict[str, dict] = field(default_factory=dict)
    resets: Dict[str, dict] = field(default_factory=dict)
    inputs: Dict[str, str] = field(default_factory=dict)
    derived_clocks_synchronous: bool = True
    min_sync_stages: int = 2
    waivers: List[Waiver] = field(default_factory=list)

    @classmethod
    def load(cls, path: Optional[str]) -> "Config":
        if not path:
            return cls()
        with open(path, encoding="utf-8") as fh:
            raw = yaml.safe_load(fh) or {}
        return cls.from_dict(raw)

    @classmethod
    def from_dict(cls, raw: dict) -> "Config":
        known = {"clocks", "resets", "inputs", "derived_clocks_synchronous",
                 "min_sync_stages", "waivers"}
        unknown = set(raw) - known
        if unknown:
            raise ValueError(f"unknown config keys: {sorted(unknown)}")
        clocks = {}
        for k, v in (raw.get("clocks") or {}).items():
            clocks[k] = v if isinstance(v, dict) else {"group": str(v)}
        resets = {}
        for k, v in (raw.get("resets") or {}).items():
            resets[k] = v if isinstance(v, dict) else {}
        inputs = {k: str(v) for k, v in (raw.get("inputs") or {}).items()}
        waivers = [Waiver(**w) for w in (raw.get("waivers") or [])]
        msync = int(raw.get("min_sync_stages", 2))
        if msync < 2:
            raise ValueError("min_sync_stages must be >= 2")
        return cls(clocks=clocks, resets=resets, inputs=inputs,
                   derived_clocks_synchronous=bool(raw.get("derived_clocks_synchronous", True)),
                   min_sync_stages=msync, waivers=waivers)

    def clock_group(self, clock_name: str) -> Optional[str]:
        info = self.clocks.get(clock_name)
        if info is None:
            return None
        return str(info.get("group", clock_name))

    def reset_synchronized(self, reset_name: str) -> bool:
        return bool(self.resets.get(reset_name, {}).get("synchronized", False))

    def waiver_for(self, rule: str, dst: str, srcs: List[str]) -> Optional[Waiver]:
        for w in self.waivers:
            if w.matches(rule, dst, srcs):
                return w
        return None
