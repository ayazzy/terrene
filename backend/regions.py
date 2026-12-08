"""Named reference-data import regions.

A region names the bounded extents used when importing reference overlay
datasets. ``oxford-pilot`` reproduces the original fixed Oxfordshire pilot and
Oxford flood corridor exactly; datasets imported before regions existed carry no
``region`` metadata and are read as that region.

Regions are import extents, not claims of complete ecological or catchment
coverage. A boundary is only treated as covered by a dataset when the dataset's
recorded extent fully contains it.
"""
from shapely.geometry import box, shape

DEFAULT_REGION = 'oxford-pilot'

REGIONS = {
    'oxford-pilot': {
        'label': 'Oxfordshire pilot',
        'bbox': [-1.65, 51.5, -0.85, 52.05],
        'flood_bbox': [-1.33, 51.72, -1.22, 51.82],
        'openmap_local': True,
        'description': 'Original Oxfordshire pilot extract; flood zones only for the focused Oxford corridor.',
    },
    'wensum': {
        'label': 'River Wensum catchment (Norfolk)',
        'bbox': [0.68, 52.58, 1.38, 52.9],
        'flood_bbox': [0.68, 52.58, 1.38, 52.9],
        'openmap_local': False,
        'description': (
            'Rectangular extent enclosing the River Wensum catchment from its source near '
            'South Raynham to the Yare confluence at Norwich. Approximate rectangle, not the '
            'official catchment polygon; it also contains land outside the catchment.'
        ),
    },
}


def get_region(name):
    try:
        return REGIONS[name]
    except KeyError as error:
        raise ValueError('Unknown import region: ' + str(name) + '. Known regions: ' + ', '.join(sorted(REGIONS))) from error


def dataset_region(row):
    """Region of a stored dataset row; legacy rows predate regions and are the pilot."""
    return ((row.get('metadata') or {}).get('region')) or DEFAULT_REGION


def dataset_covers(row, geometry):
    """Whether an available dataset's recorded import extent fully contains a boundary."""
    metadata = row.get('metadata') or {}
    if row.get('state') != 'available':
        return False
    extent = metadata.get('coverage_geometry')
    region_shape = shape(extent) if extent else (box(*metadata['bbox']) if metadata.get('bbox') else None)
    return bool(region_shape is not None and region_shape.covers(shape(geometry)))
