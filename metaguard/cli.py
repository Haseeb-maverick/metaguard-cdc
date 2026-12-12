"""Command-line interface:  metaguard <command> ...   (run `metaguard -h`)."""
from __future__ import annotations

import argparse
import json
import os
import sys
from collections import defaultdict

from . import __version__
from .api import analyze, regroup
from .config import Config
from .sdc import load_clocks


def _common(p):
    p.add_argument("files", nargs="+", help="Verilog/SystemVerilog source files")
    p.add_argument("-t", "--top", required=True, help="top module")
    p.add_argument("-c", "--config", help="MetaGuard YAML config (clocks, resets, inputs, waivers)")
    p.add_argument("--sdc", help="read clocks from an SDC file (create_clock, set_clock_groups "
                                 "-asynchronous) instead of the config's clocks section")
    p.add_argument("-D", dest="defines", action="append", default=[], help="preprocessor define")
    p.add_argument("-I", dest="incdirs", action="append", default=[], help="include directory")
    p.add_argument("-P", dest="params", action="append", default=[], metavar="NAME=VALUE",
                   help="override a top-level parameter")
    p.add_argument("--frontend", choices=["verilog", "slang"], default="verilog",
                   help="Yosys frontend ('slang' needs the yosys-slang plugin)")
    p.add_argument("-o", "--out", default="metaguard_out", help="output directory")


def _params(args) -> dict:
    out = {}
    for p in args.params:
        if "=" not in p:
            raise ValueError(f"-P expects NAME=VALUE, got {p!r}")
        k, v = p.split("=", 1)
        out[k.strip()] = v.strip()
    return out


def _load(args):
    cfg = Config.load(args.config)
    if args.sdc:
        if cfg.clocks:
            raise ValueError("clocks are given both in the config and with --sdc; use one")
        cfg.clocks = load_clocks(args.sdc)
    return analyze(args.files, args.top, cfg, defines=args.defines, incdirs=args.incdirs,
                   frontend=args.frontend, params=_params(args))


def cmd_analyze(args) -> int:
    from .explain import offline_explain, llm_explain, make_llm, validate_edits
    from .report import write_html, write_json, text_summary
    os.makedirs(args.out, exist_ok=True)
    res = _load(args)
    if args.formal:
        from .formal import check_multibit
        res.formal = check_multibit(res, depth=args.formal_depth,
                                    outdir=os.path.join(args.out, "formal"))
        regroup(res)
    call = None
    if args.llm:
        call = make_llm(args.llm, args.llm_model, args.llm_url)
    n_llm = 0
    for g in res.groups:
        if g.severity == "INFO" or g.waived:
            continue
        if call and n_llm < args.llm_max_groups:
            g.explanation = llm_explain(g, call)
            n_llm += 1
            if args.validate_fixes and g.explanation.get("edits"):
                def run(files, _a=args):
                    return analyze(files, _a.top, res.config, defines=_a.defines,
                                   incdirs=_a.incdirs, frontend=_a.frontend,
                                   params=_params(_a)).groups
                g.explanation["validation"] = validate_edits(args.files, args.top, res.config, g,
                                                             g.explanation["edits"], run)
        else:
            g.explanation = offline_explain(g)
    if args.sva:
        from .sva import generate
        path = os.path.join(args.out, f"{args.top}_cdc_checks.sv")
        n = generate(res, path)
        print(f"wrote {n} simulation assertion(s) to {path}")
    write_json(res, os.path.join(args.out, "report.json"))
    write_html(res, os.path.join(args.out, "report.html"), expand_first=args.expand)
    print(text_summary(res, show_info=args.show_info))
    print(f"reports: {os.path.join(args.out, 'report.html')}  {os.path.join(args.out, 'report.json')}")
    s = res.summary
    if args.fail_on == "error" and s["errors"]:
        return 1
    if args.fail_on == "warning" and (s["errors"] or s["warnings"]):
        return 1
    return 0


def cmd_inject(args) -> int:
    from .metainject import inject
    os.makedirs(args.out, exist_ok=True)
    res = _load(args)
    info = inject(res, os.path.join(args.out, f"{args.top}_meta.v"))
    print(f"inserted {len(info['injectors'])} metastability injector(s)")
    for i in info["injectors"]:
        print(f"  #{i['id']}: {i['src']} -> {i['stage1']} ({i['dst_domain']})")
    print(f"netlist: {info['netlist']}\nlibrary: {info['library']}")
    print("simulate: <your tb files> + both files above; plusargs +mg_seed=<n> or +mg_meta_off")
    return 0


def cmd_sim(args) -> int:
    from .metainject import inject
    from .sim import campaign
    os.makedirs(args.out, exist_ok=True)
    res = _load(args)
    info = inject(res, os.path.join(args.out, f"{args.top}_meta.v"))
    r = campaign(args.tb, info["netlist"], info["library"], tb_top=args.tb_top, seeds=args.seeds,
                 sim=args.sim, pass_regex=args.pass_regex, outdir=os.path.join(args.out, "sim"),
                 timeout=args.timeout)
    with open(os.path.join(args.out, "sim_results.json"), "w") as fh:
        json.dump(r, fh, indent=2)
    print(f"{len(info['injectors'])} injector(s); baseline {r['baseline']}; {r['conclusion']}")
    return 0 if r["baseline"] == "PASS" and not r["failing_seeds"] else 1


def cmd_init(args) -> int:
    res = _load(args)
    an, nl = res.analysis, res.netlist
    clocks = sorted({r[5:] for d in an.domains.values() for r in d.roots if r.startswith("port:")})
    resets = set()
    for f in nl.flops.values():
        for bit, _ in f.arst:
            roots, _, _ = an._trace(bit)
            resets |= {r[5:] for r in roots if r.startswith("port:")}
    feeds = defaultdict(set)
    for f in nl.flops.values():
        g = an.dom_group(f.uid)
        if g is None:
            continue
        data, ctrl = an._flop_sources(f)
        for s in data | ctrl:
            if s.startswith("in:"):
                feeds[s[3:].split("[")[0]].add(an.flop_domain[f.uid].name)
    lines = [f"# MetaGuard config for '{args.top}' (generated by `metaguard init`; review it!)",
             "clocks:   # clocks sharing a group are synchronous to each other"]
    lines += [f"  {c}: {{group: {c.upper()}}}" for c in clocks] or ["  {}"]
    lines.append("resets:   # set synchronized: true if the reset is synchronized outside this block")
    lines += [f"  {r}: {{synchronized: false}}" for r in sorted(resets)] or ["  {}"]
    # an input captured straight into a flop that feeds exactly one same-domain flop, D to Q,
    # is a 2-flop synchronizer: the designer treats that input as asynchronous
    sync_like = {}
    for f in nl.flops.values():
        if len(f.d) != 1 or an.dom_group(f.uid) is None:
            continue
        src = nl.direct_source(f.d[0])
        if not (src and src.startswith("in:")):
            continue
        loads = nl.fanout(f.q)
        if len(loads) != 1 or loads[0][1] != "D" or loads[0][0] not in nl.flops:
            continue
        nxt = nl.flops[loads[0][0]]
        if (an.dom_group(nxt.uid) == an.dom_group(f.uid) and len(nxt.d) == 1
                and nl.direct_source(nxt.d[0]) == f.uid):
            sync_like.setdefault(src[3:].split("[")[0], f.name)
    lines.append("inputs:   # the clock each input is synchronous to, or 'async'")
    for port, doms in sorted(feeds.items()):
        if port in clocks or port in resets:
            continue
        if port in sync_like:
            lines.append(f"  {port}: async   # feeds 2-flop chain starting at '{sync_like[port]}'; "
                         f"confirm it is asynchronous")
        elif len(doms) == 1:
            lines.append(f"  {port}: {sorted(doms)[0]}")
        else:
            lines.append(f"  {port}: async   # TODO: feeds {sorted(doms)}")
    lines += ["waivers: []", ""]
    text = "\n".join(lines)
    if args.write:
        with open(args.write, "w") as fh:
            fh.write(text)
        print(f"wrote {args.write}")
    else:
        print(text)
    return 0


def cmd_bench(args) -> int:
    from .bench import generate_bench, evaluate
    if args.bench_cmd == "generate":
        n = generate_bench(args.dir, seed=args.seed, src=args.src)
        print(f"CDC-Bench: {n} cases written to {args.dir}")
        return 0
    out = evaluate(args.dir, formal=args.formal, waivers=args.with_waivers)
    with open(os.path.join(args.dir, "results.json"), "w") as fh:
        json.dump(out, fh, indent=2)
    from .bench import format_table
    print(format_table(out))
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="metaguard", description="Open-source AI-assisted CDC/RDC verification")
    ap.add_argument("--version", action="version", version=f"MetaGuard {__version__}")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("analyze", help="structural CDC/RDC analysis + report")
    _common(p)
    p.add_argument("--formal", action="store_true", help="prove/refute Gray coding of multi-bit syncs")
    p.add_argument("--formal-depth", type=int, default=30)
    p.add_argument("--sva", action="store_true", help="write simulation SVA bind file")
    p.add_argument("--llm", choices=["anthropic", "openai"], help="LLM explanations (default: offline)")
    p.add_argument("--llm-model")
    p.add_argument("--llm-url", help="base URL (OpenAI-compatible server, e.g. http://localhost:11434/v1)")
    p.add_argument("--llm-max-groups", type=int, default=10)
    p.add_argument("--validate-fixes", action="store_true",
                   help="apply LLM edits to copies and re-run analysis to accept/reject them")
    p.add_argument("--fail-on", choices=["error", "warning", "never"], default="error")
    p.add_argument("--show-info", action="store_true", help="also list recognised safe structures")
    p.add_argument("--expand", action="store_true",
                   help="open the first error finding in the HTML report")
    p.set_defaults(fn=cmd_analyze)

    p = sub.add_parser("inject", help="write a metastability-injected netlist for simulation")
    _common(p)
    p.set_defaults(fn=cmd_inject)

    p = sub.add_parser("sim", help="inject + run your testbench over many random seeds")
    _common(p)
    p.add_argument("--tb", action="append", required=True, help="testbench file (repeatable)")
    p.add_argument("--tb-top", default="tb")
    p.add_argument("--seeds", type=int, default=20)
    p.add_argument("--sim", choices=["iverilog", "verilator", "questa"], default="iverilog")
    p.add_argument("--pass-regex", default=r"TEST PASSED")
    p.add_argument("--timeout", type=int, default=600)
    p.set_defaults(fn=cmd_sim)

    p = sub.add_parser("init", help="print a starter config with detected clocks/resets/inputs")
    _common(p)
    p.add_argument("--write", help="write to this file instead of stdout")
    p.set_defaults(fn=cmd_init)

    p = sub.add_parser("bench", help="CDC-Bench: generate the benchmark or evaluate on it")
    p.add_argument("bench_cmd", choices=["generate", "evaluate"])
    p.add_argument("--dir", default="cdc_bench")
    p.add_argument("--seed", type=int, default=1)
    p.add_argument("--formal", action="store_true")
    p.add_argument("--with-waivers", action="store_true",
                   help="evaluate: apply each case's documented waivers (default: ignore them)")
    p.add_argument("--src", help="folder of hand-written cases (default: the repo's examples/)")
    p.set_defaults(fn=cmd_bench)

    args = ap.parse_args(argv)
    try:
        return args.fn(args)
    except Exception as exc:  # user-facing tool errors: one clear line, exit 2
        if os.environ.get("METAGUARD_DEBUG"):
            raise
        print(f"metaguard: error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
