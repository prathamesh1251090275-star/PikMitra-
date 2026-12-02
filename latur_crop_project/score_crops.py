"""Batch scorer that populates crop_suitability_scores using the single HybridRecommendationEngine."""

import json
import time
from typing import Dict

from .config import DB_PATH
from .db import get_connection, init_schema
from .init_db import seed_database
from .recommendation_engine.hybrid_engine import HybridRecommendationEngine


def score_all_regions(db_path: str = DB_PATH) -> Dict[str, int]:
    conn = get_connection(db_path)
    init_schema(conn)
    region_count = conn.execute("SELECT COUNT(*) FROM regions").fetchone()[0]
    conn.close()
    if region_count == 0:
        seed_database(db_path)

    engine = HybridRecommendationEngine(db_path=db_path)
    conn = get_connection(db_path)
    regions = conn.execute("SELECT region_id, district, tehsil FROM regions").fetchall()
    conn.close()

    rows_to_insert = []
    for r in regions:
        res = engine.recommend(
            district=r["district"],
            tehsil=r["tehsil"],
            land_area=2.0,
            land_unit="acre",
            soil_type="black",
            water_source="limited",
            season="all",
            mode="standard",
        )
        for item in res["recommendations"]:
            f = item["factors"]
            rows_to_insert.append((
                r["region_id"],
                item["crop_id"],
                item["suitability_score"],
                item["confidence"],
                item["data_coverage_percent"],
                f["rainfall"],
                f["temperature"],
                f["soil"],
                f["water"],
                f["growing_water"],
                f["history"],
                f["market"],
                json.dumps(item["missing_data"]),
            ))

    conn = get_connection(db_path)
    conn.executemany(
        """
        INSERT INTO crop_suitability_scores
        (region_id, crop_id, suitability_score, confidence, data_coverage_percent,
         rainfall_score, temperature_score, soil_score, water_score,
         growing_water_score, history_score, market_score, missing_data_json)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(region_id, crop_id) DO UPDATE SET
            suitability_score = excluded.suitability_score,
            confidence = excluded.confidence,
            data_coverage_percent = excluded.data_coverage_percent,
            rainfall_score = excluded.rainfall_score,
            temperature_score = excluded.temperature_score,
            soil_score = excluded.soil_score,
            water_score = excluded.water_score,
            growing_water_score = excluded.growing_water_score,
            history_score = excluded.history_score,
            market_score = excluded.market_score,
            missing_data_json = excluded.missing_data_json,
            computed_at = CURRENT_TIMESTAMP
        """,
        rows_to_insert,
    )
    conn.commit()
    total_saved = conn.execute("SELECT COUNT(*) FROM crop_suitability_scores").fetchone()[0]
    conn.close()
    return {"regions_scored": len(regions), "scores_saved": total_saved}


if __name__ == "__main__":
    t0 = time.time()
    summary = score_all_regions()
    elapsed = round(time.time() - t0, 2)
    print(f"Batch scoring completed in {elapsed}s:", summary)
