"""Thin wrapper around Yosys: elaborate RTL and return the flattened JSON netlist."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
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


def have_slang() -> bool:
    """True if Yosys can load the yosys-slang plugin."""
    try:
        return subprocess.run([find_yosys(), "-q", "-m", "slang", "-p", "help read_slang"],
                              capture_output=True, timeout=60).returncode == 0
    except (YosysError, OSError, subprocess.TimeoutExpired):
        return False


def ys_path(path: str) -> str:
    """Absolute path as a quoted Yosys-script token (paths may contain spaces)."""
    p = os.path.abspath(path).replace("\\", "/")
    if '"' in p:
        raise YosysError(f"path contains a double quote: {path!r}")
    return f'"{p}"'


def run_yosys_script(script: str, cwd: Optional[str] = None, timeout: int = 900,
                     plugins: Iterable[str] = ()) -> str:
    exe = find_yosys()
    d = workdir("ys_")
    ys = os.path.join(d, "run.ys")
    with open(ys, "w") as fh:
        fh.write(script)
    cmd = [exe, "-q"] + [a for p in plugins for a in ("-m", p)] + ["-s", ys]
    try:
        proc = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=timeout)
    finally:
        shutil.rmtree(d, ignore_errors=True)
    if proc.returncode != 0:
        msg = (proc.stdout + "\n" + proc.stderr).strip()
        raise YosysError(f"Yosys failed:\n{msg[-4000:]}")
    return proc.stdout


def _read_cmds(files: Iterable[str], defines: Iterable[str], incdirs: Iterable[str]) -> list[str]:
    incs = [f"-I {ys_path(i)}" for i in incdirs]   # a quoted "-I..." is not seen as an option
    flags = " ".join([f"-D{d}" for d in defines] + incs)
    cmds = []
    for f in files:
        path = os.path.abspath(f)
        if not os.path.exists(path):
            raise YosysError(f"RTL file not found: {f}")
        cmds.append(f"read_verilog -sv {flags} {ys_path(path)}")
    return cmds


def _read_slang(files: Iterable[str], top: str, defines: Iterable[str], incdirs: Iterable[str],
                params: Optional[dict], tmpdir: str) -> list[str]:
    """slang elaborates the whole design in one command. Arguments go through a command file
    because read_slang does not strip quotes from paths on the Yosys command line."""
    lines = [f"--top {top}"] + [f"-D {d}" for d in defines]
    lines += [f"-I {ys_path(i)}" for i in incdirs]
    lines += [f"-G {k}={v}" for k, v in _checked_params(params)]
    for f in files:
        if not os.path.exists(f):
            raise YosysError(f"RTL file not found: {f}")
        lines.append(ys_path(f))
    with open(os.path.join(tmpdir, "slang.f"), "w") as fh:
        fh.write("\n".join(lines) + "\n")
    return ["read_slang -f slang.f"]


def _checked_params(params: Optional[dict]) -> list:
    out = []
    for k, v in (params or {}).items():
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", k):
            raise YosysError(f"bad parameter name {k!r}")
        val = str(v)
        if not re.fullmatch(r"-?\d+|\d*'[sS]?[bBoOdDhH][0-9a-fA-FxXzZ_]+|\"[^\"]*\"", val):
            raise YosysError(f"bad parameter value {val!r} for {k} (use a Verilog number or a quoted string)")
        out.append((k, val))
    return out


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
    if frontend == "slang":
        read = _read_slang(files, top, defines, incdirs, params, tmpdir)
    else:
        read = _read_cmds(files, defines, incdirs)
        read += [f"chparam -set {k} {v} {top}" for k, v in _checked_params(params)]
    script = "\n".join(read + [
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
    slang = frontend == "slang"
    run_yosys_script(script, cwd=tmpdir if slang else None, plugins=["slang"] if slang else [])
    with open(out) as fh:
        data = json.load(fh)
    mods = data.get("modules", {})
    if top not in mods:
        raise YosysError(f"top module '{top}' not in netlist (found: {list(mods)})")
    return mods[top]
