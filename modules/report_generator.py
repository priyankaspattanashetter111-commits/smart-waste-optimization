import csv
from io import BytesIO, StringIO
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import LongTable, Paragraph, SimpleDocTemplate, Spacer, TableStyle

from .environmental import BASELINE_RULE


def safe_cell(value):
    if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@", "\t", "\r", "\n")):
        return "'" + value
    return value


def csv_bytes(rows):
    buffer = StringIO(newline="")
    writer = csv.writer(buffer)
    writer.writerows([[safe_cell(value) for value in row] for row in rows])
    return buffer.getvalue().encode("utf-8-sig")


def stops_csv(run):
    rows = [["run_id", "vehicle_id", "stop_order", "bin_id", "priority", "demand_kg", "leg_distance_m",
             "leg_duration_s", "service_status"]]
    for route in run["routes"]:
        rows.extend([[run["run_id"], route["vehicle_id"], stop["order"], stop["bin_id"], stop["priority"],
                      stop["demand_kg"], stop["leg_m"], stop["leg_s"], "Assigned"] for stop in route["stops"]])
        if route["stops"]:
            rows.append([run["run_id"], route["vehicle_id"], len(route["stops"]) + 1, "Depot", "", 0,
                         route["return_m"], route["return_s"], "Return"])
    rows.extend([[run["run_id"], "", "", row["bin_id"], row["priority"], row["demand_kg"], "", "",
                  f'Unserved: {row["reason"]}'] for row in run["unserved"]])
    return csv_bytes(rows)


def summary_rows(run):
    a = run["assumptions"]
    impact = run["impact"]
    return [
        ["Run", run["run_id"]], ["Timestamp", run["timestamp"]], ["Scenario", run["scenario"]],
        ["Status", run["status"]], ["Solver status", run["solver_status"]], ["Road matrix", run["source"]],
        ["Depot", f'{run["depot"]["name"]} ({run["depot"]["latitude"]}, {run["depot"]["longitude"]})'],
        ["Bins selected", len(run["selected"])], ["Bins unserved", len(run["unserved"])],
        ["Selected demand (kg)", round(sum(b["demand_kg"] for b in run["selected"]), 3)],
        ["Fleet", ", ".join(f'{v["vehicle_id"]} ({v["capacity_kg"]:g} kg)' for v in run["vehicles"])],
        ["Baseline", BASELINE_RULE], ["Priority thresholds (%)", ", ".join(map(str, run["thresholds"]))],
        ["Fuel and efficiency", f'{a["fuel"]}, {a["efficiency"]:g} {a["unit"]}'],
        ["Fuel price", f'{a["price"]:g} {a["currency"]}/L'],
        ["Emission factor", f'{a["factor"]:g} kg CO2/L ({a["factor_source"]})'],
        ["Distance reduction (%)", "Unavailable" if impact["distance_pct"] is None else round(impact["distance_pct"], 4)],
        ["Geometry", "; ".join(f'{r["vehicle_id"]}: {r["geometry_source"]}' for r in run["routes"])],
        ["Warnings", " ".join(run["warnings"])],
        ["Map data", "OpenStreetMap contributors (ODbL), https://www.openstreetmap.org/copyright"],
    ]


def metric_rows(run):
    result = run["impact"]
    metrics = {"distance_km": "Distance (km)", "fuel_l": "Fuel (L)", "cost": f'Fuel cost ({run["assumptions"]["currency"]})',
               "co2_kg": "Tailpipe CO2 (kg)"}
    return [[title, *[round(result[s][key], 4) for s in ("baseline", "optimized", "savings")]]
            for key, title in metrics.items()]


def summary_csv(run):
    return csv_bytes([["Field", "Value"], *summary_rows(run), [],
                      ["Estimate", "Baseline", "Optimized", "Savings"], *metric_rows(run)])


def report_pdf(run):
    buffer = BytesIO()
    styles = getSampleStyleSheet()
    tree = [Paragraph("Waste collection route report", styles["Title"]),
            Paragraph("Municipal operations prototype", styles["Heading2"]),
            Paragraph("Distance, fuel and emissions are estimates for the same served bins.", styles["BodyText"])]

    def table(heading, header, rows, widths):
        tree.extend([Spacer(1, 4 * mm), Paragraph(heading, styles["Heading2"])])
        contents = [[Paragraph(escape(str(v)), styles["BodyText"]) for v in row]
                    for row in [header, *rows]]
        element = LongTable(contents, colWidths=[w * mm for w in widths], repeatRows=1)
        element.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#d8ebdf")),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f1f6f2")]),
            ("VALIGN", (0, 0), (-1, -1), "TOP"), ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
        ]))
        tree.append(element)

    table("Run details", ["Field", "Value"], summary_rows(run), [47, 113])
    table("Environmental estimates", ["Metric", "Baseline", "Optimized", "Savings"], metric_rows(run), [61, 33, 33, 33])
    table("Vehicle assignments", ["Vehicle", "Visit order (starts and ends at depot)", "Load (kg)", "km"], [
        [r["vehicle_id"], " > ".join(s["bin_id"] for s in r["stops"]) or "Idle", round(r["load_kg"], 3),
         round(r["distance_m"] / 1000, 3)] for r in run["routes"]
    ], [28, 85, 24, 23])
    if run["unserved"]:
        table("Unserved bins", ["Bin", "Priority", "Demand (kg)", "Reason"], [
            [b["bin_id"], b["priority"], b["demand_kg"], b["reason"]] for b in run["unserved"]
        ], [29, 25, 27, 79])
    SimpleDocTemplate(buffer, title="Waste collection route report", leftMargin=48, rightMargin=48).build(tree)
    return buffer.getvalue()
