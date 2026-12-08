"""Fetch the public biodiversity gain site register into a register file Terrene can read.

  python -m scripts.scrape_gain_register [--out data/private/gain-register.json]

Source: Natural England, biodiversity gain site register, Open Government Licence.
The search site (https://environment.data.gov.uk/biodiversity-net-gain) offers a
"Download CSV" button backed by `GET https://environment.data.gov.uk/bng/api/download`,
which returns a zip of CSVs for the whole register. This script uses that one file.

What the register does not publish, and how this script fills it:

- The site's own local planning authority. The register lists the LPAs of the
  developments a site is allocated to, not the LPA the site lies in. This script
  places each site's grid reference in an LPA with one point query per site against
  the ONS "Local Planning Authorities (January 2026) Boundaries UK BFC" layer (Open
  Government Licence). `lpa_source` says so on every site.
- The date the site was published to the register. BGS references have the form
  BGS-DDMMYYNNN; this script reads that date as the registration date and labels it
  `registered_source: inferred_from_bgs_reference`. Not verified against Natural England.
- A vector boundary. Boundaries are published as PDF/image links only; the link is
  kept as `land_boundary_document`.

Removed sites (a removal date or a status other than Registered) are written to
`excluded`, not `sites`, so they are not monitored but are not silently dropped.

Politeness: at most one request per second, a generic User-Agent, and the run stops
on any 403 or 429. Output is raw register data: keep it under data/private/ (git-ignored).
"""
import argparse
import csv
import io
import json
import re
import sys
import time
import zipfile
from collections import defaultdict
from datetime import date, datetime, timezone
from pathlib import Path

import httpx
from pyproj import Transformer

DOWNLOAD_URL = 'https://environment.data.gov.uk/bng/api/download'
LPA_LAYER = ('https://services1.arcgis.com/ESMARspQHYMw9BZ9/arcgis/rest/services/'
             'LPA_JAN_2026_UK_BFC_V2/FeatureServer/0')
USER_AGENT = 'Mozilla/5.0 (compatible; open-data-client/1.0)'
MIN_INTERVAL = 1.0
FROM_BNG = Transformer.from_crs(27700, 4326, always_xy=True).transform
REFERENCE_DATE = re.compile(r'^BGS-(\d{2})(\d{2})(\d{2})\d{3,}$')
GRID = re.compile(r'^([A-Z]{2})(\d*)$')


class Stopped(RuntimeError):
    """The server refused us (403/429). Stop rather than retry."""


class Client:
    def __init__(self):
        self.http = httpx.Client(headers={'User-Agent': USER_AGENT}, timeout=60, follow_redirects=True)
        self.last = 0.0
        self.requests = 0

    def get(self, url, params=None):
        wait = MIN_INTERVAL - (time.monotonic() - self.last)
        if wait > 0:
            time.sleep(wait)
        self.last = time.monotonic()
        self.requests += 1
        response = self.http.get(url, params=params)
        if response.status_code in (403, 429):
            raise Stopped(f'{response.status_code} from {url}')
        response.raise_for_status()
        return response


def grid_to_bng(ref):
    """OS National Grid reference (any even digit count) -> centre of the square, in metres."""
    text = re.sub(r'\s+', '', str(ref or '')).upper()
    match = GRID.fullmatch(text)
    if not match or len(match.group(2)) % 2:
        raise ValueError('invalid_grid_reference')
    letters, digits = match.groups()
    idx = []
    for ch in letters:
        if ch == 'I':
            raise ValueError('invalid_grid_reference')
        n = ord(ch) - ord('A')
        idx.append(n - 1 if n > 7 else n)  # the grid alphabet skips I
    e100 = ((idx[0] - 2) % 5) * 5 + idx[1] % 5
    n100 = (19 - (idx[0] // 5) * 5) - idx[1] // 5
    half = len(digits) // 2
    if not 0 <= e100 <= 7 or not 0 <= n100 <= 12:
        raise ValueError('grid_reference_outside_gb')
    size = 10 ** (5 - half)
    east = int(digits[:half] or 0) * size
    north = int(digits[half:] or 0) * size
    return e100 * 100_000 + east + size / 2, n100 * 100_000 + north + size / 2, size


def registered_from_reference(reference):
    match = REFERENCE_DATE.fullmatch(reference)
    if not match:
        return None
    day, month, year = (int(g) for g in match.groups())
    try:
        value = date(2000 + year, month, day)
    except ValueError:
        return None
    return value.isoformat() if value <= date.today() else None


def iso_date(value):
    text = (value or '').strip()
    if not text:
        return None
    return datetime.fromisoformat(text.replace('Z', '')).date().isoformat()


def read_zip(content):
    archive = zipfile.ZipFile(io.BytesIO(content))
    tables = {}
    for name in archive.namelist():
        text = archive.read(name).decode('utf-8-sig')
        tables[name] = list(csv.DictReader(io.StringIO(text)))
    return tables


def habitat_summary(rows):
    """'Creation: Grassland - Other neutral grassland 1.31 ha; ...' from created-or-enhanced rows."""
    totals = defaultdict(float)
    for row in rows:
        unit = {'Hectares': 'ha', 'Kilometres': 'km'}.get(row.get('Unit'), row.get('Unit') or '')
        try:
            size = float(row.get('Size') or 0)
        except ValueError:
            size = 0.0
        totals[(row.get('Intervention Type') or 'Unstated', row.get('Type') or 'Unstated', unit)] += size
    return '; '.join(f'{kind}: {habitat} {round(size, 4):g} {unit}'.strip()
                     for (kind, habitat, unit), size in sorted(totals.items())) or None


def lookup_lpa(client, east, north):
    response = client.get(LPA_LAYER + '/query', {
        'f': 'json', 'geometry': f'{east},{north}', 'geometryType': 'esriGeometryPoint', 'inSR': '27700',
        'spatialRel': 'esriSpatialRelIntersects', 'outFields': 'LPA26CD,LPA26NM', 'returnGeometry': 'false',
    }).json()
    if 'error' in response:
        raise RuntimeError(f"LPA lookup failed: {response['error']}")
    features = response.get('features') or []
    if len(features) != 1:
        return None, None, len(features)
    attributes = features[0]['attributes']
    return attributes['LPA26NM'], attributes['LPA26CD'], 1


def build(client, cache):
    download = client.get(DOWNLOAD_URL)
    disposition = download.headers.get('content-disposition', '')
    tables = read_zip(download.content)
    info = tables['site-information.csv']
    improvements = defaultdict(list)
    for row in tables.get('created-or-enhanced-habitats.csv', []):
        improvements[row['Site Reference Number']].append(row)
    allocation_lpas = defaultdict(set)
    for row in tables.get('allocations.csv', []):
        if row.get('Local Planning Authority'):
            allocation_lpas[row['Site Reference Number']].add(row['Local Planning Authority'])

    sites, excluded = [], []
    for row in info:
        reference = row['Reference Number'].strip().upper()
        base = {'reference': reference, 'grid_reference': row.get('Grid Reference') or None,
                'gain_site_status': row.get('Gain Site Status') or None,
                'removal_date': iso_date(row.get('Removal Date'))}
        if base['removal_date'] or (row.get('Gain Site Status') or 'Registered') != 'Registered':
            excluded.append({**base, 'reason': 'not_currently_registered'})
            continue
        try:
            east, north, precision = grid_to_bng(row.get('Grid Reference'))
        except ValueError as exc:
            excluded.append({**base, 'reason': str(exc)})
            continue
        lon, lat = FROM_BNG(east, north)
        if reference in cache:
            lpa, lpa_code, matches = cache[reference]
        else:
            lpa, lpa_code, matches = lookup_lpa(client, east, north)
            cache[reference] = (lpa, lpa_code, matches)
        site = {
            **base,
            'lpa': lpa,
            'lpa_code': lpa_code,
            'lpa_source': 'ons_lpa_jan_2026_point_in_polygon' if lpa else f'not_found ({matches} matches)',
            'responsible_body': '; '.join(b.strip() for b in (row.get('Responsible Bodies') or '').split(';') if b.strip()) or None,
            'latitude': round(lat, 6), 'longitude': round(lon, 6),
            'location_precision_m': precision,
            'area_ha': row.get('Site Size') or None,
            'registered': registered_from_reference(reference),
            'registered_source': 'inferred_from_bgs_reference',
            'works_start': iso_date(row.get('Start Date')),
            'obligations_end': iso_date(row.get('End Date')),
            'habitat_improvements': habitat_summary(improvements.get(reference, [])),
            'allocation_lpas': sorted(allocation_lpas.get(reference, ())),
            'land_boundary_document': row.get('Land Boundary') or None,
            'register_extract_date': row.get('Extract Date') or None,
            'page': f'https://environment.data.gov.uk/biodiversity-net-gain/search/{reference}',
        }
        sites.append(site)
    return {
        'source': {
            'name': 'Biodiversity gain site register', 'publisher': 'Natural England',
            'url': 'https://environment.data.gov.uk/biodiversity-net-gain', 'download': DOWNLOAD_URL,
            'download_file': (re.search(r'filename="?([^";]+)', disposition) or [None, None])[1],
            'licence': 'Open Government Licence v3.0',
            'attribution': 'Contains Natural England data © Natural England copyright and/or database right.',
            'lpa_boundaries': LPA_LAYER,
            'lpa_boundaries_attribution': 'Source: Office for National Statistics licensed under the Open Government Licence v3.0. Contains OS data © Crown copyright and database right.',
        },
        'retrieved': datetime.now(timezone.utc).isoformat(timespec='seconds'),
        'method': {
            'lpa': 'Grid reference centre placed in ONS LPA boundaries (January 2026). The register does not state the site LPA.',
            'registered': 'Inferred from the BGS reference (BGS-DDMMYYNNN). The register does not publish a registration date.',
            'area_ha': 'Site Size column of site-information.csv, taken to be hectares.',
            'habitats': 'Created or enhanced habitats, summed by intervention and habitat type.',
        },
        'site_count': len(sites), 'excluded_count': len(excluded),
        'sites': sites, 'excluded': excluded,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--out', default='data/private/gain-register.json')
    args = parser.parse_args(argv)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    cache_path = out.with_suffix('.lpa-cache.json')
    cache = {k: tuple(v) for k, v in json.loads(cache_path.read_text()).items()} if cache_path.exists() else {}
    client = Client()
    try:
        result = build(client, cache)
    except Stopped as exc:
        print(f'Stopped: {exc}', file=sys.stderr)
        return 2
    finally:
        cache_path.write_text(json.dumps(cache))
    out.write_text(json.dumps(result, indent=1))
    missing = sum(1 for s in result['sites'] if not s['lpa'])
    print(f"{out}: {result['site_count']} sites, {result['excluded_count']} excluded, "
          f"{missing} without an LPA, {client.requests} requests")
    return 0


if __name__ == '__main__':
    sys.exit(main())
