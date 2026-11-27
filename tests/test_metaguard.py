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
from metaguard.bench import evaluate, generate_bench, load_case, _score  # noqa: E402
from metaguard.config import Config  # noqa: E402
from metaguard.explain import (apply_edits, llm_explain, make_llm, offline_explain,  # noqa: E402
                               parse_json_answer, validate_edits)

EX = ROOT / "examples"
HAVE_SBY = shutil.which("sby") is not None and any(
    shutil.which(s) for s in ("yices-smt2", "boolector", "bitwuzla", "z3"))
HAVE_IVERILOG = shutil.which("iverilog") is not None
HAVE_VERILATOR = shutil.which("verilator") is not None
HAVE_QUESTA = all(shutil.which(t) for t in ("vlib", "vlog", "vsim"))


def run_case(name):
    case = load_case(str(EX / name))
    cfg = Config.load(str(EX / name / case["config"])) if case.get("config") else Config()
    return case, analyze([str(EX / name / f) for f in case["files"]], case["top"], cfg,
                         params=case.get("params"))


def findings(res):
    return sorted({(g.rule, g.dst_base) for g in res.groups if g.severity != "INFO" and not g.waived})


# ------------------------------------------------------------------ ground truth per design
@pytest.mark.parametrize("name", sorted(p.name for p in EX.iterdir() if (p / "expected.yaml").exists()))
def test_examples_match_ground_truth(name):
    case, res = run_case(name)
    s = _score(findings(res), case, rule_level=True)
    assert s["fn"] == 0, f"missed {s['missed']}"
    assert s["fp"] == 0, f"false positives {s['false']}"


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
    assert t["rule"]["recall"] == 1.0 and t["rule"]["precision"] == 1.0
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
