"""Crop-specific growing-window temperature scoring (Problem 6 & Climate Audit).

Evaluates temperature independently for each permitted sowing month across its
crop-specific growing duration (including year-boundary transitions), uses the
farmer-selected sowing month when provided or selects and explains the best
valid scenario, and exposes dataset resolution/provenance metadata.
"""

import math
from typing import Any, Dict, List, Optional, Union

from ..config import (
    COVERAGE_RELIABILITY_FACTORS,
    DISTRICT_TO_DIVISION,
    DIVISION_CLIMATE_ALIASES,
    DIVISION_CLIMATE_METADATA,
    DIVISION_MONTHLY_CLIMATE,
)


def compute_climate_coverage_fraction(climate_metadata: Optional[Dict[str, Any]]) -> float:
    """Return honest coverage fraction reflecting climate source & spatial granularity."""
    if not climate_metadata:
        return 0.0
    ctype = str(climate_metadata.get("climate_type") or "unavailable")
    if ctype == "unavailable":
        return 0.0
    geo = str(climate_metadata.get("geographic_resolution") or "division").lower()
    is_obs = bool(climate_metadata.get("is_observed_weather", False))
    is_fb = bool(climate_metadata.get("is_fallback", False))
    table = COVERAGE_RELIABILITY_FACTORS["climate"]
    if is_obs and not is_fb:
        if geo in ("tehsil", "station", "farm", "village"):
            return table["observed_tehsil"]
        return table["observed_district"]
    if is_fb or ctype in ("regional_estimate", "fallback"):
        return table["regional_estimate"]
    return table["historical_baseline_division"]

MONTH_ABBR_EN = {
    1: "Jan", 2: "Feb", 3: "Mar", 4: "Apr", 5: "May", 6: "Jun",
    7: "Jul", 8: "Aug", 9: "Sep", 10: "Oct", 11: "Nov", 12: "Dec",
}

MONTH_ABBR_MR = {
    1: "जाने", 2: "फेब्रु", 3: "मार्च", 4: "एप्रिल", 5: "मे", 6: "जून",
    7: "जुलै", 8: "ऑगस्ट", 9: "सप्टें", 10: "ऑक्टो", 11: "नोव्हें", 12: "डिसें",
}


def normalize_sowing_month(value: Any) -> Optional[int]:
    """Parse an optional sowing month (1..12); raise ValueError for invalid explicit values."""
    if value is None:
        return None
    if isinstance(value, bool):
        raise ValueError("sowing_month must be an integer between 1 and 12")
    if isinstance(value, str):
        stripped = value.strip()
        if not stripped:
            return None
        value = stripped
    try:
        num = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError("sowing_month must be an integer between 1 and 12") from exc
    if not math.isfinite(num) or num != int(num):
        raise ValueError("sowing_month must be a whole integer between 1 and 12")
    month = int(num)
    if month < 1 or month > 12:
        raise ValueError("sowing_month must be between 1 and 12")
    return month


def get_growing_window_for_start_month(start_month: int, duration_days: int) -> List[int]:
    """Return ordered calendar months (1..12) from start_month through crop duration."""
    if start_month < 1 or start_month > 12:
        raise ValueError(f"Invalid start_month: {start_month}")
    days = max(1, int(duration_days or 120))
    num_months = max(1, min(12, math.ceil(days / 30.0)))
    months: List[int] = []
    for offset in range(num_months):
        m = ((start_month - 1 + offset) % 12) + 1
        if m not in months:
            months.append(m)
    return months


def _crosses_year_boundary(window_months: List[int]) -> bool:
    return any(window_months[i + 1] < window_months[i] for i in range(len(window_months) - 1))


def format_window_label(window_months: List[int], lang: str = "en") -> str:
    if not window_months:
        return ""
    names = MONTH_ABBR_MR if lang == "mr" else MONTH_ABBR_EN
    if len(window_months) == 1:
        return names[window_months[0]]
    return f"{names[window_months[0]]}-{names[window_months[-1]]}"


def get_sowing_window_scenarios(
    sowing_months: Union[int, List[int]],
    duration_days: int,
    selected_sowing_month: Optional[int] = None,
) -> List[Dict[str, Any]]:
    """Build per-sowing-month growing-period scenarios covering duration & year-end wrap."""
    if isinstance(sowing_months, int):
        raw_list = [sowing_months]
    else:
        raw_list = list(sowing_months or [6])

    permitted: List[int] = []
    for item in raw_list:
        try:
            m = int(item)
        except (TypeError, ValueError):
            continue
        if 1 <= m <= 12 and m not in permitted:
            permitted.append(m)
    if not permitted:
        permitted = [6]

    sel_m = normalize_sowing_month(selected_sowing_month)
    target_months = [sel_m] if sel_m is not None else permitted

    scenarios: List[Dict[str, Any]] = []
    for m in target_months:
        win = get_growing_window_for_start_month(m, duration_days)
        scenarios.append({
            "sowing_month": m,
            "window_months": win,
            "num_months": len(win),
            "crosses_year_boundary": _crosses_year_boundary(win),
            "is_permitted": m in permitted,
            "is_farmer_selected": sel_m is not None,
        })
    return scenarios


def get_growing_window_months(
    sowing_months: Union[int, List[int]],
    duration_days: int,
    selected_sowing_month: Optional[int] = None,
) -> List[int]:
    """Return calendar months covering the selected sowing scenario or all permitted scenarios."""
    scenarios = get_sowing_window_scenarios(
        sowing_months=sowing_months,
        duration_days=duration_days,
        selected_sowing_month=selected_sowing_month,
    )
    if len(scenarios) == 1:
        return list(scenarios[0]["window_months"])

    union_months: List[int] = []
    for sc in scenarios:
        for m in sc["window_months"]:
            if m not in union_months:
                union_months.append(m)
    return union_months


def resolve_division_climate(
    region: Dict[str, Any],
    weather_data: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Resolve monthly climate profile together with dataset resolution & reliability metadata."""
    if weather_data and isinstance(weather_data, dict) and isinstance(weather_data.get("monthly"), dict):
        ctype = str(weather_data.get("climate_type") or "observed_weather")
        geo_res = str(weather_data.get("geographic_resolution") or "tehsil")
        is_obs = bool(weather_data.get("is_observed_weather", ctype == "observed_weather"))
        is_fb = bool(weather_data.get("is_fallback", ctype in ("regional_estimate", "fallback")))
        src = weather_data.get("data_source") or "Station Weather Observations"
        return {
            "division": region.get("division") or region.get("district"),
            "monthly_climate": weather_data["monthly"],
            "climate_metadata": {
                "climate_type": ctype,
                "geographic_resolution": geo_res,
                "is_observed_weather": is_obs,
                "is_fallback": is_fb,
                "division": region.get("division"),
                "data_source": src,
                "precision_note": weather_data.get("precision_note")
                or f"{ctype} at {geo_res} resolution ({src})",
            },
        }

    raw_div = (region.get("division") or "").strip()
    district = (region.get("district") or "").strip()
    division = None
    mapped_via = None

    if raw_div in DIVISION_MONTHLY_CLIMATE:
        division = raw_div
        mapped_via = "direct_division"
    elif raw_div in DIVISION_CLIMATE_ALIASES:
        division = DIVISION_CLIMATE_ALIASES[raw_div]
        mapped_via = "division_alias"
    elif district in DISTRICT_TO_DIVISION:
        division = DISTRICT_TO_DIVISION[district]
        mapped_via = "district_to_division"

    monthly_climate = DIVISION_MONTHLY_CLIMATE.get(division or "")
    if not monthly_climate:
        return {
            "division": division,
            "monthly_climate": None,
            "climate_metadata": {
                "climate_type": "unavailable",
                "geographic_resolution": "unknown",
                "is_observed_weather": False,
                "is_fallback": False,
                "division": division,
                "data_source": None,
                "precision_note": "No observed weather or historical climatology baseline available for region.",
            },
        }

    return {
        "division": division,
        "monthly_climate": monthly_climate,
        "climate_metadata": {
            "climate_type": DIVISION_CLIMATE_METADATA["climate_type"],
            "geographic_resolution": DIVISION_CLIMATE_METADATA["geographic_resolution"],
            "is_observed_weather": DIVISION_CLIMATE_METADATA["is_observed_weather"],
            "is_fallback": False,
            "mapped_via": mapped_via,
            "division": division,
            "data_source": f"{DIVISION_CLIMATE_METADATA['source_label']} ({division})",
            "precision_note": DIVISION_CLIMATE_METADATA["precision_note"],
        },
    }


def _score_temp_scenario(
    crop: Dict[str, Any],
    monthly_climate: Dict[int, Dict[str, Any]],
    scenario: Dict[str, Any],
    ext_factors: Optional[Dict[str, Any]],
) -> Dict[str, Any]:
    window_months = scenario["window_months"]
    mins = [monthly_climate.get(m, {}).get("temp_min") for m in window_months]
    maxs = [monthly_climate.get(m, {}).get("temp_max") for m in window_months]
    if any(v is None for v in mins) or any(v is None for v in maxs):
        return {
            **scenario,
            "score": None,
            "growing_mean_temp": None,
            "coolest_min": None,
            "hottest_max": None,
            "stress_penalty": 0.0,
            "stress_notes_mr": [],
            "stress_notes_en": [],
            "complete": False,
        }

    means = [(float(lo) + float(hi)) / 2.0 for lo, hi in zip(mins, maxs)]
    window_mean = sum(means) / len(means)
    coolest_min = float(min(mins))
    hottest_max = float(max(maxs))

    ideal_min = float(crop["ideal_temp_min"])
    ideal_max = float(crop["ideal_temp_max"])
    abs_min = float(crop["abs_temp_min"])
    abs_max = float(crop["abs_temp_max"])

    if ideal_min <= window_mean <= ideal_max:
        base_score = 96.0
    elif window_mean < ideal_min:
        span = max(2.0, ideal_min - abs_min)
        deficit = ideal_min - window_mean
        base_score = max(30.0, 92.0 - (deficit / span) * 45.0)
    else:
        span = max(2.0, abs_max - ideal_max)
        excess = window_mean - ideal_max
        base_score = max(30.0, 92.0 - (excess / span) * 45.0)

    # Agronomically justified extreme heat/cold stress penalties only when biological
    # absolute tolerances are exceeded (avoids false penalties on normal diurnal range).
    stress_penalty = 0.0
    stress_notes_mr: List[str] = []
    stress_notes_en: List[str] = []

    if hottest_max > abs_max + 1.0:
        over = hottest_max - abs_max
        stress_penalty += min(30.0, over * 6.5)
        stress_notes_mr.append(f"कमाल तापमान {hottest_max:.1f}°C सहनशीलतेपेक्षा ({abs_max:.0f}°C) जास्त")
        stress_notes_en.append(f"Peak temp reaches {hottest_max:.1f}°C above {abs_max:.0f}°C tolerance")

    if coolest_min < abs_min - 1.0:
        under = abs_min - coolest_min
        stress_penalty += min(28.0, under * 6.0)
        stress_notes_mr.append(f"किमान तापमान {coolest_min:.1f}°C सहनशीलतेपेक्षा ({abs_min:.0f}°C) खाली")
        stress_notes_en.append(f"Min temp drops to {coolest_min:.1f}°C below {abs_min:.0f}°C threshold")

    off_season_penalty = 0.0
    if not scenario["is_permitted"]:
        off_season_penalty = 12.0
        stress_notes_mr.append("निवडलेला पेरणी महिना या पिकाच्या शिफारस केलेल्या हंगामाबाहेर आहे")
        stress_notes_en.append("Selected sowing month is outside the crop's recommended sowing calendar")

    computed = max(25.0, min(99.0, base_score - stress_penalty - off_season_penalty))

    if ext_factors and ext_factors.get("ext_temp") is not None and scenario["is_permitted"]:
        ext_t = float(ext_factors["ext_temp"])
        computed = max(25.0, min(99.0, computed * 0.85 + ext_t * 0.15))

    return {
        **scenario,
        "score": float(round(computed)),
        "growing_mean_temp": round(window_mean, 1),
        "coolest_min": round(coolest_min, 1),
        "hottest_max": round(hottest_max, 1),
        "stress_penalty": round(stress_penalty, 1),
        "stress_notes_mr": stress_notes_mr,
        "stress_notes_en": stress_notes_en,
        "complete": True,
    }


def score_temperature(
    crop: Dict[str, Any],
    region: Dict[str, Any],
    ext_factors: Optional[Dict[str, Any]] = None,
    sowing_month: Optional[int] = None,
    weather_data: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Score crop temperature fit independently across permitted sowing windows."""
    resolved = resolve_division_climate(region, weather_data=weather_data)
    monthly_climate = resolved["monthly_climate"]
    climate_meta = resolved["climate_metadata"]
    division = resolved["division"]

    if not monthly_climate:
        return {
            "score": None,
            "coverage_fraction": 0.0,
            "temp_conflict": False,
            "growing_mean_temp": None,
            "window_months": [],
            "selected_sowing_month": normalize_sowing_month(sowing_month),
            "best_sowing_month": None,
            "crosses_year_boundary": False,
            "sowing_scenarios": [],
            "climate_metadata": climate_meta,
            "data_source": None,
            "limitation": "Temperature profile unavailable for region",
            "reason_mr": "हवामान तापमान माहिती उपलब्ध नाही",
            "reason_en": "Temperature profile unavailable for region",
        }

    sowing_months = crop.get("sowing_months") or [6, 7]
    duration_days = int(crop.get("duration_days") or 120)
    sel_month = normalize_sowing_month(sowing_month)
    scenarios = get_sowing_window_scenarios(
        sowing_months=sowing_months,
        duration_days=duration_days,
        selected_sowing_month=sel_month,
    )

    evaluated = [
        _score_temp_scenario(crop, monthly_climate, sc, ext_factors)
        for sc in scenarios
    ]
    valid_scenarios = [sc for sc in evaluated if sc["complete"] and sc["score"] is not None]

    if not valid_scenarios:
        return {
            "score": None,
            "coverage_fraction": 0.0,
            "temp_conflict": False,
            "growing_mean_temp": None,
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
            "limitation": "Incomplete monthly temperature measurements for growing window",
            "reason_mr": "लागवड कालावधीतील तापमान आकडेवारी अपूर्ण आहे",
            "reason_en": "Temperature measurements unavailable for crop growing window",
        }

    # Select best valid scenario (or the single farmer-selected scenario)
    chosen = max(valid_scenarios, key=lambda sc: (sc["score"], -sc["sowing_month"]))
    window_mean = chosen["growing_mean_temp"]
    win_en = format_window_label(chosen["window_months"], "en")
    win_mr = format_window_label(chosen["window_months"], "mr")
    sow_en = MONTH_ABBR_EN[chosen["sowing_month"]]
    sow_mr = MONTH_ABBR_MR[chosen["sowing_month"]]
    ideal_min = float(crop["ideal_temp_min"])
    ideal_max = float(crop["ideal_temp_max"])
    abs_min = float(crop["abs_temp_min"])
    abs_max = float(crop["abs_temp_max"])

    temp_conflict = bool(
        window_mean < abs_min
        or window_mean > abs_max
        or chosen["score"] <= 40.0
    )

    if sel_month is not None:
        prefix_en = f"Farmer-selected {sow_en} sowing ({win_en})"
        prefix_mr = f"निवडलेली {sow_mr} पेरणी ({win_mr})"
    elif len(valid_scenarios) > 1:
        prefix_en = f"Best sowing window {sow_en} ({win_en})"
        prefix_mr = f"सर्वोत्तम पेरणी {sow_mr} ({win_mr})"
    else:
        prefix_en = f"Sowing {sow_en} ({win_en})"
        prefix_mr = f"पेरणी {sow_mr} ({win_mr})"

    if chosen["stress_notes_en"]:
        r_mr = f"{prefix_mr}: सरासरी तापमान {window_mean:.1f}°C ({chosen['stress_notes_mr'][0]})"
        r_en = f"{prefix_en}: mean {window_mean:.1f}°C ({chosen['stress_notes_en'][0]})"
    else:
        r_mr = f"{prefix_mr}: हंगामी तापमान ({window_mean:.1f}°C) या पिकासाठी अनुकूल"
        r_en = f"{prefix_en}: growing-window temp ({window_mean:.1f}°C) aligns with ideal {ideal_min:.0f}-{ideal_max:.0f}°C"

    limitation = (
        climate_meta["precision_note"]
        if not climate_meta["is_observed_weather"]
        else None
    )

    return {
        "score": chosen["score"],
        "coverage_fraction": compute_climate_coverage_fraction(climate_meta),
        "temp_conflict": temp_conflict,
        "growing_mean_temp": window_mean,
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

