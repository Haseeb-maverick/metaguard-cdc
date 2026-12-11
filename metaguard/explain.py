"""Explanations and fix suggestions for violation groups.

Two engines:
* `offline` (default): deterministic, rule-based text and RTL templates. Always available.
* `llm`: sends the group, the rule definition and the surrounding RTL to an LLM
  (Anthropic API or any OpenAI-compatible endpoint such as a local Ollama server)
  and asks for an explanation plus exact-text edits.

The LLM never decides whether a crossing is safe. Its edits are *candidates*:
`validate_edits()` applies them to copies of the RTL and re-runs the analyzer;
an edit is accepted only if the group disappears and no new ERROR appears.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
import urllib.request
from typing import Callable, Dict, List, Optional

from .analysis import RULE_HELP

SYNC_2FF = """// 2-flop synchronizer (keep both flops together; constrain with ASYNC_REG / set_false_path)
module sync_2ff #(parameter W = 1) (
  input  wire clk, rst_n, input wire [W-1:0] d, output reg [W-1:0] q);
  (* ASYNC_REG = "TRUE" *) reg [W-1:0] meta;
  always @(posedge clk or negedge rst_n)
    if (!rst_n) begin meta <= {W{1'b0}}; q <= {W{1'b0}}; end
    else        begin meta <= d;          q <= meta;        end
endmodule"""

RESET_SYNC = """// reset synchronizer: asynchronous assert, synchronous deassert
module reset_sync (input wire clk, input wire arst_n, output wire rst_n);
  (* ASYNC_REG = "TRUE" *) reg r1, r2;
  always @(posedge clk or negedge arst_n)
    if (!arst_n) begin r1 <= 1'b0; r2 <= 1'b0; end
    else         begin r1 <= 1'b1; r2 <= r1;   end
  assign rst_n = r2;
endmodule"""

FIXES = {
    "NO_SYNC": ("Single-bit control: pass it through a 2-flop synchronizer in the destination "
                "domain. Multi-bit data: do not synchronize bit-by-bit; use a req/ack handshake "
                "(hold data stable, capture on synchronized req), an async FIFO, or Gray-code it "
                "if it is a counter.", SYNC_2FF),
    "COMB_BEFORE_SYNC": ("Register the combined signal in the SOURCE domain first, then synchronize "
                         "the registered (glitch-free) value.",
                         "// source domain\nalways @(posedge clk_src) flag_q <= a & b;\n"
                         "// destination domain\nsync_2ff u_sync (.clk(clk_dst), .rst_n(rst_dst_n), "
                         ".d(flag_q), .q(flag_s));"),
    "SYNC_FANOUT": ("Use only the LAST synchronizer stage in logic. If you need an edge, add a third "
                    "flop and compare stage 2 with stage 3.",
                    "s1 <= async_in; s2 <= s1; s3 <= s2;\nassign rise = s2 & ~s3;  // never use s1"),
    "SYNC_STAGES": ("Add synchronizer stages up to the configured minimum (MTBF requirement).", SYNC_2FF),
    "FIFO_UNSYNC": ("Read the memory only through an async FIFO with Gray-coded pointers "
                    "synchronized in both directions (Cummings SNUG 2002).", ""),
    "MULTIBIT_SYNC": ("Prove that at most one bit changes per source clock (run `metaguard formal`). "
                      "If it is a binary counter, convert to Gray code before the crossing; if it is "
                      "arbitrary data, use a handshake or FIFO instead.",
                      "wire [N:0] gray = (bin >> 1) ^ bin;   // register 'gray' in the source domain,\n"
                      "                                      // then synchronize the registered gray value"),
    "RECONVERGENCE": ("Synchronize the related signals as ONE encoded value (Gray / one-hot with a "
                      "single changing bit), or synchronize one qualifier and sample the others as "
                      "held data under it. Run metastability-injection simulation to see if the "
                      "skew matters.", ""),
    "SYNC_DIVERGENCE": ("Synchronize the source once and fan out the synchronized value.", ""),
    "ASYNC_RESET_UNSYNC": ("Insert a reset synchronizer per clock domain (asynchronous assert, "
                           "synchronous deassert). If the reset is already synchronized outside this "
                           "block, mark it `synchronized: true` in the config.", RESET_SYNC),
    "RESET_DOMAIN_MISMATCH": ("Use the reset synchronizer that belongs to the flops' own clock domain.",
                              RESET_SYNC),
    "RESET_COMB": ("Combine resets before a reset synchronizer, never after it, so the reset pin "
                   "is driven directly by a flop.", RESET_SYNC),
    "RDC_CROSSING": ("Either reset the destination with the same reset, isolate (gate) the data "
                     "while the source reset is asserted, or prove the destination is don't-care "
                     "during that reset and waive.", ""),
    "CLOCK_MUX": ("Use a glitch-free clock multiplexer and treat the output as its own domain; "
                  "declare its relationship in the config.", ""),
    "GRAY_VIOLATION": ("The bus is not Gray coded. Convert to Gray before the crossing or use a "
                       "handshake/FIFO.", ""),
}


def offline_explain(group) -> dict:
    fix, code = FIXES.get(group.rule, ("Review this structure.", ""))
    exp = RULE_HELP.get(group.rule, "")
    risk = {
        "ERROR": "Likely functional failure in silicon/FPGA; intermittent and temperature/voltage dependent.",
        "WARNING": "Unsafe unless a protocol guarantees it; must be proved, fixed or waived with a reason.",
        "INFO": "Recognised safe structure.",
    }[group.severity]
    waiver = (f"- {{rule: {group.rule}, dst: \"{group.dst_base}*\", reason: \"<why this is safe>\"}}"
              if group.severity != "ERROR" else "")
    return {"engine": "offline", "explanation": exp, "risk": risk, "fix": fix,
            "code": code, "waiver_template": waiver, "edits": []}


# ----------------------------------------------------------------------------- LLM
def rtl_context(path: Optional[str], line: Optional[int], radius: int = 12) -> str:
    if not path or not line or not os.path.exists(path):
        return ""
    with open(path, errors="replace") as fh:
        lines = fh.readlines()
    lo, hi = max(0, line - 1 - radius), min(len(lines), line + radius)
    return "".join(f"{i + 1:5d}| {lines[i]}" for i in range(lo, hi))


PROMPT = """You are a senior ASIC CDC (clock-domain-crossing) verification engineer.
A structural CDC tool reported the violation group below. The structural facts are
correct; do not argue with them. Explain the problem for a junior engineer and propose
the smallest correct RTL fix.

Rule {rule} ({severity}): {rule_help}
Group: {title}
Source domain: {src_domain}   Destination domain: {dst_domain}   Bits: {bits}
Tool message: {message}

RTL around {file}:{line}:
{context}

Answer with ONE JSON object and nothing else:
{{"explanation": "...", "risk": "...", "fix": "...",
  "edits": [{{"file": "<path exactly as given above>", "old": "<exact existing text>", "new": "<replacement>"}}],
  "waiver_ok": false, "waiver_reason": ""}}
Rules for edits: "old" must be copied exactly from the RTL shown (it must occur exactly once
in the file); keep edits minimal; you may add new modules by replacing "endmodule" of the
last module. Use an empty list if no safe automatic edit exists."""


def _post(url: str, payload: dict, headers: dict, timeout: int = 120) -> dict:
    req = urllib.request.Request(url, data=json.dumps(payload).encode(), method="POST",
                                 headers={"content-type": "application/json", **headers})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode())


def make_llm(provider: str, model: Optional[str] = None, base_url: Optional[str] = None
             ) -> Callable[[str], str]:
    """Return a function prompt -> text for the chosen provider."""
    if provider == "anthropic":
        key = os.environ.get("ANTHROPIC_API_KEY")
        if not key:
            raise RuntimeError("ANTHROPIC_API_KEY is not set")
        mdl = model or os.environ.get("METAGUARD_MODEL", "claude-sonnet-5-5")
        url = (base_url or "https://api.anthropic.com") + "/v1/messages"

        def call(prompt: str) -> str:
            r = _post(url, {"model": mdl, "max_tokens": 2000,
                            "messages": [{"role": "user", "content": prompt}]},
                      {"x-api-key": key, "anthropic-version": "2023-06-01"})
            return "".join(b.get("text", "") for b in r.get("content", []))
        return call
    if provider == "openai":  # any OpenAI-compatible server (OpenAI, Ollama, vLLM, LM Studio)
        url = (base_url or os.environ.get("METAGUARD_LLM_URL", "http://localhost:11434/v1")) \
            .rstrip("/") + "/chat/completions"
        key = os.environ.get("OPENAI_API_KEY", "none")
        mdl = model or os.environ.get("METAGUARD_MODEL", "qwen2.5-coder:7b")

        def call(prompt: str) -> str:
            r = _post(url, {"model": mdl, "temperature": 0.1,
                            "messages": [{"role": "user", "content": prompt}]},
                      {"authorization": f"Bearer {key}"})
            return r["choices"][0]["message"]["content"]
        return call
    raise ValueError(f"unknown LLM provider '{provider}' (use anthropic or openai)")


def parse_json_answer(text: str) -> dict:
    text = text.strip()
    m = re.search(r"```(?:json)?\s*(\{.*\})\s*```", text, re.S)
    if m:
        text = m.group(1)
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end < 0:
        raise ValueError("no JSON object in LLM answer")
    obj = json.loads(text[start:end + 1])
    if not isinstance(obj, dict):
        raise ValueError("LLM answer is not a JSON object")
    edits = obj.get("edits") or []
    clean = []
    for e in edits:
        if isinstance(e, dict) and {"file", "old", "new"} <= set(e) and e["old"]:
            clean.append({"file": str(e["file"]), "old": str(e["old"]), "new": str(e["new"])})
    obj["edits"] = clean
    return obj


def llm_explain(group, call: Callable[[str], str]) -> dict:
    prompt = PROMPT.format(rule=group.rule, severity=group.severity,
                           rule_help=RULE_HELP.get(group.rule, ""), title=group.title,
                           src_domain=group.src_domain, dst_domain=group.dst_domain,
                           bits=group.count, message=group.members[0].message,
                           file=group.file, line=group.line,
                           context=rtl_context(group.file, group.line) or "(not available)")
    base = offline_explain(group)
    try:
        ans = parse_json_answer(call(prompt))
    except Exception as exc:  # network, quota, malformed answer: fall back, never crash
        base["llm_error"] = str(exc)[:300]
        return base
    base.update({k: ans[k] for k in ("explanation", "risk", "fix") if isinstance(ans.get(k), str)})
    base["edits"] = ans["edits"]
    base["waiver_ok"] = bool(ans.get("waiver_ok", False))
    base["waiver_reason"] = str(ans.get("waiver_reason", ""))
    base["engine"] = "llm"
    return base


# ----------------------------------------------------------------------------- validation
def apply_edits(files: List[str], edits: List[dict], outdir: str) -> Dict[str, str]:
    """Copy `files` into outdir and apply exact-text edits. Returns {original: copy}."""
    mapping = {}
    for f in files:
        dst = os.path.join(outdir, f"{len(mapping)}_{os.path.basename(f)}")
        shutil.copy(f, dst)
        mapping[os.path.abspath(f)] = dst
    for e in edits:
        target = mapping.get(os.path.abspath(e["file"]))
        if target is None:
            raise ValueError(f"edit targets unknown file {e['file']}")
        with open(target, encoding="utf-8", errors="surrogateescape", newline="") as fh:
            text = fh.read()
        n = text.count(e["old"])
        if n != 1:
            raise ValueError(f"edit 'old' text occurs {n} times in {e['file']} (must be exactly 1)")
        with open(target, "w", encoding="utf-8", errors="surrogateescape", newline="") as fh:
            fh.write(text.replace(e["old"], e["new"]))
    return mapping


# rules about one crossing: a fix must keep that crossing (now safe), not delete it or move it
_CROSSING_RULES = {"NO_SYNC", "COMB_BEFORE_SYNC", "SYNC_FANOUT", "SYNC_STAGES", "MULTIBIT_SYNC",
                   "GRAY_VIOLATION", "FIFO_UNSYNC"}


def validate_edits(files, top, cfg, group, edits, run_analysis) -> dict:
    """Apply edits to copies and re-run the analysis. Accept only if
      - the group is gone,
      - no new WARNING or ERROR appeared (a bitwise synchronizer on a binary bus trades
        NO_SYNC for MULTIBIT_SYNC: that is not a fix), and
      - for a crossing rule, the same pair of domains still has a crossing that is now
        recognised as safe (deleting the logic or moving it to the source clock removes
        the finding without fixing anything).
    Formal checks are not re-run here; a fix that needs a proof is rejected as a new warning."""
    if not edits:
        return {"accepted": False, "reason": "no edits proposed"}
    tmp = tempfile.mkdtemp(prefix="mg_fix_")

    def reject(reason):
        shutil.rmtree(tmp, ignore_errors=True)
        return {"accepted": False, "reason": reason[:500], "patched_dir": None}
    try:
        mapping = apply_edits(files, edits, tmp)
        before = run_analysis(files)
        after = run_analysis([mapping[os.path.abspath(f)] for f in files])
    except Exception as exc:
        return reject(f"edit could not be applied/elaborated: {exc}")
    key = (group.rule, group.dst_base)
    if any((g.rule, g.dst_base) == key and not g.waived for g in after):
        return reject("group still present")
    seen = {(g.rule, g.dst_base) for g in before if g.severity != "INFO"}
    new = [g.title for g in after if g.severity != "INFO" and not g.waived
           and (g.rule, g.dst_base) not in seen]
    if new:
        return reject(f"new findings: {new[:5]}")
    if group.rule in _CROSSING_RULES and group.src_domain and group.dst_domain:
        pair = (group.src_domain, group.dst_domain)
        if not any(g.severity == "INFO" and (g.src_domain, g.dst_domain) == pair for g in after):
            return reject(f"no safe {pair[0]} -> {pair[1]} crossing left: the crossing was removed, "
                          f"not fixed")
    return {"accepted": True, "reason": "group resolved, crossing kept and safe, no new findings",
            "patched_dir": tmp}
