"""Run cdc-auto-tool on one Verilog file and write its findings as JSON.

Executed by scripts/compare_cdc_auto_tool.py with the Python of a separate virtual environment
in which cdc-auto-tool is installed (isolated mode, -I). Not imported by MetaGuard.

    <venv python> -I cdc_auto_tool_runner.py <design.v> <out.json>

Output: {"violations": [...], "edge_cases": [...], "top": name}
  violations : CDCParser.violations (what `cdc-auto-tool --check` gates on), each with the
               destination registers that read the signal inside a destination-clock block.
  edge_cases : EdgeCaseDetector issues, each with the registers they concern.
Register mapping (the tool itself reports a source signal and two clock names):
  - a register assigned in a destination-clock block whose right-hand side names the signal;
  - if the signal only appears in a condition of that block, every register the block assigns
    (like Quartus D101 naming all destination nodes);
  - an edge case on an `always` line -> every register that block assigns; on a line `x <= ...`
    or `assign x = ...` -> x; otherwise no register (the comparison counts it as a false alarm).
"""
import json
import re
import sys
from pathlib import Path

from cdc_auto_tool.cdc_parser import CDCParser, ProjectScanner
from cdc_auto_tool.edge_case_detector import EdgeCaseDetector

NBA = re.compile(r"(\\\S+|[\w.]+)\s*(?:\[[^\]]*\]\s*)*<=\s*([^;]*);", re.S)
ALWAYS = re.compile(r"\balways(?:_ff)?\s*@")


def _clean(name: str) -> str:
    return name.lstrip("\\").strip()


def _block_end(text: str, start: int) -> int:
    i = text.find(")", start)  # end of the sensitivity list
    i = i + 1 if i != -1 else start
    while i < len(text) and text[i] in " \t\r\n":
        i += 1
    if text.startswith("begin", i):
        depth, i = 1, i + 5
        while i < len(text) and depth:
            if re.match(r"\bbegin\b", text[i:i + 6]):
                depth, i = depth + 1, i + 5
            elif re.match(r"\bend\b", text[i:i + 4]) and not text.startswith("endcase", i):
                depth, i = depth - 1, i + 3
            else:
                i += 1
        return i
    j = text.find(";", i)
    return j + 1 if j != -1 else len(text)


def _regs_reading(block: str, sig: str) -> list:
    word = re.compile(r"(?<![\w.$\\])" + re.escape(sig) + r"(?![\w])")
    hits = [_clean(m.group(1)) for m in NBA.finditer(block) if word.search(m.group(2))]
    if hits:
        return hits
    if word.search(block):
        return [_clean(m.group(1)) for m in NBA.finditer(block)]
    return []


def main() -> int:
    src, out = Path(sys.argv[1]), Path(sys.argv[2])
    mods = ProjectScanner(src.parent).scan()
    p = CDCParser(str(src), mods)
    p.analyze(verbose=False)
    viols = []
    for c in p.violations:
        dsts = set()
        for s, e, clk in p._block_spans:
            if clk == c.dst_clock:
                dsts |= set(_regs_reading("\n".join(p.lines[s:e]), c.signal.name))
        viols.append({"signal": c.signal.name, "src_clock": c.src_clock,
                      "dst_clock": c.dst_clock, "confidence": c.confidence,
                      "dst_regs": sorted(dsts)})

    text = src.read_text(errors="replace")
    lines = text.split("\n")
    starts = [0]
    for ln in lines:
        starts.append(starts[-1] + len(ln) + 1)
    edges = []
    for issue in EdgeCaseDetector(text, [c.to_dict() for c in p.crossings]).detect_all():
        n = issue.line_num - 1
        line = lines[n] if 0 <= n < len(lines) else ""
        regs = []
        m = ALWAYS.search(line)
        if m:
            pos = starts[n] + m.start()
            regs = [_clean(x.group(1)) for x in NBA.finditer(text[pos:_block_end(text, pos)])]
        else:
            m = re.search(r"(\\\S+|[\w.]+)\s*(?:\[[^\]]*\]\s*)*<=", line) or \
                re.search(r"\bassign\s+(\\\S+|[\w.]+)", line)
            if m:
                regs = [_clean(m.group(1))]
        edges.append({"type": issue.case_type.value, "severity": issue.severity,
                      "line": issue.line_num, "dst_regs": sorted(set(regs))})
    out.write_text(json.dumps({"top": p._top_name, "violations": viols, "edge_cases": edges},
                              indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
