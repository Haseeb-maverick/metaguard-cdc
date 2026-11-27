"""Metastability-injection netlist generator.

Zero-delay RTL simulation never shows metastability: a synchronizer always
resolves to the new value. In silicon the first stage may resolve to the *old*
value, i.e. the crossing is delayed by one extra destination cycle, randomly and
independently per synchronizer. Bugs such as reconvergence of separately
synchronized signals only show up under that randomness.

`inject()` takes the analysed netlist, inserts an `mg_meta_inj` cell in front of
the first flop of every recognised synchronizer, and writes a flattened Verilog
netlist with the same top module name and ports, so the user's testbench can be
re-used unchanged. Run it with several `+mg_seed=<n>` values; `+mg_meta_off`
disables injection (baseline).
"""
from __future__ import annotations

import copy
import json
import os
from typing import List

from .yosys import run_yosys_script

LIB = r"""// MetaGuard metastability injector (simulation only)
// y = d, or (randomly) the value d had at the previous active clock edge.
module mg_meta_inj #(parameter POL = 1, parameter ID = 0) (input wire clk, input wire d, output wire y);
  reg prev = 1'b0;
  reg pick = 1'b0;
  integer seed;
  reg enabled;
  initial begin
    if (!$value$plusargs("mg_seed=%d", seed)) seed = 1;
    seed = seed * 65599 + ID * 7919 + 17;
    enabled = !$test$plusargs("mg_meta_off");
  end
  wire eclk = POL ? clk : ~clk;
  always @(posedge eclk) begin
    prev <= d;
    pick <= enabled && ($random(seed) & 1);
  end
  // only a *changing* input can be metastable; then the old value may win
  assign y = (pick && (d !== prev)) ? prev : d;
endmodule
"""


STUB = """(* blackbox *)
module mg_meta_inj #(parameter POL = 1, parameter ID = 0) (input wire clk, input wire d, output wire y);
endmodule
"""


def write_lib(path: str) -> str:
    with open(path, "w") as fh:
        fh.write(LIB)
    return path


def inject(res, out_v: str, lib_path: str = None) -> dict:
    """Write the instrumented netlist. Returns a summary dict."""
    nl, an = res.netlist, res.analysis
    module = copy.deepcopy(nl.module)
    cells = module["cells"]
    nets = module.setdefault("netnames", {})
    next_bit = 2 + max([b for c in cells.values() for bits in c["connections"].values()
                        for b in bits if isinstance(b, int)] +
                       [b for n in nets.values() for b in n["bits"] if isinstance(b, int)] + [1])
    injected = []
    for c in an.chains:
        if not c.ok:
            continue
        f = nl.flops[c.stages[0]]
        cell = cells[f.cell]
        dbits = cell["connections"]["D"]
        d = dbits[f.index]
        y = next_bit
        next_bit += 1
        iid = len(injected)
        cells[f"mg_meta_inj_{iid}"] = {
            "hide_name": 0, "type": "mg_meta_inj",
            "parameters": {"POL": format(int(f.clk_pol), "032b"), "ID": format(iid, "032b")},
            "attributes": {}, "port_directions": {"clk": "input", "d": "input", "y": "output"},
            "connections": {"clk": [f.clk], "d": [d], "y": [y]},
        }
        dbits[f.index] = y
        nets[f"mg_meta_y_{iid}"] = {"hide_name": 0, "bits": [y], "attributes": {}}
        injected.append({"id": iid, "stage1": f.name, "src": nl.label(c.src),
                         "dst_domain": c.dst_group})
    lib_path = lib_path or os.path.join(os.path.dirname(os.path.abspath(out_v)), "mg_meta_lib.v")
    write_lib(lib_path)
    js = out_v + ".json"
    with open(js, "w") as fh:
        json.dump({"creator": "metaguard", "modules": {res.top: module}}, fh)
    stub = out_v + ".stub.v"
    with open(stub, "w") as fh:
        fh.write(STUB)
    run_yosys_script(f"read_verilog -lib {os.path.abspath(stub)}\n"
                     f"read_json {os.path.abspath(js)}\n"
                     f"write_verilog -noattr {os.path.abspath(out_v)}\n")
    os.unlink(js)
    os.unlink(stub)
    return {"netlist": out_v, "library": lib_path, "injectors": injected}
