"""Crop-specific growing-period rainfall & dry-spell scoring (Problem 7 & Water Separation).

Evaluates pure meteorological rainfall suitability over each permitted sowing
scenario's growing period (plus annual baseline context when complete),
without double-counting farm irrigation infrastructure (`water_source`), and
reports exact climate dataset resolution/provenance without fabricating data.
"""

from typing import Any, Dict, List, Optional

from .climate_scoring import (
    MONTH_ABBR_EN,
    MONTH_ABBR_MR,
    compute_climate_coverage_fraction,
    format_window_label,
    get_sowing_window_scenarios,
    normalize_sowing_month,
    resolve_division_climate,
)


def _score_rainfall_scenario(
    crop: Dict[str, Any],
    monthly_climate: Dict[int, Dict[str, Any]],
    scenario: Dict[str, Any],
    ext_factors: Optional[Dict[str, Any]],
) -> Dict[str, Any]:
    window_months = scenario["window_months"]
    rain_vals = [monthly_climate.get(m, {}).get("rain_mm") for m in window_months]
    if any(v is None for v in rain_vals):
        return {
            **scenario,
            "score": None,
            "growing_rain_mm": None,
            "dry_spell_risk": None,
            "complete": False,
        }

    growing_rain_mm = sum(float(v) for v in rain_vals)
    dry_vals = [
        float(monthly_climate[m]["dry_spell_risk"])
        for m in window_months
        if monthly_climate.get(m, {}).get("dry_spell_risk") is not None
    ]
    avg_dry_spell_risk = (sum(dry_vals) / len(dry_vals)) if dry_vals else None

    ideal_min = float(crop["ideal_rain_min"])
    ideal_max = float(crop["ideal_rain_max"])
    abs_min = float(crop["abs_rain_min"])
    abs_max = float(crop["abs_rain_max"])
    water_need = crop.get("water_need", "moderate")

    # 1. Pure meteorological growing-period rainfall fit (independent of irrigation)
    if ideal_min <= growing_rain_mm <= ideal_max:
        base_score = 96.0
    elif growing_rain_mm < ideal_min:
        if growing_rain_mm >= abs_min:
            span = max(40.0, ideal_min - abs_min)
            deficit_ratio = (ideal_min - growing_rain_mm) / span
            base_score = max(55.0, 90.0 - deficit_ratio * 35.0)
        else:
            over_deficit = (abs_min - growing_rain_mm) / max(50.0, abs_min)
            base_score = max(20.0, 52.0 - over_deficit * 35.0)
    else:
        if growing_rain_mm <= abs_max:
            span = max(100.0, abs_max - ideal_max)
            excess_ratio = (growing_rain_mm - ideal_max) / span
            base_score = max(55.0, 94.0 - excess_ratio * 38.0)
        else:
            over_ratio = (growing_rain_mm - abs_max) / max(200.0, abs_max)
            base_score = max(22.0, 52.0 - over_ratio * 35.0)

    # 2. Meteorological dry-spell distribution hazard (independent of farm water_source)
    dry_penalty = 0.0
    if avg_dry_spell_risk is not None and growing_rain_mm <= ideal_max and avg_dry_spell_risk >= 0.25:
        if water_need == "high":
            dry_penalty = (avg_dry_spell_risk - 0.20) * 24.0
        elif water_need == "moderate":
            dry_penalty = max(0.0, (avg_dry_spell_risk - 0.24) * 16.0)

    off_season_penalty = 0.0 if scenario["is_permitted"] else 10.0
    computed = max(20.0, min(99.0, base_score - dry_penalty - off_season_penalty))

    # Gentle anchor from DB regional_crop_factors ext_rain if present on valid sowing window
    if ext_factors and ext_factors.get("ext_rain") is not None and scenario["is_permitted"]:
        ext_r = float(ext_factors["ext_rain"])
        computed = max(20.0, min(99.0, computed * 0.85 + ext_r * 0.15))

    return {
        **scenario,
        "score": float(round(computed)),
        "growing_rain_mm": round(growing_rain_mm, 1),
        "dry_spell_risk": round(avg_dry_spell_risk, 2) if avg_dry_spell_risk is not None else None,
        "complete": True,
    }


def score_rainfall(
    crop: Dict[str, Any],
    region: Dict[str, Any],
    water_source: Optional[str] = None,
    ext_factors: Optional[Dict[str, Any]] = None,
    sowing_month: Optional[int] = None,
    weather_data: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Score pure meteorological growing-period rainfall across permitted sowing scenarios.

    Note: `water_source` is accepted for backward-compatible signatures only and is
    intentionally NOT used inside rainfall scoring to prevent double counting with
    `water_scoring.py`.
    """
    del water_source  # Explicitly unused to guarantee zero irrigation double counting

    resolved = resolve_division_climate(region, weather_data=weather_data)
    monthly_climate = resolved["monthly_climate"]
    climate_meta = resolved["climate_metadata"]
    division = resolved["division"]

    if not monthly_climate:
        return {
            "score": None,
            "coverage_fraction": 0.0,
            "rain_conflict": False,
            "growing_rain_mm": None,
            "annual_rain_mm": None,
            "dry_spell_risk": None,
            "window_months": [],
            "selected_sowing_month": normalize_sowing_month(sowing_month),
            "best_sowing_month": None,
            "crosses_year_boundary": False,
            "sowing_scenarios": [],
            "climate_metadata": climate_meta,
            "data_source": None,
            "limitation": "Rainfall baseline unavailable for region",
            "reason_mr": "पावसाची आकडेवारी उपलब्ध नाही",
            "reason_en": "Rainfall baseline unavailable for region",
        }

    # Compute annual rainfall ONLY if all 12 calendar months are present (never fabricate)
    annual_vals = [monthly_climate.get(m, {}).get("rain_mm") for m in range(1, 13)]
    annual_rain_mm = round(sum(float(v) for v in annual_vals), 1) if all(v is not None for v in annual_vals) else None

    sowing_months = crop.get("sowing_months") or [6, 7]
    duration_days = int(crop.get("duration_days") or 120)
    sel_month = normalize_sowing_month(sowing_month)
    scenarios = get_sowing_window_scenarios(
        sowing_months=sowing_months,
        duration_days=duration_days,
        selected_sowing_month=sel_month,
    )

    evaluated = [
        _score_rainfall_scenario(crop, monthly_climate, sc, ext_factors)
        for sc in scenarios
    ]
    valid_scenarios = [sc for sc in evaluated if sc["complete"] and sc["score"] is not None]

    if not valid_scenarios:
        return {
            "score": None,
            "coverage_fraction": 0.0,
            "rain_conflict": False,
            "growing_rain_mm": None,
            "annual_rain_mm": annual_rain_mm,
            "dry_spell_risk": None,
            "window_months": evaluated[0]["window_months"] if evaluated else [],
            "selected_sowing_month": sel_month,
            "best_sowing_month": None,
            "crosses_year_boundary": bool(evaluated and evaluated[0]["crosses_year_boundary"]),
            "sowing_scenarios": evaluated,
            "climate_metadata": {
                **climate_meta,
                "climate_type": "unavailable",
            },
            "data_source": None,
            "limitation": "Incomplete monthly rainfall measurements for growing window",
            "reason_mr": "लागवड कालावधीतील पावसाची आकडेवारी अपूर्ण आहे",
            "reason_en": "Rainfall measurements unavailable for crop growing window",
        }

    chosen = max(valid_scenarios, key=lambda sc: (sc["score"], -sc["sowing_month"]))
    growing_rain_mm = chosen["growing_rain_mm"]
    ideal_min = float(crop["ideal_rain_min"])
    abs_max = float(crop["abs_rain_max"])
    rain_conflict = bool(chosen["score"] <= 35.0 or (growing_rain_mm > abs_max and chosen["score"] <= 45.0))

    win_en = format_window_label(chosen["window_months"], "en")
    win_mr = format_window_label(chosen["window_months"], "mr")
    sow_en = MONTH_ABBR_EN[chosen["sowing_month"]]
    sow_mr = MONTH_ABBR_MR[chosen["sowing_month"]]

    if growing_rain_mm > abs_max:
        r_mr = f"{sow_mr} पेरणीत ({win_mr}) अतिवृष्टी ({growing_rain_mm:.0f} mm) - पाणी साचण्याचा धोका"
        r_en = f"{sow_en} sowing ({win_en}): excess rainfall ({growing_rain_mm:.0f} mm) poses waterlogging risk"
    elif growing_rain_mm < ideal_min:
        r_mr = f"{sow_mr} पेरणीत ({win_mr}) नैसर्गिक पाऊस ({growing_rain_mm:.0f} mm) अपेक्षित गरजेपेक्षा कमी"
        r_en = f"{sow_en} sowing ({win_en}): growing-period rainfall ({growing_rain_mm:.0f} mm) is below crop ideal ({ideal_min:.0f} mm)"
    else:
        r_mr = f"{sow_mr} पेरणीत ({win_mr}) हंगामी पाऊस ({growing_rain_mm:.0f} mm) या पिकासाठी पोषक"
        r_en = f"{sow_en} sowing ({win_en}): growing-period rainfall ({growing_rain_mm:.0f} mm) fits crop requirement"

    limitation = (
        climate_meta["precision_note"]
        if not climate_meta["is_observed_weather"]
        else None
    )

    return {
        "score": chosen["score"],
        "coverage_fraction": compute_climate_coverage_fraction(climate_meta),
        "rain_conflict": rain_conflict,
        "growing_rain_mm": growing_rain_mm,
        "annual_rain_mm": annual_rain_mm,
        "dry_spell_risk": chosen["dry_spell_risk"],
        "window_months": chosen["window_months"],
        "selected_sowing_month": sel_month,
        "best_sowing_month": chosen["sowing_month"],
        "sowing_month_permitted": chosen["is_permitted"],
        "crosses_year_boundary": chosen["crosses_year_boundary"],
        "sowing_scenarios": evaluated,
        "climate_metadata": climate_meta,
        "data_source": climate_meta["data_source"] or f"Division Monthly Climatology Baseline ({division})",
        "limitation": limitation,
        "reason_mr": r_mr,
        "reason_en": r_en,
    }

