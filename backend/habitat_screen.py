"""Habitat opportunity screen v1: deterministic tiers for many fields.

A Terrene Reasoning module that reads one saved, immutable assessment per field
(its overlay findings and environmental state) and reports, separately:

- hard constraints that stop a field being proposed for habitat creation;
- cautions that need a specialist's look but do not stop the field;
- opportunity signals for wetland or wet-grassland creation;
- unknowns, each phrased as a field-visit or data task.

It never blends these into one score, never treats missing data as zero, and
does not change the wetland model or any saved assessment. Tier thresholds are
explicit configuration and are part of the module version.
"""
from __future__ import annotations

import hashlib
import json

MODULE_VERSION = 'habitat_opportunity_screen_v1'

TIERS = ('strong_candidate', 'worth_a_site_visit', 'low_opportunity', 'constrained', 'insufficient_evidence')
TIER_LABELS = {
    'strong_candidate': 'Strong candidate',
    'worth_a_site_visit': 'Worth a site visit',
    'low_opportunity': 'Low opportunity',
    'constrained': 'Constrained',
    'insufficient_evidence': 'Not enough evidence',
}

DEFAULT_CONFIG = {
    # Hard constraints: share of the field (0-1) above which the field is constrained.
    'sssi_constrained_fraction': 0.1,
    'ancient_woodland_constrained_fraction': 0.1,
    'priority_habitat_constrained_fraction': 0.5,
    'built_up_constrained_fraction': 0.5,
    # Signals.
    'slope_strong_deg': 2.0,
    'slope_moderate_deg': 5.0,
    'water_strong_m': 100.0,
    'water_moderate_m': 500.0,
    'flood_strong_fraction': 0.25,
    'poorly_drained_terms': ('poor', 'impeded', 'waterlogged', 'wet'),
    # Tiering.
    'strong_candidate_min_strong_signals': 2,
    'site_visit_min_points': 2,
    'min_known_core_signals': 2,
}


def config_signature(config):
    return hashlib.sha256(json.dumps(config, sort_keys=True, default=list).encode()).hexdigest()[:16]


def _finding(result, key):
    return next((f for f in result.get('findings', []) if f.get('key') == key), None)


def _fraction(finding):
    """Share of the field overlapped by a covered overlay; None when unknown."""
    if not finding or finding.get('coverage') != 'covered' or finding.get('measured') is None:
        return None
    if finding.get('fraction') is not None:
        return max(0.0, min(1.0, float(finding['fraction'])))
    return None


def _observation(result, variable):
    """Selected value for a variable from the saved environmental state, or None."""
    state = result.get('environmental_state') or {}
    derived = (state.get('derived') or {}).get(variable)
    if derived and derived.get('value') is not None:
        return derived
    domain, name = variable.split('.', 1)
    selected = (state.get('selected') or {}).get(variable)
    for obs in (state.get('normalized') or {}).get(domain, {}).get(name, []):
        if obs.get('id') == selected and obs.get('value') is not None:
            return obs
    return None


def _value(result, variable):
    obs = _observation(result, variable)
    return None if obs is None else obs['value']


def _pct(value):
    return f'{round(value * 100):d}%'


def screen_field(result, config=None):
    """Screen one field from its saved assessment result."""
    cfg = {**DEFAULT_CONFIG, **(config or {})}
    constraints, cautions, signals, unknowns = [], [], [], []

    def overlay(key, label, threshold, unknown_task):
        fraction = _fraction(_finding(result, key))
        if fraction is None:
            unknowns.append({'input': key, 'task': unknown_task})
        elif fraction > threshold:
            constraints.append({'input': key, 'value': fraction,
                                'reason': f'{_pct(fraction)} of the field is {label}.'})
        elif fraction > 0:
            cautions.append({'input': key, 'value': fraction,
                             'reason': f'{_pct(fraction)} of the field is {label}; ask an ecologist about consents and buffers.'})
        return fraction

    overlay('sssi', 'inside a Site of Special Scientific Interest', cfg['sssi_constrained_fraction'],
            'Check Natural England SSSI mapping for this field; it was not covered by the imported data.')
    woodland = [f for f in (_fraction(_finding(result, 'woodland_revised')), _fraction(_finding(result, 'woodland'))) if f is not None]
    if not woodland:
        unknowns.append({'input': 'woodland', 'task': 'Check the ancient woodland inventory for this field.'})
    else:
        fraction = max(woodland)
        if fraction > cfg['ancient_woodland_constrained_fraction']:
            constraints.append({'input': 'woodland', 'value': fraction, 'reason': f'{_pct(fraction)} of the field is mapped ancient woodland, which is irreplaceable.'})
        elif fraction > 0:
            cautions.append({'input': 'woodland', 'value': fraction, 'reason': f'{_pct(fraction)} of the field is mapped ancient woodland; keep it out of any habitat change.'})
    overlay('priority_habitats', 'already mapped priority habitat', cfg['priority_habitat_constrained_fraction'],
            'Survey existing habitat on site; priority habitat mapping did not cover this field.')

    built = _value(result, 'land_use.developed_fraction')
    if built is None:
        unknowns.append({'input': 'land_use.developed_fraction', 'task': 'Confirm current land use and any buildings or hard standing on site.'})
    elif built > cfg['built_up_constrained_fraction']:
        constraints.append({'input': 'land_use.developed_fraction', 'value': built, 'reason': f'{_pct(built)} of the field is mapped as built-up.'})
    elif built > 0.05:
        cautions.append({'input': 'land_use.developed_fraction', 'value': built, 'reason': f'{_pct(built)} of the field is mapped as built-up; check what is there.'})

    core_known = 0
    slope = _value(result, 'terrain.slope_deg')
    if slope is None:
        unknowns.append({'input': 'terrain.slope_deg', 'task': 'Terrain was not available; check gradient on site or load LiDAR for this area.'})
    else:
        core_known += 1
        if slope <= cfg['slope_strong_deg']:
            signals.append({'input': 'terrain.slope_deg', 'value': slope, 'strength': 'strong', 'reason': f'Nearly flat (mean slope {slope:.1f}°), so water can be held.'})
        elif slope <= cfg['slope_moderate_deg']:
            signals.append({'input': 'terrain.slope_deg', 'value': slope, 'strength': 'moderate', 'reason': f'Gentle slope (mean {slope:.1f}°).'})

    water = _value(result, 'hydrology.distance_to_water_m')
    if water is None:
        unknowns.append({'input': 'hydrology.distance_to_water_m', 'task': 'Map ditches, drains and watercourses on and near the field.'})
    else:
        core_known += 1
        if water <= cfg['water_strong_m']:
            signals.append({'input': 'hydrology.distance_to_water_m', 'value': water, 'strength': 'strong', 'reason': f'A mapped watercourse is {water:.0f} m away.'})
        elif water <= cfg['water_moderate_m']:
            signals.append({'input': 'hydrology.distance_to_water_m', 'value': water, 'strength': 'moderate', 'reason': f'Nearest mapped watercourse is {water:.0f} m away.'})

    flood = _fraction(_finding(result, 'flood'))
    if flood is None:
        flood = _value(result, 'hydrology.mapped_flood_extent_fraction')
    if flood is None:
        unknowns.append({'input': 'flood', 'task': 'Flood zone data did not cover this field; check the EA Flood Map for Planning.'})
    else:
        core_known += 1
        if flood >= cfg['flood_strong_fraction']:
            signals.append({'input': 'flood', 'value': flood, 'strength': 'strong', 'reason': f'{_pct(flood)} of the field is in Flood Zone 2 or 3 (floodplain).'})
        elif flood > 0:
            signals.append({'input': 'flood', 'value': flood, 'strength': 'moderate', 'reason': f'{_pct(flood)} of the field is in Flood Zone 2 or 3.'})

    drainage = _value(result, 'soil.drainage_class')
    if drainage is None:
        unknowns.append({'input': 'soil.drainage_class', 'task': 'Soil drainage is unknown; dig a soil pit or auger to check for gleying and waterlogging.'})
    elif any(term in str(drainage).lower() for term in cfg['poorly_drained_terms']):
        signals.append({'input': 'soil.drainage_class', 'value': drainage, 'strength': 'strong', 'reason': f'Soil is mapped as {drainage}, so it holds water.'})

    strong = sum(s['strength'] == 'strong' for s in signals)
    points = sum(2 if s['strength'] == 'strong' else 1 for s in signals)
    constraint_inputs_unknown = any(u['input'] in ('sssi', 'woodland', 'priority_habitats') for u in unknowns)

    if constraints:
        tier = 'constrained'
        summary = constraints[0]['reason'] + ' Not proposed for habitat creation.'
    elif constraint_inputs_unknown or core_known < cfg['min_known_core_signals']:
        tier = 'insufficient_evidence'
        summary = 'Too much is unknown to rank this field: ' + '; '.join(u['task'].rstrip('.') for u in unknowns[:2]) + '.'
    elif strong >= cfg['strong_candidate_min_strong_signals'] and not cautions:
        tier = 'strong_candidate'
        summary = ' '.join(s['reason'] for s in signals if s['strength'] == 'strong')
    elif points >= cfg['site_visit_min_points']:
        tier = 'worth_a_site_visit'
        summary = ' '.join(s['reason'] for s in signals) + (' ' + cautions[0]['reason'] if cautions else '')
    else:
        tier = 'low_opportunity'
        summary = 'Few signs that this field would hold water: ' + (' '.join(s['reason'] for s in signals) or 'steeper, further from water or outside the floodplain.')

    return {
        'tier': tier,
        'tier_label': TIER_LABELS[tier],
        'summary': summary.strip(),
        'opportunity_points': points,
        'constraints': constraints,
        'cautions': cautions,
        'signals': signals,
        'unknowns': unknowns,
    }


def screen_holding(fields, config=None):
    """Rank fields: tier order, then opportunity points, then area.

    ``fields`` is a list of dicts with site_id, name and assessment (the saved
    assessment row, or None when not yet screened).
    """
    cfg = {**DEFAULT_CONFIG, **(config or {})}
    rows = []
    for field in fields:
        assessment = field.get('assessment')
        base = {'site_id': field['site_id'], 'name': field['name'],
                'assessment_id': assessment['id'] if assessment else None,
                'assessment_state': assessment['state'] if assessment else 'not_screened'}
        result = (assessment or {}).get('result')
        if not result:
            rows.append({**base, 'area_ha': None, 'tier': 'insufficient_evidence',
                         'tier_label': TIER_LABELS['insufficient_evidence'],
                         'summary': 'This field has not been screened yet.', 'opportunity_points': 0,
                         'constraints': [], 'cautions': [], 'signals': [],
                         'unknowns': [{'input': 'assessment', 'task': 'Run the screen for this field.'}]})
            continue
        rows.append({**base, 'area_ha': result.get('area_ha'), 'synthetic': any(f.get('synthetic') for f in result.get('findings', [])),
                     **screen_field(result, cfg)})
    order = {tier: i for i, tier in enumerate(TIERS)}
    rows.sort(key=lambda r: (order[r['tier']], -r['opportunity_points'], -(r['area_ha'] or 0), r['name']))
    for i, row in enumerate(rows, 1):
        row['rank'] = i
    counts = {tier: sum(r['tier'] == tier for r in rows) for tier in TIERS}
    area = {tier: round(sum(r['area_ha'] or 0 for r in rows if r['tier'] == tier), 2) for tier in TIERS}
    strong_rows = [r for r in rows if r['tier'] == 'strong_candidate']
    floodplain_ha = round(sum((r['area_ha'] or 0) * next((s['value'] for s in r['signals'] if s['input'] == 'flood'), 0) for r in strong_rows), 2)
    total = len(rows)
    headline = (f"{counts['strong_candidate']} of {total} fields are strong candidates, covering {area['strong_candidate']} ha"
                + (f", of which {floodplain_ha} ha is mapped floodplain" if floodplain_ha else '') + '. '
                + f"{counts['worth_a_site_visit']} more are worth a site visit, {counts['constrained']} are constrained "
                + f"and {counts['insufficient_evidence']} need more evidence.")
    return {
        'module_version': MODULE_VERSION,
        'config': cfg,
        'config_signature': config_signature(cfg),
        'headline': headline,
        'tier_counts': counts,
        'tier_area_ha': area,
        'fields': rows,
        'limitations': ('Desk screen from mapped public data. Tiers rank where habitat creation looks physically plausible '
                        'and unconstrained; they are not a statutory biodiversity metric, a habitat survey, a hydrological '
                        'design or a consent decision. Every unknown is listed as a task, never treated as zero.'),
    }
