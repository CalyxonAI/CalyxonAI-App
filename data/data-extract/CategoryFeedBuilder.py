#!/usr/bin/env python3
"""CategoryFeedBuilder.py

Builds events.jsonl from AI-enriched events.

This script makes NO OpenAI calls.

Inputs
------
- Data/events_ai_enriched.jsonl (output of AI_pipeline.py with --skip-categorization)

Outputs
-------
1) events.jsonl
   One record per event with AI enrichment payload (JSON-friendly; Postgres COPY-ready).

"""

from __future__ import annotations

import argparse
import json
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from json import JSONDecoder
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple





def _now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def read_jsonl_robust(path: Path) -> Iterable[Dict[str, Any]]:
    """Tolerant JSONL reader that also handles occasional concatenated JSON objects."""
    dec = JSONDecoder()
    with path.open("r", encoding="utf-8", errors="ignore") as f:
        for line in f:
            s = line.strip()
            if not s:
                continue

            # Fast path
            try:
                obj = json.loads(s)
                if isinstance(obj, dict):
                    yield obj
                continue
            except json.JSONDecodeError:
                pass

            # Slow path: decode multiple JSON objects if concatenated
            idx = 0
            n = len(s)
            while idx < n:
                while idx < n and s[idx].isspace():
                    idx += 1
                if idx >= n:
                    break
                try:
                    obj, end = dec.raw_decode(s, idx)
                    if isinstance(obj, dict):
                        yield obj
                    idx = end
                except json.JSONDecodeError:
                    break


def write_jsonl(path: Path, rows: Iterable[Dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")


def parse_iso_datetime(value: Any) -> Optional[datetime]:
    if value is None:
        return None
    s = str(value).strip()
    if not s:
        return None
    try:
        if s.endswith("Z"):
            s = s[:-1] + "+00:00"
        dt = datetime.fromisoformat(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except Exception:
        return None





def safe_float(x: Any, default: float = 0.0) -> float:
    try:
        v = float(x)
        if v != v:  # NaN
            return default
        return v
    except Exception:
        return default





def event_to_db_row(ev: Dict[str, Any]) -> Dict[str, Any]:
    contact = ev.get("contact") if isinstance(ev.get("contact"), dict) else {}
    ai_cat = ev.get("ai_category") if isinstance(ev.get("ai_category"), dict) else {}

    # Prefer the already-flattened fields written by AI_pipeline.py, but fall back safely.
    primary_id = ev.get("ai_primary_category_id") or ai_cat.get("primary_category_id")
    secondary_ids = ev.get("ai_secondary_category_ids") or ai_cat.get("secondary_category_ids") or []

    return {
        "event_id": ev.get("event_id"),
        "opportunity_flag": ev.get("opportunity_flag"),
        "source": ev.get("source") or ev.get("source_name"),
        "title": ev.get("title_text") or ev.get("title_raw"),
        "url": ev.get("link") or ev.get("url"),
        "published_at": ev.get("published_at"),
        "ingested_at": ev.get("ingested_at"),
        "author_name": contact.get("author_name"),
        "author_url": contact.get("author_url"),
        "summary_text": ev.get("summary_text"),
        "summary_html": ev.get("summary_html"),
        "body_text": ev.get("body_text"),
        "ai_primary_category_id": int(primary_id) if primary_id is not None else None,
        "ai_secondary_category_ids": [int(x) for x in secondary_ids] if isinstance(secondary_ids, list) else [],
        "ai_category_confidence": safe_float(ev.get("ai_category_confidence") or ai_cat.get("confidence"), 0.0),
        "ai_category_reasoning": ai_cat.get("reasoning"),
        "ai_category": ai_cat,
        "ai_enrichment": ev.get("ai_enrichment"),
    }








def main() -> int:
    ap = argparse.ArgumentParser(description="Build events.jsonl for PostgreSQL ingestion")
    ap.add_argument("--input", default="", help="Input events JSONL. Default: ./Data/events_ai_enriched.jsonl")
    args = ap.parse_args()

    script_dir = Path(__file__).resolve().parent
    data_dir = script_dir / "Data"
    data_dir.mkdir(parents=True, exist_ok=True)

    in_path = Path(args.input) if args.input else (data_dir / "events_ai_enriched.jsonl")
    if not in_path.exists():
        print(f"[CategoryFeedBuilder] ERROR: input not found: {in_path}")
        return 2

    # Read all events
    events: List[Dict[str, Any]] = list(read_jsonl_robust(in_path))

    # Build DB-ready events rows
    event_rows = [event_to_db_row(ev) for ev in events]

    out_events = data_dir / "Final_events.jsonl"

    write_jsonl(out_events, event_rows)

    print(f"[CategoryFeedBuilder] Input:  {in_path}")
    print(f"[CategoryFeedBuilder] Wrote:  {out_events} ({len(event_rows)} rows)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
