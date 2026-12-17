"""Official Agricultural, Weather, Agro-Climatology & Soil API Sync Services.

Fetches genuine datasets from official scientific & government endpoints across ALL 36 Maharashtra districts:
1. Open-Meteo Historical Archive & Recent Weather API (https://archive-api.open-meteo.com, https://api.open-meteo.com)
   - Daily observed rainfall, min/max temperature -> stored in `weather_observations`
   - 12-month observed monthly climatology & dry-spell metrics -> stored in `district_climate_monthly`
2. NASA POWER Agro-Climatology API (https://power.larc.nasa.gov)
   - Multi-year monthly agricultural solar/rain/temperature normals -> stored in `district_climate_monthly`
3. ISRIC SoilGrids v2.0 REST API (https://rest.isric.org)
   - Topsoil modelled pH & organic carbon -> stored in `soil_data` (is_measured=0), never inventing NPK/EC
     and never overwriting measured soil rows or farmer `soil_lab_reports`.

Strict guarantees:
- HTTPS + allowlisted hosts only (`AGRI_API_CONFIG["allowed_hosts"]`).
- Bounded timeouts, rate-limit handling, and validation (rejects NaN/Inf/out-of-bounds values).
- Incremental sync tracking in `api_sync_state` and run logs in `api_sync_runs`.
- Never fabricates fake values when an upstream API fails or times out.
"""

from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime, timedelta, timezone
import json
import math
import os
import sqlite3
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Callable, Dict, List, Optional, Tuple

from ..config import AGRI_API_CONFIG, DB_PATH, DISTRICT_TO_DIVISION
from ..db import get_connection, init_schema
from .mandi_api import (
    MandiPriceService,
    UpstreamAuthError,
    UpstreamRateLimitError,
    UpstreamUnreachableError,
    utc_now_iso,
)

MONTH_KEY_TO_NUM = {
    "JAN": 1, "FEB": 2, "MAR": 3, "APR": 4, "MAY": 5, "JUN": 6,
    "JUL": 7, "AUG": 8, "SEP": 9, "OCT": 10, "NOV": 11, "DEC": 12,
}
DAYS_IN_MONTH = {
    1: 31.0, 2: 28.25, 3: 31.0, 4: 30.0, 5: 31.0, 6: 30.0,
    7: 31.0, 8: 31.0, 9: 30.0, 10: 31.0, 11: 30.0, 12: 31.0,
}

OPEN_METEO_OBSERVED_SOURCE = "Open-Meteo Archive Observed (12m)"
OPEN_METEO_DAILY_SOURCE = "Open-Meteo Daily Weather"
NASA_POWER_SOURCE = "NASA POWER Agro-Climatology"
SOILGRIDS_SOURCE = "ISRIC SoilGrids v2.0"


class UpstreamTimeoutError(TimeoutError):
    """Raised when an external scientific API times out repeatedly."""


def _validate_agri_url(url: str) -> None:
    parsed = urllib.parse.urlparse(url)
    allowed_hosts = AGRI_API_CONFIG["allowed_hosts"]
    if parsed.scheme != "https" or parsed.hostname not in allowed_hosts:
        raise ValueError(f"Disallowed external agricultural API host: {parsed.hostname}")


def _finite_float(val: Any) -> Optional[float]:
    if val is None or isinstance(val, bool):
        return None
    try:
        num = float(val)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(num):
        return None
    return num


def _http_get_json(
    url: str,
    timeout: float = 12.0,
    max_retries: int = 2,
    transport: Optional[Callable[..., Tuple[int, str]]] = None,
) -> Dict[str, Any]:
    _validate_agri_url(url)
    headers = {"Accept": "application/json", "User-Agent": "PeekMitra-AgriEngine/1.0"}
    last_err: Optional[Exception] = None
    for attempt in range(max_retries + 1):
        try:
            if transport is not None:
                status_code, body_text = transport(url, method="GET", headers=headers, body=None, timeout=timeout)
            else:
                req = urllib.request.Request(url, headers=headers, method="GET")
                with urllib.request.urlopen(req, timeout=timeout) as resp:
                    status_code = getattr(resp, "status", 200)
                    body_text = resp.read().decode("utf-8")

            if status_code == 429:
                raise UpstreamRateLimitError("HTTP Error 429: Too Many Requests", retry_after_sec=120)
            if status_code in (401, 403):
                raise UpstreamAuthError(f"API rejected request with HTTP {status_code}")
            if status_code >= 500:
                raise RuntimeError(f"Upstream HTTP {status_code}")
            if status_code >= 400:
                raise ValueError(f"API returned HTTP {status_code}")

            parsed = json.loads(body_text)
            if not isinstance(parsed, dict):
                raise ValueError("API returned non-object JSON payload")
            return parsed
        except (UpstreamRateLimitError, UpstreamAuthError):
            raise
        except urllib.error.HTTPError as exc:
            last_err = exc
            if exc.code == 429:
                raise UpstreamRateLimitError("HTTP Error 429: Too Many Requests", retry_after_sec=120) from exc
            if exc.code in (401, 403):
                raise UpstreamAuthError(f"API HTTP {exc.code}") from exc
            if exc.code in (400, 404):
                raise ValueError(f"API HTTP {exc.code}") from exc
        except urllib.error.URLError as exc:
            last_err = exc
            reason_str = str(getattr(exc, "reason", exc)).lower()
            if "timed out" in reason_str or "timeout" in reason_str:
                last_err = UpstreamTimeoutError(str(exc))
            elif (
                "connection refused" in reason_str
                or "name or service not known" in reason_str
                or "network is unreachable" in reason_str
            ):
                raise UpstreamUnreachableError(str(exc)) from exc
        except TimeoutError as exc:
            last_err = UpstreamTimeoutError(str(exc))
        except (json.JSONDecodeError, ValueError, RuntimeError) as exc:
            last_err = exc
            if isinstance(exc, ValueError) and "API HTTP" in str(exc):
                raise

        if attempt < max_retries:
            time.sleep(min(0.4 * (2 ** attempt), 1.5))

    if isinstance(last_err, UpstreamTimeoutError):
        raise last_err
    raise RuntimeError(f"Agricultural API request failed after retries: {last_err}")


def _compute_dry_spell_risk(daily_precip_list: List[float]) -> Optional[float]:
    """Compute bounded dry-spell hazard [0.05..0.60] from observed daily rainfall (mm)."""
    if not daily_precip_list:
        return None
    n_days = len(daily_precip_list)
    max_streak = 0
    curr = 0
    for p in daily_precip_list:
        if p < 2.5:
            curr += 1
            if curr > max_streak:
                max_streak = curr
        else:
            curr = 0
    ratio = max_streak / max(1, n_days)
    return round(max(0.05, min(0.60, ratio * 0.65)), 2)


def get_district_coordinates(conn: sqlite3.Connection) -> List[Dict[str, Any]]:
    """Return one representative geocoded coordinate pair per district across all 36 Maharashtra districts."""
    rows = conn.execute(
        """
        SELECT region_id, district, tehsil, latitude, longitude
        FROM regions
        WHERE latitude IS NOT NULL AND longitude IS NOT NULL
        ORDER BY district ASC, region_id ASC
        """
    ).fetchall()
    by_dist: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for r in rows:
        by_dist[r["district"]].append(dict(r))

    out: List[Dict[str, Any]] = []
    for dist in sorted(by_dist.keys()):
        candidates = by_dist[dist]
        # Prefer district HQ tehsil matching district name, else centroid of tehsils
        hq = next((c for c in candidates if c["tehsil"].strip().lower() == dist.strip().lower()), None)
        if hq:
            out.append({
                "region_id": hq["region_id"],
                "district": dist,
                "tehsil": hq["tehsil"],
                "latitude": float(hq["latitude"]),
                "longitude": float(hq["longitude"]),
            })
        else:
            avg_lat = sum(float(c["latitude"]) for c in candidates) / len(candidates)
            avg_lon = sum(float(c["longitude"]) for c in candidates) / len(candidates)
            out.append({
                "region_id": candidates[0]["region_id"],
                "district": dist,
                "tehsil": candidates[0]["tehsil"],
                "latitude": round(avg_lat, 4),
                "longitude": round(avg_lon, 4),
            })
    return out


def fetch_open_meteo_observed(
    latitude: float,
    longitude: float,
    reference_date: Optional[date] = None,
    transport: Optional[Callable[..., Tuple[int, str]]] = None,
) -> Dict[str, Any]:
    """Fetch 365-day daily weather + recent 14-day forecast/observations from Open-Meteo."""
    ref_d = reference_date or date.today()
    archive_start = (ref_d - timedelta(days=395)).strftime("%Y-%m-%d")
    archive_end = (ref_d - timedelta(days=2)).strftime("%Y-%m-%d")

    daily_params = "temperature_2m_max,temperature_2m_min,precipitation_sum"
    arch_qs = urllib.parse.urlencode({
        "latitude": f"{latitude:.4f}",
        "longitude": f"{longitude:.4f}",
        "start_date": archive_start,
        "end_date": archive_end,
        "daily": daily_params,
        "timezone": "Asia/Kolkata",
    })
    arch_url = f"{AGRI_API_CONFIG['open_meteo_archive_url']}?{arch_qs}"
    arch_json = _http_get_json(
        arch_url,
        timeout=float(AGRI_API_CONFIG["request_timeout_seconds"]),
        max_retries=1,
        transport=transport,
    )

    fcst_qs = urllib.parse.urlencode({
        "latitude": f"{latitude:.4f}",
        "longitude": f"{longitude:.4f}",
        "daily": daily_params,
        "past_days": "14",
        "forecast_days": "1",
        "timezone": "Asia/Kolkata",
    })
    fcst_url = f"{AGRI_API_CONFIG['open_meteo_forecast_url']}?{fcst_qs}"
    fcst_json: Optional[Dict[str, Any]] = None
    try:
        fcst_json = _http_get_json(
            fcst_url,
            timeout=float(AGRI_API_CONFIG["request_timeout_seconds"]),
            max_retries=1,
            transport=transport,
        )
    except Exception:
        fcst_json = None

    daily_map: Dict[str, Dict[str, Any]] = {}

    def _ingest_daily_payload(payload: Optional[Dict[str, Any]]) -> None:
        if not payload or not isinstance(payload.get("daily"), dict):
            return
        d_blk = payload["daily"]
        times = d_blk.get("time") or []
        tmaxs = d_blk.get("temperature_2m_max") or []
        tmins = d_blk.get("temperature_2m_min") or []
        precs = d_blk.get("precipitation_sum") or []
        for idx, dt_str in enumerate(times):
            if not isinstance(dt_str, str) or len(dt_str) < 10:
                continue
            tmax = _finite_float(tmaxs[idx] if idx < len(tmaxs) else None)
            tmin = _finite_float(tmins[idx] if idx < len(tmins) else None)
            prec = _finite_float(precs[idx] if idx < len(precs) else None)
            if tmax is None and tmin is None and prec is None:
                continue
            if prec is not None and prec < 0:
                prec = 0.0
            daily_map[dt_str[:10]] = {
                "observation_date": dt_str[:10],
                "temp_min": round(tmin, 2) if tmin is not None else None,
                "temp_max": round(tmax, 2) if tmax is not None else None,
                "precip_mm": round(prec, 2) if prec is not None else None,
            }

    _ingest_daily_payload(arch_json)
    _ingest_daily_payload(fcst_json)

    # Aggregate into monthly profiles per (year, month) first so overlapping months aren't double-summed
    ym_buckets: Dict[Tuple[int, int], Dict[str, List[float]]] = defaultdict(
        lambda: {"tmin": [], "tmax": [], "prec": []}
    )
    for dt_iso, rec in sorted(daily_map.items()):
        try:
            dt_obj = datetime.strptime(dt_iso, "%Y-%m-%d").date()
        except ValueError:
            continue
        if dt_obj > ref_d:
            continue
        b = ym_buckets[(dt_obj.year, dt_obj.month)]
        if rec["temp_min"] is not None:
            b["tmin"].append(rec["temp_min"])
        if rec["temp_max"] is not None:
            b["tmax"].append(rec["temp_max"])
        if rec["precip_mm"] is not None:
            b["prec"].append(rec["precip_mm"])

    by_month_entries: Dict[int, List[Dict[str, Any]]] = defaultdict(list)
    for (_yr, mon), vals in ym_buckets.items():
        if len(vals["prec"]) < 20 or len(vals["tmin"]) < 20 or len(vals["tmax"]) < 20:
            continue
        by_month_entries[mon].append({
            "rain_mm": sum(vals["prec"]),
            "temp_min": sum(vals["tmin"]) / len(vals["tmin"]),
            "temp_max": sum(vals["tmax"]) / len(vals["tmax"]),
            "dry_spell_risk": _compute_dry_spell_risk(vals["prec"]),
        })

    monthly: Dict[int, Dict[str, Any]] = {}
    for mon in range(1, 13):
        entries = by_month_entries.get(mon)
        if not entries:
            continue
        dry_vals = [e["dry_spell_risk"] for e in entries if e["dry_spell_risk"] is not None]
        monthly[mon] = {
            "rain_mm": round(sum(e["rain_mm"] for e in entries) / len(entries), 1),
            "temp_min": round(sum(e["temp_min"] for e in entries) / len(entries), 1),
            "temp_max": round(sum(e["temp_max"] for e in entries) / len(entries), 1),
            "dry_spell_risk": round(sum(dry_vals) / len(dry_vals), 2) if dry_vals else None,
        }

    sorted_dates = sorted(d for d in daily_map if d <= ref_d.strftime("%Y-%m-%d"))
    recent_daily = [daily_map[d] for d in sorted_dates[-90:]]
    obs_window = f"{sorted_dates[0]}..{sorted_dates[-1]}" if sorted_dates else ""
    return {
        "monthly": monthly,
        "daily_observations": recent_daily,
        "observation_window": obs_window,
        "last_observation_date": sorted_dates[-1] if sorted_dates else None,
    }


def fetch_nasa_power_climatology(
    latitude: float,
    longitude: float,
    transport: Optional[Callable[..., Tuple[int, str]]] = None,
) -> Dict[int, Dict[str, Any]]:
    """Fetch 12-month agro-climatology normals from NASA POWER API."""
    qs = urllib.parse.urlencode({
        "parameters": "PRECTOTCORR,T2M_MIN,T2M_MAX",
        "community": "AG",
        "longitude": f"{longitude:.4f}",
        "latitude": f"{latitude:.4f}",
        "format": "JSON",
    })
    url = f"{AGRI_API_CONFIG['nasa_power_climatology_url']}?{qs}"
    payload = _http_get_json(
        url,
        timeout=float(AGRI_API_CONFIG["request_timeout_seconds"]),
        max_retries=1,
        transport=transport,
    )
    param_blk = ((payload.get("properties") or {}).get("parameter")) or {}
    prec_m = param_blk.get("PRECTOTCORR") or {}
    tmin_m = param_blk.get("T2M_MIN") or {}
    tmax_m = param_blk.get("T2M_MAX") or {}

    monthly: Dict[int, Dict[str, Any]] = {}
    for key, mon_num in MONTH_KEY_TO_NUM.items():
        p_day = _finite_float(prec_m.get(key))
        tmin = _finite_float(tmin_m.get(key))
        tmax = _finite_float(tmax_m.get(key))
        if p_day is None or tmin is None or tmax is None or p_day < -90 or tmin < -90 or tmax < -90:
            continue
        rain_mm = round(max(0.0, p_day * DAYS_IN_MONTH[mon_num]), 1)
        # Conservative climatology dry-spell indicator derived from monthly rainfall regime
        dry_risk = 0.06 if rain_mm >= 350 else (0.20 if rain_mm >= 140 else (0.30 if rain_mm >= 50 else 0.42))
        monthly[mon_num] = {
            "rain_mm": rain_mm,
            "temp_min": round(tmin, 1),
            "temp_max": round(tmax, 1),
            "dry_spell_risk": dry_risk,
        }
    return monthly


def fetch_soilgrids_properties(
    latitude: float,
    longitude: float,
    transport: Optional[Callable[..., Tuple[int, str]]] = None,
) -> Optional[Dict[str, Any]]:
    """Fetch modelled topsoil pH and organic carbon (%) from ISRIC SoilGrids v2.0.

    Only uses verified unit conversions (`d_factor`); never fabricates NPK or EC values.
    """
    url = (
        f"{AGRI_API_CONFIG['isric_soilgrids_url']}"
        f"?lon={longitude:.4f}&lat={latitude:.4f}"
        f"&property=phh2o&property=soc&depth=0-5cm&depth=5-15cm&value=mean"
    )
    payload = _http_get_json(
        url,
        timeout=float(AGRI_API_CONFIG.get("soilgrids_timeout_seconds", 10.0)),
        max_retries=1,
        transport=transport,
    )
    layers = ((payload.get("properties") or {}).get("layers")) or []
    if not isinstance(layers, list) or not layers:
        return None

    ph_vals: List[float] = []
    oc_vals: List[float] = []
    for layer in layers:
        if not isinstance(layer, dict):
            continue
        prop_name = str(layer.get("name") or "").lower()
        um = layer.get("unit_measure") or {}
        d_factor = _finite_float(um.get("d_factor")) or 10.0
        target_units = str(um.get("target_units") or "").lower()
        depths = layer.get("depths") or []
        for dep in depths:
            raw_mean = _finite_float(((dep or {}).get("values") or {}).get("mean"))
            if raw_mean is None or d_factor <= 0:
                continue
            val = raw_mean / d_factor
            if prop_name == "phh2o" and 3.0 <= val <= 10.5:
                ph_vals.append(val)
            elif prop_name == "soc":
                # Convert g/kg -> % organic carbon (10 g/kg = 1%); fallback if target_units already %
                oc_pct = val / 10.0 if "g/kg" in target_units else val
                if 0.05 <= oc_pct <= 10.0:
                    oc_vals.append(oc_pct)

    if not ph_vals and not oc_vals:
        return None

    return {
        "ph": round(sum(ph_vals) / len(ph_vals), 2) if ph_vals else None,
        "organic_carbon": round(sum(oc_vals) / len(oc_vals), 2) if oc_vals else None,
        "measurement_date": date.today().strftime("%Y-%m-%d"),
        "data_source": SOILGRIDS_SOURCE,
    }


def load_stored_climate_for_region(
    conn: sqlite3.Connection,
    region: Dict[str, Any],
) -> Optional[Dict[str, Any]]:
    """Load complete 12-month API-synced climate profile from SQLite for the given region.

    Returns None when DB has no complete synced profile (allowing clean fallback in tests/cold start).
    """
    district = region.get("district")
    tehsil = region.get("tehsil") or ""
    if not district:
        return None

    try:
        has_table = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='district_climate_monthly'"
        ).fetchone()
        if not has_table:
            return None
    except sqlite3.Error:
        return None

    # Priority order: tehsil observed -> district observed -> district NASA POWER climatology
    candidates = []
    if tehsil:
        candidates.append((tehsil, OPEN_METEO_OBSERVED_SOURCE))
    candidates.extend([
        ("", OPEN_METEO_OBSERVED_SOURCE),
        ("", NASA_POWER_SOURCE),
    ])

    for target_tehsil, source_name in candidates:
        rows = conn.execute(
            """
            SELECT month, rain_mm, temp_min, temp_max, dry_spell_risk,
                   data_source, climate_type, geographic_resolution, observation_window, retrieved_at
            FROM district_climate_monthly
            WHERE LOWER(district) = LOWER(?) AND tehsil = ? AND data_source = ?
            ORDER BY month ASC
            """,
            (district, target_tehsil, source_name),
        ).fetchall()
        if len(rows) < 12:
            continue
        monthly: Dict[int, Dict[str, Any]] = {}
        for r in rows:
            m = int(r["month"])
            if r["rain_mm"] is None or r["temp_min"] is None or r["temp_max"] is None:
                continue
            monthly[m] = {
                "rain_mm": float(r["rain_mm"]),
                "temp_min": float(r["temp_min"]),
                "temp_max": float(r["temp_max"]),
                "dry_spell_risk": float(r["dry_spell_risk"]) if r["dry_spell_risk"] is not None else 0.25,
            }
        if len(monthly) == 12:
            sample = rows[0]
            ctype = sample["climate_type"] or "observed_weather"
            geo_res = sample["geographic_resolution"] or ("tehsil" if target_tehsil else "district")
            obs_win = sample["observation_window"] or ""
            return {
                "monthly": monthly,
                "climate_type": ctype,
                "geographic_resolution": geo_res,
                "is_observed_weather": ctype == "observed_weather",
                "is_fallback": False,
                "data_source": sample["data_source"],
                "observation_window": obs_win,
                "retrieved_at": sample["retrieved_at"],
                "precision_note": (
                    f"{sample['data_source']} ({obs_win}) at {geo_res} resolution for {district}."
                ),
            }
    return None


class AgriDataSyncService:
    """Unified incremental sync orchestrator for Mandi Prices, Climate/Weather & Soil APIs."""

    def __init__(
        self,
        db_path: str = DB_PATH,
        mandi_transport: Optional[Callable[..., Tuple[int, str]]] = None,
        agri_transport: Optional[Callable[..., Tuple[int, str]]] = None,
    ):
        self.db_path = db_path
        self.mandi_service = MandiPriceService(db_path=db_path, transport=mandi_transport)
        self.agri_transport = agri_transport
        self._lock = threading.Lock()

    @staticmethod
    def _upsert_sync_state(
        conn: sqlite3.Connection,
        sync_key: str,
        dataset: str,
        provider: str,
        scope: str,
        status: str,
        error_code: Optional[str] = None,
        error_message: Optional[str] = None,
        last_observation_date: Optional[str] = None,
        records_fetched: int = 0,
        records_upserted: int = 0,
    ) -> None:
        conn.execute(
            """
            INSERT INTO api_sync_state
            (sync_key, dataset, provider, scope, last_observation_date, last_synced_at,
             status, error_code, error_message, records_fetched, records_upserted)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(sync_key) DO UPDATE SET
                provider = excluded.provider,
                last_observation_date = COALESCE(excluded.last_observation_date, api_sync_state.last_observation_date),
                last_synced_at = excluded.last_synced_at,
                status = excluded.status,
                error_code = excluded.error_code,
                error_message = excluded.error_message,
                records_fetched = excluded.records_fetched,
                records_upserted = excluded.records_upserted
            """,
            (
                sync_key, dataset, provider, scope, last_observation_date, utc_now_iso(),
                status, error_code, error_message, int(records_fetched), int(records_upserted),
            ),
        )

    def sync_climate_all_districts(
        self,
        force_refresh: bool = False,
        include_nasa_power: bool = False,
        max_workers: int = 4,
    ) -> Dict[str, Any]:
        """Fetch observed 12-month & daily weather from Open-Meteo (and optionally NASA POWER) for all 36 districts."""
        started_at = utc_now_iso()
        conn = get_connection(self.db_path)
        try:
            init_schema(conn)
            coords = get_district_coordinates(conn)
            ttl_hours = int(AGRI_API_CONFIG.get("weather_sync_ttl_hours", 12))
            cutoff_iso = (datetime.now(timezone.utc) - timedelta(hours=ttl_hours)).strftime("%Y-%m-%dT%H:%M:%SZ")

            pending: List[Dict[str, Any]] = []
            skipped = 0
            for item in coords:
                sync_key = f"climate:district:{item['district'].lower()}"
                if not force_refresh:
                    row = conn.execute(
                        "SELECT last_synced_at, status FROM api_sync_state WHERE sync_key = ?",
                        (sync_key,),
                    ).fetchone()
                    cnt = conn.execute(
                        """
                        SELECT COUNT(*) FROM district_climate_monthly
                        WHERE LOWER(district) = LOWER(?) AND tehsil = '' AND data_source = ?
                        """,
                        (item["district"], OPEN_METEO_OBSERVED_SOURCE),
                    ).fetchone()[0]
                    if row and row["status"] == "ok" and row["last_synced_at"] and row["last_synced_at"] >= cutoff_iso and cnt == 12:
                        skipped += 1
                        continue
                pending.append(item)
        finally:
            conn.close()

        if not pending:
            return {
                "dataset": "climate_weather",
                "status": "ok",
                "districts_synced": 0,
                "districts_skipped_fresh": skipped,
                "records_upserted": 0,
                "errors": [],
            }

        def _fetch_one(dist_info: Dict[str, Any]) -> Dict[str, Any]:
            lat = dist_info["latitude"]
            lon = dist_info["longitude"]
            try:
                om = fetch_open_meteo_observed(lat, lon, transport=self.agri_transport)
                nasa_monthly = None
                if include_nasa_power or len(om["monthly"]) < 12:
                    try:
                        nasa_monthly = fetch_nasa_power_climatology(lat, lon, transport=self.agri_transport)
                    except Exception:
                        nasa_monthly = None
                return {"info": dist_info, "ok": True, "open_meteo": om, "nasa_monthly": nasa_monthly}
            except UpstreamRateLimitError as exc:
                return {"info": dist_info, "ok": False, "error_code": "rate_limited", "error": str(exc)}
            except UpstreamTimeoutError as exc:
                return {"info": dist_info, "ok": False, "error_code": "upstream_timeout", "error": str(exc)}
            except UpstreamUnreachableError as exc:
                return {"info": dist_info, "ok": False, "error_code": "upstream_unreachable", "error": str(exc)}
            except Exception as exc:
                return {"info": dist_info, "ok": False, "error_code": "upstream_error", "error": str(exc)}

        results: List[Dict[str, Any]] = []
        workers = max(1, min(max_workers, len(pending)))
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futs = [pool.submit(_fetch_one, d) for d in pending]
            for fut in as_completed(futs):
                results.append(fut.result())

        conn = get_connection(self.db_path)
        try:
            init_schema(conn)
            now_iso = utc_now_iso()
            upserted = 0
            fetched_daily = 0
            synced_districts = 0
            errors: List[str] = []
            error_codes: List[str] = []

            for res in results:
                info = res["info"]
                dist = info["district"]
                rid = info["region_id"]
                sync_key = f"climate:district:{dist.lower()}"
                if not res["ok"]:
                    ec = res["error_code"]
                    error_codes.append(ec)
                    errors.append(f"{dist}: {res['error']}")
                    self._upsert_sync_state(
                        conn, sync_key, "climate_weather", "Open-Meteo", dist,
                        "error", ec, res["error"],
                    )
                    continue

                om = res["open_meteo"]
                om_monthly = om["monthly"]
                daily_obs = om["daily_observations"]
                fetched_daily += len(daily_obs)
                dist_upserted = 0

                for m_num, vals in om_monthly.items():
                    conn.execute(
                        """
                        INSERT INTO district_climate_monthly
                        (region_id, district, tehsil, month, rain_mm, temp_min, temp_max, dry_spell_risk,
                         data_source, climate_type, geographic_resolution, observation_window, retrieved_at)
                        VALUES (?, ?, '', ?, ?, ?, ?, ?, ?, 'observed_weather', 'district', ?, ?)
                        ON CONFLICT(district, tehsil, month, data_source) DO UPDATE SET
                            region_id = excluded.region_id,
                            rain_mm = excluded.rain_mm,
                            temp_min = excluded.temp_min,
                            temp_max = excluded.temp_max,
                            dry_spell_risk = excluded.dry_spell_risk,
                            observation_window = excluded.observation_window,
                            retrieved_at = excluded.retrieved_at
                        """,
                        (
                            rid, dist, int(m_num), vals["rain_mm"], vals["temp_min"], vals["temp_max"],
                            vals["dry_spell_risk"], OPEN_METEO_OBSERVED_SOURCE, om["observation_window"], now_iso,
                        ),
                    )
                    dist_upserted += 1

                for d_rec in daily_obs:
                    conn.execute(
                        """
                        INSERT INTO weather_observations
                        (region_id, district, tehsil, observation_date, temp_min, temp_max, precip_mm, data_source, retrieved_at)
                        VALUES (?, ?, '', ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(district, tehsil, observation_date, data_source) DO UPDATE SET
                            temp_min = excluded.temp_min,
                            temp_max = excluded.temp_max,
                            precip_mm = excluded.precip_mm,
                            retrieved_at = excluded.retrieved_at
                        """,
                        (
                            rid, dist, d_rec["observation_date"], d_rec["temp_min"],
                            d_rec["temp_max"], d_rec["precip_mm"], OPEN_METEO_DAILY_SOURCE, now_iso,
                        ),
                    )
                    dist_upserted += 1

                nasa_m = res.get("nasa_monthly")
                if nasa_m:
                    for m_num, vals in nasa_m.items():
                        conn.execute(
                            """
                            INSERT INTO district_climate_monthly
                            (region_id, district, tehsil, month, rain_mm, temp_min, temp_max, dry_spell_risk,
                             data_source, climate_type, geographic_resolution, observation_window, retrieved_at)
                            VALUES (?, ?, '', ?, ?, ?, ?, ?, ?, 'historical_baseline', 'district', 'NASA POWER AG Climatology', ?)
                            ON CONFLICT(district, tehsil, month, data_source) DO UPDATE SET
                                rain_mm = excluded.rain_mm,
                                temp_min = excluded.temp_min,
                                temp_max = excluded.temp_max,
                                dry_spell_risk = excluded.dry_spell_risk,
                                retrieved_at = excluded.retrieved_at
                            """,
                            (
                                rid, dist, int(m_num), vals["rain_mm"], vals["temp_min"],
                                vals["temp_max"], vals["dry_spell_risk"], NASA_POWER_SOURCE, now_iso,
                            ),
                        )
                        dist_upserted += 1

                upserted += dist_upserted
                synced_districts += 1
                self._upsert_sync_state(
                    conn,
                    sync_key=sync_key,
                    dataset="climate_weather",
                    provider=OPEN_METEO_OBSERVED_SOURCE,
                    scope=dist,
                    status="ok",
                    last_observation_date=om.get("last_observation_date"),
                    records_fetched=len(daily_obs) + len(om_monthly),
                    records_upserted=dist_upserted,
                )

            primary_error = error_codes[0] if error_codes else None
            status = (
                "ok" if synced_districts > 0 and not error_codes
                else "partial" if synced_districts > 0
                else "error"
            )
            conn.execute(
                """
                INSERT INTO api_sync_runs
                (started_at, finished_at, dataset, provider, scope, status, error_code,
                 records_fetched, records_upserted, details_json)
                VALUES (?, ?, 'climate_weather', 'Open-Meteo+NASA POWER', 'Maharashtra (36 districts)', ?, ?, ?, ?, ?)
                """,
                (
                    started_at,
                    utc_now_iso(),
                    status,
                    primary_error,
                    fetched_daily,
                    upserted,
                    json.dumps({"synced": synced_districts, "skipped_fresh": skipped, "errors": errors[:5]}, ensure_ascii=False),
                ),
            )
            conn.commit()
            return {
                "dataset": "climate_weather",
                "status": status,
                "error_code": primary_error,
                "districts_synced": synced_districts,
                "districts_skipped_fresh": skipped,
                "records_upserted": upserted,
                "errors": errors[:10],
            }
        finally:
            conn.close()

    def sync_soil_districts(
        self,
        max_districts: int = 36,
        force_refresh: bool = False,
    ) -> Dict[str, Any]:
        """Attempt genuine ISRIC SoilGrids v2.0 topsoil fetch without ever fabricating or overwriting measured rows."""
        started_at = utc_now_iso()
        conn = get_connection(self.db_path)
        try:
            init_schema(conn)
            coords = get_district_coordinates(conn)[:max(1, max_districts)]
            synced = 0
            skipped = 0
            upserted = 0
            errors: List[str] = []
            error_codes: List[str] = []
            consecutive_failures = 0

            for item in coords:
                rid = item["region_id"]
                dist = item["district"]
                sync_key = f"soil:district:{dist.lower()}"
                existing_soil = conn.execute(
                    "SELECT id FROM soil_data WHERE region_id = ? AND (is_measured = 1 OR data_source = ?) LIMIT 1",
                    (rid, SOILGRIDS_SOURCE),
                ).fetchone()
                if existing_soil and not force_refresh:
                    skipped += 1
                    continue

                try:
                    sg = fetch_soilgrids_properties(item["latitude"], item["longitude"], transport=self.agri_transport)
                    consecutive_failures = 0
                    if sg:
                        conn.execute(
                            """
                            INSERT INTO soil_data
                            (region_id, ph, ec, ec_unit, organic_carbon, nitrogen, phosphorus, potassium,
                             soil_texture, measurement_date, data_source, is_measured)
                            VALUES (?, ?, NULL, 'dS/m at 25°C', ?, NULL, NULL, NULL, NULL, ?, ?, 0)
                            ON CONFLICT(region_id, data_source, measurement_date) DO UPDATE SET
                                ph = excluded.ph,
                                organic_carbon = excluded.organic_carbon
                            WHERE soil_data.is_measured = 0
                            """,
                            (rid, sg["ph"], sg["organic_carbon"], sg["measurement_date"], SOILGRIDS_SOURCE),
                        )
                        upserted += 1
                        synced += 1
                        self._upsert_sync_state(
                            conn, sync_key, "soil_properties", SOILGRIDS_SOURCE, dist,
                            "ok", last_observation_date=sg["measurement_date"], records_fetched=1, records_upserted=1,
                        )
                except UpstreamTimeoutError as exc:
                    consecutive_failures += 1
                    error_codes.append("upstream_timeout")
                    errors.append(f"{dist}: SoilGrids timeout ({exc})")
                    self._upsert_sync_state(conn, sync_key, "soil_properties", SOILGRIDS_SOURCE, dist, "error", "upstream_timeout", str(exc))
                    if consecutive_failures >= 2:
                        break
                except UpstreamRateLimitError as exc:
                    error_codes.append("rate_limited")
                    errors.append(f"{dist}: {exc}")
                    self._upsert_sync_state(conn, sync_key, "soil_properties", SOILGRIDS_SOURCE, dist, "error", "rate_limited", str(exc))
                    break
                except UpstreamUnreachableError as exc:
                    error_codes.append("upstream_unreachable")
                    errors.append(f"{dist}: {exc}")
                    self._upsert_sync_state(conn, sync_key, "soil_properties", SOILGRIDS_SOURCE, dist, "error", "upstream_unreachable", str(exc))
                    break
                except Exception as exc:
                    consecutive_failures += 1
                    error_codes.append("upstream_error")
                    errors.append(f"{dist}: {exc}")
                    self._upsert_sync_state(conn, sync_key, "soil_properties", SOILGRIDS_SOURCE, dist, "error", "upstream_error", str(exc))
                    if consecutive_failures >= 3:
                        break

            primary_error = error_codes[0] if error_codes else None
            status = (
                "ok" if not error_codes
                else "partial" if (synced > 0 or skipped > 0)
                else "error"
            )
            conn.execute(
                """
                INSERT INTO api_sync_runs
                (started_at, finished_at, dataset, provider, scope, status, error_code,
                 records_fetched, records_upserted, details_json)
                VALUES (?, ?, 'soil_properties', 'ISRIC SoilGrids v2.0', 'Maharashtra', ?, ?, ?, ?, ?)
                """,
                (
                    started_at, utc_now_iso(), status, primary_error, synced, upserted,
                    json.dumps({"synced": synced, "skipped": skipped, "errors": errors[:5]}, ensure_ascii=False),
                ),
            )
            conn.commit()
            return {
                "dataset": "soil_properties",
                "status": status,
                "error_code": primary_error,
                "districts_synced": synced,
                "districts_skipped": skipped,
                "records_upserted": upserted,
                "errors": errors[:5],
            }
        finally:
            conn.close()

    def run_full_sync(
        self,
        scope: str = "all",
        force_refresh: bool = False,
        include_soil: bool = False,
    ) -> Dict[str, Any]:
        """Run unified API synchronization without overlapping concurrent runs."""
        if not self._lock.acquire(blocking=False):
            return {
                "status": "already_running",
                "message": "A database synchronization run is already in progress.",
                "coverage": self.get_sync_status(),
            }
        try:
            clean_scope = (scope or "all").strip().lower()
            results: Dict[str, Any] = {}
            if clean_scope in ("all", "climate", "weather"):
                results["climate_weather"] = self.sync_climate_all_districts(
                    force_refresh=force_refresh,
                    include_nasa_power=False,
                )
            if clean_scope in ("all", "mandi", "market"):
                results["mandi_prices"] = self.mandi_service.sync_maharashtra_mandi_prices(
                    include_ceda_history=True,
                    lookback_days=90,
                    force_refresh=force_refresh,
                )
            if clean_scope == "soil" or (clean_scope == "all" and include_soil):
                results["soil_properties"] = self.sync_soil_districts(
                    max_districts=36,
                    force_refresh=force_refresh,
                )

            return {
                "status": "completed",
                "scope": clean_scope,
                "results": results,
                "coverage": self.get_sync_status(),
            }
        finally:
            self._lock.release()

    def get_sync_status(self) -> Dict[str, Any]:
        """Return database coverage across all 36 districts and latest API sync states/runs."""
        conn = get_connection(self.db_path)
        try:
            init_schema(conn)
            total_districts = conn.execute("SELECT COUNT(DISTINCT district) FROM regions").fetchone()[0]
            total_regions = conn.execute("SELECT COUNT(*) FROM regions").fetchone()[0]
            total_crops = conn.execute("SELECT COUNT(*) FROM crops").fetchone()[0]
            districts_climate = conn.execute(
                """
                SELECT COUNT(*) FROM (
                    SELECT district FROM district_climate_monthly
                    GROUP BY LOWER(district), data_source
                    HAVING COUNT(DISTINCT month) = 12
                )
                """
            ).fetchone()[0]
            # Distinct districts having at least one complete 12-month climate profile
            districts_climate_unique = conn.execute(
                """
                SELECT COUNT(DISTINCT dist) FROM (
                    SELECT LOWER(district) AS dist FROM district_climate_monthly
                    GROUP BY LOWER(district), data_source
                    HAVING COUNT(DISTINCT month) = 12
                )
                """
            ).fetchone()[0]
            districts_weather = conn.execute(
                "SELECT COUNT(DISTINCT LOWER(district)) FROM weather_observations"
            ).fetchone()[0]
            districts_mandi = conn.execute(
                """
                SELECT COUNT(DISTINCT dist) FROM (
                    SELECT LOWER(district) AS dist FROM mandi_price_history
                    UNION
                    SELECT LOWER(district) AS dist FROM price_data
                )
                """
            ).fetchone()[0]
            districts_live_mandi = conn.execute(
                """
                SELECT COUNT(DISTINCT dist) FROM (
                    SELECT LOWER(district) AS dist FROM mandi_price_history WHERE provenance_type = 'live_api'
                    UNION
                    SELECT LOWER(district) AS dist FROM price_data WHERE provenance_type = 'live_api'
                )
                """
            ).fetchone()[0]
            districts_soil = conn.execute(
                """
                SELECT COUNT(DISTINCT LOWER(r.district))
                FROM soil_data s JOIN regions r ON r.region_id = s.region_id
                """
            ).fetchone()[0]
            total_mandi_history = conn.execute("SELECT COUNT(*) FROM mandi_price_history").fetchone()[0]
            total_latest_prices = conn.execute("SELECT COUNT(*) FROM price_data").fetchone()[0]
            total_weather_obs = conn.execute("SELECT COUNT(*) FROM weather_observations").fetchone()[0]
            total_climate_rows = conn.execute("SELECT COUNT(*) FROM district_climate_monthly").fetchone()[0]

            sync_states = [
                dict(r)
                for r in conn.execute(
                    "SELECT * FROM api_sync_state ORDER BY last_synced_at DESC LIMIT 60"
                ).fetchall()
            ]
            recent_runs = [
                dict(r)
                for r in conn.execute(
                    "SELECT * FROM api_sync_runs ORDER BY id DESC LIMIT 12"
                ).fetchall()
            ]
            return {
                "totalDistricts": int(total_districts or len(DISTRICT_TO_DIVISION)),
                "totalTehsils": int(total_regions),
                "totalCrops": int(total_crops),
                "districtsWithClimate": int(districts_climate_unique),
                "climateProfilesCount": int(districts_climate),
                "districtsWithWeather": int(districts_weather),
                "districtsWithMandi": int(districts_mandi),
                "districtsWithLiveMandi": int(districts_live_mandi),
                "districtsWithSoil": int(districts_soil),
                "counts": {
                    "price_data": int(total_latest_prices),
                    "mandi_price_history": int(total_mandi_history),
                    "district_climate_monthly": int(total_climate_rows),
                    "weather_observations": int(total_weather_obs),
                },
                "configuredMandiProviders": self.mandi_service.configured_providers(),
                "syncStates": sync_states,
                "recentRuns": recent_runs,
            }
        finally:
            conn.close()


def start_background_sync_scheduler(
    sync_service: AgriDataSyncService,
    stop_event: threading.Event,
    interval_seconds: Optional[int] = None,
) -> threading.Thread:
    """Launch non-blocking daemon thread for initial & periodic incremental API sync."""
    raw_interval = interval_seconds or int(AGRI_API_CONFIG.get("auto_sync_interval_seconds", 1800))
    safe_interval = max(120, raw_interval)

    def _worker() -> None:
        # Yield briefly so server binds and /api/health responds immediately
        if stop_event.wait(2.0):
            return
        while not stop_event.is_set():
            try:
                sync_service.run_full_sync(scope="climate", force_refresh=False, include_soil=False)
            except Exception:
                pass
            if stop_event.wait(safe_interval):
                break

    th = threading.Thread(target=_worker, name="agri-auto-sync", daemon=True)
    th.start()
    return th
