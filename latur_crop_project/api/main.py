"""Stdlib ThreadingHTTPServer exposing the Hybrid Crop Recommendation Engine API."""

import argparse
import base64
from collections import defaultdict, deque
from datetime import datetime, timezone
import hashlib
import hmac
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
import re
import secrets
import sqlite3
import threading
import time
from typing import Any, Deque, Dict, Optional, Set
from urllib.parse import parse_qs, unquote, urlparse

from ..config import DB_PATH
from ..db import check_db_health, ensure_farmer_accounts_table, get_connection
from ..init_db import ensure_database_initialized
from ..recommendation_engine.agri_api import (
    AgriDataSyncService,
    load_stored_climate_for_region,
    start_background_sync_scheduler,
)
from ..recommendation_engine.hybrid_engine import (
    HybridRecommendationEngine,
    LocationValidationError,
    normalize_location_name,
)
from ..recommendation_engine.mandi_api import (
    MandiPriceService,
    classify_record_origin,
    compute_record_freshness,
    parse_market_date,
)
from ..recommendation_engine.market_scoring import (
    _aggregate_modal_prices,
    _deduplicate_price_rows,
    compute_historical_price_trend,
    score_market,
)
from ..recommendation_engine.soil_scoring import (
    analyze_soil_health_gap,
    normalize_soil_record,
    validate_soil_lab_inputs,
)
from .schemas import parse_recommendation_request

def _env_str(name: str) -> str:
    val = (os.environ.get(name) or "").strip()
    if not val or val.lower() in ("not used", "leave unset"):
        return ""
    return val


def _env_int(name: str, default: int, min_val: int = 0) -> int:
    raw = _env_str(name)
    if not raw:
        return default
    try:
        parsed = int(raw)
        return parsed if parsed >= min_val else default
    except ValueError:
        return default


MAX_REQUEST_BODY_BYTES = _env_int("MAX_REQUEST_BODY_BYTES", 256 * 1024, min_val=1024)
DEFAULT_RATE_LIMIT_MAX = _env_int("PYTHON_API_RATE_LIMIT", 240, min_val=0)
DEFAULT_RATE_LIMIT_WINDOW_SEC = _env_int("RATE_LIMIT_WINDOW_SEC", 60, min_val=1)


class PayloadTooLargeError(ValueError):
    """Raised when an HTTP request body exceeds MAX_REQUEST_BODY_BYTES."""


def _build_allowed_origins() -> Set[str]:
    origins: Set[str] = {
        "http://localhost:3000",
        "http://127.0.0.1:3000",
    }
    port = _env_str("PORT")
    if port and port.isdigit():
        origins.add(f"http://localhost:{port}")
        origins.add(f"http://127.0.0.1:{port}")
    app_url = _env_str("APP_URL").rstrip("/")
    if app_url:
        origins.add(app_url)
    extra = _env_str("ALLOWED_ORIGINS")
    for item in extra.split(","):
        cleaned = item.strip().rstrip("/")
        if cleaned and cleaned.lower() not in ("not used", "leave unset"):
            origins.add(cleaned)
    return origins


class SlidingWindowRateLimiter:
    def __init__(self, max_requests: int = DEFAULT_RATE_LIMIT_MAX, window_sec: int = DEFAULT_RATE_LIMIT_WINDOW_SEC):
        self.max_requests = max_requests
        self.window_sec = max(1, window_sec)
        self._hits: Dict[str, Deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def allow(self, key: str) -> tuple[bool, int]:
        if self.max_requests <= 0:
            return True, 0
        now = time.monotonic()
        cutoff = now - self.window_sec
        with self._lock:
            q = self._hits[key]
            while q and q[0] <= cutoff:
                q.popleft()
            if len(q) >= self.max_requests:
                retry_after = max(1, int(self.window_sec - (now - q[0])) + 1)
                return False, retry_after
            q.append(now)
            return True, 0


class RecommendationHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True

    def __init__(
        self,
        server_address,
        RequestHandlerClass,
        db_path: str = DB_PATH,
        mandi_service: Optional[MandiPriceService] = None,
        rate_limit_max: Optional[int] = None,
        rate_limit_window_sec: int = DEFAULT_RATE_LIMIT_WINDOW_SEC,
        allowed_origins: Optional[Set[str]] = None,
    ):
        self.db_path = db_path
        self.engine = HybridRecommendationEngine(db_path=db_path)
        self.mandi_service = mandi_service or MandiPriceService(db_path=db_path)
        self.agri_sync = AgriDataSyncService(
            db_path=db_path,
            mandi_transport=getattr(self.mandi_service, "transport", None),
        )
        env_secret = _env_str("SESSION_SECRET").encode("utf-8")
        self.token_secret = env_secret if env_secret else secrets.token_bytes(32)
        self.allowed_origins = allowed_origins if allowed_origins is not None else _build_allowed_origins()
        self.rate_limiter = SlidingWindowRateLimiter(
            max_requests=DEFAULT_RATE_LIMIT_MAX if rate_limit_max is None else rate_limit_max,
            window_sec=rate_limit_window_sec,
        )
        super().__init__(server_address, RequestHandlerClass)

    def issue_farmer_account_token(self, farmer_id: int, ttl_seconds: int = 86400 * 7) -> str:
        payload = json.dumps(
            {"v": 1, "uid": int(farmer_id), "exp": int(time.time()) + int(ttl_seconds)},
            separators=(",", ":"),
        ).encode("utf-8")
        payload_b64 = base64.urlsafe_b64encode(payload).rstrip(b"=").decode("ascii")
        sig = hmac.new(self.token_secret, payload_b64.encode("ascii"), hashlib.sha256).digest()
        sig_b64 = base64.urlsafe_b64encode(sig).rstrip(b"=").decode("ascii")
        return f"pm1.{payload_b64}.{sig_b64}"

    def verify_farmer_account_token(self, raw_token: Optional[str]) -> Optional[Dict[str, Any]]:
        if not raw_token or not isinstance(raw_token, str) or not raw_token.startswith("pm1."):
            return None
        parts = raw_token.split(".")
        if len(parts) != 3:
            return None
        _, payload_b64, sig_b64 = parts
        expected_sig = hmac.new(self.token_secret, payload_b64.encode("ascii"), hashlib.sha256).digest()
        expected_b64 = base64.urlsafe_b64encode(expected_sig).rstrip(b"=").decode("ascii")
        if not hmac.compare_digest(sig_b64, expected_b64):
            return None
        try:
            padded = payload_b64 + "=" * (-len(payload_b64) % 4)
            claims = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8"))
        except Exception:
            return None
        if not isinstance(claims, dict) or claims.get("v") != 1:
            return None
        uid = claims.get("uid")
        exp = claims.get("exp")
        if not isinstance(uid, int) or uid <= 0 or not isinstance(exp, int) or exp < int(time.time()):
            return None
        return claims

    def hash_farmer_token(self, raw_token: str) -> str:
        if raw_token.startswith("pm1."):
            claims = self.verify_farmer_account_token(raw_token)
            if claims:
                subject = f"farmer:{claims['uid']}".encode("utf-8")
                return hmac.new(self.token_secret, subject, hashlib.sha256).hexdigest()
        return hmac.new(self.token_secret, raw_token.encode("utf-8"), hashlib.sha256).hexdigest()


_DUMMY_SCRYPT_SALT = b"peekmitra_timing"


def _normalize_phone(raw: Any) -> Optional[str]:
    if not isinstance(raw, str):
        return None
    digits = re.sub(r"\D+", "", raw.strip())
    if len(digits) == 12 and digits.startswith("91"):
        digits = digits[2:]
    elif len(digits) == 11 and digits.startswith("0"):
        digits = digits[1:]
    if len(digits) != 10 or digits[0] not in "6789":
        return None
    return digits


def _mask_phone(phone: str) -> str:
    if len(phone) >= 4:
        return f"******{phone[-4:]}"
    return "****"


def _validate_pin(raw: Any) -> Optional[str]:
    if not isinstance(raw, str):
        return None
    pin = raw.strip()
    if len(pin) < 4 or len(pin) > 20 or any(ch.isspace() for ch in pin):
        return None
    return pin


def _hash_pin(pin: str) -> str:
    salt = secrets.token_bytes(16)
    dk = hashlib.scrypt(pin.encode("utf-8"), salt=salt, n=16384, r=8, p=1, dklen=32)
    return f"scrypt${salt.hex()}${dk.hex()}"


def _verify_pin(pin: str, stored_hash: Optional[str]) -> bool:
    if not stored_hash or not isinstance(stored_hash, str):
        hashlib.scrypt(pin.encode("utf-8"), salt=_DUMMY_SCRYPT_SALT, n=16384, r=8, p=1, dklen=32)
        return False
    parts = stored_hash.split("$")
    if len(parts) != 3 or parts[0] != "scrypt":
        hashlib.scrypt(pin.encode("utf-8"), salt=_DUMMY_SCRYPT_SALT, n=16384, r=8, p=1, dklen=32)
        return False
    try:
        salt = bytes.fromhex(parts[1])
        expected = bytes.fromhex(parts[2])
    except ValueError:
        return False
    derived = hashlib.scrypt(pin.encode("utf-8"), salt=salt, n=16384, r=8, p=1, dklen=32)
    return hmac.compare_digest(derived, expected)


class RecommendationHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, format: str, *args: Any) -> None:
        # Suppress default stderr logging to avoid leaking query parameters or tokens
        return

    def _is_origin_allowed(self, origin: Optional[str]) -> bool:
        if not origin:
            return False
        norm = origin.strip().rstrip("/")
        if norm in self.server.allowed_origins:
            return True
        # Allow same-host origin when proxied from the frontend host
        host = (self.headers.get("X-Forwarded-Host") or self.headers.get("Host") or "").strip()
        if host and norm in (f"https://{host}", f"http://{host}"):
            return True
        return False

    def _send_cors_headers(self) -> None:
        origin = self.headers.get("Origin")
        if origin and self._is_origin_allowed(origin):
            self.send_header("Access-Control-Allow-Origin", origin.strip().rstrip("/"))
            self.send_header("Vary", "Origin")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, DELETE, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type, Authorization, X-Farmer-Token")

    def _send_json(self, status: int, data: Any, extra_headers: Optional[Dict[str, str]] = None) -> None:
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self._send_cors_headers()
        if extra_headers:
            for k, v in extra_headers.items():
                self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _check_rate_limit(self) -> bool:
        fwd = (self.headers.get("X-Forwarded-For") or "").split(",")[0].strip()
        client_ip = fwd or (self.client_address[0] if self.client_address else "unknown")
        allowed, retry_after = self.server.rate_limiter.allow(client_ip)
        if not allowed:
            self._send_json(
                HTTPStatus.TOO_MANY_REQUESTS,
                {"error": "Too many requests, please try again later", "code": "RATE_LIMITED"},
                extra_headers={"Retry-After": str(retry_after)},
            )
            return False
        return True

    def _extract_auth_token(self) -> Optional[str]:
        tok: Optional[str] = None
        auth_hdr = (self.headers.get("Authorization") or "").strip()
        if auth_hdr.lower().startswith("bearer "):
            cand = auth_hdr[7:].strip()
            if 16 <= len(cand) <= 256:
                tok = cand
        if tok is None:
            x_tok = (self.headers.get("X-Farmer-Token") or "").strip()
            if 16 <= len(x_tok) <= 256:
                tok = x_tok
        if tok and tok.startswith("pm1.") and not self.server.verify_farmer_account_token(tok):
            return None
        return tok

    def _is_admin_token(self, token: Optional[str]) -> bool:
        configured = _env_str("ADMIN_API_TOKEN")
        if not configured or not token:
            return False
        return hmac.compare_digest(token, configured)

    @staticmethod
    def _resolve_valid_district(conn: sqlite3.Connection, raw_district: Any) -> Optional[str]:
        norm = normalize_location_name(raw_district)
        if not norm or len(norm) > 100:
            return None
        row = conn.execute(
            "SELECT district FROM regions WHERE LOWER(district) = LOWER(?) LIMIT 1",
            (norm,),
        ).fetchone()
        return str(row["district"]) if row else None

    def _read_json_body(self) -> Optional[Dict[str, Any]]:
        raw_len = self.headers.get("Content-Length")
        if raw_len is None:
            return {}
        try:
            length = int(raw_len)
        except ValueError as exc:
            raise ValueError("Invalid Content-Length header") from exc
        if length < 0:
            raise ValueError("Invalid Content-Length header")
        if length > MAX_REQUEST_BODY_BYTES:
            raise PayloadTooLargeError("Request body exceeds maximum allowed size")
        if length == 0:
            return {}
        raw_bytes = self.rfile.read(length)
        if len(raw_bytes) > MAX_REQUEST_BODY_BYTES:
            raise PayloadTooLargeError("Request body exceeds maximum allowed size")
        return json.loads(raw_bytes.decode("utf-8"))

    def do_OPTIONS(self) -> None:
        origin = self.headers.get("Origin")
        if origin and not self._is_origin_allowed(origin):
            self._send_json(
                HTTPStatus.FORBIDDEN,
                {"error": "Origin not allowed", "code": "CORS_FORBIDDEN"},
            )
            return
        self.send_response(HTTPStatus.NO_CONTENT)
        self._send_cors_headers()
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self) -> None:
        if not self._check_rate_limit():
            return
        try:
            self._handle_get()
        except (FileNotFoundError, sqlite3.Error):
            self._send_json(
                HTTPStatus.SERVICE_UNAVAILABLE,
                {"error": "Database is unavailable or uninitialized", "code": "DATABASE_UNAVAILABLE"},
            )
        except Exception:
            self._send_json(
                HTTPStatus.INTERNAL_SERVER_ERROR,
                {"error": "Internal server error", "code": "INTERNAL_ERROR"},
            )

    def do_DELETE(self) -> None:
        if not self._check_rate_limit():
            return
        try:
            self._handle_delete()
        except (FileNotFoundError, sqlite3.Error):
            self._send_json(
                HTTPStatus.SERVICE_UNAVAILABLE,
                {"error": "Database is unavailable or uninitialized", "code": "DATABASE_UNAVAILABLE"},
            )
        except Exception:
            self._send_json(
                HTTPStatus.INTERNAL_SERVER_ERROR,
                {"error": "Internal server error", "code": "INTERNAL_ERROR"},
            )

    def _handle_delete(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path.rstrip("/")
        if path.startswith("/api/soil-reports/"):
            id_part = path[len("/api/soil-reports/"):]
            if not id_part.isdigit():
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Invalid report id", "code": "VALIDATION_ERROR"})
                return
            token = self._extract_auth_token()
            if not token:
                self._send_json(
                    HTTPStatus.UNAUTHORIZED,
                    {"error": "Authentication required to delete soil reports", "code": "UNAUTHORIZED"},
                )
                return
            report_id = int(id_part)
            conn = get_connection(self.server.db_path, require_existing=True)
            try:
                row = conn.execute(
                    "SELECT id, owner_token_hash FROM soil_lab_reports WHERE id = ?",
                    (report_id,),
                ).fetchone()
                if not row:
                    self._send_json(HTTPStatus.NOT_FOUND, {"error": "Soil report not found", "code": "NOT_FOUND"})
                    return
                owner_hash = row["owner_token_hash"]
                caller_hash = self.server.hash_farmer_token(token)
                if not self._is_admin_token(token) and (not owner_hash or not hmac.compare_digest(owner_hash, caller_hash)):
                    self._send_json(
                        HTTPStatus.FORBIDDEN,
                        {"error": "Forbidden: you do not own this soil report", "code": "FORBIDDEN"},
                    )
                    return
                conn.execute("DELETE FROM soil_lab_reports WHERE id = ?", (report_id,))
                conn.commit()
            finally:
                conn.close()
            self._send_json(HTTPStatus.OK, {"deleted": True, "id": report_id})
            return

        self._send_json(HTTPStatus.NOT_FOUND, {"error": "Endpoint not found", "code": "NOT_FOUND"})

    def _handle_get(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path.rstrip("/")

        if path == "/api/health":
            health = check_db_health(self.server.db_path)
            if not health.get("ok"):
                self._send_json(
                    HTTPStatus.SERVICE_UNAVAILABLE,
                    {
                        "status": "degraded",
                        "engine": "hybrid_python_v1",
                        "code": "DATABASE_UNAVAILABLE",
                        "reason": health.get("reason", "unavailable"),
                    },
                )
                return
            self._send_json(
                HTTPStatus.OK,
                {
                    "status": "ok",
                    "engine": "hybrid_python_v1",
                    "schema_version": health.get("schema_version"),
                    "counts": health.get("counts"),
                },
            )
            return

        if path == "/api/auth/me":
            token = self._extract_auth_token()
            if not token:
                self._send_json(HTTPStatus.UNAUTHORIZED, {"error": "Authentication required", "code": "UNAUTHORIZED"})
                return
            if self._is_admin_token(token):
                self._send_json(
                    HTTPStatus.OK,
                    {
                        "authenticated": True,
                        "role": "admin",
                        "farmer": {"id": 0, "fullName": "Administrator", "phoneMasked": "Admin", "district": "Latur"},
                    },
                )
                return
            claims = self.server.verify_farmer_account_token(token)
            if not claims:
                self._send_json(HTTPStatus.UNAUTHORIZED, {"error": "Invalid or expired session", "code": "UNAUTHORIZED"})
                return
            conn = get_connection(self.server.db_path, require_existing=True)
            try:
                ensure_farmer_accounts_table(conn)
                row = conn.execute(
                    "SELECT id, phone, full_name, district FROM farmer_accounts WHERE id = ?",
                    (claims["uid"],),
                ).fetchone()
            finally:
                conn.close()
            if not row:
                self._send_json(HTTPStatus.UNAUTHORIZED, {"error": "Account not found", "code": "UNAUTHORIZED"})
                return
            self._send_json(
                HTTPStatus.OK,
                {
                    "authenticated": True,
                    "role": "farmer",
                    "farmer": {
                        "id": row["id"],
                        "fullName": row["full_name"],
                        "phoneMasked": _mask_phone(row["phone"]),
                        "district": row["district"] or "Latur",
                    },
                },
            )
            return

        if path == "/api/regions":
            conn = get_connection(self.server.db_path, require_existing=True)
            try:
                rows = conn.execute(
                    """
                    SELECT r.region_id, r.division, r.district, r.tehsil, r.latitude, r.longitude,
                           s.ph, s.ec, s.ec_unit, s.organic_carbon, s.nitrogen, s.phosphorus, s.potassium,
                           s.soil_texture, s.measurement_date, s.data_source
                    FROM regions r
                    LEFT JOIN soil_data s ON s.id = (
                        SELECT id FROM soil_data
                        WHERE region_id = r.region_id
                        ORDER BY is_measured DESC, measurement_date DESC, id DESC
                        LIMIT 1
                    )
                    ORDER BY r.district, r.tehsil
                    """
                ).fetchall()
                regions = [dict(r) for r in rows]
            finally:
                conn.close()
            self._send_json(HTTPStatus.OK, {"regions": regions})
            return

        if path == "/api/crops":
            conn = get_connection(self.server.db_path, require_existing=True)
            try:
                rows = conn.execute("SELECT * FROM crops ORDER BY crop_id ASC").fetchall()
                crops_out = []
                for r in rows:
                    crops_out.append({
                        "id": r["crop_id"],
                        "cropId": r["crop_id"],
                        "name_en": r["name_en"],
                        "name_mr": r["name_mr"],
                        "category": r["category"],
                        "icon": r["icon"],
                        "image": r["image"],
                        "seasonType": r["season"],
                        "waterNeed": r["water_need"],
                        "sowingMonths": json.loads(r["sowing_months_json"] or "[6, 7]"),
                        "durationDays": r["duration_days"],
                        "yieldPerAcreMin": r["yield_per_acre_min"],
                        "yieldPerAcreMax": r["yield_per_acre_max"],
                        "yieldUnit_en": r["yield_unit_en"],
                        "yieldUnit_mr": r["yield_unit_mr"],
                        "sowingCostMin": r["sowing_cost_min"],
                        "sowingCostMax": r["sowing_cost_max"],
                        "maintCostMin": r["maint_cost_min"],
                        "maintCostMax": r["maint_cost_max"],
                        "totalCostMin": r["total_cost_min"],
                        "totalCostMax": r["total_cost_max"],
                        "mspPrice": r["msp_price"],
                        "mandiPriceAvg": r["mandi_price_avg"],
                        "sowingPeriod_en": r["sowing_period_en"],
                        "sowingPeriod_mr": r["sowing_period_mr"],
                        "harvestPeriod_en": r["harvest_period_en"],
                        "harvestPeriod_mr": r["harvest_period_mr"],
                        "peakArrival_en": r["peak_arrival_en"],
                        "peakArrival_mr": r["peak_arrival_mr"],
                        "agronomy": json.loads(r["agronomy_json"] or "{}"),
                        "advice_en": r["advice_en"],
                        "advice_mr": r["advice_mr"],
                        "audioText_mr": r["audio_text_mr"],
                    })
            finally:
                conn.close()
            self._send_json(HTTPStatus.OK, {"crops": crops_out, "count": len(crops_out)})
            return

        if path == "/api/weather":
            qs = parse_qs(parsed.query)
            raw_district = (qs.get("district") or [None])[0]
            if not raw_district or not str(raw_district).strip():
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "district query parameter is required", "code": "VALIDATION_ERROR"})
                return
            tehsil_param = (qs.get("tehsil") or [""])[0] or ""
            conn = get_connection(self.server.db_path, require_existing=True)
            try:
                district = self._resolve_valid_district(conn, raw_district)
                if not district:
                    self._send_json(
                        HTTPStatus.BAD_REQUEST,
                        {"error": f"Unknown or invalid district '{normalize_location_name(raw_district)}'", "code": "INVALID_LOCATION"},
                    )
                    return
                climate_data = load_stored_climate_for_region(conn, {"district": district, "tehsil": tehsil_param})
                daily_rows = [
                    dict(r)
                    for r in conn.execute(
                        """
                        SELECT observation_date, temp_min, temp_max, precip_mm, data_source, retrieved_at
                        FROM weather_observations
                        WHERE LOWER(district) = LOWER(?)
                        ORDER BY observation_date DESC
                        LIMIT 30
                        """,
                        (district,),
                    ).fetchall()
                ]
            finally:
                conn.close()
            self._send_json(
                HTTPStatus.OK,
                {
                    "district": district,
                    "tehsil": tehsil_param or None,
                    "available": bool(climate_data or daily_rows),
                    "climate": climate_data,
                    "recentDaily": daily_rows,
                },
            )
            return

        if path == "/api/sync/status":
            self._send_json(HTTPStatus.OK, self.server.agri_sync.get_sync_status())
            return

        if path == "/api/market/overview":
            self._send_json(HTTPStatus.OK, self.server.mandi_service.get_maharashtra_market_overview())
            return

        if path == "/api/market/markets":
            qs = parse_qs(parsed.query)
            raw_district = (qs.get("district") or [None])[0]
            if not raw_district or not str(raw_district).strip():
                self._send_json(
                    HTTPStatus.BAD_REQUEST,
                    {"error": "district query parameter is required", "code": "VALIDATION_ERROR"},
                )
                return
            conn_chk = get_connection(self.server.db_path, require_existing=True)
            try:
                district = self._resolve_valid_district(conn_chk, raw_district)
            finally:
                conn_chk.close()
            if not district:
                self._send_json(
                    HTTPStatus.BAD_REQUEST,
                    {"error": f"Unknown or invalid district '{normalize_location_name(raw_district)}'", "code": "INVALID_LOCATION"},
                )
                return
            self._send_json(HTTPStatus.OK, self.server.mandi_service.list_district_markets(district))
            return

        if path == "/api/soil-reports" or path.startswith("/api/soil-reports/"):
            token = self._extract_auth_token()
            if not token:
                self._send_json(
                    HTTPStatus.UNAUTHORIZED,
                    {"error": "Authentication required to access farmer soil reports", "code": "UNAUTHORIZED"},
                )
                return

            is_admin = self._is_admin_token(token)
            caller_hash = self.server.hash_farmer_token(token)
            conn = get_connection(self.server.db_path, require_existing=True)
            try:
                if path.startswith("/api/soil-reports/"):
                    id_part = path[len("/api/soil-reports/"):]
                    if not id_part.isdigit():
                        self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Invalid report id", "code": "VALIDATION_ERROR"})
                        return
                    row = conn.execute(
                        """
                        SELECT id, region_id, profile_name, ph, ec, ec_unit,
                               organic_carbon, nitrogen, phosphorus, potassium,
                               measurement_date, data_source, owner_token_hash, created_at
                        FROM soil_lab_reports
                        WHERE id = ?
                        """,
                        (int(id_part),),
                    ).fetchone()
                    if not row:
                        self._send_json(HTTPStatus.NOT_FOUND, {"error": "Soil report not found", "code": "NOT_FOUND"})
                        return
                    owner_hash = row["owner_token_hash"]
                    if not is_admin and (not owner_hash or not hmac.compare_digest(owner_hash, caller_hash)):
                        self._send_json(
                            HTTPStatus.FORBIDDEN,
                            {"error": "Forbidden: you do not have access to this soil report", "code": "FORBIDDEN"},
                        )
                        return
                    report_dict = dict(row)
                    report_dict.pop("owner_token_hash", None)
                    self._send_json(HTTPStatus.OK, {"report": report_dict})
                    return

                if is_admin:
                    rows = conn.execute(
                        """
                        SELECT id, region_id, profile_name, ph, ec, ec_unit,
                               organic_carbon, nitrogen, phosphorus, potassium,
                               measurement_date, data_source, created_at
                        FROM soil_lab_reports
                        ORDER BY id DESC
                        LIMIT 20
                        """
                    ).fetchall()
                else:
                    rows = conn.execute(
                        """
                        SELECT id, region_id, profile_name, ph, ec, ec_unit,
                               organic_carbon, nitrogen, phosphorus, potassium,
                               measurement_date, data_source, created_at
                        FROM soil_lab_reports
                        WHERE owner_token_hash = ?
                        ORDER BY id DESC
                        LIMIT 20
                        """,
                        (caller_hash,),
                    ).fetchall()
                reports = [dict(r) for r in rows]
            finally:
                conn.close()
            self._send_json(HTTPStatus.OK, {"reports": reports})
            return

        if path == "/api/market/history":
            qs = parse_qs(parsed.query)
            raw_district = (qs.get("district") or [None])[0]
            if not raw_district or not str(raw_district).strip():
                self._send_json(
                    HTTPStatus.BAD_REQUEST,
                    {"error": "district query parameter is required", "code": "VALIDATION_ERROR"},
                )
                return

            conn_chk = get_connection(self.server.db_path, require_existing=True)
            try:
                district = self._resolve_valid_district(conn_chk, raw_district)
            finally:
                conn_chk.close()

            if not district:
                self._send_json(
                    HTTPStatus.BAD_REQUEST,
                    {"error": f"Unknown or invalid district '{normalize_location_name(raw_district)}'", "code": "INVALID_LOCATION"},
                )
                return

            crop_id = (qs.get("crop") or qs.get("crop_id") or [None])[0]
            crop_id_norm = crop_id.strip().lower() if crop_id else None
            market = (qs.get("market") or [None])[0]
            target_date = (qs.get("date") or [None])[0]
            start_date = (qs.get("start_date") or [None])[0]
            end_date = (qs.get("end_date") or [None])[0]
            state = (qs.get("state") or [None])[0]
            refresh = str((qs.get("refresh") or ["0"])[0]).lower() in ("1", "true", "yes")

            try:
                hist_res = self.server.mandi_service.query_history(
                    district=district,
                    crop_id=crop_id_norm,
                    market=market,
                    target_date=target_date,
                    start_date=start_date,
                    end_date=end_date,
                    state=state,
                    refresh=refresh,
                )
            except ValueError as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc), "code": "VALIDATION_ERROR"})
                return

            deduped = _deduplicate_price_rows(hist_res["records"])
            trend = None
            if crop_id_norm:
                anchor_raw = hist_res.get("requested_date") or hist_res.get("end_date")
                trend_rows = self.server.mandi_service.query_trend_rows(
                    district=district,
                    crop_id=crop_id_norm,
                    market=market,
                    anchor_date=anchor_raw,
                )
                anchor_d = parse_market_date(anchor_raw) if anchor_raw else None
                trend = compute_historical_price_trend(trend_rows, anchor_date=anchor_d)

            avg_modal, agg_method, arrival_total = _aggregate_modal_prices(deduped)
            clean_records = []
            for r in deduped:
                obs_iso = r.get("_obs_iso") or r.get("observation_date") or r.get("latest_date")
                origin = classify_record_origin(r.get("data_source"), r.get("provenance_type"))
                fresh = compute_record_freshness(obs_iso)
                clean_records.append(
                    {
                        "state": r.get("state", "Maharashtra"),
                        "district": r.get("district", district),
                        "market": r.get("market_name"),
                        "cropId": r.get("crop_id"),
                        "commodityName": r.get("commodity_name") or r.get("crop_id"),
                        "variety": r.get("variety") or "FAQ",
                        "observationDate": obs_iso,
                        "minPrice": r.get("min_price"),
                        "maxPrice": r.get("max_price"),
                        "modalPrice": r.get("modal_price"),
                        "arrivalQuantity": r.get("arrival_quantity"),
                        "priceUnit": r.get("price_unit") or "INR/Quintal",
                        "dataSource": r.get("data_source"),
                        "provenanceType": origin["provenanceType"],
                        "originType": origin["originType"],
                        "isSeeded": origin["isSeeded"],
                        "priceAgeDays": fresh["priceAgeDays"],
                        "freshnessStatus": fresh["freshnessStatus"],
                        "isStale": fresh["isStale"],
                        "retrievedAt": r.get("retrieved_at"),
                    }
                )
            clean_records.sort(key=lambda x: (x.get("observationDate") or "", x.get("market") or ""), reverse=True)
            providers = self.server.mandi_service.configured_providers()
            sync_info = hist_res["sync"]
            self._send_json(
                HTTPStatus.OK,
                {
                    "district": district,
                    "cropId": crop_id_norm,
                    "dateStatus": hist_res["date_status"],
                    "message": hist_res["message"],
                    "requestedDate": hist_res.get("requested_date"),
                    "startDate": hist_res.get("start_date"),
                    "endDate": hist_res.get("end_date"),
                    "avgModal": avg_modal,
                    "aggregationMethod": agg_method,
                    "arrivalQuantityTotal": arrival_total,
                    "trend": trend,
                    "records": clean_records,
                    "count": len(clean_records),
                    "sync": sync_info,
                    "apiStatus": {
                        "configuredProviders": providers,
                        "isConnected": sync_info.get("source_used") in ("live_api", "cached_api"),
                        "status": sync_info.get("status"),
                        "pipeline": sync_info.get("pipeline"),
                        "hasSeededRecords": any(r["isSeeded"] for r in clean_records),
                    },
                },
            )
            return

        if path.startswith("/api/market/"):
            raw_district = unquote(path[len("/api/market/"):])
            conn = get_connection(self.server.db_path, require_existing=True)
            try:
                district = self._resolve_valid_district(conn, raw_district)
                if not district:
                    self._send_json(
                        HTTPStatus.BAD_REQUEST,
                        {"error": f"Unknown or invalid district '{normalize_location_name(raw_district)}'", "code": "INVALID_LOCATION"},
                    )
                    return
                crop_rows = conn.execute("SELECT * FROM crops").fetchall()
                crops_by_id = {r["crop_id"]: dict(r) for r in crop_rows}
            finally:
                conn.close()

            qs = parse_qs(parsed.query)
            crop_filter = (qs.get("crop") or qs.get("crop_id") or [None])[0]
            market_filter = (qs.get("market") or [None])[0]
            target_date = (qs.get("date") or [None])[0]
            start_date = (qs.get("start_date") or [None])[0]
            end_date = (qs.get("end_date") or [None])[0]
            state = (qs.get("state") or [None])[0]
            refresh = str((qs.get("refresh") or ["0"])[0]).lower() in ("1", "true", "yes")

            try:
                hist_res = self.server.mandi_service.query_history(
                    district=district,
                    crop_id=crop_filter.strip().lower() if crop_filter else None,
                    market=market_filter,
                    target_date=target_date,
                    start_date=start_date,
                    end_date=end_date,
                    state=state,
                    refresh=refresh,
                )
            except ValueError as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc), "code": "VALIDATION_ERROR"})
                return

            providers = self.server.mandi_service.configured_providers()
            sync_info = hist_res["sync"]
            if hist_res["date_status"] == "unavailable_for_date":
                self._send_json(
                    HTTPStatus.OK,
                    {
                        "district": district,
                        "dateStatus": "unavailable_for_date",
                        "message": "Price data unavailable for this date.",
                        "requestedDate": hist_res.get("requested_date"),
                        "markets": {},
                        "sync": sync_info,
                        "apiStatus": {
                            "configuredProviders": providers,
                            "isConnected": sync_info.get("source_used") in ("live_api", "cached_api"),
                            "status": sync_info.get("status"),
                            "pipeline": sync_info.get("pipeline"),
                        },
                    },
                )
                return

            grouped: Dict[str, list] = {}
            for r in hist_res["records"]:
                grouped.setdefault(r["crop_id"], []).append(r)

            is_date_filtered = bool(target_date or start_date or end_date)
            trend_by_crop: Dict[str, list] = {}
            if is_date_filtered:
                anchor_raw = hist_res.get("requested_date") or hist_res.get("end_date")
                all_trend_rows = self.server.mandi_service.query_trend_rows(
                    district=district,
                    crop_id=crop_filter.strip().lower() if crop_filter else None,
                    market=market_filter,
                    anchor_date=anchor_raw,
                )
                for tr in all_trend_rows:
                    trend_by_crop.setdefault(tr["crop_id"], []).append(tr)

            market_map: Dict[str, Any] = {}
            for cid, rows_for_crop in grouped.items():
                crop_obj = crops_by_id.get(cid)
                if not crop_obj:
                    continue
                scored = score_market(
                    crop=crop_obj,
                    district=district,
                    price_rows=rows_for_crop,
                    normalized_acres=1.0,
                    historical_rows=rows_for_crop,
                )
                mi = scored["market_info"]
                if is_date_filtered:
                    anchor_raw = hist_res.get("requested_date") or hist_res.get("end_date")
                    anchor_d = parse_market_date(anchor_raw) if anchor_raw else None
                    sep_trend = compute_historical_price_trend(trend_by_crop.get(cid, []), anchor_date=anchor_d)
                    mi["priceTrendPct"] = sep_trend["priceTrendPct"]
                    mi["trendStatus"] = sep_trend["trendStatus"]
                    mi["trendDirection"] = sep_trend["trendDirection"]
                    mi["trendDetails"] = sep_trend

                market_map[cid] = {
                    "cropId": cid,
                    "status": mi["status"],
                    "activePriceSource": mi["activePriceSource"],
                    "latestDate": mi["latestDate"],
                    "observationDate": mi["observationDate"],
                    "retrievedAt": mi["retrievedAt"],
                    "priceAgeDays": mi["priceAgeDays"],
                    "freshnessStatus": mi["freshnessStatus"],
                    "isStale": mi["isStale"],
                    "provenanceType": mi["provenanceType"],
                    "originType": mi["originType"],
                    "isSeeded": mi["isSeeded"],
                    "dataSource": mi["dataSource"],
                    "priceUnit": mi["priceUnit"],
                    "aggregationMethod": mi["aggregationMethod"],
                    "arrivalQuantityTotal": mi["arrivalQuantityTotal"],
                    "priceTrendPct": mi["priceTrendPct"],
                    "trendStatus": mi["trendStatus"],
                    "trendDirection": mi["trendDirection"],
                    "trendDetails": mi["trendDetails"],
                    "mspPrice": mi["mspPrice"],
                    "priceVsMspPct": mi["priceVsMspPct"],
                    "avgModal": round(mi["avgModal"]) if mi["avgModal"] is not None else None,
                    "minModal": round(mi["minModal"]) if mi["minModal"] is not None else None,
                    "maxModal": round(mi["maxModal"]) if mi["maxModal"] is not None else None,
                    "markets": mi["markets"],
                    "marketCount": len(mi["markets"]),
                    "sourceLabel_en": mi["sourceLabel_en"],
                    "sourceLabel_mr": mi["sourceLabel_mr"],
                }

            self._send_json(
                HTTPStatus.OK,
                {
                    "district": district,
                    "dateStatus": hist_res["date_status"],
                    "message": hist_res["message"],
                    "markets": market_map,
                    "sync": sync_info,
                    "apiStatus": {
                        "configuredProviders": providers,
                        "isConnected": sync_info.get("source_used") in ("live_api", "cached_api"),
                        "status": sync_info.get("status"),
                        "pipeline": sync_info.get("pipeline"),
                        "hasSeededRecords": any(v.get("isSeeded") for v in market_map.values()),
                    },
                },
            )
            return

        self._send_json(HTTPStatus.NOT_FOUND, {"error": "Endpoint not found", "code": "NOT_FOUND"})

    def do_POST(self) -> None:
        if not self._check_rate_limit():
            return
        try:
            self._handle_post()
        except PayloadTooLargeError as exc:
            try:
                raw_len = self.headers.get("Content-Length")
                rem = min(int(raw_len), 1024 * 1024) if raw_len and raw_len.isdigit() else 0
                while rem > 0:
                    chunk = self.rfile.read(min(rem, 65536))
                    if not chunk:
                        break
                    rem -= len(chunk)
            except Exception:
                pass
            self.close_connection = True
            self._send_json(
                HTTPStatus.REQUEST_ENTITY_TOO_LARGE,
                {"error": str(exc), "code": "PAYLOAD_TOO_LARGE"},
                extra_headers={"Connection": "close"},
            )
        except LocationValidationError as exc:
            self._send_json(
                HTTPStatus.BAD_REQUEST,
                {"error": str(exc), "code": "INVALID_LOCATION"},
            )
        except ValueError as exc:
            self._send_json(
                HTTPStatus.BAD_REQUEST,
                {"error": str(exc), "code": "VALIDATION_ERROR"},
            )
        except (FileNotFoundError, sqlite3.Error):
            self._send_json(
                HTTPStatus.SERVICE_UNAVAILABLE,
                {"error": "Database is unavailable or uninitialized", "code": "DATABASE_UNAVAILABLE"},
            )
        except Exception:
            self._send_json(
                HTTPStatus.INTERNAL_SERVER_ERROR,
                {"error": "Internal server error", "code": "INTERNAL_ERROR"},
            )

    def _handle_post(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path.rstrip("/")

        try:
            body = self._read_json_body()
        except PayloadTooLargeError:
            raise
        except (json.JSONDecodeError, UnicodeDecodeError):
            self._send_json(
                HTTPStatus.BAD_REQUEST,
                {"error": "Invalid JSON request body", "code": "INVALID_JSON"},
            )
            return

        if not isinstance(body, dict):
            self._send_json(
                HTTPStatus.BAD_REQUEST,
                {"error": "Request body must be a JSON object", "code": "VALIDATION_ERROR"},
            )
            return

        if path == "/api/auth/farmer-session":
            token = secrets.token_urlsafe(32)
            self._send_json(
                HTTPStatus.OK,
                {"token": token, "token_type": "Bearer"},
                extra_headers={"Cache-Control": "no-store"},
            )
            return

        if path == "/api/auth/register":
            raw_name = str(body.get("fullName") or body.get("full_name") or "").strip()
            full_name = " ".join(raw_name.split())
            if len(full_name) < 2 or len(full_name) > 80:
                self._send_json(
                    HTTPStatus.BAD_REQUEST,
                    {"error": "Enter farmer name (2 to 80 characters)", "code": "VALIDATION_ERROR"},
                )
                return
            phone = _normalize_phone(body.get("phone"))
            if not phone:
                self._send_json(
                    HTTPStatus.BAD_REQUEST,
                    {"error": "Enter a valid 10-digit mobile number", "code": "VALIDATION_ERROR"},
                )
                return
            pin = _validate_pin(body.get("pin"))
            if not pin:
                self._send_json(
                    HTTPStatus.BAD_REQUEST,
                    {"error": "Security PIN must be 4 to 20 characters without spaces", "code": "VALIDATION_ERROR"},
                )
                return
            confirm_pin = body.get("confirmPin") if "confirmPin" in body else body.get("confirm_pin")
            if confirm_pin is not None and not hmac.compare_digest(pin, str(confirm_pin).strip()):
                self._send_json(
                    HTTPStatus.BAD_REQUEST,
                    {"error": "Security PIN and confirmation do not match", "code": "VALIDATION_ERROR"},
                )
                return

            conn = get_connection(self.server.db_path, require_existing=True)
            try:
                ensure_farmer_accounts_table(conn)
                raw_district = body.get("district")
                resolved_district = "Latur"
                if raw_district and str(raw_district).strip():
                    matched = self._resolve_valid_district(conn, raw_district)
                    if matched:
                        resolved_district = matched
                pin_hash = _hash_pin(pin)
                try:
                    cur = conn.execute(
                        """
                        INSERT INTO farmer_accounts (phone, full_name, district, pin_hash, last_login_at)
                        VALUES (?, ?, ?, ?, CURRENT_TIMESTAMP)
                        """,
                        (phone, full_name, resolved_district, pin_hash),
                    )
                    conn.commit()
                    farmer_id = int(cur.lastrowid)
                except sqlite3.IntegrityError:
                    self._send_json(
                        HTTPStatus.CONFLICT,
                        {"error": "An account with this mobile number already exists. Please sign in.", "code": "ACCOUNT_EXISTS"},
                    )
                    return
            finally:
                conn.close()

            token = self.server.issue_farmer_account_token(farmer_id)
            self._send_json(
                HTTPStatus.CREATED,
                {
                    "token": token,
                    "token_type": "Bearer",
                    "farmer": {
                        "id": farmer_id,
                        "fullName": full_name,
                        "phoneMasked": _mask_phone(phone),
                        "district": resolved_district,
                    },
                },
                extra_headers={"Cache-Control": "no-store"},
            )
            return

        if path == "/api/auth/login":
            phone = _normalize_phone(body.get("phone"))
            pin = _validate_pin(body.get("pin"))
            if not phone or not pin:
                self._send_json(
                    HTTPStatus.BAD_REQUEST,
                    {"error": "Enter a valid 10-digit mobile number and security PIN", "code": "VALIDATION_ERROR"},
                )
                return

            conn = get_connection(self.server.db_path, require_existing=True)
            try:
                ensure_farmer_accounts_table(conn)
                row = conn.execute(
                    "SELECT id, phone, full_name, district, pin_hash FROM farmer_accounts WHERE phone = ?",
                    (phone,),
                ).fetchone()
                pin_ok = _verify_pin(pin, row["pin_hash"] if row else None)
                if not row or not pin_ok:
                    self._send_json(
                        HTTPStatus.UNAUTHORIZED,
                        {"error": "Invalid mobile number or security PIN", "code": "INVALID_CREDENTIALS"},
                    )
                    return
                conn.execute(
                    "UPDATE farmer_accounts SET last_login_at = CURRENT_TIMESTAMP WHERE id = ?",
                    (row["id"],),
                )
                conn.commit()
                farmer_payload = {
                    "id": row["id"],
                    "fullName": row["full_name"],
                    "phoneMasked": _mask_phone(row["phone"]),
                    "district": row["district"] or "Latur",
                }
            finally:
                conn.close()

            token = self.server.issue_farmer_account_token(farmer_payload["id"])
            self._send_json(
                HTTPStatus.OK,
                {
                    "token": token,
                    "token_type": "Bearer",
                    "farmer": farmer_payload,
                },
                extra_headers={"Cache-Control": "no-store"},
            )
            return

        if path == "/api/recommendations":
            params, err = parse_recommendation_request(body)
            if err or not params:
                self._send_json(
                    HTTPStatus.BAD_REQUEST,
                    {"error": err or "Invalid parameters", "code": "VALIDATION_ERROR"},
                )
                return
            try:
                result = self.server.engine.recommend(**params)
            except LocationValidationError as exc:
                self._send_json(
                    HTTPStatus.BAD_REQUEST,
                    {
                        "error": str(exc),
                        "code": "INVALID_LOCATION",
                        "district": params.get("district"),
                        "tehsil": params.get("tehsil"),
                    },
                )
                return
            self._send_json(HTTPStatus.OK, result)
            return

        if path == "/api/soil-gap":
            raw_lab = body.get("soil_lab_data") or body.get("soilLabData") or body
            val = validate_soil_lab_inputs(raw_lab)
            if not val["isValid"]:
                self._send_json(
                    HTTPStatus.BAD_REQUEST,
                    {
                        "error": next(iter(val["errors"].values())),
                        "code": "VALIDATION_ERROR",
                        "validation": val,
                    },
                )
                return
            district = normalize_location_name(body.get("district") or "Latur")
            tehsil = normalize_location_name(body.get("tehsil") or "Ausa")
            clean_record = normalize_soil_record(
                raw_lab,
                location={"district": district, "tehsil": tehsil} if (district or tehsil) else None,
            )
            gap = analyze_soil_health_gap(clean_record)
            saved_id = None
            issued_token = None
            if body.get("save") and clean_record:
                clean_vals = clean_record["values"]
                profile_name = str(body.get("profile_name") or body.get("profileName") or f"{tehsil} Soil Report").strip()[:100]
                caller_token = self._extract_auth_token()
                if not caller_token:
                    caller_token = secrets.token_urlsafe(32)
                    issued_token = caller_token
                owner_hash = self.server.hash_farmer_token(caller_token)

                conn = get_connection(self.server.db_path, require_existing=True)
                try:
                    reg = self.server.engine._validate_and_fetch_region(conn, district, tehsil)
                    rid = reg["region_id"]
                    cur = conn.execute(
                        """
                        INSERT INTO soil_lab_reports
                        (region_id, profile_name, ph, ec, ec_unit, organic_carbon, nitrogen, phosphorus, potassium,
                         measurement_date, data_source, owner_token_hash, access_scope)
                        VALUES (?, ?, ?, ?, 'dS/m at 25°C', ?, ?, ?, ?, ?, ?, ?, 'owner')
                        """,
                        (
                            rid,
                            profile_name,
                            clean_vals.get("ph"),
                            clean_vals.get("ec"),
                            clean_vals.get("organic_carbon"),
                            clean_vals.get("nitrogen"),
                            clean_vals.get("phosphorus"),
                            clean_vals.get("potassium"),
                            clean_record.get("measurement_date") or datetime.now(timezone.utc).strftime("%Y-%m-%d"),
                            clean_record.get("data_source") or "Farmer Soil Health Card",
                            owner_hash,
                        ),
                    )
                    conn.commit()
                    saved_id = cur.lastrowid
                finally:
                    conn.close()
            resp_payload: Dict[str, Any] = {
                "soil_health_gap": gap,
                "validation": val,
                "saved_report_id": saved_id,
            }
            if issued_token is not None:
                resp_payload["access_token"] = issued_token
            self._send_json(
                HTTPStatus.OK,
                resp_payload,
                extra_headers={"Cache-Control": "no-store"} if issued_token else None,
            )
            return

        if path == "/api/market/refresh":
            raw_district = body.get("district")
            if not raw_district or not str(raw_district).strip():
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "district is required", "code": "VALIDATION_ERROR"})
                return
            conn_chk = get_connection(self.server.db_path, require_existing=True)
            try:
                district = self._resolve_valid_district(conn_chk, raw_district)
            finally:
                conn_chk.close()
            if not district:
                self._send_json(
                    HTTPStatus.BAD_REQUEST,
                    {"error": f"Unknown or invalid district '{normalize_location_name(raw_district)}'", "code": "INVALID_LOCATION"},
                )
                return
            sync_res = self.server.mandi_service.sync_live_prices(
                district=district,
                state=body.get("state"),
                crop_id=body.get("crop_id") or body.get("cropId"),
                market=body.get("market"),
                target_date=body.get("date"),
                start_date=body.get("start_date") or body.get("startDate"),
                end_date=body.get("end_date") or body.get("endDate"),
                force_refresh=True,
            )
            self._send_json(HTTPStatus.OK, {"district": district, "sync": sync_res})
            return

        if path == "/api/sync/run":
            scope = str(body.get("scope") or "all").strip().lower()
            if scope not in ("all", "mandi", "market", "climate", "weather", "soil"):
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Invalid sync scope", "code": "VALIDATION_ERROR"})
                return
            force_refresh = bool(body.get("force_refresh", body.get("forceRefresh", False)))
            include_soil = bool(body.get("include_soil", body.get("includeSoil", False)))
            sync_out = self.server.agri_sync.run_full_sync(
                scope=scope,
                force_refresh=force_refresh,
                include_soil=include_soil,
            )
            self._send_json(HTTPStatus.OK, sync_out)
            return

        self._send_json(HTTPStatus.NOT_FOUND, {"error": "Endpoint not found", "code": "NOT_FOUND"})


def ensure_db_ready(db_path: str = DB_PATH) -> None:
    ensure_database_initialized(db_path)


def main() -> None:
    parser = argparse.ArgumentParser(description="Hybrid Recommendation Engine Python API Server")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=_env_int("PYTHON_API_PORT", 8001, min_val=1))
    parser.add_argument("--db", default=DB_PATH)
    args = parser.parse_args()

    ensure_db_ready(args.db)
    server = RecommendationHTTPServer((args.host, args.port), RecommendationHandler, db_path=args.db)
    stop_event = threading.Event()
    auto_sync_flag = _env_str("ENABLE_AUTO_SYNC").lower()
    if auto_sync_flag not in ("0", "false", "no", "off"):
        interval_sec = _env_int("AUTO_SYNC_INTERVAL_SECONDS", 1800, min_val=120)
        start_background_sync_scheduler(server.agri_sync, stop_event, interval_seconds=interval_sec)

    print(f"Hybrid Recommendation Python API running at http://{args.host}:{args.port}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        stop_event.set()
        server.server_close()


if __name__ == "__main__":
    main()
