#!/usr/bin/env python3
"""
CategoryFeedBuilder.py (single-output version)

Build per-category ranked feeds WITHOUT creating many files.

Reads:
  ./Data/events_ai.jsonl   (output of EventAICategorizer_OpenAI.py)
  (optionally) ./Data/events_ai_enriched.jsonl if you point --input there

Writes (ONLY TWO FILES, both in Data/):
  ./Data/category_feeds.jsonl   (one line per (event, category) assignment)
  ./Data/feeds_index.json       (top-N pointers per category for UI)

Scoring
-------
category_score =
    confidence_component
  * role_weight
  * recency_weight

confidence_component defaults to ai_category.confidence (0..1).
recency_weight is exponential decay (half-life configurable).

This script makes NO OpenAI calls.
"""

from __future__ import annotations

import argparse
import json
import math
from dataclasses import dataclass
from datetime import datetime, timezone
from json import JSONDecoder
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple


# -----------------------------
# Robust JSONL reader (tolerant)
# -----------------------------

def read_jsonl_robust(path: Path) -> Iterable[Dict[str, Any]]:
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


def clamp(x: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, x))


def exp_decay_weight(age_seconds: float, half_life_seconds: float) -> float:
    if half_life_seconds <= 0:
        return 1.0
    if age_seconds <= 0:
        return 1.0
    return math.pow(0.5, age_seconds / half_life_seconds)


@dataclass
class ScoreConfig:
    role_weight_primary: float
    role_weight_secondary: float
    half_life_seconds: float
    max_age_seconds: float
    min_score: float
    include_secondaries: bool


def build_assignments(ev: Dict[str, Any], cfg: ScoreConfig) -> List[Tuple[int, str]]:
    ai_cat = ev.get("ai_category") or {}
    out: List[Tuple[int, str]] = []

    pid = ai_cat.get("primary_category_id")
    if pid is not None:
        try:
            out.append((int(pid), "primary"))
        except Exception:
            pass

    if cfg.include_secondaries:
        sec = ai_cat.get("secondary_category_ids") or []
        if isinstance(sec, list):
            for x in sec:
                try:
                    cid = int(x)
                    if not any(cid == c for c, _ in out):
                        out.append((cid, "secondary"))
                except Exception:
                    continue

    return out


def compute_score(ev: Dict[str, Any], role: str, cfg: ScoreConfig, now_utc: datetime) -> Tuple[float, float, float]:
    ai_cat = ev.get("ai_category") or {}
    try:
        conf = float(ai_cat.get("confidence", 0.0) or 0.0)
    except Exception:
        conf = 0.0
    conf = clamp(conf, 0.0, 1.0)

    role_weight = cfg.role_weight_primary if role == "primary" else cfg.role_weight_secondary

    published_at = parse_iso_datetime(ev.get("published_at"))
    if published_at is None:
        age_seconds = cfg.max_age_seconds
    else:
        age_seconds = (now_utc - published_at).total_seconds()

    rec_w = exp_decay_weight(age_seconds, cfg.half_life_seconds)
    score = conf * role_weight * rec_w
    return score, conf, rec_w


def compact_event_fields(ev: Dict[str, Any]) -> Dict[str, Any]:
    # Keep UI fields; omit huge raw HTML fields.
    return {
        "event_id": ev.get("event_id"),
        "published_at": ev.get("published_at"),
        "source": ev.get("source") or ev.get("source_name"),
        "title": ev.get("title_text") or ev.get("title_raw"),
        "link": ev.get("link"),
        "summary_text": ev.get("summary_text"),
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="Build single-file category feeds + index from events_ai.jsonl")
    ap.add_argument("--input", default="", help="Input JSONL. Default: ./Data/events_ai.jsonl")
    ap.add_argument("--min-score", type=float, default=0.0, help="Drop assignments with category_score below this.")
    ap.add_argument("--max-age-days", type=int, default=30, help="Ignore events older than this many days.")
    ap.add_argument("--half-life-hours", type=float, default=168.0, help="Recency half-life in hours (default 7 days).")
    ap.add_argument("--primary-weight", type=float, default=1.0, help="Role weight for primary category assignment.")
    ap.add_argument("--secondary-weight", type=float, default=0.6, help="Role weight for secondary category assignment.")
    ap.add_argument("--no-secondaries", action="store_true", help="If set, only assign events to primary category.")
    ap.add_argument("--topn", type=int, default=10, help="How many top events to store per category in feeds_index.json")
    args = ap.parse_args()

    script_dir = Path(__file__).resolve().parent
    data_dir = script_dir / "Data"
    in_path = Path(args.input) if args.input else (data_dir / "events_ai.jsonl")
    if not in_path.exists():
        print(f"[CategoryFeedBuilder] ERROR: input not found: {in_path}")
        return 2

    now_utc = datetime.now(timezone.utc)
    cfg = ScoreConfig(
        role_weight_primary=float(args.primary_weight),
        role_weight_secondary=float(args.secondary_weight),
        half_life_seconds=float(args.half_life_hours) * 3600.0,
        max_age_seconds=float(args.max_age_days) * 86400.0,
        min_score=float(args.min_score),
        include_secondaries=not bool(args.no_secondaries),
    )

    out_feed = data_dir / "category_feeds.jsonl"
    out_index = data_dir / "feeds_index.json"

    # We build:
    # 1) category_feeds.jsonl: all (event, category) assignments above threshold
    # 2) feeds_index.json: for each category, top-N event_ids and scores
    topn = max(1, int(args.topn))

    # category -> list of (score, published_at_str, event_id)
    leaders: Dict[int, List[Tuple[float, str, str]]] = {}

    scanned = 0
    kept_assignments = 0
    dropped_too_old = 0
    dropped_low_score = 0

    with out_feed.open("w", encoding="utf-8") as fout:
        for ev in read_jsonl_robust(in_path):
            scanned += 1

            published_at = parse_iso_datetime(ev.get("published_at"))
            if published_at is not None:
                age_seconds = (now_utc - published_at).total_seconds()
                if age_seconds > cfg.max_age_seconds:
                    dropped_too_old += 1
                    continue

            assignments = build_assignments(ev, cfg)
            if not assignments:
                continue

            pub_str = str(ev.get("published_at") or "")

            for cid, role in assignments:
                score, conf_comp, rec_w = compute_score(ev, role, cfg, now_utc)
                if score < cfg.min_score:
                    dropped_low_score += 1
                    continue

                base = compact_event_fields(ev)
                row = {
                    "category_id": cid,
                    "role": role,
                    "category_score": round(score, 6),
                    "confidence_component": round(conf_comp, 4),
                    "recency_weight": round(rec_w, 4),
                    **base,
                }
                fout.write(json.dumps(row, ensure_ascii=False) + "\n")
                kept_assignments += 1

                eid = str(base.get("event_id") or "")
                if not eid:
                    continue
                leaders.setdefault(cid, []).append((float(score), pub_str, eid))

    # Build top-N per category (sort by score desc, then published_at desc)
    categories_index: Dict[str, Any] = {}
    for cid, items in leaders.items():
        items_sorted = sorted(items, key=lambda t: (-t[0], t[1]))[:topn]
        categories_index[str(cid)] = {
            "count": len(items),
            "top_event_ids": [eid for _s, _p, eid in items_sorted],
            "top_scores": [round(_s, 6) for _s, _p, _eid in items_sorted],
        }

    index = {
        "input": str(in_path),
        "generated_at_utc": now_utc.isoformat(),
        "outputs": {
            "category_feeds_jsonl": str(out_feed),
            "feeds_index_json": str(out_index),
        },
        "config": {
            "min_score": cfg.min_score,
            "max_age_days": args.max_age_days,
            "half_life_hours": args.half_life_hours,
            "primary_weight": cfg.role_weight_primary,
            "secondary_weight": cfg.role_weight_secondary,
            "include_secondaries": cfg.include_secondaries,
            "topn": topn,
        },
        "stats": {
            "events_scanned": scanned,
            "assignments_written": kept_assignments,
            "dropped_too_old": dropped_too_old,
            "dropped_low_score": dropped_low_score,
            "categories_indexed": len(categories_index),
        },
        "categories": categories_index,
    }

    out_index.write_text(json.dumps(index, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"[CategoryFeedBuilder] Input: {in_path}")
    print(f"[CategoryFeedBuilder] Output: {out_feed}")
    print(f"[CategoryFeedBuilder] Index: {out_index}")
    print(f"[CategoryFeedBuilder] Events scanned: {scanned}")
    print(f"[CategoryFeedBuilder] Assignments written: {kept_assignments}")
    print(f"[CategoryFeedBuilder] Dropped too old: {dropped_too_old}")
    print(f"[CategoryFeedBuilder] Dropped low score: {dropped_low_score}")
    print(f"[CategoryFeedBuilder] Categories indexed: {len(categories_index)}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())

