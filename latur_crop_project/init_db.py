"""Database seeding and reference-data UPSERT utilities separated from schema migrations."""

import json
import os
import re
import sqlite3
from typing import Any, Dict, List

from .config import CROP_AGRONOMY_PROFILES, DB_PATH, DISTRICT_TO_DIVISION, PROJECT_ROOT
from .db import (
    _canonical_market_key,
    _parse_date_to_iso,
    get_connection,
    migrate_database,
)


def _load_js_export(rel_path: str, var_name: str) -> Any:
    full_path = os.path.join(PROJECT_ROOT, rel_path)
    with open(full_path, "r", encoding="utf-8") as f:
        text = f.read()
    m = re.search(rf"export\s+const\s+{re.escape(var_name)}\s*=\s*", text)
    if not m:
        raise ValueError(f"Could not find {var_name} in {rel_path}")
    decoder = json.JSONDecoder()
    obj, _ = decoder.raw_decode(text[m.end():].lstrip())
    return obj


def seed_reference_data(conn: sqlite3.Connection) -> Dict[str, int]:
    """Idempotently UPSERT reference tables while preserving existing IDs, live prices, and farmer reports."""
    # 1. Load geocoded tehsils + locations.js -> UPSERT regions (preserving region_id)
    geo_path = os.path.join(PROJECT_ROOT, "latur_crop_project", "geocoded_tehsils.json")
    geo_map: Dict[tuple, Dict[str, Any]] = {}
    geo_dist_fallback: Dict[str, Dict[str, Any]] = {}
    if os.path.exists(geo_path):
        with open(geo_path, "r", encoding="utf-8") as f:
            for item in json.load(f):
                d_name = item.get("district", "").strip()
                t_name = item.get("tehsil", "").strip()
                geo_map[(d_name, t_name)] = item
                if d_name and d_name not in geo_dist_fallback and item.get("latitude") is not None:
                    geo_dist_fallback[d_name] = item

    tehsils_by_dist = _load_js_export("src/data/locations.js", "TEHSILS_BY_DISTRICT")
    region_rows_upsert = []
    for district, tehsil_list in tehsils_by_dist.items():
        for t in tehsil_list:
            tehsil_id = t["id"]
            geo = geo_map.get((district, tehsil_id)) or geo_map.get((district, district)) or geo_dist_fallback.get(district) or {}
            division = geo.get("division") or DISTRICT_TO_DIVISION.get(district, "Marathwada")
            lat = geo.get("latitude")
            lon = geo.get("longitude")
            region_rows_upsert.append((division, district, tehsil_id, lat, lon))

    conn.executemany(
        """
        INSERT INTO regions (state, division, district, tehsil, latitude, longitude)
        VALUES ('Maharashtra', ?, ?, ?, ?, ?)
        ON CONFLICT(district, tehsil) DO UPDATE SET
            state = excluded.state,
            division = COALESCE(excluded.division, regions.division),
            latitude = COALESCE(excluded.latitude, regions.latitude),
            longitude = COALESCE(excluded.longitude, regions.longitude)
        """,
        region_rows_upsert,
    )

    region_rows = conn.execute("SELECT region_id, district, tehsil FROM regions").fetchall()
    region_id_map = {(r["district"], r["tehsil"]): r["region_id"] for r in region_rows}

    # 2. UPSERT Crops (55 crops) without deleting rows
    crops_data: List[Dict[str, Any]] = _load_js_export("src/data/cropsData.js", "CROPS_DATA")
    crop_rows_upsert = []
    for c in crops_data:
        cid = c["id"]
        prof = CROP_AGRONOMY_PROFILES.get(cid, {})
        ideal_temp = prof.get("ideal_temp", (18.0, 32.0))
        abs_temp = prof.get("abs_temp", (10.0, 40.0))
        ideal_rain = prof.get("ideal_rain", (400, 1000))
        abs_rain = prof.get("abs_rain", (200, 1600))
        ph_opt = prof.get("ph_opt", (6.0, 7.8))
        ph_abs = prof.get("ph_abs", (5.5, 8.4))
        soil_aff = prof.get("soil_affinity", {"black": 85, "red": 80, "rocky": 40, "mixed": 88})

        crop_rows_upsert.append((
            cid, c["name_en"], c["name_mr"], prof.get("category", c.get("category", "cashcrops")),
            c.get("icon"), c.get("image"),
            prof.get("season", "kharif"), prof.get("water_need", "moderate"),
            json.dumps(prof.get("sowing_months", [6, 7])),
            int(prof.get("duration_days", 120)),
            ideal_temp[0], ideal_temp[1], abs_temp[0], abs_temp[1],
            ideal_rain[0], ideal_rain[1], abs_rain[0], abs_rain[1],
            c["yieldPerAcreMin"], c["yieldPerAcreMax"],
            c.get("yieldUnit_en", "Quintals / Acre"), c.get("yieldUnit_mr", "क्विंटल / एकर"),
            c.get("sowingCostMin"), c.get("sowingCostMax"),
            c.get("maintCostMin"), c.get("maintCostMax"),
            c["totalCostMin"], c["totalCostMax"],
            c.get("mspPrice"), c.get("mandiPriceAvg"),
            c.get("sowingPeriod_en"), c.get("sowingPeriod_mr"),
            c.get("harvestPeriod_en"), c.get("harvestPeriod_mr"),
            c.get("peakArrival_en"), c.get("peakArrival_mr"),
            json.dumps(c.get("agronomy", {}), ensure_ascii=False),
            c.get("advice_en"), c.get("advice_mr"), c.get("audioText_mr"),
            ph_opt[0], ph_opt[1], ph_abs[0], ph_abs[1], prof.get("ec_max", 2.0),
            1 if prof.get("is_n_fixer") else 0,
            prof.get("n_demand", "med"), prof.get("p_demand", "med"), prof.get("k_demand", "med"),
            prof.get("min_oc", 0.45),
            prof.get("note_en", ""), prof.get("note_mr", ""),
            json.dumps(soil_aff),
        ))

    conn.executemany(
        """
        INSERT INTO crops (
            crop_id, name_en, name_mr, category, icon, image, season, water_need,
            sowing_months_json, duration_days,
            ideal_temp_min, ideal_temp_max, abs_temp_min, abs_temp_max,
            ideal_rain_min, ideal_rain_max, abs_rain_min, abs_rain_max,
            yield_per_acre_min, yield_per_acre_max, yield_unit_en, yield_unit_mr,
            sowing_cost_min, sowing_cost_max, maint_cost_min, maint_cost_max,
            total_cost_min, total_cost_max, msp_price, mandi_price_avg,
            sowing_period_en, sowing_period_mr, harvest_period_en, harvest_period_mr,
            peak_arrival_en, peak_arrival_mr, agronomy_json, advice_en, advice_mr, audio_text_mr,
            ph_opt_min, ph_opt_max, ph_abs_min, ph_abs_max, ec_max,
            is_n_fixer, n_demand, p_demand, k_demand, min_oc,
            soil_note_en, soil_note_mr, soil_affinity_json
        ) VALUES (
            ?, ?, ?, ?, ?, ?, ?, ?,
            ?, ?,
            ?, ?, ?, ?,
            ?, ?, ?, ?,
            ?, ?, ?, ?,
            ?, ?, ?, ?,
            ?, ?, ?, ?,
            ?, ?, ?, ?,
            ?, ?, ?, ?, ?, ?,
            ?, ?, ?, ?, ?,
            ?, ?, ?, ?, ?,
            ?, ?, ?
        )
        ON CONFLICT(crop_id) DO UPDATE SET
            name_en = excluded.name_en,
            name_mr = excluded.name_mr,
            category = excluded.category,
            icon = excluded.icon,
            image = excluded.image,
            season = excluded.season,
            water_need = excluded.water_need,
            sowing_months_json = excluded.sowing_months_json,
            duration_days = excluded.duration_days,
            ideal_temp_min = excluded.ideal_temp_min,
            ideal_temp_max = excluded.ideal_temp_max,
            abs_temp_min = excluded.abs_temp_min,
            abs_temp_max = excluded.abs_temp_max,
            ideal_rain_min = excluded.ideal_rain_min,
            ideal_rain_max = excluded.ideal_rain_max,
            abs_rain_min = excluded.abs_rain_min,
            abs_rain_max = excluded.abs_rain_max,
            yield_per_acre_min = excluded.yield_per_acre_min,
            yield_per_acre_max = excluded.yield_per_acre_max,
            yield_unit_en = excluded.yield_unit_en,
            yield_unit_mr = excluded.yield_unit_mr,
            sowing_cost_min = excluded.sowing_cost_min,
            sowing_cost_max = excluded.sowing_cost_max,
            maint_cost_min = excluded.maint_cost_min,
            maint_cost_max = excluded.maint_cost_max,
            total_cost_min = excluded.total_cost_min,
            total_cost_max = excluded.total_cost_max,
            msp_price = excluded.msp_price,
            mandi_price_avg = excluded.mandi_price_avg,
            sowing_period_en = excluded.sowing_period_en,
            sowing_period_mr = excluded.sowing_period_mr,
            harvest_period_en = excluded.harvest_period_en,
            harvest_period_mr = excluded.harvest_period_mr,
            peak_arrival_en = excluded.peak_arrival_en,
            peak_arrival_mr = excluded.peak_arrival_mr,
            agronomy_json = excluded.agronomy_json,
            advice_en = excluded.advice_en,
            advice_mr = excluded.advice_mr,
            audio_text_mr = excluded.audio_text_mr,
            ph_opt_min = excluded.ph_opt_min,
            ph_opt_max = excluded.ph_opt_max,
            ph_abs_min = excluded.ph_abs_min,
            ph_abs_max = excluded.ph_abs_max,
            ec_max = excluded.ec_max,
            is_n_fixer = excluded.is_n_fixer,
            n_demand = excluded.n_demand,
            p_demand = excluded.p_demand,
            k_demand = excluded.k_demand,
            min_oc = excluded.min_oc,
            soil_note_en = excluded.soil_note_en,
            soil_note_mr = excluded.soil_note_mr,
            soil_affinity_json = excluded.soil_affinity_json
        """,
        crop_rows_upsert,
    )

    # 3. UPSERT Regional Crop Factors
    regional_scores = _load_js_export("src/data/regionalScores.js", "REGIONAL_SCORES")
    rcf_rows = []
    for district, tehsil_dict in regional_scores.items():
        for tehsil, entries in tehsil_dict.items():
            rid = region_id_map.get((district, tehsil))
            if not rid:
                continue
            for entry in entries:
                f = entry.get("factors") or {}
                rcf_rows.append((
                    rid,
                    entry["cropId"],
                    f.get("rain"),
                    f.get("temp"),
                    f.get("irrigation"),
                    f.get("growing"),
                    f.get("history"),
                    f.get("market"),
                ))

    conn.executemany(
        """
        INSERT INTO regional_crop_factors
        (region_id, crop_id, ext_rain, ext_temp, ext_irrigation, ext_growing, ext_history, ext_market)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(region_id, crop_id) DO UPDATE SET
            ext_rain = excluded.ext_rain,
            ext_temp = excluded.ext_temp,
            ext_irrigation = excluded.ext_irrigation,
            ext_growing = excluded.ext_growing,
            ext_history = excluded.ext_history,
            ext_market = excluded.ext_market
        """,
        rcf_rows,
    )

    # 4. UPSERT Seeded Price Snapshot WITHOUT overwriting newer live_api observations!
    mandi_prices = _load_js_export("src/data/mandiPrices.js", "MANDI_PRICES")
    price_rows = []
    hist_rows = []
    seen_market_keys = set()
    for district, crops_map in mandi_prices.items():
        for cid, info in crops_map.items():
            latest_date = info.get("latestDate")
            obs_iso = _parse_date_to_iso(latest_date)
            min_p = info.get("minModal")
            max_p = info.get("maxModal")
            avg_m = info.get("avgModal")
            markets = info.get("markets") or []
            if not markets:
                m_name = f"{district} APMC"
                canon_m = _canonical_market_key(m_name)
                dedup_key = (district.lower(), cid, canon_m, obs_iso)
                if dedup_key not in seen_market_keys and avg_m is not None:
                    seen_market_keys.add(dedup_key)
                    price_rows.append((
                        "Maharashtra", district, cid, m_name, "FAQ",
                        latest_date, obs_iso, min_p, max_p, avg_m,
                        None, "INR/Quintal", None, "unavailable",
                        "Agmarknet APMC (Seeded Snapshot)", "cached_db",
                    ))
                    if obs_iso:
                        hist_rows.append((
                            "Maharashtra", district, m_name, canon_m, cid, cid, "FAQ", "",
                            obs_iso, min_p, max_p, avg_m, None, "INR/Quintal",
                            "Agmarknet APMC (Seeded Snapshot)", "cached_db",
                        ))
            else:
                for m in markets:
                    m_name = " ".join(str(m.get("market") or "").strip().split())
                    if not m_name or m.get("modal") is None:
                        continue
                    canon_m = _canonical_market_key(m_name)
                    dedup_key = (district.lower(), cid, canon_m, obs_iso)
                    if dedup_key in seen_market_keys:
                        continue
                    seen_market_keys.add(dedup_key)
                    modal_val = float(m["modal"])
                    price_rows.append((
                        "Maharashtra", district, cid, m_name, "FAQ",
                        latest_date, obs_iso, min_p, max_p, modal_val,
                        None, "INR/Quintal", None, "unavailable",
                        "Agmarknet APMC (Seeded Snapshot)", "cached_db",
                    ))
                    if obs_iso:
                        hist_rows.append((
                            "Maharashtra", district, m_name, canon_m, cid, cid, "FAQ", "",
                            obs_iso, min_p, max_p, modal_val, None, "INR/Quintal",
                            "Agmarknet APMC (Seeded Snapshot)", "cached_db",
                        ))

    conn.executemany(
        """
        INSERT INTO price_data
        (state, district, crop_id, market_name, variety, latest_date, observation_date,
         min_price, max_price, modal_price, arrival_quantity, price_unit,
         price_trend_pct, trend_status, data_source, provenance_type)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(district, crop_id, market_name) DO UPDATE SET
            state = excluded.state,
            variety = excluded.variety,
            latest_date = excluded.latest_date,
            observation_date = excluded.observation_date,
            min_price = excluded.min_price,
            max_price = excluded.max_price,
            modal_price = excluded.modal_price,
            price_unit = excluded.price_unit,
            data_source = excluded.data_source,
            provenance_type = excluded.provenance_type
        WHERE price_data.provenance_type != 'live_api'
          AND (price_data.observation_date IS NULL OR excluded.observation_date >= price_data.observation_date)
        """,
        price_rows,
    )
    conn.executemany(
        """
        INSERT OR IGNORE INTO mandi_price_history
        (state, district, market_name, canonical_market_name, crop_id, commodity_name, variety, grade,
         observation_date, min_price, max_price, modal_price, arrival_quantity, price_unit,
         data_source, provenance_type)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        hist_rows,
    )

    # 5. UPSERT Regional Soil Baseline Data ONLY for the 12 baseline tehsils.
    # Farmer-submitted soil_lab_reports are NEVER modified by seeding.
    measured_soil_seed = [
        ("Latur", "Ausa",            7.6, None, 0.52, 224.0, 17.5, 345.0, "black", "2025-11-15", "SoilGrids + Latur SHC", 0),
        ("Latur", "Latur",           7.7, None, 0.54, 232.0, 18.2, 360.0, "black", "2025-11-15", "SoilGrids + Latur SHC", 0),
        ("Latur", "Ahmadpur",        7.5, None, 0.50, 218.0, 16.8, 330.0, "black", "2025-11-15", "SoilGrids + Latur SHC", 0),
        ("Latur", "Ahmedpur",        7.5, None, 0.50, 218.0, 16.8, 330.0, "black", "2025-11-15", "SoilGrids + Latur SHC", 0),
        ("Latur", "Chakur",          7.6, None, 0.48, 210.0, 16.0, 325.0, "black", "2025-11-15", "SoilGrids + Latur SHC", 0),
        ("Latur", "Deoni",           7.5, None, 0.51, 220.0, 17.0, 335.0, "black", "2025-11-15", "SoilGrids + Latur SHC", 0),
        ("Latur", "Jalkot",          7.4, None, 0.49, 215.0, 16.5, 320.0, "black", "2025-11-15", "SoilGrids + Latur SHC", 0),
        ("Latur", "Nilanga",         7.7, None, 0.53, 228.0, 18.0, 350.0, "black", "2025-11-15", "SoilGrids + Latur SHC", 0),
        ("Latur", "Renapur",         7.5, None, 0.50, 220.0, 17.2, 332.0, "black", "2025-11-15", "SoilGrids + Latur SHC", 0),
        ("Latur", "Shirur Anantpal", 7.6, None, 0.51, 222.0, 17.1, 340.0, "black", "2025-11-15", "SoilGrids + Latur SHC", 0),
        ("Latur", "Udgir",           7.5, None, 0.52, 225.0, 17.8, 342.0, "black", "2025-11-15", "SoilGrids + Latur SHC", 0),
        ("Nagpur", "Narkhed",        7.3, None, 0.58, 260.0, 21.0, 355.0, "black", "2025-11-15", "SoilGrids + Nagpur SHC", 0),
    ]
    soil_rows_upsert = []
    for dist, teh, ph, ec, oc, n, p, k, tex, dt, src, meas in measured_soil_seed:
        rid = region_id_map.get((dist, teh))
        if rid:
            soil_rows_upsert.append((rid, ph, ec, oc, n, p, k, tex, dt, src, meas))

    conn.executemany(
        """
        INSERT INTO soil_data
        (region_id, ph, ec, ec_unit, organic_carbon, nitrogen, phosphorus, potassium,
         soil_texture, measurement_date, data_source, is_measured)
        VALUES (?, ?, ?, 'dS/m at 25°C', ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(region_id, data_source, measurement_date) DO UPDATE SET
            ph = excluded.ph,
            ec = excluded.ec,
            organic_carbon = excluded.organic_carbon,
            nitrogen = excluded.nitrogen,
            phosphorus = excluded.phosphorus,
            potassium = excluded.potassium,
            soil_texture = excluded.soil_texture
        WHERE soil_data.is_measured = 0
        """,
        soil_rows_upsert,
    )

    conn.commit()
    return {
        "regions": conn.execute("SELECT COUNT(*) FROM regions").fetchone()[0],
        "crops": conn.execute("SELECT COUNT(*) FROM crops").fetchone()[0],
        "regional_crop_factors": conn.execute("SELECT COUNT(*) FROM regional_crop_factors").fetchone()[0],
        "price_data": conn.execute("SELECT COUNT(*) FROM price_data").fetchone()[0],
        "soil_data": conn.execute("SELECT COUNT(*) FROM soil_data").fetchone()[0],
    }


def seed_database(db_path: str = DB_PATH) -> Dict[str, int]:
    """Ensure schema is migrated and reference data is upserted (preserves farmer lab reports)."""
    conn = get_connection(db_path)
    try:
        migrate_database(conn)
        return seed_reference_data(conn)
    finally:
        conn.close()


def ensure_database_initialized(db_path: str = DB_PATH) -> Dict[str, Any]:
    """Startup-safe initializer: migrates existing DBs without overwriting farmer data; seeds only if missing or incomplete."""
    existed = os.path.exists(db_path)
    conn = get_connection(db_path)
    try:
        applied_migrations = migrate_database(conn)
        regions_cnt = conn.execute("SELECT COUNT(*) FROM regions").fetchone()[0]
        crops_cnt = conn.execute("SELECT COUNT(*) FROM crops").fetchone()[0]
        price_dist_cnt = conn.execute("SELECT COUNT(DISTINCT district) FROM price_data").fetchone()[0]
        seeded = False
        if not existed or regions_cnt == 0 or crops_cnt == 0 or price_dist_cnt < 36:
            seed_reference_data(conn)
            seeded = True
        return {
            "existed": existed,
            "applied_migrations": applied_migrations,
            "seeded": seeded,
        }
    finally:
        conn.close()


if __name__ == "__main__":
    summary = seed_database()
    print("Database initialized & seeded (farmer reports preserved):", summary)
