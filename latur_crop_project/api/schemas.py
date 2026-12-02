"""Request validation and schema normalization for the Recommendation API."""

from typing import Any, Dict, Optional, Tuple

from ..config import VALID_LAND_UNITS, VALID_MODES, VALID_SEASONS, VALID_SOIL_TYPES, VALID_WATER_SOURCES
from ..recommendation_engine.climate_scoring import normalize_sowing_month
from ..recommendation_engine.hybrid_engine import normalize_location_name
from ..recommendation_engine.soil_scoring import normalize_soil_record, validate_soil_lab_inputs
from ..recommendation_engine.water_scoring import normalize_irrigation_reliability


def parse_recommendation_request(payload: Dict[str, Any]) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    if not isinstance(payload, dict):
        return None, "Request body must be a JSON object"

    has_district = "district" in payload
    has_tehsil = "tehsil" in payload

    if has_district and not has_tehsil:
        return None, "tehsil is required when district is provided"
    if has_tehsil and not has_district:
        return None, "district is required when tehsil is provided"

    if has_district:
        raw_district = payload.get("district")
        district = normalize_location_name(raw_district)
        if not district or len(district) > 100:
            return None, "Invalid district: district must be a non-empty string (max 100 chars)"
    else:
        district = "Latur"

    if has_tehsil:
        raw_tehsil = payload.get("tehsil")
        tehsil = normalize_location_name(raw_tehsil)
        if not tehsil or len(tehsil) > 100:
            return None, "Invalid tehsil: tehsil must be a non-empty string (max 100 chars)"
    else:
        tehsil = "Ausa"

    try:
        land_area = float(payload.get("land_area", payload.get("landArea", 2.0)))
    except (TypeError, ValueError):
        return None, "land_area must be a valid number"
    if not (land_area > 0 and land_area <= 100000):
        return None, "land_area must be a finite number between 0 and 100000"

    land_unit = str(payload.get("land_unit") or payload.get("landUnit") or "acre").strip().lower()
    if land_unit not in VALID_LAND_UNITS:
        land_unit = "acre"

    soil_type_raw = payload.get("soil_type", payload.get("soilType"))
    soil_type = str(soil_type_raw).strip().lower() if soil_type_raw is not None else None
    if soil_type not in VALID_SOIL_TYPES:
        soil_type = None

    water_source = str(payload.get("water_source") or payload.get("waterSource") or "limited").strip().lower()
    if water_source not in VALID_WATER_SOURCES:
        water_source = "limited"

    season = str(payload.get("season") or "all").strip().lower()
    if season not in VALID_SEASONS:
        season = "all"

    mode = str(payload.get("mode") or payload.get("recommendationMode") or "standard").strip().lower()
    if mode not in VALID_MODES:
        mode = "standard"

    raw_sowing = payload.get("sowing_month", payload.get("sowingMonth"))
    try:
        sowing_month = normalize_sowing_month(raw_sowing)
    except ValueError as exc:
        return None, str(exc)

    raw_rel = payload.get("irrigation_reliability", payload.get("irrigationReliability"))
    try:
        irrigation_reliability = normalize_irrigation_reliability(raw_rel)
    except ValueError as exc:
        return None, str(exc)

    raw_lab = payload.get("soil_lab_data") or payload.get("soilLabData")
    if raw_lab is not None:
        val_res = validate_soil_lab_inputs(raw_lab)
        if not val_res["isValid"]:
            first_err = next(iter(val_res["errors"].values()))
            return None, first_err

    clean_lab = normalize_soil_record(raw_lab, location={"district": district, "tehsil": tehsil})

    return {
        "district": district,
        "tehsil": tehsil,
        "land_area": land_area,
        "land_unit": land_unit,
        "soil_type": soil_type,
        "water_source": water_source,
        "season": season,
        "mode": mode,
        "soil_lab_data": clean_lab,
        "sowing_month": sowing_month,
        "irrigation_reliability": irrigation_reliability,
    }, None
