# Gain-site monitor (v1, baseline rule revised in v2)

Status: v1 implemented 8 December 2026; `gain_site_change_check_v2` (baseline
rule) the same evening. Thresholds are working assumptions, to be tested with
council ecologists.

## v2 baseline rule

v1 compared the registration-year growing season with the latest one. For sites
registered after the summer that "before" image predates the works, so habitat
works themselves (for example cultivation before meadow sowing) could be flagged
as change, and every site registered this year was "can't tell".

v2 (`gain_site_change_check_v2`):

- The **baseline is the first full growing season after registration**: the
  registration year if registered before 1 May, otherwise the next year
  (configurable as `baseline_before_month`). Works start is used only when there
  is no registration date.
- When the baseline season is the latest season, the site is **baseline recorded**:
  its first image is captured and checked for cloud, and it is compared from the
  next season. A cloudy baseline is still "can't tell".
- When the baseline season has not happened yet, the site is "can't tell" and the
  reason names the season when its baseline will be recorded.
- Thresholds and every other rule are unchanged. Saved v1 runs keep their
  `gain_site_change_check_v1` label and are not recomputed.
- **Early warning note** (`pre_baseline_change_note_v1`): for sites whose baseline is
  later than their registration year, Terrene also compares the registration-year
  season with the baseline (or the latest season once it is later). Large change
  there is shown as an "early warning" on the site, in the report and in the CSV.
  It never changes the status: that image predates the baseline, so the change
  may be the habitat works themselves.

## Outcome

Terrene can read an export of the public biodiversity gain site register and check
every gain site a council is responsible for against Sentinel-2. Each site is
reported as **changed (visit)**, **on track** (no large change seen) or **can't
tell**, always with reasons and unknowns. A printable "state of your gain sites"
report is produced per council.

## Source: the gain site register

- Natural England, [biodiversity gain site register](https://environment.data.gov.uk/biodiversity-net-gain)
  ([catalogue](https://www.data.gov.uk/dataset/0af94174-e795-4fa2-82c2-809bfe7007ab/biodiversity-gain-site-register)),
  Open Government Licence, updated daily.
- The register has no bulk download or API. `backend/gain_register.py` reads an
  operator-supplied export (CSV, JSON list, or GeoJSON) with flexible column names.
- Per site Terrene keeps the BGS reference, LPA, responsible body, point location,
  area, registration date, works start and habitats. Invalid and duplicate rows are
  kept as rejections with a reason; they are never silently dropped.
- **The register publishes boundaries only as map images.** Without a vector
  boundary, Terrene checks a circle of the registered area around the registered
  point and labels the result `approximate_circle_from_point_and_area`. A mapped
  boundary (GeoJSON) replaces it when supplied.
- The register covers registered gain sites (mostly off-site). On-site gains are
  not on it and need council-supplied boundaries.

## Method: `gain_site_change_check_v1`

1. Two seasons: the baseline season (v2: first full growing season after
   registration) and the latest complete growing season (May to September; the
   latest season rolls over on 1 October).
2. For each season, candidate scenes are discovered and tried in order of
   scene-wide cloud cover (a hint only), up to 4 captures. Every capture is
   retained by the existing Sentinel-2 acquisition service. The first capture with
   at least 70% clear ground over the site (and 20 clear 10 m cells) is used; every
   attempt is recorded.
3. Clear ground means provider SCL vegetation, not-vegetated or water. Cloud,
   shadow, cirrus, nodata and unclassified cells are excluded, never counted as zero.
4. Per capture: median NDVI over clear land, share of bare ground (NDVI < 0.2) and
   share of open water.

| Rule | Threshold | Result |
| --- | --- | --- |
| Site area | < 0.5 ha | can't tell |
| No boundary and no area, or no registration date | | can't tell |
| Either season too cloudy | < 70% clear | can't tell |
| Baseline season is the latest season (v2) | | baseline recorded |
| Baseline season not reached yet (v2) | | can't tell, names the baseline season |
| Vegetation loss | NDVI median falls ≥ 0.2 and ends < 0.5 | changed |
| Bare ground | bare share rises ≥ 30 points | changed |
| Open water | water share falls or rises ≥ 20 points | changed |
| Otherwise | | on track |

Every result records the module version and a configuration signature.

## Limits

- 10 m imagery: no habitat condition, species or garden-scale gains.
- Scrub encroachment and slow change are not detected in v1.
- A flag is a reason to visit, not a finding of breach.
- The register has no registration date; the importer infers it from the BGS
  reference, so the baseline season inherits that inference.

## Use

```sh
python -m scripts.gain_monitor councils --register register.csv --top 5
CRC_DATA_DIR=/private/dir python -m scripts.gain_monitor run --register register.csv \
  --lpa "Somerset LPA" --org ORG --out somerset.html --json somerset.json
python -m scripts.render_demo_gain_report   # synthetic, labelled example
```

The cloud development environment cannot reach the register or the Earth Search
catalogue, so live runs must happen on a machine with normal internet access.

## Council platform (Terrene Monitor)

Councils sign in with the existing organisation logins (one organisation per
council) and open `/monitor` in the app.

- **Site map and list.** Every gain site coloured by its latest status, with filters,
  search and a count of changed sites not visited since the latest check.
- **Site page.** Reasons, true-colour before-and-after images (stored PNGs made from
  the retained Sentinel-2 windows, with the checked area outlined), the change
  timeline across yearly checks, recorded visits, unknowns and the reproducibility
  stamp.
- **Visit outcomes.** Officers record a date, an outcome (habitat as promised,
  change confirmed, possible breach, false alarm, no access) and notes. Visits are
  append-only.
- **Boundaries.** Councils upload GeoJSON outlines keyed by BGS reference, including
  on-site gains. Each upload adds a version; the latest replaces the approximate
  circle in the next check. Earlier versions are kept.
- **Exports.** Printable report (print to PDF from the browser), CSV and GeoJSON.
- **Email alerts.** Each saved run queues one email per active contact listing sites
  that are newly "changed". `monitor.send_queued()` sends them when `CRC_SMTP_HOST`
  (and optionally `CRC_SMTP_PORT`, `CRC_SMTP_USER`, `CRC_SMTP_PASSWORD`,
  `CRC_ALERT_FROM`) is configured; otherwise they stay queued and are listed in the app.

Runs are made by an operator, not from the browser, because they need live
Sentinel-2 access and take minutes per council:

```sh
python -m scripts.gain_monitor run --register register.csv --lpa "Somerset LPA" --org ORG --save
```

Tables (`monitor_*`) are additive; saved runs, boundaries, visits and alerts are
never rewritten. To see the platform with synthetic data:

```sh
CRC_ENV=development CRC_DATA_DIR=/tmp/terrene-demo python -m scripts.seed_monitor_demo
CRC_ENV=development CRC_DATA_DIR=/tmp/terrene-demo uvicorn backend.api:app --port 8000
npm run dev   # then open http://localhost:3000/monitor
```
