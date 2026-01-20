#!/usr/bin/env python3
"""
Import_PostGreSQL.py (Option A, working-config style)

UPSERT into:
  - public.final_events (with opportunity_flag field)

# DEPRECATED - No longer importing:
#   - public.final_categories (static, no need to re-import)
#   - public.final_category_events (table dropped, using opportunity_flag instead)

Reads the JSONL exports produced by CategoryFeedBuilder.py:
  ./Data/Final_events.jsonl

Notes
-----
1) Connection parameters are intentionally kept INSIDE this file (same pattern as your old working importer).
   Environment variables can still override them (PG_HOST, PG_PORT, ...), also same as old.

2) Uses psycopg2 + execute_batch for performance.

3) Updated for new pipeline:
   - final_events includes opportunity_flag field for binary classification
   - All events (opportunities and non-opportunities) are imported
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

import psycopg2
from psycopg2.extras import execute_batch, Json
from dateutil import parser as dtparser


# ==========================================================
# CONFIG: PostgreSQL connection (SAME AS OLD WORKING CODE)
# ==========================================================
PG_HOST = "srv1172911.hstgr.cloud"
# PG_HOST = "72.62.17.210"
PG_PORT = 5432
PG_DBNAME = "testdb"
PG_USER = "devmain"  # "appuser"
PG_PASSWORD = "devmain#db004@calyxonai"
PG_SSLMODE = "disable"          # disable|allow|prefer|required|verify-ca|verify-full
PG_CONNECT_TIMEOUT = 10


# ==========================================================
# CONFIG: Input JSONL file locations (pipeline contract)
# ==========================================================
SCRIPT_DIR = Path(__file__).resolve().parent
DATA_DIR = SCRIPT_DIR / "Data"

FINAL_EVENTS_FILE = DATA_DIR / "Final_events.jsonl"
# DEPRECATED: Categories are static, no need to re-import
# FINAL_CATEGORIES_FILE = DATA_DIR / "Final_categories.jsonl"
# DEPRECATED: final_category_events table dropped
# FINAL_CATEGORY_EVENTS_FILE = DATA_DIR / "Final_category_events.jsonl"


# Optional: read connection overrides from environment variables (same as old)
def get_pg_config_from_env() -> Dict[str, Any]:
    return {
        "host": os.getenv("PG_HOST", PG_HOST),
        "port": int(os.getenv("PG_PORT", str(PG_PORT)) or PG_PORT),
        "dbname": os.getenv("PG_DBNAME", PG_DBNAME),
        "user": os.getenv("PG_USER", PG_USER),
        "password": os.getenv("PG_PASSWORD", PG_PASSWORD),
        "sslmode": os.getenv("PG_SSLMODE", PG_SSLMODE),
        "connect_timeout": int(os.getenv("PG_CONNECT_TIMEOUT", str(PG_CONNECT_TIMEOUT)) or PG_CONNECT_TIMEOUT),
    }


# ==========================================================
# Helpers
# ==========================================================
def parse_timestamptz(value: Any) -> Optional[str]:
    """
    Accepts ISO8601 string or None. Returns ISO string or None.
    psycopg2 can ingest ISO strings for TIMESTAMPTZ.
    """
    if value is None or value == "":
        return None
    if isinstance(value, str):
        try:
            return dtparser.isoparse(value).isoformat()
        except Exception:
            return value
    return str(value)


def read_jsonl(path: Path) -> Iterable[Dict[str, Any]]:
    if not path.exists():
        raise FileNotFoundError(f"Input file not found: {path}")
    with path.open("r", encoding="utf-8", errors="ignore") as f:
        for line_no, line in enumerate(f, start=1):
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except json.JSONDecodeError as e:
                raise RuntimeError(f"Invalid JSON at {path}:{line_no}: {e}") from e
            if isinstance(obj, dict):
                yield obj


def ensure_list(v: Any) -> List[Any]:
    if v is None:
        return []
    if isinstance(v, list):
        return v
    return [v]


def ensure_schema(cur) -> None:
    """Best-effort schema alignment for new pipeline fields.

    Adds opportunity_flag column if it does not exist.
    """
    cur.execute("ALTER TABLE final_events ADD COLUMN IF NOT EXISTS opportunity_flag text;")
    # DEPRECATED: final_category_events table dropped
    # cur.execute("ALTER TABLE final_category_events ADD COLUMN IF NOT EXISTS opportunity_flag text;")


# ==========================================================
# SQL: UPSERT final_categories - DEPRECATED
# ==========================================================
# Categories are static and don't change, no need to re-import
# UPSERT_CATEGORIES_SQL = """
# INSERT INTO final_categories (
#   category_id,
#   category_name,
#   category_desc,
#   updated_at
# )
# VALUES (%s, %s, %s, now())
# ON CONFLICT (category_id) DO UPDATE SET
#   category_name = EXCLUDED.category_name,
#   category_desc = EXCLUDED.category_desc,
#   updated_at = now();
# """


# def upsert_categories(cur, rows: List[Dict[str, Any]]) -> int:
#     params: List[Tuple[Any, ...]] = []
#     for r in rows:
#         cid = r.get("category_id")
#         if cid is None:
#             continue
#         params.append((int(cid), r.get("category_name"), r.get("category_desc")))
#     if params:
#         execute_batch(cur, UPSERT_CATEGORIES_SQL, params, page_size=1000)
#     return len(params)


# ==========================================================
# SQL: UPSERT final_events (Option A - NO legacy fields)
# ==========================================================
UPSERT_EVENTS_SQL = """
INSERT INTO final_events (
  event_id,
  opportunity_flag,
  source,
  title,
  url,
  published_at,
  ingested_at,
  author_name,
  author_url,
  summary_text,
  summary_html,
  body_text,
  ai_category,
  ai_enrichment,
  updated_at
)
VALUES (
  %s, %s, %s, %s, %s,
  %s, %s,
  %s, %s,
  %s, %s,
  %s,
  %s, %s,
  now()
)
ON CONFLICT (event_id) DO UPDATE SET
  opportunity_flag = EXCLUDED.opportunity_flag,
  source = EXCLUDED.source,
  title = EXCLUDED.title,
  url = EXCLUDED.url,
  published_at = EXCLUDED.published_at,
  ingested_at = EXCLUDED.ingested_at,
  author_name = EXCLUDED.author_name,
  author_url = EXCLUDED.author_url,
  summary_text = EXCLUDED.summary_text,
  summary_html = EXCLUDED.summary_html,
  body_text = EXCLUDED.body_text,
  ai_category = EXCLUDED.ai_category,
  ai_enrichment = EXCLUDED.ai_enrichment,
  updated_at = now();
"""


def upsert_events(cur, rows: List[Dict[str, Any]]) -> int:
    params: List[Tuple[Any, ...]] = []
    for r in rows:
        event_id = (r.get("event_id") or "").strip()
        if not event_id:
            continue

        source = r.get("source") or r.get("source_name")
        opportunity_flag = r.get("opportunity_flag")
        title = r.get("title") or r.get("title_text") or r.get("title_raw")
        url = r.get("url") or r.get("link")

        published_at = parse_timestamptz(r.get("published_at"))
        ingested_at = parse_timestamptz(r.get("ingested_at"))

        author_name = r.get("author_name")
        author_url = r.get("author_url")

        summary_text = r.get("summary_text")
        summary_html = r.get("summary_html")
        body_text = r.get("body_text")

        ai_category = r.get("ai_category")
        ai_enrichment = r.get("ai_enrichment")

        params.append(
            (
                event_id,
                opportunity_flag,
                source,
                title,
                url,
                published_at,
                ingested_at,
                author_name,
                author_url,
                summary_text,
                summary_html,
                body_text,
                Json(ai_category) if ai_category is not None else None,
                Json(ai_enrichment) if ai_enrichment is not None else None,
            )
        )

    if params:
        execute_batch(cur, UPSERT_EVENTS_SQL, params, page_size=500)
    return len(params)


# ==========================================================
# SQL: UPSERT final_category_events - DEPRECATED
# ==========================================================
# Table dropped - using opportunity_flag in final_events instead
# UPSERT_CATEGORY_EVENTS_SQL = """
# INSERT INTO final_category_events (
#   category_id,
#   event_id,
#   opportunity_flag,
#   confidence,
#   reason,
#   primary_company,
#   related_companies,
#   opportunity_types,
#   tags,
#   metadata,
#   published_at,
#   ingested_at,
#   updated_at
# )
# VALUES (
#   %s, %s,
#   %s,
#   %s, %s,
#   %s,
#   %s, %s, %s,
#   %s,
#   %s, %s,
#   now()
# )
# ON CONFLICT (category_id, event_id) DO UPDATE SET
#   opportunity_flag = EXCLUDED.opportunity_flag,
#   confidence = EXCLUDED.confidence,
#   reason = EXCLUDED.reason,
#   primary_company = EXCLUDED.primary_company,
#   related_companies = EXCLUDED.related_companies,
#   opportunity_types = EXCLUDED.opportunity_types,
#   tags = EXCLUDED.tags,
#   metadata = EXCLUDED.metadata,
#   published_at = EXCLUDED.published_at,
#   ingested_at = EXCLUDED.ingested_at,
#   updated_at = now();
# """


# def upsert_category_events(cur, rows: List[Dict[str, Any]]) -> int:
#     """
#     Expects rows like those produced by CategoryFeedBuilder.py Final_category_events.jsonl.
#     Required: category_id, event_id, confidence
#     """
#     params: List[Tuple[Any, ...]] = []
#     for r in rows:
#         cid = r.get("category_id")
#         eid = (r.get("event_id") or "").strip()
#         if cid is None or not eid:
#             continue

#         conf = r.get("confidence")
#         try:
#             conf_f = float(conf) if conf is not None else None
#         except Exception:
#             conf_f = None
#         if conf_f is None:
#             # without confidence, this row isn't meaningful
#             continue

#         reason = r.get("reason")
#         primary_company = r.get("primary_company")
#         opportunity_flag = r.get("opportunity_flag")

#         related_companies = r.get("related_companies")
#         opportunity_types = r.get("opportunity_types")
#         tags = r.get("tags")
#         metadata = r.get("metadata")

#         published_at = parse_timestamptz(r.get("published_at"))
#         ingested_at = parse_timestamptz(r.get("ingested_at"))

#         params.append(
#             (
#                 int(cid),
#                 eid,
#                 opportunity_flag,
#                 conf_f,
#                 reason,
#                 primary_company,
#                 Json(ensure_list(related_companies)),
#                 Json(ensure_list(opportunity_types)),
#                 Json(ensure_list(tags)),
#                 Json(metadata if isinstance(metadata, dict) else {}),
#                 published_at,
#                 ingested_at,
#             )
#         )

#     if params:
#         execute_batch(cur, UPSERT_CATEGORY_EVENTS_SQL, params, page_size=1000)
#     return len(params)


# ==========================================================
# Main
# ==========================================================
def main() -> int:
    print("[import] Using files:")
    print(f"  - {FINAL_EVENTS_FILE}")
    # DEPRECATED: Categories are static
    # print(f"  - {FINAL_CATEGORIES_FILE}")
    # DEPRECATED: final_category_events table dropped
    # print(f"  - {FINAL_CATEGORY_EVENTS_FILE}")

    cfg = get_pg_config_from_env()
    try:
        conn = psycopg2.connect(
            host=cfg["host"],
            port=cfg["port"],
            dbname=cfg["dbname"],
            user=cfg["user"],
            password=cfg["password"],
            sslmode=cfg["sslmode"],
            connect_timeout=cfg["connect_timeout"],
        )
    except psycopg2.OperationalError as e:
        print("[import] ERROR: PostgreSQL connection failed.")
        print(f"  host={cfg['host']} port={cfg['port']} dbname={cfg['dbname']} user={cfg['user']}")
        print(f"  Details: {e}")
        print("  Hint: verify PG_* environment variables or credentials.")
        return 2

    conn.autocommit = False
    try:
        with conn.cursor() as cur:
            # Ensure new columns exist (idempotent)
            ensure_schema(cur)
            conn.commit()

            # DEPRECATED: Categories are static, no need to re-import
            # cat_rows = list(read_jsonl(FINAL_CATEGORIES_FILE))
            # n1 = upsert_categories(cur, cat_rows)
            # conn.commit()
            # print(f"[import] Upserted categories: {n1}")

            # Import events with opportunity_flag
            ev_rows = list(read_jsonl(FINAL_EVENTS_FILE))
            n_events = upsert_events(cur, ev_rows)
            conn.commit()
            print(f"[import] Upserted events: {n_events}")

            # DEPRECATED: final_category_events table dropped
            # ce_rows = list(read_jsonl(FINAL_CATEGORY_EVENTS_FILE))
            # n3 = upsert_category_events(cur, ce_rows)
            # conn.commit()
            # print(f"[import] Upserted category_events rows: {n3}")

        return 0
    finally:
        conn.close()


if __name__ == "__main__":
    raise SystemExit(main())
