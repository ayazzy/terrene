# Land opportunity screen v1 and the Catchment Screen report

`land_opportunity_screen_v1` (`backend/land_opportunities.py`) rates every field of a holding separately for each registered improvement opportunity. Nutrient-removal wetlands are the lead type. Constraints, cautions and unknowns are shared across types: a constraint stops every opportunity for that field, and missing inputs are listed as tasks, never treated as zero. Thresholds are working assumptions accepted on 8 December 2026. Any change is a new module version.

| Type | Status | Rules (strong / moderate) |
| --- | --- | --- |
| Nutrient-removal wetland | active (lead) | Watercourse within 50 m / 200 m (required: no nearby water means not proposed); slope 2° or less / 5° or less; Flood Zone 2/3 25% or more / over 0%; WorldCover arable (strong) or grassland (moderate); poorly drained soil (strong). Strong candidate needs 3 strong signals and no cautions; worth a site visit needs 3 points. Water distance and slope must be known. |
| Riparian buffer strip | preview | Watercourse within 20 m / 100 m; arable (strong) or grassland (moderate). Share of the field within 100 m of water is reported as context. |
| Floodplain meadow or wet grassland | preview | `habitat_opportunity_screen_v1` unchanged ([rules](HABITAT-OPPORTUNITY-SCREEN-V1.md)). |
| Floodplain reconnection, woodland creation | planned | Named only; not computed. |

The tiers are: strong candidate, worth a site visit, low opportunity, constrained, and not enough evidence. Fields rank by the chosen type ("lens") and its tier, then opportunity points, then area. Each field also reports its best opportunity.

## API

- `GET /api/holdings/{id}/opportunities?lens=nutrient_wetland`: ranked screen, per-type tier counts and areas, and the source datasets behind the assessments.
- `GET /api/holdings/{id}/report?lens=nutrient_wetland`: the Terrene-branded, self-contained HTML Catchment Screen. It prints to A4 PDF and contains the headline, a tier map, all opportunities at a glance, the ranked table, top-field sheets, the field-visit checklist, sources, limits and a reproducibility stamp. Any synthetic input puts an illustrative banner on the page.

## Demo report

`python -m scripts.render_demo_catchment_report` writes [examples/catchment-screen-demo.html](examples/catchment-screen-demo.html) from 22 synthetic fields around a made-up river near the Wensum. Every value in it is synthetic and the page says so.

## Limitations

- Tiers show physical plausibility and constraints. They are not estimates of the nitrogen or phosphorus load intercepted. Load interception needs upslope contributing area from LiDAR and export coefficients; it is a planned addition.
- Soil drainage stays unknown until LandIS is connected.
- The screen is computed on read from immutable assessments and versioned code; it is not persisted as its own run.
