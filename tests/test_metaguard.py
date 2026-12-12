"""MetaGuard test-suite. Run:  pytest -q   (needs yosys; formal/sim tests skip if tools are missing)."""
import json
import os
import shutil
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from metaguard.api import analyze, regroup  # noqa: E402
from metaguard.bench import analyze_case, evaluate, generate_bench, load_case, _score  # noqa: E402
from metaguard.config import Config  # noqa: E402
from metaguard.yosys import have_slang  # noqa: E402
from metaguard.explain import (apply_edits, llm_explain, make_llm, offline_explain,  # noqa: E402
                               parse_json_answer, validate_edits)
from metaguard.report import domain_label, text_summary, write_html  # noqa: E402

EX = ROOT / "examples"
HAVE_SBY = shutil.which("sby") is not None and any(
    shutil.which(s) for s in ("yices-smt2", "boolector", "bitwuzla", "z3"))
HAVE_IVERILOG = shutil.which("iverilog") is not None
HAVE_VERILATOR = shutil.which("verilator") is not None
HAVE_QUESTA = all(shutil.which(t) for t in ("vlib", "vlog", "vsim"))


def run_case(name):
    case = load_case(str(EX / name))
    if case.get("frontend") == "slang" and not have_slang():
        pytest.skip("yosys-slang plugin not installed")
    return case, analyze_case(case)


def findings(res):
    return sorted({(g.rule, g.dst_base) for g in res.groups if g.severity != "INFO" and not g.waived})


# ------------------------------------------------------------------ ground truth per design
@pytest.mark.parametrize("name", sorted(p.name for p in EX.iterdir() if (p / "expected.yaml").exists()))
def test_examples_match_ground_truth(name):
    case, res = run_case(name)
    s = _score(findings(res), case, rule_level=True)
    assert s["fn"] == 0, f"missed {s['missed']}"
    # false positives must be exactly the documented ones ('known_false', normally empty)
    known = sorted(k["dst"] for k in case.get("known_false", []))
    assert sorted(f.split(":", 1)[1] for f in s["false"]) == known, f"false positives {s['false']}"


@pytest.mark.parametrize("name", sorted(p.name for p in EX.iterdir() if (p / "expected.yaml").exists()))
def test_reports_never_print_none(name, tmp_path):
    """A missing domain must be resolved or named ('multiple', 'in B'), never printed as None."""
    import re
    _, res = run_case(name)
    for g in res.groups:
        if g.severity != "INFO" and not g.waived:
            g.explanation = offline_explain(g)
    write_html(res, str(tmp_path / "r.html"), expand_first=True)
    page = (tmp_path / "r.html").read_text(encoding="utf-8")
    text = re.sub(r"<[^>]+>", " ", page[page.index("<body>"):])
    assert "None" not in text
    assert "None" not in text_summary(res, show_info=True)


def test_reconvergence_shows_source_domain(tmp_path):
    _, res = run_case("reconvergence")
    g = next(g for g in res.groups if g.rule == "RECONVERGENCE")
    assert g.src_domain is None                    # no single source domain in the data ...
    assert domain_label(res, g) == "A \u2192 B"     # ... so it is resolved from the members
    _, res = run_case("cdc_bugs")
    labels = {domain_label(res, g) for g in res.groups}
    assert "async:ext_async \u2192 B" in labels
    write_html(res, str(tmp_path / "r.html"), expand_first=True)
    page = (tmp_path / "r.html").read_text(encoding="utf-8")
    assert page.count("' open>") == 1
    first_err = next(g for g in res.groups if g.severity == "ERROR" and not g.waived)
    assert f"data-sev='ERROR' open><summary><span class='sev' style='background:#c62828'>ERROR</span> " \
           f"<b>#{first_err.gid}</b>" in page


def test_clean_designs_have_no_errors():
    for name in ("async_fifo", "pulse_sync", "handshake", "soc_lite"):
        _, res = run_case(name)
        assert res.summary["errors"] == 0, name


def test_safe_structures_recognised():
    _, res = run_case("async_fifo")
    rules = {g.rule for g in res.groups}
    assert "SYNC_OK" in rules and "RESET_SYNC_OK" in rules
    _, res = run_case("handshake")
    assert any(g.rule == "MUX_SYNC" and g.dst_base == "dout" and g.count == 16 for g in res.groups)
    _, res = run_case("pulse_sync")
    ok = [v for v in res.analysis.violations if v.rule == "SYNC_OK"]
    assert len(ok) == 1 and len(ok[0].extra["stages"]) == 3


def test_grouping_collapses_bus():
    _, res = run_case("cdc_bugs")
    g = [g for g in res.groups if g.rule == "NO_SYNC" and g.dst_base == "b_out0"]
    assert len(g) == 1 and g[0].count == 8
    assert res.summary["raw_violations"] > res.summary["groups"]
    fams = {g.family for g in res.groups if g.severity != "INFO"}
    assert -1 not in fams


def test_unconfigured_design_defaults():
    # no config at all: every clock is its own asynchronous domain
    res = analyze([str(EX / "cdc_bugs" / "cdc_bugs.v")], "cdc_bugs", Config())
    assert {d.group for d in res.analysis.domains.values()} == {"clk_a", "clk_b"}
    assert any(g.rule == "NO_SYNC" and g.dst_base == "b_out0" for g in res.groups)


def test_synchronous_groups_suppress_crossings():
    cfg = Config.from_dict({"clocks": {"clk_a": {"group": "S"}, "clk_b": {"group": "S"}}})
    res = analyze([str(EX / "cdc_bugs" / "cdc_bugs.v")], "cdc_bugs", cfg)
    cdc = [g for g in res.groups if g.rule in ("NO_SYNC", "COMB_BEFORE_SYNC", "MULTIBIT_SYNC")
           and g.src_domain != g.dst_domain]
    assert not [g for g in cdc if "async" not in str(g.src_domain)]


def test_waivers():
    cfg = Config.load(str(EX / "cdc_bugs" / "metaguard.yaml"))
    cfg.waivers = Config.from_dict({"waivers": [
        {"rule": "NO_SYNC", "dst": "b_out0*", "reason": "quasi-static"}]}).waivers
    res = analyze([str(EX / "cdc_bugs" / "cdc_bugs.v")], "cdc_bugs", cfg)
    g = [g for g in res.groups if g.rule == "NO_SYNC" and g.dst_base == "b_out0"]
    assert g and all(x.waived for x in g)


def test_config_validation():
    with pytest.raises(ValueError):
        Config.from_dict({"clokcs": {}})
    with pytest.raises(ValueError):
        Config.from_dict({"min_sync_stages": 1})


def test_min_sync_stages_three():
    cfg = Config.load(str(EX / "async_fifo" / "metaguard.yaml"))
    cfg.min_sync_stages = 3
    res = analyze([str(EX / "async_fifo" / "async_fifo.v")], "async_fifo", cfg)
    assert any(g.rule == "SYNC_STAGES" for g in res.groups)


# ------------------------------------------------------------------ explanations / LLM
def test_offline_explanations_for_every_rule():
    _, res = run_case("cdc_bugs")
    for g in res.groups:
        e = offline_explain(g)
        assert e["explanation"] and e["fix"]


def test_parse_json_answer_variants():
    a = parse_json_answer('```json\n{"explanation": "x", "edits": [{"file": "a.v", "old": "q", "new": "r"}, {"bad": 1}]}\n```')
    assert a["explanation"] == "x" and len(a["edits"]) == 1
    with pytest.raises(ValueError):
        parse_json_answer("no json here")


def _mock_server(answer_text):
    class H(BaseHTTPRequestHandler):
        def do_POST(self):
            n = int(self.headers["content-length"])
            body = json.loads(self.rfile.read(n))
            assert "messages" in body
            out = json.dumps({"choices": [{"message": {"content": answer_text}}]}).encode()
            self.send_response(200)
            self.send_header("content-type", "application/json")
            self.end_headers()
            self.wfile.write(out)

        def log_message(self, *a):
            pass
    srv = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def test_llm_fix_is_validated_by_reanalysis(tmp_path):
    """A (mock) LLM proposes a correct fix for COMB_BEFORE_SYNC; validation accepts it.
    A wrong fix is rejected."""
    src = tmp_path / "cdc_bugs.v"
    shutil.copy(EX / "cdc_bugs" / "cdc_bugs.v", src)
    cfg = Config.load(str(EX / "cdc_bugs" / "metaguard.yaml"))
    res = analyze([str(src)], "cdc_bugs", cfg)
    g = [g for g in res.groups if g.rule == "COMB_BEFORE_SYNC"][0]
    good = {"explanation": "AND of two async flags glitches", "risk": "r", "fix": "register first",
            "edits": [{"file": str(src),
                       "old": "c_s1 <= fl[0] & fl[1];",
                       "new": "c_s1 <= fl_and;"},
                      {"file": str(src),
                       "old": "  // 2) BUG:COMB_BEFORE_SYNC",
                       "new": "  reg fl_and;\n  always @(posedge clk_a or negedge rst_n)\n"
                              "    if (!rst_n) fl_and <= 0; else fl_and <= fl[0] & fl[1];\n"
                              "  // 2) fixed"}]}
    srv = _mock_server(json.dumps(good))
    call = make_llm("openai", "mock", f"http://127.0.0.1:{srv.server_port}/v1")
    ex = llm_explain(g, call)
    assert ex["engine"] == "llm" and len(ex["edits"]) == 2

    def run(files):
        return analyze(files, "cdc_bugs", cfg).groups
    v = validate_edits([str(src)], "cdc_bugs", cfg, g, ex["edits"], run)
    assert v["accepted"], v
    bad = [{"file": str(src), "old": "c_s1 <= fl[0] & fl[1];", "new": "c_s1 <= fl[0] | fl[1];"}]
    v2 = validate_edits([str(src)], "cdc_bugs", cfg, g, bad, run)
    assert not v2["accepted"]
    srv.shutdown()


def test_llm_failure_falls_back_to_offline():
    _, res = run_case("cdc_bugs")
    g = res.groups[0]

    def broken(prompt):
        raise ConnectionError("no network")
    ex = llm_explain(g, broken)
    assert ex["engine"] == "offline" and "llm_error" in ex


def test_apply_edits_requires_unique_match(tmp_path):
    f = tmp_path / "a.v"
    f.write_text("x x")
    out = tmp_path / "o"
    out.mkdir()
    with pytest.raises(ValueError):
        apply_edits([str(f)], [{"file": str(f), "old": "x", "new": "y"}], str(out))
    with pytest.raises(ValueError):
        apply_edits([str(f)], [{"file": str(tmp_path / "other.v"), "old": "x", "new": "y"}], str(out))


# ------------------------------------------------------------------ formal
@pytest.mark.skipif(not HAVE_SBY, reason="SymbiYosys/solver not installed")
def test_formal_gray_proof_and_counterexample(tmp_path):
    from metaguard.formal import check_multibit
    _, good = run_case("async_fifo")
    r = check_multibit(good, outdir=str(tmp_path / "g"))
    assert [x["status"] for x in r] == ["PROVEN", "PROVEN"]
    regroup(good)
    assert good.summary["warnings"] == 0 and good.summary["errors"] == 0
    _, bad = run_case("async_fifo_binary")
    r = check_multibit(bad, outdir=str(tmp_path / "b"))
    assert [x["status"] for x in r] == ["FAIL", "FAIL"]
    assert all(os.path.exists(x["trace"]) for x in r)
    regroup(bad)
    assert sum(1 for g in bad.groups if g.rule == "GRAY_VIOLATION") == 2


# ------------------------------------------------------------------ SVA + metastability injection
@pytest.mark.skipif(not HAVE_VERILATOR, reason="verilator not installed")
def test_sva_bind_compiles_and_fires(tmp_path):
    from metaguard.sva import generate
    _, res = run_case("pulse_sync")
    sv = tmp_path / "chk.sv"
    assert generate(res, str(sv)) == 1
    fast = tmp_path / "tb_fast.v"
    fast.write_text((EX / "pulse_sync" / "tb_pulse_sync.v").read_text().replace(
        "repeat (20) @(posedge clk_a);", "repeat (1) @(posedge clk_a);"))
    outs = {}
    for name, tb in (("slow", EX / "pulse_sync" / "tb_pulse_sync.v"), ("fast", fast)):
        d = tmp_path / name
        subprocess.run(["verilator", "--binary", "--timing", "--assert", "-Wno-fatal", "-Wno-lint",
                        "-Wno-style", "--top-module", "tb", "-Mdir", str(d), str(tb),
                        str(EX / "pulse_sync" / "pulse_sync.v"), str(sv)],
                       check=True, capture_output=True)
        p = subprocess.run([str(d / "Vtb")], capture_output=True, text=True)
        outs[name] = p.stdout + p.stderr
    assert "TEST PASSED" in outs["slow"] and "CDC_STABLE" not in outs["slow"]
    assert "CDC_STABLE" in outs["fast"]


def _questa_run(work, tops, files):
    """vlib/vlog/vsim -c in `work`; returns the transcript."""
    work.mkdir(parents=True, exist_ok=True)
    subprocess.run(["vlib", "work"], cwd=work, check=True, capture_output=True)
    subprocess.run(["vlog", "-sv", "-quiet"] + [str(f) for f in files], cwd=work, check=True,
                   capture_output=True)
    p = subprocess.run(["vsim", "-c", "-quiet", "-onfinish", "exit"] + tops +
                       ["-do", "run -all; quit -f"], cwd=work, capture_output=True, text=True)
    return p.stdout + p.stderr


@pytest.mark.skipif(not HAVE_QUESTA, reason="Questa (vsim) not installed")
def test_sva_bind_questa(tmp_path):
    """The bind must really elaborate in Questa (a compilation-unit bind is silently
    dropped there), stay quiet on a correct run and fire on too-fast pulses / binary pointers."""
    from metaguard.sva import generate, bind_module_name
    _, res = run_case("pulse_sync")
    sv = tmp_path / "chk.sv"
    assert generate(res, str(sv)) == 1
    tops = ["tb", bind_module_name("pulse_sync")]
    rtl = EX / "pulse_sync" / "pulse_sync.v"
    slow = _questa_run(tmp_path / "slow", tops, [rtl, sv, EX / "pulse_sync" / "tb_pulse_sync.v"])
    fast = _questa_run(tmp_path / "fast", tops, [rtl, sv, EX / "pulse_sync" / "tb_pulse_sync_fast.v"])
    assert "TEST PASSED" in slow and "MetaGuard CDC_STABLE" not in slow, slow[-2000:]
    assert "MetaGuard CDC_STABLE" in fast, fast[-2000:]
    for name, fires in (("async_fifo", False), ("async_fifo_binary", True)):
        _, r = run_case(name)
        chk = tmp_path / f"{name}.sv"
        assert generate(r, str(chk)) == 2
        out = _questa_run(tmp_path / name, ["tb", bind_module_name(name)],
                          [EX / name / f"{name}.v", chk, EX / name / f"tb_{name}.v"])
        assert "TEST PASSED" in out, out[-2000:]
        assert ("MetaGuard CDC_GRAY" in out) == fires, out[-2000:]


@pytest.mark.skipif(not (HAVE_QUESTA and HAVE_IVERILOG), reason="Questa (vsim) not installed")
def test_metastability_injection_questa(tmp_path):
    from metaguard.metainject import inject
    from metaguard.sim import campaign
    for name, tb, sensitive in (("reconvergence", "tb_reconv.v", True),
                                ("pulse_sync", "tb_pulse_sync.v", False)):
        _, res = run_case(name)
        info = inject(res, str(tmp_path / f"{name}_meta.v"))
        r = campaign([str(EX / name / tb)], info["netlist"], info["library"], seeds=3,
                     sim="questa", outdir=str(tmp_path / f"sim_{name}"))
        assert r["baseline"] == "PASS", r["runs"][0]["log_tail"]
        assert bool(r["failing_seeds"]) == sensitive, r["conclusion"]


@pytest.mark.skipif(not HAVE_IVERILOG, reason="iverilog not installed")
def test_metastability_injection_finds_reconvergence(tmp_path):
    from metaguard.metainject import inject
    from metaguard.sim import campaign
    _, res = run_case("reconvergence")
    info = inject(res, str(tmp_path / "reconv_meta.v"))
    assert len(info["injectors"]) == 2
    r = campaign([str(EX / "reconvergence" / "tb_reconv.v")], info["netlist"], info["library"],
                 seeds=4, outdir=str(tmp_path / "sim"))
    assert r["baseline"] == "PASS" and len(r["failing_seeds"]) >= 1


@pytest.mark.skipif(not HAVE_IVERILOG, reason="iverilog not installed")
@pytest.mark.parametrize("name,tb", [("async_fifo", "tb_async_fifo.v"), ("pulse_sync", "tb_pulse_sync.v")])
def test_metastability_injection_no_false_alarm(tmp_path, name, tb):
    from metaguard.metainject import inject
    from metaguard.sim import campaign
    _, res = run_case(name)
    info = inject(res, str(tmp_path / "meta.v"))
    r = campaign([str(EX / name / tb)], info["netlist"], info["library"], seeds=4,
                 outdir=str(tmp_path / "sim"))
    assert r["baseline"] == "PASS" and r["failing_seeds"] == [], r["conclusion"]


# ------------------------------------------------------------------ bench + CLI
def test_bench_generate_and_evaluate(tmp_path):
    n = generate_bench(str(tmp_path / "b"), seed=3)
    assert n > 20
    for d in (tmp_path / "b").iterdir():
        if d.name.startswith("mut_"):
            case = yaml.safe_load((d / "expected.yaml").read_text())
            assert case["operator"] and (d / "design.v").exists()
    out = evaluate(str(tmp_path / "b"), formal=False)
    t = out["totals"]
    assert t["errors"] == 0
    cases = [load_case(str(d)) for d in (tmp_path / "b").iterdir()]
    assert t["rule"]["recall"] == 1.0
    assert t["rule"]["fp"] == sum(len(c.get("known_false", [])) for c in cases)
    assert t["naive"]["precision"] < t["rule"]["precision"]


def test_cli_analyze_and_init(tmp_path):
    env = dict(os.environ, PYTHONPATH=str(ROOT))
    out = tmp_path / "o"
    p = subprocess.run([sys.executable, "-m", "metaguard.cli", "analyze",
                        str(EX / "cdc_bugs" / "cdc_bugs.v"), "-t", "cdc_bugs", "-c",
                        str(EX / "cdc_bugs" / "metaguard.yaml"), "-o", str(out), "--sva"],
                       capture_output=True, text=True, env=env)
    assert p.returncode == 1, p.stderr   # design has errors -> CI-friendly non-zero exit
    rep = json.loads((out / "report.json").read_text())
    assert rep["summary"]["errors"] >= 4
    html = (out / "report.html").read_text()
    assert "<svg" in html and "COMB_BEFORE_SYNC" in html
    assert (out / "cdc_bugs_cdc_checks.sv").exists()
    p = subprocess.run([sys.executable, "-m", "metaguard.cli", "analyze",
                        str(EX / "pulse_sync" / "pulse_sync.v"), "-t", "pulse_sync", "-c",
                        str(EX / "pulse_sync" / "metaguard.yaml"), "-o", str(out)],
                       capture_output=True, text=True, env=env)
    assert p.returncode == 0, p.stdout + p.stderr
    p = subprocess.run([sys.executable, "-m", "metaguard.cli", "init",
                        str(EX / "soc_lite" / "soc_lite.v"), "-t", "soc_lite"],
                       capture_output=True, text=True, env=env)
    assert p.returncode == 0
    cfg = yaml.safe_load(p.stdout)
    assert set(cfg["clocks"]) == {"cfg_clk", "core_clk", "io_clk"} and "por_n" in cfg["resets"]
    # an input that feeds a 2-flop chain is proposed as async (matches the hand-written config)
    assert cfg["inputs"]["io_irq_n"] == "async"
    p = subprocess.run([sys.executable, "-m", "metaguard.cli", "analyze", "nope.v", "-t", "x"],
                       capture_output=True, text=True, env=env)
    assert p.returncode == 2 and "error" in p.stderr


def test_paths_with_spaces(tmp_path):
    """RTL, include dirs and output paths may contain spaces (Windows user folders)."""
    from metaguard.metainject import inject
    src = ROOT / "tests" / "data" / "dir with space"
    out = tmp_path / "out dir"
    out.mkdir()
    res = analyze([str(src / "pulse_sync.v")], "pulse_sync",
                  Config.load(str(EX / "pulse_sync" / "metaguard.yaml")), incdirs=[str(src)])
    assert any(v.rule == "SYNC_OK" for v in res.analysis.violations)
    info = inject(res, str(out / "meta.v"))
    assert os.path.exists(info["netlist"]) and len(info["injectors"]) == 1


def test_init_does_not_take_a_shift_register_for_a_synchronizer():
    """SPI data shifted into a receive register is synchronous to the SPI clock."""
    p = subprocess.run([sys.executable, "-m", "metaguard.cli", "init",
                        str(EX / "nandland_spi_slave" / "SPI_Slave.v"), "-t", "SPI_Slave"],
                       capture_output=True, text=True, env=dict(os.environ, PYTHONPATH=str(ROOT)))
    assert p.returncode == 0, p.stderr
    assert yaml.safe_load(p.stdout)["inputs"]["i_SPI_MOSI"] == "i_SPI_Clk"


@pytest.mark.skipif(not have_slang(), reason="yosys-slang plugin not installed")
def test_slang_frontend_matches_default(tmp_path):
    """Multi-file design + parameter override through slang gives the same findings."""
    d = EX / "dpretet_async_fifo"
    files = sorted(str(f) for f in d.glob("*.v"))
    cfg = Config.load(str(d / "metaguard.yaml"))
    a = analyze(files, "async_fifo", cfg, params={"ASIZE": 3})
    b = analyze(files, "async_fifo", cfg, params={"ASIZE": 3}, frontend="slang")
    assert findings(a) == findings(b)
    assert len(a.analysis.chains) == len(b.analysis.chains) == 8


def test_clock_mux_with_an_input_used_only_by_the_mux(tmp_path):
    """Found on verilog-ethernet: mii_tx_clk reaches flops only through the tx_clk mux."""
    v = tmp_path / "m.v"
    v.write_text("""module m(input clk_a, clk_b, sel, d, output reg qa, qm);
  wire clk_m = sel ? clk_b : clk_a;
  always @(posedge clk_a) qa <= d;
  always @(posedge clk_m) qm <= qa;
endmodule
""")
    res = analyze([str(v)], "m", Config())
    assert any(g.rule == "CLOCK_MUX" for g in res.groups)
    assert any(g.rule == "NO_SYNC" and g.dst_base == "qm" for g in res.groups)


@pytest.mark.parametrize("name,top,params", [
    ("forencich_axis_async_fifo", "axis_async_fifo", {"DEPTH": 64, "FRAME_FIFO": 1}),
    ("soc_lite", "soc_lite", None), ("cdc_bugs", "cdc_bugs", None)])
def test_findings_do_not_depend_on_cell_order(name, top, params):
    from metaguard.analysis import Analysis
    from metaguard.netlist import Netlist
    from metaguard.yosys import elaborate
    case = load_case(str(EX / name))
    cfg = Config.load(str(EX / name / case["config"]))
    mod = elaborate([str(EX / name / f) for f in case["files"]], top, params=params)

    def run(m):
        an = Analysis(Netlist(m, top), cfg).run()
        return {(v.rule, v.dst_name) for v in an.violations}
    rev = dict(mod, cells=dict(reversed(list(mod["cells"].items()))))
    assert run(mod) == run(rev)


SEQ_RECONV = """module m(input clk_a, clk_b, a_in, b_in, go, output reg hit, output reg busy);
  reg a, b; always @(posedge clk_a) begin a <= a_in; b <= b_in; end
  reg a1, a2, b1, b2;
  always @(posedge clk_b) begin a1 <= a; a2 <= a1; b1 <= b; b2 <= b1; end
  // registered edge detectors: each depends on one synchronizer only
  reg a3, b3, ea, eb;
  always @(posedge clk_b) begin a3 <= a2; b3 <= b2; ea <= a2 & ~a3; eb <= b2 & ~b3; end
  %s
endmodule
"""


@pytest.mark.parametrize("body,expect", [
    # recombined one flop after the synchronizers (through the edge detectors)
    ("always @(posedge clk_b) hit <= ea & eb;", True),
    # recombined two flops after
    ("reg ea2, eb2; always @(posedge clk_b) begin ea2 <= ~ea; eb2 <= ~eb; hit <= ea2 & eb2; end", True),
    # three flops after: beyond the documented depth
    ("reg ea2, eb2, ea3, eb3; always @(posedge clk_b) begin ea2 <= ~ea; eb2 <= ~eb; "
     "ea3 <= ~ea2; eb3 <= ~eb2; hit <= ea3 & eb3; end", False),
    # both edges of the SAME synchronized signal: safe
    ("always @(posedge clk_b) hit <= ea & a3;", False),
    # a local state machine started by one signal is not a copy of it
    ("always @(posedge clk_b) begin busy <= (busy | ea) & ~go; hit <= busy & eb; end", False),
])
def test_sequential_reconvergence(tmp_path, body, expect):
    v = tmp_path / "m.v"
    v.write_text(SEQ_RECONV % body)
    cfg = Config.from_dict({"inputs": {"a_in": "clk_a", "b_in": "clk_a", "go": "clk_b"}})
    res = analyze([str(v)], "m", cfg)
    got = [g for g in res.groups if g.rule == "RECONVERGENCE" and g.dst_base == "hit"]
    assert bool(got) == expect


def _sdc(tmp_path, text):
    from metaguard.sdc import load_clocks
    f = tmp_path / "c.sdc"
    f.write_text(text)
    return {k: v["group"] for k, v in load_clocks(str(f)).items()}


def test_sdc_clock_groups(tmp_path):
    got = _sdc(tmp_path, """# comment; create_clock -name nope [get_ports nope]
create_clock -name sys -period 10.0 [get_ports {clk}]
create_clock -period 5 -name fast [get_ports clk2x]   ;# trailing comment
create_clock -period 8 [get_ports eth_clk]
create_clock -name virt -period 7
set_false_path -from [get_ports rst]
set_clock_groups -asynchronous \\
    -group [get_clocks {sys fast}] -group {eth_clk virt}
""")
    assert got == {"clk": "sys", "clk2x": "sys", "eth_clk": "eth_clk"}


def test_sdc_defaults_and_errors(tmp_path):
    two = "create_clock -period 1 [get_ports a]\ncreate_clock -period 2 [get_ports b]\n"
    assert len(set(_sdc(tmp_path, two).values())) == 1        # SDC default: synchronous
    three = two + "create_clock -period 3 [get_ports c]\n"
    one = _sdc(tmp_path, three + "set_clock_groups -asynchronous -group a\n")
    assert one["a"] != one["b"] == one["c"]                   # a against everything else
    # c is synchronous to both a and b in SDC, which no grouping can express: checked as async
    got = _sdc(tmp_path, three + "set_clock_groups -asynchronous -group a -group b\n")
    assert len(set(got.values())) == 3
    for bad in ("create_clock -period 1 [get_ports $p]", "create_clock -period 1 [get_ports clk*]", ""):
        with pytest.raises(ValueError):
            _sdc(tmp_path, bad)


def test_cli_sdc_matches_yaml_clocks(tmp_path):
    raw = yaml.safe_load((EX / "soc_lite" / "metaguard.yaml").read_text())
    clocks = raw.pop("clocks")
    (tmp_path / "c.yaml").write_text(yaml.safe_dump(raw))
    (tmp_path / "c.sdc").write_text("".join(
        f"create_clock -name {c} -period {i + 5} [get_ports {{{c}}}]\n" for i, c in enumerate(clocks))
        + "set_clock_groups -asynchronous " + " ".join(f"-group [get_clocks {c}]" for c in clocks))
    rep = []
    for extra in (["-c", str(EX / "soc_lite" / "metaguard.yaml")],
                  ["-c", str(tmp_path / "c.yaml"), "--sdc", str(tmp_path / "c.sdc")]):
        subprocess.run([sys.executable, "-m", "metaguard.cli", "analyze", "-t", "soc_lite", "-o",
                        str(tmp_path / "o"), str(EX / "soc_lite" / "soc_lite.v")] + extra,
                       check=True, capture_output=True, env=dict(os.environ, PYTHONPATH=str(ROOT)))
        groups = json.loads((tmp_path / "o" / "report.json").read_text())["groups"]
        rep.append(sorted((g["rule"], g["dst"]) for g in groups))
    assert rep[0] == rep[1] and rep[0]


@pytest.mark.parametrize("groups", [
    "set_clock_groups -async -group a -group b",                     # abbreviated option
    "set_clock_groups -asynchronous -group {\n a\n} -group {\n b\n}",  # newlines inside braces
])
def test_sdc_async_groups_are_not_silently_dropped(tmp_path, groups):
    from metaguard.sdc import load_clocks
    f = tmp_path / "c.sdc"
    f.write_text("create_clock -name a -period 10 [get_ports clk_a]\n"
                 "create_clock -name b -period 7 [get_ports clk_b]\n" + groups + "\n")
    clocks = load_clocks(str(f))
    assert clocks["clk_a"]["group"] != clocks["clk_b"]["group"]


# Found on verilog-ethernet: two event toggles that only share a register name.
EVENT_TOGGLES = """module m(input clk_a, clk_b, input ea, eb, sel, d, output pa, pb, output reg hit,
         output [1:0] vec);
  reg ra, rb; always @(posedge clk_a) begin ra <= ea; rb <= eb; end
  reg [1:0] t = 0, s1 = 0, s2 = 0, s3 = 0;
  always @(posedge clk_a) %s
  always @(posedge clk_b) begin s1 <= t; s2 <= s1; s3 <= s2; end
  %s
endmodule
"""
TOGGLE = "t <= t ^ {rb, ra};"
PULSES = "assign pa = s2[0] ^ s3[0]; assign pb = s2[1] ^ s3[1];"


@pytest.mark.parametrize("source,use,reported", [
    (TOGGLE, PULSES, False),                                             # independent events
    (TOGGLE, PULSES + " always @(posedge clk_b) hit <= pa & pb;", True),   # used together
    # used together several flops later
    (TOGGLE, PULSES + " reg x1, x2, x3, y1, y2, y3; always @(posedge clk_b) begin x1 <= pa; x2 <= x1;"
     " x3 <= x2; y1 <= pb; y2 <= y1; y3 <= y2; hit <= x3 & y3; end", True),
    (TOGGLE, PULSES + " assign vec = s2;", True),                         # leave as one output bus
    (TOGGLE, PULSES + " reg [3:0] mem [0:3]; always @(posedge clk_b) mem[s2] <= d;"
     " always @(posedge clk_b) hit <= mem[0][0];", True),                 # address a memory together
    # enter one black box (without 'keep', Yosys deletes a box that drives nothing)
    (TOGGLE, PULSES + " (* keep *) sink u(.a(s2[0]), .b(s2[1]));", True),
    ("t <= sel ? 2'b01 : 2'b10;", PULSES, True),                         # one-hot: changes together
    ("t <= {rb, ra};", PULSES, True),                                    # plain copy of other registers
    ("t <= t + 1;", PULSES, True),                                       # binary counter
    ("begin if (ra) t <= t ^ {d, sel}; end", PULSES, True),              # shared enable
])
def test_multibit_sync_ignores_only_independent_bits(tmp_path, source, use, reported):
    v = tmp_path / "m.v"
    v.write_text(EVENT_TOGGLES % (source, use)
                 + "(* blackbox *) module sink(input a, b); endmodule\n")
    cfg = Config.from_dict({"inputs": {p: "clk_a" for p in ("ea", "eb", "sel", "d")}})
    res = analyze([str(v)], "m", cfg)
    rules = {g.rule for g in res.groups if g.dst_base == "s1"}
    assert ("MULTIBIT_SYNC" in rules) == reported
    assert ("INDEPENDENT_BITS" in rules) == (not reported)


def test_handshake_ack_with_status_is_reported(tmp_path):
    """The Ethernet MAC's FIFO uses a handshake acknowledge together with another synchronized
    signal and is safe. The same structure is a real bug here: `bad` and `ack` change together,
    and `bad` can arrive a cycle after `ack`. It must not be excused as a handshake."""
    rtl = ROOT / "tests" / "rtl"
    res = analyze([str(rtl / "ack_status.v")], "ack_status", Config())
    assert {g.dst_base for g in res.groups if g.rule == "RECONVERGENCE"} == {"n_bad", "n_ok"}
    if HAVE_IVERILOG:
        from metaguard.metainject import inject
        from metaguard.sim import campaign
        info = inject(res, str(tmp_path / "m.v"))
        r = campaign([str(rtl / "tb_ack_status.v")], info["netlist"], info["library"], seeds=5,
                     outdir=str(tmp_path / "sim"))
        assert r["baseline"] == "PASS" and r["failing_seeds"]


def test_ethernet_mac_waivers_cover_exactly_the_known_false_alarms():
    """Waivers apply in normal use, but the benchmark must ignore them."""
    case, scored = run_case("forencich_eth_mac_1g")
    d = EX / "forencich_eth_mac_1g"
    res = analyze([str(d / f) for f in case["files"]], case["top"], Config.load(str(d / case["config"])),
                  params=case["params"], frontend=case["frontend"])
    known = sorted(k["dst"] for k in case["known_false"])
    assert sorted(g.dst_base for g in res.groups if g.waived) == known
    assert not any(g.waived for g in scored.groups)


# ------------------------------------------------------------------ independent review (2026-12-11)
AB = {"clocks": {"clka": {"group": "A"}, "clkb": {"group": "B"}}}


def _rtl(tmp_path, name, text):
    v = tmp_path / f"{name}.v"
    v.write_text(text)
    return str(v)


def _errors(res):
    return {(g.rule, g.dst_base) for g in res.groups if g.severity == "ERROR" and not g.waived}


def test_bit_names_follow_rtl_indices(tmp_path):
    """Names used to be the position in Yosys's bit list: r[3:1] was called r[0..2],
    and [0:3] was reversed. Formal checkers and SVA refer to these names."""
    v = _rtl(tmp_path, "idx", """module idx(input clka, clkb, input [3:0] d, output reg qa, qb);
  reg [3:1] r;  reg [0:3] asc;
  always @(posedge clka) begin r <= d[2:0]; asc <= d; end
  always @(posedge clkb) begin qa <= r[3]; qb <= asc[0]; end
endmodule
""")
    res = analyze([v], "idx", Config.from_dict(AB))
    srcs = {g.dst_base: g.members[0].src_names for g in res.groups if g.rule == "NO_SYNC"}
    assert srcs == {"qa": ["r[3]"], "qb": ["asc[0]"]}


@pytest.mark.skipif(not HAVE_SBY, reason="SymbiYosys/solver not installed")
def test_formal_on_offset_ranges_and_relative_outdir(tmp_path, monkeypatch):
    """A binary counter in r[3:2] was PROVEN Gray (the checker read r[2:1]); a Gray counter
    in [2:1] read a non-existent bit. Also: a relative -o used to make every sby run ERROR."""
    from metaguard.formal import check_multibit
    cfg = Config.from_dict({**AB, "resets": {"rst_a": {"synchronized": True}}})
    binary = _rtl(tmp_path, "obin", """module obin(input clka, clkb, rst_a, output reg [1:0] s2);
  reg [3:1] r;
  always @(posedge clka or posedge rst_a) if (rst_a) r <= 3'd0; else r <= {r[3:2] + 2'd1, 1'b0};
  reg [1:0] s1;
  always @(posedge clkb) begin s1 <= r[3:2]; s2 <= s1; end
endmodule
""")
    gray = _rtl(tmp_path, "ogray", """module ogray(input clka, clkb, rst_a, output reg [2:1] s2);
  reg [2:1] g;
  always @(posedge clka or posedge rst_a) if (rst_a) g <= 2'b00; else g <= {g[1], ~g[2]};
  reg [2:1] s1;
  always @(posedge clkb) begin s1 <= g; s2 <= s1; end
endmodule
""")
    monkeypatch.chdir(tmp_path)
    rb = analyze([binary], "obin", cfg)
    assert [x["status"] for x in check_multibit(rb, outdir="rel_b")] == ["FAIL"]
    rg = analyze([gray], "ogray", cfg)
    assert [x["status"] for x in check_multibit(rg, outdir="rel_g")] == ["PROVEN"]


@pytest.mark.parametrize("expr,safe", [
    ("s2 ? a_reg : q", True),       # synchronized select: a real qualifier (MUX_SYNC)
    ("a_reg ^ s2", False),          # mixed into the data, not gating it
    ("a_reg + s2", False),
    ("a_reg & a_s2", False),        # raw and synchronized copy of the same signal
])
def test_mux_sync_qualifier_must_gate_the_data(tmp_path, expr, safe):
    v = _rtl(tmp_path, "q", f"""module q(input clka, clkb, a_in, b_in, output reg q);
  reg a_reg, b_reg;
  always @(posedge clka) begin a_reg <= a_in; b_reg <= b_in; end
  reg s1, s2, a_s1, a_s2;
  always @(posedge clkb) begin s1 <= b_reg; s2 <= s1; a_s1 <= a_reg; a_s2 <= a_s1; end
  always @(posedge clkb) q <= {expr};
endmodule
""")
    cfg = Config.from_dict({**AB, "inputs": {"a_in": "clka", "b_in": "clka"}})
    res = analyze([v], "q", cfg)
    assert (("NO_SYNC", "q") not in _errors(res)) == safe
    assert any(g.rule == "MUX_SYNC" and g.dst_base == "q" for g in res.groups) == safe


def test_mixed_edge_chain_is_not_a_synchronizer(tmp_path):
    v = _rtl(tmp_path, "e", """module e(input clka, clkb, a, output reg s2);
  reg a_q, s1;
  always @(posedge clka) a_q <= a;
  always @(posedge clkb) s1 <= a_q;
  always @(negedge clkb) s2 <= s1;
endmodule
""")
    res = analyze([v], "e", Config.from_dict({**AB, "inputs": {"a": "clka"}}))
    assert not any(g.rule == "SYNC_OK" for g in res.groups)
    assert _errors(res)


def test_waiver_on_src_must_cover_every_source(tmp_path):
    v = _rtl(tmp_path, "w", """module w(input clka, clkb, cfg_in, fast_in, output reg q);
  reg cfg_reg, fast_reg;
  always @(posedge clka) begin cfg_reg <= cfg_in; fast_reg <= fast_in; end
  always @(posedge clkb) q <= cfg_reg & fast_reg;
endmodule
""")
    base = {**AB, "inputs": {"cfg_in": "clka", "fast_in": "clka"}}
    part = Config.from_dict({**base, "waivers": [{"rule": "NO_SYNC", "src": "cfg_reg", "reason": "static"}]})
    assert ("NO_SYNC", "q") in _errors(analyze([v], "w", part))
    full = Config.from_dict({**base, "waivers": [{"rule": "NO_SYNC", "src": "*_reg", "reason": "both"}]})
    assert ("NO_SYNC", "q") not in _errors(analyze([v], "w", full))


@pytest.mark.parametrize("new", [
    "reg [3:0] m; always @(posedge clkb) begin m <= cnt; q <= m; end",  # binary bus, bitwise sync
    "always @(posedge clkb) q <= 4'd0;",                                # crossing deleted
    "always @(posedge clka) q <= cnt;",                                 # moved to the source clock
])
def test_fix_validation_rejects_non_fixes(tmp_path, new):
    old = "always @(posedge clkb) q <= cnt;"
    v = _rtl(tmp_path, "t4", f"""module t4(input clka, clkb, input [3:0] a_in, output reg [3:0] q);
  reg [3:0] cnt;
  always @(posedge clka) cnt <= cnt + a_in;
  {old}
endmodule
""")
    cfg = Config.from_dict({**AB, "inputs": {"a_in": "clka"}})
    g = [g for g in analyze([v], "t4", cfg).groups if g.rule == "NO_SYNC"][0]
    r = validate_edits([v], "t4", cfg, g, [{"file": v, "old": old, "new": new}],
                       lambda files: analyze(files, "t4", cfg).groups)
    assert not r["accepted"] and r["patched_dir"] is None, r


def test_apply_edits_keeps_utf8(tmp_path):
    f = tmp_path / "u.v"
    f.write_bytes("// Łukasz: 25 µs timeout\nmodule u; wire x; endmodule\n".encode("utf-8"))
    out = tmp_path / "o"
    out.mkdir()
    m = apply_edits([str(f)], [{"file": str(f), "old": "wire x;", "new": "wire y;"}], str(out))
    assert Path(m[os.path.abspath(str(f))]).read_bytes().decode("utf-8").startswith("// Łukasz: 25 µs")


@pytest.mark.parametrize("name", sorted(p.name for p in EX.iterdir() if (p / "expected.yaml").exists()))
def test_documented_waivers_remove_only_known_false_alarms(name):
    """With each example's own waivers applied, no labelled bug may be hidden and no
    false alarm may remain (the waivers cover exactly the 'known_false' entries)."""
    case = load_case(str(EX / name))
    if case.get("frontend") == "slang" and not have_slang():
        pytest.skip("yosys-slang plugin not installed")
    res = analyze_case(case, keep_waivers=True)
    s = _score(findings(res), case, rule_level=True)
    assert s["fn"] == 0 and s["fp"] == 0, (s["missed"], s["false"])
