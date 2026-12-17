"""Comprehensive tests for Agent 5: Hybrid Scoring, Critical Constraints, Confidence & Output Statuses."""

import copy
import os
import tempfile
import unittest
from datetime import date, timedelta
from unittest.mock import patch

from latur_crop_project.config import DIVISION_MONTHLY_CLIMATE
from latur_crop_project.db import get_connection
from latur_crop_project.init_db import seed_database
from latur_crop_project.recommendation_engine.hybrid_engine import HybridRecommendationEngine
from latur_crop_project.recommendation_engine.water_scoring import score_water_and_growing


class Agent5HybridConfidenceTestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp_dir = tempfile.TemporaryDirectory()
        cls.db_path = os.path.join(cls.tmp_dir.name, "test_agent5.db")
        seed_database(cls.db_path)
        cls.engine = HybridRecommendationEngine(db_path=cls.db_path)

    @classmethod
    def tearDownClass(cls):
        cls.tmp_dir.cleanup()

    def _by_id(self, res, crop_id):
        for r in res["recommendations"]:
            if r["crop_id"] == crop_id:
                return r
        self.fail(f"Crop {crop_id} not found")

    def test_1_missing_critical_soil_and_climate_marked_insufficient_data(self):
        # Region with NO regional soil_data row and soil_type=None -> soil is None -> insufficient_data
        with tempfile.TemporaryDirectory() as tmp:
            db_no_soil = os.path.join(tmp, "no_soil.db")
            seed_database(db_no_soil)
            conn = get_connection(db_no_soil)
            conn.execute(
                "DELETE FROM soil_data WHERE region_id IN (SELECT region_id FROM regions WHERE district='Solapur' AND tehsil='Sangola')"
            )
            conn.commit()
            conn.close()

            eng_no_soil = HybridRecommendationEngine(db_path=db_no_soil)
            res = eng_no_soil.recommend(
                district="Solapur",
                tehsil="Sangola",
                soil_type=None,
                water_source="drip",
                mode="standard",
            )
        self.assertEqual(res["confirmed_count"], 0)
        self.assertEqual(res["insufficient_data_count"], res["count"])
        pom = self._by_id(res, "pomegranate")
        self.assertIsNone(pom["factors"]["soil"])
        self.assertEqual(pom["recommendation_status"], "insufficient_data")
        self.assertEqual(pom["agronomic_status"], "insufficient_data")
        self.assertIsNone(pom["agronomic_score"])
        self.assertIsNone(pom["score"])
        self.assertIsNotNone(pom["provisional_score"])
        self.assertTrue(pom["is_partial_agronomic_data"])
        self.assertEqual(pom["confidence"], "low")
        self.assertLess(pom["agronomic_coverage_percent"], 60.0)

    def test_2_high_market_score_never_compensates_poor_soil_suitability(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = os.path.join(tmp, "high_mkt_bad_soil.db")
            seed_database(db_path)
            conn = get_connection(db_path)
            # Inject ultra-high fresh live APMC price for soybean in Latur
            conn.execute("DELETE FROM price_data WHERE district = 'Latur' AND crop_id = 'soybean'")
            conn.execute("DELETE FROM mandi_price_history WHERE district = 'Latur' AND crop_id = 'soybean'")
            conn.execute(
                """
                INSERT INTO price_data
                (state, district, crop_id, market_name, observation_date, latest_date,
                 min_price, max_price, modal_price, arrival_quantity, data_source, provenance_type)
                VALUES ('Maharashtra', 'Latur', 'soybean', 'Latur APMC', '2026-11-30', '30/11/2026',
                        11000, 13000, 12500, 500, 'AGMARKNET Live', 'live_api')
                """
            )
            conn.commit()
            conn.close()

            eng = HybridRecommendationEngine(db_path=db_path)
            # Severe alkaline + high salinity lab result breaches soybean ph_abs (8.2) & ec_max (1.8)
            res = eng.recommend(
                district="Latur",
                tehsil="Ausa",
                soil_type="black",
                water_source="canal",
                mode="soil_lab",
                soil_lab_data={
                    "ph": 8.9,
                    "ec": 3.8,
                    "organic_carbon": 0.65,
                    "nitrogen": 320,
                    "phosphorus": 38,
                    "potassium": 310,
                    "provenance": "measured_lab",
                    "measurement_date": "2026-11-15",
                },
            )
            soy = self._by_id(res, "soybean")
            # Economic potential is high, yet agronomic suitability is strictly unsuitable!
            self.assertGreaterEqual(soy["economic_score"], 85.0)
            self.assertEqual(soy["economic_potential"]["tier"], "high")
            self.assertTrue(soy["soilConflict"])
            self.assertTrue(soy["notSuitable"])
            self.assertEqual(soy["recommendation_status"], "unsuitable")
            self.assertEqual(soy["agronomic_status"], "unsuitable")
            self.assertLess(soy["agronomic_score"], 50.0)
            self.assertFalse(soy["is_confirmed_recommendation"])
            constraint_codes = {c["code"] for c in soy["critical_constraints"]}
            self.assertIn("soil_tolerance_conflict", constraint_codes)

    def test_3_critical_temperature_and_rainfall_conflicts_distinct_from_insufficient_data(self):
        # Cotton in Ratnagiri (Konkan ~2870mm > abs_rain_max 1300mm) -> rainfall conflict -> unsuitable
        res_konkan = self.engine.recommend(
            district="Ratnagiri",
            tehsil="Ratnagiri",
            soil_type="red",
            water_source="rainfed",
        )
        cotton = self._by_id(res_konkan, "cotton")
        self.assertTrue(cotton["rainConflict"])
        self.assertEqual(cotton["recommendation_status"], "unsuitable")
        self.assertTrue(cotton["notSuitable"])
        self.assertLess(cotton["agronomic_score"], 55.0)

        # Strawberry sown in Feb in Latur hits May 40.5C >> abs_temp_max 29C -> temperature conflict -> unsuitable
        res_hot = self.engine.recommend(
            district="Latur",
            tehsil="Ausa",
            soil_type="mixed",
            water_source="drip",
            sowing_month=2,
        )
        straw = self._by_id(res_hot, "strawberry")
        self.assertTrue(straw["tempConflict"])
        self.assertEqual(straw["recommendation_status"], "unsuitable")
        codes = {c["code"] for c in straw["critical_constraints"]}
        self.assertIn("temperature_tolerance_conflict", codes)

    def test_4_four_recommendation_statuses_and_separate_evaluations(self):
        res = self.engine.recommend(
            district="Latur",
            tehsil="Ausa",
            soil_type="black",
            water_source="rainfed",
            season="all",
        )
        self.assertGreater(res["suitable_count"], 0)
        self.assertGreater(res["unsuitable_count"], 0)
        self.assertEqual(res["insufficient_data_count"], 0)
        self.assertEqual(
            res["suitable_count"] + res["moderately_suitable_count"],
            res["confirmed_count"],
        )

        # Verify every crop maintains separate agronomic, economic, coverage, confidence, and status
        for item in res["recommendations"]:
            self.assertIn(
                item["recommendation_status"],
                ("suitable", "moderately_suitable", "unsuitable", "insufficient_data"),
            )
            self.assertIn("agronomic_score", item)
            self.assertIn("economic_score", item)
            self.assertIn("data_coverage_percent", item)
            self.assertIn("agronomic_coverage_percent", item)
            self.assertIn("confidence", item)
            self.assertIn("confidence_score", item)
            self.assertFalse(item["is_probability"])
            self.assertEqual(item["score_interpretation"], "heuristic_suitability_index")

        # Check moderately_suitable tier exists when score is 60..75 without critical conflicts
        mod_crops = [r for r in res["recommendations"] if r["recommendation_status"] == "moderately_suitable"]
        if mod_crops:
            m = mod_crops[0]
            self.assertGreaterEqual(m["score"], 60)
            self.assertLess(m["score"], 76)
            self.assertFalse(m["notSuitable"])
            self.assertTrue(m["is_confirmed_recommendation"])
            self.assertEqual(m["badgeKey"], "badgeConsider")

    def test_5_confidence_distinguishes_measured_lab_vs_modelled_soil_and_stale_data(self):
        obs_weather = {
            "climate_type": "observed_weather",
            "geographic_resolution": "tehsil",
            "is_observed_weather": True,
            "data_source": "Ausa AWS Station",
            "monthly": copy.deepcopy(DIVISION_MONTHLY_CLIMATE["Marathwada"]),
        }

        # 1. Modelled SoilGrids (even with observed weather) must NOT reach 'high' confidence or 100% coverage
        res_modelled = self.engine.recommend(
            district="Latur",
            tehsil="Ausa",
            soil_type="black",
            water_source="canal",
            irrigation_reliability="high",
            mode="standard",
            weather_data=obs_weather,
        )
        soy_mod = self._by_id(res_modelled, "soybean")
        self.assertEqual(soy_mod["soil_provenance"], "soilgrids_modelled")
        self.assertEqual(soy_mod["confidence"], "medium")
        self.assertLess(soy_mod["data_coverage_percent"], 90.0)
        self.assertEqual(soy_mod["confidence_details"]["source_reliability"]["soil"], "soilgrids_modelled")

        # 2. Complete fresh measured_lab + observed tehsil weather -> 'high' confidence
        res_lab = self.engine.recommend(
            district="Latur",
            tehsil="Ausa",
            soil_type="black",
            water_source="canal",
            irrigation_reliability="high",
            mode="soil_lab",
            soil_lab_data={
                "ph": 6.8,
                "ec": 0.4,
                "organic_carbon": 0.75,
                "nitrogen": 310,
                "phosphorus": 36,
                "potassium": 320,
                "provenance": "measured_lab",
                "data_source": "VNMKV Soil Lab",
                "measurement_date": "2026-10-15",
            },
            weather_data=obs_weather,
        )
        soy_lab = self._by_id(res_lab, "soybean")
        self.assertEqual(soy_lab["confidence"], "high")
        self.assertGreater(soy_lab["data_coverage_percent"], soy_mod["data_coverage_percent"])
        self.assertEqual(soy_lab["confidence_details"]["geographic_relevance"]["overall"], "tehsil_farm")

        # 3. Stale soil lab report (> 3 years old) blocks 'high' confidence & reduces coverage
        res_stale_soil = self.engine.recommend(
            district="Latur",
            tehsil="Ausa",
            soil_type="black",
            water_source="canal",
            irrigation_reliability="high",
            mode="soil_lab",
            soil_lab_data={
                "ph": 6.8,
                "ec": 0.4,
                "organic_carbon": 0.75,
                "nitrogen": 310,
                "phosphorus": 36,
                "potassium": 320,
                "provenance": "measured_lab",
                "data_source": "VNMKV Soil Lab",
                "measurement_date": "2021-01-10",
            },
            weather_data=obs_weather,
        )
        soy_stale = self._by_id(res_stale_soil, "soybean")
        self.assertNotEqual(soy_stale["confidence"], "high")
        self.assertTrue(soy_stale["confidence_details"]["freshness"]["soil_is_stale"])
        self.assertLess(soy_stale["data_coverage_percent"], soy_lab["data_coverage_percent"])

        # 4. Stale APMC market snapshot (> 30d old) reduces coverage vs fresh live API
        with tempfile.TemporaryDirectory() as tmp:
            db_fresh = os.path.join(tmp, "fresh_mkt.db")
            seed_database(db_fresh)
            fresh_obs = date.today() - timedelta(days=2)
            fresh_obs_iso = fresh_obs.strftime("%Y-%m-%d")
            fresh_obs_dmy = fresh_obs.strftime("%d/%m/%Y")
            conn = get_connection(db_fresh)
            conn.execute("DELETE FROM price_data WHERE district = 'Latur' AND crop_id = 'soybean'")
            conn.execute("DELETE FROM mandi_price_history WHERE district = 'Latur' AND crop_id = 'soybean'")
            conn.execute(
                """
                INSERT INTO price_data
                (state, district, crop_id, market_name, observation_date, latest_date,
                 min_price, max_price, modal_price, arrival_quantity, data_source, provenance_type)
                VALUES ('Maharashtra', 'Latur', 'soybean', 'Latur APMC', ?, ?,
                        5100, 5500, 5350, 300, 'AGMARKNET Live', 'live_api')
                """,
                (fresh_obs_iso, fresh_obs_dmy),
            )
            conn.commit()
            conn.close()
            eng_fresh = HybridRecommendationEngine(db_path=db_fresh)
            res_fresh_mkt = eng_fresh.recommend(district="Latur", tehsil="Ausa", mode="standard")
            soy_fresh_mkt = self._by_id(res_fresh_mkt, "soybean")
            soy_stale_mkt = self._by_id(res_modelled, "soybean")
            self.assertFalse(soy_fresh_mkt["marketInfo"]["isStale"])
            self.assertTrue(soy_stale_mkt["marketInfo"]["isStale"])
            self.assertEqual(soy_fresh_mkt["economic_potential"]["reliability"], "high")
            self.assertEqual(soy_stale_mkt["economic_potential"]["reliability"], "low")

    def test_6_static_baselines_never_claim_full_coverage_and_no_probability_claim(self):
        res_static = self.engine.recommend(district="Latur", tehsil="Ausa", mode="standard")
        soy = self._by_id(res_static, "soybean")
        # Static division baseline + modelled soil + static history + stale market never reaches 100% coverage
        self.assertLess(soy["data_coverage_percent"], 85.0)
        self.assertLess(soy["agronomic_coverage_percent"], 85.0)
        self.assertFalse(res_static["scoring_methodology"]["is_probability"])
        self.assertIn("not a statistical probability", res_static["scoring_methodology"]["disclaimer"].lower())

        # Verify growing_water_score no longer double-counts excess rainfall penalty
        cotton = {
            "crop_id": "cotton",
            "season": "kharif",
            "water_need": "moderate",
            "duration_days": 175,
            "ideal_rain_min": 550.0,
            "abs_rain_min": 380.0,
            "abs_rain_max": 1300.0,
        }
        w_normal = score_water_and_growing(cotton, "limited", "kharif", growing_rain_mm=800.0)
        w_excess = score_water_and_growing(cotton, "limited", "kharif", growing_rain_mm=2800.0)
        self.assertEqual(w_normal["growing_water_score"], w_excess["growing_water_score"])


if __name__ == "__main__":
    unittest.main()
