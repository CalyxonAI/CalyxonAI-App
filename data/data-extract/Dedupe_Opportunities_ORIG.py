#!/usr/bin/env python3
"""
Deduplicate opportunities by Event ID (pipe-delimited) and write winners to opportunities_unique.

Rules
-----
- Primary dedupe key: each event_id token extracted from opportunities_events_centric.event_ids
  where event_ids is a TEXT field containing one or more IDs joined by '|'
- For any given event_id: keep the opportunity with highest confidence
- Deterministic tie-breakers (in order):
  1) higher confidence
  2) newer time_found
  3) lexicographically smaller opportunity_id (UUID string)

Notes
-----
- event_ids is treated as pipe-delimited ONLY, e.g. "ev1|ev2|ev3"
- A single opportunity row may reference multiple event_ids; it competes in each event_id group.
  If the same row wins multiple event_id groups, it is inserted only once into the target table.

Environment Variables (expected)
--------------------------------
DB_HOST, DB_PORT, DB_USER, DB_PASSWORD, DB_NAME, DB_SCHEMA (optional, default "public")

Optional CLI
------------
--truncate-target   : TRUNCATE opportunities_unique before writing
--dry-run           : do not write; only print counts
"""

from __future__ import annotations

import argparse
import os
import sys
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

try:
    import psycopg2
    from psycopg2.extras import RealDictCursor, execute_values
except Exception:
    psycopg2 = None


def _require_env(name: str) -> str:
    v = os.getenv(name)
    if not v:
        raise RuntimeError(f"Missing required env var: {name}")
    return v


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
                event_url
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
                event_url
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
                event_url = EXCLUDED.event_url
        """

        values = [
            (
                r["opportunity_id"],
                r["title"],
                r.get("summary"),
                r.get("reason"),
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


def dedupe_by_event_id_pipe_only(rows: List[Dict[str, Any]]) -> Tuple[List[Dict[str, Any]], Dict[str, str]]:
    """
    Returns:
      - unique winner rows (deduped across event_ids)
      - mapping: event_id -> winning opportunity_id
    """
    winners: Dict[str, Dict[str, Any]] = {}

    for r in rows:
        opp_id = str(r["opportunity_id"])
        conf = float(r.get("confidence") or 0.0)
        tf = _parse_time_found(r.get("time_found"))
        ev_ids = _parse_event_ids_pipe_only(r.get("event_ids"))

        # If event_ids is blank, we cannot group by event_id. Keep it isolated by its own surrogate key.
        if not ev_ids:
            ev_ids = [f"__NO_EVENT_ID__::{opp_id}"]

        for ev in ev_ids:
            cur = winners.get(ev)
            if cur is None:
                winners[ev] = r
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
                winners[ev] = r

    unique_by_opp: Dict[str, Dict[str, Any]] = {}
    event_to_opp: Dict[str, str] = {}

    for ev, r in winners.items():
        oid = str(r["opportunity_id"])
        unique_by_opp[oid] = r
        if not ev.startswith("__NO_EVENT_ID__::"):
            event_to_opp[ev] = oid

    unique_rows = list(unique_by_opp.values())

    # Stable output order (optional but useful)
    unique_rows.sort(
        key=lambda x: (
            -(float(x.get("confidence") or 0.0)),
            _parse_time_found(x.get("time_found")),
            str(x["opportunity_id"]),
        ),
        reverse=False,
    )

    return unique_rows, event_to_opp


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--truncate-target", action="store_true", help="TRUNCATE opportunities_unique before insert")
    ap.add_argument("--dry-run", action="store_true", help="Do not write to DB; only print counts")
    args = ap.parse_args()

    host = _require_env("DB_HOST")
    port = int(os.getenv("DB_PORT", "5432"))
    user = _require_env("DB_USER")
    password = _require_env("DB_PASSWORD")
    dbname = _require_env("DB_NAME")
    schema = os.getenv("DB_SCHEMA", "public")

    db = DatabaseManager(host, port, user, password, dbname, schema=schema)
    try:
        rows = db.fetch_all_opportunities()
        unique_rows, event_map = dedupe_by_event_id_pipe_only(rows)

        print(f"[Deduper] Read rows: {len(rows)} from {schema}.opportunities_events_centric")
        print(f"[Deduper] Unique winners: {len(unique_rows)} candidates for {schema}.opportunities_unique")
        print(f"[Deduper] Distinct event IDs with winners: {len(event_map)}")

        if args.dry_run:
            print("[Deduper] Dry-run enabled; no DB writes performed.")
            return 0

        if args.truncate_target:
            print(f"[Deduper] Truncating {schema}.opportunities_unique ...")
            db.truncate_unique()

        inserted = db.upsert_unique(unique_rows)
        db.commit()
        print(f"[Deduper] Upserted rows into {schema}.opportunities_unique: {inserted}")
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
