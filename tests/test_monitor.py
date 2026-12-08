import os
import tempfile
import uuid
from datetime import date

os.environ.setdefault('CRC_ENV', 'development')
os.environ.setdefault('CRC_DATA_DIR', tempfile.mkdtemp(prefix='crc-test-'))
os.environ.setdefault('DATABASE_URL', 'sqlite:///' + os.environ['CRC_DATA_DIR'] + '/test.db')

import json  # noqa: E402

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from backend import core, monitor  # noqa: E402
from backend.api import app, organization  # noqa: E402
from scripts import seed_monitor_demo  # noqa: E402
from scripts.render_demo_gain_report import LPA  # noqa: E402

SQUARE = {'type': 'Polygon', 'coordinates': [[[1.10, 52.70], [1.11, 52.70], [1.11, 52.71], [1.10, 52.71], [1.10, 52.70]]]}


@pytest.fixture
def org():
    core.init()
    return 'test-' + uuid.uuid4().hex[:8]


@pytest.fixture
def seeded(org):
    seed_monitor_demo.seed(org, today=date(2026, 12, 8))
    return org


def test_seeded_council_has_two_runs_timeline_visits_and_one_alert(seeded):
    view = monitor.overview(seeded, LPA)
    assert view['counts'] == {'changed': 3, 'on_track': 5, 'baseline_recorded': 4, 'cant_tell': 4, 'not_checked': 0}
    detail = monitor.site_detail(seeded, 'BGS-99000002')
    assert [t['status'] for t in detail['timeline']] == ['baseline_recorded', 'changed']
    assert detail['latest']['baseline']['image']['sha256'] != detail['latest']['latest']['image']['sha256']
    png = monitor.image(seeded, detail['latest']['latest']['image']['sha256'])
    assert png[:8] == b'\x89PNG\r\n\x1a\n'
    alerts = monitor.alerts(seeded)
    assert len(alerts) == 1 and alerts[0]['state'] == 'queued'
    assert set(alerts[0]['references']) == {'BGS-99000002', 'BGS-99000005', 'BGS-99000012'}
    assert [v['outcome'] for v in monitor.visits(seeded, 'BGS-99000005')] == ['change_confirmed']


def test_a_second_identical_run_queues_no_new_alerts(seeded):
    run = monitor.latest_run(seeded, LPA)
    assert monitor.queue_alerts(seeded, 'again', run, run) == []


def test_boundary_uploads_are_versioned_and_replace_the_approximate_circle(seeded):
    fc = {'type': 'FeatureCollection', 'features': [
        {'type': 'Feature', 'properties': {'reference': 'BGS-99000001'}, 'geometry': SQUARE},
        {'type': 'Feature', 'properties': {'reference': 'BGS-00000000'}, 'geometry': SQUARE},
        {'type': 'Feature', 'properties': {'reference': 'BGS-99000003'}, 'geometry': {'type': 'Point', 'coordinates': [1, 52]}}]}
    result = monitor.upload_boundaries(seeded, json.dumps(fc), 'outlines.geojson')
    assert result['accepted'] == [{'reference': 'BGS-99000001', 'version': 1}]
    assert [r['reason'] for r in result['rejected']] == ['unknown_reference', 'not_a_wgs84_polygon_in_england']
    monitor.upload_boundaries(seeded, json.dumps(fc), 'outlines-v2.geojson')
    detail = monitor.site_detail(seeded, 'BGS-99000001')
    assert detail['footprint_precision'] == 'mapped_boundary' and [b['version'] for b in detail['boundaries']] == [1, 2]
    with pytest.raises(monitor.MonitorError):
        monitor.upload_boundaries(seeded, '{"type":"Feature"}', 'bad.geojson')


def test_visits_validate_and_append(seeded):
    with pytest.raises(monitor.MonitorError):
        monitor.record_visit(seeded, 'BGS-99000002', visited='2026-12-01', outcome='looked_fine')
    with pytest.raises(monitor.MonitorError):
        monitor.record_visit(seeded, 'BGS-00000000', visited='2026-12-01', outcome='false_alarm')
    monitor.record_visit(seeded, 'BGS-99000002', visited='2026-12-01', outcome='false_alarm', notes='Ploughed for re-seeding')
    monitor.record_visit(seeded, 'BGS-99000002', visited='2026-12-02', outcome='breach_suspected')
    assert [v['outcome'] for v in monitor.visits(seeded, 'BGS-99000002')] == ['false_alarm', 'breach_suspected']


def test_exports(seeded):
    rows = monitor.export_csv(seeded, LPA).splitlines()
    assert rows[0].startswith('reference,lpa,area_ha') and len(rows) == 17
    geo = monitor.export_geojson(seeded, LPA)
    assert geo['type'] == 'FeatureCollection' and len(geo['features']) == 16
    page = monitor.report_html(seeded, LPA)
    assert 'ILLUSTRATIVE EXAMPLE' in page


def test_alert_contacts_and_smtp_sending(seeded):
    with pytest.raises(monitor.MonitorError):
        monitor.add_contact(seeded, 'not-an-email')
    assert monitor.send_queued()['sent'] == 0  # no SMTP configured: alerts stay queued

    class FakeSMTP:
        def __init__(self): self.sent = []
        def send_message(self, message): self.sent.append(message['To'])
    smtp = FakeSMTP()
    assert monitor.send_queued(smtp=smtp)['sent'] >= 1
    assert 'ecology@example.gov.uk' in smtp.sent
    assert monitor.alerts(seeded)[0]['state'] == 'sent'


def test_api_is_scoped_to_the_signed_in_organization(seeded):
    with TestClient(app) as client:
        app.dependency_overrides[organization] = lambda: seeded
        try:
            assert client.get('/api/monitor/councils').json() == [{'lpa': LPA, 'sites': 16}]
            overview = client.get('/api/monitor/overview', params={'lpa': LPA}).json()
            assert overview['sites']['features'][0]['properties']['status'] in ('changed', 'on_track', 'cant_tell')
            detail = client.get('/api/monitor/sites/BGS-99000002').json()
            sha = detail['latest']['latest']['image']['sha256']
            assert client.get(f'/api/monitor/images/{sha}.png').headers['content-type'] == 'image/png'
            posted = client.post('/api/monitor/sites/BGS-99000002/visits', json={'visited': '2026-12-08', 'outcome': 'change_confirmed'})
            assert posted.status_code == 200, posted.text
            assert client.post('/api/monitor/sites/BGS-99000002/visits', json={'visited': 'today', 'outcome': 'change_confirmed'}).status_code == 422
            assert client.get('/api/monitor/export.csv', params={'lpa': LPA}).text.startswith('reference,')
            assert client.get('/api/monitor/report', params={'lpa': LPA}).status_code == 200
            app.dependency_overrides[organization] = lambda: 'someone-else'
            assert client.get('/api/monitor/councils').json() == []
            assert client.get('/api/monitor/sites/BGS-99000002').status_code == 404
            assert client.get(f'/api/monitor/images/{sha}.png').status_code == 404
        finally:
            app.dependency_overrides.clear()
