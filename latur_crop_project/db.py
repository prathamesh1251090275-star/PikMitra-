"""SQLite database schema, versioned migrations, online backup, and connection management."""

import argparse
from datetime import datetime, timezone
import os
import sqlite3
from typing import Any, Callable, Dict, List, Optional, Tuple
from .config import DB_PATH

SCHEMA_VERSION = 4


def get_connection(db_path: Optional[str] = None, require_existing: bool = False) -> sqlite3.Connection:
    path = db_path or DB_PATH
    if require_existing and path != ":memory:" and not os.path.exists(path):
        raise FileNotFoundError("Database file does not exist")
    conn = sqlite3.connect(path, timeout=10.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout = 5000")
    conn.execute("PRAGMA foreign_keys = ON")
    if path != ":memory:":
        try:
            conn.execute("PRAGMA journal_mode = WAL")
        except sqlite3.DatabaseError:
            pass
    return conn


SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS schema_migrations (
    version INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    applied_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS regions (
    region_id INTEGER PRIMARY KEY AUTOINCREMENT,
    state TEXT NOT NULL DEFAULT 'Maharashtra',
    division TEXT,
    district TEXT NOT NULL,
    tehsil TEXT NOT NULL,
    latitude REAL,
    longitude REAL,
    UNIQUE(district, tehsil)
);

CREATE TABLE IF NOT EXISTS crops (
    crop_id TEXT PRIMARY KEY,
    name_en TEXT NOT NULL,
    name_mr TEXT NOT NULL,
    category TEXT NOT NULL,
    icon TEXT,
    image TEXT,
    season TEXT NOT NULL,
    water_need TEXT NOT NULL,
    sowing_months_json TEXT NOT NULL,
    duration_days INTEGER NOT NULL,
    ideal_temp_min REAL NOT NULL,
    ideal_temp_max REAL NOT NULL,
    abs_temp_min REAL NOT NULL,
    abs_temp_max REAL NOT NULL,
    ideal_rain_min REAL NOT NULL,
    ideal_rain_max REAL NOT NULL,
    abs_rain_min REAL NOT NULL,
    abs_rain_max REAL NOT NULL,
    yield_per_acre_min REAL NOT NULL,
    yield_per_acre_max REAL NOT NULL,
    yield_unit_en TEXT,
    yield_unit_mr TEXT,
    sowing_cost_min REAL,
    sowing_cost_max REAL,
    maint_cost_min REAL,
    maint_cost_max REAL,
    total_cost_min REAL NOT NULL,
    total_cost_max REAL NOT NULL,
    msp_price REAL,
    mandi_price_avg REAL,
    sowing_period_en TEXT,
    sowing_period_mr TEXT,
    harvest_period_en TEXT,
    harvest_period_mr TEXT,
    peak_arrival_en TEXT,
    peak_arrival_mr TEXT,
    agronomy_json TEXT,
    advice_en TEXT,
    advice_mr TEXT,
    audio_text_mr TEXT,
    ph_opt_min REAL,
    ph_opt_max REAL,
    ph_abs_min REAL,
    ph_abs_max REAL,
    ec_max REAL,
    is_n_fixer INTEGER DEFAULT 0,
    n_demand TEXT,
    p_demand TEXT,
    k_demand TEXT,
    min_oc REAL,
    soil_note_en TEXT,
    soil_note_mr TEXT,
    soil_affinity_json TEXT
);

-- Problem 2 & 3: Nullable soil columns with EC (dS/m at 25°C), measurement_date, data_source
CREATE TABLE IF NOT EXISTS soil_data (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    region_id INTEGER NOT NULL,
    ph REAL,
    ec REAL,
    ec_unit TEXT DEFAULT 'dS/m at 25°C',
    organic_carbon REAL,
    nitrogen REAL,
    phosphorus REAL,
    potassium REAL,
    soil_texture TEXT,
    measurement_date TEXT,
    data_source TEXT,
    is_measured INTEGER DEFAULT 0,
    UNIQUE(region_id, data_source, measurement_date)
);

-- Separate laboratory-test table for farmer Soil Health Card submissions
CREATE TABLE IF NOT EXISTS soil_lab_reports (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    region_id INTEGER,
    profile_name TEXT,
    ph REAL,
    ec REAL,
    ec_unit TEXT DEFAULT 'dS/m at 25°C',
    organic_carbon REAL,
    nitrogen REAL,
    phosphorus REAL,
    potassium REAL,
    measurement_date TEXT,
    data_source TEXT DEFAULT 'Farmer Soil Health Card',
    owner_token_hash TEXT,
    access_scope TEXT DEFAULT 'owner',
    created_at TEXT DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS farmer_accounts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    phone TEXT UNIQUE NOT NULL,
    full_name TEXT NOT NULL,
    district TEXT DEFAULT 'Latur',
    pin_hash TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    last_login_at TEXT
);

CREATE TABLE IF NOT EXISTS regional_crop_factors (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    region_id INTEGER NOT NULL,
    crop_id TEXT NOT NULL,
    ext_rain REAL,
    ext_temp REAL,
    ext_irrigation REAL,
    ext_growing REAL,
    ext_history REAL,
    ext_market REAL,
    UNIQUE(region_id, crop_id)
);

CREATE TABLE IF NOT EXISTS price_data (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    state TEXT NOT NULL DEFAULT 'Maharashtra',
    district TEXT NOT NULL,
    crop_id TEXT NOT NULL,
    market_name TEXT NOT NULL,
    variety TEXT NOT NULL DEFAULT 'FAQ',
    latest_date TEXT,
    observation_date TEXT,
    min_price REAL,
    max_price REAL,
    modal_price REAL,
    arrival_quantity REAL,
    price_unit TEXT NOT NULL DEFAULT 'INR/Quintal',
    price_trend_pct REAL,
    trend_status TEXT DEFAULT 'unavailable',
    data_source TEXT DEFAULT 'Agmarknet APMC',
    provenance_type TEXT DEFAULT 'cached_db',
    retrieved_at TEXT DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(district, crop_id, market_name)
);

CREATE TABLE IF NOT EXISTS mandi_price_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    state TEXT NOT NULL DEFAULT 'Maharashtra',
    district TEXT NOT NULL,
    market_name TEXT NOT NULL,
    canonical_market_name TEXT NOT NULL,
    crop_id TEXT NOT NULL,
    commodity_name TEXT,
    variety TEXT NOT NULL DEFAULT 'FAQ',
    grade TEXT DEFAULT '',
    observation_date TEXT NOT NULL,
    min_price REAL,
    max_price REAL,
    modal_price REAL NOT NULL,
    arrival_quantity REAL,
    price_unit TEXT NOT NULL DEFAULT 'INR/Quintal',
    data_source TEXT NOT NULL,
    provenance_type TEXT NOT NULL DEFAULT 'cached_db',
    retrieved_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(state, district, canonical_market_name, crop_id, variety, observation_date, data_source)
);

CREATE TABLE IF NOT EXISTS mandi_api_cache (
    cache_key TEXT PRIMARY KEY,
    provider TEXT NOT NULL,
    request_params_json TEXT NOT NULL,
    response_json TEXT NOT NULL,
    record_count INTEGER NOT NULL DEFAULT 0,
    fetched_at TEXT NOT NULL,
    expires_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS crop_suitability_scores (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    region_id INTEGER NOT NULL,
    crop_id TEXT NOT NULL,
    suitability_score REAL,
    confidence TEXT NOT NULL,
    data_coverage_percent REAL NOT NULL,
    rainfall_score REAL,
    temperature_score REAL,
    soil_score REAL,
    water_score REAL,
    growing_water_score REAL,
    history_score REAL,
    market_score REAL,
    missing_data_json TEXT,
    computed_at TEXT DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(region_id, crop_id)
);

CREATE TABLE IF NOT EXISTS district_climate_monthly (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    region_id INTEGER,
    district TEXT NOT NULL,
    tehsil TEXT NOT NULL DEFAULT '',
    month INTEGER NOT NULL CHECK(month >= 1 AND month <= 12),
    rain_mm REAL,
    temp_min REAL,
    temp_max REAL,
    dry_spell_risk REAL,
    data_source TEXT NOT NULL,
    climate_type TEXT NOT NULL DEFAULT 'observed_weather',
    geographic_resolution TEXT NOT NULL DEFAULT 'district',
    observation_window TEXT,
    retrieved_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(district, tehsil, month, data_source)
);

CREATE TABLE IF NOT EXISTS weather_observations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    region_id INTEGER,
    district TEXT NOT NULL,
    tehsil TEXT NOT NULL DEFAULT '',
    observation_date TEXT NOT NULL,
    temp_min REAL,
    temp_max REAL,
    precip_mm REAL,
    data_source TEXT NOT NULL,
    retrieved_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(district, tehsil, observation_date, data_source)
);

CREATE TABLE IF NOT EXISTS api_sync_state (
    sync_key TEXT PRIMARY KEY,
    dataset TEXT NOT NULL,
    provider TEXT NOT NULL,
    scope TEXT NOT NULL,
    last_cursor TEXT,
    last_observation_date TEXT,
    last_synced_at TEXT,
    status TEXT NOT NULL,
    error_code TEXT,
    error_message TEXT,
    records_fetched INTEGER NOT NULL DEFAULT 0,
    records_upserted INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS api_sync_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    dataset TEXT NOT NULL,
    provider TEXT NOT NULL,
    scope TEXT NOT NULL,
    status TEXT NOT NULL,
    error_code TEXT,
    records_fetched INTEGER NOT NULL DEFAULT 0,
    records_upserted INTEGER NOT NULL DEFAULT 0,
    details_json TEXT
);

CREATE INDEX IF NOT EXISTS idx_regions_dist_tehsil ON regions(district, tehsil);
CREATE INDEX IF NOT EXISTS idx_soil_region ON soil_data(region_id);
CREATE INDEX IF NOT EXISTS idx_rcf_region ON regional_crop_factors(region_id);
CREATE INDEX IF NOT EXISTS idx_price_dist_crop ON price_data(district, crop_id);
CREATE INDEX IF NOT EXISTS idx_price_dist_market ON price_data(district, market_name);
CREATE INDEX IF NOT EXISTS idx_hist_dist_crop_date ON mandi_price_history(district, crop_id, observation_date);
CREATE INDEX IF NOT EXISTS idx_hist_state_dist_date ON mandi_price_history(state, district, observation_date);
CREATE INDEX IF NOT EXISTS idx_hist_obs_date ON mandi_price_history(observation_date);
CREATE INDEX IF NOT EXISTS idx_cache_expires ON mandi_api_cache(expires_at);
CREATE INDEX IF NOT EXISTS idx_scores_region ON crop_suitability_scores(region_id);
CREATE INDEX IF NOT EXISTS idx_climate_dist_tehsil_month ON district_climate_monthly(district, tehsil, month);
CREATE INDEX IF NOT EXISTS idx_weather_dist_date ON weather_observations(district, tehsil, observation_date);
CREATE INDEX IF NOT EXISTS idx_sync_runs_dataset_time ON api_sync_runs(dataset, started_at);
CREATE INDEX IF NOT EXISTS idx_farmer_accounts_phone ON farmer_accounts(phone);
"""


def ensure_farmer_accounts_table(conn: sqlite3.Connection) -> None:
    """Idempotently ensure farmer_accounts table exists on existing databases."""
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS farmer_accounts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            phone TEXT UNIQUE NOT NULL,
            full_name TEXT NOT NULL,
            district TEXT DEFAULT 'Latur',
            pin_hash TEXT NOT NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            last_login_at TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_farmer_accounts_phone ON farmer_accounts(phone);
        """
    )
    conn.commit()


def _parse_date_to_iso(raw_val: Optional[str]) -> Optional[str]:
    if not raw_val or not isinstance(raw_val, str):
        return None
    val = raw_val.strip()
    if not val:
        return None
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%Y/%m/%d"):
        try:
            return datetime.strptime(val[:10], fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue
    return None


def _canonical_market_key(name: Optional[str]) -> str:
    if not name or not isinstance(name, str):
        return ""
    tokens = [
        tok for tok in name.strip().lower().split()
        if tok not in ("apmc", "market", "mandi", "krishi", "utpanna", "bazar", "samiti")
    ]
    cleaned = " ".join(tokens).strip()
    return cleaned or " ".join(name.strip().lower().split())


def _migration_v1_initial_core_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA_SQL)


def _migration_v2_soil_and_price_provenance(conn: sqlite3.Connection) -> None:
    # Idempotent column migration guard for soil_data
    soil_cols = {row["name"] for row in conn.execute("PRAGMA table_info(soil_data)").fetchall()}
    soil_migrations = [
        ("ec", "REAL"),
        ("ec_unit", "TEXT DEFAULT 'dS/m at 25°C'"),
        ("measurement_date", "TEXT"),
        ("data_source", "TEXT"),
        ("soil_texture", "TEXT"),
        ("is_measured", "INTEGER DEFAULT 0"),
    ]
    for col_name, col_def in soil_migrations:
        if col_name not in soil_cols:
            conn.execute(f"ALTER TABLE soil_data ADD COLUMN {col_name} {col_def}")

    # Idempotent column migration guard for price_data (preserves all existing rows!)
    price_cols = {row["name"] for row in conn.execute("PRAGMA table_info(price_data)").fetchall()}
    had_obs_col = "observation_date" in price_cols
    price_migrations = [
        ("state", "TEXT NOT NULL DEFAULT 'Maharashtra'"),
        ("variety", "TEXT NOT NULL DEFAULT 'FAQ'"),
        ("observation_date", "TEXT"),
        ("arrival_quantity", "REAL"),
        ("price_unit", "TEXT NOT NULL DEFAULT 'INR/Quintal'"),
        ("trend_status", "TEXT DEFAULT 'unavailable'"),
        ("provenance_type", "TEXT DEFAULT 'cached_db'"),
        ("retrieved_at", "TEXT"),
    ]
    for col_name, col_def in price_migrations:
        if col_name not in price_cols:
            conn.execute(f"ALTER TABLE price_data ADD COLUMN {col_name} {col_def}")

    # Backfill observation_date and migrate valid dated rows to mandi_price_history without deleting rows
    legacy_rows = conn.execute("SELECT * FROM price_data WHERE observation_date IS NULL").fetchall()
    for r in legacy_rows:
        iso_dt = _parse_date_to_iso(r["latest_date"])
        if not had_obs_col:
            conn.execute(
                """
                UPDATE price_data
                SET observation_date = ?,
                    price_trend_pct = NULL,
                    trend_status = 'unavailable',
                    provenance_type = COALESCE(provenance_type, 'cached_db')
                WHERE id = ?
                """,
                (iso_dt, r["id"]),
            )
        else:
            conn.execute(
                "UPDATE price_data SET observation_date = ? WHERE id = ?",
                (iso_dt, r["id"]),
            )

    # Ensure all dated rows in price_data are mirrored into deduplicated mandi_price_history
    dated_rows = conn.execute(
        "SELECT * FROM price_data WHERE observation_date IS NOT NULL AND modal_price IS NOT NULL"
    ).fetchall()
    for r in dated_rows:
        m_name = " ".join(str(r["market_name"] or "").strip().split())
        canon_m = _canonical_market_key(m_name)
        conn.execute(
            """
            INSERT OR IGNORE INTO mandi_price_history
            (state, district, market_name, canonical_market_name, crop_id, commodity_name, variety,
             observation_date, min_price, max_price, modal_price, arrival_quantity, price_unit,
             data_source, provenance_type, retrieved_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, COALESCE(?, CURRENT_TIMESTAMP))
            """,
            (
                r["state"] or "Maharashtra",
                r["district"],
                m_name,
                canon_m,
                r["crop_id"],
                r["crop_id"],
                r["variety"] or "FAQ",
                r["observation_date"],
                r["min_price"],
                r["max_price"],
                r["modal_price"],
                r["arrival_quantity"],
                r["price_unit"] or "INR/Quintal",
                r["data_source"] or "Agmarknet APMC",
                r["provenance_type"] or "cached_db",
                r["retrieved_at"],
            ),
        )


def _migration_v3_farmer_report_ownership(conn: sqlite3.Connection) -> None:
    """Add owner scoping columns to farmer soil_lab_reports without modifying existing rows."""
    report_cols = {row["name"] for row in conn.execute("PRAGMA table_info(soil_lab_reports)").fetchall()}
    if "owner_token_hash" not in report_cols:
        conn.execute("ALTER TABLE soil_lab_reports ADD COLUMN owner_token_hash TEXT")
    if "access_scope" not in report_cols:
        conn.execute("ALTER TABLE soil_lab_reports ADD COLUMN access_scope TEXT DEFAULT 'owner'")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_soil_reports_owner ON soil_lab_reports(owner_token_hash)")


def _migration_v4_api_driven_datasets(conn: sqlite3.Connection) -> None:
    """Add climate/weather API storage and incremental API sync state tables idempotently."""
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS district_climate_monthly (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            region_id INTEGER,
            district TEXT NOT NULL,
            tehsil TEXT NOT NULL DEFAULT '',
            month INTEGER NOT NULL CHECK(month >= 1 AND month <= 12),
            rain_mm REAL,
            temp_min REAL,
            temp_max REAL,
            dry_spell_risk REAL,
            data_source TEXT NOT NULL,
            climate_type TEXT NOT NULL DEFAULT 'observed_weather',
            geographic_resolution TEXT NOT NULL DEFAULT 'district',
            observation_window TEXT,
            retrieved_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(district, tehsil, month, data_source)
        );

        CREATE TABLE IF NOT EXISTS weather_observations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            region_id INTEGER,
            district TEXT NOT NULL,
            tehsil TEXT NOT NULL DEFAULT '',
            observation_date TEXT NOT NULL,
            temp_min REAL,
            temp_max REAL,
            precip_mm REAL,
            data_source TEXT NOT NULL,
            retrieved_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(district, tehsil, observation_date, data_source)
        );

        CREATE TABLE IF NOT EXISTS api_sync_state (
            sync_key TEXT PRIMARY KEY,
            dataset TEXT NOT NULL,
            provider TEXT NOT NULL,
            scope TEXT NOT NULL,
            last_cursor TEXT,
            last_observation_date TEXT,
            last_synced_at TEXT,
            status TEXT NOT NULL,
            error_code TEXT,
            error_message TEXT,
            records_fetched INTEGER NOT NULL DEFAULT 0,
            records_upserted INTEGER NOT NULL DEFAULT 0
        );

        CREATE TABLE IF NOT EXISTS api_sync_runs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            started_at TEXT NOT NULL,
            finished_at TEXT,
            dataset TEXT NOT NULL,
            provider TEXT NOT NULL,
            scope TEXT NOT NULL,
            status TEXT NOT NULL,
            error_code TEXT,
            records_fetched INTEGER NOT NULL DEFAULT 0,
            records_upserted INTEGER NOT NULL DEFAULT 0,
            details_json TEXT
        );

        CREATE INDEX IF NOT EXISTS idx_price_dist_market ON price_data(district, market_name);
        CREATE INDEX IF NOT EXISTS idx_hist_state_dist_date ON mandi_price_history(state, district, observation_date);
        CREATE INDEX IF NOT EXISTS idx_climate_dist_tehsil_month ON district_climate_monthly(district, tehsil, month);
        CREATE INDEX IF NOT EXISTS idx_weather_dist_date ON weather_observations(district, tehsil, observation_date);
        CREATE INDEX IF NOT EXISTS idx_sync_runs_dataset_time ON api_sync_runs(dataset, started_at);
        """
    )


MIGRATIONS: List[Tuple[int, str, Callable[[sqlite3.Connection], None]]] = [
    (1, "initial_core_schema", _migration_v1_initial_core_schema),
    (2, "soil_and_price_provenance_columns", _migration_v2_soil_and_price_provenance),
    (3, "farmer_report_ownership", _migration_v3_farmer_report_ownership),
    (4, "api_driven_datasets_and_sync_state", _migration_v4_api_driven_datasets),
]


def get_schema_version(conn: sqlite3.Connection) -> int:
    has_table = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='schema_migrations'"
    ).fetchone()
    if not has_table:
        return 0
    row = conn.execute("SELECT MAX(version) AS v FROM schema_migrations").fetchone()
    return int(row["v"]) if row and row["v"] is not None else 0


def migrate_database(conn: sqlite3.Connection) -> List[int]:
    """Run all pending versioned migrations idempotently while preserving all existing data."""
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS schema_migrations (
            version INTEGER PRIMARY KEY,
            name TEXT NOT NULL,
            applied_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    applied = {
        int(row["version"])
        for row in conn.execute("SELECT version FROM schema_migrations").fetchall()
    }
    newly_applied: List[int] = []
    for version, name, fn in MIGRATIONS:
        if version not in applied:
            fn(conn)
            conn.execute(
                "INSERT OR IGNORE INTO schema_migrations (version, name) VALUES (?, ?)",
                (version, name),
            )
            newly_applied.append(version)
    conn.commit()
    return newly_applied


def init_schema(conn: sqlite3.Connection) -> List[int]:
    """Idempotent schema initializer backed by versioned migrations."""
    return migrate_database(conn)


def check_db_health(db_path: Optional[str] = None) -> Dict[str, Any]:
    """Non-destructive DB readiness check that never creates an empty missing file."""
    path = db_path or DB_PATH
    if path != ":memory:" and not os.path.exists(path):
        return {"ok": False, "reason": "missing_database"}
    conn = None
    try:
        conn = get_connection(path, require_existing=True)
        tables = {
            r[0]
            for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        }
        required = {"regions", "crops", "soil_data", "soil_lab_reports", "price_data"}
        if not required.issubset(tables):
            return {"ok": False, "reason": "uninitialized_schema"}
        regions_cnt = conn.execute("SELECT COUNT(*) FROM regions").fetchone()[0]
        crops_cnt = conn.execute("SELECT COUNT(*) FROM crops").fetchone()[0]
        if regions_cnt == 0 or crops_cnt == 0:
            return {"ok": False, "reason": "missing_reference_data"}
        return {
            "ok": True,
            "schema_version": get_schema_version(conn),
            "counts": {
                "regions": regions_cnt,
                "crops": crops_cnt,
                "soil_data": conn.execute("SELECT COUNT(*) FROM soil_data").fetchone()[0],
                "price_data": conn.execute("SELECT COUNT(*) FROM price_data").fetchone()[0],
                "mandi_price_history": conn.execute("SELECT COUNT(*) FROM mandi_price_history").fetchone()[0]
                if "mandi_price_history" in tables else 0,
                "soil_lab_reports": conn.execute("SELECT COUNT(*) FROM soil_lab_reports").fetchone()[0],
            },
        }
    except sqlite3.Error:
        return {"ok": False, "reason": "database_error"}
    finally:
        if conn is not None:
            conn.close()


def backup_database(db_path: Optional[str] = None, backup_dir: Optional[str] = None) -> str:
    """Create a hot, transactionally consistent SQLite online backup."""
    src_path = db_path or DB_PATH
    if not os.path.exists(src_path):
        raise FileNotFoundError("Cannot backup: database file does not exist")
    target_dir = backup_dir or os.path.join(os.path.dirname(os.path.abspath(src_path)), "backups")
    os.makedirs(target_dir, exist_ok=True)
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    dest_path = os.path.join(target_dir, f"latur_crops_backup_{ts}.db")
    src_conn = get_connection(src_path, require_existing=True)
    dest_conn = sqlite3.connect(dest_path)
    try:
        src_conn.backup(dest_conn)
    finally:
        dest_conn.close()
        src_conn.close()
    return dest_path


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Database migration and backup utility")
    parser.add_argument("--db", default=DB_PATH)
    parser.add_argument("--migrate", action="store_true")
    parser.add_argument("--backup", action="store_true")
    parser.add_argument("--backup-dir", default=None)
    args = parser.parse_args()

    if args.backup:
        out = backup_database(args.db, args.backup_dir)
        print("Backup created:", os.path.basename(out))
    elif args.migrate:
        c = get_connection(args.db, require_existing=True)
        try:
            applied = migrate_database(c)
            print("Schema version:", get_schema_version(c), "newly applied:", applied)
        finally:
            c.close()
