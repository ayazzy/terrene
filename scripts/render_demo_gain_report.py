"""Render an illustrative Terrene Monitor council report from synthetic gain sites.

Everything here is synthetic and labelled as such: a made-up council, made-up BGS
references and generated Sentinel-2-shaped rasters. The real register parser,
capture selection, change check and report code all run unchanged, driven through
fake discovery/acquisition functions instead of the network.

Usage: python -m scripts.render_demo_gain_report [output.html]
"""
from datetime import date
import json
import sys
from pathlib import Path

import numpy as np
import rasterio
from rasterio.io import MemoryFile
from rasterio.transform import from_origin
from pyproj import Transformer
from shapely.geometry import shape

from backend import gain_monitor, gain_register, gain_report

LPA = 'Example District Council (synthetic)'
EPSG = 32631
TO_UTM = Transformer.from_crs(4326, EPSG, always_xy=True).transform
CAL = {'scale': 0.0001, 'offset': -0.1}


def _tif(data, transform, dtype):
    with MemoryFile() as memory:
        with memory.open(driver='GTiff', width=data.shape[1], height=data.shape[0], count=1, dtype=dtype,
                         crs=f'EPSG:{EPSG}', transform=transform, nodata=0) as out:
            out.write(data.astype(dtype), 1)
        return memory.read()


def scene(area, ndvi=0.75, bare=0.0, water=0.0, cloud=0.0, seed=0):
    """Synthetic red/nir/scl windows over an area with the given surface mix."""
    rng = np.random.default_rng(seed)
    minx, miny, maxx, maxy = shape(area).bounds
    (x0, y0), (x1, y1) = TO_UTM(minx, maxy), TO_UTM(maxx, miny)
    left, top = np.floor(x0 / 20) * 20 - 40, np.ceil(y0 / 20) * 20 + 40
    width = int(np.ceil((x1 - left) / 10)) + 8; width += width % 2
    height = int(np.ceil((top - y1) / 10)) + 8; height += height % 2
    draw = rng.random((height, width))
    surface = np.where(draw < water, 2, np.where(draw < water + bare, 1, 0))  # 0 veg, 1 bare, 2 water
    target = np.where(surface == 0, ndvi + rng.normal(0, 0.04, draw.shape),
                      np.where(surface == 1, 0.1 + rng.normal(0, 0.03, draw.shape), -0.3))
    red_r = np.where(surface == 2, 0.04, np.where(surface == 1, 0.2, 0.05))
    nir_r = red_r * (1 + target) / (1 - target)
    to_dn = lambda r: np.clip(np.round((r - CAL['offset']) / CAL['scale']), 1, 65535)
    scl10 = np.where(surface == 2, 6, np.where(surface == 1, 5, 4))
    scl = scl10[::2, ::2].copy()
    scl[rng.random(scl.shape) < cloud] = 9
    t10, t20 = from_origin(left, top, 10, 10), from_origin(left, top, 20, 20)
    green_r = np.where(surface == 2, 0.05, np.where(surface == 1, 0.17, 0.08 + 0.04 * (ndvi - 0.2)))
    blue_r = np.where(surface == 2, 0.06, np.where(surface == 1, 0.13, 0.04))
    cloudy = np.repeat(np.repeat(scl == 9, 2, axis=0), 2, axis=1)[:height, :width]
    for band in (red_r, green_r, blue_r):
        band[cloudy] = 0.32
    return {'red_window': _tif(to_dn(red_r), t10, 'uint16'), 'nir_window': _tif(to_dn(nir_r), t10, 'uint16'),
            'green_window': _tif(to_dn(green_r), t10, 'uint16'), 'blue_window': _tif(to_dn(blue_r), t10, 'uint16'),
            'scl_window': _tif(scl, t20, 'uint8')}


class FakeSatellite:
    """Stands in for discovery, acquisition and retained-artifact reads."""

    def __init__(self, plans):
        self.plans, self.artifacts, self.count = plans, {}, 0

    def discover(self, area, temporal):
        year = int(temporal['start'][:4])
        centre = shape(area).centroid
        ref = min(self.plans, key=lambda r: centre.distance(gain_register.footprint(self.plans[r]['site'])[0].centroid))
        candidates = []
        for i, surface in enumerate(self.plans[ref]['seasons'].get(year, [])):
            sid = f'S2B_T31UCU_{year}07{10+i:02d}T110619_L2A'
            candidates.append({'scene_id': sid, 'scene_metadata_sha256': f'{i:064x}',
                               'observation_time': f'{year}-07-{10+i:02d}T11:06:19Z',
                               # Scene-wide cloud is only a hint; 'hint' lets a fixture make it misleading.
                               'scene_cloud_cover_percent': surface.get('hint', surface.get('cloud', 0)) * 100,
                               '_surface': surface, '_ref': ref})
        self._last = {c['scene_id']: c for c in candidates}
        return {'candidates': candidates, 'selection_complete': True}

    def acquire(self, org, request):
        c = self._last[request['scene_id']]
        self.count += 1
        aid = f'acq-{self.count}'
        surface = {k: v for k, v in c['_surface'].items() if k != 'hint'}
        self.artifacts[aid] = scene(request['area'], seed=self.count, **surface)
        return {'acquisition_id': aid, 'state': 'succeeded',
                'result': {'bands': {'red': {'calibration': dict(CAL)}, 'nir': {'calibration': dict(CAL)}}}}

    def read_artifact(self, org, acquisition_id, name):
        return self.artifacts[acquisition_id][name]


def demo_register():
    """Synthetic register rows plus each site's planned surfaces per season.

    Each site lists the surfaces seen in its baseline season (the first full growing
    season after registration) and in the latest season (2026).
    """
    plans = [
        # ref suffix, lat, lon, ha, registered, baseline surfaces, latest surfaces
        ('001', 52.70, 1.10, 12.4, '2024-03-14', [{'ndvi': 0.72}], [{'ndvi': 0.78}]),
        ('002', 52.72, 1.04, 6.1, '2024-05-02', [{'ndvi': 0.70}], [{'ndvi': 0.18, 'bare': 0.7}]),
        ('003', 52.66, 1.18, 3.3, '2024-07-21', [{'ndvi': 0.74}], [{'ndvi': 0.76}]),
        ('004', 52.75, 1.12, 21.0, '2024-09-09', [{'ndvi': 0.69}], [{'ndvi': 0.72}]),
        ('005', 52.68, 0.98, 4.8, '2024-11-30', [{'ndvi': 0.66, 'water': 0.35}], [{'ndvi': 0.68, 'water': 0.02}]),
        ('006', 52.63, 1.07, 9.2, '2025-01-17', [{'ndvi': 0.73}], [{'ndvi': 0.71}]),
        ('007', 52.74, 1.20, 2.6, '2025-02-26', [{'ndvi': 0.75}], [{'ndvi': 0.77}]),
        ('008', 52.69, 1.25, 7.7, '2025-04-03', [{'ndvi': 0.71}], [{'ndvi': 0.74, 'cloud': 0.6}, {'ndvi': 0.73, 'cloud': 0.5}]),
        ('009', 52.71, 0.94, 0.3, '2025-04-29', [], []),
        ('010', 52.65, 1.02, 15.5, '2025-06-12', [{'ndvi': 0.68}], []),
        ('011', 52.77, 1.06, 5.4, '2025-07-08', [{'ndvi': 0.74, 'cloud': 0.7, 'hint': 0}, {'ndvi': 0.73, 'hint': 0.1}], []),
        ('012', 52.62, 1.15, 8.9, '2025-03-19', [{'ndvi': 0.72}], [{'ndvi': 0.24, 'bare': 0.45}]),
        ('013', 52.73, 0.99, 1.9, '2025-10-02', [{'ndvi': 0.22, 'bare': 0.6}], []),
        ('014', 52.67, 1.22, 0.4, '2025-11-15', [], []),
        ('015', 52.70, 1.30, 11.2, '2026-02-10', [{'ndvi': 0.71}], []),
        ('016', 52.76, 1.16, 3.9, '2026-05-21', [{'ndvi': 0.73}], []),
    ]
    rows = [{'BGS Reference': f'BGS-99000{p[0]}', 'LPA': LPA, 'Latitude': p[1], 'Longitude': p[2],
             'Site Area (ha)': p[3], 'Published to BGS Register': p[4]} for p in plans]
    seasons = {}
    for ref, _, _, _, registered, base, latest in plans:
        year = gain_monitor.baseline_year({'registered': registered})
        entry = {year: base} if base else {}
        if latest and year < 2026:
            entry[2026] = latest
        seasons[f'BGS-99000{ref}'] = entry
    # Registration-year image for one late-registered site: green before, bare at baseline.
    seasons['BGS-99000013'][2025] = [{'ndvi': 0.74}]
    return rows, seasons


def build(today=date(2026, 12, 8)):
    rows, seasons = demo_register()
    snap = gain_register.snapshot(json.dumps(rows), 'synthetic-register.json', retrieved='2026-12-08',
                                  source={'name': 'Synthetic register (illustrative)', 'publisher': 'Terrene',
                                          'licence': 'not applicable', 'attribution': ''})
    plans = {s['reference']: {'site': s, 'seasons': seasons[s['reference']]} for s in snap['sites']}
    fake = FakeSatellite(plans)
    return gain_monitor.run_council('demo', snap, LPA, discover=fake.discover, acquire=fake.acquire,
                                    read_artifact=fake.read_artifact, today=today)


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    out = Path(argv[0] if argv else 'docs/examples/gain-sites-demo.html')
    summary = build()
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(gain_report.render(summary, generated='8 December 2026', synthetic=True))
    print(out, summary['counts'])


if __name__ == '__main__':
    main()
