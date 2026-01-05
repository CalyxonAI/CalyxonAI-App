#!/usr/bin/env python3
"""
pg_upsert_import.py
UPSERT Final_events, Final_opportunities, Final_opportunity_feed from JSONL exports.

Usage example:
  python Import_PostGreSQL.py \
    --host "<HOST>" --port 5432 --db "<DBNAME>" --user "<USER>" --password "<PASS>" \
    --events "./Data/Final_events.jsonl" \
    --opportunities "./Data/Final_opportunities.jsonl" \
    --feeds "./Data/Final_opportunity_feed.jsonl" \
    --sslmode require

You can also omit --password and set PGPASSWORD env var.
"""

from __future__ import annotations

import argparse
import json
import os
from typing import Any, Dict, Iterable, List, Optional, Tuple

import psycopg2
import psycopg2.extras
from psycopg2.extras import execute_batch, Json
from dateutil import parser as dtparser


def parse_timestamptz(value: Any) -> Optional[str]:
    """
    Accepts ISO string or None. Returns ISO string normalized or None.
    Psycopg2 can handle ISO strings for TIMESTAMPTZ.
    """
    if value is None or value == "":
        return None
    if isinstance(value, str):
        # Normalize; keep timezone if present. If missing tz, dateutil assumes naive;
        # we keep it as-is and let Postgres interpret.
        try:
            dt = dtparser.isoparse(value)
            return dt.isoformat()
        except Exception:
            return value
    return str(value)


def read_jsonl(path: str) -> Iterable[Dict[str, Any]]:
    with open(path, "r", encoding="utf-8") as f:
        for line_no, line in enumerate(f, start=1):
            line = line.strip()
            if not line:
                continue
            try:
                yield json.loads(line)
            except json.JSONDecodeError as e:
                raise RuntimeError(f"Invalid JSON at {path}:{line_no}: {e}") from e


def chunked(iterable: Iterable[Any], size: int) -> Iterable[List[Any]]:
    buf: List[Any] = []
    for item in iterable:
        buf.append(item)
        if len(buf) >= size:
            yield buf
            buf = []
    if buf:
        yield buf


def connect_pg(args: argparse.Namespace):
    password = args.password or os.environ.get("PGPASSWORD", "")
    conn = psycopg2.connect(
        host=args.host,
        port=args.port,
        dbname=args.db,
        user=args.user,
        password=password,
        sslmode=args.sslmode,
        connect_timeout=args.connect_timeout,
    )
    conn.autocommit = False
    return conn


# ---------------------------
# UPSERT: Final_Opportunities
# ---------------------------
UPSERT_OPPORTUNITIES_SQL = """
INSERT INTO final_opportunities (
  opportunity_id,
  opportunity_name,
  opportunity_desc,
  updated_at
)
VALUES (%s, %s, %s, now())
ON CONFLICT (opportunity_id) DO UPDATE SET
  opportunity_name = EXCLUDED.opportunity_name,
  opportunity_desc = EXCLUDED.opportunity_desc,
  updated_at = now();
"""


def upsert_opportunities(cur, rows: List[Dict[str, Any]]):
    params: List[Tuple[Any, ...]] = []
    for r in rows:
        opp_id = r.get("opportunity_id")
        name = r.get("opportunity_name")
        desc = r.get("opportunity_desc")
        if opp_id is None:
            continue
        params.append((opp_id, name, desc))
    if params:
        execute_batch(cur, UPSERT_OPPORTUNITIES_SQL, params, page_size=1000)


# ----------------------
# UPSERT: Final_Events
# ----------------------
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
  ai_primary_opportunity_id,
  ai_secondary_opportunity_ids,
  ai_opportunity_confidence,
  ai_opportunity_reasoning,
  ai_opportunity,
  ai_enrichment,
  updated_at
)
VALUES (
  %s, %s, %s, %s,
  %s, %s,
  %s, %s,
  %s, %s,
  %s,
  %s,
  %s,
  %s,
  %s,
  %s,
  %s,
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
  ai_primary_opportunity_id = EXCLUDED.ai_primary_opportunity_id,
  ai_secondary_opportunity_ids = EXCLUDED.ai_secondary_opportunity_ids,
  ai_opportunity_confidence = EXCLUDED.ai_opportunity_confidence,
  ai_opportunity_reasoning = EXCLUDED.ai_opportunity_reasoning,
  ai_opportunity = EXCLUDED.ai_opportunity,
  ai_enrichment = EXCLUDED.ai_enrichment,
  updated_at = now();
"""


def normalize_int_array(value: Any) -> Optional[List[int]]:
    if value is None:
        return None
    if isinstance(value, list):
        out: List[int] = []
        for x in value:
            if x is None or x == "":
                continue
            out.append(int(x))
        return out
    # if it's a string like "[1,2]"
    if isinstance(value, str):
        s = value.strip()
        if not s:
            return None
        try:
            parsed = json.loads(s)
            if isinstance(parsed, list):
                return [int(x) for x in parsed]
        except Exception:
            pass
    return None


def upsert_events(cur, rows: List[Dict[str, Any]]):
    params: List[Tuple[Any, ...]] = []
    for r in rows:
        event_id = r.get("event_id")
        if not event_id:
            continue

        source = r.get("source") or r.get("source_name")
        title = r.get("title") or r.get("title_text")
        url = r.get("url") or r.get("link")

        published_at = parse_timestamptz(r.get("published_at"))
        ingested_at = parse_timestamptz(r.get("ingested_at"))

        author_name = r.get("author_name")
        author_url = r.get("author_url")

        summary_text = r.get("summary_text")
        summary_html = r.get("summary_html")
        body_text = r.get("body_text")

        ai_primary_opp = r.get("ai_primary_opportunity_id")
        ai_secondary_opps = normalize_int_array(r.get("ai_secondary_opportunity_ids"))
        ai_conf = r.get("ai_opportunity_confidence")
        ai_reason = r.get("ai_opportunity_reasoning")

        # JSONB payloads
        ai_opportunity = r.get("ai_opportunity")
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
                ai_primary_opp,
                ai_secondary_opps,
                ai_conf,
                ai_reason,
                Json(ai_opportunity) if ai_opportunity is not None else None,
                Json(ai_enrichment) if ai_enrichment is not None else None,
            )
        )
    if params:
        execute_batch(cur, UPSERT_EVENTS_SQL, params, page_size=500)


# --------------------------------
# UPSERT: Final_Opportunity_Feed
# --------------------------------
UPSERT_FEEDS_SQL = """
INSERT INTO final_opportunity_feed (
  opportunity_id,
  generated_at,
  feed_compact,
  updated_at
)
VALUES (%s, %s, %s, now())
ON CONFLICT (opportunity_id, generated_at) DO UPDATE SET
  feed_compact = EXCLUDED.feed_compact,
  updated_at = now();
"""


def upsert_feeds(cur, rows: List[Dict[str, Any]]):
    params: List[Tuple[Any, ...]] = []
    for r in rows:
        opp_id = r.get("opportunity_id")
        gen_at = parse_timestamptz(r.get("generated_at"))
        feed = r.get("feed_compact")
        if opp_id is None or not gen_at or feed is None:
            continue
        params.append((opp_id, gen_at, feed))
    if params:
        execute_batch(cur, UPSERT_FEEDS_SQL, params, page_size=1000)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", required=True)
    ap.add_argument("--port", type=int, default=5432)
    ap.add_argument("--db", required=True)
    ap.add_argument("--user", required=True)
    ap.add_argument("--password", default="", help="Or set env var PGPASSWORD.")
    ap.add_argument("--sslmode", default="prefer", help="disable|allow|prefer|required|verify-ca|verify-full")
    ap.add_argument("--connect-timeout", type=int, default=10)

    ap.add_argument("--events", required=True, help="Path to Final_events.jsonl")
    ap.add_argument("--opportunities", required=True, help="Path to Final_opportunities.jsonl")
    ap.add_argument("--feeds", required=True, help="Path to Final_opportunity_feed.jsonl")

    ap.add_argument("--batch-size", type=int, default=500, help="Rows per batch for UPSERT")
    ap.add_argument("--commit-every", type=int, default=5000, help="Commit after this many rows per table")

    args = ap.parse_args()

    conn = connect_pg(args)
    try:
        with conn.cursor() as cur:
            # 1) Opportunities first (FK dependency)
            opp_count = 0
            for batch in chunked(read_jsonl(args.opportunities), args.batch_size):
                upsert_opportunities(cur, batch)
                opp_count += len(batch)
                if opp_count % args.commit_every == 0:
                    conn.commit()
            conn.commit()
            print(f"[import] Upserted opportunities: ~{opp_count}")

            # 2) Events
            ev_count = 0
            for batch in chunked(read_jsonl(args.events), args.batch_size):
                upsert_events(cur, batch)
                ev_count += len(batch)
                if ev_count % args.commit_every == 0:
                    conn.commit()
            conn.commit()
            print(f"[import] Upserted events: ~{ev_count}")

            # 3) Feeds
            feed_count = 0
            for batch in chunked(read_jsonl(args.feeds), args.batch_size):
                upsert_feeds(cur, batch)
                feed_count += len(batch)
                if feed_count % args.commit_every == 0:
                    conn.commit()
            conn.commit()
            print(f"[import] Upserted opportunity feeds: ~{feed_count}")

    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


if __name__ == "__main__":
    main()

