"""Data coverage & recommendation confidence scoring (Problems 9, Climate & Soil Reliability).

Evaluates recommendation confidence strictly separately from heuristic agronomic
suitability and economic potential, accounting for:
- Weighted data coverage across both overall and agronomic-only factors
- Data source reliability (measured lab vs govt SHC vs modelled SoilGrids vs regional estimate;
  observed weather vs division climatology; live APMC vs cached/MSP)
- Geographic relevance (tehsil/farm vs district vs division vs national floor)
- Data freshness (soil measurement age and APMC market observation age)
"""

from typing import Any, Dict, List, Optional

from ..config import AGRONOMIC_WEIGHTS, HYBRID_WEIGHTS


def compute_confidence(
    factor_scores: Dict[str, Optional[float]],
    coverage_fractions: Dict[str, float],
    missing_data: List[str],
    climate_metadata: Optional[Dict[str, Any]] = None,
    soil_metadata: Optional[Dict[str, Any]] = None,
    market_info: Optional[Dict[str, Any]] = None,
    water_metadata: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Compute reliability-aware data coverage, confidence tier ('high'|'medium'|'low'), and diagnostics."""
    total_weight = sum(HYBRID_WEIGHTS.values()) or 1.0
    effective_weight = 0.0
    raw_present_weight = 0.0
    for factor_key, weight in HYBRID_WEIGHTS.items():
        if factor_scores.get(factor_key) is not None:
            if (
                factor_key == "soil"
                and soil_metadata
                and soil_metadata.get("raw_param_coverage_fraction") is not None
            ):
                raw_frac = max(0.0, min(1.0, float(soil_metadata["raw_param_coverage_fraction"])))
            else:
                raw_frac = 1.0
            raw_present_weight += weight * raw_frac
            frac = max(0.0, min(1.0, float(coverage_fractions.get(factor_key, 1.0))))
            effective_weight += weight * frac

    total_agro_weight = sum(AGRONOMIC_WEIGHTS.values()) or 1.0
    effective_agro_weight = 0.0
    for factor_key, weight in AGRONOMIC_WEIGHTS.items():
        if factor_scores.get(factor_key) is not None:
            frac = max(0.0, min(1.0, float(coverage_fractions.get(factor_key, 1.0))))
            effective_agro_weight += weight * frac

    data_coverage_percent = round((effective_weight / total_weight) * 100.0, 1)
    agronomic_coverage_percent = round((effective_agro_weight / total_agro_weight) * 100.0, 1)
    raw_presence_percent = round((raw_present_weight / total_weight) * 100.0, 1)

    rainfall_missing = (factor_scores.get("rainfall") is None) or ("rainfall" in missing_data)
    temperature_missing = (factor_scores.get("temperature") is None) or ("temperature" in missing_data)
    soil_missing = (
        (factor_scores.get("soil") is None)
        or ("soil" in missing_data)
        or ("regional_soil_chemistry" in missing_data)
    )
    water_missing = (
        (factor_scores.get("water") is None)
        or (factor_scores.get("growing_water") is None)
        or ("water" in missing_data)
        or ("growing_water" in missing_data)
    )

    has_critical_missing = rainfall_missing or temperature_missing or soil_missing or water_missing
    missing_both_climate = rainfall_missing and temperature_missing

    # Climate metadata inspection
    is_observed_climate = True
    is_fallback_climate = False
    climate_type = "unknown"
    climate_geo = "unknown"
    if climate_metadata:
        is_observed_climate = bool(climate_metadata.get("is_observed_weather", False))
        is_fallback_climate = bool(climate_metadata.get("is_fallback", False))
        climate_type = str(climate_metadata.get("climate_type") or "unknown")
        climate_geo = str(climate_metadata.get("geographic_resolution") or "unknown")

    # Soil metadata inspection
    soil_provenance = (soil_metadata or {}).get("provenance") or "unknown"
    is_field_lab_soil = bool((soil_metadata or {}).get("is_field_lab_measurement", False))
    is_stale_soil = bool((soil_metadata or {}).get("is_stale", False))
    soil_freshness = (soil_metadata or {}).get("freshness_status") or "unknown"
    soil_geo = "farm" if soil_provenance in ("measured_lab", "government_soil_card", "farmer_submitted") else (
        "tehsil" if soil_provenance == "soilgrids_modelled" else "regional_estimate"
    )

    # Market metadata inspection
    market_freshness = (market_info or {}).get("freshnessStatus") or "unknown"
    market_provenance = (market_info or {}).get("provenanceType") or "unknown"
    is_stale_market = bool((market_info or {}).get("isStale", False))
    market_source_type = (market_info or {}).get("activePriceSource") or "unavailable"
    market_geo_map = {
        "apmc": "district",
        "division_apmc": "division",
        "msp": "national_msp",
        "frp": "national_frp",
        "state_benchmark": "state_benchmark",
    }
    market_geo = market_geo_map.get(market_source_type, "unavailable")

    # Water metadata inspection
    water_reliability_known = (
        water_metadata.get("irrigation_reliability") is not None
        or water_metadata.get("water_source") == "rainfed"
    ) if water_metadata else True

    limiting_factors: List[str] = []
    if rainfall_missing:
        limiting_factors.append("Missing growing-period rainfall data")
    if temperature_missing:
        limiting_factors.append("Missing growing-period temperature data")
    if factor_scores.get("soil") is None:
        limiting_factors.append("Missing soil texture and chemistry data")
    elif soil_provenance == "regional_estimate":
        limiting_factors.append("Soil evaluation relies on farmer-selected texture only (no lab chemistry)")
    elif soil_provenance == "soilgrids_modelled":
        limiting_factors.append("Soil evaluation uses modelled SoilGrids baseline rather than a field lab test")
    if is_stale_soil:
        limiting_factors.append("Soil measurement is older than 3 years (stale soil report)")
    if "ec" in missing_data:
        limiting_factors.append("Soil salinity (EC) not measured")
    if climate_metadata and not is_observed_climate and climate_type != "unavailable":
        limiting_factors.append(
            f"Climate uses {climate_geo}-level {climate_type} rather than local weather station observations"
        )
    if not water_reliability_known:
        limiting_factors.append("Irrigation reliability not specified for irrigated source")
    if factor_scores.get("market") is None:
        limiting_factors.append("No APMC, MSP, FRP, or state market benchmark available for district")
    elif market_source_type == "division_apmc":
        limiting_factors.append("Uses same-division APMC hub price (no direct district mandi record for this crop)")
    elif is_stale_market:
        limiting_factors.append("District APMC price snapshot is stale (> 30 days old)")

    # Geographic relevance summary
    if climate_metadata and not is_observed_climate:
        overall_geo = climate_geo
    elif soil_provenance in ("measured_lab", "government_soil_card", "farmer_submitted") and is_observed_climate:
        overall_geo = "tehsil_farm"
    elif soil_provenance == "soilgrids_modelled":
        overall_geo = "tehsil"
    else:
        overall_geo = "regional"

    # Confidence tier determination
    is_unverified_regional_soil = soil_provenance in ("regional_estimate", "soilgrids_modelled")
    any_core_factor_none = any(
        factor_scores.get(k) is None for k in ("rainfall", "temperature", "soil", "water", "growing_water")
    )
    if (
        missing_both_climate
        or data_coverage_percent < 55.0
        or agronomic_coverage_percent < 55.0
        or (any_core_factor_none and (data_coverage_percent < 65.0 or agronomic_coverage_percent < 65.0))
        or (is_fallback_climate and data_coverage_percent < 70.0)
        or ((rainfall_missing or temperature_missing) and is_unverified_regional_soil)
    ):
        confidence = "low"
    elif (
        data_coverage_percent >= 80.0
        and agronomic_coverage_percent >= 80.0
        and not has_critical_missing
        and len(missing_data) <= 1
        and is_observed_climate
        and not is_fallback_climate
        and not is_unverified_regional_soil
        and not is_stale_soil
    ):
        confidence = "high"
    else:
        confidence = "medium"

    # Numeric confidence index aligned strictly with tier boundaries (NOT a crop-success probability)
    raw_conf_score = agronomic_coverage_percent * 0.70 + data_coverage_percent * 0.30
    if is_stale_soil:
        raw_conf_score -= 6.0
    if is_stale_market:
        raw_conf_score -= 3.0
    if confidence == "low":
        confidence_score = round(min(54.0, max(5.0, raw_conf_score)), 1)
    elif confidence == "medium":
        confidence_score = round(min(79.0, max(55.0, raw_conf_score)), 1)
    else:
        confidence_score = round(min(99.0, max(80.0, raw_conf_score)), 1)

    return {
        "confidence": confidence,
        "confidence_score": confidence_score,
        "data_coverage_percent": data_coverage_percent,
        "agronomic_coverage_percent": agronomic_coverage_percent,
        "raw_presence_percent": raw_presence_percent,
        "confidence_details": {
            "source_reliability": {
                "climate": climate_type,
                "soil": soil_provenance,
                "soil_is_field_lab": is_field_lab_soil,
                "water_reliability_specified": water_reliability_known,
                "market": market_provenance,
            },
            "geographic_relevance": {
                "overall": overall_geo,
                "climate": climate_geo,
                "soil": soil_geo,
                "market": market_geo,
            },
            "freshness": {
                "climate": "observed_current" if is_observed_climate else (
                    "static_baseline" if climate_type == "historical_baseline" else climate_type
                ),
                "soil": soil_freshness,
                "soil_is_stale": is_stale_soil,
                "market": market_freshness,
                "market_is_stale": is_stale_market,
            },
            "limiting_factors": limiting_factors,
            "is_probability": False,
        },
    }
