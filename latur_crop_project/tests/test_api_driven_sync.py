"""Tests for API-driven 36-district Maharashtra database sync, pagination, climate, soil & HTTP endpoints."""

import json
import os
import tempfile
import threading
import unittest
import urllib.parse
import urllib.request
from datetime import date, timedelta
from unittest.mock import patch

from latur_crop_project.api.main import RecommendationHandler, RecommendationHTTPServer
from latur_crop_project.db import get_connection
from latur_crop_project.init_db import seed_database
from latur_crop_project.recommendation_engine.agri_api import (
    OPEN_METEO_OBSERVED_SOURCE,
    AgriDataSyncService,
    fetch_soilgrids_properties,
)
from latur_crop_project.recommendation_engine.hybrid_engine import HybridRecommendationEngine
from latur_crop_project.recommendation_engine.mandi_api import (
    _PROVIDER_COOLDOWNS,
    MandiPriceService,
    normalize_api_district_name,
)


def _mock_open_meteo_payload(start_d: date, days: int = 400):
    times = []
    tmax = []
    tmin = []
    prec = []
    for i in range(days):
        d = start_d + timedelta(days=i)
        times.append(d.isoformat())
        m = d.month
        # Realistic Deccan/Maharashtra seasonality (monsoon June-Sept)
        if m in (6, 7, 8, 9):
            tmax.append(30.5)
            tmin.append(22.0)
            prec.append(6.5 if (i % 2 == 0) else 1.0)
        elif m in (3, 4, 5):
            tmax.append(38.0)
            tmin.append(24.0)
            prec.append(0.2)
        else:
            tmax.append(31.0)
            tmin.append(16.5)
            prec.append(0.1)
    return {
        "daily": {
            "time": times,
            "temperature_2m_max": tmax,
            "temperature_2m_min": tmin,
            "precipitation_sum": prec,
        }
    }


class ApiDrivenSyncTestCase(unittest.TestCase):
    def setUp(self):
        _PROVIDER_COOLDOWNS.clear()

    def tearDown(self):
        _PROVIDER_COOLDOWNS.clear()

    def test_1_statewide_paginated_datagov_sync_aliases_dedup_and_never_downgrades_latest(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = os.path.join(tmp, "statewide.db")
            seed_database(db_path)

            offsets_seen = []

            def statewide_transport(url, method="GET", headers=None, body=None, timeout=8.0):
                if "api.data.gov.in" in url:
                    q = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
                    # Statewide mode must NOT lock to filters[district]=Latur
                    self.assertNotIn("filters[district]", q)
                    self.assertEqual(q.get("filters[state]"), ["Maharashtra"])
                    offset = int(q.get("offset", ["0"])[0])
                    offsets_seen.append(offset)
                    if offset == 0:
                        records = [
                            {
                                "state": "Maharashtra",
                                "district": "Pune",
                                "market": "Pune APMC",
                                "commodity": "Onion",
                                "variety": "Red",
                                "arrival_date": "05/12/2026",
                                "min_price": "1800",
                                "max_price": "2400",
                                "modal_price": "2100",
                            },
                            {
                                "state": "Maharashtra",
                                "district": "Nashik",
                                "market": "Lasalgaon APMC",
                                "commodity": "Onion",
                                "variety": "Red",
                                "arrival_date": "05/12/2026",
                                "min_price": "1900",
                                "max_price": "2500",
                                "modal_price": "2250",
                            },
                            {
                                "state": "Maharashtra",
                                "district": "Ahmednagar",  # Legacy name -> Ahilyanagar
                                "market": "Shrirampur APMC",
                                "commodity": "Soyabean",
                                "variety": "Yellow",
                                "arrival_date": "05/12/2026",
                                "min_price": "4700",
                                "max_price": "5100",
                                "modal_price": "4950",
                            },
                            {
                                "state": "Maharashtra",
                                "district": "Aurangabad",  # Legacy name -> Chhatrapati Sambhajinagar
                                "market": "Gangapur APMC",
                                "commodity": "Cotton",
                                "variety": "H-4",
                                "arrival_date": "05/12/2026",
                                "min_price": "7100",
                                "max_price": "7600",
                                "modal_price": "7400",
                            },
                        ]
                        return 200, json.dumps({"status": "ok", "records": records})
                    return 200, json.dumps({"status": "ok", "records": []})
                return 404, "{}"

            svc = MandiPriceService(db_path=db_path, transport=statewide_transport)
            with patch.dict(os.environ, {"DATA_GOV_IN_API_KEY": "dg-key", "CEDA_AGMARKNET_API_KEY": ""}, clear=False):
                res = svc.sync_maharashtra_mandi_prices(include_ceda_history=False, force_refresh=True)
                self.assertEqual(res["status"], "ok")
                self.assertEqual(offsets_seen, [0])
                self.assertEqual(res["records_fetched"], 4)
                self.assertIn("Pune", res["districts_updated"])
                self.assertIn("Nashik", res["districts_updated"])
                self.assertIn("Ahilyanagar", res["districts_updated"])
                self.assertIn("Chhatrapati Sambhajinagar", res["districts_updated"])

                # Verify canonical alias normalization helper directly
                self.assertEqual(normalize_api_district_name("Ahmednagar"), "Ahilyanagar")
                self.assertEqual(normalize_api_district_name("Osmanabad"), "Dharashiv")

                conn = get_connection(db_path)
                pune_row = conn.execute(
                    "SELECT modal_price, observation_date, provenance_type FROM price_data WHERE district='Pune' AND crop_id='onion'"
                ).fetchone()
                self.assertIsNotNone(pune_row)
                self.assertEqual(pune_row["modal_price"], 2100.0)
                self.assertEqual(pune_row["observation_date"], "2026-12-05")
                self.assertEqual(pune_row["provenance_type"], "live_api")
                hist_before = conn.execute(
                    "SELECT COUNT(*) FROM mandi_price_history WHERE provenance_type = 'live_api'"
                ).fetchone()[0]
                self.assertEqual(hist_before, 4)
                conn.close()

                # Second re-sync with same data prevents duplicates, and an older date never overwrites price_data
                def older_transport(url, method="GET", headers=None, body=None, timeout=8.0):
                    return 200, json.dumps({
                        "status": "ok",
                        "records": [
                            {
                                "state": "Maharashtra",
                                "district": "Pune",
                                "market": "Pune APMC",
                                "commodity": "Onion",
                                "variety": "Red",
                                "arrival_date": "01/11/2026",
                                "min_price": "1200",
                                "max_price": "1400",
                                "modal_price": "1300",
                            }
                        ],
                    })

                svc_old = MandiPriceService(db_path=db_path, transport=older_transport)
                svc_old.sync_maharashtra_mandi_prices(include_ceda_history=False, force_refresh=True)
                conn = get_connection(db_path)
                pune_after = conn.execute(
                    "SELECT modal_price, observation_date FROM price_data WHERE district='Pune' AND crop_id='onion'"
                ).fetchone()
                # price_data MUST stay at newer 2026-12-05 / 2100.0 while history collects 2026-11-01
                self.assertEqual(pune_after["observation_date"], "2026-12-05")
                self.assertEqual(pune_after["modal_price"], 2100.0)
                hist_pune = conn.execute(
                    "SELECT COUNT(*) FROM mandi_price_history WHERE district='Pune' AND crop_id='onion'"
                ).fetchone()[0]
                self.assertEqual(hist_pune, 2)
                conn.close()

    def test_2_ceda_36_district_incremental_cursor_and_auth_rate_limit_abort(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = os.path.join(tmp, "ceda_inc.db")
            seed_database(db_path)

            seen_bodies = []

            def ceda_ok_transport(url, method="GET", headers=None, body=None, timeout=8.0):
                if body is None:
                    return 404, "{}"
                payload = json.loads(body.decode("utf-8"))
                seen_bodies.append(payload)
                dist = payload["district"]
                return 200, json.dumps({
                    "data": [
                        {
                            "state": "Maharashtra",
                            "district": dist,
                            "market": f"{dist} APMC",
                            "commodity": "Soyabean",
                            "date": "2026-12-04",
                            "min_price": 4800,
                            "max_price": 5200,
                            "modal_price": 5000,
                        }
                    ]
                })

            svc = MandiPriceService(db_path=db_path, transport=ceda_ok_transport)
            with patch.dict(os.environ, {"DATA_GOV_IN_API_KEY": "", "CEDA_AGMARKNET_API_KEY": "ceda-key"}, clear=False):
                res = svc.sync_maharashtra_mandi_prices(include_ceda_history=True, max_ceda_districts=3, force_refresh=True)
                self.assertEqual(res["status"], "ok")
                self.assertEqual(res["providers"]["ceda_agmarknet"]["districts_synced"], 3)
                self.assertEqual(len(seen_bodies), 3)

                # Subsequent incremental run starts from last_observation_date - 2d cursor!
                seen_bodies.clear()
                svc.sync_maharashtra_mandi_prices(include_ceda_history=True, max_ceda_districts=3, force_refresh=False)
                self.assertEqual(len(seen_bodies), 3)
                self.assertEqual(seen_bodies[0]["from_date"], "2026-12-02")

                # HTTP 401 stops immediately with auth_error and emits 0 fake rows
                auth_calls = {"count": 0}

                def ceda_401_transport(url, method="GET", headers=None, body=None, timeout=8.0):
                    auth_calls["count"] += 1
                    return 401, json.dumps({"error": "Invalid token"})

                svc_401 = MandiPriceService(db_path=db_path, transport=ceda_401_transport)
                res_401 = svc_401.sync_maharashtra_mandi_prices(include_ceda_history=True, max_ceda_districts=36, force_refresh=True)
                self.assertEqual(auth_calls["count"], 1)
                self.assertEqual(res_401["error_code"], "auth_error")

                # HTTP 429 stops immediately with rate_limited
                rl_calls = {"count": 0}

                def ceda_429_transport(url, method="GET", headers=None, body=None, timeout=8.0):
                    rl_calls["count"] += 1
                    return 429, json.dumps({"error": "Too Many Requests"})

                svc_429 = MandiPriceService(db_path=db_path, transport=ceda_429_transport)
                res_429 = svc_429.sync_maharashtra_mandi_prices(include_ceda_history=True, max_ceda_districts=36, force_refresh=True)
                self.assertEqual(rl_calls["count"], 1)
                self.assertEqual(res_429["error_code"], "rate_limited")

    def test_3_open_meteo_climate_sync_all_36_districts_and_feeds_hybrid_engine(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = os.path.join(tmp, "climate_36.db")
            seed_database(db_path)

            payload_arch = _mock_open_meteo_payload(date.today() - timedelta(days=395), days=400)
            payload_fcst = _mock_open_meteo_payload(date.today() - timedelta(days=14), days=15)

            def meteo_transport(url, method="GET", headers=None, body=None, timeout=10.0):
                if "archive-api.open-meteo.com" in url:
                    return 200, json.dumps(payload_arch)
                if "api.open-meteo.com" in url:
                    return 200, json.dumps(payload_fcst)
                return 404, "{}"

            sync_svc = AgriDataSyncService(db_path=db_path, agri_transport=meteo_transport)
            cl_res = sync_svc.sync_climate_all_districts(force_refresh=True, max_workers=4)
            self.assertEqual(cl_res["status"], "ok")
            self.assertEqual(cl_res["districts_synced"], 36)

            status = sync_svc.get_sync_status()
            self.assertEqual(status["totalDistricts"], 36)
            self.assertEqual(status["districtsWithClimate"], 36)
            self.assertEqual(status["districtsWithWeather"], 36)
            self.assertEqual(status["counts"]["district_climate_monthly"], 36 * 12)

            # HybridRecommendationEngine must automatically pick up Open-Meteo observed_weather for ANY district (e.g., Pune)
            eng = HybridRecommendationEngine(db_path=db_path)
            rec = eng.recommend(district="Pune", tehsil="Haveli")
            self.assertEqual(rec["climate_data_source"], [OPEN_METEO_OBSERVED_SOURCE])
            self.assertEqual(rec["climate_metadata"]["climate_type"], "observed_weather")
            self.assertGreater(rec["confirmed_count"], 5)

    def test_4_soilgrids_non_fabrication_and_timeout_safety(self):
        # 1. Valid SoilGrids response parses phh2o & soc accurately without fabricating NPK or EC
        def sg_ok_transport(url, method="GET", headers=None, body=None, timeout=10.0):
            return 200, json.dumps({
                "properties": {
                    "layers": [
                        {
                            "name": "phh2o",
                            "unit_measure": {"d_factor": 10, "target_units": "-"},
                            "depths": [
                                {"label": "0-5cm", "values": {"mean": 72}},
                                {"label": "5-15cm", "values": {"mean": 74}},
                            ],
                        },
                        {
                            "name": "soc",
                            "unit_measure": {"d_factor": 10, "target_units": "g/kg"},
                            "depths": [
                                {"label": "0-5cm", "values": {"mean": 60}},
                                {"label": "5-15cm", "values": {"mean": 50}},
                            ],
                        },
                    ]
                }
            })

        sg = fetch_soilgrids_properties(18.52, 73.85, transport=sg_ok_transport)
        self.assertIsNotNone(sg)
        self.assertEqual(sg["ph"], 7.3)
        self.assertEqual(sg["organic_carbon"], 0.55)

        # 2. Timeout fails cleanly without fabricating any soil rows
        with tempfile.TemporaryDirectory() as tmp:
            db_path = os.path.join(tmp, "soil_timeout.db")
            seed_database(db_path)

            def timeout_transport(url, method="GET", headers=None, body=None, timeout=10.0):
                raise TimeoutError("Read timed out")

            svc = AgriDataSyncService(db_path=db_path, agri_transport=timeout_transport)
            res = svc.sync_soil_districts(max_districts=4, force_refresh=True)
            self.assertEqual(res["error_code"], "upstream_timeout")
            self.assertEqual(res["records_upserted"], 0)

    def test_5_new_http_endpoints_crops_overview_markets_weather_sync(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = os.path.join(tmp, "endpoints.db")
            seed_database(db_path)

            payload_arch = _mock_open_meteo_payload(date.today() - timedelta(days=395), days=400)

            def combined_transport(url, method="GET", headers=None, body=None, timeout=10.0):
                if "archive-api.open-meteo.com" in url or "api.open-meteo.com" in url:
                    return 200, json.dumps(payload_arch)
                if "api.data.gov.in" in url:
                    return 200, json.dumps({
                        "status": "ok",
                        "records": [
                            {
                                "state": "Maharashtra",
                                "district": "Pune",
                                "market": "Baramati APMC",
                                "commodity": "Onion",
                                "arrival_date": "06/12/2026",
                                "min_price": "1900",
                                "max_price": "2300",
                                "modal_price": "2150",
                            }
                        ],
                    })
                return 404, "{}"

            mandi_svc = MandiPriceService(db_path=db_path, transport=combined_transport)
            server = RecommendationHTTPServer(("127.0.0.1", 0), RecommendationHandler, db_path=db_path, mandi_service=mandi_svc)
            server.agri_sync = AgriDataSyncService(db_path=db_path, mandi_transport=combined_transport, agri_transport=combined_transport)
            port = server.server_address[1]
            th = threading.Thread(target=server.serve_forever, daemon=True)
            th.start()
            try:
                # 1. GET /api/crops returns full DB catalog
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/crops") as resp:
                    self.assertEqual(resp.status, 200)
                    crops_json = json.loads(resp.read().decode("utf-8"))
                    self.assertEqual(crops_json["count"], 55)

                # 2. POST /api/sync/run executes climate & statewide mandi sync cleanly
                with patch.dict(os.environ, {"DATA_GOV_IN_API_KEY": "dg-key", "CEDA_AGMARKNET_API_KEY": ""}, clear=False):
                    req = urllib.request.Request(
                        f"http://127.0.0.1:{port}/api/sync/run",
                        data=json.dumps({"scope": "all", "force_refresh": True}).encode("utf-8"),
                        headers={"Content-Type": "application/json"},
                        method="POST",
                    )
                    with urllib.request.urlopen(req) as resp:
                        self.assertEqual(resp.status, 200)
                        sync_out = json.loads(resp.read().decode("utf-8"))
                        self.assertEqual(sync_out["status"], "completed")
                        self.assertEqual(sync_out["coverage"]["districtsWithClimate"], 36)

                # 3. GET /api/weather?district=Pune returns stored Open-Meteo climate + recentDaily
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/weather?district=Pune") as resp:
                    w_json = json.loads(resp.read().decode("utf-8"))
                    self.assertTrue(w_json["available"])
                    self.assertEqual(w_json["climate"]["data_source"], OPEN_METEO_OBSERVED_SOURCE)
                    self.assertGreater(len(w_json["recentDaily"]), 0)

                # 4. GET /api/market/markets?district=Pune & GET /api/market/overview
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/market/markets?district=Pune") as resp:
                    mk_json = json.loads(resp.read().decode("utf-8"))
                    self.assertTrue(any(m["market"] == "Baramati APMC" for m in mk_json["markets"]))

                with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/market/overview") as resp:
                    ov_json = json.loads(resp.read().decode("utf-8"))
                    self.assertEqual(ov_json["totalDistricts"], 36)

                with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/sync/status") as resp:
                    st_json = json.loads(resp.read().decode("utf-8"))
                    self.assertEqual(st_json["districtsWithClimate"], 36)
                    self.assertGreaterEqual(st_json["districtsWithMandi"], 3)
            finally:
                server.shutdown()
                server.server_close()

    def test_6_ceda_v1_id_based_catalogs_markets_and_prices(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = os.path.join(tmp, "ceda_v1.db")
            seed_database(db_path)

            seen_price_bodies = []

            def ceda_v1_transport(url, method="GET", headers=None, body=None, timeout=10.0):
                if url.endswith("/agmarknet/commodities"):
                    return 200, json.dumps({
                        "output": {
                            "type": "success",
                            "data": [
                                {"commodity_id": 13, "commodity_name": "Soyabean"},
                                {"commodity_id": 23, "commodity_name": "Onion"},
                            ],
                        }
                    })
                if url.endswith("/agmarknet/geographies"):
                    return 200, json.dumps({
                        "output": {
                            "type": "success",
                            "data": [
                                {"census_state_id": 27, "census_state_name": "Maharashtra", "census_district_id": 524, "census_district_name": "Latur"},
                                {"census_state_id": 27, "census_state_name": "Maharashtra", "census_district_id": 522, "census_district_name": "Ahmadnagar"},
                            ],
                        }
                    })
                if url.endswith("/agmarknet/markets"):
                    payload = json.loads(body.decode("utf-8"))
                    self.assertEqual(payload.get("indicator"), "price")
                    return 200, json.dumps({
                        "output": {
                            "type": "success",
                            "data": [
                                {"census_state_id": 27, "census_district_id": payload["district_id"], "market_id": 161, "market_name": "Latur"},
                                {"census_state_id": 27, "census_district_id": payload["district_id"], "market_id": 586, "market_name": "Udgir"},
                            ],
                        }
                    })
                if url.endswith("/agmarknet/prices"):
                    payload = json.loads(body.decode("utf-8"))
                    seen_price_bodies.append(payload)
                    self.assertIn("commodity_id", payload)
                    self.assertIn("state_id", payload)
                    self.assertIn("from_date", payload)
                    self.assertIn("to_date", payload)
                    if payload["commodity_id"] == 13 and payload["district_id"] == 522:
                        return 200, json.dumps({
                            "output": {
                                "type": "success",
                                "data": [
                                    {
                                        "date": "2025-10-28T00:00:00.000Z",
                                        "commodity_id": 13,
                                        "census_state_id": 27,
                                        "census_district_id": 522,
                                        "market_id": 161,
                                        "min_price": 4300,
                                        "max_price": 4700,
                                        "modal_price": 4550,
                                    }
                                ],
                            }
                        })
                    return 200, json.dumps({"output": {"type": "success", "message": "No data exists", "data": []}})
                return 404, "{}"

            svc = MandiPriceService(db_path=db_path, transport=ceda_v1_transport)
            with patch.dict(os.environ, {"DATA_GOV_IN_API_KEY": "", "CEDA_AGMARKNET_API_KEY": "ceda-key"}, clear=False):
                rows = svc._fetch_from_ceda(
                    state="Maharashtra",
                    district="Ahilyanagar",
                    crop_id="soybean",
                    start_date="2025-10-01",
                    end_date="2025-10-31",
                )
                self.assertEqual(len(rows), 1)
                self.assertEqual(rows[0]["district"], "Ahilyanagar")
                self.assertEqual(rows[0]["crop_id"], "soybean")
                self.assertEqual(rows[0]["market_name"], "Latur APMC")
                self.assertEqual(rows[0]["modal_price"], 4550.0)
                self.assertEqual(rows[0]["observation_date"], "2025-10-28")
                self.assertEqual(seen_price_bodies[0]["commodity_id"], 13)
                self.assertEqual(seen_price_bodies[0]["district_id"], 522)

    def test_7_ceda_v1_statewide_and_partial_rate_limit_persistence(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = os.path.join(tmp, "ceda_sw.db")
            seed_database(db_path)

            def sw_transport(url, method="GET", headers=None, body=None, timeout=10.0):
                if url.endswith("/agmarknet/commodities"):
                    return 200, json.dumps({
                        "output": {
                            "type": "success",
                            "data": [
                                {"commodity_id": 13, "commodity_name": "Soyabean"},
                                {"commodity_id": 49, "commodity_name": "Arhar (Tur/Red Gram)(Whole)"},
                            ],
                        }
                    })
                if url.endswith("/agmarknet/geographies"):
                    return 200, json.dumps({
                        "output": {
                            "type": "success",
                            "data": [
                                {"census_state_id": 27, "census_state_name": "Maharashtra", "census_district_id": 524, "census_district_name": "Latur"},
                                {"census_state_id": 27, "census_state_name": "Maharashtra", "census_district_id": 521, "census_district_name": "Pune"},
                            ],
                        }
                    })
                if url.endswith("/agmarknet/markets"):
                    # Simulate /markets hitting 429 — prices must STILL be preserved!
                    return 429, json.dumps({"message": "Too many requests"})
                if url.endswith("/agmarknet/prices"):
                    payload = json.loads(body.decode("utf-8"))
                    self.assertNotIn("district_id", payload)
                    if payload["commodity_id"] == 13:
                        return 200, json.dumps({
                            "output": {
                                "type": "success",
                                "data": [
                                    {"date": "2025-10-28T00:00:00.000Z", "commodity_id": 13, "census_state_id": 27, "census_district_id": 524, "market_id": 161, "min_price": 4400, "max_price": 4800, "modal_price": 4600},
                                    {"date": "2025-10-28T00:00:00.000Z", "commodity_id": 13, "census_state_id": 27, "census_district_id": 521, "market_id": 201, "min_price": 4500, "max_price": 4900, "modal_price": 4700},
                                ],
                            }
                        })
                    # Second commodity hits 429
                    return 429, json.dumps({"message": "Too many requests"})
                return 404, "{}"

            svc = MandiPriceService(db_path=db_path, transport=sw_transport)
            with patch.dict(os.environ, {"DATA_GOV_IN_API_KEY": "", "CEDA_AGMARKNET_API_KEY": "ceda-key"}, clear=False):
                res = svc.sync_maharashtra_mandi_prices(include_ceda_history=True, force_refresh=True)
                self.assertEqual(res["status"], "partial")
                self.assertEqual(res["records_upserted"], 2)
                self.assertIn("Latur", res["districts_updated"])
                self.assertIn("Pune", res["districts_updated"])


if __name__ == "__main__":
    unittest.main()
