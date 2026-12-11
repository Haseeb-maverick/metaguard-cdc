"""JSON, text and self-contained HTML reports."""
from __future__ import annotations

import html
import json
import math
import os
from collections import defaultdict
from datetime import datetime, timezone

from . import __version__

SEV_COLOR = {"ERROR": "#c62828", "WARNING": "#b26a00", "INFO": "#2e7d32"}


def to_json(res) -> dict:
    an = res.analysis
    return {
        "tool": "MetaGuard", "version": __version__,
        "generated": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "top": res.top, "files": res.files,
        "summary": res.summary,
        "domains": [{"name": d.name, "group": d.group, "roots": d.roots,
                     "flags": sorted(d.flags),
                     "flops": sum(1 for x in an.flop_domain.values() if x is d)}
                    for d in an.domains.values()],
        "crossing_matrix": an.crossing_matrix(),
        "groups": [g.to_dict() for g in res.groups],
        "formal": res.formal or [],
        "notes": an.notes,
    }


def write_json(res, path: str) -> None:
    with open(path, "w") as fh:
        json.dump(to_json(res), fh, indent=2, default=str)


def text_summary(res, show_info: bool = False) -> str:
    s = res.summary
    lines = [f"MetaGuard {__version__} - top '{res.top}'",
             f"  clock groups : {', '.join(sorted({d.group for d in res.analysis.domains.values()})) or '-'}",
             f"  raw findings : {s['raw_violations']}  ->  {s['groups']} groups in "
             f"{s['families']} families (errors {s['errors']}, warnings {s['warnings']}, "
             f"waived {s['waived']}, safe structures {s['info']})"]
    for g in res.groups:
        if g.severity == "INFO" and not show_info:
            continue
        tag = "WAIVED " if g.waived else ""
        loc = f"{os.path.basename(g.file)}:{g.line}" if g.file else ""
        lines.append(f"  [{tag}{g.severity:7s}] #{g.gid:<3d} fam {g.family:<2d} {g.title}  "
                     f"({g.count} bit{'s' if g.count != 1 else ''}) {loc}")
    if res.formal:
        lines.append("  formal:")
        for f in res.formal:
            lines.append(f"    {f['status']:12s} {f['check']}  {f.get('detail', '')}")
    for n in res.analysis.notes[:10]:
        lines.append(f"  note: {n}")
    return "\n".join(lines)


def _domain_svg(res) -> str:
    an = res.analysis
    groups = sorted({d.group for d in an.domains.values()})
    extra = sorted({sg for g in res.groups for sg in (g.src_domain or "").split(",")
                    if sg and sg not in groups})
    nodes = groups + extra
    if not nodes:
        return "<p>No clock domains found.</p>"
    n = len(nodes)
    W, H, R = 560, 360, 130
    cx, cy = W / 2, H / 2
    pos = {}
    for i, name in enumerate(nodes):
        a = 2 * math.pi * i / n - math.pi / 2
        pos[name] = (cx + (R if n > 1 else 0) * math.cos(a), cy + (R if n > 1 else 0) * math.sin(a))
    edges = defaultdict(lambda: {"bad": 0, "ok": 0})
    for g in res.groups:
        if not g.src_domain or not g.dst_domain:
            continue
        for sg in g.src_domain.split(","):
            if sg == g.dst_domain or sg not in pos or g.dst_domain not in pos:
                continue
            key = "ok" if g.severity == "INFO" or g.waived else "bad"
            edges[(sg, g.dst_domain)][key] += g.count
    out = [f'<svg viewBox="0 0 {W} {H}" width="100%" style="max-width:{W}px" role="img" '
           f'aria-label="clock domain crossing graph">',
           '<defs><marker id="arr" markerWidth="10" markerHeight="10" refX="9" refY="3" '
           'orient="auto"><path d="M0,0 L9,3 L0,6 z" fill="#555"/></marker></defs>']
    for (a, b), c in edges.items():
        (x1, y1), (x2, y2) = pos[a], pos[b]
        dx, dy = x2 - x1, y2 - y1
        L = math.hypot(dx, dy) or 1
        ox, oy = -dy / L * 10, dx / L * 10  # offset so A->B and B->A do not overlap
        sx, sy = x1 + dx / L * 42 + ox, y1 + dy / L * 42 + oy
        ex, ey = x2 - dx / L * 42 + ox, y2 - dy / L * 42 + oy
        col = "#c62828" if c["bad"] else "#2e7d32"
        out.append(f'<line x1="{sx:.1f}" y1="{sy:.1f}" x2="{ex:.1f}" y2="{ey:.1f}" stroke="{col}" '
                   f'stroke-width="2" marker-end="url(#arr)"/>')
        label = f'{c["bad"]} unsafe / {c["ok"]} safe'
        lx, ly = (sx + ex) / 2 + ox * 2.2, (sy + ey) / 2 + oy * 2.2
        out.append(f'<text x="{lx:.1f}" y="{ly:.1f}" font-size="11" text-anchor="middle" '
                   f'fill="{col}" paint-order="stroke" stroke="#f7f8fb" stroke-width="4">'
                   f'{html.escape(label)}</text>')
    for name, (x, y) in pos.items():
        flops = sum(1 for d in an.flop_domain.values() if d.group == name)
        out.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="38" fill="#eef3fb" stroke="#3c5a99"/>')
        short = name if len(name) <= 10 else name[:9] + "\u2026"
        out.append(f'<text x="{x:.1f}" y="{y - 2:.1f}" font-size="12" font-weight="600" '
                   f'text-anchor="middle"><title>{html.escape(name)}</title>{html.escape(short)}</text>')
        out.append(f'<text x="{x:.1f}" y="{y + 14:.1f}" font-size="10" text-anchor="middle" '
                   f'fill="#555">{flops} flops</text>')
    out.append("</svg>")
    return "\n".join(out)


def write_html(res, path: str) -> None:
    s = res.summary
    esc = html.escape
    rows = []
    for g in res.groups:
        ex = g.explanation or {}
        col = SEV_COLOR[g.severity]
        loc = f"{esc(os.path.basename(g.file))}:{g.line}" if g.file else ""
        members = "".join(
            f"<li><code>{esc(v.dst_name or '-')}</code> &larr; "
            f"<code>{esc(', '.join(v.src_names[:6]))}</code> {esc(v.message)}</li>"
            for v in g.members[:64])
        if g.count > 64:
            members += f"<li>... {g.count - 64} more</li>"
        detail = ""
        if ex:
            detail += f"<p><b>Why:</b> {esc(ex.get('explanation', ''))}</p>"
            detail += f"<p><b>Risk:</b> {esc(ex.get('risk', ''))}</p>"
            detail += f"<p><b>Fix:</b> {esc(ex.get('fix', ''))}</p>"
            if ex.get("code"):
                detail += f"<pre>{esc(ex['code'])}</pre>"
            if ex.get("edits"):
                detail += "<p><b>Proposed edits</b> (" + esc(ex.get("engine", "")) + "):</p>"
                for e in ex["edits"]:
                    detail += (f"<pre>--- {esc(e['file'])}\n- {esc(e['old'])}\n+ {esc(e['new'])}</pre>")
            if ex.get("validation"):
                v = ex["validation"]
                detail += (f"<p><b>Patch validation:</b> {'ACCEPTED' if v['accepted'] else 'REJECTED'}"
                           f" &ndash; {esc(v['reason'])}</p>")
            if ex.get("waiver_template"):
                detail += f"<p><b>Waiver template:</b></p><pre>{esc(ex['waiver_template'])}</pre>"
            if ex.get("llm_error"):
                detail += f"<p class='muted'>LLM unavailable: {esc(ex['llm_error'])}</p>"
        waived = f" <span class='tag'>waived: {esc(g.members[0].waiver_reason)}</span>" if g.waived else ""
        rows.append(
            f"<details class='g sev-{g.severity}' data-sev='{g.severity}'><summary>"
            f"<span class='sev' style='background:{col}'>{g.severity}</span> "
            f"<b>#{g.gid}</b> {esc(g.title)} <span class='muted'>({g.count} bit"
            f"{'s' if g.count != 1 else ''}, {esc(str(g.src_domain))} &rarr; {esc(str(g.dst_domain))}, "
            f"family {g.family}) {loc}</span>{waived}</summary>"
            f"<div class='body'>{detail}<p><b>Members</b></p><ul>{members}</ul></div></details>")
    formal = ""
    if res.formal:
        formal = "<h2>Formal results</h2><table><tr><th>Check</th><th>Status</th><th>Detail</th></tr>"
        for f in res.formal:
            formal += (f"<tr><td>{esc(f['check'])}</td><td><b>{esc(f['status'])}</b></td>"
                       f"<td>{esc(f.get('detail', ''))}</td></tr>")
        formal += "</table>"
    doms = "".join(f"<tr><td>{esc(d.name)}</td><td>{esc(d.group)}</td><td>{esc(', '.join(d.roots))}</td>"
                   f"<td>{sum(1 for x in res.analysis.flop_domain.values() if x is d)}</td></tr>"
                   for d in res.analysis.domains.values())
    notes = "".join(f"<li>{esc(n)}</li>" for n in res.analysis.notes)
    page = f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>MetaGuard CDC report - {esc(res.top)}</title>
<style>
body{{font-family:system-ui,-apple-system,Segoe UI,Roboto,sans-serif;margin:0;color:#1d2330;background:#f7f8fb}}
header{{background:#1f3b73;color:#fff;padding:18px 28px}} header h1{{margin:0;font-size:22px}}
main{{padding:20px 28px;max-width:1150px}} .cards{{display:flex;gap:12px;flex-wrap:wrap}}
.card{{background:#fff;border:1px solid #dde2ec;border-radius:8px;padding:12px 16px;min-width:120px}}
.card b{{display:block;font-size:24px}} .muted{{color:#667;font-size:13px}}
details.g{{background:#fff;border:1px solid #dde2ec;border-radius:8px;margin:8px 0;padding:8px 12px}}
summary{{cursor:pointer}} .sev{{color:#fff;border-radius:4px;padding:1px 6px;font-size:12px}}
pre{{background:#f0f2f7;padding:8px;border-radius:6px;overflow-x:auto;font-size:12px}}
table{{border-collapse:collapse;background:#fff}} td,th{{border:1px solid #dde2ec;padding:4px 8px;font-size:13px;text-align:left}}
.tag{{background:#eee;border-radius:4px;padding:1px 6px;font-size:12px}} .filters label{{margin-right:12px}}
</style></head><body>
<header><h1>MetaGuard CDC/RDC report &mdash; {esc(res.top)}</h1>
<div>{esc(', '.join(os.path.basename(f) for f in res.files))} &middot; MetaGuard {__version__}</div></header>
<main>
<div class="cards">
<div class="card"><b>{s['raw_violations']}</b>raw findings</div>
<div class="card"><b>{s['groups']}</b>root-cause groups</div>
<div class="card"><b>{s['families']}</b>families</div>
<div class="card"><b style="color:{SEV_COLOR['ERROR']}">{s['errors']}</b>error groups</div>
<div class="card"><b style="color:{SEV_COLOR['WARNING']}">{s['warnings']}</b>warning groups</div>
<div class="card"><b style="color:{SEV_COLOR['INFO']}">{s['info']}</b>safe structures</div>
<div class="card"><b>{s['waived']}</b>waived</div></div>
<h2>Clock domains</h2>{_domain_svg(res)}
<table><tr><th>Clock</th><th>Group</th><th>Root</th><th>Flops</th></tr>{doms}</table>
{formal}
<h2>Findings</h2>
<div class="filters">Show: <label><input type="checkbox" data-f="ERROR" checked> errors</label>
<label><input type="checkbox" data-f="WARNING" checked> warnings</label>
<label><input type="checkbox" data-f="INFO"> safe structures</label></div>
{''.join(rows) or '<p>No findings.</p>'}
{('<h2>Notes</h2><ul>' + notes + '</ul>') if notes else ''}
</main>
<script>
function apply(){{document.querySelectorAll('.filters input').forEach(function(cb){{
document.querySelectorAll('details.g[data-sev="'+cb.dataset.f+'"]').forEach(function(d){{
d.style.display=cb.checked?'':'none';}});}});}}
document.querySelectorAll('.filters input').forEach(function(cb){{cb.addEventListener('change',apply);}});
apply();
</script></body></html>"""
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(page)
