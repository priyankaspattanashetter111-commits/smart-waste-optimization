BASELINE_RULE = (
    "Each truck serves the same bins as the optimized plan, ordered by bin ID. "
    "If an ordered route contains an unreachable road leg, that truck retains its optimized order."
)


def impact(baseline_m, optimized_m, assumptions):
    efficiency = assumptions["efficiency"]

    def metrics(metres):
        km = metres / 1000
        litres = km / efficiency if assumptions["unit"] == "km/L" else km * efficiency / 100
        return {"distance_km": km, "fuel_l": litres, "cost": litres * assumptions["price"],
                "co2_kg": litres * assumptions["factor"]}

    baseline, optimized = metrics(baseline_m), metrics(optimized_m)
    savings = {key: baseline[key] - optimized[key] for key in baseline}
    percentage = savings["distance_km"] / baseline["distance_km"] * 100 if baseline_m else None
    return {"baseline": baseline, "optimized": optimized, "savings": savings, "distance_pct": percentage}
