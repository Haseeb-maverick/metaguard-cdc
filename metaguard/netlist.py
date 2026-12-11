"""Bit-level view of a flattened Yosys JSON netlist.

Every storage bit (flip-flop bit, latch bit, memory) becomes a `Flop`; every
combinational cell becomes a set of output-bit -> input-bit dependencies.
`Netlist.sources(bit)` walks combinational logic backwards and returns the set
of storage elements / primary inputs that bit depends on.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Dict, FrozenSet, List, Optional, Tuple

Bit = object  # int net id, or a constant string "0" "1" "x" "z"

# --- storage cell families ---------------------------------------------------
FF_TYPES = {
    "$dff", "$dffe", "$adff", "$adffe", "$sdff", "$sdffe", "$sdffce",
    "$dffsr", "$dffsre", "$aldff", "$aldffe", "$ff",
}
LATCH_TYPES = {"$dlatch", "$adlatch", "$dlatchsr", "$sr"}
MEM_TYPES = {"$mem_v2", "$mem"}
TRANSPARENT = {"$buf", "$pos", "$not", "$_BUF_", "$_NOT_"}
# gates through which a synchronized qualifier can block or pass data (see gating_sources)
GATING = {"$and", "$or", "$_AND_", "$_OR_", "$_NAND_", "$_NOR_", "$_ANDNOT_", "$_ORNOT_",
          "$logic_and", "$logic_or", "$reduce_and", "$reduce_or"}
BITWISE2 = {"$and", "$or", "$xor", "$xnor", "$bweqx", "$_AND_", "$_OR_", "$_XOR_",
            "$_XNOR_", "$_NAND_", "$_NOR_", "$_ANDNOT_", "$_ORNOT_"}
OUTPUT_PORT_GUESS = {"Y", "X", "CO", "Q", "RD_DATA", "P", "G"}


def _int(v) -> int:
    if isinstance(v, int):
        return v
    s = str(v).strip()
    if s and set(s) <= {"0", "1"}:
        return int(s, 2)
    try:
        return int(s)
    except ValueError:
        return 0


def _bitvec(v, n) -> List[int]:
    """Yosys stores per-port parameter vectors LSB-last as binary strings."""
    s = str(v)
    if set(s) <= {"0", "1"}:
        bits = [int(c) for c in reversed(s)]
    else:
        val = _int(v)
        bits = [(val >> i) & 1 for i in range(max(n, 1))]
    return (bits + [0] * n)[:n]


def parse_src(src: Optional[str]) -> Tuple[Optional[str], Optional[int]]:
    if not src:
        return None, None
    first = src.split("|")[0]
    m = re.match(r"(.*):(\d+)\.\d+(?:-\d+\.\d+)?$", first)
    if not m:
        m = re.match(r"(.*):(\d+)", first)
    if not m:
        return first, None
    return m.group(1), int(m.group(2))


@dataclass
class Flop:
    """One storage bit."""
    uid: str                 # unique id: "<cell>[i]"
    cell: str
    ctype: str
    index: int
    name: str                # human name of the Q bit, e.g. "u_fifo.wptr_gray[2]"
    q: Bit
    d: List[Bit]             # data-like inputs (D, or memory write data/addr/en)
    clk: Optional[Bit]
    clk_pol: int = 1
    en: Optional[Bit] = None
    srst: Optional[Bit] = None
    srst_pol: int = 1
    arst: List[Tuple[Bit, int]] = field(default_factory=list)  # (bit, active-level)
    src_file: Optional[str] = None
    src_line: Optional[int] = None
    kind: str = "ff"         # ff | latch | mem | memrd
    reset_value: Optional[str] = None

    @property
    def base(self) -> str:
        return re.sub(r"\[\d+\]$", "", self.name)


@dataclass
class PortBit:
    name: str
    index: int
    width: int

    @property
    def label(self) -> str:
        return self.name if self.width == 1 else f"{self.name}[{self.index}]"


class Netlist:
    def __init__(self, module: dict, top: str = "top"):
        self.top = top
        self.module = module
        self.flops: Dict[str, Flop] = {}
        self.q_of: Dict[Bit, Flop] = {}           # Q bit -> flop
        self.in_ports: Dict[Bit, PortBit] = {}    # bit -> primary input
        self.out_ports: Dict[str, List[Bit]] = {}
        self.port_bits: Dict[str, List[Bit]] = {}
        self.comb_deps: Dict[Bit, List[Bit]] = {}  # comb output bit -> input bits
        self.sel_deps: Dict[Bit, List[Bit]] = {}   # mux output bit -> its select bits
        self.comb_cell: Dict[Bit, Tuple[str, str]] = {}  # bit -> (cell name, type)
        self.loads: Dict[Bit, List[Tuple[str, str]]] = {}  # bit -> [(cell/flop uid, pin)]
        self.names: Dict[Bit, str] = {}
        self.warnings: List[str] = []
        self.cells = module.get("cells", {})
        self._build()
        self._src_cache: Dict[Bit, FrozenSet[str]] = {}

    # ------------------------------------------------------------------ build
    def _build(self):
        m = self.module
        # names: prefer public (non-hidden) and shortest
        cand: Dict[Bit, tuple] = {}
        for nname, info in m.get("netnames", {}).items():
            hidden = int(info.get("hide_name", 0))
            bits = info["bits"]
            # bits[i] is RTL index offset+i, or offset+width-1-i for an ascending [lo:hi] range
            # (Yosys "offset"/"upto"); using i itself named and proved the wrong bits of [3:1]
            off, upto = int(info.get("offset", 0)), int(info.get("upto", 0))
            for i, b in enumerate(bits):
                if isinstance(b, str):
                    continue
                idx = off + (len(bits) - 1 - i if upto else i)
                label = nname if len(bits) == 1 else f"{nname}[{idx}]"
                label = label.lstrip("\\")
                # prefer real RTL names over tool-generated ones ("_15_", "$auto$...")
                auto = 1 if (re.fullmatch(r"_\d+_(\[\d+\])?", label) or label.startswith("$")) else 0
                # then prefer internal register names over top-level port aliases
                is_port = 1 if nname in m.get("ports", {}) else 0
                key = (hidden, auto, is_port, len(label), label)
                if b not in cand or key < cand[b]:
                    cand[b] = key
        self.names = {b: k[-1] for b, k in cand.items()}
        # names that exist in the user's RTL (usable in hierarchical references)
        self.public = {b: k[-1] for b, k in cand.items() if k[0] == 0 and k[1] == 0}

        for pname, p in m.get("ports", {}).items():
            bits = p["bits"]
            self.port_bits[pname] = bits
            if p["direction"] in ("input", "inout"):
                for i, b in enumerate(bits):
                    if not isinstance(b, str):
                        self.in_ports[b] = PortBit(pname, i, len(bits))
            if p["direction"] in ("output", "inout"):
                self.out_ports[pname] = bits

        for cname, c in self.cells.items():
            t = c["type"]
            conn = c["connections"]
            params = c.get("parameters", {})
            src_file, src_line = parse_src(c.get("attributes", {}).get("src"))
            if t in FF_TYPES or t in LATCH_TYPES:
                self._add_ff(cname, t, conn, params, src_file, src_line)
            elif t in MEM_TYPES:
                self._add_mem(cname, t, conn, params, src_file, src_line)
            else:
                self._add_comb(cname, t, c, params)
        for f in self.flops.values():
            pins = [("D", b) for b in f.d] + [("CLK", f.clk), ("EN", f.en), ("SRST", f.srst)]
            pins += [("ARST", b) for b, _ in f.arst]
            for pin, b in pins:
                if b is not None and not isinstance(b, str):
                    self.loads.setdefault(b, []).append((f.uid, pin))

    def _name(self, b, fallback):
        return self.names.get(b, fallback)

    def _add_ff(self, cname, t, conn, params, sf, sl):
        Q = conn.get("Q", [])
        D = conn.get("D", [])
        clkpin = "EN" if t in LATCH_TYPES and t != "$sr" else "CLK"
        clk = conn.get(clkpin, [None])[0] if t != "$sr" and t != "$ff" else None
        pol_key = "EN_POLARITY" if clkpin == "EN" else "CLK_POLARITY"
        pol = _int(params.get(pol_key, 1))
        en = conn.get("EN", [None])[0] if t in ("$dffe", "$adffe", "$sdffe", "$sdffce",
                                                   "$dffsre", "$aldffe") else None
        srst = conn.get("SRST", [None])[0] if t in ("$sdff", "$sdffe", "$sdffce") else None
        kind = "latch" if t in LATCH_TYPES else "ff"
        rst_val = None
        if "ARST_VALUE" in params:
            rst_val = str(params["ARST_VALUE"])
        for i, q in enumerate(Q):
            arst = []
            if "ARST" in conn:
                arst.append((conn["ARST"][0], _int(params.get("ARST_POLARITY", 1))))
            if "SET" in conn:
                arst.append((conn["SET"][i], _int(params.get("SET_POLARITY", 1))))
            if "CLR" in conn:
                arst.append((conn["CLR"][i], _int(params.get("CLR_POLARITY", 1))))
            if "ALOAD" in conn:
                arst.append((conn["ALOAD"][0], _int(params.get("ALOAD_POLARITY", 1))))
            d = [D[i]] if i < len(D) else []
            if "AD" in conn:
                d.append(conn["AD"][i])
            uid = f"{cname}[{i}]"
            f = Flop(uid=uid, cell=cname, ctype=t, index=i,
                     name=self._name(q, uid), q=q, d=d, clk=clk, clk_pol=pol,
                     en=en, srst=srst, srst_pol=_int(params.get("SRST_POLARITY", 1)),
                     arst=arst, src_file=sf, src_line=sl, kind=kind)
            if rst_val is not None and set(rst_val) <= {"0", "1"}:
                rv = rst_val[::-1]
                f.reset_value = rv[i] if i < len(rv) else None
            if t == "$ff":
                self.warnings.append(f"$ff cell {cname} has no clock (formal-only); skipped domain")
            self.flops[uid] = f
            if not isinstance(q, str):
                self.q_of[q] = f

    def _add_mem(self, cname, t, conn, params, sf, sl):
        width = _int(params.get("WIDTH", 1))
        memid = str(params.get("MEMID", cname)).lstrip("\\")
        nwr = _int(params.get("WR_PORTS", 0))
        nrd = _int(params.get("RD_PORTS", 0))
        wr_clk = conn.get("WR_CLK", [])
        wr_en_clk = _bitvec(params.get("WR_CLK_ENABLE", 0), nwr)
        wr_pol = _bitvec(params.get("WR_CLK_POLARITY", 1), nwr)
        wclk = None
        wpol = 1
        for p in range(nwr):
            if wr_en_clk[p] and p < len(wr_clk):
                if wclk is not None and wr_clk[p] != wclk:
                    self.warnings.append(f"memory {memid} has write ports on different clocks; "
                                         f"using the first one")
                    continue
                wclk, wpol = wr_clk[p], wr_pol[p]
        wr_inputs = [b for k in ("WR_DATA", "WR_ADDR", "WR_EN") for b in conn.get(k, [])]
        # one storage node per data bit (all write inputs feed every bit: conservative)
        store_bits = []
        for i in range(width):
            uid = f"{cname}.mem[{i}]"
            qbit = f"__mem__{cname}[{i}]"  # synthetic node id
            f = Flop(uid=uid, cell=cname, ctype=t, index=i, name=f"{memid}[*][{i}]",
                     q=qbit, d=wr_inputs, clk=wclk, clk_pol=wpol, src_file=sf,
                     src_line=sl, kind="mem")
            self.flops[uid] = f
            self.q_of[qbit] = f
            store_bits.append(qbit)
        rd_data = conn.get("RD_DATA", [])
        rd_addr = conn.get("RD_ADDR", [])
        rd_clk = conn.get("RD_CLK", [])
        rd_en = conn.get("RD_EN", [])
        rd_clk_en = _bitvec(params.get("RD_CLK_ENABLE", 0), nrd)
        rd_pol = _bitvec(params.get("RD_CLK_POLARITY", 1), nrd)
        abits = len(rd_addr) // nrd if nrd else 0
        for p in range(nrd):
            addr = rd_addr[p * abits:(p + 1) * abits]
            for i in range(width):
                ob = rd_data[p * width + i] if p * width + i < len(rd_data) else None
                if ob is None or isinstance(ob, str):
                    continue
                deps = [store_bits[i]] + addr
                if rd_clk_en[p]:
                    uid = f"{cname}.rd{p}[{i}]"
                    f = Flop(uid=uid, cell=cname, ctype=t, index=i,
                             name=self._name(ob, uid), q=ob, d=deps,
                             clk=rd_clk[p] if p < len(rd_clk) else None, clk_pol=rd_pol[p],
                             en=rd_en[p] if p < len(rd_en) and not isinstance(rd_en[p], str) else None,
                             src_file=sf, src_line=sl, kind="memrd")
                    self.flops[uid] = f
                    self.q_of[ob] = f
                else:
                    self.comb_deps[ob] = deps
                    self.comb_cell[ob] = (cname, t)
        # store bits are loads of the write inputs (handled via Flop.d) and are read by rd ports
        for qb in store_bits:
            self.loads.setdefault(qb, []).append((cname, "RD"))
        for b in rd_addr:
            if not isinstance(b, str):
                self.loads.setdefault(b, []).append((cname, "RD_ADDR"))

    def _add_comb(self, cname, t, c, params):
        conn = c["connections"]
        dirs = c.get("port_directions")
        if dirs:
            outs = [p for p, d in dirs.items() if d == "output"]
            ins = [p for p, d in dirs.items() if d != "output"]
        else:
            outs = [p for p in conn if p in OUTPUT_PORT_GUESS]
            ins = [p for p in conn if p not in OUTPUT_PORT_GUESS]
            if not t.startswith("$"):
                self.warnings.append(f"cell {cname} of unknown type {t} (black box?) treated "
                                     f"as all-inputs-to-all-outputs")
        allin = [b for p in ins for b in conn.get(p, [])]

        def ext(vec, i, signed):
            if i < len(vec):
                return [vec[i]]
            if signed and vec:
                return [vec[-1]]
            return []

        for p in ins:
            for b in conn.get(p, []):
                if not isinstance(b, str):
                    self.loads.setdefault(b, []).append((cname, p))
        A, B, S = conn.get("A", []), conn.get("B", []), conn.get("S", [])
        asg = _int(params.get("A_SIGNED", 0))
        bsg = _int(params.get("B_SIGNED", 0))
        for po in outs:
            for i, ob in enumerate(conn.get(po, [])):
                if isinstance(ob, str):
                    continue
                if t in TRANSPARENT:
                    deps = ext(A, i, asg)
                elif t in BITWISE2:
                    deps = ext(A, i, asg) + ext(B, i, bsg)
                elif t in ("$mux", "$_MUX_"):
                    deps = ext(A, i, 0) + ext(B, i, 0) + list(S)
                    self.sel_deps[ob] = list(S)
                elif t == "$bwmux":
                    deps = ext(A, i, 0) + ext(B, i, 0) + ext(S, i, 0)
                    self.sel_deps[ob] = ext(S, i, 0)
                elif t == "$pmux":
                    w = len(A)
                    deps = ext(A, i, 0) + [B[j * w + i] for j in range(len(S)) if j * w + i < len(B)] + list(S)
                    self.sel_deps[ob] = list(S)
                else:
                    deps = allin
                self.comb_deps[ob] = deps
                self.comb_cell[ob] = (cname, t)

    # -------------------------------------------------------------- queries
    def sources(self, bit) -> FrozenSet[str]:
        """Storage/input sources of `bit` through combinational logic.

        Returns ids: flop uid, or "in:<port>[i]" for primary inputs.
        Constants and undriven bits contribute nothing."""
        if isinstance(bit, str) and not bit.startswith("__mem__"):
            return frozenset()
        if bit in self._src_cache:
            return self._src_cache[bit]
        result = set()
        stack = [bit]
        seen = set()
        out = None
        while stack:
            b = stack.pop()
            if b in seen:
                continue
            seen.add(b)
            if b in self._src_cache:
                result |= self._src_cache[b]
                continue
            if b in self.q_of:
                result.add(self.q_of[b].uid)
                continue
            if b in self.in_ports:
                pb = self.in_ports[b]
                result.add(f"in:{pb.label}")
                continue
            for d in self.comb_deps.get(b, []):
                if isinstance(d, str) and not d.startswith("__mem__"):
                    continue
                stack.append(d)
        out = frozenset(result)
        self._src_cache[bit] = out
        return out

    def gating_sources(self, bit) -> FrozenSet[str]:
        """Sources that can *gate* `bit`: they reach it as a mux select or as an input of an
        AND/OR gate somewhere in its combinational cone. A synchronized qualifier must act
        like this; a signal that only reaches `bit` through XOR or arithmetic does not
        qualify the data, it is mixed into it."""
        res = set()
        stack, seen = [bit], set()
        while stack:
            b = stack.pop()
            if b in seen or (isinstance(b, str) and not b.startswith("__mem__")):
                continue
            seen.add(b)
            if b in self.q_of or b in self.in_ports:
                continue
            deps = self.comb_deps.get(b, [])
            if b in self.sel_deps:
                for x in self.sel_deps[b]:
                    res |= self.sources(x)
            elif self.comb_cell.get(b, (None, None))[1] in GATING:
                for x in deps:
                    res |= self.sources(x)
            stack.extend(deps)
        return frozenset(res)

    def direct_source(self, bit):
        """If `bit` is a storage Q bit or input reached only through buffers, return its id."""
        seen = set()
        while bit not in seen:
            seen.add(bit)
            if bit in self.q_of:
                return self.q_of[bit].uid
            if bit in self.in_ports:
                return f"in:{self.in_ports[bit].label}"
            cell = self.comb_cell.get(bit)
            if cell and cell[1] in ("$buf", "$pos", "$_BUF_"):
                deps = self.comb_deps.get(bit, [])
                if len(deps) == 1:
                    bit = deps[0]
                    continue
            return None
        return None

    def fanout(self, bit) -> List[Tuple[str, str]]:
        """Direct loads of a bit, looking through buffers."""
        res = []
        stack = [bit]
        seen = set()
        while stack:
            b = stack.pop()
            if b in seen:
                continue
            seen.add(b)
            for (who, pin) in self.loads.get(b, []):
                cell = self.cells.get(who)
                if cell is not None and cell["type"] in ("$buf", "$pos", "$_BUF_"):
                    for ob in cell["connections"].get("Y", []):
                        stack.append(ob)
                    continue
                res.append((who, pin))
            for pname, bits in self.out_ports.items():
                if b in bits:
                    res.append((f"out:{pname}", "PORT"))
        return res

    def label(self, sid: str) -> str:
        if sid.startswith("in:"):
            return sid[3:]
        f = self.flops.get(sid)
        return f.name if f else sid
