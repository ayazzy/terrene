"""Land opportunity screen v1: several improvement opportunities per field.

Builds on ``habitat_opportunity_screen_v1`` (whose accepted thresholds are reused
unchanged for the floodplain meadow opportunity) and adds opportunity types with
their own explicit rules. Constraints, cautions and unknowns are shared across
types: a constraint stops every opportunity for that field. Missing data is
never zero, and no type is blended into a single score.

Opportunity types are a registry, so new ones can be added as new versions.
"""
from __future__ import annotations

from backend.habitat_screen import (
    DEFAULT_CONFIG as HABITAT_CONFIG,
    MODULE_VERSION as HABITAT_MODULE_VERSION,
    TIER_LABELS,
    TIERS,
    _value,
    config_signature,
    screen_field as screen_habitat,
)

MODULE_VERSION = 'land_opportunity_screen_v1'
DEFAULT_LENS = 'nutrient_wetland'

OPPORTUNITY_TYPES = {
    'nutrient_wetland': {
        'label': 'Nutrient-removal wetland',
        'status': 'active',
        'purpose': ('A constructed or restored wetland that intercepts drainage and river water to remove '
                    'nitrogen and phosphorus, the measure nutrient mitigation schemes buy.'),
    },
    'riparian_buffer': {
        'label': 'Riparian buffer strip',
        'status': 'preview',
        'purpose': 'An uncultivated strip along a watercourse that traps soil and nutrients running off the field.',
    },
    'floodplain_meadow': {
        'label': 'Floodplain meadow or wet grassland',
        'status': 'preview',
        'purpose': 'Wet grassland or floodplain meadow habitat creation (habitat_opportunity_screen_v1 rules).',
    },
}

# Named on the roadmap but not computed; shown as planned layers only.
PLANNED_TYPES = {
    'floodplain_reconnection': {'label': 'Floodplain reconnection', 'status': 'planned'},
    'woodland_creation': {'label': 'Woodland creation', 'status': 'planned'},
}

DEFAULT_CONFIG = {
    'nutrient_wetland': {
        'water_strong_m': 50.0,
        'water_moderate_m': 200.0,
        'slope_strong_deg': 2.0,
        'slope_moderate_deg': 5.0,
        'flood_strong_fraction': 0.25,
        'nutrient_source_covers': ('arable',),
        'partial_source_covers': ('grassland',),
        'strong_candidate_min_strong_signals': 3,
        'site_visit_min_points': 3,
    },
    'riparian_buffer': {
        'water_strong_m': 20.0,
        'water_moderate_m': 100.0,
        'cultivated_covers': ('arable',),
        'grazed_covers': ('grassland',),
    },
    'floodplain_meadow': dict(HABITAT_CONFIG),
}


def _signal(signals, variable, value, strength, reason):
    signals.append({'input': variable, 'value': value, 'strength': strength, 'reason': reason})


def _tier(shared, signals, require, min_strong, min_points, strong_summary, low_summary):
    strong = sum(s['strength'] == 'strong' for s in signals)
    points = sum(2 if s['strength'] == 'strong' else 1 for s in signals)
    if shared['constraints']:
        return 'constrained', shared['constraints'][0]['reason'] + ' Not proposed.', points
    if shared['blocked'] or any(v is None for v in require):
        return 'insufficient_evidence', 'Key inputs are unknown; see the field-visit list.', points
    if strong >= min_strong and not shared['cautions']:
        return 'strong_candidate', strong_summary or ' '.join(s['reason'] for s in signals if s['strength'] == 'strong'), points
    if points >= min_points:
        text = ' '.join(s['reason'] for s in signals)
        if shared['cautions']:
            text += ' ' + shared['cautions'][0]['reason']
        return 'worth_a_site_visit', text, points
    return 'low_opportunity', low_summary, points


def _nutrient_wetland(result, shared, cfg):
    signals = []
    water = _value(result, 'hydrology.distance_to_water_m')
    intersects = _value(result, 'hydrology.watercourse_intersection')
    if water is not None:
        if water <= cfg['water_strong_m'] or str(intersects).lower() in ('true', 'yes', 'intersects'):
            _signal(signals, 'hydrology.distance_to_water_m', water, 'strong',
                    f'A watercourse is {water:.0f} m away, so drainage water can be routed through a wetland.')
        elif water <= cfg['water_moderate_m']:
            _signal(signals, 'hydrology.distance_to_water_m', water, 'moderate', f'A watercourse is {water:.0f} m away.')
    slope = _value(result, 'terrain.slope_deg')
    if slope is not None:
        if slope <= cfg['slope_strong_deg']:
            _signal(signals, 'terrain.slope_deg', slope, 'strong', f'Nearly flat (mean slope {slope:.1f}°), so water can pond.')
        elif slope <= cfg['slope_moderate_deg']:
            _signal(signals, 'terrain.slope_deg', slope, 'moderate', f'Gentle slope (mean {slope:.1f}°).')
    flood = shared['flood']
    if flood is not None:
        if flood >= cfg['flood_strong_fraction']:
            _signal(signals, 'flood', flood, 'strong', f'{round(flood * 100)}% of the field is in Flood Zone 2 or 3.')
        elif flood > 0:
            _signal(signals, 'flood', flood, 'moderate', f'{round(flood * 100)}% of the field is in Flood Zone 2 or 3.')
    cover = _value(result, 'land_use.current_cover')
    if cover in cfg['nutrient_source_covers']:
        _signal(signals, 'land_use.current_cover', cover, 'strong',
                'Mapped as arable, so taking it out of cultivation also removes a nutrient source.')
    elif cover in cfg['partial_source_covers']:
        _signal(signals, 'land_use.current_cover', cover, 'moderate', 'Mapped as grassland; check whether it is fertilised.')
    drainage = _value(result, 'soil.drainage_class')
    if drainage is not None and any(t in str(drainage).lower() for t in HABITAT_CONFIG['poorly_drained_terms']):
        _signal(signals, 'soil.drainage_class', drainage, 'strong', f'Soil is mapped as {drainage}.')
    tier, summary, points = _tier(shared, signals, [water, slope], cfg['strong_candidate_min_strong_signals'],
                                  cfg['site_visit_min_points'], None,
                                  'Unlikely to suit a nutrient wetland: too far from water, too steep or outside the floodplain.')
    if tier in ('strong_candidate', 'worth_a_site_visit') and not any(s['input'] == 'hydrology.distance_to_water_m' for s in signals):
        # A nutrient wetland needs water to treat: without a nearby watercourse it is not proposed.
        tier, summary = 'low_opportunity', (f'No watercourse within {cfg["water_moderate_m"]:.0f} m to feed a wetland, '
                                            'so it is not proposed for nutrient removal.')
    if tier in ('strong_candidate', 'worth_a_site_visit') and cover is None:
        summary += ' Current land use is unknown.'
    return tier, summary, points, signals


def _riparian_buffer(result, shared, cfg):
    signals = []
    water = _value(result, 'hydrology.distance_to_water_m')
    cover = _value(result, 'land_use.current_cover')
    share = _value(result, 'hydrology.within_100m_watercourse_fraction')
    if water is not None:
        if water <= cfg['water_strong_m']:
            _signal(signals, 'hydrology.distance_to_water_m', water, 'strong', f'A watercourse runs {water:.0f} m from the field edge or through it.')
        elif water <= cfg['water_moderate_m']:
            _signal(signals, 'hydrology.distance_to_water_m', water, 'moderate', f'A watercourse is {water:.0f} m away.')
    if cover in cfg['cultivated_covers']:
        _signal(signals, 'land_use.current_cover', cover, 'strong', 'Mapped as arable, so run-off carries soil and fertiliser.')
    elif cover in cfg['grazed_covers']:
        _signal(signals, 'land_use.current_cover', cover, 'moderate', 'Mapped as grassland; check for stock access to the bank.')
    if share is not None and share > 0:
        signals.append({'input': 'hydrology.within_100m_watercourse_fraction', 'value': share, 'strength': 'context',
                        'reason': f'{round(share * 100)}% of the field lies within 100 m of a watercourse.'})
    scored = [s for s in signals if s['strength'] != 'context']
    tier, summary, points = _tier(shared, scored, [water, cover], 2, 3, None,
                                  'No watercourse close enough, or not cultivated.')
    return tier, summary, points, signals


def _floodplain_meadow(habitat):
    return habitat['tier'], habitat['summary'], habitat['opportunity_points'], habitat['signals']


def screen_field(result, config=None):
    """Screen one field for every registered opportunity type."""
    cfg = {key: {**DEFAULT_CONFIG[key], **((config or {}).get(key) or {})} for key in DEFAULT_CONFIG}
    habitat = screen_habitat(result, cfg['floodplain_meadow'])
    flood = next((s['value'] for s in habitat['signals'] if s['input'] == 'flood'), None)
    if flood is None and not any(u['input'] == 'flood' for u in habitat['unknowns']):
        flood = 0.0
    shared = {
        'constraints': habitat['constraints'],
        'cautions': habitat['cautions'],
        'blocked': any(u['input'] in ('sssi', 'woodland', 'priority_habitats') for u in habitat['unknowns']),
        'flood': flood,
    }
    unknowns = list(habitat['unknowns'])
    if _value(result, 'land_use.current_cover') is None:
        unknowns.append({'input': 'land_use.current_cover', 'task': 'Record current cropping or grazing on site.'})
    opportunities = {}
    for key, run in (('nutrient_wetland', lambda: _nutrient_wetland(result, shared, cfg['nutrient_wetland'])),
                     ('riparian_buffer', lambda: _riparian_buffer(result, shared, cfg['riparian_buffer'])),
                     ('floodplain_meadow', lambda: _floodplain_meadow(habitat))):
        tier, summary, points, signals = run()
        opportunities[key] = {'type': key, 'label': OPPORTUNITY_TYPES[key]['label'], 'tier': tier,
                              'tier_label': TIER_LABELS[tier], 'summary': summary.strip(),
                              'opportunity_points': points, 'signals': signals}
    order = {tier: i for i, tier in enumerate(TIERS)}
    best = min(opportunities.values(), key=lambda o: (order[o['tier']], -o['opportunity_points']))
    return {'constraints': habitat['constraints'], 'cautions': habitat['cautions'], 'unknowns': unknowns,
            'opportunities': opportunities,
            'best_opportunity': best['type'] if best['tier'] in ('strong_candidate', 'worth_a_site_visit') else None}


def screen_holding(fields, lens=DEFAULT_LENS, config=None):
    if lens not in OPPORTUNITY_TYPES:
        raise ValueError('Unknown opportunity type: ' + str(lens))
    cfg = {key: {**DEFAULT_CONFIG[key], **((config or {}).get(key) or {})} for key in DEFAULT_CONFIG}
    rows = []
    for field in fields:
        assessment = field.get('assessment')
        result = (assessment or {}).get('result')
        base = {'site_id': field['site_id'], 'name': field['name'],
                'geometry': (field.get('site') or {}).get('geometry') or (result or {}).get('geometry'),
                'assessment_id': assessment['id'] if assessment else None,
                'assessment_state': assessment['state'] if assessment else 'not_screened'}
        if not result:
            empty = {k: {'type': k, 'label': v['label'], 'tier': 'insufficient_evidence',
                         'tier_label': TIER_LABELS['insufficient_evidence'], 'summary': 'Not screened yet.',
                         'opportunity_points': 0, 'signals': []} for k, v in OPPORTUNITY_TYPES.items()}
            rows.append({**base, 'area_ha': None, 'synthetic': False, 'constraints': [], 'cautions': [],
                         'unknowns': [{'input': 'assessment', 'task': 'Run the screen for this field.'}],
                         'opportunities': empty, 'best_opportunity': None})
            continue
        rows.append({**base, 'area_ha': result.get('area_ha'),
                     'synthetic': any(f.get('synthetic') for f in result.get('findings', [])),
                     **screen_field(result, cfg)})
    order = {tier: i for i, tier in enumerate(TIERS)}
    rows.sort(key=lambda r: (order[r['opportunities'][lens]['tier']], -r['opportunities'][lens]['opportunity_points'],
                             -(r['area_ha'] or 0), r['name']))
    for i, row in enumerate(rows, 1):
        row['rank'] = i
    summaries = {}
    for key, spec in OPPORTUNITY_TYPES.items():
        counts = {tier: sum(r['opportunities'][key]['tier'] == tier for r in rows) for tier in TIERS}
        area = {tier: round(sum(r['area_ha'] or 0 for r in rows if r['opportunities'][key]['tier'] == tier), 2) for tier in TIERS}
        summaries[key] = {'label': spec['label'], 'purpose': spec['purpose'], 'status': spec['status'],
                          'tier_counts': counts, 'tier_area_ha': area,
                          'headline': (f"{counts['strong_candidate']} of {len(rows)} fields are strong candidates for a "
                                       f"{spec['label'].lower()} ({area['strong_candidate']} ha), and "
                                       f"{counts['worth_a_site_visit']} more are worth a site visit.")}
    return {
        'module_version': MODULE_VERSION,
        'includes': [HABITAT_MODULE_VERSION],
        'lens': lens,
        'config': cfg,
        'config_signature': config_signature(cfg),
        'headline': summaries[lens]['headline'],
        'opportunity_types': summaries,
        'planned_types': PLANNED_TYPES,
        'fields': rows,
        'limitations': ('Desk screen from mapped public data. Tiers show where each improvement looks physically '
                        'plausible and unconstrained. They are not nutrient-removal estimates, statutory metrics, '
                        'surveys, designs or consent decisions. Every unknown is listed as a task, never treated as zero.'),
    }
