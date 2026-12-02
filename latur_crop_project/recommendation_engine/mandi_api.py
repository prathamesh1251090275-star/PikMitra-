"""External Mandi / AGMARKNET Live & Historical Price API Client, Caching & Storage.

Supports:
1. data.gov.in OGD Current Daily Price API (Resource ID 9ef84268-d588-465a-a308-a864a43d0070)
2. CEDA Ashoka University Agmarknet API (https://api.ceda.ashoka.edu.in/v1)

Security & Reliability guarantees:
- API keys read strictly from server environment variables (`DATA_GOV_IN_API_KEY`, `CEDA_AGMARKNET_API_KEY`),
  never hardcoded and never exposed to the frontend or JSON responses.
- Strict HTTPS + hostname allowlist (`api.data.gov.in`, `api.ceda.ashoka.edu.in`).
- Bounded timeouts, retries with backoff, safe JSON validation, and non-finite/negative price rejection.
- SQLite response cache (`mandi_api_cache`) + deduplicated historical store (`mandi_price_history`).
- Fallback chain: Fresh External API -> Valid Cached API/DB Observation -> Unavailable.
- Strictly distinguishes observation_date (when traded at mandi) vs retrieved_at (when fetched).
- Never silently substitutes a different date when a specific date is requested and absent.
"""

import hashlib
import json
import math
import os
import sqlite3
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta, timezone
from typing import Any, Callable, Dict, List, Optional, Tuple

from ..config import CROP_COMMODITY_ALIASES, DB_PATH, MANDI_API_CONFIG
from ..db import _canonical_market_key, get_connection, init_schema


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_market_date(raw_val: Any) -> Optional[date]:
    """Parse dates in YYYY-MM-DD, DD/MM/YYYY, DD-MM-YYYY, or ISO timestamps safely."""
    if isinstance(raw_val, date) and not isinstance(raw_val, datetime):
        return raw_val
    if isinstance(raw_val, datetime):
        return raw_val.date()
    if not raw_val or not isinstance(raw_val, str):
        return None
    val = raw_val.strip()
    if not val:
        return None
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%Y/%m/%d", "%d %b %Y"):
        try:
            return datetime.strptime(val[:10], fmt).date()
        except ValueError:
            continue
    try:
        return datetime.fromisoformat(val.replace("Z", "+00:00")).date()
    except ValueError:
        return None


def format_iso_date(raw_val: Any) -> Optional[str]:
    d = parse_market_date(raw_val)
    return d.strftime("%Y-%m-%d") if d else None


def canonicalize_market_name(name: Any) -> str:
    """Return canonical market key for deduplication (e.g., 'APMC Kamthi ' == 'Kamthi APMC')."""
    return _canonical_market_key(str(name) if name is not None else "")


def clean_market_display_name(name: Any) -> str:
    if not isinstance(name, str):
        return ""
    return " ".join(name.strip().split())


def _safe_finite_float(val: Any, allow_zero: bool = True) -> Optional[float]:
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, str):
        s = val.strip().replace(",", "")
        if not s or s.lower() in ("na", "n/a", "null", "none", "-", "nr"):
            return None
        val = s
    try:
        num = float(val)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(num):
        return None
    if num < 0 or (not allow_zero and num <= 0):
        return None
    return round(num, 2)


def crop_id_from_commodity(commodity_name: Optional[str]) -> Optional[str]:
    if not commodity_name or not isinstance(commodity_name, str):
        return None
    norm = " ".join(commodity_name.strip().lower().split())
    if not norm:
        return None
    for cid, aliases in CROP_COMMODITY_ALIASES.items():
        if norm == cid:
            return cid
        for alias in aliases:
            a_norm = " ".join(alias.strip().lower().split())
            if norm == a_norm or a_norm in norm or norm in a_norm:
                return cid
    return norm.replace(" ", "_")


def commodity_names_for_crop(crop_id: Optional[str]) -> List[str]:
    if not crop_id:
        return []
    cid = crop_id.strip().lower()
    aliases = CROP_COMMODITY_ALIASES.get(cid)
    if aliases:
        return list(aliases)
    return [cid.replace("_", " ").title()]


def _validate_external_url(url: str) -> None:
    parsed = urllib.parse.urlparse(url)
    allowed_hosts = MANDI_API_CONFIG["allowed_hosts"]
    if parsed.scheme != "https" or parsed.hostname not in allowed_hosts:
        raise ValueError(f"Disallowed external mandi API host: {parsed.hostname}")


def _http_request_json(
    url: str,
    method: str = "GET",
    headers: Optional[Dict[str, str]] = None,
    json_body: Optional[Dict[str, Any]] = None,
    timeout: float = 8.0,
    max_retries: int = 2,
    transport: Optional[Callable[..., Tuple[int, str]]] = None,
) -> Dict[str, Any]:
    """Perform bounded HTTPS JSON call with retries and strict response validation."""
    _validate_external_url(url)
    req_headers = {"Accept": "application/json", "User-Agent": "PeekMitra-AgriEngine/1.0"}
    if headers:
        req_headers.update(headers)

    payload_bytes: Optional[bytes] = None
    if json_body is not None:
        req_headers["Content-Type"] = "application/json"
        payload_bytes = json.dumps(json_body).encode("utf-8")

    last_err: Optional[Exception] = None
    for attempt in range(max_retries + 1):
        try:
            if transport is not None:
                status_code, body_text = transport(url, method=method, headers=req_headers, body=payload_bytes, timeout=timeout)
            else:
                req = urllib.request.Request(url, data=payload_bytes, headers=req_headers, method=method)
                with urllib.request.urlopen(req, timeout=timeout) as resp:
                    status_code = getattr(resp, "status", 200)
                    body_text = resp.read().decode("utf-8")

            if status_code >= 500 or status_code == 429:
                raise RuntimeError(f"Transient upstream HTTP {status_code}")
            if status_code >= 400:
                raise ValueError(f"Mandi API rejected request with HTTP {status_code}")

            parsed = json.loads(body_text)
            if not isinstance(parsed, dict):
                raise ValueError("Mandi API returned non-object JSON response")
            return parsed
        except (urllib.error.HTTPError,) as exc:
            last_err = exc
            if exc.code in (400, 401, 403, 404):
                raise ValueError(f"Mandi API HTTP {exc.code}") from exc
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, ValueError, RuntimeError) as exc:
            last_err = exc
            # Do not retry deterministic schema/auth errors
            if isinstance(exc, ValueError) and "Mandi API" in str(exc):
                raise
        if attempt < max_retries:
            time.sleep(min(0.4 * (2 ** attempt), 1.5))

    raise RuntimeError(f"Mandi API request failed after retries: {last_err}")


def normalize_api_record(
    raw: Dict[str, Any],
    default_state: str,
    default_district: str,
    data_source: str,
    retrieved_at: str,
    forced_crop_id: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    """Normalize data.gov.in or CEDA record into canonical schema; reject invalid records."""
    if not isinstance(raw, dict):
        return None

    obs_raw = (
        raw.get("observation_date")
        or raw.get("arrival_date")
        or raw.get("date")
        or raw.get("reported_date")
    )
    obs_iso = format_iso_date(obs_raw)
    if not obs_iso:
        return None

    modal_price = _safe_finite_float(
        raw.get("modal_price", raw.get("modalPrice", raw.get("p_modal"))),
        allow_zero=False,
    )
    if modal_price is None:
        return None

    min_price = _safe_finite_float(raw.get("min_price", raw.get("minPrice", raw.get("p_min"))))
    max_price = _safe_finite_float(raw.get("max_price", raw.get("maxPrice", raw.get("p_max"))))
    if min_price is not None and max_price is not None and min_price > max_price:
        min_price, max_price = max_price, min_price
    if min_price is not None and modal_price < min_price:
        min_price = min(min_price, modal_price)
    if max_price is not None and modal_price > max_price:
        max_price = max(max_price, modal_price)

    arrival_qty = _safe_finite_float(
        raw.get("arrival_quantity", raw.get("arrivals", raw.get("quantity"))),
        allow_zero=False,
    )

    market_name = clean_market_display_name(
        raw.get("market") or raw.get("market_name") or raw.get("apmc") or f"{default_district} APMC"
    )
    canon_market = canonicalize_market_name(market_name)
    commodity_name = clean_market_display_name(raw.get("commodity") or raw.get("commodity_name") or "")
    crop_id = forced_crop_id or raw.get("crop_id") or crop_id_from_commodity(commodity_name)
    if not crop_id:
        return None

    state_name = clean_market_display_name(raw.get("state") or raw.get("state_name") or default_state)
    district_name = clean_market_display_name(raw.get("district") or raw.get("district_name") or default_district)
    variety = clean_market_display_name(raw.get("variety") or "FAQ") or "FAQ"
    grade = clean_market_display_name(raw.get("grade") or "")
    price_unit = clean_market_display_name(raw.get("price_unit") or raw.get("unit") or "INR/Quintal") or "INR/Quintal"

    return {
        "state": state_name,
        "district": district_name,
        "market_name": market_name,
        "canonical_market_name": canon_market,
        "crop_id": crop_id,
        "commodity_name": commodity_name or crop_id,
        "variety": variety,
        "grade": grade,
        "observation_date": obs_iso,
        "latest_date": datetime.strptime(obs_iso, "%Y-%m-%d").strftime("%d/%m/%Y"),
        "min_price": min_price if min_price is not None else modal_price,
        "max_price": max_price if max_price is not None else modal_price,
        "modal_price": modal_price,
        "arrival_quantity": arrival_qty,
        "price_unit": price_unit,
        "data_source": data_source,
        "provenance_type": "live_api",
        "retrieved_at": retrieved_at,
    }


def persist_mandi_records(conn: sqlite3.Connection, records: List[Dict[str, Any]]) -> int:
    """Persist normalized records into mandi_price_history and update price_data with newest dates."""
    if not records:
        return 0
    inserted = 0
    for rec in records:
        conn.execute(
            """
            INSERT INTO mandi_price_history
            (state, district, market_name, canonical_market_name, crop_id, commodity_name,
             variety, grade, observation_date, min_price, max_price, modal_price,
             arrival_quantity, price_unit, data_source, provenance_type, retrieved_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(state, district, canonical_market_name, crop_id, variety, observation_date, data_source)
            DO UPDATE SET
                market_name = excluded.market_name,
                min_price = excluded.min_price,
                max_price = excluded.max_price,
                modal_price = excluded.modal_price,
                arrival_quantity = COALESCE(excluded.arrival_quantity, mandi_price_history.arrival_quantity),
                price_unit = excluded.price_unit,
                provenance_type = excluded.provenance_type,
                retrieved_at = excluded.retrieved_at
            """,
            (
                rec["state"],
                rec["district"],
                rec["market_name"],
                rec["canonical_market_name"],
                rec["crop_id"],
                rec["commodity_name"],
                rec["variety"],
                rec.get("grade", ""),
                rec["observation_date"],
                rec["min_price"],
                rec["max_price"],
                rec["modal_price"],
                rec.get("arrival_quantity"),
                rec["price_unit"],
                rec["data_source"],
                rec["provenance_type"],
                rec["retrieved_at"],
            ),
        )
        inserted += 1

        # Update price_data ONLY if this observation is >= existing price_data observation_date
        existing = conn.execute(
            "SELECT id, observation_date FROM price_data WHERE LOWER(district) = LOWER(?) AND crop_id = ? AND market_name = ?",
            (rec["district"], rec["crop_id"], rec["market_name"]),
        ).fetchone()
        if existing and existing["observation_date"] and existing["observation_date"] > rec["observation_date"]:
            continue

        conn.execute(
            """
            INSERT INTO price_data
            (state, district, crop_id, market_name, variety, latest_date, observation_date,
             min_price, max_price, modal_price, arrival_quantity, price_unit,
             data_source, provenance_type, retrieved_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(district, crop_id, market_name)
            DO UPDATE SET
                state = excluded.state,
                variety = excluded.variety,
                latest_date = excluded.latest_date,
                observation_date = excluded.observation_date,
                min_price = excluded.min_price,
                max_price = excluded.max_price,
                modal_price = excluded.modal_price,
                arrival_quantity = COALESCE(excluded.arrival_quantity, price_data.arrival_quantity),
                price_unit = excluded.price_unit,
                data_source = excluded.data_source,
                provenance_type = excluded.provenance_type,
                retrieved_at = excluded.retrieved_at
            """,
            (
                rec["state"],
                rec["district"],
                rec["crop_id"],
                rec["market_name"],
                rec["variety"],
                rec["latest_date"],
                rec["observation_date"],
                rec["min_price"],
                rec["max_price"],
                rec["modal_price"],
                rec.get("arrival_quantity"),
                rec["price_unit"],
                rec["data_source"],
                rec["provenance_type"],
                rec["retrieved_at"],
            ),
        )
    conn.commit()
    return inserted


class MandiPriceService:
    """Coordinated Mandi Price Service with external APIs, caching, and SQLite fallback."""

    def __init__(
        self,
        db_path: str = DB_PATH,
        transport: Optional[Callable[..., Tuple[int, str]]] = None,
    ):
        self.db_path = db_path
        self.transport = transport

    def _cache_key(self, provider: str, params: Dict[str, Any]) -> str:
        raw = json.dumps({"provider": provider, **params}, sort_keys=True)
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()

    def _read_cache(self, conn: sqlite3.Connection, key: str) -> Optional[Dict[str, Any]]:
        row = conn.execute(
            "SELECT * FROM mandi_api_cache WHERE cache_key = ?",
            (key,),
        ).fetchone()
        if not row:
            return None
        now_iso = utc_now_iso()
        if row["expires_at"] <= now_iso:
            return None
        try:
            payload = json.loads(row["response_json"])
        except json.JSONDecodeError:
            return None
        return {
            "records": payload.get("records", []),
            "fetched_at": row["fetched_at"],
            "provider": row["provider"],
        }

    def _write_cache(
        self,
        conn: sqlite3.Connection,
        key: str,
        provider: str,
        params: Dict[str, Any],
        records: List[Dict[str, Any]],
        ttl_minutes: int,
    ) -> None:
        now = datetime.now(timezone.utc)
        fetched_at = now.strftime("%Y-%m-%dT%H:%M:%SZ")
        expires_at = (now + timedelta(minutes=max(1, ttl_minutes))).strftime("%Y-%m-%dT%H:%M:%SZ")
        conn.execute(
            """
            INSERT OR REPLACE INTO mandi_api_cache
            (cache_key, provider, request_params_json, response_json, record_count, fetched_at, expires_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                key,
                provider,
                json.dumps(params, sort_keys=True),
                json.dumps({"records": records}, ensure_ascii=False),
                len(records),
                fetched_at,
                expires_at,
            ),
        )
        conn.commit()

    def _fetch_from_data_gov_in(
        self,
        state: str,
        district: str,
        crop_id: Optional[str] = None,
        market: Optional[str] = None,
        target_date: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        api_key = (os.environ.get("DATA_GOV_IN_API_KEY") or "").strip()
        if not api_key or api_key.lower() in ("not used", "leave unset"):
            return []

        raw_res_id = (os.environ.get("DATA_GOV_IN_RESOURCE_ID") or "").strip()
        resource_id = (
            raw_res_id
            if raw_res_id and raw_res_id.lower() not in ("not used", "leave unset")
            else MANDI_API_CONFIG["data_gov_in_default_resource_id"]
        )
        base_url = f"{MANDI_API_CONFIG['data_gov_in_base_url']}/{resource_id}"
        timeout = float(MANDI_API_CONFIG["request_timeout_seconds"])
        retries = int(MANDI_API_CONFIG["max_retries"])

        commodity_candidates = commodity_names_for_crop(crop_id) if crop_id else [None]
        retrieved_at = utc_now_iso()
        normalized: List[Dict[str, Any]] = []

        for commodity_name in commodity_candidates:
            params: Dict[str, Any] = {
                "api-key": api_key,
                "format": "json",
                "limit": "200",
                "offset": "0",
                "filters[state]": state,
                "filters[district]": district,
            }
            if commodity_name:
                params["filters[commodity]"] = commodity_name
            if market:
                params["filters[market]"] = market
            if target_date:
                parsed = parse_market_date(target_date)
                if parsed:
                    params["filters[arrival_date]"] = parsed.strftime("%d/%m/%Y")

            url = f"{base_url}?{urllib.parse.urlencode(params)}"
            data = _http_request_json(
                url,
                method="GET",
                timeout=timeout,
                max_retries=retries,
                transport=self.transport,
            )
            records = data.get("records")
            if not isinstance(records, list):
                raise ValueError("data.gov.in response missing 'records' list")
            for raw in records:
                rec = normalize_api_record(
                    raw,
                    default_state=state,
                    default_district=district,
                    data_source="data.gov.in AGMARKNET",
                    retrieved_at=retrieved_at,
                    forced_crop_id=crop_id if commodity_name else None,
                )
                if rec:
                    normalized.append(rec)
            if normalized and commodity_name:
                break
        return normalized

    def _fetch_from_ceda(
        self,
        state: str,
        district: str,
        crop_id: Optional[str] = None,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        api_key = (os.environ.get("CEDA_AGMARKNET_API_KEY") or "").strip()
        if not api_key or api_key.lower() in ("not used", "leave unset"):
            return []

        url = f"{MANDI_API_CONFIG['ceda_base_url']}/agmarknet/prices"
        timeout = float(MANDI_API_CONFIG["request_timeout_seconds"])
        retries = int(MANDI_API_CONFIG["max_retries"])
        commodity_candidates = commodity_names_for_crop(crop_id) if crop_id else [None]
        retrieved_at = utc_now_iso()
        normalized: List[Dict[str, Any]] = []

        for commodity_name in commodity_candidates:
            body: Dict[str, Any] = {
                "state": state,
                "district": district,
            }
            if commodity_name:
                body["commodity"] = commodity_name
            if start_date:
                body["from_date"] = start_date
            if end_date:
                body["to_date"] = end_date

            data = _http_request_json(
                url,
                method="POST",
                headers={"Authorization": f"Bearer {api_key}"},
                json_body=body,
                timeout=timeout,
                max_retries=retries,
                transport=self.transport,
            )
            records = data.get("data") if isinstance(data.get("data"), list) else data.get("records")
            if records is None:
                output = data.get("output")
                if isinstance(output, dict) and isinstance(output.get("data"), list):
                    records = output["data"]
            if not isinstance(records, list):
                raise ValueError("CEDA Agmarknet response missing records/data list")
            for raw in records:
                rec = normalize_api_record(
                    raw,
                    default_state=state,
                    default_district=district,
                    data_source="CEDA Agmarknet",
                    retrieved_at=retrieved_at,
                    forced_crop_id=crop_id if commodity_name else None,
                )
                if rec:
                    normalized.append(rec)
            if normalized and commodity_name:
                break
        return normalized

    def sync_live_prices(
        self,
        district: str,
        state: Optional[str] = None,
        crop_id: Optional[str] = None,
        market: Optional[str] = None,
        target_date: Optional[str] = None,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        force_refresh: bool = False,
    ) -> Dict[str, Any]:
        """Attempt live external fetch (with cache) and persist valid records in SQLite."""
        env_state = (os.environ.get("MANDI_API_DEFAULT_STATE") or "").strip()
        resolved_state = state or (env_state if env_state and env_state.lower() not in ("not used", "leave unset") else MANDI_API_CONFIG["default_state"])
        raw_ceda = (os.environ.get("CEDA_AGMARKNET_API_KEY") or "").strip()
        raw_dg = (os.environ.get("DATA_GOV_IN_API_KEY") or "").strip()
        has_ceda = bool(raw_ceda and raw_ceda.lower() not in ("not used", "leave unset"))
        has_datagov = bool(raw_dg and raw_dg.lower() not in ("not used", "leave unset"))

        if not has_ceda and not has_datagov:
            return {
                "attempted": False,
                "status": "not_configured",
                "source_used": "cached_db",
                "records_fetched": 0,
                "fallback_reason": "No external mandi API key configured on server",
            }

        raw_ttl = (os.environ.get("MANDI_API_CACHE_TTL_MINUTES") or "").strip()
        try:
            ttl_minutes = int(raw_ttl) if raw_ttl and raw_ttl.lower() not in ("not used", "leave unset") else int(MANDI_API_CONFIG["cache_ttl_minutes"])
        except ValueError:
            ttl_minutes = int(MANDI_API_CONFIG["cache_ttl_minutes"])
        req_params = {
            "state": resolved_state,
            "district": district,
            "crop_id": crop_id,
            "market": market,
            "target_date": target_date,
            "start_date": start_date,
            "end_date": end_date,
        }
        cache_key = self._cache_key("ceda_or_datagov", req_params)

        conn = get_connection(self.db_path)
        try:
            init_schema(conn)
            if not force_refresh:
                cached = self._read_cache(conn, cache_key)
                if cached is not None:
                    return {
                        "attempted": False,
                        "status": "cached_api",
                        "source_used": "cached_api",
                        "provider": cached["provider"],
                        "records_fetched": len(cached["records"]),
                        "retrieved_at": cached["fetched_at"],
                        "fallback_reason": None,
                    }

            errors: List[str] = []
            fetched_records: List[Dict[str, Any]] = []
            provider_used: Optional[str] = None

            # Prefer CEDA for date-range / historical queries when configured; else data.gov.in
            if has_ceda and (start_date or end_date or not has_datagov):
                try:
                    fetched_records = self._fetch_from_ceda(
                        state=resolved_state,
                        district=district,
                        crop_id=crop_id,
                        start_date=start_date or target_date,
                        end_date=end_date or target_date,
                    )
                    provider_used = "CEDA Agmarknet"
                except Exception as exc:
                    errors.append(f"CEDA: {exc}")

            if not fetched_records and has_datagov:
                try:
                    fetched_records = self._fetch_from_data_gov_in(
                        state=resolved_state,
                        district=district,
                        crop_id=crop_id,
                        market=market,
                        target_date=target_date,
                    )
                    provider_used = "data.gov.in AGMARKNET"
                except Exception as exc:
                    errors.append(f"data.gov.in: {exc}")

            if not fetched_records and has_ceda and provider_used != "CEDA Agmarknet":
                try:
                    fetched_records = self._fetch_from_ceda(
                        state=resolved_state,
                        district=district,
                        crop_id=crop_id,
                        start_date=start_date or target_date,
                        end_date=end_date or target_date,
                    )
                    provider_used = "CEDA Agmarknet"
                except Exception as exc:
                    errors.append(f"CEDA: {exc}")

            if fetched_records:
                persist_mandi_records(conn, fetched_records)
                self._write_cache(conn, cache_key, provider_used or "external_api", req_params, fetched_records, ttl_minutes)
                return {
                    "attempted": True,
                    "status": "live_api",
                    "source_used": "live_api",
                    "provider": provider_used,
                    "records_fetched": len(fetched_records),
                    "retrieved_at": fetched_records[0]["retrieved_at"],
                    "fallback_reason": None,
                }

            if provider_used and not errors:
                # API responded cleanly with 0 records for those filters
                self._write_cache(conn, cache_key, provider_used, req_params, [], min(ttl_minutes, 60))
                return {
                    "attempted": True,
                    "status": "no_records",
                    "source_used": "cached_db",
                    "provider": provider_used,
                    "records_fetched": 0,
                    "retrieved_at": utc_now_iso(),
                    "fallback_reason": "External API returned 0 matching records",
                }

            return {
                "attempted": True,
                "status": "api_error_fallback",
                "source_used": "cached_db",
                "provider": None,
                "records_fetched": 0,
                "retrieved_at": utc_now_iso(),
                "fallback_reason": "; ".join(errors) if errors else "External API unavailable",
            }
        finally:
            conn.close()

    def query_history(
        self,
        district: str,
        crop_id: Optional[str] = None,
        market: Optional[str] = None,
        target_date: Optional[str] = None,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        state: Optional[str] = None,
        refresh: bool = False,
    ) -> Dict[str, Any]:
        """Query dated market prices with strict exact-date handling and no silent date substitution."""
        target_iso: Optional[str] = None
        start_iso: Optional[str] = None
        end_iso: Optional[str] = None

        if target_date:
            target_iso = format_iso_date(target_date)
            if not target_iso:
                raise ValueError("Invalid date format. Expected YYYY-MM-DD or DD/MM/YYYY.")
        if start_date:
            start_iso = format_iso_date(start_date)
            if not start_iso:
                raise ValueError("Invalid start_date format. Expected YYYY-MM-DD or DD/MM/YYYY.")
        if end_date:
            end_iso = format_iso_date(end_date)
            if not end_iso:
                raise ValueError("Invalid end_date format. Expected YYYY-MM-DD or DD/MM/YYYY.")
        if start_iso and end_iso and start_iso > end_iso:
            raise ValueError("start_date must be on or before end_date.")

        sync_meta = self.sync_live_prices(
            district=district,
            state=state,
            crop_id=crop_id,
            market=market,
            target_date=target_iso,
            start_date=start_iso,
            end_date=end_iso,
            force_refresh=refresh,
        )

        conn = get_connection(self.db_path)
        try:
            init_schema(conn)
            clauses = ["LOWER(district) = LOWER(?)"]
            params: List[Any] = [district]

            if crop_id:
                clauses.append("crop_id = ?")
                params.append(crop_id)
            if market:
                canon_m = canonicalize_market_name(market)
                clauses.append("(LOWER(market_name) LIKE LOWER(?) OR canonical_market_name = ?)")
                params.extend([f"%{market.strip()}%", canon_m])
            if target_iso:
                clauses.append("observation_date = ?")
                params.append(target_iso)
            else:
                if start_iso:
                    clauses.append("observation_date >= ?")
                    params.append(start_iso)
                if end_iso:
                    clauses.append("observation_date <= ?")
                    params.append(end_iso)

            sql = f"""
                SELECT * FROM mandi_price_history
                WHERE {' AND '.join(clauses)}
                ORDER BY observation_date DESC, retrieved_at DESC, market_name ASC
            """
            rows = [dict(r) for r in conn.execute(sql, tuple(params)).fetchall()]

            # If no target_date/range filter and history empty, include un-dated price_data rows if any
            if not rows and not target_iso and not start_iso and not end_iso:
                p_clauses = ["LOWER(district) = LOWER(?)"]
                p_params: List[Any] = [district]
                if crop_id:
                    p_clauses.append("crop_id = ?")
                    p_params.append(crop_id)
                rows = [
                    dict(r)
                    for r in conn.execute(
                        f"SELECT * FROM price_data WHERE {' AND '.join(p_clauses)}",
                        tuple(p_params),
                    ).fetchall()
                ]
        finally:
            conn.close()

        if target_iso and not rows:
            return {
                "district": district,
                "crop_id": crop_id,
                "requested_date": target_iso,
                "date_status": "unavailable_for_date",
                "message": "Price data unavailable for this date.",
                "records": [],
                "sync": sync_meta,
            }

        return {
            "district": district,
            "crop_id": crop_id,
            "requested_date": target_iso,
            "start_date": start_iso,
            "end_date": end_iso,
            "date_status": "available" if rows else "unavailable",
            "message": None if rows else "No market price records available for the selected filters.",
            "records": rows,
            "sync": sync_meta,
        }
