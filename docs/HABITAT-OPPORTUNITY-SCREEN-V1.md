# Habitat opportunity screen v1

`habitat_opportunity_screen_v1` ranks the fields of a holding for wetland or wet-grassland creation. It is a Terrene Reasoning module in `backend/habitat_screen.py`. It reads each field's saved assessment (overlay findings and environmental state) and never changes it, and it does not use or alter the wetland model.

**Status:** the founder accepted these thresholds on 8 December 2026 as working assumptions, which may be adjusted later. They are product judgement, not calibrated science. Any change to them is a new module version.

## What it reports for each field

Four lists are kept separate and never blended into one score:

- **Constraints** stop a field being proposed.
- **Cautions** need a specialist's look but don't stop it.
- **Signals** are physical signs the field could hold water.
- **Unknowns** are missing inputs, each written as a field-visit or data task. Missing is never treated as zero.

## Rules

| Input | Source | Constraint | Caution | Signal |
| --- | --- | --- | --- | --- |
| SSSI overlap | Natural England SSSI | over 10% of field | over 0% | none |
| Ancient woodland overlap | NE legacy and revised inventories (the larger) | over 10% | over 0% | none |
| Priority habitat overlap | NE Priority Habitats Inventory | over 50% (already valuable; not converted) | over 0% | none |
| Built-up share | ESA WorldCover | over 50% | over 5% | none |
| Mean slope | EA 1 m LiDAR DTM | none | none | strong if 2° or less, moderate if 5° or less |
| Distance to watercourse | OS Open Rivers | none | none | strong if 100 m or less, moderate if 500 m or less |
| Flood Zone 2/3 share | EA Flood Map for Planning | none | none | strong if 25% or more, moderate if over 0% |
| Soil drainage | LandIS (not yet connected) | none | none | strong if poorly drained, impeded or waterlogged |

## Tiers

1. **Constrained:** any constraint applies.
2. **Not enough evidence:** SSSI, ancient woodland or priority habitat coverage is unknown, or fewer than two of slope, watercourse distance and flood zone are known.
3. **Strong candidate:** two or more strong signals and no cautions.
4. **Worth a site visit:** at least 2 opportunity points (strong = 2, moderate = 1), or strong-candidate signals with a caution.
5. **Low opportunity:** everything else.

Within a holding, fields are ordered by tier, then opportunity points, then area. The holding headline reports counts and areas per tier and the mapped floodplain area of strong candidates.

## API

- `POST /api/holdings`: `{name, notes, features}`, where `features` is a GeoJSON FeatureCollection of up to 200 fields. Field names come from `name`, `field_name`, `field_id` or `id` properties. If any field is invalid, nothing is created and every error is returned.
- `GET /api/holdings`, `GET /api/holdings/{id}`: holdings and their fields, with screening progress.
- `POST /api/holdings/{id}/assessments`: submits an assessment for every field, reusing the existing deduplication, worker leases and retries.
- `GET /api/holdings/{id}/screen`: the ranked screen, with module version, configuration and its signature.

## Limitations

- The screen is computed on read from immutable saved assessments and versioned code. It is not yet persisted as its own run record.
- It is a desk screen. It is not a statutory biodiversity metric, a habitat survey, a hydrological design or a consent decision.
- Agricultural Land Classification, floodplain-reconnection potential, Living England habitat and LNRS areas are planned inputs, not yet connected.
