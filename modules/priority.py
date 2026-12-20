LEVELS = ("Low", "Medium", "High", "Critical")
COLORS = {"Low": "#15803d", "Medium": "#c08b0a", "High": "#de6a21", "Critical": "#cf394e"}
DEFAULT_THRESHOLDS = (40.0, 70.0, 90.0)


def priority(fill, thresholds=DEFAULT_THRESHOLDS):
    low, medium, critical = thresholds
    if fill <= low:
        return "Low"
    if fill <= medium:
        return "Medium"
    return "High" if fill < critical else "Critical"


def enrich(row, thresholds=DEFAULT_THRESHOLDS):
    measured = row.get("measured_kg")
    return {
        **row,
        "priority": priority(row["fill_percent"], thresholds),
        "demand_kg": round(measured if measured is not None else row["capacity_kg"] * row["fill_percent"] / 100, 3),
    }
