// Pure helpers for the Terrene Monitor council view (tested with node --test).

export type MonitorStatus =
  | 'changed'
  | 'on_track'
  | 'baseline_recorded'
  | 'cant_tell'
  | 'not_checked';

export const STATUS_ORDER: MonitorStatus[] = [
  'changed',
  'on_track',
  'baseline_recorded',
  'cant_tell',
  'not_checked',
];

export const STATUS_META: Record<
  MonitorStatus,
  { label: string; colour: string; note: string }
> = {
  changed: {
    label: 'Changed: visit',
    colour: '#c4553b',
    note: 'Visible change since registration. Visit these first.',
  },
  on_track: {
    label: 'On track',
    colour: '#1f7a5a',
    note: 'No large change seen from satellite. Not a condition assessment.',
  },
  baseline_recorded: {
    label: 'Baseline recorded',
    colour: '#5b7fa6',
    note: 'First full season after registration captured. Compared from next season.',
  },
  cant_tell: {
    label: "Can't tell",
    colour: '#8b95a0',
    note: 'Satellite evidence was not enough to say.',
  },
  not_checked: {
    label: 'Not checked yet',
    colour: '#c9c3b5',
    note: 'No check has been run since this site was imported.',
  },
};

export type EarlyWarning = {
  from: string;
  to: string;
  reasons: string[];
  note: string;
};

export type SiteProperties = {
  reference: string;
  lpa: string;
  area_ha: number | null;
  registered: string | null;
  status: MonitorStatus;
  status_label: string;
  reasons: string[];
  footprint_precision: string;
  early_warning?: EarlyWarning | null;
  last_visit: {
    visited: string;
    outcome: string;
    outcome_label: string;
  } | null;
  latitude: number;
  longitude: number;
};

export function filterSites(
  sites: SiteProperties[],
  status: MonitorStatus | 'all',
  query: string,
): SiteProperties[] {
  const q = query.trim().toLowerCase();
  return sites
    .filter((s) => status === 'all' || s.status === status)
    .filter(
      (s) =>
        !q ||
        s.reference.toLowerCase().includes(q) ||
        s.reasons.some((r) => r.toLowerCase().includes(q)),
    )
    .sort(
      (a, b) =>
        STATUS_ORDER.indexOf(a.status) - STATUS_ORDER.indexOf(b.status) ||
        a.reference.localeCompare(b.reference),
    );
}

// A visit recorded after the latest check counts as followed up.
export function needsVisit(site: SiteProperties, runCreated?: string | null) {
  if (site.status !== 'changed') return false;
  if (!site.last_visit || !runCreated) return true;
  return site.last_visit.visited < runCreated.slice(0, 10);
}

export function formatMonth(value?: string | null) {
  if (!value) return '–';
  const d = new Date(value.slice(0, 10) + 'T00:00:00Z');
  if (Number.isNaN(d.getTime())) return '–';
  return d.toLocaleDateString('en-GB', {
    month: 'short',
    year: 'numeric',
    timeZone: 'UTC',
  });
}

export function precisionLabel(precision: string) {
  return precision === 'mapped_boundary'
    ? 'Mapped boundary'
    : precision === 'approximate_circle_from_point_and_area'
      ? 'Approximate area (register point and size)'
      : 'No location';
}
