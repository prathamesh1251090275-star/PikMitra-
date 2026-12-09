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


def _normalize_commodity_text(text: str) -> str:
    """Normalize commodity text while preserving word boundaries (strip punctuation -> spaces)."""
    cleaned = []
    for ch in text.strip().lower():
        cleaned.append(ch if ch.isalnum() else " ")
    return " ".join("".join(cleaned).split())


def _base_commodity_phrase(text: str) -> str:
    """Extract base phrase before parenthetical qualifiers like 'Jowar(Sorghum)' -> 'jowar'."""
    head = text.split("(")[0]
    return _normalize_commodity_text(head)


def crop_id_from_commodity(commodity_name: Optional[str]) -> Optional[str]:
    """Map AGMARKNET / CEDA commodity strings to internal crop_id safely without ambiguous matches.

    Priority:
      1. Exact match against internal crop_id or explicit alias (case/whitespace normalized)
      2. Exact match on punctuation-normalized / parenthetical-stripped form (only if unique!)
      3. Exact whole-word token containment match (longest specific alias wins, ambiguous ties -> None)
    """
    if not commodity_name or not isinstance(commodity_name, str):
        return None
    raw_norm = " ".join(commodity_name.strip().lower().split())
    punct_norm = _normalize_commodity_text(commodity_name)
    base_norm = _base_commodity_phrase(commodity_name)
    if not punct_norm:
        return None

    # 1. Exact raw match on crop_id or explicit alias
    for cid, aliases in CROP_COMMODITY_ALIASES.items():
        if raw_norm == cid.lower() or punct_norm == _normalize_commodity_text(cid):
            return cid
        for alias in aliases:
            if raw_norm == " ".join(alias.strip().lower().split()):
                return cid

    # 2. Punctuation-normalized / base phrase exact match (must uniquely identify one crop_id)
    exact_matches = set()
    for cid, aliases in CROP_COMMODITY_ALIASES.items():
        for alias in aliases:
            a_punct = _normalize_commodity_text(alias)
            a_base = _base_commodity_phrase(alias)
            if punct_norm == a_punct or (base_norm and base_norm == a_punct) or (a_base and punct_norm == a_base):
                exact_matches.add(cid)
    if len(exact_matches) == 1:
        return next(iter(exact_matches))
    if len(exact_matches) > 1:
        return None

    # 3. Controlled whole-word token phrase match (prefer longest alias; reject ambiguous ties)
    input_tokens = punct_norm.split()
    padded_input = f" {punct_norm} "
    token_candidates: List[Tuple[int, str]] = []
    for cid, aliases in CROP_COMMODITY_ALIASES.items():
        best_len = 0
        for alias in aliases:
            a_punct = _normalize_commodity_text(alias)
            if not a_punct:
                continue
            a_tokens = a_punct.split()
            padded_alias = f" {a_punct} "
            # Only allow multi-word or exact whole-token phrase containment inside input (never shorter input matching a tiny substring)
            if padded_alias in padded_input and len(input_tokens) >= len(a_tokens):
                best_len = max(best_len, len(a_tokens))
        if best_len > 0:
            token_candidates.append((best_len, cid))

    if token_candidates:
        max_len = max(c[0] for c in token_candidates)
        top_cids = {cid for length, cid in token_candidates if length == max_len}
        # Only accept if the most specific match points to one crop_id AND doesn't swallow compound modifiers like 'horse gram' -> 'gram'
        if len(top_cids) == 1:
            winner_cid = next(iter(top_cids))
            # Guard: a single-token generic alias (e.g. 'gram', 'melon', 'beans') must not match a distinct 2+ word commodity unless base equals it
            if max_len == 1 and len(input_tokens) > 1:
                return None
            return winner_cid
        return None

    return None


def classify_record_origin(data_source: Optional[str], provenance_type: Optional[str]) -> Dict[str, Any]:
    """Distinguish live API, cached API, seeded snapshot, historical import, and DB cache honestly."""
    src_l = str(data_source or "").lower()
    prov_l = str(provenance_type or "cached_db").lower()

    if prov_l == "seeded" or "seeded" in src_l or "snapshot" in src_l:
        return {"originType": "seeded", "isSeeded": True, "provenanceType": "cached_db"}
    if prov_l == "historical_import" or "import" in src_l:
        return {"originType": "historical_import", "isSeeded": False, "provenanceType": "cached_db"}
    if prov_l == "live_api":
        return {"originType": "live_api", "isSeeded": False, "provenanceType": "live_api"}
    if prov_l == "cached_api":
        return {"originType": "cached_api", "isSeeded": False, "provenanceType": "cached_api"}
    return {"originType": "cached_db", "isSeeded": False, "provenanceType": "cached_db"}


def compute_record_freshness(
    observation_date: Any,
    reference_date: Optional[date] = None,
) -> Dict[str, Any]:
    """Compute price freshness strictly from observation_date (never retrieved_at)."""
    obs_d = parse_market_date(observation_date)
    if obs_d is None:
        return {"priceAgeDays": None, "freshnessStatus": "unavailable", "isStale": False}

    ref_d = reference_date or date.today()
    age_days = max(0, (ref_d - obs_d).days)
    fresh_days = int(MANDI_API_CONFIG["fresh_price_days"])

    raw_stale = (os.environ.get("MANDI_PRICE_STALE_DAYS") or "").strip()
    try:
        stale_days = (
            int(raw_stale)
            if raw_stale and raw_stale.lower() not in ("not used", "leave unset")
            else int(MANDI_API_CONFIG["stale_price_days"])
        )
    except ValueError:
        stale_days = int(MANDI_API_CONFIG["stale_price_days"])

    if age_days <= fresh_days:
        return {"priceAgeDays": age_days, "freshnessStatus": "fresh", "isStale": False}
    if age_days <= stale_days:
        return {"priceAgeDays": age_days, "freshnessStatus": "aging", "isStale": False}
    return {"priceAgeDays": age_days, "freshnessStatus": "stale", "isStale": True}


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


class UpstreamRateLimitError(RuntimeError):
    """Raised immediately when an upstream mandi API returns HTTP 429."""

    def __init__(self, message: str, retry_after_sec: int = 120):
        super().__init__(message)
        self.retry_after_sec = max(30, min(600, int(retry_after_sec)))


class UpstreamUnreachableError(RuntimeError):
    """Raised when an upstream mandi host refuses connections or cannot be reached."""


def _parse_retry_after_seconds(headers_obj: Any, default_sec: int = 120) -> int:
    try:
        raw = headers_obj.get("Retry-After") if headers_obj else None
        if raw and str(raw).strip().isdigit():
            return max(30, min(600, int(str(raw).strip())))
    except Exception:
        pass
    return default_sec


def _http_request_json(
    url: str,
    method: str = "GET",
    headers: Optional[Dict[str, str]] = None,
    json_body: Optional[Dict[str, Any]] = None,
    timeout: float = 8.0,
    max_retries: int = 2,
    transport: Optional[Callable[..., Tuple[int, str]]] = None,
) -> Dict[str, Any]:
    """Perform bounded HTTPS JSON call with safe retries and fail-fast on HTTP 429 rate limits."""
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

            if status_code == 429:
                raise UpstreamRateLimitError("HTTP Error 429: Too Many Requests", retry_after_sec=120)
            if status_code >= 500:
                raise RuntimeError(f"Transient upstream HTTP {status_code}")
            if status_code >= 400:
                raise ValueError(f"Mandi API rejected request with HTTP {status_code}")

            parsed = json.loads(body_text)
            if not isinstance(parsed, dict):
                raise ValueError("Mandi API returned non-object JSON response")
            return parsed
        except UpstreamRateLimitError:
            raise
        except urllib.error.HTTPError as exc:
            last_err = exc
            if exc.code == 429:
                retry_sec = _parse_retry_after_seconds(getattr(exc, "headers", None), default_sec=120)
                raise UpstreamRateLimitError(f"HTTP Error 429: Too Many Requests", retry_after_sec=retry_sec) from exc
            if exc.code in (400, 401, 403, 404):
                raise ValueError(f"Mandi API HTTP {exc.code}") from exc
        except urllib.error.URLError as exc:
            last_err = exc
            reason_str = str(getattr(exc, "reason", exc)).lower()
            if "connection refused" in reason_str or "name or service not known" in reason_str or "network is unreachable" in reason_str:
                raise UpstreamUnreachableError(str(exc)) from exc
        except (TimeoutError, json.JSONDecodeError, ValueError, RuntimeError) as exc:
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


def _dedupe_normalized_batch(records: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    seen = set()
    out: List[Dict[str, Any]] = []
    for rec in records:
        key = (
            rec["state"].lower(),
            rec["district"].lower(),
            rec["canonical_market_name"],
            rec["crop_id"],
            rec["variety"].lower(),
            rec["observation_date"],
            rec["data_source"],
        )
        if key not in seen:
            seen.add(key)
            out.append(rec)
    return out


_PROVIDER_COOLDOWNS: Dict[str, Dict[str, Any]] = {}


class MandiPriceService:
    """Coordinated Mandi Price Service with separated live/historical APIs, caching & SQLite fallback."""

    def __init__(
        self,
        db_path: str = DB_PATH,
        transport: Optional[Callable[..., Tuple[int, str]]] = None,
    ):
        self.db_path = db_path
        self.transport = transport

    def _get_provider_cooldown(self, provider_key: str) -> Optional[Dict[str, Any]]:
        """Return active cooldown metadata for live network calls (mocked transports bypass shared cooldown)."""
        if self.transport is not None:
            return None
        entry = _PROVIDER_COOLDOWNS.get(provider_key)
        if not entry:
            return None
        remaining = int(round(entry["until"] - time.monotonic()))
        if remaining <= 0:
            _PROVIDER_COOLDOWNS.pop(provider_key, None)
            return None
        return {
            "provider": provider_key,
            "error_code": entry["error_code"],
            "reason": entry["reason"],
            "retry_after_seconds": remaining,
        }

    def _set_provider_cooldown(self, provider_key: str, error_code: str, reason: str, ttl_seconds: int = 120) -> None:
        if self.transport is not None:
            return
        _PROVIDER_COOLDOWNS[provider_key] = {
            "until": time.monotonic() + max(15, ttl_seconds),
            "error_code": error_code,
            "reason": reason,
        }

    @staticmethod
    def _env_is_set(name: str) -> Optional[str]:
        val = (os.environ.get(name) or "").strip()
        if not val or " " in val or "\t" in val:
            return None
        low = val.lower()
        if low in (
            "not_used",
            "leave_unset",
            "unset",
            "none",
            "null",
            "false",
            "disabled",
            "optional",
            "na",
            "n/a",
            "placeholder",
            "your_api_key",
            "changeme",
            "todo",
        ) or (low.startswith("<") and low.endswith(">")):
            return None
        return val

    def configured_providers(self) -> Dict[str, bool]:
        return {
            "data_gov_in": bool(self._env_is_set("DATA_GOV_IN_API_KEY")),
            "ceda_agmarknet": bool(self._env_is_set("CEDA_AGMARKNET_API_KEY")),
        }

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
            "expires_at": row["expires_at"],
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
        timeout_override: Optional[float] = None,
        retries_override: Optional[int] = None,
        max_aliases: Optional[int] = None,
    ) -> List[Dict[str, Any]]:
        api_key = self._env_is_set("DATA_GOV_IN_API_KEY")
        if not api_key:
            return []

        resource_id = self._env_is_set("DATA_GOV_IN_RESOURCE_ID") or MANDI_API_CONFIG["data_gov_in_default_resource_id"]
        base_url = f"{MANDI_API_CONFIG['data_gov_in_base_url']}/{resource_id}"
        timeout = timeout_override if timeout_override is not None else float(MANDI_API_CONFIG["request_timeout_seconds"])
        retries = retries_override if retries_override is not None else int(MANDI_API_CONFIG["max_retries"])
        page_limit = int(MANDI_API_CONFIG.get("data_gov_in_page_limit", 200))
        max_records = int(MANDI_API_CONFIG.get("data_gov_in_max_records", 1000))

        commodity_candidates = commodity_names_for_crop(crop_id) if crop_id else [None]
        if max_aliases and len(commodity_candidates) > max_aliases:
            commodity_candidates = commodity_candidates[:max_aliases]
        retrieved_at = utc_now_iso()
        normalized: List[Dict[str, Any]] = []

        for commodity_name in commodity_candidates:
            offset = 0
            fetched_raw_for_candidate = 0
            while fetched_raw_for_candidate < max_records:
                params: Dict[str, Any] = {
                    "api-key": api_key,
                    "format": "json",
                    "limit": str(page_limit),
                    "offset": str(offset),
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
                if not records:
                    break

                fetched_raw_for_candidate += len(records)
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

                if len(records) < page_limit:
                    break
                offset += page_limit

            if normalized and commodity_name:
                break

        return _dedupe_normalized_batch(normalized)

    def _fetch_from_ceda(
        self,
        state: str,
        district: str,
        crop_id: Optional[str] = None,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        timeout_override: Optional[float] = None,
        retries_override: Optional[int] = None,
        max_aliases: Optional[int] = None,
    ) -> List[Dict[str, Any]]:
        api_key = self._env_is_set("CEDA_AGMARKNET_API_KEY")
        if not api_key:
            return []

        url = f"{MANDI_API_CONFIG['ceda_base_url']}/agmarknet/prices"
        timeout = timeout_override if timeout_override is not None else float(MANDI_API_CONFIG["request_timeout_seconds"])
        retries = retries_override if retries_override is not None else int(MANDI_API_CONFIG["max_retries"])
        commodity_candidates = commodity_names_for_crop(crop_id) if crop_id else [None]
        if max_aliases and len(commodity_candidates) > max_aliases:
            commodity_candidates = commodity_candidates[:max_aliases]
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
        return _dedupe_normalized_batch(normalized)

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
        """Attempt live external fetch using separated current vs historical pipelines.

        - Historical date-range queries (start_date / end_date): strictly use CEDA historical API,
          never substituting data.gov.in current-daily responses.
        - Current / exact-date queries: prefer data.gov.in for current daily prices (or CEDA for older dates / fallback).
        - Rate limits (HTTP 429) and connection-refused hosts enter bounded cooldowns to avoid retry storms.
        """
        resolved_state = state or (self._env_is_set("MANDI_API_DEFAULT_STATE") or MANDI_API_CONFIG["default_state"])
        providers = self.configured_providers()
        has_ceda = providers["ceda_agmarknet"]
        has_datagov = providers["data_gov_in"]
        is_range_query = bool(start_date or end_date)

        if not has_ceda and not has_datagov:
            return {
                "attempted": False,
                "status": "not_configured",
                "error_code": "api_not_configured",
                "source_used": "cached_db",
                "pipeline": "historical_range" if is_range_query else "current_daily",
                "configured_providers": providers,
                "records_fetched": 0,
                "fallback_reason": "No external mandi API key configured on server",
            }

        if is_range_query and not has_ceda:
            return {
                "attempted": False,
                "status": "historical_api_not_configured",
                "error_code": "historical_api_not_configured",
                "source_used": "cached_db",
                "pipeline": "historical_range",
                "configured_providers": providers,
                "records_fetched": 0,
                "fallback_reason": (
                    "Historical date-range API (CEDA_AGMARKNET_API_KEY) is not configured; "
                    "serving stored historical database records."
                ),
            }

        raw_ttl = self._env_is_set("MANDI_API_CACHE_TTL_MINUTES")
        try:
            ttl_minutes = int(raw_ttl) if raw_ttl else int(MANDI_API_CONFIG["cache_ttl_minutes"])
        except ValueError:
            ttl_minutes = int(MANDI_API_CONFIG["cache_ttl_minutes"])

        pipeline = "historical_range" if is_range_query else "current_or_date"
        req_params = {
            "pipeline": pipeline,
            "state": resolved_state,
            "district": district,
            "crop_id": crop_id,
            "market": market,
            "target_date": target_date,
            "start_date": start_date,
            "end_date": end_date,
        }
        cache_key = self._cache_key("ceda_or_datagov_v2", req_params)

        conn = get_connection(self.db_path)
        try:
            init_schema(conn)
            if not force_refresh:
                cached = self._read_cache(conn, cache_key)
                if cached is not None:
                    return {
                        "attempted": False,
                        "status": "cached_api",
                        "error_code": None,
                        "source_used": "cached_api",
                        "pipeline": pipeline,
                        "provider": cached["provider"],
                        "configured_providers": providers,
                        "records_fetched": len(cached["records"]),
                        "retrieved_at": cached["fetched_at"],
                        "cache_expires_at": cached["expires_at"],
                        "fallback_reason": None,
                    }

            errors: List[str] = []
            error_codes: List[str] = []
            retry_after_sec: Optional[int] = None
            fetched_records: List[Dict[str, Any]] = []
            provider_used: Optional[str] = None

            # Use tighter bounds on passive UI filter queries so page loads never hit Express proxy timeouts
            req_timeout = float(MANDI_API_CONFIG["request_timeout_seconds"]) if force_refresh else 4.5
            req_retries = int(MANDI_API_CONFIG["max_retries"]) if force_refresh else 1
            alias_cap = None if force_refresh else 2

            def _try_ceda() -> None:
                nonlocal fetched_records, provider_used, retry_after_sec
                cd = self._get_provider_cooldown("ceda_agmarknet")
                # Respect HTTP 429 rate-limit cooldown even on force_refresh; non-429 network errors can re-test on force_refresh
                if cd and (cd["error_code"] == "rate_limited" or not force_refresh):
                    error_codes.append(cd["error_code"])
                    retry_after_sec = cd["retry_after_seconds"]
                    errors.append(f"CEDA: {cd['reason']} (paused {cd['retry_after_seconds']}s)")
                    return
                try:
                    fetched_records = self._fetch_from_ceda(
                        state=resolved_state,
                        district=district,
                        crop_id=crop_id,
                        start_date=start_date if is_range_query else target_date,
                        end_date=end_date if is_range_query else target_date,
                        timeout_override=req_timeout,
                        retries_override=req_retries,
                        max_aliases=alias_cap,
                    )
                    provider_used = "CEDA Agmarknet"
                except UpstreamRateLimitError as exc:
                    error_codes.append("rate_limited")
                    retry_after_sec = exc.retry_after_sec
                    self._set_provider_cooldown("ceda_agmarknet", "rate_limited", str(exc), ttl_seconds=exc.retry_after_sec)
                    errors.append(f"CEDA: {exc}")
                except UpstreamUnreachableError as exc:
                    error_codes.append("upstream_unreachable")
                    self._set_provider_cooldown("ceda_agmarknet", "upstream_unreachable", "Connection refused / unreachable", ttl_seconds=120)
                    errors.append(f"CEDA: {exc}")
                except Exception as exc:
                    error_codes.append("upstream_error")
                    errors.append(f"CEDA: {exc}")

            def _try_datagov() -> None:
                nonlocal fetched_records, provider_used
                cd = self._get_provider_cooldown("data_gov_in")
                if cd and not force_refresh:
                    error_codes.append(cd["error_code"])
                    errors.append(f"data.gov.in: {cd['reason']} (paused {cd['retry_after_seconds']}s)")
                    return
                try:
                    fetched_records = self._fetch_from_data_gov_in(
                        state=resolved_state,
                        district=district,
                        crop_id=crop_id,
                        market=market,
                        target_date=target_date,
                        timeout_override=req_timeout,
                        retries_override=req_retries,
                        max_aliases=alias_cap,
                    )
                    provider_used = "data.gov.in AGMARKNET"
                except UpstreamRateLimitError as exc:
                    error_codes.append("rate_limited")
                    self._set_provider_cooldown("data_gov_in", "rate_limited", str(exc), ttl_seconds=exc.retry_after_sec)
                    errors.append(f"data.gov.in: {exc}")
                except UpstreamUnreachableError as exc:
                    error_codes.append("upstream_unreachable")
                    self._set_provider_cooldown("data_gov_in", "upstream_unreachable", "Connection refused / unreachable", ttl_seconds=120)
                    errors.append(f"data.gov.in: {exc}")
                except Exception as exc:
                    error_codes.append("upstream_error")
                    errors.append(f"data.gov.in: {exc}")

            if is_range_query:
                # Historical range pipeline: CEDA only (NEVER fall back to data.gov.in current daily prices!)
                _try_ceda()
            else:
                # Current / single-date pipeline
                parsed_target = parse_market_date(target_date) if target_date else None
                is_older_single_date = bool(parsed_target and (date.today() - parsed_target).days > 2)

                if has_ceda and (is_older_single_date or not has_datagov):
                    _try_ceda()

                if not fetched_records and has_datagov:
                    _try_datagov()

                if not fetched_records and has_ceda and provider_used != "CEDA Agmarknet":
                    _try_ceda()

            if fetched_records:
                persist_mandi_records(conn, fetched_records)
                self._write_cache(conn, cache_key, provider_used or "external_api", req_params, fetched_records, ttl_minutes)
                return {
                    "attempted": True,
                    "status": "live_api",
                    "error_code": None,
                    "source_used": "live_api",
                    "pipeline": pipeline,
                    "provider": provider_used,
                    "configured_providers": providers,
                    "records_fetched": len(fetched_records),
                    "retrieved_at": fetched_records[0]["retrieved_at"],
                    "fallback_reason": None,
                }

            if provider_used and not errors:
                self._write_cache(conn, cache_key, provider_used, req_params, [], min(ttl_minutes, 60))
                return {
                    "attempted": True,
                    "status": "no_records",
                    "error_code": "no_records",
                    "source_used": "cached_db",
                    "pipeline": pipeline,
                    "provider": provider_used,
                    "configured_providers": providers,
                    "records_fetched": 0,
                    "retrieved_at": utc_now_iso(),
                    "fallback_reason": "External API returned 0 matching records",
                }

            primary_error_code = (
                "rate_limited"
                if "rate_limited" in error_codes
                else "upstream_unreachable"
                if "upstream_unreachable" in error_codes
                else "upstream_error"
            )
            return {
                "attempted": not bool(error_codes and all("paused" in e for e in errors)),
                "status": "api_error_fallback",
                "error_code": primary_error_code,
                "retry_after_seconds": retry_after_sec,
                "source_used": "cached_db",
                "pipeline": pipeline,
                "provider": None,
                "configured_providers": providers,
                "records_fetched": 0,
                "retrieved_at": utc_now_iso(),
                "fallback_reason": "; ".join(errors) if errors else "External API unavailable",
            }
        finally:
            conn.close()

    def _query_price_data_fallback(
        self,
        conn: sqlite3.Connection,
        district: str,
        crop_id: Optional[str] = None,
        market: Optional[str] = None,
        target_iso: Optional[str] = None,
        start_iso: Optional[str] = None,
        end_iso: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """Query legacy/current price_data table across exact-date, date-range, and unfiltered filters.

        Never represents undated price_data rows as dated historical observations.
        """
        p_clauses = ["LOWER(district) = LOWER(?)"]
        p_params: List[Any] = [district]

        if crop_id:
            p_clauses.append("crop_id = ?")
            p_params.append(crop_id)
        if market:
            p_clauses.append("LOWER(market_name) LIKE LOWER(?)")
            p_params.append(f"%{market.strip()}%")

        if target_iso:
            p_clauses.append("observation_date = ?")
            p_params.append(target_iso)
        elif start_iso or end_iso:
            # Dated rows only when date range filtering
            p_clauses.append("observation_date IS NOT NULL")
            if start_iso:
                p_clauses.append("observation_date >= ?")
                p_params.append(start_iso)
            if end_iso:
                p_clauses.append("observation_date <= ?")
                p_params.append(end_iso)

        raw_rows = conn.execute(
            f"SELECT * FROM price_data WHERE {' AND '.join(p_clauses)}",
            tuple(p_params),
        ).fetchall()

        out: List[Dict[str, Any]] = []
        for r in raw_rows:
            d = dict(r)
            if not d.get("observation_date") and d.get("latest_date"):
                parsed = format_iso_date(d["latest_date"])
                if parsed:
                    d["observation_date"] = parsed
            # Enforce exact/range match even if observation_date had only latest_date initially
            obs_iso = d.get("observation_date")
            if target_iso and obs_iso != target_iso:
                continue
            if (start_iso or end_iso) and not obs_iso:
                continue
            if start_iso and obs_iso and obs_iso < start_iso:
                continue
            if end_iso and obs_iso and obs_iso > end_iso:
                continue
            out.append(d)
        return out

    def query_trend_rows(
        self,
        district: str,
        crop_id: Optional[str] = None,
        market: Optional[str] = None,
        anchor_date: Optional[str] = None,
        lookback_days: int = 365,
    ) -> List[Dict[str, Any]]:
        """Query unfiltered dated history independently of display date/range filters for 90d trend math."""
        conn = get_connection(self.db_path)
        try:
            init_schema(conn)
            clauses = ["LOWER(district) = LOWER(?)", "observation_date IS NOT NULL"]
            params: List[Any] = [district]
            if crop_id:
                clauses.append("crop_id = ?")
                params.append(crop_id)
            if market:
                canon_m = canonicalize_market_name(market)
                clauses.append("(LOWER(market_name) LIKE LOWER(?) OR canonical_market_name = ?)")
                params.extend([f"%{market.strip()}%", canon_m])

            if anchor_date:
                anchor_iso = format_iso_date(anchor_date)
                if anchor_iso:
                    clauses.append("observation_date <= ?")
                    params.append(anchor_iso)
                    anchor_d = parse_market_date(anchor_iso)
                    if anchor_d and lookback_days > 0:
                        min_iso = (anchor_d - timedelta(days=lookback_days)).strftime("%Y-%m-%d")
                        clauses.append("observation_date >= ?")
                        params.append(min_iso)

            hist_rows = [
                dict(r)
                for r in conn.execute(
                    f"""
                    SELECT * FROM mandi_price_history
                    WHERE {' AND '.join(clauses)}
                    ORDER BY observation_date DESC, retrieved_at DESC
                    """,
                    tuple(params),
                ).fetchall()
            ]
            fallback_rows = self._query_price_data_fallback(
                conn,
                district=district,
                crop_id=crop_id,
                market=market,
                start_iso=(
                    (parse_market_date(anchor_date) - timedelta(days=lookback_days)).strftime("%Y-%m-%d")
                    if anchor_date and parse_market_date(anchor_date) and lookback_days > 0
                    else None
                ),
                end_iso=format_iso_date(anchor_date) if anchor_date else None,
            )
            fallback_dated = [r for r in fallback_rows if r.get("observation_date")]

            seen = {
                (
                    canonicalize_market_name(r.get("market_name")),
                    r.get("crop_id"),
                    r.get("observation_date"),
                    (r.get("variety") or "FAQ").lower(),
                )
                for r in hist_rows
            }
            for r in fallback_dated:
                k = (
                    canonicalize_market_name(r.get("market_name")),
                    r.get("crop_id"),
                    r.get("observation_date"),
                    (r.get("variety") or "FAQ").lower(),
                )
                if k not in seen:
                    seen.add(k)
                    hist_rows.append(r)
            return hist_rows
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
        """Query dated market prices with strict exact-date handling and unified DB fallback."""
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

            # Unified fallback into price_data across BOTH date-filtered and unfiltered queries
            fallback_rows = self._query_price_data_fallback(
                conn,
                district=district,
                crop_id=crop_id,
                market=market,
                target_iso=target_iso,
                start_iso=start_iso,
                end_iso=end_iso,
            )
            if fallback_rows:
                seen = {
                    (
                        canonicalize_market_name(r.get("market_name")),
                        r.get("crop_id"),
                        r.get("observation_date"),
                        (r.get("variety") or "FAQ").lower(),
                    )
                    for r in rows
                }
                for fb in fallback_rows:
                    k = (
                        canonicalize_market_name(fb.get("market_name")),
                        fb.get("crop_id"),
                        fb.get("observation_date"),
                        (fb.get("variety") or "FAQ").lower(),
                    )
                    if k not in seen:
                        seen.add(k)
                        rows.append(fb)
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

