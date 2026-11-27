"""Thin wrapper around Yosys: elaborate RTL and return the flattened JSON netlist."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Iterable, Optional


class YosysError(RuntimeError):
    pass


def find_yosys() -> str:
    """Return the Yosys executable: $METAGUARD_YOSYS, then `yosys`, then `yowasp-yosys`."""
    env = os.environ.get("METAGUARD_YOSYS")
    if env:
        return env
    for name in ("yosys", "yowasp-yosys"):
        path = shutil.which(name)
        if path:
            return path
    raise YosysError(
        "Yosys not found. Install it (apt install yosys, the OSS CAD Suite, "
        "or `pip install yowasp-yosys`) or set METAGUARD_YOSYS."
    )


def workdir(prefix: str = "metaguard_") -> str:
    """Temporary directory. The WebAssembly build (yowasp) only sees the current
    directory tree, so in that case the directory is created under the cwd."""
    exe = find_yosys()
    if "yowasp" in os.path.basename(exe):
        base = os.path.join(os.getcwd(), ".metaguard_tmp")
        os.makedirs(base, exist_ok=True)
        return tempfile.mkdtemp(prefix=prefix, dir=base)
    return tempfile.mkdtemp(prefix=prefix)


def ys_path(path: str) -> str:
    """Absolute path as a quoted Yosys-script token (paths may contain spaces)."""
    p = os.path.abspath(path).replace("\\", "/")
    if '"' in p:
        raise YosysError(f"path contains a double quote: {path!r}")
    return f'"{p}"'


def run_yosys_script(script: str, cwd: Optional[str] = None, timeout: int = 900) -> str:
    exe = find_yosys()
    d = workdir("ys_")
    ys = os.path.join(d, "run.ys")
    with open(ys, "w") as fh:
        fh.write(script)
    try:
        proc = subprocess.run([exe, "-q", "-s", ys], cwd=cwd, capture_output=True,
                              text=True, timeout=timeout)
    finally:
        shutil.rmtree(d, ignore_errors=True)
    if proc.returncode != 0:
        msg = (proc.stdout + "\n" + proc.stderr).strip()
        raise YosysError(f"Yosys failed:\n{msg[-4000:]}")
    return proc.stdout


def _read_cmds(files: Iterable[str], defines: Iterable[str], incdirs: Iterable[str],
               frontend: str) -> list[str]:
    incs = [f"-I {ys_path(i)}" for i in incdirs]   # a quoted "-I..." is not seen as an option
    flags = " ".join([f"-D{d}" for d in defines] + incs)
    cmds = []
    for f in files:
        path = os.path.abspath(f)
        if not os.path.exists(path):
            raise YosysError(f"RTL file not found: {f}")
        if frontend == "slang":
            cmds.append(f"read_slang {flags} {ys_path(path)}")
        else:
            cmds.append(f"read_verilog -sv {flags} {ys_path(path)}")
    return cmds


def _chparam(top: str, params: Optional[dict]) -> list:
    cmds = []
    for k, v in (params or {}).items():
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", k):
            raise YosysError(f"bad parameter name {k!r}")
        val = str(v)
        if not re.fullmatch(r"-?\d+|\d*'[sS]?[bBoOdDhH][0-9a-fA-FxXzZ_]+|\"[^\"]*\"", val):
            raise YosysError(f"bad parameter value {val!r} for {k} (use a Verilog number or a quoted string)")
        cmds.append(f"chparam -set {k} {val} {top}")
    return cmds


def elaborate(files: Iterable[str], top: str, defines: Iterable[str] = (),
              incdirs: Iterable[str] = (), frontend: str = "verilog",
              keep_dir: Optional[str] = None, params: Optional[dict] = None) -> dict:
    """Elaborate, flatten and return the JSON module dict of `top`.

    Deliberately NOT run: opt_merge (it would merge duplicate synchronizers and
    hide divergence) and techmap (we want word-level cells with src attributes).
    """
    files = list(files)
    tmpdir = keep_dir or workdir()
    os.makedirs(tmpdir, exist_ok=True)
    out = os.path.join(tmpdir, f"{top}.netlist.json")
    script = "\n".join(_read_cmds(files, defines, incdirs, frontend) + _chparam(top, params) + [
        f"hierarchy -check -top {top}",
        "proc",
        "flatten",
        "opt_expr",
        "opt_clean",
        "opt_dff",          # moves sync resets / enables onto SRST / EN pins
        "opt_clean",
        "memory -nomap",
        "opt_clean",
        f"write_json {ys_path(out)}",
    ]) + "\n"
    run_yosys_script(script)
    with open(out) as fh:
        data = json.load(fh)
    mods = data.get("modules", {})
    if top not in mods:
        raise YosysError(f"top module '{top}' not in netlist (found: {list(mods)})")
    return mods[top]
