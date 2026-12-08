"""Habitat opportunity screen v1: deterministic tiers from saved results."""
from backend.habitat_screen import screen_field, screen_holding, MODULE_VERSION


def overlay(key, fraction, coverage='covered'):
    return {'key': key, 'coverage': coverage, 'measured': None if coverage != 'covered' else fraction,
            'fraction': None if coverage != 'covered' else fraction}


def state(**values):
    normalized, selected = {}, {}
    for i, (variable, value) in enumerate(values.items()):
        variable = variable.replace('__', '.')
        domain, name = variable.split('.', 1)
        normalized.setdefault(domain, {})[name] = [{'id': f'o{i}', 'value': value}]
        selected[variable] = f'o{i}'
    return {'normalized': normalized, 'selected': selected, 'derived': {}}


def result(sssi=0.0, woodland=0.0, phi=0.0, flood=0.0, area=5.0, **env):
    env.setdefault('land_use__developed_fraction', 0.0)
    return {'area_ha': area,
            'findings': [overlay('sssi', sssi), overlay('woodland', woodland), overlay('woodland_revised', woodland),
                         overlay('priority_habitats', phi), overlay('flood', flood)],
            'environmental_state': state(**env)}


def test_flat_floodplain_field_by_water_is_a_strong_candidate():
    r = screen_field(result(flood=0.8, terrain__slope_deg=0.9, hydrology__distance_to_water_m=40))
    assert r['tier'] == 'strong_candidate'
    assert {s['input'] for s in r['signals'] if s['strength'] == 'strong'} == {'terrain.slope_deg', 'hydrology.distance_to_water_m', 'flood'}
    assert any(u['input'] == 'soil.drainage_class' for u in r['unknowns'])


def test_sssi_overlap_above_threshold_constrains_regardless_of_signals():
    r = screen_field(result(sssi=0.4, flood=1, terrain__slope_deg=0.5, hydrology__distance_to_water_m=10))
    assert r['tier'] == 'constrained' and r['constraints'][0]['input'] == 'sssi'


def test_existing_priority_habitat_is_not_proposed_for_conversion():
    r = screen_field(result(phi=0.9, flood=1, terrain__slope_deg=0.5, hydrology__distance_to_water_m=10))
    assert r['tier'] == 'constrained' and 'priority habitat' in r['summary']


def test_small_overlap_is_a_caution_that_caps_the_tier():
    r = screen_field(result(sssi=0.05, flood=0.8, terrain__slope_deg=0.9, hydrology__distance_to_water_m=40))
    assert r['tier'] == 'worth_a_site_visit' and r['cautions']


def test_missing_core_inputs_are_insufficient_evidence_not_zero():
    r = screen_field(result(flood=0.0))
    assert r['tier'] == 'insufficient_evidence'
    missing = {u['input'] for u in r['unknowns']}
    assert {'terrain.slope_deg', 'hydrology.distance_to_water_m'} <= missing


def test_uncovered_constraint_layer_blocks_a_ranking():
    findings = result(terrain__slope_deg=0.5, hydrology__distance_to_water_m=10, flood=1)
    findings['findings'][0] = overlay('sssi', None, coverage='unknown')
    r = screen_field(findings)
    assert r['tier'] == 'insufficient_evidence'


def test_steep_dry_field_is_low_opportunity():
    r = screen_field(result(terrain__slope_deg=9, hydrology__distance_to_water_m=2000))
    assert r['tier'] == 'low_opportunity'


def test_poorly_drained_soil_adds_a_strong_signal():
    r = screen_field(result(terrain__slope_deg=4, hydrology__distance_to_water_m=2000, soil__drainage_class='Impeded drainage'))
    assert any(s['input'] == 'soil.drainage_class' and s['strength'] == 'strong' for s in r['signals'])
    assert r['tier'] == 'worth_a_site_visit'


def test_holding_ranks_by_tier_then_points_then_area_with_headline():
    fields = [
        {'site_id': 'a', 'name': 'Steep', 'assessment': {'id': '1', 'state': 'completed', 'result': result(terrain__slope_deg=9, hydrology__distance_to_water_m=2000)}},
        {'site_id': 'b', 'name': 'Wet meadow', 'assessment': {'id': '2', 'state': 'completed', 'result': result(area=12, flood=0.5, terrain__slope_deg=0.5, hydrology__distance_to_water_m=20)}},
        {'site_id': 'c', 'name': 'SSSI', 'assessment': {'id': '3', 'state': 'completed', 'result': result(sssi=1)}},
        {'site_id': 'd', 'name': 'Unscreened', 'assessment': None},
    ]
    out = screen_holding(fields)
    assert out['module_version'] == MODULE_VERSION
    assert [f['name'] for f in out['fields']] == ['Wet meadow', 'Steep', 'SSSI', 'Unscreened']
    assert [f['rank'] for f in out['fields']] == [1, 2, 3, 4]
    assert out['tier_counts']['strong_candidate'] == 1 and out['tier_area_ha']['strong_candidate'] == 12
    assert out['headline'].startswith('1 of 4 fields are strong candidates, covering 12 ha, of which 6.0 ha is mapped floodplain.')
    assert screen_holding(fields)['config_signature'] == out['config_signature']
