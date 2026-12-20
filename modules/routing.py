from functools import lru_cache
import json
import os
from threading import Lock
import time

import requests

from .data_manager import DATA, cache_get, cache_put
from .distance_matrix import matrix_from_response

PUBLIC = "https://routing.openstreetmap.de/routed-car"
ENDPOINT = os.getenv("SMART_WASTE_OSRM", PUBLIC).rstrip("/")
MAX_BINS = 25
_rate_lock = Lock()
_last_request = 0.0


class RoutingError(RuntimeError):
    pass


def coords(location):
    return round(location["latitude"], 6), round(location["longitude"], 6)


@lru_cache(maxsize=1)
def fixture():
    return json.loads((DATA / "sample_osrm.json").read_text(encoding="utf-8"))


def sample_indices(points):
    lookup = {tuple(point): i for i, point in enumerate(fixture()["coordinates"])}
    return [lookup[p] for p in points] if all(p in lookup for p in points) else None


def request(service, points, params):
    global _last_request
    path = ";".join(f"{lon:.6f},{lat:.6f}" for lat, lon in points)
    cache_key = f"{ENDPOINT}/{service}/{path}?{json.dumps(params, sort_keys=True)}"
    cached = cache_get(cache_key)
    if cached is not None:
        return cached, "Local OSRM cache"
    with _rate_lock:
        cached = cache_get(cache_key)
        if cached is not None:
            return cached, "Local OSRM cache"
        time.sleep(max(0, 1.1 - (time.monotonic() - _last_request)))
        _last_request = time.monotonic()
        try:
            response = requests.get(
                f"{ENDPOINT}/{service}/v1/driving/{path}", params={**params, "generate_hints": "false"},
                headers={"User-Agent": "SmartWasteClassroomPrototype/1.0"}, timeout=(5, 15),
            )
            payload = response.json()
            if payload.get("code") in {"TooBig", "NoTable", "NoSegment", "NoRoute"}:
                reason = {
                    "TooBig": "Try fewer bins in this run.",
                    "NoTable": "These locations do not have a usable road-distance table.",
                    "NoSegment": "At least one location could not be matched to a road. Check the coordinates.",
                    "NoRoute": "The requested sequence is not connected by a road route.",
                }
                raise RoutingError(reason[payload["code"]])
            response.raise_for_status()
            if payload.get("code") != "Ok":
                raise RoutingError("OSRM could not process these locations.")
        except (requests.RequestException, ValueError, AttributeError) as exc:
            raise RoutingError("OSRM could not return routing data. Try again or choose Cached Bengaluru sample.") from exc
        cache_put(cache_key, payload)
        return payload, "Live OSRM"


def table(points, mode):
    if len(points) > MAX_BINS + 1:
        raise RoutingError(f"Select at most {MAX_BINS} bins for this classroom run.")
    if mode == "sample":
        indices = sample_indices(points)
        if indices is None:
            raise RoutingError("The bundled cache covers the Bengaluru sample locations. Use Online OSRM for new coordinates.")
        cached = fixture()
        return (
            [[cached["distances"][a][b] for b in indices] for a in indices],
            [[cached["durations"][a][b] for b in indices] for a in indices],
            "Bundled OSRM sample cache",
        )
    payload, source = request("table", points, {"annotations": "distance,duration"})
    try:
        distance, duration = matrix_from_response(payload, len(points))
    except ValueError as exc:
        raise RoutingError(str(exc)) from exc
    return distance, duration, source


def geometry(points, mode):
    if mode == "sample":
        indices = sample_indices(points)
        if indices is None:
            raise RoutingError("Road geometry is outside the bundled cache.")
        paths = fixture()["legs"]
        return [point for a, b in zip(indices, indices[1:])
                for point in paths.get(f"{a},{b}", [])], "Bundled OSRM leg cache"
    payload, source = request("route", points, {
        "overview": "full", "geometries": "geojson", "steps": "false", "continue_straight": "false",
    })
    try:
        return [[lat, lon] for lon, lat in payload["routes"][0]["geometry"]["coordinates"]], source
    except (KeyError, IndexError, ValueError, TypeError) as exc:
        raise RoutingError("OSRM did not return usable road geometry.") from exc
