"""Comprehensive tests for the Hybrid Crop Recommendation Engine & API."""

import copy
import json
import os
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from unittest.mock import patch

from latur_crop_project.api.main import RecommendationHandler, RecommendationHTTPServer
from latur_crop_project.config import DIVISION_MONTHLY_CLIMATE
from latur_crop_project.db import get_connection
from latur_crop_project.init_db import seed_database
from latur_crop_project.recommendation_engine.climate_scoring import (
    get_growing_window_months,
    get_sowing_window_scenarios,
    score_temperature,
)
from latur_crop_project.recommendation_engine.confidence import compute_confidence
from latur_crop_project.recommendation_engine.hybrid_engine import (
    HybridRecommendationEngine,
    LocationValidationError,
)
from latur_crop_project.recommendation_engine.rainfall_scoring import score_rainfall
from latur_crop_project.recommendation_engine.soil_scoring import (
    analyze_soil_health_gap,
    classify_soil_provenance,
    normalize_soil_record,
    validate_soil_lab_inputs,
)
from latur_crop_project.recommendation_engine.water_scoring import (
    normalize_irrigation_reliability,
    score_water_and_growing,
)


class HybridEngineTestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp_dir = tempfile.TemporaryDirectory()
        cls.db_path = os.path.join(cls.tmp_dir.name, "test_crops.db")
        seed_database(cls.db_path)
        cls.engine = HybridRecommendationEngine(db_path=cls.db_path)

    @classmethod
    def tearDownClass(cls):
        cls.tmp_dir.cleanup()

    def _by_id(self, res, crop_id):
        for r in res["recommendations"]:
            if r["crop_id"] == crop_id:
                return r
        self.fail(f"Crop {crop_id} not found in results")

    def test_1_latur_ausa_standard_mode_uses_measured_soil_with_null_ec(self):
        res = self.engine.recommend(
            district="Latur",
            tehsil="Ausa",
            land_area=2,
            land_unit="acre",
            soil_type="black",
            water_source="limited",
            season="all",
            mode="standard",
        )
        self.assertEqual(res["district"], "Latur")
        self.assertEqual(res["tehsil"], "Ausa")
        self.assertTrue(res["regional_soil_available"])

        soy = self._by_id(res, "soybean")
        self.assertEqual(soy["soil_mode"], "regional_measured")
        # Problem 3: Latur SoilGrids baseline has EC=NULL, must NOT invent EC
        self.assertIn("ec", soy["missing_data"])
        self.assertEqual(soy["marketInfo"]["status"], "live_apmc")
        self.assertIsNotNone(soy["factors"]["market"])
        self.assertIn(soy["confidence"], ("high", "medium"))
        self.assertGreaterEqual(soy["suitability_score"], 75)

    def test_2_complete_soil_lab_results_increase_coverage_and_differentiate_crops(self):
        acidic_lab = {
            "ph": 5.6,
            "ec": 0.4,
            "organic_carbon": 0.85,
            "nitrogen": 310,
            "phosphorus": 32,
            "potassium": 290,
        }
        res_acid = self.engine.recommend(
            district="Satara",
            tehsil="Mahabaleshwar",
            soil_type="red",
            water_source="drip",
            mode="soil_lab",
            soil_lab_data=acidic_lab,
        )
        straw_acid = self._by_id(res_acid, "strawberry")
        self.assertEqual(straw_acid["soilLabMatch"]["soilCoveragePercent"], 100.0)
        self.assertEqual(straw_acid["soilLabMatch"]["missingSoilParams"], [])
        self.assertFalse(straw_acid["notSuitable"])

        alkaline_saline_lab = {
            "ph": 8.6,
            "ec": 3.2,
            "organic_carbon": 0.32,
            "nitrogen": 180,
            "phosphorus": 14,
            "potassium": 260,
        }
        res_alk = self.engine.recommend(
            district="Satara",
            tehsil="Mahabaleshwar",
            soil_type="red",
            water_source="drip",
            mode="soil_lab",
            soil_lab_data=alkaline_saline_lab,
        )
        straw_alk = self._by_id(res_alk, "strawberry")
        self.assertTrue(straw_alk["notSuitable"])
        self.assertLess(straw_alk["suitability_score"], straw_acid["suitability_score"])

    def test_3_partial_soil_lab_never_invents_missing_params(self):
        # Only pH (35%) and EC (25%) supplied = 60% soil coverage; N/P/K/OC are None
        partial_lab = {"ph": 6.8, "ec": 0.6}
        gap = analyze_soil_health_gap(partial_lab)
        self.assertIsNotNone(gap)
        self.assertTrue(gap["params"]["ph"]["measured"])
        self.assertTrue(gap["params"]["ec"]["measured"])
        self.assertFalse(gap["params"]["nitrogen"]["measured"])
        self.assertIsNone(gap["params"]["nitrogen"]["value"])
        self.assertFalse(gap["params"]["phosphorus"]["measured"])
        self.assertIsNone(gap["params"]["phosphorus"]["value"])
        self.assertFalse(gap["params"]["potassium"]["measured"])
        self.assertIsNone(gap["params"]["potassium"]["value"])
        self.assertFalse(gap["params"]["organicCarbon"]["measured"])
        self.assertIsNone(gap["params"]["organicCarbon"]["value"])

        res = self.engine.recommend(
            district="Latur",
            tehsil="Ausa",
            soil_type="black",
            water_source="limited",
            mode="soil_lab",
            soil_lab_data=partial_lab,
        )
        soy = self._by_id(res, "soybean")
        self.assertEqual(soy["soilLabMatch"]["soilCoveragePercent"], 60.0)
        self.assertEqual(
            set(soy["soilLabMatch"]["missingSoilParams"]),
            {"nitrogen", "phosphorus", "potassium", "organic_carbon"},
        )
        self.assertIsNone(soy["soilLabMatch"]["nitrogenScore"])
        self.assertIsNone(soy["soilLabMatch"]["phosphorusScore"])
        self.assertIsNone(soy["soilLabMatch"]["potassiumScore"])
        self.assertIsNone(soy["soilLabMatch"]["npkScore"])
        self.assertIsNone(soy["soilLabMatch"]["ocScore"])
        # Raw presence is 90.0%, while reliability-adjusted data_coverage_percent penalizes static/stale baselines
        self.assertEqual(soy["raw_presence_percent"], 90.0)
        self.assertLess(soy["data_coverage_percent"], 90.0)
        res_full = self.engine.recommend(
            district="Latur",
            tehsil="Ausa",
            soil_type="black",
            water_source="limited",
            mode="soil_lab",
            soil_lab_data={"ph": 6.8, "ec": 0.6, "organic_carbon": 0.6, "nitrogen": 300, "phosphorus": 30, "potassium": 300},
        )
        full_soy = self._by_id(res_full, "soybean")
        self.assertLess(soy["data_coverage_percent"], full_soy["data_coverage_percent"])

    def test_4_rainfed_vs_canal_water_constraints(self):
        res_rainfed = self.engine.recommend(
            district="Latur",
            tehsil="Ausa",
            soil_type="black",
            water_source="rainfed",
            mode="standard",
        )
        sugarcane_rf = self._by_id(res_rainfed, "sugarcane")
        jowar_rf = self._by_id(res_rainfed, "jowar")
        self.assertTrue(sugarcane_rf["waterConflict"])
        self.assertTrue(sugarcane_rf["notSuitable"])
        self.assertLessEqual(sugarcane_rf["suitability_score"], 46.0)
        self.assertFalse(jowar_rf["notSuitable"])
        self.assertGreater(jowar_rf["suitability_score"], sugarcane_rf["suitability_score"])

        res_canal = self.engine.recommend(
            district="Latur",
            tehsil="Ausa",
            soil_type="black",
            water_source="canal",
            mode="standard",
        )
        sugarcane_canal = self._by_id(res_canal, "sugarcane")
        self.assertFalse(sugarcane_canal["waterConflict"])
        self.assertGreater(sugarcane_canal["suitability_score"], sugarcane_rf["suitability_score"] + 25)

    def test_5_soil_type_black_vs_rocky(self):
        res_black = self.engine.recommend(district="Latur", tehsil="Ausa", soil_type="black")
        res_rocky = self.engine.recommend(district="Latur", tehsil="Ausa", soil_type="rocky")
        soy_black = self._by_id(res_black, "soybean")
        soy_rocky = self._by_id(res_rocky, "soybean")
        custard_rocky = self._by_id(res_rocky, "custard_apple")
        self.assertGreater(soy_black["suitability_score"], soy_rocky["suitability_score"] + 15)
        self.assertTrue(soy_rocky["notSuitable"])
        self.assertFalse(custard_rocky["notSuitable"])

    def test_6_regional_differences_konkan_vs_marathwada(self):
        res_ratnagiri = self.engine.recommend(
            district="Ratnagiri",
            tehsil="Ratnagiri",
            soil_type="red",
            water_source="rainfed",
        )
        mango_konkan = self._by_id(res_ratnagiri, "mango")
        cotton_konkan = self._by_id(res_ratnagiri, "cotton")
        self.assertFalse(mango_konkan["notSuitable"])
        self.assertGreater(mango_konkan["suitability_score"], cotton_konkan["suitability_score"])

    def test_7_unavailable_market_sets_market_null_and_missing_data(self):
        # Solapur/Sangola now has both district APMC pomegranate market coverage AND regional SoilGrids baseline (with EC=NULL)
        res = self.engine.recommend(
            district="Solapur",
            tehsil="Sangola",
            soil_type="mixed",
            water_source="drip",
            mode="standard",
        )
        self.assertTrue(res["regional_soil_available"])
        pom = self._by_id(res, "pomegranate")
        self.assertIsNotNone(pom["factors"]["market"])
        self.assertNotIn("market", pom["missing_data"])
        self.assertIn("ec", pom["missing_data"])
        self.assertNotEqual(pom["marketInfo"]["status"], "unavailable")
        self.assertEqual(pom["confidence"], "medium")

        # When APMC, MSP, and non-MSP benchmarks (and regional soil) are absent in an isolated DB, missing_data reports both cleanly
        with tempfile.TemporaryDirectory() as tmp:
            db_unavail = os.path.join(tmp, "unavail_mkt.db")
            seed_database(db_unavail)
            conn = get_connection(db_unavail)
            conn.execute("DELETE FROM price_data")
            conn.execute("DELETE FROM mandi_price_history")
            conn.execute("DELETE FROM soil_data WHERE region_id IN (SELECT region_id FROM regions WHERE district='Solapur' AND tehsil='Sangola')")
            conn.execute("UPDATE crops SET msp_price = NULL")
            conn.commit()
            conn.close()
            with patch.dict(
                "latur_crop_project.recommendation_engine.market_scoring.NON_MSP_REFERENCE_PRICES",
                {},
                clear=True,
            ):
                eng_u = HybridRecommendationEngine(db_path=db_unavail)
                res_u = eng_u.recommend(
                    district="Solapur",
                    tehsil="Sangola",
                    soil_type="mixed",
                    water_source="drip",
                    mode="standard",
                )
            self.assertFalse(res_u["regional_soil_available"])
            pom_u = self._by_id(res_u, "pomegranate")
            self.assertIsNone(pom_u["factors"]["market"])
            self.assertIn("market", pom_u["missing_data"])
            self.assertIn("regional_soil_chemistry", pom_u["missing_data"])
            self.assertEqual(pom_u["marketInfo"]["status"], "unavailable")
            self.assertLess(pom_u["data_coverage_percent"], 80.0)
            self.assertEqual(pom_u["confidence"], "medium")

    def test_8_regional_specialty_never_overrides_severe_water_or_soil_constraint(self):
        # Kolhapur has sugarcane specialty, but rainfed MUST still reject sugarcane
        res_kol = self.engine.recommend(
            district="Kolhapur",
            tehsil="Karvir",
            soil_type="black",
            water_source="rainfed",
        )
        cane = self._by_id(res_kol, "sugarcane")
        self.assertTrue(cane["notSuitable"])
        self.assertFalse(cane["isGISpecialty"])
        self.assertLess(cane["suitability_score"], 50.0)

        # Latur has mosambi specialty, but severe salinity + sodic soil MUST reject mosambi
        res_latur_saline = self.engine.recommend(
            district="Latur",
            tehsil="Ahmadpur",
            soil_type="black",
            water_source="drip",
            mode="soil_lab",
            soil_lab_data={"ph": 9.1, "ec": 4.2},
        )
        mosambi = self._by_id(res_latur_saline, "mosambi")
        self.assertTrue(mosambi["notSuitable"])
        self.assertLess(mosambi["suitability_score"], 50.0)

    def test_9_http_api_endpoints_end_to_end(self):
        server = RecommendationHTTPServer(("127.0.0.1", 0), RecommendationHandler, db_path=self.db_path)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health") as resp:
                self.assertEqual(resp.status, 200)
                health = json.loads(resp.read().decode("utf-8"))
                self.assertEqual(health["status"], "ok")
                self.assertEqual(health["counts"]["crops"], 55)

            req = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/recommendations",
                data=json.dumps({
                    "district": "Latur",
                    "tehsil": "Ausa",
                    "soil_type": "black",
                    "water_source": "limited",
                    "mode": "standard",
                }).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req) as resp:
                self.assertEqual(resp.status, 200)
                data = json.loads(resp.read().decode("utf-8"))
                self.assertEqual(data["count"], 55)
                self.assertIn("confidence", data["recommendations"][0])
                self.assertIn("data_coverage_percent", data["recommendations"][0])

            # Test saving soil gap report
            gap_req = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/soil-gap",
                data=json.dumps({
                    "district": "Latur",
                    "tehsil": "Ausa",
                    "save": True,
                    "soil_lab_data": {"ph": 7.5, "ec": 0.5},
                }).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(gap_req) as resp:
                self.assertEqual(resp.status, 200)
                gap_data = json.loads(resp.read().decode("utf-8"))
                self.assertIsNotNone(gap_data["saved_report_id"])
                self.assertFalse(gap_data["soil_health_gap"]["params"]["nitrogen"]["measured"])
        finally:
            server.shutdown()
            server.server_close()

    def test_10_valid_district_and_tehsil_with_whitespace_and_case_normalization(self):
        res = self.engine.recommend(
            district="  latur  ",
            tehsil="  aUsA ",
            soil_type="black",
            water_source="limited",
            mode="standard",
        )
        self.assertEqual(res["district"], "Latur")
        self.assertEqual(res["tehsil"], "Ausa")
        self.assertGreater(res["confirmed_count"], 0)
        self.assertEqual(res["insufficient_data_count"], 0)
        self.assertTrue(res["climate_data_source"])
        self.assertTrue(res["climate_data_limitations"])
        soy = self._by_id(res, "soybean")
        self.assertEqual(soy["recommendation_status"], "suitable")
        self.assertEqual(soy["confirmation_status"], "confirmed")
        self.assertTrue(soy["is_confirmed_recommendation"])
        self.assertIsNone(soy["provisional_score"])

    def test_11_invalid_tehsil_and_no_accidental_first_tehsil_fallback(self):
        conn = get_connection(self.db_path)
        try:
            self.assertIsNone(self.engine._fetch_region(conn, "Latur", "NonExistentTehsil"))
        finally:
            conn.close()

        with self.assertRaises(LocationValidationError) as ctx:
            self.engine.recommend(district="Latur", tehsil="NonExistentTehsil")
        self.assertIn("NonExistentTehsil", str(ctx.exception))
        self.assertIn("Latur", str(ctx.exception))

    def test_12_invalid_district_raises_location_validation_error(self):
        with self.assertRaises(LocationValidationError) as ctx:
            self.engine.recommend(district="Atlantis", tehsil="Ausa")
        self.assertIn("Atlantis", str(ctx.exception))

        with self.assertRaises(LocationValidationError):
            self.engine.recommend(district="   ", tehsil="Ausa")

    def test_13_missing_rainfall_marks_insufficient_data_and_separates_provisional(self):
        masked_climate = copy.deepcopy(DIVISION_MONTHLY_CLIMATE)
        for m in masked_climate["Marathwada"]:
            masked_climate["Marathwada"][m]["rain_mm"] = None

        with patch.dict(DIVISION_MONTHLY_CLIMATE, masked_climate, clear=True):
            res = self.engine.recommend(
                district="Latur",
                tehsil="Ausa",
                soil_type="black",
                water_source="limited",
                mode="standard",
            )

        self.assertEqual(res["confirmed_count"], 0)
        self.assertEqual(res["confirmed_recommendations"], [])
        self.assertEqual(res["insufficient_data_count"], res["count"])
        self.assertEqual(len(res["provisional_recommendations"]), res["count"])

        soy = self._by_id(res, "soybean")
        self.assertIsNone(soy["factors"]["rainfall"])
        self.assertIn("rainfall", soy["missing_data"])
        self.assertEqual(soy["recommendation_status"], "insufficient_data")
        self.assertFalse(soy["is_confirmed_recommendation"])
        self.assertIsNone(soy["suitability_score"])
        self.assertIsNone(soy["score"])
        self.assertIsNotNone(soy["provisional_score"])
        self.assertNotEqual(soy["confidence"], "high")

    def test_14_missing_temperature_marks_insufficient_data_and_blocks_high_confidence(self):
        masked_climate = copy.deepcopy(DIVISION_MONTHLY_CLIMATE)
        for m in masked_climate["Marathwada"]:
            masked_climate["Marathwada"][m]["temp_min"] = None
            masked_climate["Marathwada"][m]["temp_max"] = None

        with patch.dict(DIVISION_MONTHLY_CLIMATE, masked_climate, clear=True):
            res = self.engine.recommend(
                district="Latur",
                tehsil="Ausa",
                soil_type="black",
                water_source="limited",
                mode="soil_lab",
                soil_lab_data={
                    "ph": 6.8,
                    "ec": 0.4,
                    "organic_carbon": 0.8,
                    "nitrogen": 300,
                    "phosphorus": 28,
                    "potassium": 290,
                },
            )

        soy = self._by_id(res, "soybean")
        self.assertIsNone(soy["factors"]["temperature"])
        self.assertIn("temperature", soy["missing_data"])
        self.assertEqual(soy["recommendation_status"], "insufficient_data")
        self.assertFalse(soy["is_confirmed_recommendation"])
        self.assertIsNone(soy["suitability_score"])
        self.assertIsNotNone(soy["provisional_score"])
        self.assertNotEqual(soy["confidence"], "high")

        # Direct confidence check: missing data never treated as 100% / high confidence
        conf = compute_confidence(
            {
                "rainfall": 95.0,
                "temperature": None,
                "soil": 95.0,
                "water": 95.0,
                "growing_water": 95.0,
                "history": 90.0,
                "market": 90.0,
            },
            {"rainfall": 1.0, "temperature": 0.0, "soil": 1.0, "water": 1.0, "growing_water": 1.0, "history": 1.0, "market": 1.0},
            ["temperature"],
        )
        self.assertEqual(conf["data_coverage_percent"], 80.0)
        self.assertNotEqual(conf["confidence"], "high")

    def test_15_unknown_regional_data_sets_low_confidence_and_no_fabricated_values(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = os.path.join(tmp, "unknown_region.db")
            seed_database(db_path)
            conn = get_connection(db_path)
            try:
                conn.execute(
                    """
                    INSERT INTO regions (division, district, tehsil, latitude, longitude)
                    VALUES ('UnknownDivision', 'TestUnknownDist', 'TestUnknownTehsil', 19.0, 76.0)
                    """
                )
                conn.commit()
            finally:
                conn.close()

            eng = HybridRecommendationEngine(db_path=db_path)
            res = eng.recommend(
                district="TestUnknownDist",
                tehsil="TestUnknownTehsil",
                soil_type="black",
                water_source="limited",
                mode="standard",
            )
            self.assertFalse(res["regional_soil_available"])
            self.assertIsNone(res["climate_data_source"])
            self.assertEqual(res["confirmed_count"], 0)
            self.assertEqual(res["insufficient_data_count"], res["count"])

            pom = self._by_id(res, "pomegranate")
            self.assertIsNone(pom["factors"]["rainfall"])
            self.assertIsNone(pom["factors"]["temperature"])
            self.assertIsNone(pom["factors"]["market"])
            self.assertIsNone(pom["factors"]["history"])
            self.assertEqual(pom["recommendation_status"], "insufficient_data")
            self.assertFalse(pom["is_confirmed_recommendation"])
            self.assertIsNone(pom["suitability_score"])
            self.assertEqual(pom["confidence"], "low")
            self.assertLess(pom["data_coverage_percent"], 55.0)

    def test_16_http_api_returns_400_for_invalid_locations_without_stack_trace(self):
        server = RecommendationHTTPServer(("127.0.0.1", 0), RecommendationHandler, db_path=self.db_path)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            cases = [
                {"district": "Latur", "tehsil": "FakeTehsil"},
                {"district": "FakeDistrict", "tehsil": "Ausa"},
                {"district": "   ", "tehsil": "Ausa"},
                {"district": "Latur"},
            ]
            for payload in cases:
                req = urllib.request.Request(
                    f"http://127.0.0.1:{port}/api/recommendations",
                    data=json.dumps(payload).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with self.assertRaises(urllib.error.HTTPError) as ctx:
                    urllib.request.urlopen(req)
                self.assertEqual(ctx.exception.code, 400)
                body_text = ctx.exception.read().decode("utf-8")
                self.assertNotIn("Traceback", body_text)
                err_json = json.loads(body_text)
                self.assertIn("error", err_json)
                self.assertIn("code", err_json)
        finally:
            server.shutdown()
            server.server_close()

    def test_17_complete_npk_scoring_and_full_coverage(self):
        complete_lab = {
            "ph": 6.8,
            "ec": 0.4,
            "organic_carbon": 0.8,
            "nitrogen": 210,  # Low N: N-fixer soybean likes it (95), high-N maize penalized (65)
            "phosphorus": 60,
            "potassium": 320,
        }
        res = self.engine.recommend(
            district="Latur",
            tehsil="Ausa",
            soil_type="black",
            water_source="canal",
            mode="soil_lab",
            soil_lab_data=complete_lab,
        )
        soy = self._by_id(res, "soybean")
        maize = self._by_id(res, "maize")
        self.assertEqual(soy["soilLabMatch"]["soilCoveragePercent"], 100.0)
        self.assertEqual(soy["soilLabMatch"]["missingSoilParams"], [])
        self.assertIsNotNone(soy["soilLabMatch"]["nitrogenScore"])
        self.assertIsNotNone(soy["soilLabMatch"]["phosphorusScore"])
        self.assertIsNotNone(soy["soilLabMatch"]["potassiumScore"])
        self.assertGreater(soy["soilLabMatch"]["nitrogenScore"], maize["soilLabMatch"]["nitrogenScore"])

    def test_18_nitrogen_only_uses_partial_npk_weight_not_full_25_percent(self):
        # Only nitrogen (weight 0.10) supplied -> soilCoveragePercent must be 10.0%, NOT 25.0% or 100.0%
        res_n_only = self.engine.recommend(
            district="Latur",
            tehsil="Ausa",
            soil_type="black",
            water_source="limited",
            mode="soil_lab",
            soil_lab_data={"nitrogen": 220},
        )
        soy_n = self._by_id(res_n_only, "soybean")
        slm = soy_n["soilLabMatch"]
        self.assertEqual(slm["soilCoveragePercent"], 10.0)
        self.assertIsNotNone(slm["nitrogenScore"])
        self.assertIsNone(slm["phosphorusScore"])
        self.assertIsNone(slm["potassiumScore"])
        self.assertIsNone(slm["phScore"])
        self.assertIsNone(slm["ecScore"])
        self.assertIsNone(slm["ocScore"])
        self.assertEqual(
            set(slm["missingSoilParams"]),
            {"ph", "ec", "phosphorus", "potassium", "organic_carbon"},
        )

        # Also test pH + EC + OC + Nitrogen only -> 0.35 + 0.25 + 0.15 + 0.10 = 85.0% (NOT 100.0%)
        res_no_pk = self.engine.recommend(
            district="Latur",
            tehsil="Ausa",
            soil_type="black",
            water_source="limited",
            mode="soil_lab",
            soil_lab_data={"ph": 6.8, "ec": 0.4, "organic_carbon": 0.8, "nitrogen": 300},
        )
        soy_no_pk = self._by_id(res_no_pk, "soybean")
        self.assertEqual(soy_no_pk["soilLabMatch"]["soilCoveragePercent"], 85.0)
        self.assertEqual(set(soy_no_pk["soilLabMatch"]["missingSoilParams"]), {"phosphorus", "potassium"})
        self.assertLess(soy_no_pk["data_coverage_percent"], 100.0)

    def test_19_phosphorus_only_scoring_and_missing_values_never_invented(self):
        # Only phosphorus (weight 0.08) -> soilCoveragePercent = 8.0%, and suitability stays separate from coverage
        res_p_low = self.engine.recommend(
            district="Latur",
            tehsil="Ausa",
            soil_type="black",
            water_source="limited",
            mode="soil_lab",
            soil_lab_data={"phosphorus": 12},
        )
        res_p_high = self.engine.recommend(
            district="Latur",
            tehsil="Ausa",
            soil_type="black",
            water_source="limited",
            mode="soil_lab",
            soil_lab_data={"phosphorus": 65},
        )
        soy_low = self._by_id(res_p_low, "soybean")
        soy_high = self._by_id(res_p_high, "soybean")
        self.assertEqual(soy_low["soilLabMatch"]["soilCoveragePercent"], 8.0)
        self.assertIsNotNone(soy_low["soilLabMatch"]["phosphorusScore"])
        self.assertIsNone(soy_low["soilLabMatch"]["nitrogenScore"])
        self.assertIsNone(soy_low["soilLabMatch"]["potassiumScore"])
        self.assertGreater(soy_high["soilLabMatch"]["phosphorusScore"], soy_low["soilLabMatch"]["phosphorusScore"])
        self.assertGreater(soy_high["soilLabMatch"]["soilLabScore"], 80)
        self.assertEqual(soy_high["soilLabMatch"]["soilCoveragePercent"], 8.0)

    def test_20_validation_rejects_invalid_units_and_incompatible_unit_mixing(self):
        bad_unit_cases = [
            {"nitrogen": 220, "units": {"nitrogen": "ppm"}},
            {"phosphorus": {"value": 25, "unit": "mg/kg"}},
            {"potassium": 180, "potassium_unit": "%"},
            {"ec": 450, "ec_unit": "uS/cm"},
            {"organic_carbon": 5.2, "oc_unit": "g/kg"},
        ]
        for payload in bad_unit_cases:
            val = validate_soil_lab_inputs(payload)
            self.assertFalse(val["isValid"], f"Expected unit error for {payload}")
            with self.assertRaises(ValueError):
                self.engine.recommend(
                    district="Latur",
                    tehsil="Ausa",
                    mode="soil_lab",
                    soil_lab_data=payload,
                )

        # Compatible canonical units must succeed
        good_units = {
            "ph": {"value": 6.8, "unit": "pH"},
            "ec": {"value": 0.5, "unit": "mS/cm"},  # 1 mS/cm == 1 dS/m
            "organic_carbon": {"value": 0.7, "unit": "%"},
            "nitrogen": {"value": 300, "unit": "kg/ha"},
        }
        self.assertTrue(validate_soil_lab_inputs(good_units)["isValid"])

    def test_21_validation_rejects_nan_infinity_negative_and_booleans(self):
        invalid_numbers = [
            {"ph": float("nan")},
            {"ec": float("inf")},
            {"ec": float("-inf")},
            {"nitrogen": -10},
            {"phosphorus": -1},
            {"potassium": "Infinity"},
            {"organic_carbon": True},
            {"ph": 15.5},
        ]
        for payload in invalid_numbers:
            val = validate_soil_lab_inputs(payload)
            self.assertFalse(val["isValid"], f"Expected validation error for {payload}")

        # HTTP endpoint must return HTTP 400 on invalid unit or invalid numeric value
        server = RecommendationHTTPServer(("127.0.0.1", 0), RecommendationHandler, db_path=self.db_path)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            for bad in ({"nitrogen": 200, "units": {"nitrogen": "ppm"}}, {"nitrogen": -15}):
                req = urllib.request.Request(
                    f"http://127.0.0.1:{port}/api/recommendations",
                    data=json.dumps({
                        "district": "Latur",
                        "tehsil": "Ausa",
                        "mode": "soil_lab",
                        "soil_lab_data": bad,
                    }).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with self.assertRaises(urllib.error.HTTPError) as ctx:
                    urllib.request.urlopen(req)
                self.assertEqual(ctx.exception.code, 400)
        finally:
            server.shutdown()
            server.server_close()

    def test_22_soil_data_provenance_distinguishes_all_five_sources_and_never_mislabeled_soilgrids(self):
        # 1. Modelled SoilGrids must ALWAYS be soilgrids_modelled and NEVER field lab measurement
        sg = classify_soil_provenance(data_source="SoilGrids + Latur SHC", explicit_provenance="measured_lab", is_measured=1)
        self.assertEqual(sg["provenance"], "soilgrids_modelled")
        self.assertFalse(sg["is_field_lab_measurement"])

        # 2. All 5 provenance classes distinguished cleanly
        self.assertEqual(classify_soil_provenance(explicit_provenance="measured_lab")["provenance"], "measured_lab")
        self.assertTrue(classify_soil_provenance(explicit_provenance="measured_lab")["is_field_lab_measurement"])
        self.assertEqual(classify_soil_provenance(explicit_provenance="government_soil_card")["provenance"], "government_soil_card")
        self.assertEqual(classify_soil_provenance(explicit_provenance="regional_estimate")["provenance"], "regional_estimate")
        self.assertEqual(classify_soil_provenance(explicit_provenance="farmer_submitted")["provenance"], "farmer_submitted")

        # Latur/Ausa standard mode uses SoilGrids + Latur SHC -> must report soilgrids_modelled, is_field_lab_measurement=False
        res_std = self.engine.recommend(district="Latur", tehsil="Ausa", mode="standard")
        self.assertEqual(res_std["soil_provenance"], "soilgrids_modelled")
        self.assertFalse(res_std["soil_metadata"]["is_field_lab_measurement"])
        self.assertEqual(res_std["soil_metadata"]["source"], "SoilGrids + Latur SHC")
        self.assertEqual(res_std["soil_metadata"]["measurement_date"], "2025-11-15")
        self.assertEqual(res_std["soil_metadata"]["location"], {"district": "Latur", "tehsil": "Ausa"})

        # Lab mode with explicit measured_lab metadata preserves provenance, source, date, location, verified
        res_lab = self.engine.recommend(
            district="Latur",
            tehsil="Ausa",
            mode="soil_lab",
            soil_lab_data={
                "ph": 6.9,
                "nitrogen": 320,
                "provenance": "measured_lab",
                "data_source": "VNMKV Soil Testing Lab",
                "measurement_date": "2026-01-20",
                "verified": True,
            },
        )
        self.assertEqual(res_lab["soil_provenance"], "measured_lab")
        self.assertTrue(res_lab["soil_metadata"]["is_field_lab_measurement"])
        self.assertTrue(res_lab["soil_metadata"]["verified"])
        self.assertEqual(res_lab["soil_metadata"]["source"], "VNMKV Soil Testing Lab")
        self.assertEqual(res_lab["soil_metadata"]["measurement_date"], "2026-01-20")

    def test_23_soil_gap_and_crop_soil_scoring_consistency_and_standard_mode_without_lab(self):
        # Structured camelCase + {value, unit} input shared across Gap Analysis and Crop Soil Scoring
        shared_input = {
            "ph": 7.1,
            "organicCarbon": {"value": 0.62, "unit": "%"},
            "nitrogen": {"value": 190, "unit": "kg/ha"},
            "provenance": "government_soil_card",
            "data_source": "Maharashtra Govt SHC",
            "measurement_date": "2026-01-10",
        }
        rec = normalize_soil_record(shared_input, location={"district": "Latur", "tehsil": "Ausa"})
        gap = analyze_soil_health_gap(shared_input, location={"district": "Latur", "tehsil": "Ausa"})
        res = self.engine.recommend(
            district="Latur",
            tehsil="Ausa",
            mode="soil_lab",
            soil_lab_data=shared_input,
        )
        self.assertEqual(gap["summaryValues"], rec["values"])
        self.assertEqual(gap["provenance"], res["soil_provenance"])
        self.assertEqual(gap["units"], res["soil_metadata"]["units"])

        # Separate objectives: low N (190 kg/ha) flags nitrogen danger in Soil Health Gap,
        # while N-fixing soybean scores higher on nitrogen than high-N maize
        self.assertEqual(gap["params"]["nitrogen"]["status"], "danger")
        soy = self._by_id(res, "soybean")
        maize = self._by_id(res, "maize")
        self.assertGreater(soy["soilLabMatch"]["nitrogenScore"], maize["soilLabMatch"]["nitrogenScore"])

        # Standard mode without lab data continues working normally
        res_std_no_lab = self.engine.recommend(
            district="Latur",
            tehsil="Ausa",
            mode="soil_lab",
            soil_lab_data=None,
        )
        self.assertEqual(res_std_no_lab["mode"], "standard")
        self.assertGreater(res_std_no_lab["confirmed_count"], 0)

    def test_24_multiple_sowing_months_and_june_vs_july_alternatives(self):
        # Fixed get_growing_window_months covers ALL permitted sowing windows, not only index 0
        union_soy = get_growing_window_months([6, 7], 105)
        self.assertEqual(union_soy, [6, 7, 8, 9, 10])
        self.assertEqual(get_growing_window_months([6, 7], 105, selected_sowing_month=6), [6, 7, 8, 9])
        self.assertEqual(get_growing_window_months([6, 7], 105, selected_sowing_month=7), [7, 8, 9, 10])

        scenarios = get_sowing_window_scenarios([2, 3, 10], 300)
        self.assertEqual([s["sowing_month"] for s in scenarios], [2, 3, 10])
        self.assertEqual(len(scenarios[0]["window_months"]), 10)

        # June vs July sowing alternatives via engine produce distinct growing windows & rainfall sums
        res_june = self.engine.recommend(district="Latur", tehsil="Ausa", sowing_month=6)
        res_july = self.engine.recommend(district="Latur", tehsil="Ausa", sowing_month=7)
        soy_june = self._by_id(res_june, "soybean")["sowing_analysis"]
        soy_july = self._by_id(res_july, "soybean")["sowing_analysis"]

        self.assertEqual(soy_june["window_months"], [6, 7, 8, 9])
        self.assertEqual(soy_july["window_months"], [7, 8, 9, 10])
        # Marathwada Jun-Sep = 135+185+175+165 = 660; Jul-Oct = 185+175+165+68 = 593
        self.assertEqual(soy_june["growing_rain_mm"], 660.0)
        self.assertEqual(soy_july["growing_rain_mm"], 593.0)
        self.assertNotEqual(soy_june["growing_mean_temp"], soy_july["growing_mean_temp"])

        # Without farmer sowing_month, engine evaluates both June & July and selects a valid scenario
        res_auto = self.engine.recommend(district="Latur", tehsil="Ausa")
        soy_auto = self._by_id(res_auto, "soybean")["sowing_analysis"]
        self.assertEqual(len(soy_auto["temperature_scenarios"]), 2)
        self.assertEqual(len(soy_auto["rainfall_scenarios"]), 2)
        self.assertIn(soy_auto["active_sowing_month"], (6, 7))

    def test_25_growing_periods_crossing_december_year_boundary(self):
        # Onion [11, 12], 120 days -> Nov crosses Dec ([11, 12, 1, 2]), Dec crosses Dec ([12, 1, 2, 3])
        self.assertEqual(get_growing_window_months([11, 12], 120, selected_sowing_month=11), [11, 12, 1, 2])
        self.assertEqual(get_growing_window_months([11, 12], 120, selected_sowing_month=12), [12, 1, 2, 3])

        res_nov = self.engine.recommend(district="Nashik", tehsil="Niphad", sowing_month=11, water_source="drip")
        res_dec = self.engine.recommend(district="Nashik", tehsil="Niphad", sowing_month=12, water_source="drip")
        onion_nov = self._by_id(res_nov, "onion")["sowing_analysis"]
        onion_dec = self._by_id(res_dec, "onion")["sowing_analysis"]

        self.assertTrue(onion_nov["crosses_year_boundary"])
        self.assertTrue(onion_dec["crosses_year_boundary"])
        self.assertEqual(onion_nov["window_months"], [11, 12, 1, 2])
        self.assertEqual(onion_dec["window_months"], [12, 1, 2, 3])
        # Nashik Nov-Feb rain = 15+5+4+3 = 27.0; Dec-Mar rain = 5+4+3+4 = 16.0
        self.assertEqual(onion_nov["growing_rain_mm"], 27.0)
        self.assertEqual(onion_dec["growing_rain_mm"], 16.0)
        self.assertLess(onion_nov["growing_mean_temp"], onion_dec["growing_mean_temp"])

    def test_26_temperature_stress_penalties_only_where_agronomically_justified(self):
        # Wheat in Marathwada (Nov sowing -> [11, 12, 1, 2]): window mean ~22.3C is ideal (14-25C),
        # Feb max is 32.5C (< abs_max 32 + 1.0 = 33.0C) -> must NOT trigger arbitrary heat penalty.
        region = {"division": "Marathwada", "district": "Latur", "tehsil": "Ausa"}
        wheat_crop = {
            "crop_id": "wheat",
            "sowing_months": [11],
            "duration_days": 120,
            "ideal_temp_min": 14.0,
            "ideal_temp_max": 25.0,
            "abs_temp_min": 8.0,
            "abs_temp_max": 32.0,
        }
        t_res = score_temperature(wheat_crop, region, sowing_month=11)
        self.assertEqual(t_res["sowing_scenarios"][0]["stress_penalty"], 0.0)
        self.assertGreaterEqual(t_res["score"], 95.0)

        # Strawberry in Marathwada sown in Feb [2,3,4,5,6] hits May 40.5C >> abs_max 29C -> MUST penalize heat stress!
        straw_crop = {
            "crop_id": "strawberry",
            "sowing_months": [10, 11],
            "duration_days": 150,
            "ideal_temp_min": 13.0,
            "ideal_temp_max": 24.0,
            "abs_temp_min": 7.0,
            "abs_temp_max": 29.0,
        }
        t_heat = score_temperature(straw_crop, region, sowing_month=2)
        self.assertGreater(t_heat["sowing_scenarios"][0]["stress_penalty"], 15.0)
        self.assertLess(t_heat["score"], 60.0)

    def test_27_no_double_counting_between_rainfall_and_water_scoring(self):
        region = {"division": "Marathwada", "district": "Latur", "tehsil": "Ausa"}
        sugarcane_crop = {
            "crop_id": "sugarcane",
            "season": "annual",
            "water_need": "high",
            "sowing_months": [6],
            "duration_days": 365,
            "ideal_rain_min": 1000.0,
            "ideal_rain_max": 1800.0,
            "abs_rain_min": 650.0,
            "abs_rain_max": 3000.0,
        }
        # Pure meteorological rainfall score must be IDENTICAL regardless of water_source
        r_rainfed = score_rainfall(sugarcane_crop, region, water_source="rainfed")
        r_limited = score_rainfall(sugarcane_crop, region, water_source="limited")
        r_canal = score_rainfall(sugarcane_crop, region, water_source="canal")
        r_drip = score_rainfall(sugarcane_crop, region, water_source="drip")
        self.assertEqual(r_rainfed["score"], r_canal["score"])
        self.assertEqual(r_limited["score"], r_drip["score"])
        self.assertEqual(r_rainfed["growing_rain_mm"], r_rainfed["annual_rain_mm"])

        # No arbitrary irrigation category bonuses for low water-need crops
        jowar_crop = {
            "crop_id": "jowar",
            "season": "rabi",
            "water_need": "low",
            "duration_days": 120,
            "ideal_rain_min": 150.0,
            "abs_rain_min": 60.0,
            "abs_rain_max": 800.0,
        }
        w_scores = [
            score_water_and_growing(jowar_crop, src, "rabi", growing_rain_mm=180.0)["water_score"]
            for src in ("rainfed", "limited", "canal", "drip")
        ]
        self.assertEqual(len(set(w_scores)), 1)

        # Missing rainfall leaves growing_water_score as None instead of fabricating balance
        w_no_rain = score_water_and_growing(sugarcane_crop, "canal", "annual", growing_rain_mm=None)
        self.assertIsNone(w_no_rain["growing_water_score"])
        self.assertEqual(w_no_rain["growing_water_coverage_fraction"], 0.0)

    def test_28_rainfed_vs_irrigated_and_irrigation_reliability(self):
        # Rainfed rejects high-water sugarcane, accepts drought-tolerant jowar
        res_rf = self.engine.recommend(district="Latur", tehsil="Ausa", water_source="rainfed")
        cane_rf = self._by_id(res_rf, "sugarcane")
        jowar_rf = self._by_id(res_rf, "jowar")
        self.assertTrue(cane_rf["waterConflict"])
        self.assertLess(cane_rf["factors"]["growing_water"], 40.0)
        self.assertGreater(jowar_rf["factors"]["growing_water"], 80.0)

        # Canal irrigation with high vs low reliability differentiates water & growing_water scores
        res_canal_high = self.engine.recommend(
            district="Latur", tehsil="Ausa", water_source="canal", irrigation_reliability="high"
        )
        res_canal_low = self.engine.recommend(
            district="Latur", tehsil="Ausa", water_source="canal", irrigation_reliability="low"
        )
        cane_high = self._by_id(res_canal_high, "sugarcane")
        cane_low = self._by_id(res_canal_low, "sugarcane")
        self.assertGreater(cane_high["factors"]["water"], cane_low["factors"]["water"])
        self.assertGreater(cane_high["suitability_score"], cane_low["suitability_score"])

        # Invalid sowing_month or irrigation_reliability raises ValueError and HTTP 400
        with self.assertRaises(ValueError):
            normalize_irrigation_reliability("unreliable_bogus")
        with self.assertRaises(ValueError):
            self.engine.recommend(district="Latur", tehsil="Ausa", sowing_month=13)

    def test_29_partial_missing_rainfall_and_missing_temperature_in_growing_window(self):
        # Mask ONLY August rainfall -> Kharif crops covering August are incomplete,
        # while Rabi crops (Nov-Feb) remain completely unaffected!
        masked = copy.deepcopy(DIVISION_MONTHLY_CLIMATE)
        masked["Marathwada"][8]["rain_mm"] = None

        with patch.dict(DIVISION_MONTHLY_CLIMATE, masked, clear=True):
            res = self.engine.recommend(district="Latur", tehsil="Ausa", water_source="limited")

        soy = self._by_id(res, "soybean")
        wheat = self._by_id(res, "wheat")
        self.assertIsNone(soy["factors"]["rainfall"])
        self.assertIsNone(soy["factors"]["growing_water"])
        self.assertEqual(soy["recommendation_status"], "insufficient_data")
        self.assertIsNotNone(wheat["factors"]["rainfall"])
        self.assertEqual(wheat["recommendation_status"], "suitable")
        self.assertEqual(wheat["confirmation_status"], "confirmed")

        # Mask ONLY January temp_min -> Rabi crops crossing Dec->Jan are marked insufficient_data!
        masked_temp = copy.deepcopy(DIVISION_MONTHLY_CLIMATE)
        masked_temp["Marathwada"][1]["temp_min"] = None
        with patch.dict(DIVISION_MONTHLY_CLIMATE, masked_temp, clear=True):
            res_t = self.engine.recommend(district="Latur", tehsil="Ausa", water_source="limited")
        wheat_t = self._by_id(res_t, "wheat")
        self.assertIsNone(wheat_t["factors"]["temperature"])
        self.assertEqual(wheat_t["recommendation_status"], "insufficient_data")
        self.assertNotEqual(wheat_t["confidence"], "high")

    def test_30_climate_data_reliability_division_vs_observed_and_unknown_region(self):
        # Division baseline must identify geographic_resolution == 'division', is_observed_weather == False,
        # and NEVER claim 'high' station-level confidence even with complete Soil Lab inputs
        res_div = self.engine.recommend(
            district="Latur",
            tehsil="Ausa",
            mode="soil_lab",
            soil_lab_data={
                "ph": 7.0, "ec": 0.4, "organic_carbon": 0.7,
                "nitrogen": 320, "phosphorus": 35, "potassium": 310,
            },
        )
        self.assertEqual(res_div["climate_metadata"]["climate_type"], "historical_baseline")
        self.assertEqual(res_div["climate_metadata"]["geographic_resolution"], "division")
        self.assertFalse(res_div["climate_metadata"]["is_observed_weather"])
        soy_div = self._by_id(res_div, "soybean")
        self.assertEqual(soy_div["confidence"], "medium")

        # Optional observed tehsil weather observations allow high confidence when complete
        obs_weather = {
            "climate_type": "observed_weather",
            "geographic_resolution": "tehsil",
            "is_observed_weather": True,
            "data_source": "Ausa AWS Telemetry",
            "monthly": copy.deepcopy(DIVISION_MONTHLY_CLIMATE["Marathwada"]),
        }
        res_obs = self.engine.recommend(
            district="Latur",
            tehsil="Ausa",
            mode="soil_lab",
            soil_lab_data={
                "ph": 7.0, "ec": 0.4, "organic_carbon": 0.7,
                "nitrogen": 320, "phosphorus": 35, "potassium": 310,
            },
            weather_data=obs_weather,
        )
        self.assertEqual(res_obs["climate_metadata"]["climate_type"], "observed_weather")
        self.assertEqual(res_obs["climate_metadata"]["geographic_resolution"], "tehsil")
        self.assertTrue(res_obs["climate_metadata"]["is_observed_weather"])
        soy_obs = self._by_id(res_obs, "soybean")
        self.assertEqual(soy_obs["confidence"], "high")

    def test_31_all_36_districts_and_55_crops_market_resolution(self):
        from latur_crop_project.recommendation_engine.mandi_api import MandiPriceService

        overview = MandiPriceService(db_path=self.db_path).get_maharashtra_market_overview()
        self.assertEqual(overview["totalDistricts"], 36)
        self.assertEqual(overview["districtsWithData"], 36)

        # Across major districts spanning all divisions, zero crops should report unavailable market or missing 'market'
        sample_regions = [
            ("Solapur", "Sangola"),
            ("Ratnagiri", "Ratnagiri"),
            ("Pune", "Haveli"),
            ("Nashik", "Niphad"),
            ("Latur", "Ausa"),
            ("Nagpur", "Kamptee"),
        ]
        for dist, teh in sample_regions:
            res = self.engine.recommend(district=dist, tehsil=teh, water_source="drip", mode="standard")
            self.assertEqual(res["count"], 55)
            for item in res["recommendations"]:
                self.assertIsNotNone(item["factors"]["market"], f"{dist}/{item['crop_id']} missing market factor")
                self.assertNotIn("market", item["missing_data"], f"{dist}/{item['crop_id']} flagged missing market")
                self.assertNotEqual(item["marketInfo"]["status"], "unavailable", f"{dist}/{item['crop_id']} market unavailable")

        # Pune has no direct onion APMC row in seeded price_data, so it resolves from Pune-division APMC hub cleanly
        res_pune = self.engine.recommend(district="Pune", tehsil="Haveli", water_source="drip", mode="standard")
        onion_pune = self._by_id(res_pune, "onion")
        self.assertEqual(onion_pune["marketInfo"]["status"], "division_apmc_fallback")
        self.assertEqual(onion_pune["marketInfo"]["activePriceSource"], "division_apmc")
        self.assertTrue(onion_pune["marketInfo"]["isRegionalFallback"])
        self.assertIn(onion_pune["marketInfo"]["fallbackSourceDistrict"], ("Satara", "Solapur"))
        self.assertNotEqual(onion_pune["marketInfo"]["provenanceType"], "live_api")

    def test_32_all_362_tehsils_have_soil_data_and_honest_provenance(self):
        conn = get_connection(self.db_path)
        try:
            regions_cnt = conn.execute("SELECT COUNT(*) FROM regions").fetchone()[0]
            soil_regions_cnt = conn.execute("SELECT COUNT(DISTINCT region_id) FROM soil_data").fetchone()[0]
            soil_districts_cnt = conn.execute(
                "SELECT COUNT(DISTINCT r.district) FROM soil_data s JOIN regions r ON r.region_id = s.region_id"
            ).fetchone()[0]
            self.assertEqual(regions_cnt, 362)
            self.assertEqual(soil_regions_cnt, 362)
            self.assertEqual(soil_districts_cnt, 36)

            # Verify no unmeasured baseline fabricated EC or is_measured=1
            fabricated_ec = conn.execute("SELECT COUNT(*) FROM soil_data WHERE ec IS NOT NULL AND is_measured = 0").fetchone()[0]
            self.assertEqual(fabricated_ec, 0)

            # Verify realistic regional variation (Konkan laterite acidic vs Marathwada Vertisol alkaline)
            ratnagiri_ph = conn.execute(
                "SELECT s.ph FROM soil_data s JOIN regions r ON r.region_id = s.region_id WHERE r.district='Ratnagiri' AND r.tehsil='Ratnagiri'"
            ).fetchone()["ph"]
            gondia_ph = conn.execute(
                "SELECT s.ph FROM soil_data s JOIN regions r ON r.region_id = s.region_id WHERE r.district='Gondia' AND r.tehsil='Gondia'"
            ).fetchone()["ph"]
            latur_ph = conn.execute(
                "SELECT s.ph FROM soil_data s JOIN regions r ON r.region_id = s.region_id WHERE r.district='Latur' AND r.tehsil='Ausa'"
            ).fetchone()["ph"]
            self.assertLess(ratnagiri_ph, 6.2)
            self.assertLess(gondia_ph, 7.0)
            self.assertGreater(latur_ph, 7.2)
        finally:
            conn.close()

        # Verify standard-mode scoring works across all divisions even with soil_type=None (using regional soil chemistry)
        for dist, teh in [
            ("Ratnagiri", "Ratnagiri"),
            ("Solapur", "Sangola"),
            ("Pune", "Baramati"),
            ("Nashik", "Niphad"),
            ("Gondia", "Gondia"),
            ("Latur", "Ausa"),
        ]:
            res = self.engine.recommend(district=dist, tehsil=teh, soil_type=None, water_source="drip", mode="standard")
            self.assertTrue(res["regional_soil_available"], f"{dist}/{teh} missing regional soil")
            self.assertEqual(res["soil_provenance"], "soilgrids_modelled")
            self.assertFalse(res["soil_metadata"]["is_field_lab_measurement"])
            self.assertGreater(res["confirmed_count"], 5, f"{dist}/{teh} should produce confirmed recommendations")
            self.assertEqual(res["insufficient_data_count"], 0, f"{dist}/{teh} should not hit insufficient_data")


if __name__ == "__main__":
    unittest.main()
