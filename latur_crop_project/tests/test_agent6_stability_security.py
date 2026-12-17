"""Tests for Agent 6: Node/Python Production Startup, Process Resilience, DB Migrations & Security."""

import http.client
import json
import os
import signal
import sqlite3
import subprocess
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request

from latur_crop_project.api.main import RecommendationHandler, RecommendationHTTPServer
from latur_crop_project.config import PROJECT_ROOT
from latur_crop_project.db import (
    SCHEMA_VERSION,
    backup_database,
    check_db_health,
    get_connection,
    get_schema_version,
    migrate_database,
)
from latur_crop_project.init_db import ensure_database_initialized, seed_database


class Agent6StabilitySecurityTestCase(unittest.TestCase):
    def test_1_clean_init_partial_db_upsert_and_preserve_farmer_reports(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = os.path.join(tmp, "clean.db")
            info = ensure_database_initialized(db_path)
            self.assertFalse(info["existed"])
            self.assertTrue(info["seeded"])
            self.assertEqual(info["applied_migrations"], [1, 2, 3, 4])

            health = check_db_health(db_path)
            self.assertTrue(health["ok"])
            self.assertEqual(health["schema_version"], SCHEMA_VERSION)
            self.assertEqual(health["counts"]["crops"], 55)
            self.assertEqual(health["counts"]["regions"], 362)
            self.assertEqual(health["counts"]["soil_data"], 362)

            # Insert a farmer soil lab report + a live_api market row + record Ausa region_id
            conn = get_connection(db_path)
            ausa_id = conn.execute(
                "SELECT region_id FROM regions WHERE district='Latur' AND tehsil='Ausa'"
            ).fetchone()["region_id"]
            conn.execute(
                """
                INSERT INTO soil_lab_reports (region_id, profile_name, ph, ec, nitrogen)
                VALUES (?, 'Farmer Plot A', 6.9, 0.4, 300)
                """,
                (ausa_id,),
            )
            conn.execute(
                """
                INSERT INTO price_data
                (state, district, crop_id, market_name, observation_date, latest_date,
                 modal_price, data_source, provenance_type)
                VALUES ('Maharashtra', 'Latur', 'soybean', 'Latur APMC', '2099-01-01', '01/01/2099',
                        9999, 'Live Test Feed', 'live_api')
                ON CONFLICT(district, crop_id, market_name) DO UPDATE SET
                    observation_date = excluded.observation_date,
                    modal_price = excluded.modal_price,
                    provenance_type = excluded.provenance_type
                """
            )
            # Simulate partial reference state: wipe crops table & most soil_data rows while keeping farmer report
            conn.execute("DELETE FROM crops")
            conn.execute("DELETE FROM soil_data WHERE region_id != ?", (ausa_id,))
            conn.commit()
            conn.close()

            # ensure_database_initialized detects empty crops / partial soil_data, re-seeds via UPSERT, preserves farmer report & live price & region_id
            reinit = ensure_database_initialized(db_path)
            self.assertTrue(reinit["existed"])
            self.assertTrue(reinit["seeded"])

            # Re-running full seed_database also preserves farmer reports, region_ids, and live_api prices
            seed_database(db_path)
            conn = get_connection(db_path)
            try:
                self.assertEqual(conn.execute("SELECT COUNT(*) FROM crops").fetchone()[0], 55)
                self.assertEqual(conn.execute("SELECT COUNT(DISTINCT region_id) FROM soil_data").fetchone()[0], 362)
                reports = conn.execute("SELECT * FROM soil_lab_reports").fetchall()
                self.assertEqual(len(reports), 1)
                self.assertEqual(reports[0]["profile_name"], "Farmer Plot A")
                ausa_after = conn.execute(
                    "SELECT region_id FROM regions WHERE district='Latur' AND tehsil='Ausa'"
                ).fetchone()["region_id"]
                self.assertEqual(ausa_after, ausa_id)
                live_row = conn.execute(
                    "SELECT modal_price, provenance_type FROM price_data WHERE district='Latur' AND crop_id='soybean' AND market_name='Latur APMC'"
                ).fetchone()
                self.assertEqual(live_row["provenance_type"], "live_api")
                self.assertEqual(live_row["modal_price"], 9999.0)
            finally:
                conn.close()

    def test_2_existing_db_migration_preserves_data_and_creates_online_backup(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = os.path.join(tmp, "legacy_v0.db")
            conn = sqlite3.connect(db_path)
            conn.row_factory = sqlite3.Row
            # Legacy pre-migration soil_lab_reports without owner_token_hash or schema_migrations
            conn.executescript(
                """
                CREATE TABLE soil_lab_reports (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    region_id INTEGER,
                    profile_name TEXT,
                    ph REAL,
                    created_at TEXT DEFAULT CURRENT_TIMESTAMP
                );
                INSERT INTO soil_lab_reports (region_id, profile_name, ph)
                VALUES (1, 'Legacy Farmer Card', 7.2);
                """
            )
            conn.commit()
            self.assertEqual(get_schema_version(conn), 0)

            applied = migrate_database(conn)
            self.assertEqual(applied, [1, 2, 3, 4])
            self.assertEqual(get_schema_version(conn), SCHEMA_VERSION)
            cols = {r["name"] for r in conn.execute("PRAGMA table_info(soil_lab_reports)").fetchall()}
            self.assertIn("owner_token_hash", cols)
            self.assertIn("access_scope", cols)
            rows = conn.execute("SELECT * FROM soil_lab_reports").fetchall()
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["profile_name"], "Legacy Farmer Card")
            conn.close()

            backup_dir = os.path.join(tmp, "backups")
            bkp_file = backup_database(db_path, backup_dir=backup_dir)
            self.assertTrue(os.path.exists(bkp_file))
            b_conn = sqlite3.connect(bkp_file)
            b_rows = b_conn.execute("SELECT profile_name FROM soil_lab_reports").fetchall()
            b_conn.close()
            self.assertEqual(len(b_rows), 1)
            self.assertEqual(b_rows[0][0], "Legacy Farmer Card")

    def test_3_missing_database_returns_503_without_creating_empty_file_or_leaking_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            missing_db = os.path.join(tmp, "does_not_exist_999.db")
            server = RecommendationHTTPServer(("127.0.0.1", 0), RecommendationHandler, db_path=missing_db)
            port = server.server_address[1]
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                # 1. /api/health returns 503 degraded
                with self.assertRaises(urllib.error.HTTPError) as h_ctx:
                    urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health")
                self.assertEqual(h_ctx.exception.code, 503)
                h_body = h_ctx.exception.read().decode("utf-8")
                self.assertNotIn(missing_db, h_body)
                self.assertEqual(json.loads(h_body)["code"], "DATABASE_UNAVAILABLE")

                # 2. /api/recommendations returns 503 cleanly without creating an empty SQLite file
                req = urllib.request.Request(
                    f"http://127.0.0.1:{port}/api/recommendations",
                    data=json.dumps({"district": "Latur", "tehsil": "Ausa"}).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with self.assertRaises(urllib.error.HTTPError) as r_ctx:
                    urllib.request.urlopen(req)
                self.assertEqual(r_ctx.exception.code, 503)
                r_body = r_ctx.exception.read().decode("utf-8")
                self.assertNotIn(missing_db, r_body)
                self.assertNotIn("Traceback", r_body)
                self.assertFalse(os.path.exists(missing_db))
            finally:
                server.shutdown()
                server.server_close()

    def test_4_python_api_security_cors_limits_rate_limit_and_farmer_report_auth(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = os.path.join(tmp, "sec.db")
            seed_database(db_path)

            server = RecommendationHTTPServer(
                ("127.0.0.1", 0),
                RecommendationHandler,
                db_path=db_path,
                rate_limit_max=20,
            )
            port = server.server_address[1]
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                # 1. Disallowed CORS origin rejected on OPTIONS and never gets wildcard '*'
                conn_http = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                conn_http.request("OPTIONS", "/api/recommendations", headers={"Origin": "https://untrusted.example"})
                opt_resp = conn_http.getresponse()
                opt_resp.read()
                self.assertEqual(opt_resp.status, 403)
                self.assertNotEqual(opt_resp.getheader("Access-Control-Allow-Origin"), "*")

                # Allowed origin gets echoed cleanly
                conn_http.request("OPTIONS", "/api/recommendations", headers={"Origin": "http://localhost:3000"})
                ok_opt = conn_http.getresponse()
                ok_opt.read()
                self.assertEqual(ok_opt.status, 204)
                self.assertEqual(ok_opt.getheader("Access-Control-Allow-Origin"), "http://localhost:3000")

                # 2. Malformed JSON returns 400 INVALID_JSON
                conn_http.request(
                    "POST",
                    "/api/recommendations",
                    body=b"{not-valid-json",
                    headers={"Content-Type": "application/json"},
                )
                bad_json_resp = conn_http.getresponse()
                bad_json_body = json.loads(bad_json_resp.read().decode("utf-8"))
                self.assertEqual(bad_json_resp.status, 400)
                self.assertEqual(bad_json_body["code"], "INVALID_JSON")

                # 3. Oversized body (>256KB) returns 413 PAYLOAD_TOO_LARGE
                big_payload = b'{"pad":"' + (b"x" * (270 * 1024)) + b'"}'
                conn_http.request(
                    "POST",
                    "/api/recommendations",
                    body=big_payload,
                    headers={"Content-Type": "application/json"},
                )
                big_resp = conn_http.getresponse()
                big_body = json.loads(big_resp.read().decode("utf-8"))
                self.assertEqual(big_resp.status, 413)
                self.assertEqual(big_body["code"], "PAYLOAD_TOO_LARGE")
                conn_http.close()
                conn_http = http.client.HTTPConnection("127.0.0.1", port, timeout=5)

                # 4. Unauthenticated GET /api/soil-reports rejected with 401 UNAUTHORIZED
                conn_http.request("GET", "/api/soil-reports")
                unauth_resp = conn_http.getresponse()
                unauth_body = json.loads(unauth_resp.read().decode("utf-8"))
                self.assertEqual(unauth_resp.status, 401)
                self.assertEqual(unauth_body["code"], "UNAUTHORIZED")

                # 5. Farmer A saves report -> gets scoped access_token; Farmer B cannot read or delete Farmer A's report
                conn_http.request(
                    "POST",
                    "/api/soil-gap",
                    body=json.dumps({
                        "district": "Latur",
                        "tehsil": "Ausa",
                        "save": True,
                        "profile_name": "Plot Alpha",
                        "soil_lab_data": {"ph": 7.1, "ec": 0.4},
                    }).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                )
                save_resp = conn_http.getresponse()
                save_data = json.loads(save_resp.read().decode("utf-8"))
                self.assertEqual(save_resp.status, 200)
                report_id = save_data["saved_report_id"]
                token_a = save_data["access_token"]
                self.assertTrue(token_a)

                # Farmer A reads their reports
                conn_http.request("GET", "/api/soil-reports", headers={"Authorization": f"Bearer {token_a}"})
                list_a = conn_http.getresponse()
                list_a_data = json.loads(list_a.read().decode("utf-8"))
                self.assertEqual(list_a.status, 200)
                self.assertEqual(len(list_a_data["reports"]), 1)
                self.assertEqual(list_a_data["reports"][0]["id"], report_id)
                self.assertNotIn("owner_token_hash", list_a_data["reports"][0])

                # Farmer B obtains session token -> cannot see Farmer A's list and gets 403 on direct ID access/delete
                conn_http.request("POST", "/api/auth/farmer-session", body=b"{}", headers={"Content-Type": "application/json"})
                sess_b = json.loads(conn_http.getresponse().read().decode("utf-8"))
                token_b = sess_b["token"]

                conn_http.request("GET", "/api/soil-reports", headers={"Authorization": f"Bearer {token_b}"})
                list_b_data = json.loads(conn_http.getresponse().read().decode("utf-8"))
                self.assertEqual(list_b_data["reports"], [])

                conn_http.request("GET", f"/api/soil-reports/{report_id}", headers={"Authorization": f"Bearer {token_b}"})
                forbid_get = conn_http.getresponse()
                forbid_get.read()
                self.assertEqual(forbid_get.status, 403)

                conn_http.request("DELETE", f"/api/soil-reports/{report_id}", headers={"Authorization": f"Bearer {token_b}"})
                forbid_del = conn_http.getresponse()
                forbid_del.read()
                self.assertEqual(forbid_del.status, 403)
                conn_http.close()
            finally:
                server.shutdown()
                server.server_close()

        # 6. Verify strict rate limiter returns 429 RATE_LIMITED with Retry-After
        with tempfile.TemporaryDirectory() as tmp:
            db_rl = os.path.join(tmp, "rl.db")
            seed_database(db_rl)
            rl_server = RecommendationHTTPServer(("127.0.0.1", 0), RecommendationHandler, db_path=db_rl, rate_limit_max=2)
            rl_port = rl_server.server_address[1]
            rl_thread = threading.Thread(target=rl_server.serve_forever, daemon=True)
            rl_thread.start()
            try:
                for _ in range(2):
                    with urllib.request.urlopen(f"http://127.0.0.1:{rl_port}/api/health") as r:
                        self.assertEqual(r.status, 200)
                with self.assertRaises(urllib.error.HTTPError) as rl_ctx:
                    urllib.request.urlopen(f"http://127.0.0.1:{rl_port}/api/health")
                self.assertEqual(rl_ctx.exception.code, 429)
                self.assertIsNotNone(rl_ctx.exception.headers.get("Retry-After"))
            finally:
                rl_server.shutdown()
                rl_server.server_close()

    def test_5_node_production_startup_and_python_failure_handling(self):
        dist_index = os.path.join(PROJECT_ROOT, "dist", "index.html")
        self.assertTrue(os.path.exists(dist_index), "dist/index.html must exist (run npm run build)")

        # Find two unused ephemeral ports
        import socket
        def free_port() -> int:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                s.bind(("127.0.0.1", 0))
                return s.getsockname()[1]

        # A. Production startup: `node server.ts` with NODE_ENV=production
        with tempfile.TemporaryDirectory() as tmp:
            prod_db = os.path.join(tmp, "prod_test.db")
            seed_database(prod_db)
            node_port = free_port()
            py_port = free_port()
            env = {
                **os.environ,
                "NODE_ENV": "production",
                "PORT": str(node_port),
                "PYTHON_API_PORT": str(py_port),
                "DB_PATH": prod_db,
                "MAX_REQUEST_BODY_BYTES": "Not used",
                "RATE_LIMIT_WINDOW_MS": "Not used",
                "RATE_LIMIT_MAX": "Not used",
                "RATE_LIMIT_WRITE_MAX": "Not used",
                "PYTHON_API_RATE_LIMIT": "Not used",
                "RATE_LIMIT_WINDOW_SEC": "Leave unset",
                "PYTHON_BIN": "Not used",
                "ALLOWED_ORIGINS": "Leave unset",
                "APP_URL": "Not used",
                "SESSION_SECRET": "Not used",
                "ADMIN_API_TOKEN": "Not used",
                "MANDI_PRICE_STALE_DAYS": "Not used",
                "MANDI_API_CACHE_TTL_MINUTES": "Not used",
            }
            proc = subprocess.Popen(
                ["node", "server.ts"],
                cwd=PROJECT_ROOT,
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
            try:
                ready = False
                for _ in range(40):
                    if proc.poll() is not None:
                        break
                    try:
                        with urllib.request.urlopen(f"http://127.0.0.1:{node_port}/api/health", timeout=1) as r:
                            if r.status == 200:
                                ready = True
                                break
                    except Exception:
                        time.sleep(0.25)
                self.assertTrue(ready, "Production `node server.ts` failed to become healthy")

                # Serves static built SPA at /
                with urllib.request.urlopen(f"http://127.0.0.1:{node_port}/", timeout=2) as html_resp:
                    self.assertEqual(html_resp.status, 200)
                    self.assertIn("<!doctype html", html_resp.read().decode("utf-8").lower())

                # Express rejects malformed JSON cleanly with 400 INVALID_JSON
                c = http.client.HTTPConnection("127.0.0.1", node_port, timeout=3)
                c.request("POST", "/api/recommendations", body=b"{bad", headers={"Content-Type": "application/json"})
                r_bad = c.getresponse()
                r_bad_body = json.loads(r_bad.read().decode("utf-8"))
                self.assertEqual(r_bad.status, 400)
                self.assertEqual(r_bad_body["code"], "INVALID_JSON")

                # Express rejects disallowed CORS origin cleanly with 403 CORS_FORBIDDEN
                c.request("GET", "/api/health", headers={"Origin": "https://attacker.invalid"})
                r_cors = c.getresponse()
                r_cors.read()
                self.assertEqual(r_cors.status, 403)
                c.close()
            finally:
                proc.send_signal(signal.SIGTERM)
                proc.wait(timeout=8)
                if proc.stdout:
                    proc.stdout.close()
                if proc.stderr:
                    proc.stderr.close()

        # B. Python spawn failure: Node handles missing PYTHON_BIN gracefully and returns HTTP 503
        node_fail_port = free_port()
        py_fail_port = free_port()
        fail_env = {
            **os.environ,
            "NODE_ENV": "production",
            "PORT": str(node_fail_port),
            "PYTHON_API_PORT": str(py_fail_port),
            "PYTHON_BIN": "/nonexistent/python_binary_for_test",
        }
        fail_proc = subprocess.Popen(
            ["node", "server.ts"],
            cwd=PROJECT_ROOT,
            env=fail_env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        try:
            express_up = False
            for _ in range(45):
                if fail_proc.poll() is not None:
                    break
                try:
                    with urllib.request.urlopen(f"http://127.0.0.1:{node_fail_port}/", timeout=1) as r:
                        if r.status == 200:
                            express_up = True
                            break
                except Exception:
                    time.sleep(0.3)
            self.assertTrue(express_up, "Express failed to start when Python binary was unavailable")

            # Proxy endpoint must communicate Python failure cleanly as HTTP 503 without leaking paths
            c2 = http.client.HTTPConnection("127.0.0.1", node_fail_port, timeout=3)
            c2.request(
                "POST",
                "/api/recommendations",
                body=json.dumps({"district": "Latur", "tehsil": "Ausa"}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
            )
            r_unavail = c2.getresponse()
            body_unavail = r_unavail.read().decode("utf-8")
            c2.close()
            self.assertEqual(r_unavail.status, 503)
            parsed_unavail = json.loads(body_unavail)
            self.assertEqual(parsed_unavail["code"], "BACKEND_UNAVAILABLE")
            self.assertNotIn("python_binary_for_test", body_unavail)
        finally:
            fail_proc.send_signal(signal.SIGTERM)
            fail_proc.wait(timeout=8)
            if fail_proc.stdout:
                fail_proc.stdout.close()
            if fail_proc.stderr:
                fail_proc.stderr.close()

    def test_6_farmer_account_register_login_and_session_ownership(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = os.path.join(tmp, "auth_test.db")
            seed_database(db_path)

            server = RecommendationHTTPServer(
                ("127.0.0.1", 0),
                RecommendationHandler,
                db_path=db_path,
                rate_limit_max=50,
            )
            port = server.server_address[1]
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                conn_http = http.client.HTTPConnection("127.0.0.1", port, timeout=5)

                # 1. Register new farmer
                conn_http.request(
                    "POST",
                    "/api/auth/register",
                    body=json.dumps({
                        "fullName": "Ramesh Deshmukh",
                        "phone": "9876543210",
                        "pin": "4321",
                        "confirmPin": "4321",
                        "district": "Latur",
                    }).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                )
                reg_resp = conn_http.getresponse()
                reg_data = json.loads(reg_resp.read().decode("utf-8"))
                self.assertEqual(reg_resp.status, 201)
                self.assertTrue(reg_data["token"].startswith("pm1."))
                self.assertEqual(reg_data["farmer"]["fullName"], "Ramesh Deshmukh")
                self.assertEqual(reg_data["farmer"]["phoneMasked"], "******3210")

                # Duplicate phone returns 409
                conn_http.request(
                    "POST",
                    "/api/auth/register",
                    body=json.dumps({
                        "fullName": "Other Farmer",
                        "phone": "9876543210",
                        "pin": "9999",
                        "confirmPin": "9999",
                    }).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                )
                dup_resp = conn_http.getresponse()
                dup_resp.read()
                self.assertEqual(dup_resp.status, 409)

                # 2. Save a soil report using registration token
                token_reg = reg_data["token"]
                conn_http.request(
                    "POST",
                    "/api/soil-gap",
                    body=json.dumps({
                        "district": "Latur",
                        "tehsil": "Ausa",
                        "save": True,
                        "profile_name": "Ramesh Plot 1",
                        "soil_lab_data": {"ph": 7.0, "ec": 0.45},
                    }).encode("utf-8"),
                    headers={"Content-Type": "application/json", "Authorization": f"Bearer {token_reg}"},
                )
                save_resp = conn_http.getresponse()
                save_data = json.loads(save_resp.read().decode("utf-8"))
                self.assertEqual(save_resp.status, 200)
                report_id = save_data["saved_report_id"]

                # 3. Wrong PIN rejected with 401
                conn_http.request(
                    "POST",
                    "/api/auth/login",
                    body=json.dumps({"phone": "9876543210", "pin": "0000"}).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                )
                bad_login = conn_http.getresponse()
                bad_login.read()
                self.assertEqual(bad_login.status, 401)

                # 4. Correct PIN returns fresh signed token and preserves soil report access
                conn_http.request(
                    "POST",
                    "/api/auth/login",
                    body=json.dumps({"phone": "9876543210", "pin": "4321"}).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                )
                ok_login = conn_http.getresponse()
                ok_login_data = json.loads(ok_login.read().decode("utf-8"))
                self.assertEqual(ok_login.status, 200)
                token_login = ok_login_data["token"]

                # /api/auth/me works with valid token and rejects tampered token
                conn_http.request("GET", "/api/auth/me", headers={"Authorization": f"Bearer {token_login}"})
                me_resp = conn_http.getresponse()
                me_data = json.loads(me_resp.read().decode("utf-8"))
                self.assertEqual(me_resp.status, 200)
                self.assertTrue(me_data["authenticated"])
                self.assertEqual(me_data["farmer"]["fullName"], "Ramesh Deshmukh")

                conn_http.request("GET", "/api/auth/me", headers={"Authorization": f"Bearer {token_login}tampered"})
                bad_me = conn_http.getresponse()
                bad_me.read()
                self.assertEqual(bad_me.status, 401)

                # Saved report from previous session is still accessible after fresh login
                conn_http.request("GET", "/api/soil-reports", headers={"Authorization": f"Bearer {token_login}"})
                rep_resp = conn_http.getresponse()
                rep_data = json.loads(rep_resp.read().decode("utf-8"))
                self.assertEqual(rep_resp.status, 200)
                self.assertEqual(len(rep_data["reports"]), 1)
                self.assertEqual(rep_data["reports"][0]["id"], report_id)
                conn_http.close()
            finally:
                server.shutdown()
                server.server_close()


if __name__ == "__main__":
    unittest.main()
