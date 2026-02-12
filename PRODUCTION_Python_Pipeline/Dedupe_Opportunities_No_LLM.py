#!/usr/bin/env python3
"""
Deduplicate opportunities by Event ID (pipe-delimited) and write winners to opportunities_unique.

UPDATED RULE (per your latest requirement)
------------------------------------------
- Dedupe key is the COMPLETE SET of event IDs found in event_ids (pipe-delimited).
- If the complete set repeats with different opportunities, keep ONE best one:
  1) higher confidence
  2) newer time_found
  3) lexicographically smaller opportunity_id (UUID string)

Notes
-----
- event_ids is treated as pipe-delimited ONLY, e.g. "ev1|ev2|ev3"
- The dedupe key is normalized as a set: tokens are trimmed, de-duped, sorted, and re-joined with '|'
  so "b|a|a" and "a|b" are treated as the same set.

Database Configuration
----------------------
Connection details are read from "Database_Connection.csv" in the same directory.
The CSV must have columns: DB_HOST, DB_PORT, DB_USER, DB_PASSWORD, DB_NAME, DB_SCHEMA

Optional CLI
------------
--truncate-target   : TRUNCATE opportunities_unique before writing
--dry-run           : do not write; only print counts
"""

from __future__ import annotations

import argparse
import csv
import os
import sys
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

try:
    import psycopg2
    from psycopg2.extras import RealDictCursor, execute_values
except Exception:
    psycopg2 = None


def _read_database_config(filepath: str) -> Dict[str, str]:
    """
    Read database configuration from CSV file.

    CSV file should have columns: DB_HOST, DB_PORT, DB_USER, DB_PASSWORD, DB_NAME, DB_SCHEMA
    Returns a dictionary with connection parameters.
    """
    if not os.path.isfile(filepath):
        raise FileNotFoundError(f"Database config file not found: {filepath}")

    with open(filepath, "r", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        if reader.fieldnames is None:
            raise ValueError("Database config file is empty or has no headers")

        # Get the first row as config
        config_row = next(reader, None)
        if config_row is None:
            raise ValueError("Database config file has no data rows")

    # Validate required fields
    required_fields = ["DB_HOST", "DB_PORT", "DB_USER", "DB_PASSWORD", "DB_NAME"]
    for field in required_fields:
        if field not in config_row or not config_row[field]:
            raise ValueError(f"Missing or empty required field in database config: {field}")

    # Return config with defaults
    config = {
        "DB_HOST": config_row["DB_HOST"].strip(),
        "DB_PORT": config_row["DB_PORT"].strip(),
        "DB_USER": config_row["DB_USER"].strip(),
        "DB_PASSWORD": config_row["DB_PASSWORD"].strip(),
        "DB_NAME": config_row["DB_NAME"].strip(),
        "DB_SCHEMA": config_row.get("DB_SCHEMA", "public").strip() or "public",
    }

    return config


def _parse_event_ids_pipe_only(event_ids_text: Optional[str]) -> List[str]:
    """
    Parse event_ids from a TEXT column where multiple IDs are joined ONLY by '|'.
    Example: "id1|id2|id3"

    Returns a de-duplicated list of tokens preserving first-seen order.
    """
    s = (event_ids_text or "").strip()
    if not s:
        return []

    parts = [p.strip() for p in s.split("|")]
    parts = [p for p in parts if p]  # drop empty tokens

    # Preserve order but unique
    seen = set()
    out: List[str] = []
    for p in parts:
        if p not in seen:
            seen.add(p)
            out.append(p)
    return out


def _normalize_event_ids_set(event_ids_text: Optional[str]) -> str:
    """
    Normalize event_ids as a SET so equivalent sets match deterministically.

    - Split on '|'
    - Trim whitespace
    - Drop empty tokens
    - De-duplicate tokens
    - Sort tokens (order-independent set semantics)
    - Re-join with '|'
    """
    toks = _parse_event_ids_pipe_only(event_ids_text)
    if not toks:
        return ""
    return "|".join(sorted(set(toks)))


def _parse_time_found(v: Any) -> datetime:
    """
    Normalize time_found for deterministic comparisons.
    If missing/unparseable: use epoch (1970-01-01 UTC).
    """
    if v is None:
        return datetime(1970, 1, 1, tzinfo=timezone.utc)

    if isinstance(v, datetime):
        return v if v.tzinfo else v.replace(tzinfo=timezone.utc)

    if isinstance(v, str):
        s = v.strip()
        if not s:
            return datetime(1970, 1, 1, tzinfo=timezone.utc)
        if s.endswith("Z"):
            s = s[:-1] + "+00:00"
        try:
            dt = datetime.fromisoformat(s)
            return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
        except Exception:
            return datetime(1970, 1, 1, tzinfo=timezone.utc)

    return datetime(1970, 1, 1, tzinfo=timezone.utc)


class DatabaseManager:
    def __init__(self, host: str, port: int, user: str, password: str, database: str, schema: str = "public"):
        if psycopg2 is None:
            raise RuntimeError("psycopg2 is not installed. Install with: pip install psycopg2-binary")

        self.schema = (schema or "public").strip()
        self.conn = psycopg2.connect(host=host, port=port, user=user, password=password, database=database)
        self.conn.autocommit = False
        self._set_search_path()

    def _set_search_path(self) -> None:
        try:
            with self.conn.cursor() as cur:
                cur.execute(f"SET search_path TO {self.schema}")
        except Exception:
            pass

    def fetch_all_opportunities(self) -> List[Dict[str, Any]]:
        q = f"""
            SELECT
                opportunity_id,
                title,
                summary,
                reason,
                who_to_contact,
                suggested_outreach_angle,
                categories,
                time_found,
                confidence,
                tags,
                target_company,
                sources,
                event_ids,
                event_titles,
                event_url,
                bd_weeks
            FROM {self.schema}.opportunities_events_centric
        """
        with self.conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(q)
            return cur.fetchall()

    def truncate_unique(self) -> None:
        q = f"TRUNCATE TABLE {self.schema}.opportunities_unique"
        with self.conn.cursor() as cur:
            cur.execute(q)

    def upsert_unique(self, rows: List[Dict[str, Any]]) -> int:
        if not rows:
            return 0

        q = f"""
            INSERT INTO {self.schema}.opportunities_unique (
                opportunity_id,
                title,
                summary,
                reason,
                who_to_contact,
                suggested_outreach_angle,
                categories,
                time_found,
                confidence,
                tags,
                target_company,
                sources,
                event_ids,
                event_titles,
                event_url,
                bd_weeks
            )
            VALUES %s
            ON CONFLICT (opportunity_id) DO UPDATE SET
                title = EXCLUDED.title,
                summary = EXCLUDED.summary,
                reason = EXCLUDED.reason,
                who_to_contact = EXCLUDED.who_to_contact,
                suggested_outreach_angle = EXCLUDED.suggested_outreach_angle,
                categories = EXCLUDED.categories,
                time_found = EXCLUDED.time_found,
                confidence = EXCLUDED.confidence,
                tags = EXCLUDED.tags,
                target_company = EXCLUDED.target_company,
                sources = EXCLUDED.sources,
                event_ids = EXCLUDED.event_ids,
                event_titles = EXCLUDED.event_titles,
                event_url = EXCLUDED.event_url,
                bd_weeks = EXCLUDED.bd_weeks
        """

        values = [
            (
                r["opportunity_id"],
                r["title"],
                r.get("summary"),
                r.get("reason").replace("_", " ") if isinstance(r.get("reason"), str) else r.get("reason"),
                r.get("who_to_contact"),
                r.get("suggested_outreach_angle"),
                r.get("categories"),
                r.get("time_found"),
                r.get("confidence"),
                r.get("tags"),
                r.get("target_company"),
                r.get("sources"),
                r.get("event_ids"),
                r.get("event_titles"),
                r.get("event_url"),
                r.get("bd_weeks"),
            )
            for r in rows
        ]

        with self.conn.cursor() as cur:
            execute_values(cur, q, values, page_size=1000)

        return len(rows)

    def commit(self) -> None:
        self.conn.commit()

    def rollback(self) -> None:
        self.conn.rollback()

    def close(self) -> None:
        try:
            self.conn.close()
        except Exception:
            pass


def dedupe_by_full_event_ids_set(rows: List[Dict[str, Any]]) -> Tuple[List[Dict[str, Any]], Dict[str, str]]:
    """
    Returns:
      - unique winner rows (deduped by COMPLETE normalized set of event_ids)
      - mapping: normalized_event_ids_set -> winning opportunity_id
    """
    winners: Dict[str, Dict[str, Any]] = {}

    for r in rows:
        opp_id = str(r["opportunity_id"])
        conf = float(r.get("confidence") or 0.0)
        tf = _parse_time_found(r.get("time_found"))

        key = _normalize_event_ids_set(r.get("event_ids"))

        # If event_ids is blank, keep it isolated by its own surrogate key (no dedupe possible)
        if not key:
            key = f"__NO_EVENT_IDS_SET__::{opp_id}"

        cur = winners.get(key)
        if cur is None:
            winners[key] = r
            continue

        cur_conf = float(cur.get("confidence") or 0.0)
        cur_tf = _parse_time_found(cur.get("time_found"))
        cur_opp = str(cur["opportunity_id"])

        better = False
        if conf > cur_conf:
            better = True
        elif conf == cur_conf:
            if tf > cur_tf:
                better = True
            elif tf == cur_tf:
                if opp_id < cur_opp:
                    better = True

        if better:
            winners[key] = r

    unique_rows = list(winners.values())

    # Stable output order (optional but useful)
    unique_rows.sort(
        key=lambda x: (
            -(float(x.get("confidence") or 0.0)),
            _parse_time_found(x.get("time_found")),
            str(x["opportunity_id"]),
        ),
        reverse=False,
    )

    key_to_opp: Dict[str, str] = {k: str(v["opportunity_id"]) for k, v in winners.items()}
    return unique_rows, key_to_opp


def main() -> int:
    print("[Deduper] Starting dedupe job...")

    ap = argparse.ArgumentParser()
    ap.add_argument("--truncate-target", action="store_true", help="TRUNCATE opportunities_unique before insert")
    ap.add_argument("--dry-run", action="store_true", help="Do not write to DB; only print counts")
    args = ap.parse_args()

    script_dir = os.path.dirname(os.path.abspath(__file__))
    config_file = os.path.join(script_dir, "Database_Connection.csv")

    try:
        config = _read_database_config(config_file)
    except Exception as e:
        print(f"[Deduper] ERROR reading database config: {e}", file=sys.stderr)
        return 1

    host = config["DB_HOST"]
    port = int(config["DB_PORT"])
    user = config["DB_USER"]
    password = config["DB_PASSWORD"]
    dbname = config["DB_NAME"]
    schema = config["DB_SCHEMA"]

    print(f"[Deduper] Connecting to DB host={host} port={port} db={dbname} schema={schema} user={user} ...")
    db = DatabaseManager(host, port, user, password, dbname, schema=schema)
    print(f"[Deduper] Connected to DB: host={host} port={port} db={dbname} schema={schema} user={user}")

    try:
        print(f"[Deduper] Fetching opportunities from {schema}.opportunities_events_centric ...")
        rows = db.fetch_all_opportunities()
        print(f"[Deduper] Fetched opportunities: {len(rows)}")

        unique_rows, set_map = dedupe_by_full_event_ids_set(rows)

        print(f"[Deduper] Read rows: {len(rows)} from {schema}.opportunities_events_centric")
        print(f"[Deduper] Unique winners: {len(unique_rows)} candidates for {schema}.opportunities_unique")
        print(f"[Deduper] Distinct event-id SET keys with winners: {len(set_map)}")

        if args.dry_run:
            print("[Deduper] Dry-run enabled; no DB writes performed.")
            return 0

        if args.truncate_target:
            print(f"[Deduper] Truncating {schema}.opportunities_unique ...")
            db.truncate_unique()
            print(f"[Deduper] Truncate complete.")

        print(f"[Deduper] Upserting {len(unique_rows)} rows into {schema}.opportunities_unique ...")
        inserted = db.upsert_unique(unique_rows)

        print("[Deduper] Committing transaction ...")
        db.commit()

        print("[Deduper] Done.")
        return 0

    except Exception as e:
        try:
            db.rollback()
        except Exception:
            pass
        print(f"[Deduper] ERROR: {e}", file=sys.stderr)
        return 1
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())

