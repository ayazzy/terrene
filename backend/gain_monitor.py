"""gain_site_change_check_v2: has a registered gain site visibly changed since its baseline?

The check compares two retained Sentinel-2 captures of the same site, both from the
growing season (May to September): a baseline from the first full growing season
after registration, and the latest season. It reports each site as changed (visit
it), on track (no large change seen), baseline recorded (first season captured,
nothing to compare yet) or can't tell, always with reasons and unknowns.

v1 used the registration-year season as the baseline, which predates the works for
sites registered after the summer. Saved v1 results keep their own version label. It flags sites for a
visit; it does not judge habitat condition and does not replace a visit.

Thresholds are working assumptions, recorded in every result by version and
signature, and documented in docs/GAIN-SITE-MONITOR-V1.md.
"""
from datetime import date
import hashlib
import json
import math

import numpy as np
import rasterio
from rasterio.features import geometry_mask
from rasterio.io import MemoryFile
from pyproj import Transformer
from shapely.geometry import mapping, shape
from shapely.ops import transform

from backend.gain_register import footprint

MODULE_VERSION = 'gain_site_change_check_v2'
STATS_VERSION = 'sentinel2_site_season_stats_v1'
STATUSES = ('changed', 'on_track', 'baseline_recorded', 'cant_tell')
STATUS_LABELS = {'changed': 'Changed: visit', 'on_track': 'On track',
                 'baseline_recorded': 'Baseline recorded', 'cant_tell': "Can't tell"}
CLEAR_SCL = {4: 'vegetation', 5: 'not_vegetated', 6: 'water'}
SEASON = ('05-01', '09-30')
DEFAULT_CONFIG = {
    'min_area_ha': 0.5,
    'min_clear_fraction': 0.7,
    'min_clear_cells': 20,
    'ndvi_drop': 0.2,
    'ndvi_low': 0.5,
    'bare_ndvi': 0.2,
    'bare_rise': 0.3,
    'water_shift': 0.2,
    'max_capture_attempts': 4,
    # Registered before this month: that year's growing season is the first full one after registration.
    'baseline_before_month': 5,
}


def config_signature(config):
    return hashlib.sha256(json.dumps(config, sort_keys=True).encode()).hexdigest()[:16]


def _open(content):
    memory = MemoryFile(content)
    return memory, memory.open()


def season_stats(red, nir, scl, area, calibration=None, config=DEFAULT_CONFIG):
    """Summarise one capture over a WGS84 area from window GeoTIFF bytes.

    red/nir are 10 m native DN windows, scl the 20 m provider classification.
    A 10 m cell counts as clear only when its SCL cell is vegetation, not
    vegetated or water. Cloud, shadow, nodata and unclassified cells are not
    clear ground and are never treated as zero.
    """
    calibration = calibration or {}
    handles = [_open(c) for c in (red, nir, scl)]
    try:
        (_, r), (_, n), (_, s) = handles
        epsg = r.crs.to_epsg()
        polygon = transform(Transformer.from_crs(4326, epsg, always_xy=True).transform,
                            shape(area).segmentize(0.001))
        red_dn, nir_dn = r.read(1).astype('float64'), n.read(1).astype('float64')
        inside = geometry_mask([mapping(polygon)], out_shape=red_dn.shape, transform=r.transform, invert=True)
        cells = int(inside.sum())
        if not cells:
            return {'stats_version': STATS_VERSION, 'area_cells': 0, 'clear_cells': 0, 'clear_fraction': None}
        rows, cols = np.nonzero(inside)
        xs, ys = rasterio.transform.xy(r.transform, rows, cols)
        srows, scols = rasterio.transform.rowcol(s.transform, xs, ys)
        srows, scols = np.asarray(srows), np.asarray(scols)
        scl_data = s.read(1)
        within = (srows >= 0) & (srows < scl_data.shape[0]) & (scols >= 0) & (scols < scl_data.shape[1])
        classes = np.zeros(cells, dtype='uint8')
        classes[within] = scl_data[srows[within], scols[within]]
        red_v, nir_v = red_dn[rows, cols], nir_dn[rows, cols]
        clear = np.isin(classes, list(CLEAR_SCL)) & (red_v > 0) & (nir_v > 0)
        out = {'stats_version': STATS_VERSION, 'area_cells': cells, 'clear_cells': int(clear.sum()),
               'clear_fraction': round(float(clear.mean()), 4),
               'scl_shares': {name: round(float((classes == code).mean()), 4) for code, name in CLEAR_SCL.items()},
               'cloud_or_shadow_share': round(float(np.isin(classes, [3, 8, 9, 10]).mean()), 4)}
        if not clear.any():
            return {**out, 'ndvi_median': None, 'bare_share': None, 'water_share': None}
        def reflectance(values, key):
            cal = calibration.get(key, {})
            return values * cal.get('scale', 0.0001) + cal.get('offset', -0.1)
        red_r, nir_r = reflectance(red_v[clear], 'red'), reflectance(nir_v[clear], 'nir')
        total = nir_r + red_r
        safe = np.abs(total) > 1e-6
        ndvi = np.full(total.shape, np.nan)
        ndvi[safe] = (nir_r[safe] - red_r[safe]) / total[safe]
        water = classes[clear] == 6
        land_ndvi = ndvi[~water & np.isfinite(ndvi)]
        return {**out,
                'ndvi_median': round(float(np.median(land_ndvi)), 4) if len(land_ndvi) else None,
                'ndvi_p25': round(float(np.percentile(land_ndvi, 25)), 4) if len(land_ndvi) else None,
                'bare_share': round(float((land_ndvi < config['bare_ndvi']).sum() / len(water)), 4),
                'water_share': round(float(water.mean()), 4)}
    finally:
        for memory, dataset in handles:
            dataset.close(); memory.close()


def true_colour_png(blue, green, red, area, size=256):
    """A true-colour PNG of one capture window with the checked area outlined.

    Reflectance 0 to 0.3 is stretched to 0 to 255; nodata stays black. This is a
    picture for people, not a measurement.
    """
    from rasterio.features import rasterize
    from shapely.geometry import shape as as_shape
    bands, profile = [], None
    for content in (red, green, blue):
        memory, dataset = _open(content)
        try:
            data = dataset.read(1).astype('float64')
            profile = profile or (dataset.transform, dataset.crs.to_epsg(), data.shape)
        finally:
            dataset.close(); memory.close()
        reflectance = data * 0.0001 - 0.1
        bands.append(np.where(data == 0, 0, np.clip(reflectance / 0.3 * 255, 0, 255)))
    affine, epsg, shape_ = profile
    polygon = transform(Transformer.from_crs(4326, epsg, always_xy=True).transform, as_shape(area))
    outline = rasterize([(polygon.boundary.buffer(abs(affine.a) * 0.6), 1)], out_shape=shape_, transform=affine)
    rgb = np.stack(bands).astype('uint8')
    rgb[0][outline == 1], rgb[1][outline == 1], rgb[2][outline == 1] = 255, 214, 10
    scale = max(1, size // max(shape_))
    if scale > 1:
        rgb = rgb.repeat(scale, axis=1).repeat(scale, axis=2)
    import warnings
    with warnings.catch_warnings(), MemoryFile() as memory:
        warnings.simplefilter('ignore', rasterio.errors.NotGeoreferencedWarning)
        with memory.open(driver='PNG', width=rgb.shape[2], height=rgb.shape[1], count=3, dtype='uint8') as out:
            out.write(rgb)
        return memory.read()


def _usable(stats, config):
    return (stats is not None and stats.get('clear_fraction') is not None
            and stats['clear_fraction'] >= config['min_clear_fraction']
            and stats['clear_cells'] >= config['min_clear_cells'])


def check_site(site, baseline=None, latest=None, config=DEFAULT_CONFIG):
    """Classify one site from two season captures (each {'scene_id','observation_time','stats'})."""
    geometry, precision = footprint(site)
    reasons, unknowns, signals = [], [], []
    unknowns.append('Habitat condition and species cannot be judged from 10 m imagery.')
    unknowns.append('Scrub encroachment and gradual change are not detected by this version.')
    if precision != 'mapped_boundary':
        unknowns.append('The register publishes the boundary only as a map image, so Terrene checked a circle of the registered area around the registered point.')
    result = {'module_version': MODULE_VERSION, 'config_signature': config_signature(config),
              'reference': site['reference'], 'lpa': site['lpa'], 'area_ha': site.get('area_ha'),
              'registered': site.get('registered'), 'footprint_precision': precision,
              'baseline': baseline, 'latest': latest, 'signals': signals, 'reasons': reasons, 'unknowns': unknowns}
    def done(status):
        result['status'] = status
        return result
    if geometry is None:
        reasons.append('The register gives no boundary or area, so there is nothing to check.')
        return done('cant_tell')
    if (site.get('area_ha') or 0) < config['min_area_ha']:
        reasons.append(f"The site is {site.get('area_ha')} ha, below the {config['min_area_ha']} ha that 10 m imagery can check reliably.")
        return done('cant_tell')
    same_season = bool(baseline and latest and baseline.get('observation_time') and latest.get('observation_time')
                       and baseline['observation_time'][:4] == latest['observation_time'][:4])
    checks = (('baseline', baseline),) if same_season else (('baseline', baseline), ('latest', latest))
    for label, capture in checks:
        if not capture:
            reasons.append(f'No usable cloud-free {label} image was found in the growing season.')
            return done('cant_tell')
        if not _usable(capture.get('stats'), config):
            share = (capture.get('stats') or {}).get('clear_fraction')
            reasons.append(f"The {label} image is too cloudy over the site ({'unknown' if share is None else round(share*100)}% clear ground).")
            return done('cant_tell')
    if same_season:
        year = int(baseline['observation_time'][:4])
        reasons.append(f"Baseline recorded from the {year} growing season. The first comparison comes after the {year + 1} season.")
        return done('baseline_recorded')
    b, l = baseline['stats'], latest['stats']
    if b.get('ndvi_median') is None or l.get('ndvi_median') is None:
        reasons.append('Too little clear land in one image to measure vegetation.')
        return done('cant_tell')
    found, found_reasons = change_signals(b, l, config)
    signals.extend(found); reasons.extend(found_reasons)
    if signals:
        return done('changed')
    reasons.append('No large change in vegetation, bare ground or open water.')
    return done('on_track')


def change_signals(b, l, config=DEFAULT_CONFIG):
    """Change signals between two usable season stats: (signals, reasons)."""
    signals, reasons = [], []
    drop = b['ndvi_median'] - l['ndvi_median']
    if drop >= config['ndvi_drop'] and l['ndvi_median'] < config['ndvi_low']:
        signals.append('vegetation_loss')
        reasons.append(f"Green vegetation fell sharply (NDVI {b['ndvi_median']:.2f} to {l['ndvi_median']:.2f}), which fits ploughing, building or clearance.")
    if l['bare_share'] - b['bare_share'] >= config['bare_rise']:
        signals.append('bare_ground')
        reasons.append(f"Bare ground rose from {round(b['bare_share']*100)}% to {round(l['bare_share']*100)}% of the clear site.")
    shift = l['water_share'] - b['water_share']
    if shift <= -config['water_shift']:
        signals.append('water_loss')
        reasons.append(f"Open water fell from {round(b['water_share']*100)}% to {round(l['water_share']*100)}% of the clear site, which may mean drainage.")
    elif shift >= config['water_shift']:
        signals.append('water_gain')
        reasons.append(f"Open water rose from {round(b['water_share']*100)}% to {round(l['water_share']*100)}% of the clear site.")
    return signals, reasons


EARLY_WARNING_VERSION = 'pre_baseline_change_note_v1'


def early_warning(pre, after, config=DEFAULT_CONFIG):
    """A note, never a status: large change between the registration-year season and a later one.

    For sites registered after the growing season, the registration-year image
    predates the obligation and often the works, so a drop may be the habitat works
    themselves rather than damage. It is shown so it is not hidden until the next
    comparison.
    """
    if not (pre and after and _usable(pre.get('stats'), config) and _usable(after.get('stats'), config)):
        return None
    b, l = pre['stats'], after['stats']
    if b.get('ndvi_median') is None or l.get('ndvi_median') is None:
        return None
    signals, reasons = change_signals(b, l, config)
    if not signals:
        return None
    return {'version': EARLY_WARNING_VERSION, 'from': pre['observation_time'], 'to': after['observation_time'],
            'scene_ids': [pre['scene_id'], after['scene_id']], 'signals': signals, 'reasons': reasons,
            'note': ('Change between the registration-year image and a later one. That image predates the baseline, '
                     'so this may be the habitat works themselves. Worth a look; not counted as changed.')}


def summarise(results):
    counts = {s: sum(r['status'] == s for r in results) for s in STATUSES}
    order = {s: i for i, s in enumerate(STATUSES)}
    ranked = sorted(results, key=lambda r: (order[r['status']], r['reference']))
    return {'module_version': MODULE_VERSION, 'site_count': len(results), 'counts': counts,
            'checked_area_ha': round(sum(r['area_ha'] or 0 for r in results if r['status'] != 'cant_tell'), 2),
            'results': ranked}


def season_window(year):
    return {'mode': 'interval', 'start': f'{year}-{SEASON[0]}T00:00:00Z', 'end': f'{year}-{SEASON[1]}T23:59:59Z'}


def baseline_year(site, config=DEFAULT_CONFIG):
    """The first full growing season after registration (works start if no registration date)."""
    anchor = site.get('registered') or site.get('works_start')
    if not anchor:
        return None
    year, month = int(anchor[:4]), int(anchor[5:7])
    return year if month < config['baseline_before_month'] else year + 1


def latest_season_year(today=None):
    today = today or date.today()
    return today.year if today.month >= 10 else today.year - 1


def capture_season(org, site, year, *, discover, acquire, read_artifact, config=DEFAULT_CONFIG, chip=None):
    """Find the clearest retained capture over the site in one season, or None.

    Candidates are tried in order of scene-wide cloud cover, which is only a hint;
    local clear ground is measured from each retained capture. Every attempt is
    returned so a reader can see what was tried.
    """
    geometry, _ = footprint(site)
    area = mapping(geometry)
    temporal = season_window(year)
    found = discover(area, temporal)
    attempts = []
    candidates = sorted(found['candidates'], key=lambda c: (c['scene_cloud_cover_percent'], c['observation_time']))
    for candidate in candidates[:config['max_capture_attempts']]:
        request = {'contract_version': 'geographic_satellite_request_v1',
                   'source_id': 'copernicus.sentinel2_c1_l2a_earthsearch',
                   'adapter_version': 'sentinel2_c1_native_window_v1', 'area': area, 'temporal': temporal,
                   'scene_id': candidate['scene_id'], 'scene_metadata_sha256': candidate['scene_metadata_sha256'],
                   'idempotency_key': f"gain-{site['reference']}-{candidate['scene_id']}"}
        summary = acquire(org, request)
        attempt = {'scene_id': candidate['scene_id'], 'observation_time': candidate['observation_time'],
                   'acquisition_id': summary.get('acquisition_id'), 'state': summary.get('state')}
        attempts.append(attempt)
        if summary.get('state') != 'succeeded':
            continue
        load = lambda name: read_artifact(org, attempt['acquisition_id'], name)
        coverage = summary['result']
        calibration = {k: coverage['bands'][k]['calibration'] for k in ('red', 'nir')}
        stats = season_stats(load('red_window'), load('nir_window'), load('scl_window'), area, calibration, config)
        attempt['stats'] = stats
        if _usable(stats, config):
            image = None
            if chip is not None:
                try:
                    image = chip(true_colour_png(load('blue_window'), load('green_window'), load('red_window'), area))
                except Exception:
                    image = None  # A missing picture never changes the check.
            return {'scene_id': candidate['scene_id'], 'observation_time': candidate['observation_time'],
                    'acquisition_id': attempt['acquisition_id'], 'stats': stats, 'usable': True, 'image': image,
                    'attempts': attempts, 'discovery_complete': found.get('selection_complete')}
    measured = [a for a in attempts if a.get('stats')]
    if not measured:
        return None
    # No capture was clear enough: keep the clearest one so the reader sees why.
    best = max(measured, key=lambda a: (a['stats'].get('clear_fraction') or 0))
    return {'scene_id': best['scene_id'], 'observation_time': best['observation_time'],
            'acquisition_id': best['acquisition_id'], 'stats': best['stats'], 'usable': False,
            'attempts': attempts, 'discovery_complete': found.get('selection_complete')}


def run_council(org, snapshot_data, lpa, *, discover, acquire, read_artifact, today=None, config=DEFAULT_CONFIG, chip=None):
    latest_year = latest_season_year(today)
    results = []
    for site in (s for s in snapshot_data['sites'] if s['lpa'] == lpa):
        year = baseline_year(site, config)
        geometry, _ = footprint(site)
        if year is None:
            results.append({**check_site(site, None, None, config), 'status': 'cant_tell',
                            'reasons': ['The register gives no registration date to set a baseline from.']})
            continue
        if geometry is None or (site.get('area_ha') or 0) < config['min_area_ha']:
            results.append(check_site(site, None, None, config))
            continue
        if year > latest_year:
            results.append({**check_site(site, None, None, config), 'status': 'cant_tell', 'baseline_season': year,
                            'reasons': [f'The first full growing season after registration is {year}, so Terrene will record the baseline then.']})
            continue
        kwargs = dict(discover=discover, acquire=acquire, read_artifact=read_artifact, config=config, chip=chip)
        baseline = capture_season(org, site, year, **kwargs)
        latest = capture_season(org, site, latest_year, **kwargs) if latest_year > year else baseline
        result = check_site(site, baseline, latest, config)
        result['captures'] = {'baseline': baseline, 'latest': latest}
        anchor_year = int((site.get('registered') or site.get('works_start'))[:4])
        if anchor_year < year:
            pre = capture_season(org, site, anchor_year, **kwargs)
            after = latest if (latest_year > year and latest and latest.get('usable')) else baseline
            note = early_warning(pre, after, config)
            result['captures']['pre_baseline'] = pre
            if note:
                result['early_warning'] = note
        result['baseline_season'] = year
        results.append(result)
    return {**summarise(results), 'lpa': lpa, 'latest_season': latest_year,
            'config': config, 'config_signature': config_signature(config),
            'register': {k: snapshot_data[k] for k in ('snapshot_version', 'source', 'source_file', 'retrieved')}}
