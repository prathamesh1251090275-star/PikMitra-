"""Single-Authority Hybrid Crop Recommendation Engine.

Combines:
- Growing-period rainfall & dry-spell risk (25%)
- Growing-window temperature & heat/cold stress (20%)
- Soil suitability — Mode A Regional or Mode B Lab (25%)
- Water availability & irrigation infrastructure (10%)
- Crop-cycle growing water fit (10%)
- Regional crop history — supporting signal only (5%)
- Economic market profitability — live APMC or MSP (5%)
"""

import json
import sqlite3
from typing import Any, Dict, List, Optional

from ..config import (
    AGRONOMIC_WEIGHTS,
    COVERAGE_RELIABILITY_FACTORS,
    DB_PATH,
    DISTRICT_TO_DIVISION,
    DIVISION_CLIMATE_ALIASES,
    HIGH_SUITABILITY_THRESHOLD,
    HYBRID_WEIGHTS,
    MIN_AGRONOMIC_WEIGHT_COVERAGE,
    REGIONAL_SPECIALTY_CONTEXT,
    SUITABILITY_THRESHOLD,
    VALID_LAND_UNITS,
    VALID_MODES,
    VALID_SEASONS,
    VALID_SOIL_TYPES,
    VALID_WATER_SOURCES,
)
from ..db import get_connection
from .agri_api import load_stored_climate_for_region
from .climate_scoring import normalize_sowing_month, score_temperature
from .confidence import compute_confidence
from .market_scoring import score_market
from .rainfall_scoring import score_rainfall
from .soil_scoring import (
    analyze_soil_health_gap,
    normalize_soil_record,
    score_soil,
    validate_soil_lab_inputs,
)
from .water_scoring import normalize_irrigation_reliability, score_water_and_growing


def normalize_location_name(value: Any) -> str:
    """Normalize whitespace in district/tehsil names without altering valid characters."""
    if not isinstance(value, str):
        return ""
    return " ".join(value.strip().split())


class LocationValidationError(ValueError):
    """Raised when a requested district or tehsil combination is invalid."""


def normalize_land_to_acres(land_area: float, land_unit: str) -> float:
    area = max(0.025, float(land_area or 1.0))
    unit = land_unit if land_unit in VALID_LAND_UNITS else "acre"
    if unit == "guntha":
        return area / 40.0
    if unit == "hectare":
        return area * 2.471
    return area


def _resolve_agro_division(region: Dict[str, Any]) -> Optional[str]:
    div = region.get("division")
    if div and div in DIVISION_CLIMATE_ALIASES:
        return DIVISION_CLIMATE_ALIASES[div]
    dist = region.get("district")
    if dist and dist in DISTRICT_TO_DIVISION:
        return DISTRICT_TO_DIVISION[dist]
    return None


def _select_division_hub_rows(
    cand_prices: Dict[str, List[Dict[str, Any]]],
    cand_history: Dict[str, List[Dict[str, Any]]],
) -> Optional[Dict[str, Any]]:
    """Select the single best peer APMC hub district within the same agro-climatic division."""
    priority = {"live_api": 3, "cached_api": 2, "cached_db": 1, "historical_import": 1}
    all_districts = sorted(set(cand_prices.keys()) | set(cand_history.keys()))
    best_choice: Optional[Dict[str, Any]] = None
    best_rank = (-1, "", "")

    for cand_dist in all_districts:
        p_rows = cand_prices.get(cand_dist, [])
        h_rows = cand_history.get(cand_dist, [])
        valid_rows = [
            r for r in (p_rows + h_rows)
            if r.get("modal_price") is not None and float(r.get("modal_price") or 0) > 0
        ]
        if not valid_rows:
            continue
        max_prov = max(priority.get(str(r.get("provenance_type") or "cached_db"), 1) for r in valid_rows)
        max_obs = max(str(r.get("observation_date") or "") for r in valid_rows)
        rank_tuple = (max_prov, max_obs, cand_dist)
        if rank_tuple > best_rank:
            best_rank = rank_tuple
            best_choice = {
                "district": cand_dist,
                "price_rows": p_rows,
                "hist_rows": h_rows,
            }
    return best_choice


def _status_text(val: Optional[float], kind: str = "general") -> Dict[str, str]:
    if val is None:
        return {"mr": "उपलब्ध नाही", "en": "Unavailable"}
    if kind == "market":
        if val >= 80:
            return {"mr": "चांगला बाजार", "en": "Good Market"}
        if val >= 65:
            return {"mr": "मध्यम बाजार", "en": "Moderate Market"}
        return {"mr": "कमी मागणी", "en": "Weak Margin"}
    if val >= 80:
        return {"mr": "योग्य", "en": "Suitable"}
    if val >= 60:
        return {"mr": "मध्यम", "en": "Moderate"}
    return {"mr": "लक्ष द्या", "en": "Pay Attention"}


class HybridRecommendationEngine:
    """Single authoritative recommendation engine backed by SQLite."""

    def __init__(self, db_path: str = DB_PATH):
        self.db_path = db_path

    def _fetch_region(self, conn: sqlite3.Connection, district: str, tehsil: str) -> Optional[Dict[str, Any]]:
        norm_district = normalize_location_name(district)
        norm_tehsil = normalize_location_name(tehsil)
        if not norm_district or not norm_tehsil:
            return None

        row = conn.execute(
            "SELECT * FROM regions WHERE district = ? AND tehsil = ?",
            (norm_district, norm_tehsil),
        ).fetchone()
        if not row:
            row = conn.execute(
                "SELECT * FROM regions WHERE LOWER(TRIM(district)) = LOWER(?) AND LOWER(TRIM(tehsil)) = LOWER(?)",
                (norm_district, norm_tehsil),
            ).fetchone()
        return dict(row) if row else None

    def _validate_and_fetch_region(self, conn: sqlite3.Connection, district: Any, tehsil: Any) -> Dict[str, Any]:
        norm_district = normalize_location_name(district)
        norm_tehsil = normalize_location_name(tehsil)
        if not norm_district or not norm_tehsil:
            raise LocationValidationError("Both district and tehsil must be non-empty.")

        region = self._fetch_region(conn, norm_district, norm_tehsil)
        if region:
            return region

        dist_row = conn.execute(
            "SELECT district FROM regions WHERE LOWER(TRIM(district)) = LOWER(?) LIMIT 1",
            (norm_district,),
        ).fetchone()
        if not dist_row:
            raise LocationValidationError(
                f"Invalid district '{norm_district}': district was not found in supported regions."
            )
        raise LocationValidationError(
            f"Invalid tehsil '{norm_tehsil}' for district '{dist_row['district']}': tehsil does not exist in this district."
        )

    def _fetch_crops(self, conn: sqlite3.Connection) -> List[Dict[str, Any]]:
        rows = conn.execute("SELECT * FROM crops").fetchall()
        crops: List[Dict[str, Any]] = []
        for r in rows:
            d = dict(r)
            d["sowing_months"] = json.loads(d.get("sowing_months_json") or "[6, 7]")
            d["soil_affinity"] = json.loads(d.get("soil_affinity_json") or "{}")
            d["agronomy"] = json.loads(d.get("agronomy_json") or "{}")
            crops.append(d)
        return crops

    def _fetch_regional_soil(self, conn: sqlite3.Connection, region_id: Optional[int]) -> Optional[Dict[str, Any]]:
        if not region_id:
            return None
        row = conn.execute(
            """
            SELECT * FROM soil_data
            WHERE region_id = ?
            ORDER BY is_measured DESC, measurement_date DESC, id DESC
            LIMIT 1
            """,
            (region_id,),
        ).fetchone()
        return dict(row) if row else None

    def _fetch_ext_factors(self, conn: sqlite3.Connection, region_id: Optional[int]) -> Dict[str, Dict[str, Any]]:
        if not region_id:
            return {}
        rows = conn.execute(
            "SELECT * FROM regional_crop_factors WHERE region_id = ?",
            (region_id,),
        ).fetchall()
        return {r["crop_id"]: dict(r) for r in rows}

    def _fetch_prices_by_district(self, conn: sqlite3.Connection, district: str) -> Dict[str, List[Dict[str, Any]]]:
        rows = conn.execute(
            "SELECT * FROM price_data WHERE LOWER(district) = LOWER(?)",
            (district,),
        ).fetchall()
        grouped: Dict[str, List[Dict[str, Any]]] = {}
        for r in rows:
            grouped.setdefault(r["crop_id"], []).append(dict(r))
        return grouped

    def _fetch_price_history_by_district(self, conn: sqlite3.Connection, district: str) -> Dict[str, List[Dict[str, Any]]]:
        try:
            rows = conn.execute(
                """
                SELECT * FROM mandi_price_history
                WHERE LOWER(district) = LOWER(?)
                ORDER BY observation_date DESC, retrieved_at DESC
                """,
                (district,),
            ).fetchall()
        except sqlite3.OperationalError:
            return {}
        grouped: Dict[str, List[Dict[str, Any]]] = {}
        for r in rows:
            grouped.setdefault(r["crop_id"], []).append(dict(r))
        return grouped

    def _fetch_division_prices(
        self,
        conn: sqlite3.Connection,
        agro_division: Optional[str],
        exclude_district: str,
    ) -> tuple:
        if not agro_division:
            return {}, {}
        peer_districts = sorted({
            d for d, div in DISTRICT_TO_DIVISION.items()
            if div == agro_division and d.lower() != exclude_district.lower()
        })
        if not peer_districts:
            return {}, {}
        placeholders = ",".join("?" for _ in peer_districts)
        div_prices: Dict[str, Dict[str, List[Dict[str, Any]]]] = {}
        p_rows = conn.execute(
            f"SELECT * FROM price_data WHERE district IN ({placeholders})",
            peer_districts,
        ).fetchall()
        for r in p_rows:
            div_prices.setdefault(r["crop_id"], {}).setdefault(r["district"], []).append(dict(r))

        div_hist: Dict[str, Dict[str, List[Dict[str, Any]]]] = {}
        try:
            h_rows = conn.execute(
                f"""
                SELECT * FROM mandi_price_history
                WHERE district IN ({placeholders})
                ORDER BY observation_date DESC, retrieved_at DESC
                """,
                peer_districts,
            ).fetchall()
            for r in h_rows:
                div_hist.setdefault(r["crop_id"], {}).setdefault(r["district"], []).append(dict(r))
        except sqlite3.OperationalError:
            pass
        return div_prices, div_hist

    def recommend(
        self,
        district: str = "Latur",
        tehsil: str = "Ausa",
        land_area: float = 2.0,
        land_unit: str = "acre",
        soil_type: Optional[str] = "black",
        water_source: str = "limited",
        season: str = "all",
        mode: str = "standard",
        soil_lab_data: Optional[Dict[str, Any]] = None,
        sowing_month: Optional[int] = None,
        irrigation_reliability: Optional[Any] = None,
        weather_data: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """Compute complete ranked crop recommendations for the given farm context."""
        if mode not in VALID_MODES:
            mode = "standard"
        if water_source not in VALID_WATER_SOURCES:
            water_source = "limited"
        if season not in VALID_SEASONS:
            season = "all"
        if soil_type not in VALID_SOIL_TYPES:
            soil_type = None

        norm_sowing_month = normalize_sowing_month(sowing_month)
        norm_reliability = normalize_irrigation_reliability(irrigation_reliability)
        normalized_acres = normalize_land_to_acres(land_area, land_unit)
        if mode == "soil_lab" and soil_lab_data is not None:
            val_res = validate_soil_lab_inputs(soil_lab_data)
            if not val_res["isValid"]:
                raise ValueError(next(iter(val_res["errors"].values())))

        conn = get_connection(self.db_path, require_existing=True)
        try:
            region = self._validate_and_fetch_region(conn, district, tehsil)
            region_id = region.get("region_id")
            resolved_district = region["district"]
            resolved_tehsil = region["tehsil"]
            agro_division = _resolve_agro_division(region)

            crops = self._fetch_crops(conn)
            regional_soil_row = self._fetch_regional_soil(conn, region_id)
            ext_map = self._fetch_ext_factors(conn, region_id)
            prices_map = self._fetch_prices_by_district(conn, resolved_district)
            history_prices_map = self._fetch_price_history_by_district(conn, resolved_district)
            div_prices_map, div_history_map = self._fetch_division_prices(conn, agro_division, resolved_district)
            resolved_weather_data = (
                weather_data
                if weather_data is not None
                else load_stored_climate_for_region(conn, region)
            )
        finally:
            conn.close()

        location_meta = {"district": resolved_district, "tehsil": resolved_tehsil}
        clean_lab_record = (
            normalize_soil_record(soil_lab_data, location=location_meta)
            if mode == "soil_lab"
            else None
        )
        if mode == "soil_lab" and not clean_lab_record:
            # Do not pretend lab mode is active when zero lab inputs were provided
            effective_mode = "standard"
        else:
            effective_mode = mode

        soil_health_gap = analyze_soil_health_gap(clean_lab_record, location=location_meta) if clean_lab_record else None

        specialty_set = REGIONAL_SPECIALTY_CONTEXT.get(resolved_district, set())
        results: List[Dict[str, Any]] = []
        climate_sources = set()
        climate_limitations = set()
        active_soil_provenance: Optional[str] = None
        active_soil_metadata: Optional[Dict[str, Any]] = None
        top_climate_metadata: Optional[Dict[str, Any]] = None

        for crop in crops:
            cid = crop["crop_id"]
            ext_factors = ext_map.get(cid)
            price_rows = prices_map.get(cid, [])
            hist_price_rows = history_prices_map.get(cid, [])

            # 1. Soil (25%)
            soil_res = score_soil(
                crop=crop,
                soil_type=soil_type,
                mode=effective_mode,
                lab_data=clean_lab_record,
                regional_soil_row=regional_soil_row,
                location=location_meta,
            )
            if active_soil_provenance is None:
                active_soil_provenance = soil_res.get("soil_provenance")
                active_soil_metadata = soil_res.get("soil_metadata")

            # 2 & 3. Temperature (20%) & Rainfall (25%) coordinated across sowing scenarios
            temp_res = score_temperature(
                crop=crop,
                region=region,
                ext_factors=ext_factors,
                sowing_month=norm_sowing_month,
                weather_data=resolved_weather_data,
            )
            rain_res = score_rainfall(
                crop=crop,
                region=region,
                ext_factors=ext_factors,
                sowing_month=norm_sowing_month,
                weather_data=resolved_weather_data,
            )
            all_temp_scenarios = temp_res.get("sowing_scenarios") or []
            all_rain_scenarios = rain_res.get("sowing_scenarios") or []

            if norm_sowing_month is None:
                t_map = {sc["sowing_month"]: sc for sc in all_temp_scenarios if sc.get("complete") and sc.get("score") is not None}
                r_map = {sc["sowing_month"]: sc for sc in all_rain_scenarios if sc.get("complete") and sc.get("score") is not None}
                shared_months = [m for m in t_map if m in r_map]
                if len(shared_months) > 1:
                    joint_best = max(
                        shared_months,
                        key=lambda m: ((0.25 * r_map[m]["score"] + 0.20 * t_map[m]["score"]) / 0.45, -m),
                    )
                    if joint_best != temp_res.get("best_sowing_month") or joint_best != rain_res.get("best_sowing_month"):
                        temp_res = score_temperature(
                            crop=crop,
                            region=region,
                            ext_factors=ext_factors,
                            sowing_month=joint_best,
                            weather_data=resolved_weather_data,
                        )
                        rain_res = score_rainfall(
                            crop=crop,
                            region=region,
                            ext_factors=ext_factors,
                            sowing_month=joint_best,
                            weather_data=resolved_weather_data,
                        )

            if temp_res.get("data_source"):
                climate_sources.add(temp_res["data_source"])
            if temp_res.get("limitation"):
                climate_limitations.add(temp_res["limitation"])
            if rain_res.get("data_source"):
                climate_sources.add(rain_res["data_source"])
            if rain_res.get("limitation"):
                climate_limitations.add(rain_res["limitation"])

            r_meta = rain_res.get("climate_metadata") or {}
            t_meta = temp_res.get("climate_metadata") or {}
            if rain_res["score"] is None or temp_res["score"] is None:
                c_type = "unavailable"
            elif r_meta.get("is_observed_weather") and t_meta.get("is_observed_weather"):
                c_type = "observed_weather"
            elif r_meta.get("is_fallback") or t_meta.get("is_fallback"):
                c_type = "regional_estimate"
            else:
                c_type = r_meta.get("climate_type") or t_meta.get("climate_type") or "historical_baseline"

            crop_climate_meta = {
                "climate_type": c_type,
                "geographic_resolution": r_meta.get("geographic_resolution") or t_meta.get("geographic_resolution") or "unknown",
                "is_observed_weather": bool(r_meta.get("is_observed_weather") and t_meta.get("is_observed_weather")),
                "is_fallback": bool(r_meta.get("is_fallback") or t_meta.get("is_fallback")),
                "division": r_meta.get("division") or t_meta.get("division"),
                "precision_note": r_meta.get("precision_note") or t_meta.get("precision_note"),
            }
            if top_climate_metadata is None:
                top_climate_metadata = crop_climate_meta

            # 4. Water Availability (10%) & Crop-Cycle Moisture Balance (10%)
            water_res = score_water_and_growing(
                crop=crop,
                water_source=water_source,
                season=season,
                ext_factors=ext_factors,
                growing_rain_mm=rain_res.get("growing_rain_mm"),
                irrigation_reliability=norm_reliability,
                rain_coverage_fraction=rain_res["coverage_fraction"],
            )

            # 5. History (5% - supporting signal only, never overrides constraints)
            history_score: Optional[float] = None
            is_regional_specialty = cid in specialty_set
            if ext_factors and ext_factors.get("ext_history") is not None:
                history_score = float(round(float(ext_factors["ext_history"])))
            elif is_regional_specialty:
                history_score = 88.0

            # 6. Economic Potential & Market Profitability (strictly decoupled from Agronomic Suitability)
            regional_fallback_meta = None
            if not price_rows and not hist_price_rows and agro_division:
                hub = _select_division_hub_rows(
                    div_prices_map.get(cid, {}),
                    div_history_map.get(cid, {}),
                )
                if hub is not None:
                    price_rows = hub["price_rows"]
                    hist_price_rows = hub["hist_rows"]
                    regional_fallback_meta = {
                        "source_district": hub["district"],
                        "division": agro_division,
                    }

            market_res = score_market(
                crop=crop,
                district=resolved_district,
                price_rows=price_rows,
                normalized_acres=normalized_acres,
                historical_rows=hist_price_rows,
                regional_fallback_meta=regional_fallback_meta,
                allow_non_msp_reference=(agro_division is not None),
            )

            factor_scores: Dict[str, Optional[float]] = {
                "rainfall": rain_res["score"],
                "temperature": temp_res["score"],
                "soil": soil_res["score"],
                "water": water_res["water_score"],
                "growing_water": water_res["growing_water_score"],
                "history": history_score,
                "market": market_res.get("factor_score"),
            }

            missing_data: List[str] = []
            for k, val in factor_scores.items():
                if val is None:
                    missing_data.append(k)
            for sub_m in soil_res.get("missing_sub_params", []):
                if sub_m not in missing_data:
                    missing_data.append(sub_m)

            # Pure Agronomic Weighted Formula: NEVER includes market score so weak,
            # unavailable, or high market data can never alter agronomic suitability.
            avail_agro_weights = sum(
                w for k, w in AGRONOMIC_WEIGHTS.items() if factor_scores.get(k) is not None
            )
            if avail_agro_weights > 0:
                weighted_agro_sum = sum(
                    factor_scores[k] * w
                    for k, w in AGRONOMIC_WEIGHTS.items()
                    if factor_scores.get(k) is not None
                )
                raw_agronomic = weighted_agro_sum / avail_agro_weights
            else:
                raw_agronomic = 0.0

            # Small farm area nuance (purely agronomy-based, bounded +/- 3 pts)
            if normalized_acres <= 0.5:
                if crop["category"] == "vegetables" or cid in ("coriander", "strawberry"):
                    raw_agronomic += 3.0
                elif cid in ("soybean", "cotton", "jowar"):
                    raw_agronomic -= 3.0

            # Hard Agronomic Constraints derived strictly from existing crop agronomy profiles
            rain_conflict = bool(rain_res.get("rain_conflict"))
            if (
                water_source == "rainfed"
                and rain_res.get("growing_rain_mm") is not None
                and float(rain_res["growing_rain_mm"]) < float(crop["abs_rain_min"])
                and (rain_res["score"] or 100.0) <= 45.0
            ):
                rain_conflict = True
            temp_conflict = bool(temp_res.get("temp_conflict"))
            soil_conflict = bool(soil_res["severe_conflict"])

            critical_constraints: List[Dict[str, str]] = []
            hard_cap = 99.0
            if water_res["water_conflict"]:
                hard_cap = min(hard_cap, 46.0)
                critical_constraints.append({
                    "code": "water_deficit_conflict",
                    "factor": "water",
                    "severity": "critical",
                    "message_en": water_res.get("reason_en") or "Insufficient irrigation for high water-demand crop",
                    "message_mr": water_res.get("reason_mr") or "जास्त पाण्याच्या पिकासाठी सिंचन अपुरे आहे",
                })
            if soil_conflict:
                hard_cap = min(hard_cap, 48.0)
                critical_constraints.append({
                    "code": "soil_tolerance_conflict",
                    "factor": "soil",
                    "severity": "critical",
                    "message_en": soil_res.get("reason_en") or "Soil pH, salinity, or texture breaches crop tolerance",
                    "message_mr": soil_res.get("reason_mr") or "मातीचा सामू, क्षारता किंवा पोत या पिकासाठी प्रतिकूल आहे",
                })
            if rain_conflict:
                hard_cap = min(hard_cap, 52.0)
                critical_constraints.append({
                    "code": "rainfall_tolerance_conflict",
                    "factor": "rainfall",
                    "severity": "critical",
                    "message_en": rain_res.get("reason_en") or "Growing-period rainfall breaches crop tolerance",
                    "message_mr": rain_res.get("reason_mr") or "लागवड कालावधीतील पाऊस पिकाच्या सहनशीलतेबाहेर आहे",
                })
            if temp_conflict:
                hard_cap = min(hard_cap, 52.0)
                critical_constraints.append({
                    "code": "temperature_tolerance_conflict",
                    "factor": "temperature",
                    "severity": "critical",
                    "message_en": temp_res.get("reason_en") or "Growing-window temperature breaches crop tolerance",
                    "message_mr": temp_res.get("reason_mr") or "लागवड कालावधीतील तापमान पिकाच्या सहनशीलतेबाहेर आहे",
                })
            if water_res["season_conflict"]:
                raw_agronomic -= 20.0
                hard_cap = min(hard_cap, 58.0)
                critical_constraints.append({
                    "code": "season_mismatch_conflict",
                    "factor": "season",
                    "severity": "critical",
                    "message_en": f"Selected '{season}' season conflicts with crop's '{crop['season']}' cycle",
                    "message_mr": f"निवडलेला '{season}' हंगाम या पिकाच्या '{crop['season']}' चक्राशी जुळत नाही",
                })

            provisional_estimate = (
                round(max(15.0, min(hard_cap, raw_agronomic)), 1) if avail_agro_weights > 0 else None
            )

            missing_critical_climate = (
                factor_scores["rainfall"] is None or factor_scores["temperature"] is None
            )
            missing_critical_soil = factor_scores["soil"] is None
            missing_critical_water = (
                factor_scores["water"] is None or factor_scores["growing_water"] is None
            )
            insufficient_data = (
                missing_critical_climate
                or missing_critical_soil
                or missing_critical_water
                or (avail_agro_weights < MIN_AGRONOMIC_WEIGHT_COVERAGE)
            )

            # Confidence & Data Coverage (strictly separated from suitability)
            hist_cov_table = COVERAGE_RELIABILITY_FACTORS["history"]
            coverage_fractions = {
                "rainfall": rain_res["coverage_fraction"],
                "temperature": temp_res["coverage_fraction"],
                "soil": soil_res["soil_coverage_fraction"],
                "water": water_res["coverage_fraction"],
                "growing_water": water_res["growing_water_coverage_fraction"],
                "history": hist_cov_table["static_regional_baseline"] if history_score is not None else hist_cov_table["unavailable"],
                "market": market_res["coverage_fraction"],
            }
            conf_res = compute_confidence(
                factor_scores,
                coverage_fractions,
                missing_data,
                climate_metadata=crop_climate_meta,
                soil_metadata=soil_res.get("soil_metadata"),
                market_info=market_res.get("market_info"),
                water_metadata={"water_source": water_source, "irrigation_reliability": norm_reliability},
            )

            is_partial_agronomic_data = any(
                factor_scores.get(k) is None for k in AGRONOMIC_WEIGHTS
            ) or bool(soil_res.get("missing_sub_params"))

            if insufficient_data:
                recommendation_status = "insufficient_data"
                agronomic_status = "insufficient_data"
                confirmation_status = "insufficient_data"
                is_confirmed_recommendation = False
                final_score = None
                display_score = None
                provisional_score = provisional_estimate
                not_suitable = False
                badge_key, badge_color, badge_bg = "badgeInsufficientData", "#546E7A", "#ECEFF1"
            else:
                final_score = provisional_estimate
                display_score = int(round(final_score))
                provisional_score = None
                has_critical_constraint = len(critical_constraints) > 0
                not_suitable = (
                    final_score < SUITABILITY_THRESHOLD
                    or has_critical_constraint
                )
                if not_suitable:
                    recommendation_status = "unsuitable"
                    agronomic_status = "unsuitable"
                    confirmation_status = "unsuitable"
                    is_confirmed_recommendation = False
                    badge_key, badge_color, badge_bg = "badgeLimited", "#C62828", "#FFEBEE"
                elif display_score >= int(HIGH_SUITABILITY_THRESHOLD):
                    recommendation_status = "suitable"
                    agronomic_status = "suitable"
                    confirmation_status = "confirmed"
                    is_confirmed_recommendation = True
                    if display_score >= 88:
                        badge_key, badge_color, badge_bg = "badgeBest", "#1B5E20", "#E8F5E9"
                    else:
                        badge_key, badge_color, badge_bg = "badgeGood", "#2E7D32", "#E8F5E9"
                else:
                    recommendation_status = "moderately_suitable"
                    agronomic_status = "moderately_suitable"
                    confirmation_status = "confirmed"
                    is_confirmed_recommendation = True
                    badge_key, badge_color, badge_bg = "badgeConsider", "#E65100", "#FFF3E0"

            # Explainable bilingual reasons
            reasons_en: List[str] = []
            reasons_mr: List[str] = []
            if soil_res.get("reason_en"):
                reasons_en.append(soil_res["reason_en"])
                reasons_mr.append(soil_res["reason_mr"])
            if rain_res.get("reason_en"):
                reasons_en.append(rain_res["reason_en"])
                reasons_mr.append(rain_res["reason_mr"])
            if temp_res.get("reason_en"):
                reasons_en.append(temp_res["reason_en"])
                reasons_mr.append(temp_res["reason_mr"])
            if water_res.get("reason_en"):
                reasons_en.append(water_res["reason_en"])
                reasons_mr.append(water_res["reason_mr"])
            if market_res.get("reason_en"):
                reasons_en.append(market_res["reason_en"])
                reasons_mr.append(market_res["reason_mr"])
            if is_regional_specialty and is_confirmed_recommendation:
                reasons_en.append(f"Traditional specialty crop in {resolved_district} (supporting signal)")
                reasons_mr.append(f"{resolved_district} परिसरातील पारंपारिक प्रसिद्ध पीक (सहाय्यक घटक)")
            if insufficient_data:
                reasons_en.append("Critical agronomic or climate data missing; recommendation marked insufficient_data (provisional only)")
                reasons_mr.append("महत्त्वाची कृषी किंवा हवामान माहिती अपूर्ण असल्याने ही खात्रीशीर शिफारस नाही (तात्पुरता अंदाज)")

            # Factor status labels for UI tables
            soil_st = _status_text(factor_scores["soil"])
            rain_st = _status_text(factor_scores["rainfall"])
            temp_st = _status_text(factor_scores["temperature"])
            irr_st = _status_text(factor_scores["water"])
            mkt_st = _status_text(factor_scores["market"], "market")

            results.append({
                "id": cid,
                "crop_id": cid,
                "name_mr": crop["name_mr"],
                "name_en": crop["name_en"],
                "category": crop["category"],
                "seasonType": crop["season"],
                "waterNeed": crop["water_need"],
                "icon": crop["icon"],
                "image": crop["image"],
                # Single-authority Agronomic Suitability vs Economic Potential (strictly separated)
                "recommendation_status": recommendation_status,
                "agronomic_status": agronomic_status,
                "confirmation_status": confirmation_status,
                "is_confirmed_recommendation": is_confirmed_recommendation,
                "agronomic_score": final_score,
                "suitability_score": final_score,
                "score": display_score,
                "provisional_score": provisional_score,
                "score_interpretation": "heuristic_suitability_index",
                "is_probability": False,
                "economic_score": market_res["score"],
                "economic_potential": market_res["economic_potential"],
                "confidence": conf_res["confidence"],
                "confidence_score": conf_res["confidence_score"],
                "data_coverage_percent": conf_res["data_coverage_percent"],
                "agronomic_coverage_percent": conf_res["agronomic_coverage_percent"],
                "raw_presence_percent": conf_res["raw_presence_percent"],
                "is_partial_agronomic_data": is_partial_agronomic_data,
                "confidence_details": conf_res["confidence_details"],
                "critical_constraints": critical_constraints,
                "factors": {
                    "rainfall": factor_scores["rainfall"],
                    "temperature": factor_scores["temperature"],
                    "soil": factor_scores["soil"],
                    "water": factor_scores["water"],
                    "growing_water": factor_scores["growing_water"],
                    "history": factor_scores["history"],
                    "market": factor_scores["market"],
                    # Legacy alias keys for UI compatibility without altering values
                    "rain": factor_scores["rainfall"],
                    "temp": factor_scores["temperature"],
                    "irrigation": factor_scores["water"],
                    "soilStatus_mr": soil_st["mr"],
                    "soilStatus_en": soil_st["en"],
                    "rainStatus_mr": rain_st["mr"],
                    "rainStatus_en": rain_st["en"],
                    "tempStatus_mr": temp_st["mr"],
                    "tempStatus_en": temp_st["en"],
                    "irrigationStatus_mr": irr_st["mr"],
                    "irrigationStatus_en": irr_st["en"],
                    "marketStatus_mr": mkt_st["mr"],
                    "marketStatus_en": mkt_st["en"],
                },
                "missing_data": missing_data,
                "reasons": reasons_en,
                "reasons_mr": reasons_mr,
                "matchReason_en": reasons_en[0] if reasons_en else "",
                "matchReason_mr": reasons_mr[0] if reasons_mr else "",
                "soil_mode": soil_res["soil_mode"],
                "soil_provenance": soil_res.get("soil_provenance"),
                "soil_metadata": soil_res.get("soil_metadata"),
                "soilLabMatch": soil_res["soil_lab_match"],
                "climate_metadata": crop_climate_meta,
                "sowing_analysis": {
                    "selected_sowing_month": norm_sowing_month,
                    "active_sowing_month": temp_res.get("best_sowing_month") or rain_res.get("best_sowing_month"),
                    "window_months": temp_res.get("window_months") or rain_res.get("window_months") or [],
                    "crosses_year_boundary": bool(temp_res.get("crosses_year_boundary") or rain_res.get("crosses_year_boundary")),
                    "growing_rain_mm": rain_res.get("growing_rain_mm"),
                    "annual_rain_mm": rain_res.get("annual_rain_mm"),
                    "growing_mean_temp": temp_res.get("growing_mean_temp"),
                    "temperature_scenarios": all_temp_scenarios,
                    "rainfall_scenarios": all_rain_scenarios,
                },
                "recommendationMode": effective_mode,
                "isGISpecialty": bool(is_regional_specialty and is_confirmed_recommendation),
                "notSuitable": not_suitable,
                "waterConflict": water_res["water_conflict"],
                "seasonConflict": water_res["season_conflict"],
                "soilConflict": soil_conflict,
                "rainConflict": rain_conflict,
                "tempConflict": temp_conflict,
                "badgeKey": badge_key,
                "badgeColor": badge_color,
                "badgeBg": badge_bg,
                # Economics & Crop Info
                "yieldPerAcreMin": crop["yield_per_acre_min"],
                "yieldPerAcreMax": crop["yield_per_acre_max"],
                "yieldUnit_mr": crop["yield_unit_mr"],
                "yieldUnit_en": crop["yield_unit_en"],
                "sowingCostMin": crop.get("sowing_cost_min"),
                "sowingCostMax": crop.get("sowing_cost_max"),
                "maintCostMin": crop.get("maint_cost_min"),
                "maintCostMax": crop.get("maint_cost_max"),
                "totalCostMin": crop["total_cost_min"],
                "totalCostMax": crop["total_cost_max"],
                "mspPrice": crop["msp_price"],
                "mandiPriceAvg": crop["mandi_price_avg"],
                "sowingPeriod_mr": crop["sowing_period_mr"],
                "sowingPeriod_en": crop["sowing_period_en"],
                "harvestPeriod_mr": crop["harvest_period_mr"],
                "harvestPeriod_en": crop["harvest_period_en"],
                "peakArrival_mr": crop["peak_arrival_mr"],
                "peakArrival_en": crop["peak_arrival_en"],
                "agronomy": crop["agronomy"],
                "advice_mr": crop["advice_mr"],
                "advice_en": crop["advice_en"],
                "audioText_mr": crop["audio_text_mr"],
                "marketInfo": market_res["market_info"],
                "costBreakdown": market_res["cost_breakdown"],
                "profitabilityScenarios": market_res["scenarios"],
                **market_res["economics"],
            })

        # Sort: suitable first, moderately_suitable next, unsuitable, then insufficient_data
        status_order = {"suitable": 0, "moderately_suitable": 1, "unsuitable": 2, "insufficient_data": 3}
        conf_order = {"high": 3, "medium": 2, "low": 1}
        results.sort(
            key=lambda x: (
                status_order.get(x["recommendation_status"], 3),
                -(x["suitability_score"] if x["suitability_score"] is not None else (x["provisional_score"] or 0.0)),
                -conf_order.get(x["confidence"], 0),
            )
        )
        for idx, item in enumerate(results):
            item["rank"] = idx + 1

        suitable_recs = [r for r in results if r["recommendation_status"] == "suitable"]
        moderate_recs = [r for r in results if r["recommendation_status"] == "moderately_suitable"]
        confirmed_recs = [r for r in results if r["is_confirmed_recommendation"]]
        unsuitable_recs = [r for r in results if r["recommendation_status"] == "unsuitable"]
        provisional_recs = [r for r in results if r["recommendation_status"] == "insufficient_data"]

        return {
            "district": resolved_district,
            "tehsil": resolved_tehsil,
            "division": region.get("division"),
            "mode": effective_mode,
            "soil_type": soil_type,
            "water_source": water_source,
            "irrigation_reliability": norm_reliability,
            "season": season,
            "sowing_month": norm_sowing_month,
            "land_area": land_area,
            "land_unit": land_unit,
            "normalized_acres": round(normalized_acres, 3),
            "regional_soil_available": bool(regional_soil_row),
            "regional_soil_source": regional_soil_row.get("data_source") if regional_soil_row else None,
            "regional_soil_date": regional_soil_row.get("measurement_date") if regional_soil_row else None,
            "soil_provenance": active_soil_provenance,
            "soil_metadata": active_soil_metadata,
            "climate_metadata": top_climate_metadata,
            "climate_data_source": sorted(climate_sources) if climate_sources else None,
            "climate_data_limitations": sorted(climate_limitations) if climate_limitations else None,
            "soil_health_gap": soil_health_gap,
            "scoring_methodology": {
                "agronomic_weights": AGRONOMIC_WEIGHTS,
                "coverage_weights": HYBRID_WEIGHTS,
                "suitability_threshold": SUITABILITY_THRESHOLD,
                "high_suitability_threshold": HIGH_SUITABILITY_THRESHOLD,
                "is_probability": False,
                "score_interpretation": "heuristic_suitability_index",
                "disclaimer": (
                    "Scores represent a 0-100 multi-criteria heuristic agronomic suitability index "
                    "separate from economic potential and confidence; they are not a statistical probability of crop success."
                ),
            },
            "count": len(results),
            "confirmed_count": len(confirmed_recs),
            "suitable_count": len(suitable_recs),
            "moderately_suitable_count": len(moderate_recs),
            "unsuitable_count": len(unsuitable_recs),
            "insufficient_data_count": len(provisional_recs),
            "recommendations": results,
            "confirmed_recommendations": confirmed_recs,
            "unsuitable_recommendations": unsuitable_recs,
            "provisional_recommendations": provisional_recs,
        }
