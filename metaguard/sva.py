"""Generate simulation SVA checkers for the crossings MetaGuard found.

Output: one SystemVerilog file with a checker module and a `bind` statement into
the top module, usable in Questa/VCS/Xcelium and Verilator (--assert --timing not needed).

Checks generated
  * CDC_STABLE  (every 2-flop synchronizer): once the source changes, it stays
    stable for at least one more destination clock edge -> catches pulses that are
    too short for a fast-to-slow crossing.
  * CDC_GRAY    (every multi-bit synchronizer): at most one source bit changes per
    source clock.
  * CDC_HOLD    (every MUX_SYNC capture with an enable pin): the async data is stable
    when it is captured.
"""
from __future__ import annotations

import re
from typing import List, Optional, Tuple


def _ref(label: str) -> str:
    """Hierarchical reference relative to the top (flattened name 'u_a.u_b.sig[3]')."""
    m = re.fullmatch(r"(.*)\[(\d+)\]", label)
    base, idx = (m.group(1), m.group(2)) if m else (label, None)
    parts = []
    for p in base.split("."):
        parts.append(p if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_$]*", p) else "\\" + p + " ")
    s = ".".join(parts)
    return f"{s}[{idx}]" if idx is not None else s


def _pub_flop(res, uid: str) -> Optional[str]:
    """RTL-visible name of a flop / input source, or None if only a tool-generated name exists."""
    nl = res.netlist
    if uid.startswith("in:"):
        return uid[3:]
    f = nl.flops.get(uid)
    if f is None or isinstance(f.q, str):
        return None
    return nl.public.get(f.q)


def _clock_of(res, uid: str) -> Optional[Tuple[str, int]]:
    nl, an = res.netlist, res.analysis
    f = nl.flops.get(uid)
    dom = an.flop_domain.get(uid)
    if not f or not dom or len(dom.roots) != 1:
        return None
    root = dom.roots[0]
    name = root.split(":", 1)[1]
    if root.startswith("flop:"):
        name = _pub_flop(res, name)
        if name is None:
            return None
    return name, f.clk_pol


def _reset_of(res, uid: str) -> Optional[Tuple[str, int]]:
    f = res.netlist.flops.get(uid)
    if f and f.arst and not isinstance(f.arst[0][0], str):
        name = res.netlist.public.get(f.arst[0][0])
        if name:
            return name, f.arst[0][1]
    return None


def bind_module_name(top: str) -> str:
    """Name of the wrapper module that holds the bind statement for Questa."""
    return "mg_cdc_bind_" + re.sub(r"\W+", "_", top)


def generate(res, path: str) -> int:
    """Write the bind file; returns number of assertions."""
    nl, an = res.netlist, res.analysis
    ports: List[Tuple[str, str, int]] = []   # (port name, expression, width)
    props: List[str] = []
    seen = {}

    def port(expr: str, width: int = 1) -> str:
        if expr in seen:
            return seen[expr]
        name = f"p{len(ports)}"
        seen[expr] = name
        ports.append((name, expr, width))
        return name

    def edge(clk: Tuple[str, int]) -> str:
        return f"{'posedge' if clk[1] else 'negedge'} {port(_ref(clk[0]))}"

    def disable(rst: Optional[Tuple[str, int]]) -> str:
        if not rst:
            return ""
        p = port(_ref(rst[0]))
        return f"disable iff ({p} == 1'b{rst[1]}) "

    skipped: List[str] = []
    mb_chains = set()
    for key, cids in an.multibit_groups.items():
        mb_chains |= set(cids)
    n = 0
    for c in an.chains:
        if not c.ok or c.cid in mb_chains:
            continue
        dst_clk = _clock_of(res, c.stages[0])
        if not dst_clk:
            continue
        src_name = _pub_flop(res, c.src)
        if src_name is None:
            skipped.append(f"synchronizer {nl.flops[c.stages[0]].name}: source has no RTL name")
            continue
        src = port(_ref(src_name))
        rst = _reset_of(res, c.stages[0])
        label = re.sub(r"\W+", "_", nl.label(c.src))
        props.append(f"  CDC_STABLE_{n}_{label}: assert property (@({edge(dst_clk)}) {disable(rst)}"
                     f"$changed({src}) |=> $stable({src}))\n"
                     f"    else $error(\"MetaGuard CDC_STABLE: '{nl.label(c.src)}' changed on two "
                     f"consecutive destination clock edges (pulse too short for synchronizer "
                     f"'{nl.flops[c.stages[0]].name}')\");")
        n += 1
    for key, cids in an.multibit_groups.items():
        chains = [an.chains[i] for i in cids]
        if any(ch.src.startswith("in:") for ch in chains):
            continue
        src_clk = _clock_of(res, chains[0].src)
        if not src_clk:
            continue
        names = [_pub_flop(res, ch.src) for ch in chains]
        if None in names:
            skipped.append(f"bus {key[0]}: source bits have no RTL name")
            continue
        bits = [port(_ref(nm)) for nm in names]
        vec = "{" + ", ".join(reversed(bits)) + "}"
        rst = _reset_of(res, chains[0].src)
        label = re.sub(r"\W+", "_", key[0])
        props.append(f"  CDC_GRAY_{n}_{label}: assert property (@({edge(src_clk)}) {disable(rst)}"
                     f"$onehot0({vec} ^ $past({vec})))\n"
                     f"    else $error(\"MetaGuard CDC_GRAY: more than one bit of the bus "
                     f"synchronized into '{key[0]}' changed in one source cycle\");")
        n += 1
    for v in an.violations:
        if v.rule != "MUX_SYNC":
            continue
        f = nl.flops.get(v.dst)
        if not f or f.en is None or isinstance(f.en, str):
            continue
        en = nl.public.get(f.en)
        clk = _clock_of(res, f.uid)
        dnames = [_pub_flop(res, s) for s in v.srcs]
        if not en or not clk or None in dnames:
            msg = f"hold check for '{f.base}': capture enable is a logic expression, not a named signal"
            if msg not in skipped:
                skipped.append(msg)
            continue
        data = [port(_ref(nm)) for nm in dnames]
        enp = port(_ref(en))
        rst = _reset_of(res, f.uid)
        label = re.sub(r"\W+", "_", f.name)
        props.append(f"  CDC_HOLD_{n}_{label}: assert property (@({edge(clk)}) {disable(rst)}"
                     f"{enp} |-> $stable({{{', '.join(data)}}}))\n"
                     f"    else $error(\"MetaGuard CDC_HOLD: async data captured by '{f.name}' "
                     f"changed in the capture cycle\");")
        n += 1
    safe_top = re.sub(r"\W+", "_", res.top)
    mod = "mg_cdc_checks_" + safe_top
    wrap = bind_module_name(res.top)
    decl = ",\n".join(f"  input wire [{w - 1}:0] {p}" if w > 1 else f"  input wire {p}"
                      for p, _, w in ports)
    conn = ",\n".join(f"  .{p}({e})" for p, e, _ in ports)
    header = (f"// Generated by MetaGuard: simulation CDC checkers for '{res.top}'.\n"
              f"// Compile this file after the RTL. {n} assertion(s).\n"
              f"//   Verilator / VCS / Xcelium: the bind below is at compilation-unit scope;\n"
              f"//     compile this file together with the RTL and testbench.\n"
              f"//   Questa: a compilation-unit bind is NOT elaborated in Questa's default\n"
              f"//     separate-compilation mode (vlog-2650), so under `QUESTA (or\n"
              f"//     +define+MG_BIND_MODULE) the bind is wrapped in module '{wrap}'.\n"
              f"//     Give it to vsim as an extra top:  vsim <tb_top> {wrap}\n"
              + "".join(f"// not generated: {x}\n" for x in skipped))
    bind = f"bind {res.top} {mod} u_metaguard_cdc_checks (\n{conn}\n);\n"
    text = (header + f"module {mod} (\n{decl}\n);\n" + "\n".join(props) + "\nendmodule\n\n"
            "`ifdef QUESTA\n  `define MG_BIND_MODULE\n`endif\n"
            "`ifdef MG_BIND_MODULE\n"
            f"module {wrap};\n{bind}endmodule\n"
            "`else\n"
            f"{bind}"
            "`endif\n")
    if not ports:
        text = header + f"// no checkable crossings in '{res.top}'.\n"
    with open(path, "w") as fh:
        fh.write(text)
    return n
