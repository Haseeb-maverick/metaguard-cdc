"""Read clock relationships from an SDC file (alternative to the YAML `clocks:` section).

Only `create_clock` on ports and `set_clock_groups -asynchronous` are used; every other
command is ignored. This is not a Tcl interpreter: variables and port wildcards are rejected.
"""
from __future__ import annotations

import fnmatch
import re
from typing import Dict, List

_TOKEN = re.compile(r"\{[^{}]*\}|\[[^\[\]]*\]|\"[^\"]*\"|[^\s\[\]{}\"]+")


def _names(token: str, getter: str) -> List[str]:
    """'{a b}', '[get_ports {a b}]', 'a' -> ['a', 'b']."""
    words = re.sub(r"[\[\]{}\"]", " ", token).split()
    if words and words[0].startswith("get_"):
        if words[0] != getter:
            raise ValueError(f"SDC: expected {getter}, got {token!r}")
        words = words[1:]
    if any("$" in w for w in words):
        raise ValueError(f"SDC: Tcl variables are not supported: {token!r}")
    return words


def _commands(text: str) -> List[List[str]]:
    text = re.sub(r"\\\r?\n", " ", text)
    text = re.sub(r"(^|[\s;])#[^\n]*", r"\1", text)
    # [get_clocks {a b}] -> {a b}: one nesting level is enough for these two commands
    text = re.sub(r"\[\s*(get_\w+)\s+\{([^{}]*)\}\s*\]", r"[\1 \2]", text)
    # a newline inside braces or brackets does not end the command
    text = re.sub(r"\{[^{}]*\}|\[[^\[\]]*\]", lambda m: " ".join(m[0].split()), text)
    cmds = [_TOKEN.findall(c) for c in re.split(r"[;\n]", text)]
    return [c for c in cmds if c]


def load_clocks(path: str) -> Dict[str, dict]:
    """Return the same structure as the YAML `clocks:` section: {port: {"group": name}}."""
    with open(path, encoding="utf-8") as fh:
        cmds = _commands(fh.read())
    ports: Dict[str, List[str]] = {}          # clock name -> ports (empty: virtual clock)
    for cmd, *args in cmds:
        if cmd != "create_clock":
            continue
        name, targets, it = None, [], iter(args)
        for a in it:
            if a in ("-name", "-period", "-waveform", "-comment"):
                val = next(it, "")
                if a == "-name":
                    name = _names(val, "")[0]
            elif not a.startswith("-"):
                targets += _names(a, "get_ports")
        if any(c in t for t in targets for c in "*?"):
            raise ValueError(f"SDC: wildcards in get_ports are not supported: {targets}")
        if name or targets:
            ports[name or targets[0]] = targets
    # asynchronous partners of every clock; clocks are synchronous unless declared otherwise
    partners: Dict[str, set] = {c: set() for c in ports}
    for cmd, *args in cmds:
        # Tcl accepts abbreviated options, and "-async" is common
        if cmd != "set_clock_groups" or not any(
                len(a) > 1 and "-asynchronous".startswith(a) for a in args):
            continue
        groups = []
        for i, a in enumerate(args):
            if a == "-group" and i + 1 < len(args):
                pats = _names(args[i + 1], "get_clocks")
                groups.append({c for c in ports for p in pats if fnmatch.fnmatchcase(c, p)})
        if len(groups) == 1:                  # one group: asynchronous to all other clocks
            groups.append(set(ports) - groups[0])
        for g in groups:
            for c in g:
                partners[c] |= set().union(*(o for o in groups if o is not g)) - {c}
    # Same partners -> same group. A clock left out of set_clock_groups gets its own group,
    # i.e. it is checked as asynchronous: extra findings rather than missed ones.
    label: Dict[frozenset, str] = {}
    out = {}
    for clk, ps in ports.items():
        group = label.setdefault(frozenset(partners[clk]), clk)
        out.update({p: {"group": group} for p in ps})
    if not out:
        raise ValueError(f"SDC: no create_clock on a port found in {path}")
    return out
