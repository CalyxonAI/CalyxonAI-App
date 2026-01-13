#!/usr/bin/env python3
"""
Import_PostGreSQL.py

UPSERT into:
  - final_categories
  - final_events
  - final_category_feed

Reads the JSONL exports produced by CategoryFeedBuilder.py:
  ./Data/Final_categories.jsonl
  ./Data/Final_events.jsonl
  ./Data/Final_category_feed.jsonl

Notes
-----
1) Connection parameters are intentionally kept INSIDE this file (per your request).
   If you later want to externalize them, move them into env vars / secrets manager.

2) This script uses psycopg2 (psycopg2-binary is fine).
"""

from __future__ import annotations

import json
from pathlib import Path
import os
from typing import Any, Dict, Iterable, List, Optional, Tuple

import psycopg2
from psycopg2.extras import execute_batch, Json
from dateutil import parser as dtparser


# ==========================================================
# CONFIG: PostgreSQL connection (edit these)
# ==========================================================
PG_HOST = "srv1172911.hstgr.cloud"
# PG_HOST = "72.62.17.210"
PG_PORT = 5432
PG_DBNAME = "testdb"
PG_USER = "devmain" # "appuser"
PG_PASSWORD = "devmain#db004@calyxonai"
PG_SSLMODE = "disable"          # disable|allow|prefer|required|verify-ca|verify-full
PG_CONNECT_TIMEOUT = 10


# ==========================================================
# CONFIG: Input JSONL file locations (pipeline contract)
# ==========================================================
SCRIPT_DIR = Path(__file__).resolve().parent
DATA_DIR = SCRIPT_DIR / "Data"

FINAL_EVENTS_FILE = DATA_DIR / "Final_events.jsonl"
FINAL_CATEGORIES_FILE = DATA_DIR / "Final_categories.jsonl"
FINAL_CATEGORY_FEED_FILE = DATA_DIR / "Final_category_feed.jsonl"


# Optional: read connection overrides from environment variables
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
    with path.open("r", encoding="utf-8") as f:
        for line_no, line in enumerate(f, start=1):
            line = line.strip()
            if not line:
                continue
            try:
                yield json.loads(line)
            except json.JSONDecodeError as e:
                raise RuntimeError(f"Invalid JSON at {path}:{line_no}: {e}") from e


def normalize_int_array(v: Any) -> List[int]:
    if v is None:
        return []
    if isinstance(v, list):
        out: List[int] = []
        for x in v:
            try:
                out.append(int(x))
            except Exception:
                continue
        return out
    # allow comma-separated string
    if isinstance(v, str):
        out: List[int] = []
        for part in v.split(","):
            part = part.strip()
            if not part:
                continue
            try:
                out.append(int(part))
            except Exception:
                continue
        return out
    return []


# ==========================================================
# SQL: UPSERT final_categories
# ==========================================================
UPSERT_CATEGORIES_SQL = """
INSERT INTO final_categories (
  category_id,
  category_name,
  category_desc,
  updated_at
)
VALUES (%s, %s, %s, now())
ON CONFLICT (category_id) DO UPDATE SET
  category_name = EXCLUDED.category_name,
  category_desc = EXCLUDED.category_desc,
  updated_at = now();
"""


def upsert_categories(cur, rows: List[Dict[str, Any]]) -> int:
    params: List[Tuple[Any, ...]] = []
    for r in rows:
        cid = r.get("category_id")
        if cid is None:
            continue
        params.append((int(cid), r.get("category_name"), r.get("category_desc")))
    if params:
        execute_batch(cur, UPSERT_CATEGORIES_SQL, params, page_size=1000)
    return len(params)


# ==========================================================
# SQL: UPSERT final_events
# ==========================================================
UPSERT_EVENTS_SQL = """
INSERT INTO final_events (
  event_id,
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
  ai_primary_category_id,
  ai_secondary_category_ids,
  ai_category_confidence,
  ai_category_reasoning,
  ai_category,
  ai_enrichment,
  updated_at
)
VALUES (
  %s, %s, %s, %s,
  %s, %s,
  %s, %s,
  %s, %s,
  %s,
  %s, %s,
  %s, %s,
  %s, %s,
  now()
)
ON CONFLICT (event_id) DO UPDATE SET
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
  ai_primary_category_id = EXCLUDED.ai_primary_category_id,
  ai_secondary_category_ids = EXCLUDED.ai_secondary_category_ids,
  ai_category_confidence = EXCLUDED.ai_category_confidence,
  ai_category_reasoning = EXCLUDED.ai_category_reasoning,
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
        title = r.get("title") or r.get("title_text") or r.get("title_raw")
        url = r.get("url") or r.get("link")

        published_at = parse_timestamptz(r.get("published_at"))
        ingested_at = parse_timestamptz(r.get("ingested_at"))

        author_name = r.get("author_name")
        author_url = r.get("author_url")

        summary_text = r.get("summary_text")
        summary_html = r.get("summary_html")
        body_text = r.get("body_text")

        ai_primary = r.get("ai_primary_category_id")
        ai_secondary = normalize_int_array(r.get("ai_secondary_category_ids"))
        ai_conf = r.get("ai_category_confidence")
        ai_reason = r.get("ai_category_reasoning")

        ai_category = r.get("ai_category")
        ai_enrichment = r.get("ai_enrichment")

        params.append(
            (
                event_id,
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
                int(ai_primary) if ai_primary is not None else None,
                ai_secondary,
                float(ai_conf) if ai_conf is not None else None,
                ai_reason,
                Json(ai_category) if ai_category is not None else None,
                Json(ai_enrichment) if ai_enrichment is not None else None,
            )
        )

    if params:
        execute_batch(cur, UPSERT_EVENTS_SQL, params, page_size=500)
    return len(params)


# ==========================================================
# SQL: UPSERT final_category_feed
# ==========================================================
UPSERT_FEEDS_SQL = """
INSERT INTO final_category_feed (
  category_id,
  generated_at,
  feed_compact,
  updated_at
)
VALUES (%s, %s, %s, now())
ON CONFLICT (category_id, generated_at) DO UPDATE SET
  feed_compact = EXCLUDED.feed_compact,
  updated_at = now();
"""


def upsert_feeds(cur, rows: List[Dict[str, Any]]) -> int:
    params: List[Tuple[Any, ...]] = []
    for r in rows:
        cid = r.get("category_id")
        gen_at = parse_timestamptz(r.get("generated_at"))
        feed = r.get("feed_compact")
        if cid is None or not gen_at or feed is None:
            continue
        params.append((int(cid), gen_at, str(feed)))
    if params:
        execute_batch(cur, UPSERT_FEEDS_SQL, params, page_size=1000)
    return len(params)


# ==========================================================
# Main
# ==========================================================
def main() -> int:
    print("[import] Using files:")
    print(f"  - {FINAL_CATEGORIES_FILE}")
    print(f"  - {FINAL_EVENTS_FILE}")
    print(f"  - {FINAL_CATEGORY_FEED_FILE}")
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
            # 1) Categories first (FK dependency for feed table)
            cat_rows = list(read_jsonl(FINAL_CATEGORIES_FILE))
            n1 = upsert_categories(cur, cat_rows)
            conn.commit()
            print(f"[import] Upserted categories: {n1}")

            # 2) Events
            ev_rows = list(read_jsonl(FINAL_EVENTS_FILE))
            n2 = upsert_events(cur, ev_rows)
            conn.commit()
            print(f"[import] Upserted events: {n2}")

            # 3) Category feed rows
            feed_rows = list(read_jsonl(FINAL_CATEGORY_FEED_FILE))
            n3 = upsert_feeds(cur, feed_rows)
            conn.commit()
            print(f"[import] Upserted category_feed rows: {n3}")

        return 0
    finally:
        conn.close()


if __name__ == "__main__":
    raise SystemExit(main())
