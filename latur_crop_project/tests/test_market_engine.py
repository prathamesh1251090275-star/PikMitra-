"""Comprehensive tests for Agent 4: Live Mandi API, Market Data Quality, 90d Trends,
Profitability Scenarios, Non-Destructive DB Migration & Agronomic/Economic Separation.
"""

import json
import os
import sqlite3
import tempfile
import threading
import unittest
import urllib.request
from datetime import date, timedelta
from unittest.mock import patch

from latur_crop_project.api.main import RecommendationHandler, RecommendationHTTPServer
from latur_crop_project.db import get_connection, init_schema
from latur_crop_project.init_db import seed_database
from latur_crop_project.recommendation_engine.hybrid_engine import HybridRecommendationEngine
from latur_crop_project.recommendation_engine.mandi_api import (
    _PROVIDER_COOLDOWNS,
    MandiPriceService,
    crop_id_from_commodity,
)
from latur_crop_project.recommendation_engine.market_scoring import (
    compute_historical_price_trend,
    score_market,
)
from latur_crop_project.score_crops import score_all_regions


def _sample_crop(**overrides):
    base = {
        "crop_id": "soybean",
        "yield_per_acre_min": 8.0,
        "yield_per_acre_max": 10.0,
        "sowing_cost_min": 5000.0,
        "sowing_cost_max": 7000.0,
        "maint_cost_min": 7000.0,
        "maint_cost_max": 9000.0,
        "total_cost_min": 12000.0,
        "total_cost_max": 16000.0,
        "msp_price": 4892.0,
        "mandi_price_avg": 5200.0,
    }
    base.update(overrides)
    return base


class MarketEngineTestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp_dir = tempfile.TemporaryDirectory()
        cls.db_path = os.path.join(cls.tmp_dir.name, "test_market.db")
        seed_database(cls.db_path)
        cls.engine = HybridRecommendationEngine(db_path=cls.db_path)

    @classmethod
    def tearDownClass(cls):
        cls.tmp_dir.cleanup()

    def test_1_deduplication_true_latest_date_and_volume_weighting(self):
        crop = _sample_crop()
        # Rows intentionally unsorted (oldest first!) + duplicate market variants + arrival quantities
        rows = [
            {
                "market_name": "Nagpur APMC",
                "latest_date": "01/08/2026",
                "observation_date": "2026-08-01",
                "min_price": 4500,
                "max_price": 4900,
                "modal_price": 4700,
                "arrival_quantity": 100,
                "provenance_type": "cached_db",
            },
            {
                "market_name": "APMC Kamthi ",
                "latest_date": "15/11/2026",
                "observation_date": "2026-11-15",
                "min_price": 5000,
                "max_price": 5300,
                "modal_price": 5200,
                "arrival_quantity": 300,
                "provenance_type": "live_api",
                "retrieved_at": "2026-11-15T10:00:00Z",
            },
            {
                "market_name": "Kamthi APMC",  # duplicate canonical market on same date
                "latest_date": "15/11/2026",
                "observation_date": "2026-11-15",
                "min_price": 5000,
                "max_price": 5300,
                "modal_price": 5100,
                "arrival_quantity": 50,
                "provenance_type": "cached_db",
            },
            {
                "market_name": "Hingna APMC",
                "latest_date": "15/11/2026",
                "observation_date": "2026-11-15",
                "min_price": 4900,
                "max_price": 5100,
                "modal_price": 5000,
                "arrival_quantity": 100,
                "provenance_type": "live_api",
                "retrieved_at": "2026-11-15T10:00:00Z",
            },
        ]
        res = score_market(crop, "Nagpur", rows, normalized_acres=2.0, reference_date=date(2026, 11, 18))
        mi = res["market_info"]
        # True max date picked (2026-11-15, NOT rows[0] 2026-08-01)
        self.assertEqual(mi["observationDate"], "2026-11-15")
        self.assertEqual(mi["freshnessStatus"], "fresh")
        self.assertFalse(mi["isStale"])
        # Kamthi deduplicated to 1 entry + Hingna = 2 markets
        self.assertEqual(len(mi["markets"]), 2)
        # Arrival-weighted average: (5200*300 + 5000*100) / 400 = 5150.0
        self.assertEqual(mi["aggregationMethod"], "arrival_weighted")
        self.assertEqual(mi["avgModal"], 5150.0)
        self.assertEqual(mi["arrivalQuantityTotal"], 400.0)

    def test_2_unweighted_aggregation_when_arrival_quantities_missing(self):
        crop = _sample_crop()
        rows = [
            {"market_name": "APMC Latur", "observation_date": "2026-11-28", "modal_price": 5400, "arrival_quantity": None},
            {"market_name": "Udgir APMC", "observation_date": "2026-11-28", "modal_price": 5000, "arrival_quantity": None},
        ]
        res = score_market(crop, "Latur", rows, reference_date=date(2026, 12, 1))
        mi = res["market_info"]
        self.assertEqual(mi["aggregationMethod"], "unweighted_modal_average")
        self.assertEqual(mi["avgModal"], 5200.0)
        self.assertIsNone(mi["arrivalQuantityTotal"])

    def test_3_historical_90d_vs_preceding_90d_trend_and_insufficient_history(self):
        # 1. Insufficient history (single date) -> None, NEVER 0.0 and NEVER (avg - min)/avg
        single_date = [
            {"market_name": "APMC Latur", "observation_date": "2026-11-20", "min_price": 4000, "max_price": 5500, "modal_price": 5200}
        ]
        t_insuff = compute_historical_price_trend(single_date, anchor_date=date(2026, 11, 20))
        self.assertIsNone(t_insuff["priceTrendPct"])
        self.assertEqual(t_insuff["trendStatus"], "insufficient_history")
        self.assertEqual(t_insuff["trendDirection"], "unavailable")

        # 2. Sufficient dated observations across latest 90d vs preceding 90d
        anchor = date(2026, 12, 1)
        hist = [
            # Preceding 90d window (anchor - 100d, anchor - 130d): avg = 5000
            {"market_name": "APMC Latur", "observation_date": (anchor - timedelta(days=100)).isoformat(), "modal_price": 5100},
            {"market_name": "APMC Latur", "observation_date": (anchor - timedelta(days=130)).isoformat(), "modal_price": 4900},
            # Recent 90d window (anchor, anchor - 30d): avg = 5500 -> +10.0%
            {"market_name": "APMC Latur", "observation_date": (anchor - timedelta(days=30)).isoformat(), "modal_price": 5400},
            {"market_name": "APMC Latur", "observation_date": anchor.isoformat(), "modal_price": 5600},
        ]
        t_comp = compute_historical_price_trend(hist, anchor_date=anchor)
        self.assertEqual(t_comp["trendStatus"], "computed")
        self.assertEqual(t_comp["priceTrendPct"], 10.0)
        self.assertEqual(t_comp["trendDirection"], "up")

    def test_4_stale_price_detection_and_msp_vs_apmc_distinction(self):
        crop = _sample_crop(msp_price=5328.0)
        stale_rows = [
            {
                "market_name": "Nagpur APMC",
                "observation_date": "2025-12-29",
                "min_price": 4800,
                "max_price": 5100,
                "modal_price": 5000,
                "provenance_type": "cached_db",
                "data_source": "Agmarknet APMC (Seeded Snapshot)",
            }
        ]
        res = score_market(crop, "Nagpur", stale_rows, reference_date=date(2026, 12, 1))
        mi = res["market_info"]
        self.assertTrue(mi["isStale"])
        self.assertEqual(mi["freshnessStatus"], "stale")
        self.assertGreater(mi["priceAgeDays"], 300)
        self.assertEqual(res["economic_potential"]["reliability"], "low")
        self.assertNotIn("Live API", mi["sourceLabel_en"])
        # APMC vs MSP strictly separated
        self.assertEqual(mi["avgModal"], 5000.0)
        self.assertEqual(mi["mspPrice"], 5328.0)
        self.assertLess(mi["priceVsMspPct"], 0.0)

    def test_5_profitability_scenarios_and_honest_cost_breakdown(self):
        crop = _sample_crop(sowing_cost_min=None, sowing_cost_max=None, maint_cost_min=None, maint_cost_max=None)
        hist_rows = [
            {"market_name": "APMC Latur", "observation_date": "2026-10-15", "min_price": 4600, "max_price": 5800, "modal_price": 5200},
            {"market_name": "APMC Latur", "observation_date": "2026-11-25", "min_price": 4900, "max_price": 6000, "modal_price": 5400},
        ]
        res = score_market(crop, "Latur", hist_rows, normalized_acres=2.0, reference_date=date(2026, 12, 1))

        # Missing sowing/maint breakdown is NOT fabricated with 0.45 / 0.55 multipliers!
        cb = res["cost_breakdown"]
        self.assertFalse(cb["perAcre"]["sowing"]["available"])
        self.assertIsNone(cb["perAcre"]["sowing"]["min"])
        self.assertFalse(cb["perAcre"]["itemizedAvailable"])
        self.assertIsNone(cb["perAcre"]["itemizedSubComponents"]["seed"])
        self.assertEqual(cb["scaledForArea"]["total"]["min"], 24000)
        self.assertEqual(cb["scaledForArea"]["total"]["max"], 32000)

        # 3 Profitability Scenarios scaled to 2 acres
        scen = res["scenarios"]
        self.assertTrue(scen["available"])
        self.assertEqual(scen["priceBasis"], "measured_historical_min_avg_max")
        self.assertEqual(scen["conservative"]["pricePerQuintal"], 4600.0)
        self.assertEqual(scen["average"]["pricePerQuintal"], 5400.0)
        self.assertEqual(scen["optimistic"]["pricePerQuintal"], 6000.0)
        self.assertLess(scen["conservative"]["areaNetProfit"], scen["average"]["areaNetProfit"])
        self.assertLess(scen["average"]["areaNetProfit"], scen["optimistic"]["areaNetProfit"])

    def test_6_unavailable_and_weak_market_never_alter_agronomic_suitability(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_a = os.path.join(tmp, "a.db")
            db_b = os.path.join(tmp, "b.db")
            seed_database(db_a)
            seed_database(db_b)

            # Remove all market prices & MSP in db_b for soybean; also clear mandi_price_avg for gram; make jowar ultra-weak market
            conn = get_connection(db_b)
            conn.execute("DELETE FROM price_data")
            conn.execute("DELETE FROM mandi_price_history")
            conn.execute("UPDATE crops SET msp_price = NULL WHERE crop_id = 'soybean'")
            conn.execute("UPDATE crops SET msp_price = NULL, mandi_price_avg = NULL WHERE crop_id = 'gram'")
            conn.execute(
                """
                INSERT INTO price_data (district, crop_id, market_name, observation_date, latest_date, min_price, max_price, modal_price, provenance_type)
                VALUES ('Latur', 'jowar', 'APMC Latur', '2026-11-30', '30/11/2026', 600, 700, 650, 'live_api')
                """
            )
            conn.commit()
            conn.close()

            eng_a = HybridRecommendationEngine(db_path=db_a)
            eng_b = HybridRecommendationEngine(db_path=db_b)

            res_a = eng_a.recommend(district="Latur", tehsil="Ausa")
            res_b = eng_b.recommend(district="Latur", tehsil="Ausa")

            soy_a = next(c for c in res_a["recommendations"] if c["crop_id"] == "soybean")
            soy_b = next(c for c in res_b["recommendations"] if c["crop_id"] == "soybean")
            gram_b = next(c for c in res_b["recommendations"] if c["crop_id"] == "gram")
            jowar_a = next(c for c in res_a["recommendations"] if c["crop_id"] == "jowar")
            jowar_b = next(c for c in res_b["recommendations"] if c["crop_id"] == "jowar")

            # Missing APMC/MSP keeps factors.market=None & marketInfo.status=unavailable, uses indicative baseline economic_score, and NEVER alters agronomy
            self.assertIsNone(soy_b["factors"]["market"])
            self.assertEqual(soy_b["marketInfo"]["status"], "unavailable")
            self.assertIsNotNone(soy_b["economic_score"])
            self.assertTrue(soy_b["economic_potential"]["isIndicativeEstimate"])
            self.assertEqual(soy_b["economic_potential"]["status"], "indicative_baseline")
            self.assertEqual(soy_a["agronomic_score"], soy_b["agronomic_score"])
            self.assertEqual(soy_a["suitability_score"], soy_b["suitability_score"])
            self.assertFalse(soy_b["notSuitable"])

            # When APMC, MSP, AND catalog baseline price are all absent, economic_score is None
            self.assertIsNone(gram_b["economic_score"])
            self.assertEqual(gram_b["marketInfo"]["status"], "unavailable")
            self.assertFalse(gram_b["notSuitable"])

            # Ultra-weak market lowers economic_score sharply, NEVER lowers agronomic_score or flips notSuitable
            self.assertLess(jowar_b["economic_score"], jowar_a["economic_score"])
            self.assertEqual(jowar_a["agronomic_score"], jowar_b["agronomic_score"])
            self.assertFalse(jowar_b["notSuitable"])

    def test_7_mocked_external_api_fetch_cache_fallback_and_exact_date_lookup(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = os.path.join(tmp, "api_test.db")
            seed_database(db_path)

            call_counter = {"count": 0}

            def mock_transport(url, method="GET", headers=None, body=None, timeout=8.0):
                call_counter["count"] += 1
                if "api.data.gov.in" in url:
                    payload = {
                        "status": "ok",
                        "records": [
                            {
                                "state": "Maharashtra",
                                "district": "Latur",
                                "market": "APMC Latur",
                                "commodity": "Soyabean",
                                "variety": "Yellow",
                                "arrival_date": "01/12/2026",
                                "min_price": "5100",
                                "max_price": "5500",
                                "modal_price": "5350",
                            },
                            # Corrupted negative/NaN row must be filtered out safely
                            {
                                "state": "Maharashtra",
                                "district": "Latur",
                                "market": "Bad APMC",
                                "commodity": "Soyabean",
                                "arrival_date": "01/12/2026",
                                "modal_price": "-100",
                            },
                        ],
                    }
                    return 200, json.dumps(payload)
                return 404, "{}"

            svc = MandiPriceService(db_path=db_path, transport=mock_transport)
            with patch.dict(os.environ, {"DATA_GOV_IN_API_KEY": "secret-test-key"}, clear=False):
                # 1. First sync hits external API and caches response
                res1 = svc.query_history(district="Latur", crop_id="soybean", target_date="2026-12-01")
                self.assertEqual(call_counter["count"], 1)
                self.assertEqual(res1["date_status"], "available")
                self.assertEqual(len(res1["records"]), 1)
                self.assertEqual(res1["records"][0]["modal_price"], 5350.0)
                self.assertEqual(res1["records"][0]["provenance_type"], "live_api")
                self.assertEqual(res1["sync"]["source_used"], "live_api")
                # API key must never leak into returned payload
                self.assertNotIn("secret-test-key", json.dumps(res1))

                # 2. Second query hits SQLite cache without making another HTTP call
                res2 = svc.query_history(district="Latur", crop_id="soybean", target_date="2026-12-01")
                self.assertEqual(call_counter["count"], 1)
                self.assertEqual(res2["sync"]["source_used"], "cached_api")

                # 3. Missing date must NEVER substitute another date's price
                res_missing_date = svc.query_history(district="Latur", crop_id="soybean", target_date="2026-01-15")
                self.assertEqual(res_missing_date["date_status"], "unavailable_for_date")
                self.assertEqual(res_missing_date["message"], "Price data unavailable for this date.")
                self.assertEqual(res_missing_date["records"], [])

            # 4. API failure/invalid JSON falls back gracefully to stored DB observations
            def failing_transport(url, method="GET", headers=None, body=None, timeout=8.0):
                return 200, "NOT_VALID_JSON{{{"

            svc_fail = MandiPriceService(db_path=db_path, transport=failing_transport)
            with patch.dict(os.environ, {"DATA_GOV_IN_API_KEY": "secret-test-key"}, clear=False):
                fallback_res = svc_fail.query_history(district="Latur", crop_id="soybean", refresh=True)
                self.assertEqual(fallback_res["sync"]["source_used"], "cached_db")
                self.assertEqual(fallback_res["sync"]["status"], "api_error_fallback")
                self.assertGreater(len(fallback_res["records"]), 0)

    def test_8_non_destructive_legacy_db_migration(self):
        with tempfile.TemporaryDirectory() as tmp:
            legacy_db = os.path.join(tmp, "legacy.db")
            conn = sqlite3.connect(legacy_db)
            conn.row_factory = sqlite3.Row
            # Simulate pre-Agent-4 price_data schema with bogus spatial trend
            conn.execute(
                """
                CREATE TABLE price_data (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    district TEXT NOT NULL,
                    crop_id TEXT NOT NULL,
                    market_name TEXT NOT NULL,
                    latest_date TEXT,
                    min_price REAL,
                    max_price REAL,
                    modal_price REAL,
                    price_trend_pct REAL,
                    data_source TEXT DEFAULT 'Agmarknet APMC',
                    UNIQUE(district, crop_id, market_name)
                )
                """
            )
            conn.execute(
                """
                INSERT INTO price_data (district, crop_id, market_name, latest_date, min_price, max_price, modal_price, price_trend_pct)
                VALUES ('Latur', 'soybean', 'APMC Latur', '02/09/2026', 5689, 6171, 6171, 4.74)
                """
            )
            conn.commit()

            # Run idempotent migration
            init_schema(conn)
            migrated = conn.execute("SELECT * FROM price_data").fetchall()
            self.assertEqual(len(migrated), 1)  # Existing row preserved!
            self.assertEqual(migrated[0]["observation_date"], "2026-09-02")
            self.assertIsNone(migrated[0]["price_trend_pct"])  # Bogus trend cleared!
            self.assertEqual(migrated[0]["trend_status"], "unavailable")

            hist = conn.execute("SELECT * FROM mandi_price_history").fetchall()
            self.assertEqual(len(hist), 1)
            self.assertEqual(hist[0]["canonical_market_name"], "latur")
            conn.close()

    def test_9_http_market_endpoints_end_to_end_and_batch_scorer(self):
        def mock_ceda(url, method="GET", headers=None, body=None, timeout=8.0):
            return 200, json.dumps({
                "data": [
                    {
                        "state": "Maharashtra",
                        "district": "Latur",
                        "market": "Udgir APMC",
                        "commodity": "Soyabean",
                        "date": "2026-11-30",
                        "min_price": 5200,
                        "max_price": 5600,
                        "modal_price": 5450,
                        "arrival_quantity": 250,
                    }
                ]
            })

        svc = MandiPriceService(db_path=self.db_path, transport=mock_ceda)
        server = RecommendationHTTPServer(("127.0.0.1", 0), RecommendationHandler, db_path=self.db_path, mandi_service=svc)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            # 1. Exact missing date endpoint returns exact message & 0 markets
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/market/history?district=Latur&crop=soybean&date=2025-01-01") as resp:
                self.assertEqual(resp.status, 200)
                h_data = json.loads(resp.read().decode("utf-8"))
                self.assertEqual(h_data["dateStatus"], "unavailable_for_date")
                self.assertEqual(h_data["message"], "Price data unavailable for this date.")

            # 2. Invalid date format returns HTTP 400
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                urllib.request.urlopen(f"http://127.0.0.1:{port}/api/market/Latur?date=not-a-date")
            self.assertEqual(ctx.exception.code, 400)

            # 3. POST /api/market/refresh with mocked CEDA key syncs live data without leaking API key
            with patch.dict(os.environ, {"CEDA_AGMARKNET_API_KEY": "ceda-secret-token"}, clear=False):
                req = urllib.request.Request(
                    f"http://127.0.0.1:{port}/api/market/refresh",
                    data=json.dumps({"district": "Latur", "crop_id": "soybean", "start_date": "2026-11-01", "end_date": "2026-12-01"}).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(req) as resp:
                    self.assertEqual(resp.status, 200)
                    ref_json = json.loads(resp.read().decode("utf-8"))
                    self.assertEqual(ref_json["sync"]["source_used"], "live_api")
                    self.assertNotIn("ceda-secret-token", json.dumps(ref_json))

            # 4. GET /api/market/Latur reflects synced observation & metadata
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/market/Latur") as resp:
                self.assertEqual(resp.status, 200)
                m_json = json.loads(resp.read().decode("utf-8"))
                self.assertIn("soybean", m_json["markets"])
                self.assertEqual(m_json["markets"]["soybean"]["observationDate"], "2026-11-30")
        finally:
            server.shutdown()
            server.server_close()

        # Verify score_all_regions still runs cleanly on isolated DB
        with tempfile.TemporaryDirectory() as tmp:
            b_db = os.path.join(tmp, "batch.db")
            seed_database(b_db)
            conn = get_connection(b_db)
            conn.execute("DELETE FROM regions WHERE region_id > 3")
            conn.commit()
            conn.close()
            batch_res = score_all_regions(b_db)
            self.assertEqual(batch_res["regions_scored"], 3)
            self.assertGreater(batch_res["scores_saved"], 100)

    def test_10_pagination_pipeline_separation_and_ambiguous_commodity_matching(self):
        # 1. Commodity mapping prevents false-positive substring collisions
        self.assertIsNone(crop_id_from_commodity("Horse Gram"))
        self.assertIsNone(crop_id_from_commodity("Horsegram (Kulthi)"))
        self.assertEqual(crop_id_from_commodity("Sweet Orange"), "mosambi")
        self.assertEqual(crop_id_from_commodity("Mosambi"), "mosambi")
        self.assertEqual(crop_id_from_commodity("Bhindi(Ladies Finger)"), "bhendi")
        self.assertEqual(crop_id_from_commodity("Okra"), "bhendi")
        self.assertEqual(crop_id_from_commodity("Soyabean"), "soybean")
        self.assertEqual(crop_id_from_commodity("Jowar(Sorghum)"), "jowar")
        self.assertEqual(crop_id_from_commodity("Tur(Arhar)"), "tur")

        with tempfile.TemporaryDirectory() as tmp:
            db_path = os.path.join(tmp, "paging.db")
            seed_database(db_path)

            offsets_seen = []
            urls_called = []

            def paged_transport(url, method="GET", headers=None, body=None, timeout=8.0):
                urls_called.append(url)
                if "api.data.gov.in" in url:
                    from urllib.parse import parse_qs, urlparse
                    q = parse_qs(urlparse(url).query)
                    offset = int(q.get("offset", ["0"])[0])
                    offsets_seen.append(offset)
                    if offset == 0:
                        records = [
                            {
                                "state": "Maharashtra",
                                "district": "Latur",
                                "market": f"APMC M{i}",
                                "commodity": "Soyabean",
                                "arrival_date": "01/12/2026",
                                "min_price": "5000",
                                "max_price": "5400",
                                "modal_price": "5200",
                            }
                            for i in range(200)
                        ]
                        return 200, json.dumps({"status": "ok", "records": records})
                    records = [
                        {
                            "state": "Maharashtra",
                            "district": "Latur",
                            "market": f"APMC Extra{i}",
                            "commodity": "Soyabean",
                            "arrival_date": "01/12/2026",
                            "min_price": "5050",
                            "max_price": "5450",
                            "modal_price": "5250",
                        }
                        for i in range(15)
                    ]
                    return 200, json.dumps({"status": "ok", "records": records})
                return 404, "{}"

            svc = MandiPriceService(db_path=db_path, transport=paged_transport)
            # 2. Multi-page data.gov.in fetches offset=0 and offset=200 (215 records total)
            with patch.dict(os.environ, {"DATA_GOV_IN_API_KEY": "secret-key", "CEDA_AGMARKNET_API_KEY": ""}, clear=False):
                rows = svc._fetch_from_data_gov_in(district="Latur", state="Maharashtra")
                self.assertEqual(offsets_seen, [0, 200])
                self.assertEqual(len(rows), 215)

                # 3. Historical range query MUST NOT substitute data.gov.in when CEDA key is missing
                urls_before = len(urls_called)
                range_sync = svc.sync_live_prices(
                    district="Latur",
                    crop_id="soybean",
                    start_date="2026-09-01",
                    end_date="2026-10-01",
                    force_refresh=True,
                )
                self.assertEqual(range_sync["pipeline"], "historical_range")
                self.assertEqual(range_sync["status"], "historical_api_not_configured")
                self.assertEqual(range_sync["source_used"], "cached_db")
                self.assertEqual(len(urls_called), urls_before)

    def test_11_unified_price_data_fallback_trend_decoupling_and_strict_district_validation(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = os.path.join(tmp, "fallback_trend.db")
            seed_database(db_path)

            # A. price_data dated fallback works under date filters; undated rows excluded from dated lookups
            conn = get_connection(db_path)
            conn.execute("DELETE FROM mandi_price_history")
            conn.execute("DELETE FROM price_data")
            conn.execute(
                """
                INSERT INTO price_data
                (district, crop_id, market_name, observation_date, latest_date, min_price, max_price, modal_price, provenance_type, data_source)
                VALUES ('Latur', 'soybean', 'APMC Latur', '2026-10-10', '10/10/2026', 4900, 5300, 5150, 'cached_db', 'Agmarknet APMC')
                """
            )
            conn.execute(
                """
                INSERT INTO price_data
                (district, crop_id, market_name, observation_date, latest_date, min_price, max_price, modal_price, provenance_type, data_source)
                VALUES ('Latur', 'tur', 'APMC Latur', NULL, NULL, 6800, 7200, 7000, 'cached_db', 'Agmarknet APMC')
                """
            )
            conn.commit()
            conn.close()

            svc = MandiPriceService(db_path=db_path)
            with patch.dict(os.environ, {"DATA_GOV_IN_API_KEY": "", "CEDA_AGMARKNET_API_KEY": ""}, clear=False):
                exact_hit = svc.query_history(district="Latur", crop_id="soybean", target_date="2026-10-10")
                self.assertEqual(exact_hit["date_status"], "available")
                self.assertEqual(len(exact_hit["records"]), 1)
                self.assertEqual(exact_hit["records"][0]["modal_price"], 5150.0)

                exact_miss = svc.query_history(district="Latur", crop_id="soybean", target_date="2026-10-11")
                self.assertEqual(exact_miss["date_status"], "unavailable_for_date")
                self.assertEqual(exact_miss["records"], [])

                undated_miss = svc.query_history(district="Latur", crop_id="tur", target_date="2026-10-10")
                self.assertEqual(undated_miss["date_status"], "unavailable_for_date")

            # B. Seed multi-window history for decoupled 90d trend when display filters select 1 exact date
            conn = get_connection(db_path)
            conn.execute("DELETE FROM price_data WHERE district = 'Latur' AND crop_id = 'soybean'")
            conn.execute("DELETE FROM mandi_price_history WHERE district = 'Latur' AND crop_id = 'soybean'")
            anchor = date(2026, 12, 1)
            for days_ago, modal in [(130, 4800), (110, 5000), (20, 5300), (0, 5500)]:
                obs_iso = (anchor - timedelta(days=days_ago)).isoformat()
                conn.execute(
                    """
                    INSERT OR REPLACE INTO mandi_price_history
                    (district, crop_id, market_name, canonical_market_name, observation_date,
                     min_price, max_price, modal_price, data_source, provenance_type)
                    VALUES ('Latur', 'soybean', 'APMC Latur', 'latur', ?, ?, ?, ?, 'Agmarknet APMC (Seeded Snapshot)', 'cached_db')
                    """,
                    (obs_iso, modal - 200, modal + 200, modal),
                )
            conn.commit()
            conn.close()

            server = RecommendationHTTPServer(("127.0.0.1", 0), RecommendationHandler, db_path=db_path, mandi_service=svc)
            port = server.server_address[1]
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                # 1. Exact-date filter returns 1 display record, yet computes 90d trend from unfiltered history!
                with urllib.request.urlopen(
                    f"http://127.0.0.1:{port}/api/market/history?district=Latur&crop=soybean&date={anchor.isoformat()}"
                ) as resp:
                    self.assertEqual(resp.status, 200)
                    h_json = json.loads(resp.read().decode("utf-8"))
                    self.assertEqual(h_json["count"], 1)
                    self.assertEqual(h_json["trend"]["trendStatus"], "computed")
                    self.assertEqual(h_json["trend"]["priceTrendPct"], 10.2)
                    self.assertTrue(h_json["records"][0]["isSeeded"])
                    self.assertEqual(h_json["records"][0]["originType"], "seeded")
                    self.assertIn("freshnessStatus", h_json["records"][0])
                    self.assertIn("priceAgeDays", h_json["records"][0])
                    self.assertIn("apiStatus", h_json)

                # 2. /api/market/Latur with exact date also retains decoupled 90d trend
                with urllib.request.urlopen(
                    f"http://127.0.0.1:{port}/api/market/Latur?crop=soybean&date={anchor.isoformat()}"
                ) as resp:
                    self.assertEqual(resp.status, 200)
                    m_json = json.loads(resp.read().decode("utf-8"))
                    self.assertEqual(m_json["markets"]["soybean"]["trendStatus"], "computed")
                    self.assertEqual(m_json["markets"]["soybean"]["priceTrendPct"], 10.2)
                    self.assertTrue(m_json["markets"]["soybean"]["isSeeded"])

                # 3. Missing or invalid district MUST return HTTP 400 (never silently default to Latur)
                for bad_url in [
                    f"http://127.0.0.1:{port}/api/market/history",
                    f"http://127.0.0.1:{port}/api/market/history?district=InvalidDistrictXYZ",
                    f"http://127.0.0.1:{port}/api/market/InvalidDistrictXYZ",
                ]:
                    with self.assertRaises(urllib.error.HTTPError) as ctx:
                        urllib.request.urlopen(bad_url)
                    self.assertEqual(ctx.exception.code, 400)

                for bad_body in [{}, {"district": "InvalidDistrictXYZ"}]:
                    req = urllib.request.Request(
                        f"http://127.0.0.1:{port}/api/market/refresh",
                        data=json.dumps(bad_body).encode("utf-8"),
                        headers={"Content-Type": "application/json"},
                        method="POST",
                    )
                    with self.assertRaises(urllib.error.HTTPError) as ctx:
                        urllib.request.urlopen(req)
                    self.assertEqual(ctx.exception.code, 400)
            finally:
                server.shutdown()
                server.server_close()


    def test_12_rate_limit_429_and_unreachable_stop_retries_immediately(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = os.path.join(tmp, "ratelimit.db")
            seed_database(db_path)

            # 1. Mocked HTTP 429 via transport must fail fast on attempt #1 (ZERO retries, ZERO extra alias calls)
            ceda_calls = {"count": 0}

            def rate_limit_transport(url, method="GET", headers=None, body=None, timeout=8.0):
                ceda_calls["count"] += 1
                return 429, json.dumps({"error": "Too Many Requests"})

            svc = MandiPriceService(db_path=db_path, transport=rate_limit_transport)
            with patch.dict(os.environ, {"CEDA_AGMARKNET_API_KEY": "ceda-key", "DATA_GOV_IN_API_KEY": ""}, clear=False):
                # 'cotton' has multiple aliases ('Cotton', 'Kapas', ...); loop MUST abort immediately on first 429
                res = svc.sync_live_prices(
                    district="Latur",
                    crop_id="cotton",
                    start_date="2026-09-09",
                    end_date="2026-12-08",
                    force_refresh=True,
                )
                self.assertEqual(ceda_calls["count"], 1)
                self.assertEqual(res["status"], "api_error_fallback")
                self.assertEqual(res["error_code"], "rate_limited")
                self.assertEqual(res["retry_after_seconds"], 120)

            # 2. Connection refused (URLError Errno 111) stops immediately with upstream_unreachable
            unreachable_calls = {"count": 0}

            def refused_transport(url, method="GET", headers=None, body=None, timeout=8.0):
                unreachable_calls["count"] += 1
                raise urllib.error.URLError(ConnectionRefusedError(111, "Connection refused"))

            svc_refused = MandiPriceService(db_path=db_path, transport=refused_transport)
            with patch.dict(os.environ, {"DATA_GOV_IN_API_KEY": "dg-key", "CEDA_AGMARKNET_API_KEY": ""}, clear=False):
                res_refused = svc_refused.sync_live_prices(district="Latur", crop_id="cotton", force_refresh=True)
                self.assertEqual(unreachable_calls["count"], 1)
                self.assertEqual(res_refused["status"], "api_error_fallback")
                self.assertEqual(res_refused["error_code"], "upstream_unreachable")

            # 3. Real-mode (transport=None) activates in-process cooldown on HTTP 429 and skips subsequent network calls
            _PROVIDER_COOLDOWNS.clear()
            urlopen_calls = {"count": 0}

            def fake_urlopen(req, timeout=8.0):
                urlopen_calls["count"] += 1
                raise urllib.error.HTTPError(
                    req.full_url,
                    429,
                    "Too Many Requests",
                    hdrs={"Retry-After": "180"},
                    fp=None,
                )

            try:
                svc_live = MandiPriceService(db_path=db_path, transport=None)
                with patch.dict(os.environ, {"CEDA_AGMARKNET_API_KEY": "ceda-key", "DATA_GOV_IN_API_KEY": ""}, clear=False):
                    with patch("latur_crop_project.recommendation_engine.mandi_api.urllib.request.urlopen", side_effect=fake_urlopen):
                        first = svc_live.sync_live_prices(
                            district="Latur",
                            crop_id="soybean",
                            start_date="2026-09-09",
                            end_date="2026-12-08",
                            force_refresh=True,
                        )
                        self.assertEqual(urlopen_calls["count"], 1)
                        self.assertEqual(first["error_code"], "rate_limited")
                        self.assertEqual(first["retry_after_seconds"], 180)

                        # Subsequent passive AND forced requests stay cooled down without touching urlopen
                        second = svc_live.sync_live_prices(district="Latur", crop_id="gram", force_refresh=True)
                        self.assertEqual(urlopen_calls["count"], 1)
                        self.assertFalse(second["attempted"])
                        self.assertEqual(second["error_code"], "rate_limited")
                        self.assertIn("paused", second["fallback_reason"])
            finally:
                _PROVIDER_COOLDOWNS.clear()

    def test_13_frp_state_benchmarks_and_division_hub_fallback(self):
        # 1. Sugarcane resolves to Statutory Govt FRP when APMC rows absent
        cane = _sample_crop(
            crop_id="sugarcane",
            yield_per_acre_min=297.5,
            yield_per_acre_max=402.5,
            total_cost_min=45000.0,
            total_cost_max=60000.0,
            msp_price=None,
            mandi_price_avg=3000.0,
        )
        res_cane = score_market(cane, "Latur", [])
        self.assertEqual(res_cane["market_status"], "frp_reference")
        self.assertEqual(res_cane["market_info"]["activePriceSource"], "frp")
        self.assertEqual(res_cane["market_info"]["provenanceType"], "frp_reference")
        self.assertEqual(res_cane["market_info"]["referencePrice"], 3000.0)
        self.assertIsNotNone(res_cane["factor_score"])

        # 2. Non-MSP horticulture (e.g., capsicum) resolves to MSAMB state benchmark when APMC rows absent
        capsicum = _sample_crop(
            crop_id="capsicum",
            yield_per_acre_min=10.0,
            yield_per_acre_max=14.0,
            total_cost_min=35000.0,
            total_cost_max=48000.0,
            msp_price=None,
            mandi_price_avg=8000.0,
        )
        res_cap = score_market(capsicum, "Solapur", [])
        self.assertEqual(res_cap["market_status"], "state_benchmark_reference")
        self.assertEqual(res_cap["market_info"]["activePriceSource"], "state_benchmark")
        self.assertEqual(res_cap["market_info"]["provenanceType"], "state_benchmark_reference")
        self.assertIsNotNone(res_cap["factor_score"])

        # 3. Direct vs Division APMC Hub vs Non-MSP Benchmark keep agronomic suitability invariant
        with tempfile.TemporaryDirectory() as tmp:
            db_no_apmc = os.path.join(tmp, "no_apmc.db")
            seed_database(db_no_apmc)
            conn = get_connection(db_no_apmc)
            conn.execute("DELETE FROM price_data WHERE district = 'Latur'")
            conn.execute("DELETE FROM mandi_price_history WHERE district = 'Latur'")
            conn.commit()
            conn.close()

            eng_ref = HybridRecommendationEngine(db_path=self.db_path)
            eng_no_apmc = HybridRecommendationEngine(db_path=db_no_apmc)
            rec_ref = eng_ref.recommend(district="Latur", tehsil="Ausa", water_source="canal")
            rec_fb = eng_no_apmc.recommend(district="Latur", tehsil="Ausa", water_source="canal")

            for crop_id in ("soybean", "sugarcane", "onion"):
                c_ref = next(c for c in rec_ref["recommendations"] if c["crop_id"] == crop_id)
                c_fb = next(c for c in rec_fb["recommendations"] if c["crop_id"] == crop_id)
                self.assertEqual(c_ref["agronomic_score"], c_fb["agronomic_score"])
                self.assertIsNotNone(c_fb["factors"]["market"])
                self.assertNotEqual(c_fb["marketInfo"]["status"], "unavailable")


if __name__ == "__main__":
    unittest.main()
