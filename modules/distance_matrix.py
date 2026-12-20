import math


def matrix_from_response(payload, size):
    matrices = []
    for key in ("distances", "durations"):
        values = payload.get(key)
        if not isinstance(values, list) or len(values) != size:
            raise ValueError(f"OSRM did not return a complete {key} table.")
        for row in values:
            if not isinstance(row, list) or len(row) != size:
                raise ValueError(f"OSRM returned an incomplete {key} row.")
            if any(v is not None and (not isinstance(v, (int, float)) or v < 0 or not math.isfinite(v))
                   for v in row):
                raise ValueError(f"OSRM returned invalid {key}.")
        matrices.append(values)
    distances, durations = matrices
    for i in range(size):
        for j in range(size):
            if distances[i][j] is None or durations[i][j] is None:
                distances[i][j] = durations[i][j] = None
    return distances, durations
