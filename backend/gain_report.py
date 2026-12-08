"""Printable Terrene Monitor one-pager: "state of your gain sites" for one council.

Renders a saved ``gain_site_change_check_v1`` council summary. It only formats;
every status, reason and unknown comes from the summary.
"""
from __future__ import annotations

from datetime import datetime, timezone

from backend.catchment_report import esc
from backend.gain_monitor import STATUSES, STATUS_LABELS

COLOURS = {'changed': '#c4553b', 'on_track': '#1f7a5a', 'baseline_recorded': '#5b7fa6', 'cant_tell': '#9aa3ad'}
GROUP_NOTES = {
    'changed': 'Visible change since registration. Visit these first.',
    'on_track': 'No large change seen from satellite. This is not a condition assessment.',
    'baseline_recorded': 'First full growing season after registration captured. Compared from next season.',
    'cant_tell': 'Satellite evidence was not enough to say. The reason is given for each site.',
}


def _headline(summary):
    c, n = summary['counts'], summary['site_count']
    if not n:
        return 'No registered gain sites were found for this council in the register snapshot.'
    parts = [f"{c.get('changed', 0)} {'has' if c.get('changed', 0) == 1 else 'have'} visibly changed and should be visited",
             f"{c.get('on_track', 0)} look on track"]
    if c.get('baseline_recorded'):
        parts.append(f"{c['baseline_recorded']} have a baseline recorded for comparison next season")
    parts.append(f"for {c.get('cant_tell', 0)} Terrene can't tell from satellite")
    return (f"Of {n} registered gain site{'s' if n != 1 else ''}, " + ', '.join(parts[:-1]) + ', and ' + parts[-1] + '.')


def _ndvi(capture):
    stats = (capture or {}).get('stats') or {}
    return None if stats.get('ndvi_median') is None else f"{stats['ndvi_median']:.2f}"


def _early(result):
    note = result.get('early_warning')
    if not note:
        return ''
    return (f'<div class="early"><b>Early warning</b> ({_month(note["from"])} → {_month(note["to"])}): '
            f'{esc(" ".join(note["reasons"]))} <span class="muted">{esc(note["note"])}</span></div>')


def _month(value):
    return datetime.strptime(value[:10], '%Y-%m-%d').strftime('%b %Y')


def render(summary, generated=None, synthetic=False):
    generated = generated or datetime.now(timezone.utc).strftime('%d %B %Y')
    chips = ''.join(f'<span class="chip"><i style="background:{COLOURS[s]}"></i>{STATUS_LABELS[s]} &nbsp;<b>{summary["counts"].get(s, 0)}</b></span>'
                    for s in STATUSES)
    all_approx = bool(summary['results']) and all(r['footprint_precision'] != 'mapped_boundary' for r in summary['results'])
    groups = ''
    for status in STATUSES:
        sites = [r for r in summary['results'] if r['status'] == status]
        if not sites:
            continue
        rows = ''
        for r in sites:
            b, l = r.get('baseline'), r.get('latest')
            compared_ok = b and l and _ndvi(b) and _ndvi(l) and b['observation_time'][:4] < l['observation_time'][:4]
            compared = (f"{_month(b['observation_time'])} → {_month(l['observation_time'])}"
                        f"<div class=muted>NDVI {_ndvi(b)} → {_ndvi(l)}</div>") if compared_ok else '<span class=muted>–</span>'
            approx = '' if r['footprint_precision'] == 'mapped_boundary' or all_approx else ' <span class="tag" title="Checked a circle of the registered area around the registered point">approx. area</span>'
            rows += (f'<tr><td><b>{esc(r["reference"])}</b>{approx}<div class=muted>{esc(r.get("registered") or "date unknown")}</div></td>'
                     f'<td class="num">{"" if r.get("area_ha") is None else r["area_ha"]}</td>'
                     f'<td>{compared}</td><td>{"".join("<div>" + esc(x) + "</div>" for x in r["reasons"])}{_early(r)}</td></tr>')
        groups += (f'<h2><span class="dot" style="background:{COLOURS[status]}"></span>{STATUS_LABELS[status]} '
                   f'<small>{len(sites)}</small></h2><p class="muted">{GROUP_NOTES[status]}</p>'
                   f'<table><thead><tr><th>Site</th><th class="num">ha</th><th>Compared</th><th>What we saw</th></tr></thead>'
                   f'<tbody>{rows}</tbody></table>')
    register = summary.get('register') or {}
    source = register.get('source') or {}
    banner = ('<div class="banner">ILLUSTRATIVE EXAMPLE: these sites and images are synthetic, made to demonstrate the report. '
              'They are not real gain sites and nothing here describes real land.</div>' if synthetic else '')
    cfg = summary.get('config') or {}
    return f'''<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><title>Terrene Monitor · {esc(summary["lpa"])}</title>
<style>
@page {{ size: A4; margin: 14mm 13mm; }}
:root {{ --ink:#1b2a24; --muted:#5d6b64; --line:#d8d3c6; --paper:#fbfaf6; --brand:#1f7a5a; }}
* {{ box-sizing:border-box }}
body {{ font: 13px/1.45 "Inter", "Helvetica Neue", Arial, sans-serif; color:var(--ink); background:var(--paper); margin:0; }}
main {{ max-width: 900px; margin: 0 auto; padding: 28px 26px 48px; }}
header.cover {{ border-bottom: 3px solid var(--brand); padding-bottom: 14px; margin-bottom: 14px; }}
.brand {{ font-weight:700; letter-spacing:.18em; text-transform:uppercase; color:var(--brand); font-size:12px; }}
h1 {{ font-size: 26px; margin: 4px 0 2px; }}
h2 {{ font-size: 16px; margin: 20px 0 2px; }} h2 small {{ color:var(--muted); font-weight:400; }}
.meta, .muted {{ color: var(--muted); }}
.headline {{ font-size: 17px; font-weight: 600; margin: 12px 0 8px; }}
.chip {{ display:inline-flex; align-items:center; margin: 0 16px 4px 0; }}
.chip i, .dot {{ display:inline-block; width:12px; height:12px; border-radius:3px; margin-right:6px; vertical-align:-1px; }}
table {{ width:100%; border-collapse: collapse; margin: 4px 0 8px; font-size: 12.5px; }}
th, td {{ text-align:left; padding: 5px 7px; border-bottom: 1px solid var(--line); vertical-align: top; }}
th {{ font-size: 11px; text-transform: uppercase; letter-spacing: .04em; color: var(--muted); }}
td.num, th.num {{ text-align:right; font-variant-numeric: tabular-nums; }}
.tag {{ font-size:9.5px; text-transform:uppercase; letter-spacing:.05em; border:1px solid var(--line); border-radius:4px; padding:0 4px; color:var(--muted); margin-left:4px; }}
.box {{ border:1px solid var(--line); border-radius:8px; background:#fff; padding:10px 14px; margin-top:16px; }}
.box ul {{ margin: 4px 0; padding-left: 18px; }}
.banner {{ background:#fff4d6; border:1px solid #e3c66b; padding:9px 12px; border-radius:6px; font-weight:600; margin-bottom: 12px; }}
.early {{ margin-top:4px; padding:4px 7px; background:#fff4d6; border-left:3px solid #e3a33b; border-radius:3px; }}
.stamp {{ font-size: 11px; color: var(--muted); margin-top: 10px; }}
@media print {{ body {{ background:#fff }} main {{ padding:0 }} tr {{ break-inside: avoid; }} h2 {{ break-after: avoid; }} }}
</style></head><body><main>
{banner}
<header class="cover"><div class="brand">Terrene · Monitor</div>
<h1>State of your gain sites: {esc(summary["lpa"])}</h1>
<div class="meta">{summary["site_count"]} registered biodiversity gain sites · latest growing season {esc(summary.get("latest_season"))}{" · areas approximated from the register's point and area" if all_approx else ""} · generated {esc(generated)}</div></header>
<p class="headline">{esc(_headline(summary))}</p>
<div>{chips}</div>
{groups}
<div class="box"><b>What this check can and can't tell you</b><ul>
<li>Each site is compared between a cloud-free Sentinel-2 image from the first full growing season after registration (May to September) and one from the latest season, at 10 m resolution. Sites whose first full season is the latest one have their baseline recorded and are compared from next season.</li>
<li>It flags ploughing, building, clearance and large changes in open water. It does not judge habitat condition or species, and it does not yet detect scrub encroachment or slow change.</li>
<li>Sites under {esc(cfg.get("min_area_ha", 0.5))} ha, and sites where either image is too cloudy, are reported as "can't tell", never as on track.</li>
<li>The public register gives a point and an area, not a vector boundary. Where areas are approximate, Terrene checked a circle of the registered area around that point. With your site boundaries, the check uses the real outline.</li>
<li>A flag is a reason to visit, not a finding of breach.</li></ul></div>
<p class="stamp">Sources: {esc(source.get("name", "Biodiversity gain site register"))} ({esc(source.get("publisher", "Natural England"))}, {esc(source.get("licence", "OGL"))}), snapshot {esc(register.get("retrieved"))}, file sha256 {esc(((register.get("source_file") or {}).get("sha256") or "")[:16])}; Copernicus Sentinel-2 Level-2A via Element 84 Earth Search. {esc(source.get("attribution", ""))}<br>
Reproducibility: {esc(summary["module_version"])} · configuration {esc(summary.get("config_signature"))}. Every image used is retained with its scene ID and checksums.</p>
</main></body></html>'''
