import json
from datetime import date

import pytest
from shapely.geometry import mapping

from backend import gain_monitor, gain_register, gain_report
from scripts.render_demo_gain_report import FakeSatellite, build, scene

ROW = {'BGS Reference': 'BGS-123456001', 'LPA': 'Somerset LPA', 'Latitude': '50.91884',
       'Longitude': '-3.15511', 'Site Area (ha)': '7.95', 'Published to BGS Register': '01/07/2025'}


def site(**changes):
    return gain_register.parse_row({**ROW, **changes})


def test_register_rows_normalize_and_bad_rows_are_kept_as_rejections():
    rows = [ROW, {**ROW, 'BGS Reference': 'nope'}, {**ROW, 'Latitude': '40.0'}, ROW,
            {**ROW, 'BGS Reference': 'BGS-123456002', 'Published to BGS Register': 'yesterday'}]
    snap = gain_register.snapshot(json.dumps(rows), 'register.json', retrieved='2026-12-08')
    assert snap['site_count'] == 1 and snap['sites'][0] == {
        'reference': 'BGS-123456001', 'lpa': 'Somerset LPA', 'responsible_body': None,
        'latitude': 50.91884, 'longitude': -3.15511, 'area_ha': 7.95, 'registered': '2025-07-01',
        'works_start': None, 'habitats': None, 'boundary': None}
    assert [r['reason'] for r in snap['rejected']] == [
        'invalid_reference', 'location_outside_england', 'duplicate_reference', 'invalid_date']
    assert len(snap['source_file']['sha256']) == 64 and snap['source']['licence'].startswith('Open Government')


def test_csv_and_geojson_exports_are_read():
    csv_text = 'Gain site reference,Local planning authority,lat,lon,Area (ha)\nBGS-100000001,Leeds,53.8,-1.55,3\n'
    assert gain_register.snapshot(csv_text, 'r.csv')['sites'][0]['lpa'] == 'Leeds'
    square = {'type': 'Polygon', 'coordinates': [[[-1.55, 53.8], [-1.54, 53.8], [-1.54, 53.81], [-1.55, 53.81], [-1.55, 53.8]]]}
    collection = {'type': 'FeatureCollection', 'features': [
        {'type': 'Feature', 'geometry': square, 'properties': {'reference': 'BGS-100000002', 'lpa': 'Leeds', 'area_ha': 70}}]}
    parsed = gain_register.snapshot(json.dumps(collection), 'r.geojson')['sites'][0]
    assert parsed['boundary']['type'] == 'Polygon'
    assert gain_register.footprint(parsed)[1] == 'mapped_boundary'


def test_footprint_without_boundary_is_an_approximate_circle_of_registered_area():
    geometry, precision = gain_register.footprint(site())
    assert precision == 'approximate_circle_from_point_and_area'
    from shapely.ops import transform
    area_ha = transform(gain_register.TO_BNG, geometry).area / 10_000
    assert area_ha == pytest.approx(7.95, rel=0.01)
    assert gain_register.footprint(site(**{'Site Area (ha)': ''}))[0] is None


def test_councils_rank_by_site_count():
    rows = [ROW, {**ROW, 'BGS Reference': 'BGS-123456002', 'LPA': 'Leeds'}, {**ROW, 'BGS Reference': 'BGS-123456003', 'LPA': 'Leeds'}]
    ranked = gain_register.councils(gain_register.snapshot(json.dumps(rows), 'r.json'))
    assert [(c['lpa'], c['sites']) for c in ranked] == [('Leeds', 2), ('Somerset LPA', 1)]


def stats(surface, seed=1):
    area = mapping(gain_register.footprint(site())[0])
    windows = scene(area, seed=seed, **surface)
    return gain_monitor.season_stats(windows['red_window'], windows['nir_window'], windows['scl_window'], area)


def test_season_stats_separate_cloud_from_clear_ground_and_measure_ndvi():
    clear = stats({'ndvi': 0.7})
    assert clear['clear_fraction'] == 1 and clear['ndvi_median'] == pytest.approx(0.7, abs=0.03)
    cloudy = stats({'ndvi': 0.7, 'cloud': 0.6})
    assert 0.25 < cloudy['clear_fraction'] < 0.55 and cloudy['cloud_or_shadow_share'] > 0.4
    # Cloud is excluded, not counted as low vegetation.
    assert cloudy['ndvi_median'] == pytest.approx(0.7, abs=0.03)
    wet = stats({'ndvi': 0.7, 'water': 0.4})
    assert wet['water_share'] == pytest.approx(0.4, abs=0.08)


def capture(year, surface):
    return {'scene_id': f'S2B_T31UCU_{year}0710T110619_L2A', 'observation_time': f'{year}-07-10T11:06:19Z',
            'stats': stats(surface)}


@pytest.mark.parametrize('before,after,status,signal', [
    ({'ndvi': 0.72}, {'ndvi': 0.74}, 'on_track', None),
    ({'ndvi': 0.72}, {'ndvi': 0.15, 'bare': 0.6}, 'changed', 'vegetation_loss'),
    ({'ndvi': 0.7, 'water': 0.4}, {'ndvi': 0.7}, 'changed', 'water_loss'),
    ({'ndvi': 0.7}, {'ndvi': 0.7, 'cloud': 0.7}, 'cant_tell', None),
])
def test_change_check_rules(before, after, status, signal):
    result = gain_monitor.check_site(site(), capture(2025, before), capture(2026, after))
    assert result['status'] == status
    assert (signal in result['signals']) if signal else not result['signals']
    assert result['reasons'] and result['module_version'] == 'gain_site_change_check_v2'
    assert any('map image' in u for u in result['unknowns'])


def test_small_unlocated_and_same_season_sites_are_cant_tell_never_on_track():
    small = gain_monitor.check_site(site(**{'Site Area (ha)': '0.4'}), capture(2025, {'ndvi': .7}), capture(2026, {'ndvi': .7}))
    assert small['status'] == 'cant_tell' and '0.5 ha' in small['reasons'][0]
    first = capture(2026, {'ndvi': .7})
    same = gain_monitor.check_site(site(), first, first)
    assert same['status'] == 'baseline_recorded' and '2027' in same['reasons'][0]
    cloudy_first = capture(2026, {'ndvi': .7, 'cloud': .8})
    assert gain_monitor.check_site(site(), cloudy_first, cloudy_first)['status'] == 'cant_tell'
    missing = gain_monitor.check_site(site(), None, capture(2026, {'ndvi': .7}))
    assert missing['status'] == 'cant_tell'


def test_baseline_is_the_first_full_growing_season_after_registration():
    assert gain_monitor.baseline_year({'registered': '2024-04-30'}) == 2024
    assert gain_monitor.baseline_year({'registered': '2024-05-01'}) == 2025
    assert gain_monitor.baseline_year({'registered': '2024-12-20'}) == 2025
    assert gain_monitor.baseline_year({'registered': None, 'works_start': '2023-02-01'}) == 2023
    assert gain_monitor.baseline_year({}) is None


def test_latest_season_rolls_over_after_september():
    assert gain_monitor.latest_season_year(date(2026, 9, 30)) == 2025
    assert gain_monitor.latest_season_year(date(2026, 10, 1)) == 2026


def test_capture_selection_skips_cloudy_scenes_and_records_every_attempt():
    s = site()
    fake = FakeSatellite({s['reference']: {'site': s, 'seasons': {2025: [{'ndvi': .7, 'cloud': .8, 'hint': 0}, {'ndvi': .7, 'hint': .1}]}}})
    chosen = gain_monitor.capture_season('org', s, 2025, discover=fake.discover, acquire=fake.acquire,
                                         read_artifact=fake.read_artifact)
    assert chosen['usable'] and len(chosen['attempts']) == 2 and chosen['scene_id'].endswith('0711T110619_L2A')
    cloudy = FakeSatellite({s['reference']: {'site': s, 'seasons': {2025: [{'ndvi': .7, 'cloud': .8}]}}})
    kept = gain_monitor.capture_season('org', s, 2025, discover=cloudy.discover, acquire=cloudy.acquire,
                                       read_artifact=cloudy.read_artifact)
    assert kept['usable'] is False and kept['stats']['clear_fraction'] < 0.7


def test_demo_council_run_and_report():
    summary = build()
    assert summary['counts'] == {'changed': 3, 'on_track': 5, 'baseline_recorded': 4, 'cant_tell': 4}
    waiting = next(r for r in summary['results'] if r['reference'] == 'BGS-99000016')
    assert waiting['status'] == 'cant_tell' and '2027' in waiting['reasons'][0]
    assert summary['results'][0]['status'] == 'changed'
    page = gain_report.render(summary, generated='8 December 2026', synthetic=True)
    assert 'ILLUSTRATIVE EXAMPLE' in page and 'State of your gain sites' in page
    assert 'gain_site_change_check_v2' in page and 'Baseline recorded' in page and summary['config_signature'] in page
    assert page.count('BGS-99000') == 16


def test_early_warning_is_a_note_not_a_status():
    pre, base = capture(2025, {'ndvi': 0.74}), capture(2026, {'ndvi': 0.2, 'bare': 0.6})
    note = gain_monitor.early_warning(pre, base)
    assert note['version'] == 'pre_baseline_change_note_v1' and 'vegetation_loss' in note['signals']
    assert gain_monitor.early_warning(pre, capture(2026, {'ndvi': 0.75})) is None
    assert gain_monitor.early_warning(None, base) is None
    summary = build()
    flagged = [r for r in summary['results'] if r.get('early_warning')]
    assert [r['reference'] for r in flagged] == ['BGS-99000013'] and flagged[0]['status'] == 'baseline_recorded'
    assert 'Early warning' in gain_report.render(summary, synthetic=True)
