from html import escape
import json

import altair as alt
import pandas as pd
import streamlit as st
from streamlit_folium import st_folium

from . import data_manager as db
from .environmental import BASELINE_RULE
from .map_visualization import map_view, offline_html
from .optimizer import plan
from .priority import COLORS, LEVELS, enrich
from .report_generator import report_pdf, stops_csv, summary_csv
from .routing import MAX_BINS, RoutingError


def page_title(title, detail):
    st.title(title)
    st.caption(detail)


def legend(routes=()):
    keys = [("Depot", "#113f34"), *COLORS.items(), ("Inactive", "#75847c"),
            *((r["vehicle_id"], r["color"]) for r in routes if r["geometry"])]
    st.html('<div class="map-key">' + "".join(
        f'<span><i style="background:{color}" aria-hidden="true"></i>{escape(label)}</span>'
        for label, color in keys
    ) + "</div>")


def render_map(bins, depot, run=None, *, height=470, key):
    route_list = run.get("routes", []) if run else []
    online = st.toggle("Show OpenStreetMap basemap", key=f"{key}-tiles",
                       help="Loads online tiles and map resources. The local view uses bundled Leaflet and cached sample streets.")
    legend(route_list)
    view = map_view(bins, depot, route_list, run.get("unserved", []) if run else [], online=online)
    if online:
        st_folium(view, height=height, width=None, returned_objects=[], key=key)
    else:
        st.iframe(offline_html(view), height=height, tab_index=0)
    st.caption("Select a marker for bin details. Red outlines identify unserved stops.")


def latest_run():
    entries = db.history()
    return db.load_run(entries[0][0]) if entries else None


def run_picker(label, key):
    records = db.history()
    if not records:
        st.info("Plan a route to see saved results here.")
        st.page_link(PLANNER, label="Open route planner", icon=":material/route:")
        return None
    lookup = {row[0]: row for row in records}
    if st.session_state.get("last_viewed_run") in lookup:
        default = list(lookup).index(st.session_state["last_viewed_run"])
    else:
        default = 0
    run_id = st.selectbox(label, list(lookup), index=default, key=key, format_func=lambda n: (
        f'Run {n} · {lookup[n][2]} · {lookup[n][1][:16].replace("T", " ")}'
    ))
    return db.load_run(run_id)


def dataframe(rows):
    st.dataframe(rows, hide_index=True, width="stretch")


def bin_records(bins):
    return [{
        "Bin ID": b["bin_id"], "Location": b["address"] or f'{b["latitude"]:.5f}, {b["longitude"]:.5f}',
        "Fill (%)": b["fill_percent"], "Capacity (kg)": b["capacity_kg"], "Demand (kg)": b["demand_kg"],
        "Priority": b["priority"], "Status": "Active" if b["active"] else "Inactive", "Waste type": b["waste_type"],
    } for b in bins]


def overview():
    _, bins = db.thresholds_and_bins()
    depot, fleet, _ = db.settings()
    last = latest_run()
    current = [b for b in bins if b["active"]]
    st.html("""
    <div class="hero">
      <div class="eyebrow">Collection operations</div>
      <h1>Waste collection overview</h1>
      <p>Inspect bin fill levels, build capacity-aware truck routes, and estimate the impact of each collection run.</p>
    </div>
    """)
    metrics = (
        ("Total bins", len(bins)), ("Critical bins", sum(b["priority"] == "Critical" for b in current)),
        ("High-priority bins", sum(b["priority"] == "High" for b in current)),
        ("Active demand", f'{sum(b["demand_kg"] for b in current):,.1f} kg'),
        ("Available trucks", sum(bool(v["active"]) for v in fleet)), ("Latest run", last["status"] if last else "Pending"),
    )
    with st.container(key="overview-kpis"):
        for column, (label, value) in zip(st.columns(6), metrics):
            column.metric(label, value)
    left, right = st.columns([2.4, 1], gap="large")
    with left:
        st.subheader("Collection map")
        render_map(bins, depot, height=410, key="overview")
    with right:
        with st.container(border=True):
            st.subheader("Collection priorities")
            for label in reversed(LEVELS):
                count = sum(b["priority"] == label for b in current)
                st.html(f'<div class="priority-row"><span>{label}</span><b>{count}</b></div>')
                st.progress(count / len(current) if current else 0)
            st.page_link(BINS, label="Manage waste bins", icon=":material/arrow_forward:")
        with st.container(border=True):
            st.subheader("Collection runs")
            if last:
                st.caption(f'Latest run {last["run_id"]} · {last["status"]}')
                st.page_link(RESULTS, label="Review route results", icon=":material/assignment:")
            else:
                st.caption("The included Bengaluru sample is ready to run.")
            st.page_link(PLANNER, label="Plan collection routes", icon=":material/route:")


def bin_fields(row, with_id=True):
    one, two = st.columns(2)
    bin_id = one.text_input("Bin ID", row.get("bin_id", ""), max_chars=40, disabled=not with_id)
    address = two.text_input("Location or address", row.get("address", ""), max_chars=160)
    one, two = st.columns(2)
    lat = one.number_input("Latitude", -90.0, 90.0, float(row.get("latitude", db.DEPOT["latitude"])), format="%.6f")
    lon = two.number_input("Longitude", -180.0, 180.0, float(row.get("longitude", db.DEPOT["longitude"])), format="%.6f")
    one, two = st.columns(2)
    fill = one.number_input("Fill level (%)", 0.0, 100.0, float(row.get("fill_percent", 80)), step=1.0)
    capacity = two.number_input("Bin capacity (kg)", .001, 1_000_000.0, float(row.get("capacity_kg", 100)), step=10.0)
    one, two = st.columns(2)
    measured = one.text_input("Measured waste (kg), optional", "" if row.get("measured_kg") is None else str(row["measured_kg"]))
    waste = two.text_input("Waste type", row.get("waste_type", ""), max_chars=80)
    notes = st.text_area("Notes", row.get("notes", ""), max_chars=400)
    active = st.checkbox("Active for planning", bool(row.get("active", True)))
    return {"bin_id": bin_id, "latitude": lat, "longitude": lon, "address": address, "capacity_kg": capacity,
            "fill_percent": fill, "measured_kg": measured, "waste_type": waste, "notes": notes, "active": active}


def save_bin(raw, bins, thresholds, edit_id=None):
    rows, issues = db.validate(pd.DataFrame([raw]), thresholds)
    if issues:
        st.error(issues[0]["Issue"])
        return
    if any(b["bin_id"].casefold() == rows[0]["bin_id"].casefold() and b["bin_id"] != edit_id for b in bins):
        st.error("That bin ID already exists. Open Edit record to update it.")
        return
    db.save_bins(rows)
    st.session_state["bin_flash"] = f'{rows[0]["bin_id"]} saved.'
    st.rerun()


def bins_page():
    thresholds, bins = db.thresholds_and_bins()
    page_title("Waste bins", "Inspect fill levels and manage the records used for route planning.")
    if message := st.session_state.pop("bin_flash", None):
        st.success(message)
    directory, upload, edit, rules = st.tabs(["Directory", "Import dataset", "Add or edit", "Priority rules"])
    with directory:
        a, b, c = st.columns([2, 1.4, 1])
        term = a.text_input("Search bins", placeholder="Bin ID, address or waste type").strip().casefold()
        labels = b.multiselect("Priority", list(reversed(LEVELS)), placeholder="All priorities")
        active = c.selectbox("Status", ["All", "Active", "Inactive"])
        shown = [row for row in bins if (not labels or row["priority"] in labels)
                 and (active == "All" or row["active"] == (active == "Active"))
                 and any(term in row[field].casefold() for field in ("bin_id", "address", "waste_type"))]
        st.caption(f"Showing {len(shown):,} of {len(bins):,} bins")
        if shown:
            dataframe(bin_records(shown))
        else:
            st.info("No bins match these filters.")
    with upload:
        st.download_button("Download sample CSV", (db.DATA / "sample_bins.csv").read_bytes(),
                           "sample_bins.csv", "text/csv")
        st.caption("Required columns: bin_id, latitude, longitude, fill_percent and capacity_kg. "
                   "Optional columns: measured_kg, address, waste_type, notes and active.")
        file = st.file_uploader("Upload a CSV or Excel workbook", type=["csv", "xlsx"])
        if file:
            try:
                staged, issues = db.validate(db.read_upload(file.name, file.getvalue()), thresholds)
            except (ValueError, OSError, KeyError, ImportError, TypeError, SyntaxError) as exc:
                st.error(f"Unable to read this dataset. {str(exc)[:240]}")
            except Exception:
                st.error("Unable to read this workbook. Check that it is a valid CSV or .xlsx file.")
            else:
                if issues:
                    st.warning(f"{len(issues):,} invalid rows will be skipped.")
                    dataframe(issues)
                if staged:
                    collisions = len({r["bin_id"].casefold() for r in staged} & {b["bin_id"].casefold() for b in bins})
                    st.caption(f"{len(staged):,} valid rows · {collisions:,} existing records will be updated")
                    dataframe(bin_records(staged[:50]))
                    if st.button("Import valid rows", type="primary"):
                        db.save_bins(staged)
                        st.session_state["bin_flash"] = f"{len(staged):,} valid bin records imported."
                        st.rerun()
        with st.expander("Restore sample records"):
            st.caption("Restores the included sample bins and updates any matching IDs.")
            if st.button("Load Bengaluru sample"):
                db.save_bins([enrich(b, thresholds) for b in db.sample_bins()])
                st.session_state["bin_flash"] = "Bengaluru sample records loaded."
                st.rerun()
    with edit:
        by_id = {row["bin_id"]: row for row in bins}
        selected = st.selectbox("Record", [None, *by_id], format_func=lambda v: v or "Add a new bin")
        with st.form(f"bin-form-{selected}"):
            record = bin_fields(by_id.get(selected, {}), with_id=selected is None)
            if st.form_submit_button("Save bin", type="primary"):
                save_bin(record, bins, thresholds, selected)
        if selected:
            with st.expander("Delete record"):
                confirmed = st.checkbox(f"Confirm deletion of {selected}", key=f"confirm-{selected}")
                if st.button("Delete bin", disabled=not confirmed, key=f"delete-{selected}"):
                    db.delete_bin(selected)
                    st.session_state["bin_flash"] = f"{selected} deleted."
                    st.rerun()
    with rules:
        st.caption("Demand is capacity × fill percentage ÷ 100 unless a measured weight is entered.")
        with st.form("thresholds"):
            a, b, c = st.columns(3)
            low = a.number_input("Low ends at (%)", 0.0, 100.0, thresholds[0], step=1.0)
            medium = b.number_input("Medium ends at (%)", 0.0, 100.0, thresholds[1], step=1.0)
            critical = c.number_input("Critical starts at (%)", 0.0, 100.0, thresholds[2], step=1.0)
            st.caption("High begins above the Medium threshold and ends just before Critical.")
            if st.form_submit_button("Save priority rules", type="primary"):
                if not 0 <= low < medium < critical <= 100:
                    st.error("Enter increasing thresholds between 0 and 100.")
                else:
                    db.save_thresholds((low, medium, critical))
                    st.session_state["bin_flash"] = "Priority rules applied to all current bins."
                    st.rerun()


def selection(bins, prefix, default_floor="Medium"):
    active = [b for b in bins if b["active"]]
    strategy = st.radio("Select stops", ["By priority", "Choose individual bins"], horizontal=True,
                        key=f"{prefix}-policy")
    if strategy == "By priority":
        priority = st.selectbox("Minimum priority", LEVELS, index=LEVELS.index(default_floor), key=f"{prefix}-floor")
        return [b for b in active if LEVELS.index(b["priority"]) >= LEVELS.index(priority)]
    by_id = {b["bin_id"]: b for b in active}
    choices = st.multiselect("Bins for this run", list(by_id), key=f"{prefix}-selected",
                             format_func=lambda n: f'{n} · {by_id[n]["priority"]} · {by_id[n]["demand_kg"]:g} kg')
    return [by_id[n] for n in choices]


def fleet_controls(current, prefix, default_count=None):
    count = st.number_input("Number of trucks", 1, 8, default_count or len(current) or 1, key=f"{prefix}-count")
    vehicles = []
    columns = st.columns(min(count, 4))
    for i in range(count):
        truck = f"Truck {i + 1:02}"
        initial = float(current[i]["capacity_kg"]) if i < len(current) else 350.0
        capacity = columns[i % len(columns)].number_input(
            f"{truck} capacity (kg)", .001, 1_000_000.0, initial, step=10.0, key=f"{prefix}-capacity-{i}")
        vehicles.append({"vehicle_id": truck, "capacity_kg": capacity, "active": True})
    return vehicles


def assumptions_controls(current):
    a, b, c = st.columns(3)
    unit = a.selectbox("Fuel efficiency unit", ["km/L", "L/100 km"], index=int(current["unit"] != "km/L"))
    default = float(current["efficiency"]) if unit == current["unit"] else min(100_000.0, 100 / current["efficiency"])
    efficiency = b.number_input(f"Fuel efficiency ({unit})", .001, 100_000.0, default, key=f"efficiency-{unit}")
    fuel = c.selectbox("Fuel type", ["Diesel", "Petrol", "Other"], index=["Diesel", "Petrol", "Other"].index(current["fuel"]))
    a, b, c = st.columns(3)
    currency = a.text_input("Currency code", current["currency"], max_chars=8).strip().upper() or "INR"
    price = b.number_input(f"Fuel price ({currency}/L)", 0.0, 100_000.0, float(current["price"]))
    factor = c.number_input("Tailpipe CO₂ factor (kg/L)", 0.0, 100.0, float(current["factor"]), format="%.3f")
    source = st.text_input("Emission factor source or assumption", current["factor_source"], max_chars=200).strip()
    return {"unit": unit, "efficiency": efficiency, "fuel": fuel, "currency": currency, "price": price,
            "factor": factor, "factor_source": source or "User-entered assumption"}


def routing_control(prefix, default=0):
    label = st.radio("Road data", ["Cached Bengaluru sample", "Online OSRM"], index=default, horizontal=True,
                     key=f"{prefix}-road",
                     help="Online OSRM sends depot and bin coordinates to the routing provider. Exact results are cached locally.")
    return "sample" if label == "Cached Bengaluru sample" else "online"


def launch_plan(bins, selected, depot, trucks, assumptions, thresholds, mode, scenario, prefix):
    total = sum(r["demand_kg"] for r in selected)
    fleet = sum(v["capacity_kg"] for v in trucks)
    kpis = st.columns(3)
    kpis[0].metric("Selected stops", len(selected))
    kpis[1].metric("Selected demand", f"{total:,.1f} kg")
    kpis[2].metric("Fleet capacity", f"{fleet:,.1f} kg")
    if total > fleet:
        st.warning("Selected demand exceeds fleet capacity. Review the unserved bins after optimization.")
    if len(selected) > MAX_BINS:
        st.error(f"Select {MAX_BINS} bins or fewer for this run.")
    if not selected:
        st.info("Choose at least one active bin.")
    carry_on = st.session_state.get(f"{prefix}-run-error")
    primary, retry = st.columns([1, 1])
    pressed = primary.button("Optimize routes", type="primary", disabled=not 0 < len(selected) <= MAX_BINS,
                             key=f"{prefix}-optimize")
    try_sample = False
    if carry_on:
        st.error(carry_on)
        if mode == "online":
            try_sample = retry.button("Retry with bundled cache", key=f"{prefix}-retry",
                                      disabled=not 0 < len(selected) <= MAX_BINS)
    if not (pressed or try_sample):
        return
    mode = "sample" if try_sample else mode
    if scenario == "Collection plan":
        db.save_settings(depot, trucks, assumptions)
    with st.spinner("Preparing road costs, assigning stops, and retrieving route lines…", show_time=True):
        try:
            result = plan(bins, selected, depot, trucks, assumptions, thresholds, mode, scenario)
        except RoutingError as exc:
            result = {"scenario": scenario, "status": "Routing failed", "error": str(exc),
                      "all_bins": bins, "selected": selected, "depot": depot, "vehicles": trucks,
                      "assumptions": assumptions, "thresholds": thresholds, "routing_mode": mode}
            db.save_run(result)
            st.session_state[f"{prefix}-run-error"] = str(exc)
            st.rerun()
    run_id = db.save_run(result)
    st.session_state.pop(f"{prefix}-run-error", None)
    st.session_state["last_viewed_run"] = run_id
    st.session_state.pop("results-run", None)
    st.switch_page(RESULTS)


def planner():
    thresholds, bins = db.thresholds_and_bins()
    depot, fleet, current = db.settings()
    page_title("Route planner", "Choose a depot, collection stops and available trucks before optimizing.")
    with st.container(border=True):
        st.subheader("Depot and stops")
        preset = st.radio("Depot", ["Cubbon Park Depot", "Enter coordinates"], horizontal=True,
                          index=int(depot != db.DEPOT))
        if preset == "Cubbon Park Depot":
            depot = db.DEPOT
            st.caption(f'{depot["latitude"]:.5f}° N, {depot["longitude"]:.5f}° E · Bengaluru sample')
        else:
            a, b, c = st.columns([2, 1, 1])
            depot = {"name": a.text_input("Depot name", depot["name"], max_chars=80).strip() or "Collection depot",
                     "latitude": b.number_input("Depot latitude", -90.0, 90.0, depot["latitude"], format="%.6f"),
                     "longitude": c.number_input("Depot longitude", -180.0, 180.0, depot["longitude"], format="%.6f")}
        selected = selection(bins, "plan")
    with st.container(border=True):
        st.subheader("Fleet")
        trucks = fleet_controls(fleet, "plan")
    with st.expander("Environmental assumptions"):
        assumptions = assumptions_controls(current)
    mode = routing_control("plan", default=int(preset != "Cubbon Park Depot"))
    st.caption("Every truck starts and returns to the depot. The solver applies larger penalties to higher-priority unserved stops.")
    if st.button("Save depot, fleet and assumptions"):
        db.save_settings(depot, trucks, assumptions)
        st.success("Planner settings saved.")
    launch_plan(bins, selected, depot, trucks, assumptions, thresholds, mode, "Collection plan", "plan")


def map_page():
    _, bins = db.thresholds_and_bins()
    depot, _, _ = db.settings()
    page_title("Collection map", "Inspect current bin locations or load a route snapshot from history.")
    runs = [r for r in db.history() if r[2] != "Routing failed"]
    options = [None, *[r[0] for r in runs]]
    selection = st.selectbox("Map view", options, format_func=lambda r: "Current bins and depot" if r is None else f"Saved run {r}")
    run = db.load_run(selection)
    if run:
        bins, depot = run["all_bins"], run["depot"]
        st.caption(f'Run {selection} · {run["source"]} · {run["scenario"]}')
    render_map(bins, depot, run, height=590, key=f"map-{selection}")


def run_information(run):
    st.caption(f'Run {run["run_id"]} · {run["scenario"]} · {run["status"]} · Saved {run["timestamp"]}')
    if run["status"] == "Routing failed":
        st.error(run["error"])
        return False
    st.caption(f'Matrix: {run["source"]} · Search: {run["solver_status"]}')
    for warning in run["warnings"]:
        st.warning(warning)
    return True


def results():
    page_title("Route results", "Review visit order, vehicle loads and stops that could not be assigned.")
    run = run_picker("Saved run", "results-run")
    if not run or not run_information(run):
        return
    routes = run["routes"]
    served = sum(len(r["stops"]) for r in routes)
    with st.container(key="results-kpis"):
        totals = st.columns(4)
        totals[0].metric("Stops assigned", f'{served} / {len(run["selected"])}')
        totals[1].metric("Road distance", f'{run["impact"]["optimized"]["distance_km"]:.2f} km')
        totals[2].metric("Driving time", f'{sum(r["duration_s"] for r in routes) / 60:.1f} min')
        totals[3].metric("Waste assigned", f'{sum(r["load_kg"] for r in routes):,.1f} kg')
    if run["unserved"]:
        st.error(f'{len(run["unserved"])} selected bins are unserved.')
        dataframe([{"Bin ID": b["bin_id"], "Priority": b["priority"], "Demand (kg)": b["demand_kg"],
                    "Reason": b["reason"]} for b in run["unserved"]])
    st.subheader("Vehicle routes")
    render_map(run["all_bins"], run["depot"], run, height=445, key=f'results-{run["run_id"]}')
    st.caption("Driving time is the road travel estimate. Collection and unloading time are outside the model.")
    for route in routes:
        utilization = 100 * route["load_kg"] / route["capacity_kg"]
        label = (f'{route["vehicle_id"]} · {len(route["stops"])} stops · '
                 f'{route["distance_m"]/1000:.2f} km · {utilization:.0f}% full')
        with st.expander(label, expanded=bool(route["stops"])):
            st.caption(f'{route["load_kg"]:.1f} / {route["capacity_kg"]:.1f} kg · '
                       f'{route["duration_s"]/60:.1f} min driving · {route["geometry_source"]}')
            st.progress(min(1.0, utilization / 100))
            if not route["stops"]:
                st.info("This truck has no assigned stops.")
                continue
            dataframe([{"Stop": s["order"], "Bin ID": s["bin_id"], "Priority": s["priority"],
                        "Demand (kg)": s["demand_kg"], "Leg (km)": round(s["leg_m"]/1000, 3),
                        "Leg (min)": round(s["leg_s"]/60, 2)} for s in route["stops"]])
            st.caption(f'Return to {run["depot"]["name"]} · {route["return_m"]/1000:.2f} km')
            st.text("Baseline order: " + " → ".join(route["baseline_stops"]))
    st.page_link(IMPACT, label="Review environmental estimates", icon=":material/eco:")


def impact_page():
    page_title("Environmental impact", "Compare the estimated impact of the baseline and optimized collection plans.")
    run = run_picker("Saved run", "impact-run")
    if not run or not run_information(run):
        return
    result = run["impact"]
    a = run["assumptions"]
    labels = {"distance_km": ("Distance", "km"), "fuel_l": ("Fuel", "L"),
              "cost": ("Fuel cost", a["currency"]), "co2_kg": ("Tailpipe CO₂", "kg")}
    for column, (key, (label, unit)) in zip(st.columns(4), labels.items()):
        column.metric(f"{label} saved", f'{result["savings"][key]:,.2f} {unit}')
    served = sum(len(route["stops"]) for route in run["routes"])
    st.caption(f"Both plans cover the same {served} served bins. {BASELINE_RULE}")
    pct = result["distance_pct"]
    st.write(f"Distance reduction **{pct:.1f}%**" if pct is not None else "Distance reduction is unavailable for a zero-distance baseline.")
    metric = st.radio("Compare estimates", list(labels), format_func=lambda key: labels[key][0], horizontal=True)
    unit = labels[metric][1]
    comparison = pd.DataFrame({"Plan": ["Baseline", "Optimized"],
                               "Value": [result["baseline"][metric], result["optimized"][metric]]})
    chart = alt.Chart(comparison).mark_bar(size=37, cornerRadiusEnd=7).encode(
        x=alt.X("Value:Q", title=f'{labels[metric][0]} ({unit})'),
        y=alt.Y("Plan:N", sort=["Baseline", "Optimized"], title=None),
        color=alt.Color("Plan:N", scale=alt.Scale(domain=["Baseline", "Optimized"], range=["#9aafa1", "#12765b"]),
                        legend=None),
        tooltip=["Plan:N", alt.Tooltip("Value:Q", format=".3f", title=unit)],
    ).properties(height=145)
    st.altair_chart(chart, width="stretch")
    dataframe([{"Estimate": title, "Unit": unit, **{x.title(): round(result[x][key], 3)
                                                   for x in ("baseline", "optimized", "savings")}}
               for key, (title, unit) in labels.items()])
    with st.container(border=True):
        st.subheader("Run assumptions")
        st.write(f'{a["fuel"]} · {a["efficiency"]:g} {a["unit"]} · '
                 f'{a["price"]:g} {a["currency"]}/L · {a["factor"]:g} kg CO₂/L')
        st.caption(f'Emission factor: {a["factor_source"]}. Estimates cover fuel and tailpipe CO₂. '
                   'Actual results vary with idling, loads, traffic, road grade and driving conditions.')


def history_page():
    page_title("Reports & history", "Open saved runs, download results and back up the local SQLite database.")
    runs = db.history()
    if runs:
        dataframe([{"Run": n, "Saved": date, "Status": status, "Baseline (km)": None if before is None else round(before, 3),
                    "Optimized (km)": None if after is None else round(after, 3)}
                   for n, date, status, before, after in runs])
    run = run_picker("Export run", "history-run")
    if run:
        st.download_button("Download run snapshot (JSON)", json.dumps(run, ensure_ascii=False, indent=2),
                           f'run-{run["run_id"]}.json', "application/json")
        if run["status"] == "Routing failed":
            st.error(run["error"])
        else:
            first, second, third = st.columns(3)
            file = f'run-{run["run_id"]}'
            first.download_button("Route assignments (CSV)", stops_csv(run), f"{file}-routes.csv", "text/csv")
            second.download_button("Run summary (CSV)", summary_csv(run), f"{file}-summary.csv", "text/csv")
            third.download_button("Formatted report (PDF)", report_pdf(run), f"{file}-report.pdf", "application/pdf")
    st.divider()
    st.download_button("Download SQLite backup", db.database_bytes(), "waste-management-backup.db", "application/x-sqlite3")


def simulation():
    thresholds, bins = db.thresholds_and_bins()
    depot, vehicles, assumptions = db.settings()
    page_title("What-if simulation", "Test new fill levels, an extra bin or a smaller fleet. Scenario records stay in run history.")
    if not bins:
        st.info("Load or add bins before starting a simulation.")
        st.page_link(BINS, label="Open waste bins")
        return
    by_id = {row["bin_id"]: row for row in bins}
    with st.container(border=True):
        st.subheader("Change a fill level")
        existing = st.selectbox("Bin to adjust", list(by_id))
        original = by_id[existing]
        fill = st.slider("Simulated fill (%)", 0.0, 100.0, float(original["fill_percent"]), step=.5,
                         key=f"sim-fill-{existing}")
        changed = enrich({**original, "fill_percent": fill}, thresholds)
        if original["measured_kg"] is not None and st.checkbox("Estimate weight from simulated fill"):
            changed = enrich({**changed, "measured_kg": None}, thresholds)
        a, b = st.columns(2)
        a.metric("Priority", f'{original["priority"]} → {changed["priority"]}')
        b.metric("Simulated demand", f'{changed["demand_kg"]:.3f} kg',
                 f'{changed["demand_kg"]-original["demand_kg"]:+.3f} kg', delta_color="off")
        sim_bins = [changed if row["bin_id"] == existing else row for row in bins]
    valid = True
    if st.toggle("Add an extra bin to this scenario"):
        with st.container(border=True):
            st.subheader("Temporary bin")
            st.caption("The default extra location is included in the Bengaluru routing cache.")
            extra = bin_fields({"bin_id": "SIM-01", "latitude": db.WHAT_IF_POINT[0],
                                "longitude": db.WHAT_IF_POINT[1], "address": "Richmond Town East",
                                "fill_percent": 95, "capacity_kg": 100})
            rows, issues = db.validate(pd.DataFrame([extra]), thresholds)
            if issues:
                valid = False
                st.error(issues[0]["Issue"])
            elif rows[0]["bin_id"].casefold() in {item.casefold() for item in by_id}:
                valid = False
                st.error("Choose a temporary bin ID that does not exist in the directory.")
            else:
                sim_bins.extend(rows)
    with st.container(border=True):
        st.subheader("Simulated fleet and stops")
        trucks = fleet_controls(vehicles, "sim")
        chosen = selection(sim_bins, "sim")
    mode = routing_control("sim", default=int(depot != db.DEPOT))
    if valid:
        launch_plan(sim_bins, chosen, depot, trucks, assumptions, thresholds, mode, "What-if simulation", "sim")
