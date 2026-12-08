"""Terrene Monitor service: a council's gain sites, check runs, visits, boundaries and alerts.

Everything a council records is append-only: a new register import, boundary,
run or visit adds a row and never rewrites an earlier one. Check runs are made by
an operator (they need live Sentinel-2 access); councils read and act on them.
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import os
import re
import uuid

from shapely.geometry import mapping, shape
from sqlalchemy import func, select

from backend import core, gain_monitor, gain_register, gain_report
from backend.core import (
    monitor_alert_contacts, monitor_alerts, monitor_boundaries, monitor_register_snapshots,
    monitor_runs, monitor_sites, monitor_visits,
)

VISIT_OUTCOMES = {
    'no_change_found': 'Visited: habitat as promised',
    'change_confirmed': 'Visited: change confirmed',
    'breach_suspected': 'Visited: possible breach, follow up',
    'false_alarm': 'Visited: flag was a false alarm',
    'not_accessible': 'Could not access the site',
}
EMAIL = re.compile(r'^[^@\s]+@[^@\s]+\.[^@\s]+$')


class MonitorError(ValueError):
    pass


def _id():
    return str(uuid.uuid4())


# Register and boundaries -------------------------------------------------------------

def import_register(org, content, filename, *, retrieved=None, source=None):
    snap = gain_register.snapshot(content, filename, retrieved=retrieved, source=source)
    sid = _id(); now = core.now()
    metadata = {k: v for k, v in snap.items() if k != 'sites'}
    with core.engine.begin() as c:
        c.execute(monitor_register_snapshots.insert().values(id=sid, org=org, metadata=metadata, created=now))
        for site in snap['sites']:
            key = f"{org}:{site['reference']}"
            values = dict(org=org, reference=site['reference'], lpa=site['lpa'], site=site, snapshot_id=sid, updated=now)
            if c.execute(select(monitor_sites.c.id).where(monitor_sites.c.id == key)).first():
                c.execute(monitor_sites.update().where(monitor_sites.c.id == key).values(**values))
            else:
                c.execute(monitor_sites.insert().values(id=key, **values))
    return {'snapshot_id': sid, 'site_count': snap['site_count'], 'rejected': snap['rejected'],
            'councils': gain_register.councils(snap)}


def upload_boundaries(org, content, filename, *, uploaded_by=None):
    """Add a new boundary version for each feature whose properties name a known BGS reference."""
    try:
        data = json.loads(content.decode('utf-8-sig') if isinstance(content, bytes) else content)
        features = data['features'] if data.get('type') == 'FeatureCollection' else None
    except Exception:
        features = None
    if not isinstance(features, list) or not features or len(features) > 2000:
        raise MonitorError('Upload a GeoJSON FeatureCollection of up to 2,000 site boundaries in WGS84.')
    digest = hashlib.sha256(content if isinstance(content, bytes) else content.encode()).hexdigest()
    accepted, rejected = [], []
    with core.engine.begin() as c:
        known = {r.reference for r in c.execute(select(monitor_sites.c.reference).where(monitor_sites.c.org == org))}
        for index, feature in enumerate(features):
            props = (feature or {}).get('properties') or {}
            reference = str(gain_register._pick(props, 'reference') or '').strip().upper()
            try:
                geometry = shape(feature['geometry'])
                bounds = geometry.bounds
            except Exception:
                rejected.append({'feature': index + 1, 'reference': reference or None, 'reason': 'invalid_geometry'}); continue
            if reference not in known:
                rejected.append({'feature': index + 1, 'reference': reference or None, 'reason': 'unknown_reference'}); continue
            if (geometry.is_empty or not geometry.is_valid or geometry.geom_type not in ('Polygon', 'MultiPolygon')
                    or not (-6.5 <= bounds[0] and bounds[2] <= 2.1 and 49.8 <= bounds[1] and bounds[3] <= 55.9)):
                rejected.append({'feature': index + 1, 'reference': reference, 'reason': 'not_a_wgs84_polygon_in_england'}); continue
            version = (c.execute(select(func.max(monitor_boundaries.c.version)).where(
                monitor_boundaries.c.org == org, monitor_boundaries.c.reference == reference)).scalar() or 0) + 1
            c.execute(monitor_boundaries.insert().values(
                id=_id(), org=org, reference=reference, version=version, geometry=mapping(geometry),
                source={'kind': 'council_upload', 'filename': filename, 'sha256': digest, 'uploaded_by': uploaded_by},
                created=core.now()))
            accepted.append({'reference': reference, 'version': version})
    return {'accepted': accepted, 'rejected': rejected}


def _boundaries(c, org):
    rows = c.execute(select(monitor_boundaries).where(monitor_boundaries.c.org == org)
                     .order_by(monitor_boundaries.c.reference, monitor_boundaries.c.version)).mappings().all()
    latest = {}
    for row in rows:
        latest[row['reference']] = dict(row)
    return latest


def sites(org, lpa=None):
    """Current site records, with the latest council boundary applied where one exists."""
    with core.engine.connect() as c:
        query = select(monitor_sites).where(monitor_sites.c.org == org)
        if lpa:
            query = query.where(monitor_sites.c.lpa == lpa)
        rows = c.execute(query.order_by(monitor_sites.c.reference)).mappings().all()
        bounds = _boundaries(c, org)
    out = []
    for row in rows:
        site = dict(row['site'])
        if row['reference'] in bounds:
            site['boundary'] = bounds[row['reference']]['geometry']
            site['boundary_version'] = bounds[row['reference']]['version']
        out.append(site)
    return out


def councils(org):
    with core.engine.connect() as c:
        rows = c.execute(select(monitor_sites.c.lpa, func.count()).where(monitor_sites.c.org == org)
                         .group_by(monitor_sites.c.lpa)).all()
    return sorted(({'lpa': lpa, 'sites': n} for lpa, n in rows), key=lambda x: (-x['sites'], x['lpa']))


# Runs ----------------------------------------------------------------------------

def chip_store(org):
    def store(png):
        sha = hashlib.sha256(png).hexdigest()
        core.store_object_immutable(f'monitor/{org}/images/{sha}.png', png, 'image/png')
        return {'sha256': sha, 'bytes': len(png), 'media_type': 'image/png'}
    return store


def run_check(org, lpa, *, discover, acquire, read_artifact, today=None, config=gain_monitor.DEFAULT_CONFIG):
    current = sites(org, lpa)
    if not current:
        raise MonitorError('No gain sites are recorded for this council. Import the register first.')
    with core.engine.connect() as c:
        snapshot_meta = c.execute(select(monitor_register_snapshots.c.metadata).where(monitor_register_snapshots.c.org == org)
                                  .order_by(monitor_register_snapshots.c.created.desc())).scalar()
    snap = {**(snapshot_meta or {}), 'sites': current}
    for key in ('snapshot_version', 'source', 'source_file', 'retrieved'):
        snap.setdefault(key, None)
    summary = gain_monitor.run_council(org, snap, lpa, discover=discover, acquire=acquire,
                                       read_artifact=read_artifact, today=today, config=config, chip=chip_store(org))
    return save_run(org, summary)


def save_run(org, summary):
    rid = _id(); now = core.now()
    previous = latest_run(org, summary['lpa'])
    with core.engine.begin() as c:
        c.execute(monitor_runs.insert().values(id=rid, org=org, lpa=summary['lpa'], module_version=summary['module_version'],
                                               summary=json.loads(json.dumps(summary, default=str)), created=now))
    queue_alerts(org, rid, summary, previous)
    return {'id': rid, 'created': now, **summary}


def runs(org, lpa=None):
    with core.engine.connect() as c:
        query = select(monitor_runs).where(monitor_runs.c.org == org)
        if lpa:
            query = query.where(monitor_runs.c.lpa == lpa)
        return [dict(r) for r in c.execute(query.order_by(monitor_runs.c.created)).mappings().all()]


def latest_run(org, lpa):
    history = runs(org, lpa)
    if not history:
        return None
    row = history[-1]
    return {'id': row['id'], 'created': row['created'], **row['summary']}


def run_by_id(org, run_id):
    with core.engine.connect() as c:
        row = c.execute(select(monitor_runs).where(monitor_runs.c.org == org, monitor_runs.c.id == run_id)).mappings().first()
    if not row:
        raise MonitorError('not_found')
    return {'id': row['id'], 'created': row['created'], **row['summary']}


# Visits --------------------------------------------------------------------------

def record_visit(org, reference, *, visited, outcome, notes='', recorded_by=None, run_id=None):
    if outcome not in VISIT_OUTCOMES:
        raise MonitorError('Unknown visit outcome.')
    if not re.fullmatch(r'\d{4}-\d{2}-\d{2}', visited or ''):
        raise MonitorError('Visit date must be YYYY-MM-DD.')
    with core.engine.begin() as c:
        if not c.execute(select(monitor_sites.c.id).where(monitor_sites.c.org == org, monitor_sites.c.reference == reference)).first():
            raise MonitorError('not_found')
        row = dict(id=_id(), org=org, reference=reference, run_id=run_id, visited=visited, outcome=outcome,
                   notes=(notes or '')[:5000], recorded_by=recorded_by, created=core.now())
        c.execute(monitor_visits.insert().values(**row))
    return {**row, 'outcome_label': VISIT_OUTCOMES[outcome]}


def visits(org, reference=None):
    with core.engine.connect() as c:
        query = select(monitor_visits).where(monitor_visits.c.org == org)
        if reference:
            query = query.where(monitor_visits.c.reference == reference)
        rows = c.execute(query.order_by(monitor_visits.c.visited, monitor_visits.c.created)).mappings().all()
    return [{**dict(r), 'outcome_label': VISIT_OUTCOMES.get(r['outcome'], r['outcome'])} for r in rows]


# Views and exports -----------------------------------------------------------------

def _feature(site, result, last_visit):
    geometry, precision = gain_register.footprint(site)
    status = result['status'] if result else 'not_checked'
    return {'type': 'Feature', 'geometry': mapping(geometry) if geometry else None,
            'properties': {'reference': site['reference'], 'lpa': site['lpa'], 'area_ha': site.get('area_ha'),
                           'registered': site.get('registered'), 'habitats': site.get('habitats'),
                           'latitude': site['latitude'], 'longitude': site['longitude'],
                           'status': status,
                           'status_label': gain_monitor.STATUS_LABELS.get(status, 'Not checked yet'),
                           'reasons': result['reasons'] if result else [],
                           'signals': result['signals'] if result else [],
                           'early_warning': (result or {}).get('early_warning'),
                           'footprint_precision': precision, 'boundary_version': site.get('boundary_version'),
                           'baseline_date': ((result or {}).get('baseline') or {}).get('observation_time'),
                           'latest_date': ((result or {}).get('latest') or {}).get('observation_time'),
                           'last_visit': last_visit}}


def overview(org, lpa):
    run = latest_run(org, lpa)
    by_ref = {r['reference']: r for r in (run or {}).get('results', [])}
    last = {}
    for v in visits(org):
        last[v['reference']] = {k: v[k] for k in ('visited', 'outcome', 'outcome_label')}
    features = [_feature(s, by_ref.get(s['reference']), last.get(s['reference'])) for s in sites(org, lpa)]
    counts = {s: sum(f['properties']['status'] == s for f in features) for s in (*gain_monitor.STATUSES, 'not_checked')}
    return {'lpa': lpa, 'run': {k: run[k] for k in ('id', 'created', 'module_version', 'config_signature', 'latest_season')} if run else None,
            'counts': counts, 'site_count': len(features),
            'sites': {'type': 'FeatureCollection', 'features': features}}


def site_detail(org, reference):
    current = next((s for s in sites(org) if s['reference'] == reference), None)
    if current is None:
        raise MonitorError('not_found')
    timeline = []
    for row in runs(org, current['lpa']):
        result = next((r for r in row['summary']['results'] if r['reference'] == reference), None)
        if result:
            timeline.append({'run_id': row['id'], 'run_created': row['created'], **result})
    with core.engine.connect() as c:
        boundary_rows = c.execute(select(monitor_boundaries).where(monitor_boundaries.c.org == org, monitor_boundaries.c.reference == reference)
                                  .order_by(monitor_boundaries.c.version)).mappings().all()
    geometry, precision = gain_register.footprint(current)
    return {'site': current, 'footprint': mapping(geometry) if geometry else None, 'footprint_precision': precision,
            'latest': timeline[-1] if timeline else None, 'timeline': timeline, 'visits': visits(org, reference),
            'boundaries': [{k: b[k] for k in ('version', 'source', 'created')} for b in boundary_rows],
            'visit_outcomes': VISIT_OUTCOMES}


def image(org, sha):
    if not re.fullmatch(r'[0-9a-f]{64}', sha or ''):
        raise MonitorError('not_found')
    data = core.load_object(f'monitor/{org}/images/{sha}.png')
    if data is None or hashlib.sha256(data).hexdigest() != sha:
        raise MonitorError('not_found')
    return data


def export_csv(org, lpa):
    view = overview(org, lpa)
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(['reference', 'lpa', 'area_ha', 'registered', 'status', 'reasons', 'baseline_image', 'latest_image',
                     'footprint', 'last_visit', 'last_visit_outcome', 'early_warning', 'latitude', 'longitude'])
    for f in view['sites']['features']:
        p = f['properties']
        writer.writerow([p['reference'], p['lpa'], p['area_ha'], p['registered'], p['status_label'], ' '.join(p['reasons']),
                         (p['baseline_date'] or '')[:10], (p['latest_date'] or '')[:10], p['footprint_precision'],
                         (p['last_visit'] or {}).get('visited', ''), (p['last_visit'] or {}).get('outcome_label', ''),
                         ' '.join((p['early_warning'] or {}).get('reasons', [])), p['latitude'], p['longitude']])
    return out.getvalue()


def export_geojson(org, lpa):
    view = overview(org, lpa)
    return {**view['sites'], 'name': f"Terrene Monitor gain sites: {lpa}",
            'run': view['run'], 'crs_note': 'WGS84 (EPSG:4326)'}


def report_html(org, lpa):
    run = latest_run(org, lpa)
    if run is None:
        raise MonitorError('No check has been run for this council yet.')
    synthetic = str(((run.get('register') or {}).get('source') or {}).get('name', '')).startswith('Synthetic')
    return gain_report.render(run, synthetic=synthetic)


# Alerts ----------------------------------------------------------------------------

def add_contact(org, email):
    email = (email or '').strip().lower()
    if not EMAIL.fullmatch(email) or len(email) > 254:
        raise MonitorError('Enter a valid email address.')
    with core.engine.begin() as c:
        existing = c.execute(select(monitor_alert_contacts).where(monitor_alert_contacts.c.org == org,
                                                                  monitor_alert_contacts.c.email == email)).mappings().first()
        if existing:
            c.execute(monitor_alert_contacts.update().where(monitor_alert_contacts.c.id == existing['id']).values(active=True))
            return {**dict(existing), 'active': True}
        row = dict(id=_id(), org=org, email=email, active=True, created=core.now())
        c.execute(monitor_alert_contacts.insert().values(**row))
    return row


def remove_contact(org, contact_id):
    with core.engine.begin() as c:
        c.execute(monitor_alert_contacts.update().where(monitor_alert_contacts.c.org == org,
                                                        monitor_alert_contacts.c.id == contact_id).values(active=False))


def contacts(org):
    with core.engine.connect() as c:
        return [dict(r) for r in c.execute(select(monitor_alert_contacts).where(
            monitor_alert_contacts.c.org == org, monitor_alert_contacts.c.active.is_(True))
            .order_by(monitor_alert_contacts.c.created)).mappings().all()]


def queue_alerts(org, run_id, summary, previous):
    """Queue one email per contact listing sites that are newly 'changed' in this run."""
    before = {r['reference']: r['status'] for r in (previous or {}).get('results', [])}
    newly = [r for r in summary['results'] if r['status'] == 'changed' and before.get(r['reference']) != 'changed']
    if not newly:
        return []
    subject = f"Terrene Monitor: {len(newly)} gain site{'s' if len(newly) != 1 else ''} changed in {summary['lpa']}"
    lines = [f"Terrene's latest satellite check found visible change at {len(newly)} gain site"
             f"{'s' if len(newly) != 1 else ''} in {summary['lpa']}. A flag is a reason to visit, not a finding of breach.", '']
    for r in newly:
        lines.append(f"- {r['reference']} ({r.get('area_ha')} ha): {' '.join(r['reasons'])}")
    lines += ['', 'Open Terrene Monitor to see the before-and-after images and record a visit.']
    queued = []
    with core.engine.begin() as c:
        for contact in c.execute(select(monitor_alert_contacts).where(monitor_alert_contacts.c.org == org,
                                                                      monitor_alert_contacts.c.active.is_(True))).mappings():
            row = dict(id=_id(), org=org, run_id=run_id, email=contact['email'], subject=subject, body='\n'.join(lines),
                       references=[r['reference'] for r in newly], state='queued', error=None, created=core.now(), sent=None)
            c.execute(monitor_alerts.insert().values(**row))
            queued.append(row)
    return queued


def alerts(org):
    with core.engine.connect() as c:
        return [dict(r) for r in c.execute(select(monitor_alerts).where(monitor_alerts.c.org == org)
                                           .order_by(monitor_alerts.c.created.desc())).mappings().all()]


def send_queued(*, smtp=None):
    """Send queued alerts through SMTP when CRC_SMTP_HOST is configured; otherwise leave them queued."""
    import smtplib
    from email.message import EmailMessage
    host = os.getenv('CRC_SMTP_HOST')
    if smtp is None and not host:
        return {'sent': 0, 'note': 'CRC_SMTP_HOST is not configured; alerts stay queued.'}
    sender = os.getenv('CRC_ALERT_FROM', 'monitor@terrene.local')
    with core.engine.connect() as c:
        pending = [dict(r) for r in c.execute(select(monitor_alerts).where(monitor_alerts.c.state == 'queued')).mappings()]
    client = smtp or smtplib.SMTP(host, int(os.getenv('CRC_SMTP_PORT', '587')), timeout=30)
    sent = 0
    try:
        if smtp is None:
            client.starttls()
            if os.getenv('CRC_SMTP_USER'):
                client.login(os.environ['CRC_SMTP_USER'], os.environ['CRC_SMTP_PASSWORD'])
        for alert in pending:
            message = EmailMessage()
            message['From'], message['To'], message['Subject'] = sender, alert['email'], alert['subject']
            message.set_content(alert['body'])
            try:
                client.send_message(message)
                values = dict(state='sent', sent=core.now(), error=None); sent += 1
            except Exception as exc:
                values = dict(state='failed', error=type(exc).__name__)
            with core.engine.begin() as c:
                c.execute(monitor_alerts.update().where(monitor_alerts.c.id == alert['id']).values(**values))
    finally:
        if smtp is None:
            client.quit()
    return {'sent': sent}
