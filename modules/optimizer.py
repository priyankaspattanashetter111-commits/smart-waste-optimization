import math

from ortools.constraint_solver import pywrapcp, routing_enums_pb2

from .environmental import impact
from .priority import LEVELS
from .routing import coords, geometry, table, RoutingError

SEARCH_SECONDS = 3
PALETTE = ("#087f60", "#255dd2", "#9454b7", "#a25312", "#117b96", "#bc5378", "#526517", "#504dc2")


def solve(distances, bins, vehicles):
    count = len(distances)
    manager = pywrapcp.RoutingIndexManager(count, len(vehicles), 0)
    router = pywrapcp.RoutingModel(manager)
    max_arc = max(1, max((round(d) for row in distances for d in row if d is not None), default=1))
    bound = (count + len(vehicles)) * max_arc + 1
    missing_cost = bound * (count + 1) ** len(LEVELS)
    costs = [[missing_cost if d is None else round(d) for d in row] for row in distances]

    def cost(a, b):
        return costs[manager.IndexToNode(a)][manager.IndexToNode(b)]

    router.SetArcCostEvaluatorOfAllVehicles(router.RegisterTransitCallback(cost))
    demands = [0] + [round(row["demand_kg"] * 1000) for row in bins]
    caps = [math.floor(v["capacity_kg"] * 1000 + 1e-7) for v in vehicles]

    def demand(index):
        return demands[manager.IndexToNode(index)]

    router.AddDimensionWithVehicleCapacity(router.RegisterUnaryTransitCallback(demand), 0, caps, True, "Weight")
    ends = [router.End(i) for i in range(len(vehicles))]
    # Removing forbidden arcs still permits each optional node's self-loop and unused trucks.
    for index in range(router.Size()):
        frm = manager.IndexToNode(index)
        for target in [*range(router.Size()), *ends]:
            to = manager.IndexToNode(target)
            if index != target and not (frm == 0 and to == 0) and distances[frm][to] is None:
                router.NextVar(index).RemoveValue(target)
    for i, row in enumerate(bins, 1):
        penalty = bound * (count + 1) ** LEVELS.index(row["priority"])
        router.AddDisjunction([manager.NodeToIndex(i)], penalty)
    params = pywrapcp.DefaultRoutingSearchParameters()
    params.first_solution_strategy = routing_enums_pb2.FirstSolutionStrategy.PARALLEL_CHEAPEST_INSERTION
    params.local_search_metaheuristic = routing_enums_pb2.LocalSearchMetaheuristic.GUIDED_LOCAL_SEARCH
    params.time_limit.seconds = SEARCH_SECONDS
    assignment = router.SolveWithParameters(params)
    if assignment is None:
        raise RoutingError("The solver could not build a feasible plan within the search limit.")
    sequences = []
    for vehicle in range(len(vehicles)):
        index = router.Start(vehicle)
        sequence = [0]
        while not router.IsEnd(index):
            index = assignment.Value(router.NextVar(index))
            sequence.append(manager.IndexToNode(index))
        sequences.append(sequence)
    return sequences, routing_enums_pb2.RoutingSearchStatus.Value.Name(router.status())


def totals(sequence, distance, duration):
    if len(sequence) <= 2:
        return 0.0, 0.0
    pairs = list(zip(sequence, sequence[1:]))
    return (sum(distance[a][b] for a, b in pairs), sum(duration[a][b] for a, b in pairs))


def plan(all_bins, bins, depot, vehicles, assumptions, thresholds, mode, scenario):
    points = [coords(depot), *map(coords, bins)]
    distance, duration, source = table(points, mode)
    sequences, solver_status = solve(distance, bins, vehicles)
    routes, warnings = [], []
    served = {i for seq in sequences for i in seq if i}
    misses = []
    total_demand = sum(r["demand_kg"] for r in bins)
    total_cap = sum(v["capacity_kg"] for v in vehicles)
    if total_demand > total_cap:
        warnings.append(f"Selected demand ({total_demand:,.1f} kg) exceeds total fleet capacity ({total_cap:,.1f} kg).")
    for i, row in enumerate(bins, 1):
        if i in served:
            continue
        if row["demand_kg"] > max(v["capacity_kg"] for v in vehicles):
            reason = "Demand exceeds every truck's capacity"
        elif distance[0][i] is None or distance[i][0] is None:
            reason = "No round-trip road connection to depot"
        else:
            reason = "Unassigned under route, capacity and search limits"
        misses.append({**row, "reason": reason})
    fallback_ids = []
    for index, (vehicle, seq) in enumerate(zip(vehicles, sequences)):
        stop_nodes = seq[1:-1]
        route_m, route_s = totals(seq, distance, duration)
        baseline_seq = [0, *sorted(stop_nodes, key=lambda i: bins[i - 1]["bin_id"].casefold()), 0]
        if stop_nodes and any(distance[a][b] is None for a, b in zip(baseline_seq, baseline_seq[1:])):
            baseline_seq = seq
            fallback_ids.append(vehicle["vehicle_id"])
        baseline_m, _ = totals(baseline_seq, distance, duration)
        shape, shape_source = [], "No assigned stops"
        if stop_nodes:
            try:
                shape, shape_source = geometry([points[i] for i in seq], mode)
            except RoutingError as exc:
                shape_source = "Road geometry unavailable"
                warnings.append(f'{vehicle["vehicle_id"]} map line omitted. {exc}')
        stops = [
            {"order": order, "bin_id": bins[node - 1]["bin_id"], "demand_kg": bins[node - 1]["demand_kg"],
             "priority": bins[node - 1]["priority"], "leg_m": distance[previous][node],
             "leg_s": duration[previous][node]}
            for order, (previous, node) in enumerate(zip(seq, stop_nodes), 1)
        ]
        routes.append({**vehicle, "stops": stops, "distance_m": route_m, "duration_s": route_s,
                       "load_kg": sum(s["demand_kg"] for s in stops), "baseline_m": baseline_m,
                       "baseline_stops": [bins[i - 1]["bin_id"] for i in baseline_seq[1:-1]],
                       "return_m": distance[seq[-2]][0] if stop_nodes else 0,
                       "return_s": duration[seq[-2]][0] if stop_nodes else 0,
                       "geometry": shape, "geometry_source": shape_source, "color": PALETTE[index]})
    if fallback_ids:
        warnings.append("Baseline retained optimized order on disconnected ID-order routes for " + ", ".join(fallback_ids) + ".")
    return {"scenario": scenario, "status": "Complete" if not misses else ("Partial" if served else "Unserved"),
            "source": source, "solver_status": solver_status, "all_bins": all_bins, "selected": bins,
            "depot": depot, "vehicles": vehicles, "assumptions": assumptions, "thresholds": thresholds,
            "routing_mode": mode, "warnings": warnings, "routes": routes, "unserved": misses,
            "impact": impact(sum(r["baseline_m"] for r in routes), sum(r["distance_m"] for r in routes), assumptions)}
