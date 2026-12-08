'use client';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import * as maplibregl from 'maplibre-gl';
import 'maplibre-gl/dist/maplibre-gl.css';
import type { FeatureCollection } from 'geojson';
import styles from './monitor.module.css';
import {
  STATUS_META,
  STATUS_ORDER,
  filterSites,
  formatMonth,
  needsVisit,
  precisionLabel,
  type EarlyWarning,
  type MonitorStatus,
  type SiteProperties,
} from '../monitor-state';

type Overview = {
  lpa: string;
  run: {
    id: string;
    created: string;
    module_version: string;
    latest_season: number;
  } | null;
  counts: Record<MonitorStatus, number>;
  site_count: number;
  sites: FeatureCollection;
};
type Capture = {
  observation_time: string | null;
  scene_id: string | null;
  image?: { sha256: string } | null;
  stats?: {
    ndvi_median?: number | null;
    clear_fraction?: number | null;
  } | null;
};
type Result = {
  run_id: string;
  run_created: string;
  status: MonitorStatus;
  reasons: string[];
  unknowns: string[];
  baseline: Capture | null;
  latest: Capture | null;
  module_version: string;
  config_signature: string;
  early_warning?: EarlyWarning | null;
};
type Visit = {
  id: string;
  visited: string;
  outcome_label: string;
  notes: string;
  recorded_by: string | null;
};
type Detail = {
  site: {
    reference: string;
    lpa: string;
    area_ha: number | null;
    registered: string | null;
    habitats: string | null;
  };
  footprint_precision: string;
  latest: Result | null;
  timeline: Result[];
  visits: Visit[];
  boundaries: {
    version: number;
    created: string;
    source: { filename?: string };
  }[];
  visit_outcomes: Record<string, string>;
};

const token = () =>
  typeof window === 'undefined' ? null : sessionStorage.getItem('crc-token');
const headers = (): Record<string, string> => {
  const t = token();
  return t ? { Authorization: 'Bearer ' + t } : {};
};

async function api<T = unknown>(
  path: string,
  method = 'GET',
  body?: unknown,
): Promise<T> {
  const init: RequestInit = {
    method,
    headers: { 'Content-Type': 'application/json', ...headers() },
  };
  if (body !== undefined) init.body = JSON.stringify(body);
  const r = await fetch('/api' + path, init);
  if (!r.ok) {
    const e = (await r
      .json()
      .catch(() => ({ detail: `Request failed (${r.status})` }))) as {
      detail?: unknown;
    };
    throw Object.assign(
      new Error(typeof e.detail === 'string' ? e.detail : 'Request failed'),
      {
        status: r.status,
      },
    );
  }
  return r.json();
}

async function download(path: string, filename: string, open = false) {
  const r = await fetch('/api' + path, { headers: headers() });
  if (!r.ok) throw new Error(`Export failed (${r.status})`);
  const url = URL.createObjectURL(await r.blob());
  if (open) window.open(url, '_blank');
  else {
    const a = document.createElement('a');
    a.href = url;
    a.download = filename;
    a.click();
  }
  setTimeout(() => URL.revokeObjectURL(url), 60_000);
}

function SiteImage({ sha, label }: { sha?: string | null; label: string }) {
  const [src, setSrc] = useState<string | null>(null);
  useEffect(() => {
    if (!sha) return;
    let url = '';
    void fetch(`/api/monitor/images/${sha}.png`, { headers: headers() })
      .then((r) => (r.ok ? r.blob() : null))
      .then((b) => {
        if (b) {
          url = URL.createObjectURL(b);
          setSrc(url);
        }
      })
      .catch(() => setSrc(null));
    return () => {
      if (url) URL.revokeObjectURL(url);
    };
  }, [sha]);
  return (
    <figure className={styles.figure}>
      {sha && src ? (
        // oxlint-disable-next-line next/no-img-element -- authenticated blob URL, not an optimisable asset
        <img src={src} alt={label} />
      ) : (
        <div className={styles.noImage}>No clear image</div>
      )}
      <figcaption>{label}</figcaption>
    </figure>
  );
}

const PLAIN_STYLE: maplibregl.StyleSpecification = {
  version: 8,
  sources: {},
  layers: [
    { id: 'bg', type: 'background', paint: { 'background-color': '#eef0ea' } },
  ],
};

function basemap(): maplibregl.StyleSpecification | string {
  const configured = process.env.NEXT_PUBLIC_BASEMAP_STYLE_URL?.trim();
  if (configured) return configured;
  if (process.env.NODE_ENV === 'development')
    return 'https://tiles.openfreemap.org/styles/positron';
  return PLAIN_STYLE;
}

function SiteMap({
  sites,
  selected,
  onSelect,
}: {
  sites: FeatureCollection | null;
  selected: string | null;
  onSelect: (ref: string) => void;
}) {
  const box = useRef<HTMLDivElement>(null);
  const map = useRef<maplibregl.Map | null>(null);
  const ready = useRef(false);
  const pending = useRef<(() => void) | null>(null);
  const select = useRef(onSelect);
  useEffect(() => {
    select.current = onSelect;
  }, [onSelect]);

  useEffect(() => {
    if (!box.current) return;
    const m = new maplibregl.Map({
      container: box.current,
      style: basemap(),
      center: [-1.5, 52.8],
      zoom: 6,
      attributionControl: { compact: true },
    });
    m.addControl(
      new maplibregl.NavigationControl({ showCompass: false }),
      'top-left',
    );
    // If the basemap style cannot load, keep the sites usable on a plain background.
    let fellBack = false;
    m.on('error', () => {
      if (!ready.current && !fellBack && !m.isStyleLoaded()) {
        fellBack = true;
        m.setStyle(PLAIN_STYLE);
      }
    });
    m.on('load', () => {
      m.addSource('sites', {
        type: 'geojson',
        data: { type: 'FeatureCollection', features: [] },
      });
      const colour = [
        'match',
        ['get', 'status'],
        ...STATUS_ORDER.flatMap((s) => [s, STATUS_META[s].colour]),
        '#999',
      ] as unknown as maplibregl.ExpressionSpecification;
      m.addSource('site-points', {
        type: 'geojson',
        data: { type: 'FeatureCollection', features: [] },
      });
      m.addLayer({
        id: 'site-fill',
        type: 'fill',
        source: 'sites',
        minzoom: 12,
        paint: { 'fill-color': colour, 'fill-opacity': 0.35 },
      });
      m.addLayer({
        id: 'site-line',
        type: 'line',
        source: 'sites',
        minzoom: 12,
        paint: {
          'line-color': colour,
          'line-width': ['case', ['==', ['get', 'reference'], ''], 4, 2],
        },
      });
      m.addLayer({
        id: 'site-point',
        type: 'circle',
        source: 'site-points',
        maxzoom: 12,
        paint: {
          'circle-color': colour,
          'circle-radius': 6,
          'circle-stroke-color': '#fff',
          'circle-stroke-width': 1.5,
        },
      });
      for (const layer of ['site-fill', 'site-point']) {
        m.on('click', layer, (e) => {
          const ref = e.features?.[0]?.properties?.reference;
          if (ref) select.current(String(ref));
        });
        m.on(
          'mouseenter',
          layer,
          () => (m.getCanvas().style.cursor = 'pointer'),
        );
        m.on('mouseleave', layer, () => (m.getCanvas().style.cursor = ''));
      }
      ready.current = true;
      pending.current?.();
      pending.current = null;
    });
    map.current = m;
    return () => m.remove();
  }, []);

  useEffect(() => {
    const m = map.current;
    if (!m || !sites) return;
    const apply = () => {
      void (m.getSource('sites') as maplibregl.GeoJSONSource).setData(sites);
      // Points for the overview zoom: a circle layer on polygons would draw every vertex.
      void (m.getSource('site-points') as maplibregl.GeoJSONSource).setData({
        type: 'FeatureCollection',
        features: sites.features.map((f) => ({
          type: 'Feature',
          properties: f.properties,
          geometry: {
            type: 'Point',
            coordinates: [f.properties!.longitude, f.properties!.latitude],
          },
        })),
      });
      const points = sites.features.map(
        (f) =>
          [f.properties!.longitude, f.properties!.latitude] as [number, number],
      );
      if (points.length) {
        const b = points.reduce(
          (acc, p) => acc.extend(p),
          new maplibregl.LngLatBounds(points[0], points[0]),
        );
        m.fitBounds(b, { padding: 60, maxZoom: 13, duration: 0 });
      }
    };
    if (ready.current) apply();
    else pending.current = apply;
  }, [sites]);

  useEffect(() => {
    const m = map.current;
    if (!m || !ready.current || !selected || !sites) return;
    m.setPaintProperty('site-line', 'line-width', [
      'case',
      ['==', ['get', 'reference'], selected],
      4,
      2,
    ]);
    const f = sites.features.find((x) => x.properties?.reference === selected);
    if (f)
      m.easeTo({
        center: [f.properties!.longitude, f.properties!.latitude],
        zoom: Math.max(m.getZoom(), 13),
        padding: { right: 430, left: 0, top: 0, bottom: 0 },
      });
  }, [selected, sites]);

  return <div ref={box} className={styles.map} data-testid="monitor-map" />;
}

function VisitForm({
  detail,
  runId,
  onSaved,
}: {
  detail: Detail;
  runId?: string;
  onSaved: () => void;
}) {
  const [visited, setVisited] = useState(new Date().toISOString().slice(0, 10));
  const [outcome, setOutcome] = useState(Object.keys(detail.visit_outcomes)[0]);
  const [notes, setNotes] = useState('');
  const [by, setBy] = useState('');
  const [error, setError] = useState('');
  return (
    <form
      className={styles.visitForm}
      onSubmit={async (e) => {
        e.preventDefault();
        setError('');
        try {
          await api(`/monitor/sites/${detail.site.reference}/visits`, 'POST', {
            visited,
            outcome,
            notes,
            recorded_by: by || null,
            run_id: runId ?? null,
          });
          setNotes('');
          onSaved();
        } catch (err) {
          setError((err as Error).message);
        }
      }}
    >
      <div className={styles.formRow}>
        <label>
          Date
          <input
            type="date"
            value={visited}
            onChange={(e) => setVisited(e.target.value)}
            required
          />
        </label>
        <label>
          Outcome
          <select value={outcome} onChange={(e) => setOutcome(e.target.value)}>
            {Object.entries(detail.visit_outcomes).map(([k, v]) => (
              <option key={k} value={k}>
                {v}
              </option>
            ))}
          </select>
        </label>
      </div>
      <label>
        Recorded by
        <input
          value={by}
          onChange={(e) => setBy(e.target.value)}
          placeholder="Officer name"
        />
      </label>
      <label>
        Notes
        <textarea
          value={notes}
          onChange={(e) => setNotes(e.target.value)}
          rows={3}
        />
      </label>
      {error && <p className={styles.error}>{error}</p>}
      <button className={styles.primary} type="submit">
        Record visit
      </button>
    </form>
  );
}

function SitePanel({
  reference,
  runCreated,
  onClose,
  onChanged,
}: {
  reference: string;
  runCreated?: string;
  onClose: () => void;
  onChanged: () => void;
}) {
  const [detail, setDetail] = useState<Detail | null>(null);
  const load = useCallback(
    () => api<Detail>(`/monitor/sites/${reference}`).then(setDetail),
    [reference],
  );
  useEffect(() => {
    void load();
  }, [load]);
  if (!detail)
    return (
      <aside className={styles.panel}>
        <p className={styles.muted}>Loading…</p>
      </aside>
    );
  const latest = detail.latest;
  const status = (latest?.status ?? 'not_checked') as MonitorStatus;
  return (
    <aside className={styles.panel} data-testid="site-panel">
      <button className={styles.close} onClick={onClose} aria-label="Close">
        ×
      </button>
      <div
        className={styles.badge}
        style={{ background: STATUS_META[status].colour }}
      >
        {STATUS_META[status].label}
      </div>
      <h2>{detail.site.reference}</h2>
      <p className={styles.muted}>
        {detail.site.area_ha ?? '?'} ha · registered{' '}
        {detail.site.registered ?? 'date unknown'} ·{' '}
        {precisionLabel(detail.footprint_precision)}
      </p>
      {detail.site.habitats && (
        <p className={styles.muted}>Habitats: {detail.site.habitats}</p>
      )}
      <section>
        <h3>What we saw</h3>
        <ul>
          {(latest?.reasons ?? ['No check has been run yet.']).map((r) => (
            <li key={r}>{r}</li>
          ))}
        </ul>
        {latest?.early_warning && (
          <div className={styles.attention}>
            <b>Early warning</b> ({formatMonth(latest.early_warning.from)} →{' '}
            {formatMonth(latest.early_warning.to)}):{' '}
            {latest.early_warning.reasons.join(' ')}
            <div className={styles.small}>{latest.early_warning.note}</div>
          </div>
        )}
      </section>
      {latest && (
        <section>
          <h3>Before and after</h3>
          <div className={styles.pair}>
            <SiteImage
              sha={latest.baseline?.image?.sha256}
              label={`Baseline · ${formatMonth(latest.baseline?.observation_time)}`}
            />
            <SiteImage
              sha={latest.latest?.image?.sha256}
              label={`Latest · ${formatMonth(latest.latest?.observation_time)}`}
            />
          </div>
          <p className={styles.small}>
            Sentinel-2 true colour, 10 m. Yellow outline: the area checked.
          </p>
        </section>
      )}
      <section>
        <h3>Change timeline</h3>
        {detail.timeline.length ? (
          <ol className={styles.timeline}>
            {[...detail.timeline].reverse().map((t) => (
              <li key={t.run_id}>
                <span
                  className={styles.dot}
                  style={{ background: STATUS_META[t.status].colour }}
                />
                <b>{STATUS_META[t.status].label}</b> ·{' '}
                {t.latest?.observation_time?.slice(0, 4) ?? 'latest'} season
                check, run {t.run_created.slice(0, 10)}
                <div className={styles.small}>
                  {formatMonth(t.baseline?.observation_time)} →{' '}
                  {formatMonth(t.latest?.observation_time)}
                </div>
              </li>
            ))}
          </ol>
        ) : (
          <p className={styles.muted}>No checks yet.</p>
        )}
      </section>
      <section>
        <h3>Site visits</h3>
        {detail.visits.length ? (
          <ul className={styles.visits}>
            {[...detail.visits].reverse().map((v) => (
              <li key={v.id}>
                <b>{v.visited}</b> · {v.outcome_label}
                {v.recorded_by ? ` · ${v.recorded_by}` : ''}
                {v.notes && <div className={styles.small}>{v.notes}</div>}
              </li>
            ))}
          </ul>
        ) : (
          <p className={styles.muted}>No visits recorded.</p>
        )}
        {status === 'changed' &&
          runCreated &&
          !detail.visits.some((v) => v.visited >= runCreated.slice(0, 10)) && (
            <p className={styles.attention}>
              Flagged in the latest check and not visited since.
            </p>
          )}
        <VisitForm
          detail={detail}
          runId={latest?.run_id}
          onSaved={() => {
            void load();
            onChanged();
          }}
        />
      </section>
      <section>
        <h3>What this check can&apos;t tell</h3>
        <ul>
          {(latest?.unknowns ?? []).map((u) => (
            <li key={u} className={styles.small}>
              {u}
            </li>
          ))}
        </ul>
        {detail.boundaries.length > 0 && (
          <p className={styles.small}>
            Boundary version {detail.boundaries.at(-1)!.version} uploaded{' '}
            {detail.boundaries.at(-1)!.created.slice(0, 10)}.
          </p>
        )}
        {latest && (
          <p className={styles.stamp}>
            {latest.module_version} · configuration {latest.config_signature} ·
            scenes {latest.baseline?.scene_id ?? '–'},{' '}
            {latest.latest?.scene_id ?? '–'}
          </p>
        )}
      </section>
    </aside>
  );
}

function SettingsPanel({
  onClose,
  onChanged,
}: {
  onClose: () => void;
  onChanged: () => void;
}) {
  type Alerts = {
    contacts: { id: string; email: string }[];
    alerts: {
      id: string;
      subject: string;
      email: string;
      state: string;
      created: string;
    }[];
  };
  const [alerts, setAlerts] = useState<Alerts | null>(null);
  const [email, setEmail] = useState('');
  const [message, setMessage] = useState('');
  const load = useCallback(
    () => api<Alerts>('/monitor/alerts').then(setAlerts),
    [],
  );
  useEffect(() => {
    void load();
  }, [load]);
  const upload =
    (path: string) => async (e: React.ChangeEvent<HTMLInputElement>) => {
      const file = e.target.files?.[0];
      if (!file) return;
      try {
        const result = await api<{
          accepted: unknown[];
          rejected: unknown[];
          site_count: number;
        }>(path, 'POST', { filename: file.name, content: await file.text() });
        setMessage(
          path.endsWith('boundaries')
            ? `${result.accepted.length} boundaries added, ${result.rejected.length} rejected.`
            : `${result.site_count} sites imported, ${result.rejected.length} rows rejected.`,
        );
        onChanged();
      } catch (err) {
        setMessage((err as Error).message);
      }
      e.target.value = '';
    };
  return (
    <aside className={styles.panel}>
      <button className={styles.close} onClick={onClose} aria-label="Close">
        ×
      </button>
      <h2>Data and alerts</h2>
      {message && <p className={styles.attention}>{message}</p>}
      <section>
        <h3>Site boundaries</h3>
        <p className={styles.small}>
          Upload a GeoJSON file of site outlines (WGS84) with a BGS reference on
          each feature, including on-site gains. Each upload adds a new version;
          earlier versions are kept.
        </p>
        <input
          type="file"
          accept=".geojson,.json"
          onChange={upload('/monitor/boundaries')}
        />
      </section>
      <section>
        <h3>Gain site register</h3>
        <p className={styles.small}>
          Import an export of the public register (CSV or JSON).
        </p>
        <input
          type="file"
          accept=".csv,.json,.geojson"
          onChange={upload('/monitor/register')}
        />
      </section>
      <section>
        <h3>Email alerts</h3>
        <p className={styles.small}>
          When a check finds a site newly changed, these people get an email.
        </p>
        <ul>
          {alerts?.contacts.map((c) => (
            <li key={c.id}>
              {c.email}{' '}
              <button
                className={styles.link}
                onClick={() =>
                  api(`/monitor/alerts/contacts/${c.id}/remove`, 'POST').then(
                    load,
                  )
                }
              >
                Remove
              </button>
            </li>
          ))}
        </ul>
        <form
          onSubmit={(e) => {
            e.preventDefault();
            api('/monitor/alerts/contacts', 'POST', { email })
              .then(() => {
                setEmail('');
                void load();
              })
              .catch((err) => setMessage(err.message));
          }}
          className={styles.inline}
        >
          <input
            type="email"
            value={email}
            onChange={(e) => setEmail(e.target.value)}
            placeholder="name@council.gov.uk"
            required
          />
          <button className={styles.primary}>Add</button>
        </form>
        <h4>Recent alerts</h4>
        <ul>
          {alerts?.alerts.slice(0, 6).map((a) => (
            <li key={a.id} className={styles.small}>
              {a.created.slice(0, 10)} · {a.email} · {a.subject} ·{' '}
              <i>{a.state}</i>
            </li>
          ))}
        </ul>
      </section>
    </aside>
  );
}

export default function MonitorPage() {
  const [councils, setCouncils] = useState<{ lpa: string; sites: number }[]>(
    [],
  );
  const [lpa, setLpa] = useState('');
  const [overview, setOverview] = useState<Overview | null>(null);
  const [filter, setFilter] = useState<MonitorStatus | 'all'>('all');
  const [query, setQuery] = useState('');
  const [selected, setSelected] = useState<string | null>(null);
  const [settings, setSettings] = useState(false);
  const [error, setError] = useState('');
  const [needsSignIn, setNeedsSignIn] = useState(false);
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');

  const loadCouncils = useCallback(
    () =>
      api<{ lpa: string; sites: number }[]>('/monitor/councils')
        .then((list) => {
          setCouncils(list);
          setLpa((current) => current || list[0]?.lpa || '');
          setNeedsSignIn(false);
        })
        .catch((e) =>
          e.status === 401 ? setNeedsSignIn(true) : setError(e.message),
        ),
    [],
  );
  const loadOverview = useCallback(() => {
    if (lpa)
      api<Overview>(`/monitor/overview?lpa=${encodeURIComponent(lpa)}`)
        .then(setOverview)
        .catch((e) => setError(e.message));
  }, [lpa]);
  useEffect(() => {
    void loadCouncils();
  }, [loadCouncils]);
  useEffect(() => {
    loadOverview();
  }, [loadOverview]);

  const sites = useMemo(
    () =>
      (overview?.sites.features ?? []).map(
        (f) => f.properties as SiteProperties,
      ),
    [overview],
  );
  const shown = useMemo(
    () => filterSites(sites, filter, query),
    [sites, filter, query],
  );
  const followUps = sites.filter((s) =>
    needsVisit(s, overview?.run?.created),
  ).length;
  const q = `lpa=${encodeURIComponent(lpa)}`;

  if (needsSignIn)
    return (
      <main className={styles.signIn}>
        <div className={styles.brand}>Terrene · Monitor</div>
        <h1>Sign in to your council</h1>
        <form
          onSubmit={async (e) => {
            e.preventDefault();
            try {
              const data = await api<{ access_token: string }>(
                '/auth/sign-in',
                'POST',
                { email, password },
              );
              sessionStorage.setItem('crc-token', data.access_token);
              setPassword('');
              void loadCouncils();
            } catch (err) {
              setError((err as Error).message);
            }
          }}
        >
          <label>
            Email
            <input
              type="email"
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              required
            />
          </label>
          <label>
            Password
            <input
              type="password"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              required
            />
          </label>
          {error && <p className={styles.error}>{error}</p>}
          <button className={styles.primary}>Sign in</button>
        </form>
      </main>
    );

  return (
    <main className={styles.shell}>
      <header className={styles.header}>
        <div className={styles.brand}>Terrene · Monitor</div>
        <select
          value={lpa}
          onChange={(e) => {
            setLpa(e.target.value);
            setSelected(null);
          }}
          aria-label="Council"
        >
          {councils.map((c) => (
            <option key={c.lpa} value={c.lpa}>
              {c.lpa} ({c.sites})
            </option>
          ))}
        </select>
        <span className={styles.muted}>
          {overview?.run
            ? `Latest check ${overview.run.created.slice(0, 10)} · growing season ${overview.run.latest_season}`
            : 'No check run yet'}
        </span>
        <div className={styles.actions}>
          <button
            onClick={() =>
              download(`/monitor/report?${q}`, 'gain-sites-report.html', true)
            }
          >
            Report (print to PDF)
          </button>
          <button
            onClick={() =>
              download(`/monitor/export.csv?${q}`, 'gain-sites.csv')
            }
          >
            CSV
          </button>
          <button
            onClick={() =>
              download(`/monitor/export.geojson?${q}`, 'gain-sites.geojson')
            }
          >
            GeoJSON
          </button>
          <button
            onClick={() => {
              setSettings(true);
              setSelected(null);
            }}
          >
            Data and alerts
          </button>
        </div>
      </header>
      {error && <p className={styles.errorBar}>{error}</p>}
      <div className={styles.body}>
        <nav className={styles.list}>
          <div className={styles.counts}>
            <button
              className={filter === 'all' ? styles.active : ''}
              onClick={() => setFilter('all')}
            >
              All <b>{overview?.site_count ?? 0}</b>
            </button>
            {STATUS_ORDER.filter(
              (s) =>
                (s !== 'not_checked' && s !== 'baseline_recorded') ||
                overview?.counts[s],
            ).map((s) => (
              <button
                key={s}
                className={filter === s ? styles.active : ''}
                onClick={() => setFilter(s)}
              >
                <span
                  className={styles.dot}
                  style={{ background: STATUS_META[s].colour }}
                />
                {STATUS_META[s].label} <b>{overview?.counts[s] ?? 0}</b>
              </button>
            ))}
          </div>
          {followUps > 0 && (
            <p className={styles.attention}>
              {followUps} changed site{followUps === 1 ? '' : 's'} not visited
              since the latest check.
            </p>
          )}
          <input
            className={styles.search}
            placeholder="Search reference or reason"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
          />
          <ul>
            {shown.map((s) => (
              <li key={s.reference}>
                <button
                  className={selected === s.reference ? styles.selected : ''}
                  onClick={() => {
                    setSelected(s.reference);
                    setSettings(false);
                  }}
                >
                  <span
                    className={styles.dot}
                    style={{ background: STATUS_META[s.status].colour }}
                  />
                  <span className={styles.ref}>{s.reference}</span>
                  <span className={styles.small}>{s.area_ha ?? '?'} ha</span>
                  <span className={styles.reason}>
                    {s.reasons[0] ?? STATUS_META[s.status].note}
                  </span>
                  {s.early_warning && (
                    <span className={styles.warning}>
                      Early warning: {s.early_warning.reasons[0]}
                    </span>
                  )}
                  {s.last_visit && (
                    <span className={styles.small}>
                      {s.last_visit.visited} · {s.last_visit.outcome_label}
                    </span>
                  )}
                </button>
              </li>
            ))}
          </ul>
        </nav>
        <SiteMap
          sites={overview?.sites ?? null}
          selected={selected}
          onSelect={(r) => {
            setSelected(r);
            setSettings(false);
          }}
        />
        {selected && (
          <SitePanel
            key={selected}
            reference={selected}
            runCreated={overview?.run?.created}
            onClose={() => setSelected(null)}
            onChanged={loadOverview}
          />
        )}
        {settings && (
          <SettingsPanel
            onClose={() => setSettings(false)}
            onChanged={() => {
              void loadCouncils();
              loadOverview();
            }}
          />
        )}
      </div>
    </main>
  );
}
