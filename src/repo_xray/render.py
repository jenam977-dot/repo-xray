"""Table / Markdown / HTML / DOT rendering. HTML is one self-contained file."""
from __future__ import annotations

import html
import math


def _bar(v: float, width: int = 18) -> str:
    n = round(max(0.0, min(100.0, v)) / 100 * width)
    return "█" * n + "░" * (width - n)


def table(r: dict, top: int = 15) -> str:
    s = r["summary"]
    out = [f"REPO X-RAY  {r['repo']}  ({r['branch']}@{r['head']})",
           f"health {s['health_score']}/100 ({s['health_grade']})  "
           f"files {s['tracked_files']}  lines {s['total_lines']:,}  "
           f"commits {s['commits']}  authors {s['authors']}  "
           f"bus factor {s['repo_bus_factor']}  silos {s['knowledge_silos']}  "
           f"cycles {s['import_cycles']}", "",
           "HOTSPOTS  (churn x complexity x recency)"]
    for f in r["hotspots"][:top]:
        out.append(f"  {_bar(f['hotspot'])} {f['hotspot']:5.1f}  {f['path']}"
                   f"  churn={f['churn']} commits={f['commits']} lines={f['lines']}")
    out += ["", "RISKY FILES"]
    for f in r["risky_files"][:top]:
        out.append(f"  risk {f['risk']:5.1f}  {f['path']}")
        for why in f["reasons"]:
            out.append(f"      - {why}")
    if not r["risky_files"]:
        out.append("  none flagged")
    out += ["", "OWNERSHIP / BUS FACTOR"]
    for f in r["ownership"][:top]:
        out.append(f"  bf={f['bus_factor']}  {f['owner']} {f['owner_share']:.0%}"
                   f"  ({f['authors']} authors)  {f['path']}")
    out += ["", "HIDDEN COUPLING  (files that always change together)"]
    for c in r["coupling"][:10]:
        out.append(f"  jaccard {c['jaccard']:.2f}  x{c['together']}  "
                   f"{c['files'][0]}  <->  {c['files'][1]}")
    if not r["coupling"]:
        out.append("  none above threshold")
    g = r["dependency_graph"]
    out += ["", f"DEPENDENCY GRAPH  {g['nodes']} nodes, {len(g['edges'])} edges, "
                f"{len(g['cycles'])} cycles"]
    for d in g["most_depended_on"][:8]:
        out.append(f"  depended on by {d['dependents']:3d}  {d['file']}")
    for cyc in g["cycles"][:5]:
        out.append("  CYCLE: " + " -> ".join(cyc + cyc[:1]))
    out += ["", "AUTHORS"]
    for a in r["authors"][:10]:
        out.append(f"  {a['commits']:5d} ({a['share']:.0%})  {a['name']}"
                   f"  last active {a['last_active_days_ago']}d ago")
    return "\n".join(out) + "\n"


def markdown(r: dict, top: int = 15) -> str:
    s = r["summary"]
    o = [f"# Repo X-Ray — {r['repo']}", "",
         f"**Health {s['health_score']}/100 ({s['health_grade']})** · "
         f"{s['tracked_files']} files · {s['total_lines']:,} lines · "
         f"{s['commits']} commits · {s['authors']} authors · "
         f"repo bus factor **{s['repo_bus_factor']}** · "
         f"{s['knowledge_silos']} knowledge silos · {s['import_cycles']} import cycles",
         "", "## Hotspots", "",
         "| score | file | churn | commits | lines | owner |",
         "|---:|---|---:|---:|---:|---|"]
    for f in r["hotspots"][:top]:
        o.append(f"| {f['hotspot']} | `{f['path']}` | {f['churn']} | {f['commits']}"
                 f" | {f['lines']} | {f['owner']} ({f['owner_share']:.0%}) |")
    o += ["", "## Risky files", ""]
    for f in r["risky_files"][:top]:
        o.append(f"- **{f['risk']}** `{f['path']}` — " + "; ".join(f["reasons"]))
    o += ["", "## Hidden coupling", ""]
    for c in r["coupling"][:10]:
        o.append(f"- jaccard {c['jaccard']} ×{c['together']}: "
                 f"`{c['files'][0]}` ↔ `{c['files'][1]}`")
    g = r["dependency_graph"]
    o += ["", "## Dependency graph", "",
          f"{g['nodes']} nodes · {len(g['edges'])} edges · {len(g['cycles'])} cycles", ""]
    for cyc in g["cycles"]:
        o.append("- CYCLE: " + " → ".join(f"`{c}`" for c in cyc))
    o += ["", "## Authors", "", "| commits | share | author | last active |",
          "|---:|---:|---|---:|"]
    for a in r["authors"][:top]:
        o.append(f"| {a['commits']} | {a['share']:.0%} | {a['name']} "
                 f"| {a['last_active_days_ago']}d ago |")
    return "\n".join(o) + "\n"


def dot(r: dict) -> str:
    lines = ["digraph repo_xray {", '  rankdir=LR; node [shape=box, fontsize=10];']
    for a, b in r["dependency_graph"]["edges"]:
        lines.append(f'  "{a}" -> "{b}";')
    lines.append("}")
    return "\n".join(lines) + "\n"


def _esc(x) -> str:
    return html.escape(str(x))


def _graph_svg(r: dict, size: int = 720) -> str:
    edges = r["dependency_graph"]["edges"][:120]
    nodes = sorted({x for e in edges for x in e})[:60]
    if not nodes:
        return "<p class=muted>No local import edges resolved.</p>"
    keep = set(nodes)
    edges = [e for e in edges if e[0] in keep and e[1] in keep]
    risk = {f["path"]: f["risk"] for f in r["files"]}
    cx = cy = size / 2
    rad = size / 2 - 90
    pos = {n: (cx + rad * math.cos(2 * math.pi * i / len(nodes)),
               cy + rad * math.sin(2 * math.pi * i / len(nodes)))
           for i, n in enumerate(nodes)}
    parts = [f'<svg viewBox="0 0 {size} {size}" role="img" '
             f'aria-label="dependency graph">']
    for a, b in edges:
        x1, y1 = pos[a]
        x2, y2 = pos[b]
        parts.append(f'<line x1="{x1:.0f}" y1="{y1:.0f}" x2="{x2:.0f}" '
                     f'y2="{y2:.0f}" stroke="#3b4a5a" stroke-width="1" opacity=".55"/>')
    for n in nodes:
        x, y = pos[n]
        hot = risk.get(n, 0)
        color = "#f85149" if hot >= 60 else "#d29922" if hot >= 35 else "#3fb950"
        label = n.rsplit("/", 1)[-1]
        parts.append(f'<circle cx="{x:.0f}" cy="{y:.0f}" r="6" fill="{color}">'
                     f'<title>{_esc(n)} risk {hot}</title></circle>'
                     f'<text x="{x:.0f}" y="{y - 10:.0f}" fill="#c9d1d9" '
                     f'font-size="10" text-anchor="middle">{_esc(label)}</text>')
    parts.append("</svg>")
    return "".join(parts)


def html_report(r: dict, top: int = 20) -> str:
    s = r["summary"]
    def rows(items, cols):
        return "".join("<tr>" + "".join(f"<td>{c(i)}</td>" for c in cols) + "</tr>"
                       for i in items)
    hot = rows(r["hotspots"][:top], [
        lambda f: f"<b>{f['hotspot']}</b><div class=bar><i style='width:{f['hotspot']}%'></i></div>",
        lambda f: f"<code>{_esc(f['path'])}</code>",
        lambda f: f["churn"], lambda f: f["commits"], lambda f: f["lines"],
        lambda f: f"{_esc(f['owner'])} {f['owner_share']:.0%}"])
    risky = "".join(
        f"<tr><td><b>{f['risk']}</b></td><td><code>{_esc(f['path'])}</code></td>"
        f"<td>{_esc('; '.join(f['reasons']))}</td></tr>"
        for f in r["risky_files"][:top]) or "<tr><td colspan=3>None flagged</td></tr>"
    own = rows(r["ownership"][:top], [
        lambda f: f["bus_factor"], lambda f: f"<code>{_esc(f['path'])}</code>",
        lambda f: f"{_esc(f['owner'])} {f['owner_share']:.0%}",
        lambda f: f["authors"]])
    coup = rows(r["coupling"][:15], [
        lambda c: c["jaccard"], lambda c: "×" + str(c["together"]),
        lambda c: f"<code>{_esc(c['files'][0])}</code> ↔ <code>{_esc(c['files'][1])}</code>"])
    months = r["activity_by_month"][-24:]
    peak = max((m["commits"] for m in months), default=1) or 1
    bars = "".join(
        f"<div class=col title='{_esc(m['month'])}: {m['commits']}'>"
        f"<i style='height:{round(m['commits'] / peak * 100)}%'></i>"
        f"<span>{_esc(m['month'][2:])}</span></div>" for m in months)
    langs = rows(r["languages"][:12], [
        lambda l: _esc(l["language"]), lambda l: l["files"], lambda l: f"{l['lines']:,}"])
    cycles = "".join(f"<li><code>{_esc(' → '.join(c))}</code></li>"
                     for c in r["dependency_graph"]["cycles"]) or "<li>None</li>"
    return f"""<!doctype html><html lang=en><head><meta charset=utf-8>
<meta name=viewport content="width=device-width,initial-scale=1">
<title>Repo X-Ray — {_esc(r['repo'])}</title><style>
body{{background:#0d1117;color:#e6edf3;font:15px/1.55 system-ui,sans-serif;margin:0;padding:32px}}
main{{max-width:1080px;margin:auto}}h1{{font-size:34px;margin:0}}h2{{margin-top:38px}}
.muted{{color:#8b949e}}code{{color:#79c0ff;font-size:13px;word-break:break-all}}
.cards{{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:12px;margin:22px 0}}
.card{{background:#161b22;border:1px solid #30363d;border-radius:12px;padding:16px}}
.card b{{font-size:28px;display:block}}.card span{{color:#8b949e;font-size:13px}}
table{{width:100%;border-collapse:collapse;background:#161b22;border-radius:12px;overflow:hidden}}
td,th{{padding:9px 12px;border-bottom:1px solid #21262d;text-align:left;vertical-align:top}}
.bar{{background:#21262d;height:6px;border-radius:3px;width:110px;margin-top:4px}}
.bar i{{display:block;height:100%;background:linear-gradient(90deg,#3fb950,#d29922,#f85149);border-radius:3px}}
.chart{{display:flex;align-items:flex-end;gap:4px;height:150px;background:#161b22;padding:16px;border-radius:12px}}
.col{{flex:1;display:flex;flex-direction:column;justify-content:flex-end;height:100%;text-align:center}}
.col i{{background:#2f81f7;border-radius:3px 3px 0 0;min-height:2px}}
.col span{{font-size:9px;color:#8b949e;writing-mode:vertical-rl;margin-top:4px}}
svg{{width:100%;height:auto;background:#161b22;border-radius:12px}}
</style></head><body><main>
<h1>🩻 Repo X-Ray — {_esc(r['repo'])}</h1>
<p class=muted>{_esc(r['branch'])}@{_esc(r['head'])} · {_esc(r['generated_at'])} ·
window: {_esc(r['window']['since'])} · generated locally, no code executed</p>
<div class=cards>
<div class=card><b>{s['health_score']} ({s['health_grade']})</b><span>health score</span></div>
<div class=card><b>{s['repo_bus_factor']}</b><span>repo bus factor</span></div>
<div class=card><b>{s['tracked_files']}</b><span>tracked files</span></div>
<div class=card><b>{s['total_lines']:,}</b><span>lines</span></div>
<div class=card><b>{s['commits']}</b><span>commits analyzed</span></div>
<div class=card><b>{s['knowledge_silos']}</b><span>knowledge silos</span></div>
<div class=card><b>{s['import_cycles']}</b><span>import cycles</span></div>
<div class=card><b>{s['test_files']}</b><span>test files</span></div></div>
<h2>Commit activity</h2><div class=chart>{bars}</div>
<h2>Hotspots — churn × complexity × recency</h2>
<table><tr><th>score</th><th>file</th><th>churn</th><th>commits</th><th>lines</th><th>owner</th></tr>{hot}</table>
<h2>Risky files — with evidence</h2>
<table><tr><th>risk</th><th>file</th><th>why</th></tr>{risky}</table>
<h2>Ownership / bus factor</h2>
<table><tr><th>bus factor</th><th>file</th><th>owner</th><th>authors</th></tr>{own}</table>
<h2>Hidden coupling</h2>
<table><tr><th>jaccard</th><th>together</th><th>pair</th></tr>{coup}</table>
<h2>Dependency graph</h2>{_graph_svg(r)}
<p class=muted>Node colour = file risk. Hover for full path.</p>
<h2>Import cycles</h2><ul>{cycles}</ul>
<h2>Languages</h2><table><tr><th>language</th><th>files</th><th>lines</th></tr>{langs}</table>
<p class=muted>Scores are explainable heuristics from git history + static
structure. Repo X-Ray never executes repository code.</p>
</main></body></html>"""
