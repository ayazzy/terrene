import test from 'node:test';
import assert from 'node:assert/strict';
import {
  filterSites,
  formatMonth,
  needsVisit,
  precisionLabel,
} from '../app/monitor-state.ts';

const site = (reference, status, extra = {}) => ({
  reference,
  lpa: 'Example',
  area_ha: 3,
  registered: '2024-05-01',
  status,
  status_label: status,
  reasons: [],
  footprint_precision: 'approximate_circle_from_point_and_area',
  last_visit: null,
  latitude: 52.7,
  longitude: 1.1,
  ...extra,
});

test('sites sort changed first and filter by status and text', () => {
  const sites = [
    site('BGS-3', 'on_track'),
    site('BGS-2', 'cant_tell', { reasons: ['too cloudy'] }),
    site('BGS-1', 'changed'),
  ];
  assert.deepEqual(
    filterSites(sites, 'all', '').map((s) => s.reference),
    ['BGS-1', 'BGS-3', 'BGS-2'],
  );
  assert.deepEqual(
    filterSites(sites, 'changed', '').map((s) => s.reference),
    ['BGS-1'],
  );
  assert.deepEqual(
    filterSites(sites, 'all', 'cloudy').map((s) => s.reference),
    ['BGS-2'],
  );
});

test('a changed site needs a visit until one is recorded after the check', () => {
  const run = '2026-12-08T10:00:00Z';
  assert.equal(needsVisit(site('a', 'changed'), run), true);
  const visited = { visited: '2026-12-09', outcome: 'x', outcome_label: 'x' };
  assert.equal(
    needsVisit(site('a', 'changed', { last_visit: visited }), run),
    false,
  );
  const old = { ...visited, visited: '2026-01-01' };
  assert.equal(
    needsVisit(site('a', 'changed', { last_visit: old }), run),
    true,
  );
  assert.equal(needsVisit(site('a', 'on_track'), run), false);
});

test('labels', () => {
  assert.equal(formatMonth('2026-07-10T11:06:19Z'), 'Jul 2026');
  assert.equal(formatMonth(null), '–');
  assert.equal(precisionLabel('mapped_boundary'), 'Mapped boundary');
});
