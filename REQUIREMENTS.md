# Prototype coverage

The reference is the supplied *Smart Waste Collection Route Optimization Project Document*. Its requirements describe a classroom prototype. The app implements the local workflow and records its assumptions for evaluation.

| Word document sections | Implementation |
| --- | --- |
| 1–4, 20–23 | Runnable collection workflow and normal/what-if demonstrations in the README. The input data uses simulated fill levels. |
| 5–7, 16–17, 24 | Python 3.12 Windows launcher, Streamlit, OpenStreetMap, OSRM, OR-Tools, Folium, streamlit-folium, pandas/openpyxl, SQLite and charts. Core responsibilities live in `modules/`. |
| 8–9 | CSV/XLSX upload preview with row errors, persistent add/edit/search/filter/delete, configurable priority thresholds, fill-based demand, measured-weight override and active status. |
| 10, 18 | OSRM Table and Route, order conversion, rate limiting, endpoint size handling, unreachable arcs, persistent cache, explicit source labels and a bundled offline road fixture. |
| 11 | Single-depot CVRP with one trip per truck, capacity constraints, priority penalties, optional visits, unserved reasons and a bounded solver search. |
| 12, 14 | Dashboard KPIs, interactive Folium markers and layers, route colors, order tables, capacities, impact estimates, saved runs, exports and a separate scenario editor. |
| 13 | Same-workload ID-order baseline and optimized comparison. Both efficiency units, configurable fuel price/type/factor, estimate chart and savings formulas. |
| 15 | SQLite records for bins, vehicles, the current depot, assumptions, runs, stop assignments and routing. Each run preserves its inputs and results. |
| 19 | Repeatable tests in `tests/` and documented normal and what-if demonstrations. |
| 25 | Tool, mapping and routing references in the README. |

The ZIP includes the optional PDF report and SQLite backup export. The document's possible extensions, such as live traffic, physical sensors, time windows, multiple depots and multi-trip scheduling, are outside the first-version model.
