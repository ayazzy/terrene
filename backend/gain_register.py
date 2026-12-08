"""Biodiversity gain site register snapshots: parse, validate and locate gain sites.

The public register (Natural England, Open Government Licence) publishes, for each
site, a BGS reference, the responsible local planning authority, a point location,
the site area and habitat information. Its boundary is published as a map image,
not as vector data. So, unless a mapped boundary is supplied separately, Terrene
approximates each site's footprint as a circle of the registered area around the
registered point and labels it as approximate. Nothing here fetches the network:
an operator supplies a register export (CSV or JSON) and Terrene records exactly
what it read.
"""
from datetime import date, datetime
import csv
import hashlib
import io
import json
import math
import re

from pyproj import Transformer
from shapely.geometry import Point, mapping, shape
from shapely.ops import transform

SNAPSHOT_VERSION = 'gain_site_register_snapshot_v1'
SOURCE = {
    'name': 'Biodiversity gain site register',
    'publisher': 'Natural England',
    'url': 'https://environment.data.gov.uk/biodiversity-net-gain',
    'catalogue': 'https://www.data.gov.uk/dataset/0af94174-e795-4fa2-82c2-809bfe7007ab/biodiversity-gain-site-register',
    'licence': 'Open Government Licence v3.0',
    'attribution': 'Contains Natural England data © Natural England copyright and/or database right.',
}
TO_BNG = Transformer.from_crs(4326, 27700, always_xy=True).transform
FROM_BNG = Transformer.from_crs(27700, 4326, always_xy=True).transform
REFERENCE = re.compile(r'^BGS-\d{6,12}$')
# Accepted column names for each field, compared case- and punctuation-insensitively.
ALIASES = {
    'reference': ('reference', 'bgsreference', 'gainsitereference', 'sitereference', 'bgsref', 'ref'),
    'lpa': ('lpa', 'localplanningauthority', 'planningauthority', 'responsiblelpa'),
    'responsible_body': ('responsiblebody',),
    'latitude': ('latitude', 'lat'),
    'longitude': ('longitude', 'lon', 'lng', 'long'),
    'area_ha': ('areaha', 'siteareaha', 'sitearea', 'area', 'hectares'),
    'registered': ('registered', 'registrationdate', 'publisheddate', 'publishedtobgsregister', 'datepublished', 'dateregistered'),
    'works_start': ('worksstart', 'startdateofenhancementworks', 'enhancementstartdate', 'startdate'),
    'habitats': ('habitats', 'habitatimprovements', 'proposedhabitats', 'areahabitatimprovements'),
    'boundary': ('boundary', 'geometry', 'boundarygeojson'),
}


def _key(name):
    return re.sub(r'[^a-z0-9]', '', str(name).lower())


def _pick(row, field):
    keys = {_key(k): v for k, v in row.items()}
    for alias in ALIASES[field]:
        value = keys.get(alias)
        if value not in (None, ''):
            return value
    return None


def _date(value):
    if value in (None, ''):
        return None
    text = str(value).strip()
    for fmt in ('%Y-%m-%d', '%d/%m/%Y', '%Y-%m-%dT%H:%M:%S', '%Y-%m-%dT%H:%M:%SZ', '%d %B %Y', '%d %b %Y'):
        try:
            return datetime.strptime(text, fmt).date().isoformat()
        except ValueError:
            pass
    raise ValueError('unrecognised_date')


def _number(value):
    number = float(str(value).replace(',', '').replace('ha', '').strip())
    if not math.isfinite(number):
        raise ValueError('not_finite')
    return number


def parse_row(row):
    """Return one normalized site or raise ValueError with a reason code."""
    reference = str(_pick(row, 'reference') or '').strip().upper()
    if not REFERENCE.fullmatch(reference):
        raise ValueError('invalid_reference')
    lpa = str(_pick(row, 'lpa') or '').strip()
    if not lpa:
        raise ValueError('missing_lpa')
    try:
        lat, lon = _number(_pick(row, 'latitude')), _number(_pick(row, 'longitude'))
    except (TypeError, ValueError):
        raise ValueError('missing_location') from None
    # England with a small margin; anything else is a data error, not a site.
    if not (49.8 <= lat <= 55.9 and -6.5 <= lon <= 2.1):
        raise ValueError('location_outside_england')
    try:
        area = _number(_pick(row, 'area_ha'))
    except (TypeError, ValueError):
        area = None
    if area is not None and not 0 < area <= 10_000:
        raise ValueError('invalid_area')
    try:
        registered = _date(_pick(row, 'registered'))
        works_start = _date(_pick(row, 'works_start'))
    except ValueError:
        raise ValueError('invalid_date') from None
    boundary = _pick(row, 'boundary')
    if boundary is not None:
        try:
            geometry = shape(json.loads(boundary) if isinstance(boundary, str) else boundary)
        except Exception:
            raise ValueError('invalid_boundary') from None
        if geometry.is_empty or not geometry.is_valid or geometry.geom_type not in ('Polygon', 'MultiPolygon'):
            raise ValueError('invalid_boundary')
        boundary = mapping(geometry)
    habitats = _pick(row, 'habitats')
    return {
        'reference': reference, 'lpa': lpa,
        'responsible_body': (str(_pick(row, 'responsible_body')).strip() or None) if _pick(row, 'responsible_body') else None,
        'latitude': round(lat, 6), 'longitude': round(lon, 6),
        'area_ha': round(area, 4) if area is not None else None,
        'registered': registered, 'works_start': works_start,
        'habitats': str(habitats).strip() if habitats else None,
        'boundary': boundary,
    }


def read_rows(content, filename):
    """Read CSV or JSON (a list, or {'sites': [...]}, or a GeoJSON FeatureCollection)."""
    text = content.decode('utf-8-sig') if isinstance(content, bytes) else content
    if filename.lower().endswith('.csv'):
        return list(csv.DictReader(io.StringIO(text)))
    data = json.loads(text)
    if isinstance(data, dict) and data.get('type') == 'FeatureCollection':
        rows = []
        for feature in data.get('features', []):
            row = dict(feature.get('properties') or {})
            geometry = feature.get('geometry') or {}
            if geometry.get('type') == 'Point' and _pick(row, 'latitude') is None:
                row['longitude'], row['latitude'] = geometry['coordinates'][:2]
            elif geometry.get('type') in ('Polygon', 'MultiPolygon'):
                row['boundary'] = geometry
                if _pick(row, 'latitude') is None:
                    centre = shape(geometry).representative_point()
                    row['longitude'], row['latitude'] = centre.x, centre.y
            rows.append(row)
        return rows
    if isinstance(data, dict):
        data = data.get('sites')
    if not isinstance(data, list):
        raise ValueError('unsupported_register_file')
    return data


def snapshot(content, filename, *, retrieved=None, source=None):
    """Parse a register export into a dated snapshot. Rejected rows are kept, not dropped."""
    raw = content.encode() if isinstance(content, str) else content
    sites, rejected, seen = [], [], set()
    for index, row in enumerate(read_rows(raw, filename)):
        try:
            site = parse_row(row)
        except ValueError as exc:
            rejected.append({'row': index + 1, 'reason': str(exc),
                             'reference': str(_pick(row, 'reference') or '') or None})
            continue
        if site['reference'] in seen:
            rejected.append({'row': index + 1, 'reason': 'duplicate_reference', 'reference': site['reference']})
            continue
        seen.add(site['reference'])
        sites.append(site)
    return {
        'snapshot_version': SNAPSHOT_VERSION,
        'source': dict(SOURCE, **(source or {})),
        'source_file': {'name': filename, 'sha256': hashlib.sha256(raw).hexdigest(), 'bytes': len(raw)},
        'retrieved': retrieved or date.today().isoformat(),
        'site_count': len(sites), 'rejected_count': len(rejected),
        'sites': sorted(sites, key=lambda s: s['reference']), 'rejected': rejected,
    }


def footprint(site):
    """Return (WGS84 geometry, precision) for the area Terrene checks."""
    if site.get('boundary'):
        return shape(site['boundary']), 'mapped_boundary'
    if not site.get('area_ha'):
        return None, 'no_boundary_or_area'
    x, y = TO_BNG(site['longitude'], site['latitude'])
    radius = math.sqrt(site['area_ha'] * 10_000 / math.pi)
    circle = Point(x, y).buffer(radius, 64)
    return transform(FROM_BNG, circle), 'approximate_circle_from_point_and_area'


def councils(snapshot_data):
    """Count sites and area per LPA, busiest first."""
    totals = {}
    for site in snapshot_data['sites']:
        entry = totals.setdefault(site['lpa'], {'lpa': site['lpa'], 'sites': 0, 'area_ha': 0.0})
        entry['sites'] += 1
        entry['area_ha'] += site['area_ha'] or 0
    return sorted(({**v, 'area_ha': round(v['area_ha'], 2)} for v in totals.values()),
                  key=lambda v: (-v['sites'], v['lpa']))
