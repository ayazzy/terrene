"""Land opportunity screen v1 and the Catchment Screen report."""
import pytest

from backend.catchment_report import render
from backend.land_opportunities import MODULE_VERSION, screen_field, screen_holding
from tests.test_habitat_screen import result


def test_arable_floodplain_field_by_water_is_a_strong_nutrient_wetland():
    r = screen_field(result(flood=0.7, terrain__slope_deg=1, hydrology__distance_to_water_m=30, land_use__current_cover='arable'))
    assert r['opportunities']['nutrient_wetland']['tier'] == 'strong_candidate'
    assert r['best_opportunity'] == 'nutrient_wetland'


def test_no_nearby_water_is_never_proposed_for_a_nutrient_wetland():
    r = screen_field(result(flood=0.0, terrain__slope_deg=1, hydrology__distance_to_water_m=900, land_use__current_cover='arable'))
    assert r['opportunities']['nutrient_wetland']['tier'] == 'low_opportunity'


def test_constraint_stops_every_opportunity():
    r = screen_field(result(sssi=0.5, flood=1, terrain__slope_deg=1, hydrology__distance_to_water_m=10, land_use__current_cover='arable'))
    assert {o['tier'] for o in r['opportunities'].values()} == {'constrained'} and r['best_opportunity'] is None


def test_unknown_inputs_stay_unknown_and_become_tasks():
    r = screen_field(result(flood=0.5))
    assert r['opportunities']['nutrient_wetland']['tier'] == 'insufficient_evidence'
    assert {'terrain.slope_deg', 'land_use.current_cover'} <= {u['input'] for u in r['unknowns']}


def test_arable_field_beside_a_stream_is_a_riparian_buffer_candidate():
    r = screen_field(result(terrain__slope_deg=6, hydrology__distance_to_water_m=5, land_use__current_cover='arable'))
    assert r['opportunities']['riparian_buffer']['tier'] == 'strong_candidate'


def test_holding_ranks_by_chosen_lens_and_renders_a_labelled_report():
    def f(i, **kw):
        return {'site_id': str(i), 'name': f'F{i}', 'assessment': {'id': f'a{i}', 'state': 'completed', 'result': result(**kw)}}
    fields = [f(1, terrain__slope_deg=6, hydrology__distance_to_water_m=5, land_use__current_cover='arable'),
              f(2, flood=0.7, terrain__slope_deg=1, hydrology__distance_to_water_m=30, land_use__current_cover='arable')]
    wet = screen_holding(fields)
    assert wet['module_version'] == MODULE_VERSION and wet['lens'] == 'nutrient_wetland'
    assert [r['name'] for r in wet['fields']] == ['F2', 'F1']
    assert [r['name'] for r in screen_holding(fields, 'riparian_buffer')['fields']][0] == 'F1'
    with pytest.raises(ValueError):
        screen_holding(fields, 'unknown_type')
    page = render('Test holding', wet, [{'dataset': 'X', 'publisher': 'Y', 'retrieved': '2026-12-08', 'dataset_version': 'v1'}])
    assert 'Terrene · Catchment Screen' in page and 'Field-visit checklist' in page and 'Preview' in page
    assert 'ILLUSTRATIVE EXAMPLE' not in page  # fixtures are not flagged synthetic
