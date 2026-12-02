"""Water availability, crop-cycle moisture balance, and season compatibility scoring.

Separates:
1. `water_score`: Farm irrigation supply adequacy (`water_source` + optional
   `irrigation_reliability`) relative to the crop's intrinsic `water_need`,
   without arbitrary category bonuses or rainfall/season double counting.
2. `growing_water_score`: Net crop-cycle moisture balance combining actual
   growing-period rainfall (`growing_rain_mm`) with supplemental irrigation
   buffering (never fabricating rainfall when missing).
"""

import math
from typing import Any, Dict, Optional

from ..config import (
    COVERAGE_RELIABILITY_FACTORS,
    VALID_IRRIGATION_RELIABILITY,
    VALID_SEASONS,
    VALID_WATER_SOURCES,
)


def normalize_irrigation_reliability(value: Any) -> Optional[float]:
    """Normalize optional irrigation reliability ('high'|'medium'|'low' or 0.0..1.0)."""
    if value is None:
        return None
    if isinstance(value, bool):
        raise ValueError("irrigation_reliability must be 'high', 'medium', 'low', or a number between 0 and 1")
    if isinstance(value, str):
        stripped = value.strip().lower()
        if not stripped:
            return None
        mapping = {"high": 0.95, "medium": 0.70, "low": 0.40}
        if stripped in mapping:
            return mapping[stripped]
        try:
            num = float(stripped)
        except ValueError as exc:
            raise ValueError(
                f"Invalid irrigation_reliability '{value}'. Must be one of {VALID_IRRIGATION_RELIABILITY} or 0.0-1.0."
            ) from exc
    else:
        try:
            num = float(value)
        except (TypeError, ValueError) as exc:
            raise ValueError("irrigation_reliability must be 'high', 'medium', 'low', or a number between 0 and 1") from exc

    if not math.isfinite(num) or num < 0.0 or num > 1.0:
        raise ValueError("irrigation_reliability must be a finite number between 0.0 and 1.0")
    return round(num, 3)


def _effective_irrigation_capacity(water_source: str, reliability: Optional[float]) -> float:
    """Compute effective supplemental irrigation capacity on [0.0, 1.0]."""
    if water_source == "rainfed":
        return 0.0
    if reliability is None:
        defaults = {"limited": 0.55, "canal": 0.90, "drip": 0.95}
        return defaults.get(water_source, 0.55)
    if water_source == "limited":
        return 0.30 + 0.45 * reliability
    if water_source == "canal":
        return 0.40 + 0.55 * reliability
    return 0.45 + 0.53 * reliability  # drip


def score_water_and_growing(
    crop: Dict[str, Any],
    water_source: str,
    season: str,
    ext_factors: Optional[Dict[str, Any]] = None,
    growing_rain_mm: Optional[float] = None,
    irrigation_reliability: Optional[Any] = None,
    rain_coverage_fraction: float = 1.0,
) -> Dict[str, Any]:
    """Evaluate irrigation infrastructure (`water`) and net crop-cycle water balance (`growing_water`)."""
    del ext_factors  # Avoid overriding farmer's actual water_source/rain balance with static guesses

    water_need = crop.get("water_need", "moderate")
    crop_season = crop.get("season", "kharif")
    duration_days = int(crop.get("duration_days") or 120)

    if water_source not in VALID_WATER_SOURCES:
        water_source = "limited"
    if season not in VALID_SEASONS:
        season = "all"

    rel_factor = normalize_irrigation_reliability(irrigation_reliability)
    eff_cap = _effective_irrigation_capacity(water_source, rel_factor)

    water_conflict = False
    season_conflict = season != "all" and crop_season != "annual" and season != crop_season

    # 1. Irrigation Supply Adequacy (`water_score`) - no arbitrary category bonuses
    if water_need == "low":
        water_score = 92.0
        if water_source == "rainfed":
            w_mr = "कमी पाण्यावर व कोरडवाहू शेतीत येणारे योग्य पीक"
            w_en = "Low crop water requirement matches rainfed supply without irrigation dependency"
        else:
            w_mr = "कमी पाण्याच्या गरजेमुळे सिंचन पाण्याची बचत होते"
            w_en = "Low crop water demand is easily met by available water supply"
    elif water_need == "moderate":
        if water_source == "rainfed":
            if duration_days >= 180 or crop_season in ("summer", "rabi"):
                water_score = 48.0
                w_mr = "दीर्घ मुदतीचे किंवा रब्बी/उन्हाळी पीक कोरडवाहूत पाणी टंचाईच्या जोखमीत"
                w_en = "Post-monsoon or long-duration water need carries moisture risk without irrigation"
            else:
                water_score = 72.0
                w_mr = "पावसाळ्यातील मध्यम पाणी गरजेचे पीक; सिंचन नसल्याने पावसाच्या वितरणावर अवलंबून"
                w_en = "Moderate kharif water demand; relies entirely on monsoon timing without irrigation"
        else:
            water_score = min(93.0, 56.0 + eff_cap * 52.0)
            if rel_factor is not None and rel_factor < 0.5:
                w_mr = "सिंचनाची खात्री कमी असल्याने मध्यम पाणी गरजेच्या पिकात ताण शक्य"
                w_en = "Low irrigation reliability may leave moderate crop water demand partially unmet"
            else:
                w_mr = "उपलब्ध सिंचनामुळे पिकाची मध्यम पाण्याची गरज पूर्ण होते"
                w_en = "Available irrigation capacity satisfies moderate crop water requirement"
    else:  # high water_need
        if water_source == "rainfed":
            water_score = 22.0
            water_conflict = True
            w_mr = "कोरडवाहू शेतीत जास्त पाणी लागणारे पीक अत्यंत जोखमीचे व अयोग्य"
            w_en = "High water-demand crop is unsuitable without supplemental irrigation"
        else:
            water_score = min(94.0, 22.0 + (eff_cap ** 1.4) * 80.0)
            if eff_cap < 0.50:
                water_conflict = True
                w_mr = "मर्यादित/अनिश्चित सिंचन जास्त पाणी लागणाऱ्या पिकासाठी अपुरे आहे"
                w_en = "Limited or unreliable irrigation is insufficient for high water-demand crop"
            elif water_source == "limited":
                w_mr = "विहीर/बोरवेल सिंचन जास्त पाण्याच्या पिकासाठी हंगामाच्या अखेरीस मर्यादित पडू शकते"
                w_en = "Well/borewell supply may tighten during peak demand for high-water crops"
            else:
                w_mr = "पुरेशा सिंचन व्यवस्थेमुळे जास्त पाण्याची गरज भागवता येते"
                w_en = "Irrigation infrastructure can support high crop water requirement"

    # 2. Net Crop-Cycle Moisture Balance (`growing_water_score`)
    # Uses actual growing-period rainfall + supplemental irrigation buffering; never fabricates rain
    # and does NOT duplicate the excess-rainfall waterlogging penalty already scored in rainfall_scoring.py.
    water_cov_table = COVERAGE_RELIABILITY_FACTORS["water"]
    water_cov = (
        water_cov_table["explicit_or_rainfed"]
        if (water_source == "rainfed" or rel_factor is not None)
        else water_cov_table["irrigated_without_reliability"]
    )
    if growing_rain_mm is None:
        growing_water_score: Optional[float] = None
        growing_water_coverage = 0.0
    else:
        ideal_rain_min = float(crop.get("ideal_rain_min") or 400.0)

        if crop_season in ("rabi", "summer"):
            if water_need == "low":
                # Hardy post-monsoon crops leverage residual soil moisture + minor winter showers
                rain_ratio = 0.80 if growing_rain_mm >= float(crop.get("abs_rain_min") or 0.0) else 0.55
                if growing_rain_mm >= ideal_rain_min:
                    rain_ratio = 0.90
            else:
                # Rabi/Summer moderate/high crops need ~350-450mm ET beyond minor winter showers
                rain_ratio = min(0.45, float(growing_rain_mm) / 350.0)
        else:
            rain_ratio = min(1.0, float(growing_rain_mm) / max(100.0, ideal_rain_min))
            if water_source == "rainfed" and duration_days >= 180:
                # Carryover dry-season moisture deficit when duration extends well past monsoon
                rain_ratio *= 0.72

        moisture_gap = max(0.0, 1.0 - rain_ratio)
        net_fulfillment = min(1.0, rain_ratio + moisture_gap * eff_cap)

        raw_growing = 20.0 + net_fulfillment * 75.0
        if water_conflict:
            raw_growing = min(raw_growing, 35.0)
        growing_water_score = float(round(max(20.0, min(96.0, raw_growing))))
        bounded_rain_cov = max(0.0, min(1.0, float(rain_coverage_fraction)))
        growing_water_coverage = round(min(water_cov, bounded_rain_cov), 3)

    return {
        "water_score": float(round(max(15.0, min(96.0, water_score)))),
        "growing_water_score": growing_water_score,
        "water_conflict": water_conflict,
        "season_conflict": season_conflict,
        "coverage_fraction": water_cov,
        "growing_water_coverage_fraction": growing_water_coverage,
        "effective_irrigation_capacity": round(eff_cap, 3),
        "irrigation_reliability": rel_factor,
        "reason_mr": w_mr,
        "reason_en": w_en,
    }

