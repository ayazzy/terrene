"""Render the ILLUSTRATIVE Catchment Screen demo report from synthetic inputs.

Every field and value here is synthetic. Fields are generated around a made-up
river line near the Wensum so the map reads like a landholding, and every
finding is flagged synthetic so the report prints an illustrative banner. No
database, network or real evidence is used.

    python -m scripts.render_demo_catchment_report [output.html]
"""
import sys
from pathlib import Path

from pyproj import Transformer
from shapely.geometry import LineString, Polygon, mapping
from shapely.ops import transform

from backend.catchment_report import render
from backend.land_opportunities import screen_holding

TO_WGS = Transformer.from_crs(27700, 4326, always_xy=True).transform
RIVER = LineString([(599950, 319960), (600350, 319900), (600700, 319990), (601050, 319880), (601400, 319940), (601800, 319870), (602150, 319930)])
DRAIN = LineString([(601050, 319880), (601020, 320250), (601080, 320520), (601040, 320780)])
WATER = RIVER.union(DRAIN)
NAMES = ['Mill Meadow', 'Long Holme', 'Carr Field', 'Church Piece', 'Brick Kiln', 'Low Marsh', 'Spring Close',
         'Upper Breck', 'Hall Field', 'Ten Acres', 'Water Lane', 'Fen Piece', 'Pightle', 'Top Field', 'Gravel Pit',
         'Osier Carr', 'Broad Meadow', 'Heath Field', 'Staithe Field', 'Wood Close', 'Common Piece', 'Dairy Field']


def field_polygons():
    fields, x0, y0 = [], 600000, 320000
    widths = [160, 210, 150, 240, 170, 180, 150, 230]
    heights = [230, 260, 220, 250]
    for row, height in enumerate(heights):
        x = x0 + (row % 2) * 40
        y = y0 + sum(heights[:row]) + row * 12
        for col in range(6):
            w = widths[(col + 2 * row) % len(widths)]
            skew = ((col + row) % 3 - 1) * 22
            fields.append(Polygon([(x, y), (x + w, y + skew), (x + w + 12, y + height), (x - 8, y + height - skew)]))
            x += w + 14
    return fields[:len(NAMES)]


def synthetic_result(i, poly):
    d = poly.distance(WATER)
    d_river = poly.distance(RIVER)
    near = max(0.0, 1 - d_river / 700)
    slope = round(0.5 + d_river / 160 + (i % 3) * 0.35, 2)
    flood = round(min(1.0, max(0.0, near * 1.4 - 0.55)), 2)
    cover = 'grassland' if i % 5 == 1 else ('woodland' if i == 19 else 'arable')
    sssi = 0.35 if i == 3 else 0.0
    phi = 0.7 if i == 1 else (0.08 if i == 8 else 0.0)

    def overlay(key, fraction):
        return {'key': key, 'coverage': 'covered', 'measured': fraction, 'fraction': fraction, 'synthetic': True,
                'dataset': f'SYNTHETIC {key}', 'publisher': 'Synthetic demo input', 'dataset_version': f'synthetic-{key}'}

    def obs(i_, v):
        return [{'id': f'o{i_}', 'value': v}]

    env = {'terrain.slope_deg': slope, 'hydrology.distance_to_water_m': round(d, 0),
           'land_use.current_cover': cover, 'land_use.developed_fraction': 0.0,
           'hydrology.within_100m_watercourse_fraction': round(max(0.0, min(1.0, (100 - d) / 300 + 0.2)) if d < 100 else 0.0, 2)}
    normalized, selected = {}, {}
    for k, (variable, value) in enumerate(env.items()):
        domain, name = variable.split('.', 1)
        normalized.setdefault(domain, {})[name] = obs(k, value)
        selected[variable] = f'o{k}'
    area = round(poly.area / 10000, 2)
    return {'area_ha': area, 'geometry': mapping(transform(TO_WGS, poly)),
            'findings': [overlay('sssi', sssi), overlay('woodland', 0.0), overlay('woodland_revised', 0.0),
                         overlay('priority_habitats', phi), overlay('flood', flood)],
            'environmental_state': {'normalized': normalized, 'selected': selected, 'derived': {}}}


def main(out):
    fields = []
    for i, (name, poly) in enumerate(zip(NAMES, field_polygons())):
        result = synthetic_result(i, poly)
        fields.append({'site_id': f'demo-{i}', 'name': name, 'site': {'geometry': result['geometry']},
                       'assessment': {'id': f'synthetic-{i}', 'state': 'completed', 'result': result}})
    screen = screen_holding(fields)
    sources = [{'dataset': 'SYNTHETIC demo inputs (no real evidence)', 'publisher': 'Terrene demo generator',
                'retrieved': '', 'dataset_version': 'synthetic'}]
    river = [{'geometry': mapping(transform(TO_WGS, RIVER)), 'label': 'Synthetic river (illustrative)'},
             {'geometry': mapping(transform(TO_WGS, DRAIN)), 'label': 'Synthetic tributary drain (illustrative)'}]
    Path(out).write_text(render('Illustrative Wensum holding (synthetic)', screen, sources, generated='8 December 2026', context=river))
    print(screen['headline'])


if __name__ == '__main__':
    main(sys.argv[1] if len(sys.argv) > 1 else 'docs/examples/catchment-screen-demo.html')
