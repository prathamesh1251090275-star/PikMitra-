"""Market price quality analysis, historical 90d trends, profitability scenarios & economic potential."""

import math
import os
from datetime import date, timedelta
from typing import Any, Dict, List, Optional, Tuple

from ..config import (
    COVERAGE_RELIABILITY_FACTORS,
    MANDI_API_CONFIG,
    NON_MSP_REFERENCE_PRICES,
)
from .mandi_api import (
    canonicalize_market_name,
    classify_record_origin,
    clean_market_display_name,
    compute_record_freshness,
    parse_market_date,
)


def _deduplicate_price_rows(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Deduplicate observations by (canonical_market_name, observation_date, variety).

    Priority: live_api > cached_api > cached_db, then newest retrieved_at, then arrival_quantity present.
    """
    priority = {"live_api": 3, "cached_api": 2, "cached_db": 1, "historical_import": 1}
    best: Dict[Tuple[str, str, str], Dict[str, Any]] = {}

    for raw in rows:
        modal = raw.get("modal_price")
        if modal is None:
            continue
        try:
            modal_f = float(modal)
            if not math.isfinite(modal_f) or modal_f <= 0:
                continue
        except (TypeError, ValueError):
            continue

        market_disp = clean_market_display_name(raw.get("market_name") or raw.get("market") or "")
        canon_m = canonicalize_market_name(market_disp)
        if not canon_m:
            continue

        obs_d = parse_market_date(raw.get("observation_date") or raw.get("latest_date"))
        obs_key = obs_d.strftime("%Y-%m-%d") if obs_d else "undated"
        variety = clean_market_display_name(raw.get("variety") or "FAQ") or "FAQ"
        dedup_key = (canon_m, obs_key, variety.lower())

        prov = str(raw.get("provenance_type") or "cached_db")
        has_qty = 1 if (raw.get("arrival_quantity") is not None and float(raw.get("arrival_quantity") or 0) > 0) else 0
        ret_at = str(raw.get("retrieved_at") or "")
        rank_tuple = (priority.get(prov, 0), has_qty, ret_at)

        prev = best.get(dedup_key)
        if prev is None or rank_tuple > prev["_rank"]:
            copied = dict(raw)
            copied["market_name"] = market_disp
            copied["canonical_market_name"] = canon_m
            copied["_parsed_date"] = obs_d
            copied["_obs_iso"] = obs_d.strftime("%Y-%m-%d") if obs_d else None
            copied["_rank"] = rank_tuple
            best[dedup_key] = copied

    out = list(best.values())
    for item in out:
        item.pop("_rank", None)
    return out


def _aggregate_modal_prices(rows: List[Dict[str, Any]]) -> Tuple[Optional[float], str, Optional[float]]:
    """Compute arrival-volume-weighted modal average ONLY when reliable arrival quantities exist.

    Otherwise returns unweighted arithmetic modal mean and clearly reports aggregation method.
    """
    valid: List[Tuple[float, Optional[float]]] = []
    for r in rows:
        try:
            m = float(r["modal_price"])
            if not math.isfinite(m) or m <= 0:
                continue
        except (KeyError, TypeError, ValueError):
            continue

        qty_raw = r.get("arrival_quantity")
        qty: Optional[float] = None
        if qty_raw is not None:
            try:
                qf = float(qty_raw)
                if math.isfinite(qf) and qf > 0:
                    qty = qf
            except (TypeError, ValueError):
                qty = None
        valid.append((m, qty))

    if not valid:
        return None, "unavailable", None

    quantities = [q for _, q in valid if q is not None]
    if len(quantities) == len(valid):
        total_qty = sum(quantities)
        weighted = sum(m * q for m, q in valid if q is not None) / total_qty
        return round(weighted, 2), "arrival_weighted", round(total_qty, 2)

    unweighted = sum(m for m, _ in valid) / len(valid)
    partial_qty = round(sum(quantities), 2) if quantities else None
    return round(unweighted, 2), "unweighted_modal_average", partial_qty


def compute_historical_price_trend(
    historical_rows: List[Dict[str, Any]],
    anchor_date: Optional[date] = None,
    window_days: Optional[int] = None,
    min_dates_per_period: Optional[int] = None,
) -> Dict[str, Any]:
    """Compute historical price trend comparing latest 90 days vs preceding 90 days.

    Requires actual dated historical observations in BOTH periods.
    Never uses min_price vs modal_price spread and never assumes 0.0 when history is insufficient.
    """
    w_days = int(window_days or MANDI_API_CONFIG["trend_window_days"])
    min_dates = int(min_dates_per_period or MANDI_API_CONFIG["trend_min_dates_per_period"])

    deduped = [r for r in _deduplicate_price_rows(historical_rows) if r.get("_parsed_date") is not None]
    if not deduped:
        return {
            "priceTrendPct": None,
            "trendStatus": "insufficient_history",
            "trendDirection": "unavailable",
            "recentWindowAvg": None,
            "precedingWindowAvg": None,
            "recentWindowDates": 0,
            "precedingWindowDates": 0,
            "windowDays": w_days,
        }

    end_date = anchor_date or max(r["_parsed_date"] for r in deduped)
    recent_start = end_date - timedelta(days=w_days - 1)
    prev_end = recent_start - timedelta(days=1)
    prev_start = prev_end - timedelta(days=w_days - 1)

    recent_rows = [r for r in deduped if recent_start <= r["_parsed_date"] <= end_date]
    prev_rows = [r for r in deduped if prev_start <= r["_parsed_date"] <= prev_end]

    recent_dates = {r["_parsed_date"] for r in recent_rows}
    prev_dates = {r["_parsed_date"] for r in prev_rows}

    if len(recent_dates) < min_dates or len(prev_dates) < min_dates:
        return {
            "priceTrendPct": None,
            "trendStatus": "insufficient_history",
            "trendDirection": "unavailable",
            "recentWindowAvg": None,
            "precedingWindowAvg": None,
            "recentWindowDates": len(recent_dates),
            "precedingWindowDates": len(prev_dates),
            "windowDays": w_days,
        }

    recent_avg, recent_method, _ = _aggregate_modal_prices(recent_rows)
    prev_avg, prev_method, _ = _aggregate_modal_prices(prev_rows)

    if recent_avg is None or prev_avg is None or prev_avg <= 0:
        return {
            "priceTrendPct": None,
            "trendStatus": "insufficient_history",
            "trendDirection": "unavailable",
            "recentWindowAvg": recent_avg,
            "precedingWindowAvg": prev_avg,
            "recentWindowDates": len(recent_dates),
            "precedingWindowDates": len(prev_dates),
            "windowDays": w_days,
        }

    trend_pct = round(((recent_avg - prev_avg) / prev_avg) * 100.0, 2)
    if trend_pct > 2.0:
        direction = "up"
    elif trend_pct < -2.0:
        direction = "down"
    else:
        direction = "stable"

    return {
        "priceTrendPct": trend_pct,
        "trendStatus": "computed",
        "trendDirection": direction,
        "recentWindowAvg": recent_avg,
        "precedingWindowAvg": prev_avg,
        "recentWindowDates": len(recent_dates),
        "precedingWindowDates": len(prev_dates),
        "recentAggregationMethod": recent_method,
        "precedingAggregationMethod": prev_method,
        "windowDays": w_days,
    }


def _build_cost_breakdown(crop: Dict[str, Any], acres: float) -> Dict[str, Any]:
    """Return structured cost breakdown using ONLY recorded crop cost fields (never fabricating line-items)."""
    sow_min = crop.get("sowing_cost_min")
    sow_max = crop.get("sowing_cost_max")
    maint_min = crop.get("maint_cost_min")
    maint_max = crop.get("maint_cost_max")
    tot_min = float(crop["total_cost_min"])
    tot_max = float(crop["total_cost_max"])

    has_sow = sow_min is not None and sow_max is not None
    has_maint = maint_min is not None and maint_max is not None

    return {
        "perAcre": {
            "sowing": {
                "min": round(float(sow_min)) if has_sow else None,
                "max": round(float(sow_max)) if has_sow else None,
                "available": has_sow,
            },
            "maintenance": {
                "min": round(float(maint_min)) if has_maint else None,
                "max": round(float(maint_max)) if has_maint else None,
                "available": has_maint,
            },
            "total": {
                "min": round(tot_min),
                "max": round(tot_max),
                "available": True,
            },
            "itemizedSubComponents": {
                "seed": None,
                "fertilizer": None,
                "pesticide": None,
                "labour": None,
                "irrigation": None,
                "transportMarketing": None,
            },
            "itemizedAvailable": False,
            "itemizedNote": (
                "Database stores aggregated sowing and maintenance cost ranges per acre; "
                "individual seed, fertilizer, pesticide, labour, irrigation, and transport line-items "
                "are not recorded and are not fabricated."
            ),
        },
        "scaledForArea": {
            "acres": round(acres, 3),
            "sowing": {
                "min": round(float(sow_min) * acres) if has_sow else None,
                "max": round(float(sow_max) * acres) if has_sow else None,
                "available": has_sow,
            },
            "maintenance": {
                "min": round(float(maint_min) * acres) if has_maint else None,
                "max": round(float(maint_max) * acres) if has_maint else None,
                "available": has_maint,
            },
            "total": {
                "min": round(tot_min * acres),
                "max": round(tot_max * acres),
                "available": True,
            },
        },
        "isEstimatedBaseline": True,
    }


def _build_profitability_scenarios(
    yield_min: float,
    yield_max: float,
    cost_min: float,
    cost_max: float,
    acres: float,
    active_price: Optional[float],
    low_price: Optional[float],
    high_price: Optional[float],
    price_basis: str,
) -> Dict[str, Any]:
    """Build Conservative, Average, and Optimistic profitability scenarios."""
    if active_price is None or active_price <= 0:
        return {
            "available": False,
            "priceBasis": "unavailable",
            "measuredVsEstimated": {
                "price": "unavailable",
                "yield": "estimated_crop_baseline",
                "cost": "estimated_crop_baseline",
            },
            "conservative": None,
            "average": None,
            "optimistic": None,
        }

    mid_yield = (yield_min + yield_max) / 2.0
    mid_cost = (cost_min + cost_max) / 2.0
    p_cons = low_price if (low_price is not None and low_price > 0) else active_price
    p_avg = active_price
    p_opt = high_price if (high_price is not None and high_price > 0) else active_price

    def _calc(label: str, y_pa: float, p_qtl: float, c_pa: float) -> Dict[str, Any]:
        rev_pa = round(y_pa * p_qtl)
        profit_pa = round(rev_pa - c_pa)
        roi = round((profit_pa / max(1000.0, c_pa)) * 100.0, 1)
        return {
            "label": label,
            "pricePerQuintal": round(p_qtl, 2),
            "yieldPerAcre": round(y_pa, 2),
            "areaYield": round(y_pa * acres, 2),
            "grossRevenuePerAcre": rev_pa,
            "areaGrossRevenue": round(rev_pa * acres),
            "costPerAcre": round(c_pa),
            "areaCost": round(c_pa * acres),
            "netProfitPerAcre": profit_pa,
            "areaNetProfit": round(profit_pa * acres),
            "roiPercent": roi,
        }

    if "division_apmc" in price_basis:
        price_measure = "division_apmc_hub"
    elif "apmc" in price_basis or "historical" in price_basis:
        price_measure = "measured_apmc"
    elif "frp" in price_basis:
        price_measure = "govt_frp"
    elif "state_benchmark" in price_basis:
        price_measure = "state_apmc_benchmark"
    else:
        price_measure = "govt_msp"

    return {
        "available": True,
        "priceBasis": price_basis,
        "measuredVsEstimated": {
            "price": price_measure,
            "yield": "estimated_crop_baseline",
            "cost": "estimated_crop_baseline",
        },
        "conservative": _calc("conservative", yield_min, p_cons, cost_max),
        "average": _calc("average", mid_yield, p_avg, mid_cost),
        "optimistic": _calc("optimistic", yield_max, p_opt, cost_min),
    }


def score_market(
    crop: Dict[str, Any],
    district: str,
    price_rows: List[Dict[str, Any]],
    normalized_acres: float = 1.0,
    historical_rows: Optional[List[Dict[str, Any]]] = None,
    reference_date: Optional[date] = None,
    regional_fallback_meta: Optional[Dict[str, Any]] = None,
    allow_non_msp_reference: bool = True,
) -> Dict[str, Any]:
    """Evaluate economic potential, market price quality, historical trend & scaled profitability."""
    yield_min = float(crop["yield_per_acre_min"])
    yield_max = float(crop["yield_per_acre_max"])
    cost_min = float(crop["total_cost_min"])
    cost_max = float(crop["total_cost_max"])
    msp_price = float(crop["msp_price"]) if crop.get("msp_price") is not None else None
    fallback_est_price = float(crop["mandi_price_avg"]) if crop.get("mandi_price_avg") is not None else None
    acres = max(0.025, float(normalized_acres or 1.0))

    cost_breakdown = _build_cost_breakdown(crop, acres)

    # Combine current price_rows + historical_rows for accurate latest observation & history
    combined_rows = list(price_rows or [])
    if historical_rows:
        combined_rows.extend(historical_rows)
    deduped_all = _deduplicate_price_rows(combined_rows)

    dated_rows = [r for r in deduped_all if r.get("_parsed_date") is not None]
    max_obs_date: Optional[date] = max((r["_parsed_date"] for r in dated_rows), default=None)

    if max_obs_date is not None:
        latest_rows = [r for r in dated_rows if r["_parsed_date"] == max_obs_date]
    else:
        latest_rows = deduped_all

    avg_modal: Optional[float] = None
    min_modal: Optional[float] = None
    max_modal: Optional[float] = None
    latest_date_display: Optional[str] = None
    latest_obs_iso: Optional[str] = None
    latest_retrieved_at: Optional[str] = None
    aggregation_method = "unavailable"
    arrival_qty_total: Optional[float] = None
    markets: List[Dict[str, Any]] = []
    data_sources_used: List[str] = []
    provenance_type = "unavailable"
    origin_type = "unavailable"
    is_seeded = False

    if latest_rows:
        avg_modal, aggregation_method, arrival_qty_total = _aggregate_modal_prices(latest_rows)
        if avg_modal is not None:
            mins = [float(r["min_price"]) for r in latest_rows if r.get("min_price") is not None]
            maxs = [float(r["max_price"]) for r in latest_rows if r.get("max_price") is not None]
            modals = [float(r["modal_price"]) for r in latest_rows]
            min_modal = round(min(mins) if mins else min(modals), 2)
            max_modal = round(max(maxs) if maxs else max(modals), 2)

            if max_obs_date is not None:
                latest_obs_iso = max_obs_date.strftime("%Y-%m-%d")
                latest_date_display = max_obs_date.strftime("%d/%m/%Y")
            else:
                latest_date_display = latest_rows[0].get("latest_date")

            ret_vals = sorted(
                [str(r.get("retrieved_at")) for r in latest_rows if r.get("retrieved_at")],
                reverse=True,
            )
            latest_retrieved_at = ret_vals[0] if ret_vals else None

            origins = [classify_record_origin(r.get("data_source"), r.get("provenance_type")) for r in latest_rows]
            prov_set = {o["provenanceType"] for o in origins}
            origin_set = {o["originType"] for o in origins}
            if "live_api" in prov_set:
                provenance_type = "live_api"
                origin_type = "live_api"
            elif "cached_api" in prov_set:
                provenance_type = "cached_api"
                origin_type = "cached_api"
            else:
                provenance_type = "cached_db"
                if "seeded" in origin_set and len(origin_set) == 1:
                    origin_type = "seeded"
                    is_seeded = True
                elif "historical_import" in origin_set:
                    origin_type = "historical_import"
                else:
                    origin_type = "cached_db"
                    is_seeded = "seeded" in origin_set

            data_sources_used = sorted({str(r.get("data_source") or "Agmarknet APMC") for r in latest_rows})
            markets = []
            for r in sorted(latest_rows, key=lambda x: float(x["modal_price"]), reverse=True):
                r_origin = classify_record_origin(r.get("data_source"), r.get("provenance_type"))
                r_fresh = compute_record_freshness(r.get("_obs_iso") or r.get("observation_date") or r.get("latest_date"), reference_date=reference_date)
                markets.append(
                    {
                        "market": r["market_name"],
                        "modal": round(float(r["modal_price"]), 2),
                        "minPrice": round(float(r["min_price"]), 2) if r.get("min_price") is not None else None,
                        "maxPrice": round(float(r["max_price"]), 2) if r.get("max_price") is not None else None,
                        "arrivalQuantity": round(float(r["arrival_quantity"]), 2) if r.get("arrival_quantity") is not None else None,
                        "variety": r.get("variety") or "FAQ",
                        "observationDate": r.get("_obs_iso") or r.get("latest_date"),
                        "dataSource": r.get("data_source") or "Agmarknet APMC",
                        "provenanceType": r_origin["provenanceType"],
                        "originType": r_origin["originType"],
                        "isSeeded": r_origin["isSeeded"],
                        "freshnessStatus": r_fresh["freshnessStatus"],
                        "priceAgeDays": r_fresh["priceAgeDays"],
                    }
                )

    # Freshness classification (strictly from observation_date; never label stale/seeded DB records as fresh/live!)
    fresh_info = (
        compute_record_freshness(max_obs_date, reference_date=reference_date)
        if (max_obs_date is not None and avg_modal is not None)
        else {"priceAgeDays": None, "freshnessStatus": "unavailable", "isStale": False}
    )
    age_days: Optional[int] = fresh_info["priceAgeDays"]
    freshness_status = fresh_info["freshnessStatus"]
    is_stale = fresh_info["isStale"]

    # Historical 90d vs preceding 90d trend (only from dated observations)
    trend_info = compute_historical_price_trend(deduped_all, anchor_date=max_obs_date)
    price_trend_pct = trend_info["priceTrendPct"]

    # Determine authoritative price source:
    # 1. Direct district APMC modal price
    # 2. Same-division APMC hub fallback (explicitly labeled as regional hub, never local yard)
    # 3. Government CACP MSP floor price (16 statutory MSP crops)
    # 4. Statutory Sugarcane FRP / MSAMB-NHB State Horticulture & Commodity Benchmark (39 non-MSP crops)
    is_regional_fallback = bool(regional_fallback_meta and avg_modal is not None)
    active_price: Optional[float] = None
    market_status = "unavailable"
    active_price_source = "unavailable"
    price_source_label_mr = "बाजारभाव माहिती उपलब्ध नाही"
    price_source_label_en = "Market price data unavailable"
    ref_price_type: Optional[str] = None
    ref_price_val: Optional[float] = None
    ref_data_source: Optional[str] = None

    if avg_modal is not None and is_regional_fallback:
        src_dist = str(regional_fallback_meta.get("source_district") or "").strip() or district
        src_div = str(regional_fallback_meta.get("division") or "").strip() or "Regional"
        active_price = avg_modal
        market_status = "division_apmc_fallback"
        active_price_source = "division_apmc"
        age_txt_mr = f"{age_days} दिवस जुना, " if age_days is not None else ""
        age_txt_en = f"{age_days}d old, " if age_days is not None else ""
        obs_disp = latest_obs_iso or latest_date_display or ""
        price_source_label_mr = (
            f"{src_dist} APMC ({src_div} विभाग केंद्र • {age_txt_mr}{obs_disp} • {district} थेट यार्ड नाही)"
        )
        price_source_label_en = (
            f"{src_dist} APMC ({src_div} Division Hub • {age_txt_en}{obs_disp} • not {district} direct yard)"
        )
    elif avg_modal is not None:
        active_price = avg_modal
        market_status = "live_apmc"
        active_price_source = "apmc"
        if provenance_type == "live_api" and not is_stale:
            price_source_label_mr = f"{district} APMC थेट API भाव (₹{int(round(avg_modal))}/क्विं.)"
            price_source_label_en = f"Live API {district} APMC modal rate (₹{int(round(avg_modal))}/qtl)"
        elif is_seeded:
            age_txt_mr = f"{age_days} दिवस जुना, " if age_days is not None else ""
            age_txt_en = f"{age_days}d old, " if age_days is not None else ""
            price_source_label_mr = f"{district} APMC पूर्व-जतन ऐतिहासिक नमुना ({age_txt_mr}{latest_obs_iso or latest_date_display} • थेट API नाही)"
            price_source_label_en = f"Seeded {district} APMC snapshot ({age_txt_en}{latest_obs_iso or latest_date_display} • not live API)"
        elif is_stale:
            price_source_label_mr = f"{district} APMC जतन केलेला भाव (जुना: {age_days} दिवस, {latest_obs_iso})"
            price_source_label_en = f"Cached {district} APMC rate (stale: {age_days}d old, {latest_obs_iso})"
        else:
            price_source_label_mr = f"{district} APMC जतन केलेला भाव ({latest_obs_iso or latest_date_display}: ₹{int(round(avg_modal))}/क्विं.)"
            price_source_label_en = f"Cached {district} APMC modal rate ({latest_obs_iso or latest_date_display}: ₹{int(round(avg_modal))}/qtl)"
    elif msp_price is not None:
        active_price = msp_price
        market_status = "msp_reference"
        active_price_source = "msp"
        provenance_type = "msp_reference"
        origin_type = "msp_reference"
        freshness_status = "reference"
        price_source_label_mr = f"शासकीय हमीभाव MSP (₹{int(round(msp_price))}/क्विं.)"
        price_source_label_en = f"Government MSP floor price (₹{int(round(msp_price))}/qtl)"
    else:
        non_msp_ref = (
            NON_MSP_REFERENCE_PRICES.get(str(crop.get("crop_id") or ""))
            if allow_non_msp_reference
            else None
        )
        if non_msp_ref is not None and float(non_msp_ref.get("price") or 0) > 0:
            active_price = float(non_msp_ref["price"])
            ref_price_val = active_price
            ref_price_type = str(non_msp_ref["type"])
            ref_data_source = str(non_msp_ref.get("source_en") or "MSAMB State Reference Benchmark")
            if ref_price_type == "frp_reference":
                market_status = "frp_reference"
                active_price_source = "frp"
                provenance_type = "frp_reference"
                origin_type = "frp_reference"
                freshness_status = "reference"
                price_source_label_mr = f"शासकीय रास्त व किफायतशीर दर FRP (₹{int(round(active_price)):,})"
                price_source_label_en = f"Statutory Govt FRP floor price (₹{int(round(active_price)):,})"
            else:
                market_status = "state_benchmark_reference"
                active_price_source = "state_benchmark"
                provenance_type = "state_benchmark_reference"
                origin_type = "state_benchmark_reference"
                freshness_status = "reference"
                src_mr = str(non_msp_ref.get("source_mr") or "MSAMB महाराष्ट्र राज्य संदर्भ दर")
                src_en = str(non_msp_ref.get("source_en") or "MSAMB State Reference Benchmark")
                price_source_label_mr = f"{src_mr} (₹{int(round(active_price)):,}/क्विं.)"
                price_source_label_en = f"{src_en} (₹{int(round(active_price)):,}/qtl)"

    # Economics calculation (scaled by normalized_acres)
    econ_price = active_price if active_price is not None else (fallback_est_price or 0.0)
    rev_min_pa = round(yield_min * econ_price)
    rev_max_pa = round(yield_max * econ_price)
    profit_min_pa = round(rev_min_pa - cost_max)
    profit_max_pa = round(rev_max_pa - cost_min)

    economics = {
        "yieldMinPerAcre": yield_min,
        "yieldMaxPerAcre": yield_max,
        "areaYieldMin": round(yield_min * acres, 1),
        "areaYieldMax": round(yield_max * acres, 1),
        "areaCostMin": round(cost_min * acres),
        "areaCostMax": round(cost_max * acres),
        "areaRevenueMin": round(rev_min_pa * acres),
        "areaRevenueMax": round(rev_max_pa * acres),
        "areaProfitMin": round(profit_min_pa * acres),
        "areaProfitMax": round(profit_max_pa * acres),
        "economicsPriceUsed": round(econ_price),
        "isIndicativeEstimate": active_price is None,
    }

    # Historical price spread for 3 scenarios
    hist_modals = [float(r["modal_price"]) for r in dated_rows if r.get("modal_price") is not None]
    hist_mins = [float(r["min_price"]) for r in dated_rows if r.get("min_price") is not None]
    hist_maxs = [float(r["max_price"]) for r in dated_rows if r.get("max_price") is not None]

    if avg_modal is not None:
        low_scen_price = min(hist_mins) if hist_mins else (min_modal or avg_modal)
        high_scen_price = max(hist_maxs) if hist_maxs else (max_modal or avg_modal)
        if is_regional_fallback:
            price_basis = "division_apmc_hub_range"
        elif len({r.get("_obs_iso") for r in dated_rows}) > 1:
            price_basis = "measured_historical_min_avg_max"
        else:
            price_basis = "apmc_current_range"
    elif msp_price is not None:
        low_scen_price = msp_price
        high_scen_price = msp_price
        price_basis = "govt_msp_reference"
    elif ref_price_val is not None:
        low_scen_price = ref_price_val
        high_scen_price = ref_price_val
        price_basis = "govt_frp_reference" if ref_price_type == "frp_reference" else "state_benchmark_reference"
    else:
        low_scen_price = None
        high_scen_price = None
        price_basis = "unavailable"

    scenarios = _build_profitability_scenarios(
        yield_min=yield_min,
        yield_max=yield_max,
        cost_min=cost_min,
        cost_max=cost_max,
        acres=acres,
        active_price=active_price,
        low_price=low_scen_price,
        high_price=high_scen_price,
        price_basis=price_basis,
    )

    if active_price is None:
        if fallback_est_price is not None and fallback_est_price > 0:
            mid_yield = (yield_min + yield_max) / 2.0
            mid_cost = (cost_min + cost_max) / 2.0
            expected_revenue = mid_yield * fallback_est_price
            expected_profit = expected_revenue - mid_cost
            roi_ratio = expected_profit / max(1000.0, mid_cost)

            if roi_ratio <= 0:
                roi_score = max(25.0, 42.0 + roi_ratio * 20.0)
            else:
                roi_score = 45.0 + 50.0 * (1.0 - math.exp(-0.85 * roi_ratio))

            # Modest discount vs verified district APMC / MSP so verified prices retain priority
            final_score = round(max(25.0, min(95.0, roi_score - 5.0)))
            roi_percent = round(roi_ratio * 100.0, 1)

            if final_score >= 78:
                econ_tier = "high"
            elif final_score >= 60:
                econ_tier = "moderate"
            else:
                econ_tier = "low"

            baseline_scenarios = _build_profitability_scenarios(
                yield_min=yield_min,
                yield_max=yield_max,
                cost_min=cost_min,
                cost_max=cost_max,
                acres=acres,
                active_price=fallback_est_price,
                low_price=fallback_est_price,
                high_price=fallback_est_price,
                price_basis="estimated_baseline",
            )
            baseline_scenarios["isIndicativeBaseline"] = True
            baseline_scenarios["measuredVsEstimated"]["price"] = "estimated_crop_baseline"

            est_label_mr = f"अंदाजित सरासरी बाजारभाव (₹{int(round(fallback_est_price)):,}/क्विं. • स्थानिक APMC/हमीभाव नाही)"
            est_label_en = f"Baseline market estimate (₹{int(round(fallback_est_price)):,}/qtl • no district APMC/MSP)"

            return {
                "score": float(final_score),
                "factor_score": None,
                "coverage_fraction": 0.0,
                "market_status": "unavailable",
                "economics": economics,
                "cost_breakdown": cost_breakdown,
                "scenarios": baseline_scenarios,
                "economic_potential": {
                    "score": float(final_score),
                    "tier": econ_tier,
                    "status": "indicative_baseline",
                    "activePriceSource": "baseline_estimate",
                    "isIndicativeEstimate": True,
                    "freshnessStatus": "baseline",
                    "isStale": False,
                    "provenanceType": "catalog_baseline",
                    "originType": "catalog_baseline",
                    "isSeeded": False,
                    "reliability": "low",
                    "expectedProfitPerAcre": round(expected_profit),
                    "roiPercent": roi_percent,
                    "priceTrendPct": None,
                    "trendStatus": "insufficient_history",
                    "scenarios": baseline_scenarios,
                },
                "market_info": {
                    "status": "unavailable",
                    "activePriceSource": "unavailable",
                    "avgModal": None,
                    "minModal": None,
                    "maxModal": None,
                    "mspPrice": None,
                    "baselinePrice": round(fallback_est_price, 2),
                    "priceVsMspPct": None,
                    "latestDate": None,
                    "observationDate": None,
                    "retrievedAt": None,
                    "priceAgeDays": None,
                    "freshnessStatus": "unavailable",
                    "isStale": False,
                    "provenanceType": "unavailable",
                    "dataSource": None,
                    "priceUnit": "INR/Quintal",
                    "aggregationMethod": "unavailable",
                    "arrivalQuantityTotal": None,
                    "priceTrendPct": None,
                    "trendStatus": "insufficient_history",
                    "trendDirection": "unavailable",
                    "trendDetails": trend_info,
                    "markets": [],
                    "expectedRevenuePerAcre": round(expected_revenue),
                    "expectedCostPerAcre": round(mid_cost),
                    "expectedProfitPerAcre": round(expected_profit),
                    "roiPercent": roi_percent,
                    "sourceLabel_en": est_label_en,
                    "sourceLabel_mr": est_label_mr,
                    "costBreakdown": cost_breakdown,
                    "scenarios": baseline_scenarios,
                },
                "reason_mr": f"{est_label_mr} • अंदाजे नफा ₹{int(round(expected_profit)):,}/एकर",
                "reason_en": f"{est_label_en} • Est. profit ₹{int(round(expected_profit)):,}/acre ({roi_percent}% ROI)",
            }

        return {
            "score": None,
            "factor_score": None,
            "coverage_fraction": 0.0,
            "market_status": "unavailable",
            "economics": economics,
            "cost_breakdown": cost_breakdown,
            "scenarios": scenarios,
            "economic_potential": {
                "score": None,
                "tier": "unavailable",
                "status": "unavailable",
                "activePriceSource": "unavailable",
                "isIndicativeEstimate": False,
                "freshnessStatus": "unavailable",
                "isStale": False,
                "provenanceType": "unavailable",
                "reliability": "low",
                "expectedProfitPerAcre": None,
                "roiPercent": None,
                "priceTrendPct": None,
                "trendStatus": "insufficient_history",
                "scenarios": scenarios,
            },
            "market_info": {
                "status": "unavailable",
                "activePriceSource": "unavailable",
                "avgModal": None,
                "minModal": None,
                "maxModal": None,
                "mspPrice": None,
                "priceVsMspPct": None,
                "latestDate": None,
                "observationDate": None,
                "retrievedAt": None,
                "priceAgeDays": None,
                "freshnessStatus": "unavailable",
                "isStale": False,
                "provenanceType": "unavailable",
                "dataSource": None,
                "priceUnit": "INR/Quintal",
                "aggregationMethod": "unavailable",
                "arrivalQuantityTotal": None,
                "priceTrendPct": None,
                "trendStatus": "insufficient_history",
                "trendDirection": "unavailable",
                "trendDetails": trend_info,
                "markets": [],
                "expectedProfitPerAcre": None,
                "roiPercent": None,
                "sourceLabel_en": price_source_label_en,
                "sourceLabel_mr": price_source_label_mr,
                "costBreakdown": cost_breakdown,
                "scenarios": scenarios,
            },
            "reason_mr": "या जिल्ह्यासाठी अधिकृत मंडी भाव किंवा हमीभाव उपलब्ध नाही",
            "reason_en": f"No live APMC or MSP price data available for {district}",
        }

    # Economic profitability scoring (strictly decoupled from agronomic score)
    mid_yield = (yield_min + yield_max) / 2.0
    mid_cost = (cost_min + cost_max) / 2.0
    expected_revenue = mid_yield * active_price
    expected_profit = expected_revenue - mid_cost
    roi_ratio = expected_profit / max(1000.0, mid_cost)

    if roi_ratio <= 0:
        roi_score = max(25.0, 42.0 + roi_ratio * 20.0)
    else:
        roi_score = 45.0 + 50.0 * (1.0 - math.exp(-0.85 * roi_ratio))

    msp_bonus = 0.0
    price_vs_msp_pct: Optional[float] = None
    if market_status == "live_apmc":
        roi_score += 4.0 if not is_stale else 1.0
        if msp_price and msp_price > 0:
            price_vs_msp_pct = round(((active_price - msp_price) / msp_price) * 100.0, 1)
            if active_price >= msp_price:
                msp_bonus = min(6.0, ((active_price - msp_price) / msp_price) * 35.0)
            else:
                msp_bonus = -min(10.0, ((msp_price - active_price) / msp_price) * 28.0)
    elif market_status == "division_apmc_fallback":
        roi_score += 2.0 if not is_stale else 0.0
        if msp_price and msp_price > 0:
            price_vs_msp_pct = round(((active_price - msp_price) / msp_price) * 100.0, 1)
            if active_price >= msp_price:
                msp_bonus = min(5.0, ((active_price - msp_price) / msp_price) * 30.0)
            else:
                msp_bonus = -min(9.0, ((msp_price - active_price) / msp_price) * 25.0)
    else:
        roi_score -= 4.0

    # Apply trend adjustment ONLY when true historical 90d vs 90d trend exists
    trend_adj = 0.0
    if price_trend_pct is not None:
        trend_adj = max(-5.0, min(6.0, price_trend_pct * 0.4))

    final_score = round(max(25.0, min(98.0, roi_score + msp_bonus + trend_adj)))
    roi_percent = round(roi_ratio * 100.0, 1)

    if final_score >= 78:
        econ_tier = "high"
    elif final_score >= 60:
        econ_tier = "moderate"
    else:
        econ_tier = "low"

    mkt_cov_table = COVERAGE_RELIABILITY_FACTORS["market"]
    if market_status == "live_apmc":
        if is_stale:
            cov_fraction = mkt_cov_table["live_apmc_stale"]
            econ_reliability = "low"
        elif freshness_status == "aging" or provenance_type == "cached_db":
            cov_fraction = mkt_cov_table["live_apmc_aging"]
            econ_reliability = "medium"
        elif provenance_type in ("live_api", "cached_api"):
            cov_fraction = mkt_cov_table["live_apmc_fresh"]
            econ_reliability = "high"
        else:
            cov_fraction = mkt_cov_table["live_apmc_aging"]
            econ_reliability = "medium"
    elif market_status == "division_apmc_fallback":
        if is_stale:
            cov_fraction = min(mkt_cov_table["division_apmc_fallback"], mkt_cov_table["live_apmc_stale"])
            econ_reliability = "low"
        else:
            cov_fraction = mkt_cov_table["division_apmc_fallback"]
            econ_reliability = "medium"
    elif market_status == "frp_reference":
        econ_reliability = "medium"
        cov_fraction = mkt_cov_table["frp_reference"]
    elif market_status == "state_benchmark_reference":
        econ_reliability = "medium"
        cov_fraction = mkt_cov_table["state_benchmark_reference"]
    else:
        econ_reliability = "medium"
        cov_fraction = mkt_cov_table["msp_reference"]

    if final_score >= 82:
        reason_mr = f"{price_source_label_mr} • अंदाजे नफा ₹{int(round(expected_profit)):,}/एकर (उत्तम परतावा)"
        reason_en = f"{price_source_label_en} • Est. profit ₹{int(round(expected_profit)):,}/acre ({roi_percent}% ROI)"
    elif final_score >= 65:
        reason_mr = f"{price_source_label_mr} • अंदाजे नफा ₹{int(round(expected_profit)):,}/एकर"
        reason_en = f"{price_source_label_en} • Est. profit ₹{int(round(expected_profit)):,}/acre ({roi_percent}% ROI)"
    else:
        reason_mr = f"{price_source_label_mr} • खर्च-उत्पन्न तफावत मध्यम ({roi_percent}% परतावा)"
        reason_en = f"{price_source_label_en} • Tighter margin ({roi_percent}% ROI)"

    market_info = {
        "status": market_status,
        "activePriceSource": active_price_source,
        "avgModal": avg_modal,
        "minModal": min_modal,
        "maxModal": max_modal,
        "mspPrice": msp_price,
        "priceVsMspPct": price_vs_msp_pct,
        "latestDate": latest_date_display,
        "observationDate": latest_obs_iso,
        "retrievedAt": latest_retrieved_at,
        "priceAgeDays": age_days,
        "freshnessStatus": freshness_status,
        "isStale": is_stale,
        "provenanceType": provenance_type,
        "originType": origin_type,
        "isSeeded": is_seeded,
        "isRegionalFallback": is_regional_fallback,
        "fallbackSourceDistrict": regional_fallback_meta.get("source_district") if is_regional_fallback else None,
        "fallbackDivision": regional_fallback_meta.get("division") if is_regional_fallback else None,
        "referencePriceType": ref_price_type,
        "referencePrice": round(ref_price_val, 2) if ref_price_val is not None else None,
        "dataSource": ", ".join(data_sources_used) if data_sources_used else ("Government MSP Schedule" if active_price_source == "msp" else ref_data_source),
        "priceUnit": "INR/Quintal",
        "aggregationMethod": aggregation_method,
        "arrivalQuantityTotal": arrival_qty_total,
        "priceTrendPct": price_trend_pct,
        "trendStatus": trend_info["trendStatus"],
        "trendDirection": trend_info["trendDirection"],
        "trendDetails": trend_info,
        "markets": markets,
        "expectedRevenuePerAcre": round(expected_revenue),
        "expectedCostPerAcre": round(mid_cost),
        "expectedProfitPerAcre": round(expected_profit),
        "roiPercent": roi_percent,
        "sourceLabel_en": price_source_label_en,
        "sourceLabel_mr": price_source_label_mr,
        "costBreakdown": cost_breakdown,
        "scenarios": scenarios,
    }

    economic_potential = {
        "score": float(final_score),
        "tier": econ_tier,
        "status": market_status,
        "activePriceSource": active_price_source,
        "isIndicativeEstimate": False,
        "freshnessStatus": freshness_status,
        "isStale": is_stale,
        "provenanceType": provenance_type,
        "originType": origin_type,
        "isSeeded": is_seeded,
        "reliability": econ_reliability,
        "expectedProfitPerAcre": round(expected_profit),
        "roiPercent": roi_percent,
        "priceTrendPct": price_trend_pct,
        "trendStatus": trend_info["trendStatus"],
        "scenarios": scenarios,
    }

    return {
        "score": float(final_score),
        "factor_score": float(final_score),
        "coverage_fraction": cov_fraction,
        "market_status": market_status,
        "economics": economics,
        "cost_breakdown": cost_breakdown,
        "scenarios": scenarios,
        "economic_potential": economic_potential,
        "market_info": market_info,
        "reason_mr": reason_mr,
        "reason_en": reason_en,
    }
