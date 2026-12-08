"""Self-contained, printable Terrene Catchment Screen report (HTML).

Renders a saved ``land_opportunity_screen_v1`` holding result. It does not
recompute anything beyond formatting, and it states synthetic inputs, unknowns
and limitations on the page.
"""
from __future__ import annotations

import html
from datetime import datetime, timezone

from pyproj import Transformer
from shapely.geometry import shape
from shapely.ops import transform

TO_BNG = Transformer.from_crs(4326, 27700, always_xy=True).transform
TIER_COLOURS = {
    'strong_candidate': '#1f7a5a',
    'worth_a_site_visit': '#6fb38f',
    'low_opportunity': '#d9d4c7',
    'constrained': '#c4553b',
    'insufficient_evidence': '#9aa3ad',
}
TIER_ORDER = ('strong_candidate', 'worth_a_site_visit', 'low_opportunity', 'constrained', 'insufficient_evidence')
TIER_LABELS = {
    'strong_candidate': 'Strong candidate', 'worth_a_site_visit': 'Worth a site visit',
    'low_opportunity': 'Low opportunity', 'constrained': 'Constrained', 'insufficient_evidence': 'Not enough evidence',
}


def esc(value):
    return html.escape('' if value is None else str(value))


def _map_svg(fields, lens, context=None, width=760, pad=24):
    shapes = []
    for f in fields:
        if not f.get('geometry'):
            continue
        shapes.append((f, transform(TO_BNG, shape(f['geometry']))))
    if not shapes:
        return '<p class="muted">No field geometry available to draw.</p>'
    extent = [g for _, g in shapes] + [transform(TO_BNG, shape(c['geometry'])) for c in context or []]
    minx = min(g.bounds[0] for g in extent); miny = min(g.bounds[1] for g in extent)
    maxx = max(g.bounds[2] for g in extent); maxy = max(g.bounds[3] for g in extent)
    span = max(maxx - minx, maxy - miny, 1)
    scale = (width - 2 * pad) / max(maxx - minx, 1)
    height = int(min(max((maxy - miny) * scale + 2 * pad + 16, 260), 900))
    if (maxy - miny) * scale + 2 * pad + 16 > height:
        scale = (height - 2 * pad - 16) / max(maxy - miny, 1)

    def pt(x, y):
        return f'{pad + (x - minx) * scale:.1f},{height - pad - (y - miny) * scale:.1f}'

    parts = []
    for item in context or []:
        line = transform(TO_BNG, shape(item['geometry']))
        lines = [line] if line.geom_type == 'LineString' else list(getattr(line, 'geoms', []))
        for ln in lines:
            parts.append(f'<polyline points="{" ".join(pt(x, y) for x, y in ln.coords)}" fill="none" stroke="#3b7fb6" stroke-width="4" stroke-linecap="round" opacity=".85"><title>{esc(item.get("label"))}</title></polyline>')
    for f, g in shapes:
        tier = f['opportunities'][lens]['tier']
        polys = [g] if g.geom_type == 'Polygon' else list(g.geoms)
        d = ''
        for poly in polys:
            for ring in [poly.exterior, *poly.interiors]:
                coords = list(ring.coords)
                d += 'M' + ' L'.join(pt(x, y) for x, y in coords) + ' Z '
        c = g.representative_point()
        parts.append(f'<path d="{d.strip()}" fill="{TIER_COLOURS[tier]}" fill-rule="evenodd" stroke="#1b2a24" stroke-width="1"><title>{esc(f["name"])}: {esc(TIER_LABELS[tier])}</title></path>')
        parts.append(f'<text x="{pt(c.x, c.y).split(",")[0]}" y="{pt(c.x, c.y).split(",")[1]}" class="lbl">{f["rank"]}</text>')
    bar_m = 10 ** (len(str(int(span / 4))) - 1) if span > 40 else 10
    bar_px = bar_m * scale
    bar = (f'<g class="scale"><line x1="{width - pad - bar_px:.1f}" y1="{height - 8}" x2="{width - pad}" y2="{height - 8}" stroke="#1b2a24" stroke-width="2"/>'
           f'<text x="{width - pad - bar_px - 6:.1f}" y="{height - 4}" text-anchor="end">{int(bar_m) if bar_m < 1000 else str(bar_m / 1000).rstrip("0").rstrip(".") + " k"}m</text></g>')
    north = f'<g class="north"><text x="{width - pad}" y="{pad + 4}" text-anchor="end">N ↑</text></g>'
    return (f'<svg viewBox="0 0 {width} {height}" role="img" aria-label="Map of fields coloured by tier" class="map">'
            f'<rect width="{width}" height="{height}" fill="#f4f1ea"/>{"".join(parts)}{bar}{north}</svg>'
            + (('<p class="muted">' + ' · '.join(f'<span class="dot" style="background:#3b7fb6"></span>{esc(c.get("label"))}' for c in context) + '</p>') if context else ''))


def render(holding_name, screen, sources=None, generated=None, context=None):
    lens = screen['lens']
    lens_info = screen['opportunity_types'][lens]
    fields = screen['fields']
    generated = generated or datetime.now(timezone.utc).strftime('%d %B %Y')
    synthetic = any(f.get('synthetic') for f in fields)
    legend = ''.join(f'<span class="chip"><i style="background:{TIER_COLOURS[t]}"></i>{TIER_LABELS[t]} '
                     f'<b>{lens_info["tier_counts"][t]}</b></span>' for t in TIER_ORDER)
    def status_note(info):
        return '' if info.get('status') == 'active' else ' <span class="tag">Preview</span>'
    overview = ''.join(
        f'<tr class="{"" if info.get("status") == "active" else "preview"}"><td>{esc(info["label"])}{status_note(info)}</td>'
        + ''.join(f'<td class="num">{info["tier_counts"][t]}</td>' for t in TIER_ORDER)
        + f'<td class="num">{info["tier_area_ha"]["strong_candidate"]}</td></tr>'
        for key, info in screen['opportunity_types'].items())
    overview += ''.join(
        f'<tr class="preview"><td>{esc(p["label"])} <span class="tag">Planned</span></td>'
        + ''.join('<td class="num">–</td>' for _ in TIER_ORDER) + '<td class="num">–</td></tr>'
        for p in (screen.get('planned_types') or {}).values())
    rows = ''.join(
        f'<tr><td class="num">{f["rank"]}</td><td>{esc(f["name"])}</td><td class="num">{"" if f["area_ha"] is None else f["area_ha"]}</td>'
        f'<td><span class="dot" style="background:{TIER_COLOURS[f["opportunities"][lens]["tier"]]}"></span>{esc(f["opportunities"][lens]["tier_label"])}</td>'
        f'<td>{esc(screen["opportunity_types"][f["best_opportunity"]]["label"]) if f.get("best_opportunity") else "None identified"}</td>'
        f'<td>{esc(f["opportunities"][lens]["summary"])}</td></tr>' for f in fields)
    top = [f for f in fields if f['opportunities'][lens]['tier'] in ('strong_candidate', 'worth_a_site_visit')][:6]
    sheets = ''
    for f in top:
        opp_rows = ''.join(
            f'<tr class="{"" if screen["opportunity_types"][o["type"]].get("status") == "active" else "preview"}"><td>{esc(o["label"])}{status_note(screen["opportunity_types"][o["type"]])}</td><td><span class="dot" style="background:{TIER_COLOURS[o["tier"]]}"></span>{esc(o["tier_label"])}</td>'
            f'<td>{"".join("<div>" + esc(s["reason"]) + "</div>" for s in o["signals"]) or "<span class=muted>No signals</span>"}</td></tr>'
            for o in f['opportunities'].values())
        cautions = ''.join(f'<li>{esc(c["reason"])}</li>' for c in f['cautions'])
        unknowns = ''.join(f'<li>{esc(u["task"])}</li>' for u in f['unknowns'])
        sheets += (f'<section class="sheet"><h3>#{f["rank"]} {esc(f["name"])} <small>{"" if f["area_ha"] is None else str(f["area_ha"]) + " ha"}</small></h3>'
                   f'<p class="lead">{esc(f["opportunities"][lens]["summary"])}</p>'
                   f'<table><thead><tr><th>Opportunity</th><th>Tier</th><th>What we know</th></tr></thead><tbody>{opp_rows}</tbody></table>'
                   f'<div class="cols"><div><h4>Cautions</h4><ul>{cautions or "<li class=muted>None recorded</li>"}</ul></div>'
                   f'<div><h4>What we don\'t know yet</h4><ul>{unknowns or "<li class=muted>Nothing outstanding</li>"}</ul></div></div></section>')
    checklist = ''.join(
        f'<li><b>#{f["rank"]} {esc(f["name"])}</b><ul>' + ''.join(f'<li>☐ {esc(u["task"])}</li>' for u in f['unknowns']) + '</ul></li>'
        for f in fields if f['unknowns'] and f['opportunities'][lens]['tier'] != 'constrained')
    source_rows = ''.join(f'<tr><td>{esc(s["dataset"])}</td><td>{esc(s.get("publisher"))}</td><td>{esc((s.get("retrieved") or "")[:10])}</td><td><code>{esc(s.get("dataset_version"))}</code></td></tr>'
                          for s in (sources or []))
    banner = ('<div class="banner">ILLUSTRATIVE EXAMPLE: these fields use synthetic inputs to demonstrate the report. '
              'They are not a real landholding and no result here describes real land.</div>' if synthetic else '')
    return f'''<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><title>Terrene Catchment Screen · {esc(holding_name)}</title>
<style>
@page {{ size: A4; margin: 16mm 14mm; }}
:root {{ --ink:#1b2a24; --muted:#5d6b64; --line:#d8d3c6; --paper:#fbfaf6; --brand:#1f7a5a; }}
* {{ box-sizing:border-box }}
body {{ font: 14px/1.5 "Inter", "Helvetica Neue", Arial, sans-serif; color:var(--ink); background:var(--paper); margin:0; }}
main {{ max-width: 900px; margin: 0 auto; padding: 32px 28px 56px; }}
header.cover {{ border-bottom: 3px solid var(--brand); padding-bottom: 18px; margin-bottom: 20px; }}
.brand {{ font-weight:700; letter-spacing:.18em; text-transform:uppercase; color:var(--brand); font-size:13px; }}
h1 {{ font-size: 30px; margin: 6px 0 4px; }} h2 {{ font-size: 19px; margin: 30px 0 10px; border-bottom:1px solid var(--line); padding-bottom:4px; }}
h3 {{ font-size: 16px; margin: 0 0 6px; }} h3 small {{ color:var(--muted); font-weight:400; }} h4 {{ margin: 10px 0 4px; font-size:13px; }}
.meta, .muted {{ color: var(--muted); }} .lead {{ font-size: 15px; }}
.headline {{ font-size: 18px; font-weight: 600; margin: 14px 0; }}
.chip {{ display:inline-flex; align-items:center; gap:6px; margin: 0 14px 6px 0; font-size:13px; }}
.chip i, .dot {{ display:inline-block; width:12px; height:12px; border-radius:3px; margin-right:6px; vertical-align:-1px; }}
table {{ width:100%; border-collapse: collapse; margin: 8px 0 12px; font-size: 13px; }}
th, td {{ text-align:left; padding: 6px 8px; border-bottom: 1px solid var(--line); vertical-align: top; }}
th {{ font-size: 12px; text-transform: uppercase; letter-spacing: .04em; color: var(--muted); }}
td.num, th.num {{ text-align:right; font-variant-numeric: tabular-nums; }}
.map {{ width:100%; height:auto; border:1px solid var(--line); border-radius:6px; }}
.map .lbl {{ font: 600 11px sans-serif; fill:#fff; text-anchor: middle; dominant-baseline: middle; paint-order: stroke; stroke:#1b2a24; stroke-width:2px; }}
.map .scale text, .map .north text {{ font: 11px sans-serif; fill: var(--ink); }}
.sheet {{ border:1px solid var(--line); border-radius:8px; padding:14px 16px; margin: 12px 0; background:#fff; page-break-inside: avoid; }}
.cols {{ display:grid; grid-template-columns: 1fr 1fr; gap: 16px; }}
ul {{ margin: 4px 0; padding-left: 18px; }} .checklist > li {{ margin-bottom: 8px; }} .checklist ul {{ list-style: none; padding-left: 4px; }}
.banner {{ background:#fff4d6; border:1px solid #e3c66b; padding:10px 12px; border-radius:6px; font-weight:600; margin-bottom: 14px; }}
.tag {{ font-size:10px; text-transform:uppercase; letter-spacing:.06em; border:1px solid var(--line); border-radius:4px; padding:0 4px; color:var(--muted); }}
tr.preview td {{ color: var(--muted); }}
.stamp {{ font-size: 12px; color: var(--muted); }} code {{ font-size: 11px; }}
@media print {{ body {{ background:#fff }} main {{ padding:0 }} .sheet {{ break-inside: avoid; }} h2 {{ break-after: avoid; }} }}
</style></head><body><main>
{banner}
<header class="cover"><div class="brand">Terrene · Catchment Screen</div>
<h1>{esc(holding_name)}</h1>
<div class="meta">Lead opportunity: {esc(lens_info["label"])} · {len(fields)} fields · Generated {esc(generated)}</div></header>
<p class="headline">{esc(screen["headline"])}</p>
<div>{legend}</div>
<h2>Fields by {esc(lens_info["label"].lower())} tier</h2>
{_map_svg(fields, lens, context)}
<p class="muted">Numbers are each field's rank. {esc(lens_info["purpose"])} Preview opportunity types use early rules and are shown for context; planned types are not yet computed.</p>
<h2>All opportunities at a glance</h2>
<table><thead><tr><th>Opportunity</th>{"".join(f'<th class="num">{TIER_LABELS[t]}</th>' for t in TIER_ORDER)}<th class="num">Strong ha</th></tr></thead><tbody>{overview}</tbody></table>
<h2>Ranked fields</h2>
<table><thead><tr><th class="num">#</th><th>Field</th><th class="num">ha</th><th>{esc(lens_info["label"])}</th><th>Best opportunity</th><th>Why</th></tr></thead><tbody>{rows}</tbody></table>
<h2>Top fields</h2>
{sheets or '<p class="muted">No field reached Strong candidate or Worth a site visit for this opportunity.</p>'}
<h2>Field-visit checklist</h2>
<ul class="checklist">{checklist or '<li class="muted">No outstanding tasks.</li>'}</ul>
<h2>Method, sources and limits</h2>
<p>{esc(screen["limitations"])}</p>
<p>Constraints (SSSI, ancient woodland, existing priority habitat, built-up land) are shared by every opportunity and stop a field being proposed. Missing inputs are listed as tasks and never treated as zero.</p>
{f'<table><thead><tr><th>Dataset</th><th>Publisher</th><th>Retrieved</th><th>Version</th></tr></thead><tbody>{source_rows}</tbody></table>' if source_rows else ''}
<p class="stamp">Reproducibility: {esc(screen["module_version"])} (includes {esc(", ".join(screen["includes"]))}) · configuration {esc(screen["config_signature"])} · assessments {esc(", ".join(f["assessment_id"] for f in fields if f.get("assessment_id")))}</p>
</main></body></html>'''
