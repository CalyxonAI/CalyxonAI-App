#!/usr/bin/env python3
"""CategoryFeedBuilder.py

Legacy filename; current behavior builds **Opportunity** outputs (client UI terminology).

This script makes NO OpenAI calls.

Inputs
------
- Data/events_ai_enriched.jsonl (output of AI_pipeline.py)
- Data/opportunity_master.json (preferred) OR Data/category_master.json (legacy)

Outputs (exactly three JSONL files, written under Data/)
-------------------------------------------------------
1) events.jsonl
   One record per event with Opportunity naming + AI enrichment payload (JSON-friendly; Postgres COPY-ready).

2) opportunities.jsonl
   Opportunity details (master) exported as JSONL.

3) opportunity_feed_compact.jsonl
   One record per opportunity:
     {"opportunity_id": <int>, "generated_at": <iso>, "feed_compact": "event_id:score;event_id:score;..."}

Scoring / ordering for opportunity_feed_compact
-----------------------------------------------
- Primary match score = ai_opportunity.confidence (0..1)
- Secondary match score = ai_opportunity.secondary_relevance[secondary_opportunity_id] (0..1)
  (computed in AI_pipeline.py via embedding similarity; no extra OpenAI calls)
- Order: primary first, then secondary
- Within primary: score desc
- Within secondary: score desc
- Tie-breaker: published_at desc, then event_id
- Keep at most 20 items per opportunity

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


DEFAULT_MASTER_FILENAME = "opportunity_master.json"
LEGACY_MASTER_FILENAME = "category_master.json"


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


@dataclass
class Opportunity:
    opportunity_id: int
    opportunity_name: str
    opportunity_description: str = ""


def load_opportunity_master(path: Path) -> List[Opportunity]:
    data = json.loads(path.read_text(encoding="utf-8"))
    items = (
        data.get("opportunities")
        or data.get("Opportunities")
        or data.get("categories")
        or data.get("Categories")
        or data
    )
    out: List[Opportunity] = []
    if isinstance(items, list):
        for c in items:
            oid = int(c.get("opportunity_id") or c.get("category_id") or c.get("id"))
            name = str(c.get("opportunity_name") or c.get("category_name") or c.get("name") or "").strip()
            desc = str(
                c.get("opportunity_description")
                or c.get("category_description")
                or c.get("description")
                or ""
            ).strip()
            out.append(Opportunity(opportunity_id=oid, opportunity_name=name, opportunity_description=desc))
    else:
        raise ValueError("Opportunity master format not recognized (expected a list under 'opportunities'/'categories').")
    return out


def safe_float(x: Any, default: float = 0.0) -> float:
    try:
        v = float(x)
        if v != v:  # NaN
            return default
        return v
    except Exception:
        return default


def fmt_score(score: float, decimals: int = 3) -> str:
    # Stable compact formatting for feed strings
    score = max(0.0, min(1.0, float(score)))
    return f"{score:.{decimals}f}".rstrip("0").rstrip(".") if decimals > 0 else str(int(round(score)))


def event_to_db_row(ev: Dict[str, Any]) -> Dict[str, Any]:
    contact = ev.get("contact") if isinstance(ev.get("contact"), dict) else {}
    ai_opp = ev.get("ai_opportunity") if isinstance(ev.get("ai_opportunity"), dict) else {}

    # Prefer the already-flattened fields written by AI_pipeline.py, but fall back safely.
    primary_id = ev.get("ai_primary_opportunity_id") or ai_opp.get("primary_opportunity_id")
    secondary_ids = ev.get("ai_secondary_opportunity_ids") or ai_opp.get("secondary_opportunity_ids") or []

    return {
        "event_id": ev.get("event_id"),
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
        "ai_primary_opportunity_id": int(primary_id) if primary_id is not None else None,
        "ai_secondary_opportunity_ids": [int(x) for x in secondary_ids] if isinstance(secondary_ids, list) else [],
        "ai_opportunity_confidence": safe_float(ev.get("ai_opportunity_confidence") or ai_opp.get("confidence"), 0.0),
        "ai_opportunity_reasoning": ai_opp.get("reasoning"),
        "ai_opportunity": ai_opp,
        "ai_enrichment": ev.get("ai_enrichment"),
    }


def build_opportunity_feeds(
    events: List[Dict[str, Any]],
    top_n: int,
    decimals: int,
) -> List[Dict[str, Any]]:
    """Build compact feeds per opportunity.

    Returns JSONL rows: {opportunity_id, generated_at, feed_compact}
    """
    now_iso = _now_iso()

    # opportunity_id -> list of (role_priority, -score, -published_ts, event_id, score)
    buckets: Dict[int, List[Tuple[int, float, float, str, float]]] = {}

    for ev in events:
        eid = str(ev.get("event_id") or "").strip()
        if not eid:
            continue

        published_dt = parse_iso_datetime(ev.get("published_at"))
        published_ts = published_dt.timestamp() if published_dt else 0.0

        ai_opp = ev.get("ai_opportunity") if isinstance(ev.get("ai_opportunity"), dict) else {}
        primary_id = ai_opp.get("primary_opportunity_id")
        primary_conf = safe_float(ai_opp.get("confidence"), 0.0)

        # secondary relevance stored as string keys
        sec_rel = ai_opp.get("secondary_relevance")
        sec_rel_map: Dict[int, float] = {}
        if isinstance(sec_rel, dict):
            for k, v in sec_rel.items():
                try:
                    sec_rel_map[int(k)] = safe_float(v, 0.0)
                except Exception:
                    continue

        # Primary assignment
        if primary_id is not None:
            try:
                oid = int(primary_id)
                buckets.setdefault(oid, []).append((0, -primary_conf, -published_ts, eid, primary_conf))
            except Exception:
                pass

        # Secondary assignments
        sec_ids = ai_opp.get("secondary_opportunity_ids") or []
        if isinstance(sec_ids, list):
            for x in sec_ids:
                try:
                    oid = int(x)
                except Exception:
                    continue
                if primary_id is not None and str(oid) == str(primary_id):
                    continue
                score = sec_rel_map.get(oid, 0.0)
                buckets.setdefault(oid, []).append((1, -score, -published_ts, eid, score))

    out_rows: List[Dict[str, Any]] = []
    for oid, items in buckets.items():
        # de-dupe event_ids within an opportunity (keep best role/score)
        best: Dict[str, Tuple[int, float, float, str, float]] = {}
        for t in items:
            _, _, _, eid, score = t
            prev = best.get(eid)
            if prev is None or t < prev:  # since tuple sorts with role_priority first
                best[eid] = t

        ranked = sorted(best.values())[: max(1, int(top_n))]
        tokens = [f"{eid}:{fmt_score(score, decimals)}" for _, _, _, eid, score in ranked]
        out_rows.append(
            {
                "opportunity_id": oid,
                "generated_at": now_iso,
                "feed_compact": ";".join(tokens),
            }
        )

    # Stable ordering by opportunity_id
    out_rows.sort(key=lambda r: int(r["opportunity_id"]))
    return out_rows


def main() -> int:
    ap = argparse.ArgumentParser(description="Build Opportunity JSONL outputs for PostgreSQL ingestion + UI feeds")
    ap.add_argument("--input", default="", help="Input events JSONL. Default: ./Data/events_ai_enriched.jsonl")
    ap.add_argument(
        "--opportunity-master",
        default="",
        help=(
            "Opportunity master JSON path. Default: ./Data/opportunity_master.json (or legacy category_master.json)."
        ),
    )
    ap.add_argument("--top", type=int, default=20, help="Max events per opportunity feed (default 20).")
    ap.add_argument("--decimals", type=int, default=3, help="Score decimal places in feed_compact (default 3).")
    args = ap.parse_args()

    script_dir = Path(__file__).resolve().parent
    data_dir = script_dir / "Data"
    data_dir.mkdir(parents=True, exist_ok=True)

    in_path = Path(args.input) if args.input else (data_dir / "events_ai_enriched.jsonl")
    if not in_path.exists():
        print(f"[CategoryFeedBuilder] ERROR: input not found: {in_path}")
        return 2

    # Resolve opportunity master path
    if args.opportunity_master:
        master_path = Path(args.opportunity_master)
    else:
        p1 = data_dir / DEFAULT_MASTER_FILENAME
        p2 = data_dir / LEGACY_MASTER_FILENAME
        master_path = p1 if p1.exists() else p2

    opportunities: List[Opportunity] = []
    if master_path.exists():
        opportunities = load_opportunity_master(master_path)
    else:
        print(f"[CategoryFeedBuilder] WARNING: opportunity master not found: {master_path}. Exporting derived IDs only.")

    # Read all events (we need to build feeds by grouping)
    events: List[Dict[str, Any]] = list(read_jsonl_robust(in_path))

    # Build DB-ready events rows
    event_rows = [event_to_db_row(ev) for ev in events]

    # Build opportunities rows (if master exists); else derive from event content
    opp_rows: List[Dict[str, Any]] = []
    if opportunities:
        for o in opportunities:
            opp_rows.append(
                {
                    "opportunity_id": o.opportunity_id,
                    "opportunity_name": o.opportunity_name,
                    "opportunity_desc": o.opportunity_description,
                }
            )
    else:
        seen: set[int] = set()
        for ev in events:
            ai_opp = ev.get("ai_opportunity") if isinstance(ev.get("ai_opportunity"), dict) else {}
            pid = ai_opp.get("primary_opportunity_id")
            if pid is not None:
                try:
                    seen.add(int(pid))
                except Exception:
                    pass
            sec = ai_opp.get("secondary_opportunity_ids") or []
            if isinstance(sec, list):
                for x in sec:
                    try:
                        seen.add(int(x))
                    except Exception:
                        continue
        for oid in sorted(seen):
            opp_rows.append({"opportunity_id": oid, "opportunity_name": f"Opportunity {oid}", "opportunity_desc": ""})

    # Build opportunity feeds
    feed_rows = build_opportunity_feeds(events, top_n=int(args.top), decimals=int(args.decimals))

    out_events = data_dir / "events.jsonl"
    out_opps = data_dir / "opportunities.jsonl"
    out_feeds = data_dir / "opportunity_feed_compact.jsonl"

    write_jsonl(out_events, event_rows)
    write_jsonl(out_opps, opp_rows)
    write_jsonl(out_feeds, feed_rows)

    print(f"[CategoryFeedBuilder] Input:  {in_path}")
    print(f"[CategoryFeedBuilder] Wrote:  {out_events} ({len(event_rows)} rows)")
    print(f"[CategoryFeedBuilder] Wrote:  {out_opps} ({len(opp_rows)} rows)")
    print(f"[CategoryFeedBuilder] Wrote:  {out_feeds} ({len(feed_rows)} rows)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
