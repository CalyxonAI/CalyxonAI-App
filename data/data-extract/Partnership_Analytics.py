#!/usr/bin/env python3
"""
Partnership_Analytics.py

Reads:
    Data/events_enriched.json

Produces:
    Data/partnership_summary.json
    Data/partnership_summary.xlsx   (if Excel engine available)
    Data/partnership_edges.csv      (edge list for network graph)
    Data/partnership_by_segment.json
    Data/partnership_by_segment.csv

Analytics:
    - Partnerships by project
    - Partnerships by partner
    - Partnerships by sector
    - Partnerships by chain
    - Partnerships by month (based on announcement_date / pubDate)
    - Partnerships by protocol_segment (infra / defi / other / Unknown)
"""

import json
import logging
import re
from pathlib import Path
from typing import Any, Dict, List
from collections import Counter
from datetime import datetime

import feedparser
import pandas as pd

# ---------------- Logging ----------------

logging.basicConfig(
    level=logging.INFO,
    format="[%(asctime)s] [%(levelname)s] %(message)s",
)
logger = logging.getLogger("partnership_analytics")

# ---------------- Paths ----------------

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "Data"

ENRICHED_EVENTS_PATH = DATA_DIR / "events_enriched.json"
OUTPUT_JSON = DATA_DIR / "partnership_summary.json"
OUTPUT_XLSX = DATA_DIR / "partnership_summary.xlsx"
EDGES_CSV = DATA_DIR / "partnership_edges.csv"
SEGMENT_JSON = DATA_DIR / "partnership_by_segment.json"
SEGMENT_CSV = DATA_DIR / "partnership_by_segment.csv"


# ---------------- Helpers ----------------

def load_events() -> List[Dict[str, Any]]:
    if not ENRICHED_EVENTS_PATH.exists():
        raise FileNotFoundError(f"{ENRICHED_EVENTS_PATH} not found")
    with ENRICHED_EVENTS_PATH.open("r", encoding="utf-8") as f:
        events = json.load(f)
    if not isinstance(events, list):
        raise ValueError("events_enriched.json must be a JSON array")
    return events


def normalize_name(name: str) -> str:
    if not name:
        return ""
    return " ".join(name.split()).strip()


def clean_project_name(raw: str) -> str:
    name = normalize_name(raw)
    return name or "Unknown"


def clean_partner_name(raw: str) -> str:
    name = normalize_name(raw)
    return name or "Unknown"


def _month_from_date_string(date_str: str) -> str | None:
    """
    Try to extract YYYY-MM from a variety of date formats.
    Designed to handle:
      - '2025-12-11'
      - '2025-12-11T10:05:22Z'
      - '2025-12-11T10:05:22+00:00'
    """
    if not date_str:
        return None
    s = date_str.strip()

    # Fast path: plain YYYY-MM-DD or YYYY-MM
    m = re.match(r"^(\d{4})-(\d{2})", s)
    if m:
        return f"{m.group(1)}-{m.group(2)}"

    # Try generic ISO parsing
    candidate = s
    # Trim after seconds if there is a timezone suffix we do not like
    if "T" in candidate and len(candidate) > 19:
        candidate = candidate[:19]
    candidate = candidate.replace("Z", "")

    for fmt in ("%Y-%m-%d", "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S"):
        try:
            dt = datetime.strptime(candidate, fmt)
            return dt.strftime("%Y-%m")
        except Exception:
            continue

    return None


def _month_from_raw_pubdate(raw: Dict[str, Any]) -> str | None:
    """
    Use feedparser._parse_date on raw['pubDate'] / 'published' / 'updated'.
    """
    if not raw:
        return None
    for key in ("pubDate", "published", "updated"):
        val = raw.get(key)
        if not val:
            continue
        try:
            dt_tuple = feedparser._parse_date(val)
            if not dt_tuple:
                continue
            dt = datetime(*dt_tuple[:6])
            return dt.strftime("%Y-%m")
        except Exception:
            continue
    return None


def get_month_key(ev: Dict[str, Any]) -> str:
    """
    Robust month extraction:

    Priority:
      1. announcement_date
      2. event_date
      3. published_at
      4. raw.pubDate / raw.published / raw.updated (RSS-level dates)
    """
    for key in ("announcement_date", "event_date", "published_at"):
        s = ev.get(key)
        mk = _month_from_date_string(s) if s else None
        if mk:
            return mk

    raw = ev.get("raw") or {}
    mk = _month_from_raw_pubdate(raw)
    if mk:
        return mk

    return "Unknown"


def is_partnership_event(ev: Dict[str, Any]) -> bool:
    return (ev.get("event_type") or "").lower() == "partnership"


# ---------------- Partnership collection ----------------

def collect_partnership_events(events: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    partnerships: List[Dict[str, Any]] = []
    for ev in events:
        if not is_partnership_event(ev):
            continue

        project_raw = ev.get("project_name") or ""
        partner_raw = ev.get("partner_name") or ""

        project = clean_project_name(project_raw)
        partner = clean_partner_name(partner_raw)

        sector = ev.get("sector_category") or "Unknown"
        chain = ev.get("primary_chain") or "Unknown"
        segment = ev.get("protocol_segment") or "Unknown"

        # Compute month at this stage using robust logic
        month_key = get_month_key(ev)

        # Also normalize announcement_date into something we can rely on later
        ann_date = ev.get("announcement_date")
        if not ann_date:
            # Reconstruct an ISO-ish date if we can from raw.pubDate
            raw = ev.get("raw") or {}
            raw_month = _month_from_raw_pubdate(raw)
            # We only know month-level in that case, so leave as None
            # (month_key already carries the bucket)
            ann_date = ev.get("announcement_date")  # keep None

        enriched = dict(ev)
        enriched.update(
            {
                "project_name_clean": project,
                "partner_name_clean": partner,
                "sector_category": sector,
                "primary_chain": chain,
                "protocol_segment": segment,
                "month_key": month_key,
                "announcement_date": ann_date or ev.get("announcement_date"),
            }
        )
        partnerships.append(enriched)

    logger.info(f"Partnership events found: {len(partnerships)}")
    return partnerships


# ---------------- Analytics & Export ----------------

def build_analytics(partnerships: List[Dict[str, Any]]) -> Dict[str, Counter]:
    by_project = Counter()
    by_partner = Counter()
    by_sector = Counter()
    by_chain = Counter()
    by_month = Counter()
    by_segment = Counter()

    for ev in partnerships:
        by_project[ev["project_name_clean"]] += 1
        by_partner[ev["partner_name_clean"]] += 1
        by_sector[ev["sector_category"]] += 1
        by_chain[ev["primary_chain"]] += 1
        by_month[ev["month_key"]] += 1
        by_segment[ev["protocol_segment"]] += 1

    return {
        "by_project": by_project,
        "by_partner": by_partner,
        "by_sector": by_sector,
        "by_chain": by_chain,
        "by_month": by_month,
        "by_segment": by_segment,
    }


def export_edges_csv(partnerships: List[Dict[str, Any]]):
    """Export a simple edge list for network analysis."""
    rows: List[Dict[str, Any]] = []
    for ev in partnerships:
        raw = ev.get("raw") or {}

        # Title priority: enriched HTML title > any RSS title > fallback
        title = (
            ev.get("article_title_full")
            or ev.get("article_title")
            or ev.get("title")
            or raw.get("title")
            or ""
        )

        # URL priority: canonical source_url > explicit url/link > raw link
        url = (
            ev.get("source_url")
            or ev.get("url")
            or ev.get("link")
            or raw.get("link")
            or ""
        )

        rows.append(
            {
                "project": ev["project_name_clean"],
                "partner": ev["partner_name_clean"],
                "sector": ev["sector_category"],
                "chain": ev["primary_chain"],
                "segment": ev["protocol_segment"],
                "month": ev["month_key"],
                "source": ev.get("source_name") or ev.get("source") or "",
                "title": title,
                "url": url,
            }
        )

    df = pd.DataFrame(rows)
    df.to_csv(EDGES_CSV, index=False)
    logger.info(f"Saved {len(rows)} partnership edge(s) → {EDGES_CSV}")


def export_summary_json(analytics: Dict[str, Counter]):
    serializable = {
        k: dict(counter) for k, counter in analytics.items()
    }
    with OUTPUT_JSON.open("w", encoding="utf-8") as f:
        json.dump(serializable, f, ensure_ascii=False, indent=2)
    logger.info(f"Saved partnership summary JSON → {OUTPUT_JSON}")


def export_summary_xlsx(analytics: Dict[str, Counter]):
    try:
        with pd.ExcelWriter(OUTPUT_XLSX) as writer:
            for name, counter in analytics.items():
                df = (
                    pd.DataFrame(
                        [{"key": k, "count": v} for k, v in counter.most_common()]
                    )
                    if counter
                    else pd.DataFrame(columns=["key", "count"])
                )
                df.to_excel(writer, sheet_name=name, index=False)
        logger.info(f"Saved partnership summary XLSX → {OUTPUT_XLSX}")
    except Exception as e:
        logger.warning(f"Could not write Excel summary ({OUTPUT_XLSX}): {e}")


def export_segment_summary_csv(analytics: Dict[str, Counter]):
    by_segment = analytics.get("by_segment", Counter())
    rows = [{"segment": seg, "count": cnt} for seg, cnt in by_segment.most_common()]

    with SEGMENT_JSON.open("w", encoding="utf-8") as f:
        json.dump(rows, f, ensure_ascii=False, indent=2)

    df = pd.DataFrame(rows)
    df.to_csv(SEGMENT_CSV, index=False)
    logger.info(f"Saved partnership-by-segment JSON → {SEGMENT_JSON}")
    logger.info(f"Saved partnership-by-segment CSV → {SEGMENT_CSV}")


def print_console_summary(analytics: Dict[str, Counter]):
    def print_section(title: str, counter: Counter, top_n: int = 20):
        print(f"\n-- {title} --")
        if not counter:
            print("No data.")
            return
        for key, count in counter.most_common(top_n):
            print(f"{key:30} {count:5d}")

    print("\n=== Partnership Summary ===")

    print_section("By Project", analytics["by_project"])
    print_section("By Partner", analytics["by_partner"])
    print_section("By Sector", analytics["by_sector"])
    print_section("By Chain", analytics["by_chain"])
    print_section("By Month", analytics["by_month"])
    print_section("By Segment", analytics["by_segment"])


# ---------------- Main ----------------

def main():
    logger.info("Loading enriched events...")
    events = load_events()

    partnerships = collect_partnership_events(events)

    analytics = build_analytics(partnerships)

    export_edges_csv(partnerships)
    export_summary_json(analytics)
    export_summary_xlsx(analytics)
    export_segment_summary_csv(analytics)
    print_console_summary(analytics)


if __name__ == "__main__":
    main()

