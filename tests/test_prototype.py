from io import BytesIO
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import pandas as pd
import requests

from modules import data_manager as db
from modules.distance_matrix import matrix_from_response
from modules.environmental import impact
from modules.optimizer import plan, solve
from modules.priority import priority
from modules.report_generator import report_pdf, stops_csv, summary_csv
from modules.routing import RoutingError, coords, table


class PrototypeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        patcher = patch.object(db, "DB_PATH", Path(self.temp.name) / "waste.db")
        patcher.start()
        self.addCleanup(patcher.stop)
        db.initialize()

    def test_upload_validation(self):
        csv = b"bin_id,latitude,longitude,fill_percent,capacity_kg\nA,12,77,80,100\nB,210,77,60,120\nB,11,78,90,90"
        rows, issues = db.validate(db.read_upload("sample.csv", csv))
        self.assertEqual([(r["bin_id"], r["demand_kg"]) for r in rows], [("A", 80)])
        self.assertEqual([i["File row"] for i in issues], [3, 4])
        self.assertIn("latitude", issues[0]["Issue"])
        self.assertIn("Duplicate", issues[1]["Issue"])

        excel = BytesIO()
        pd.DataFrame([dict(bin_id="XL", latitude=12, longitude=77, fill_percent=80,
                           capacity_kg=100, measured_kg=65)]).to_excel(excel, engine="openpyxl", index=False)
        rows, issues = db.validate(db.read_upload("sample.xlsx", excel.getvalue()))
        self.assertFalse(issues)
        self.assertEqual(rows[0]["demand_kg"], 65)

    def test_priority_boundaries(self):
        self.assertEqual([priority(n) for n in [0, 40, 40.1, 70, 70.1, 89.9, 90, 100]],
                         ["Low", "Low", "Medium", "Medium", "High", "High", "Critical", "Critical"])
        self.assertEqual(priority(71, (35, 75, 95)), "Medium")

    def test_environmental_units_and_zero_baseline(self):
        result = impact(50_000, 40_000, db.ASSUMPTIONS)
        self.assertEqual(result["distance_pct"], 20)
        self.assertEqual(result["savings"]["fuel_l"], 2.5)
        self.assertEqual(result["savings"]["cost"], 225)
        self.assertAlmostEqual(result["savings"]["co2_kg"], 6.7)
        alternate = impact(50_000, 40_000, {**db.ASSUMPTIONS, "unit": "L/100 km", "efficiency": 25})
        self.assertEqual(result, alternate)
        self.assertIsNone(impact(0, 0, db.ASSUMPTIONS)["distance_pct"])

    def test_offline_matrix_and_unavailability(self):
        depot, _, _ = db.settings()
        points = [coords(depot), coords(db.sample_bins()[0])]
        distance, duration, source = table(points, "sample")
        self.assertGreater(distance[0][1], 0)
        self.assertGreater(duration[0][1], 0)
        self.assertIn("cache", source)
        with patch("modules.routing.requests.get", side_effect=requests.Timeout):
            with self.assertRaisesRegex(RoutingError, "Cached Bengaluru sample"):
                table(points, "online")
        stub = {"code": "Ok", "distances": distance, "durations": duration}
        with patch("modules.routing.requests.get") as get:
            get.return_value.json.return_value = stub
            self.assertEqual(table(points, "online")[2], "Live OSRM")
            self.assertEqual(table(points, "online")[2], "Local OSRM cache")
            get.assert_called_once()

    def test_missing_roads_and_capacity(self):
        distances, _ = matrix_from_response({"distances": [[0, None, 80], [None, 0, 90], [80, 90, 0]],
                                             "durations": [[0, None, 10], [None, 0, 10], [10, 10, 0]]}, 3)
        bins = [{"priority": "Critical", "demand_kg": 90}, {"priority": "High", "demand_kg": 60}]
        sequences, _ = solve(distances, bins, [{"capacity_kg": 65}])
        self.assertEqual(sequences, [[0, 2, 0]])

    def test_full_cached_plan_persistence_and_exports(self):
        thresholds, bins = db.thresholds_and_bins()
        depot, trucks, assumptions = db.settings()
        selected = [b for b in bins if b["priority"] != "Low"]
        result = plan(bins, selected, depot, trucks, assumptions, thresholds, "sample", "Collection plan")
        self.assertEqual(result["status"], "Complete")
        served = []
        for route in result["routes"]:
            self.assertLessEqual(route["load_kg"], route["capacity_kg"])
            served.extend(s["bin_id"] for s in route["stops"])
            if route["stops"]:
                self.assertGreater(len(route["geometry"]), 2)
            self.assertEqual(sorted(route["baseline_stops"]), sorted(s["bin_id"] for s in route["stops"]))
        self.assertCountEqual(served, [b["bin_id"] for b in selected])
        run = db.load_run(db.save_run(result))
        self.assertEqual(run["routes"], result["routes"])
        self.assertIn(b"BLR-01", stops_csv(run))
        self.assertIn(b"Distance (km)", summary_csv(run))
        self.assertTrue(report_pdf(run).startswith(b"%PDF"))
        self.assertTrue(db.database_bytes().startswith(b"SQLite format 3"))
