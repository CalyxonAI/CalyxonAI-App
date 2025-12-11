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
    - Partnerships by month (best-effort)
    - Partnerships by protocol_segment (infra / defi / other / Unknown)
"""

import json
import logging
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List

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

SEGMENT_JSON_PATH = DATA_DIR / "partnership_by_segment.json"
SEGMENT_CSV_PATH = DATA_DIR / "partnership_by_segment.csv"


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
    """Lightly clean project side name for partnerships."""
    name = normalize_name(raw)

    # Heuristic cleanups to avoid phrases like "Gunzilla Games has"
    for token in [" has", " announced", " announces", " partners with", " partners"]:
        if token in name:
            name = name.split(token, 1)[0]

    return name or "Unknown"


def clean_partner_name(raw: str) -> str:
    """Lightly clean partner side name for partnerships."""
    name = normalize_name(raw)

    # Similar heuristics
    for token in [" for the launch of", " for the", " to expand", " to be", " has"]:
        if token in name:
            name = name.split(token, 1)[0]

    return name or "Unknown"


def extract_month_key(date_str: str) -> str:
    """Convert a date string to YYYY-MM month key. If unknown, return 'Unknown'."""
    if not date_str:
        return "Unknown"

    # We expect something like ISO date, but be robust
    for fmt in ("%Y-%m-%d", "%Y-%m-%dT%H:%M:%S%z", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S"):
        try:
            # slice to 19 to drop timezone when using formats without %z
            dt = datetime.strptime(date_str[:19], fmt.replace("%z", "")[:19])
            return dt.strftime("%Y-%m")
        except Exception:
            continue

    return "Unknown"


def is_partnership_event(ev: Dict[str, Any]) -> bool:
    return (ev.get("event_type") or "").lower() == "partnership"


def collect_partnership_events(events: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    partnerships: List[Dict[str, Any]] = []
    for ev in events:
        if not is_partnership_event(ev):
            continue

        project_raw = ev.get("project_name") or ""
        partner_raw = ev.get("partner_name") or ""

        project = clean_project_name(project_raw)
        partner = clean_partner_name(partner_raw)

        # Fill some helpful defaults
        sector = ev.get("sector_category") or "Unknown"
        chain = ev.get("primary_chain") or "Unknown"
        segment = ev.get("protocol_segment") or "Unknown"

# Prefer the normalized announcement_date used across the pipeline
        date_str = (
            ev.get("announcement_date")                      # canonical
            or ev.get("event_date")                          # future-proof
            or ev.get("published_at")                        # future-proof
            or (ev.get("raw") or {}).get("pubDate")          # last resort: RSS pubDate
            or ""
        )
        month_key = extract_month_key(date_str)

        enriched = dict(ev)
        enriched.update(
            {
                "project_name_clean": project,
                "partner_name_clean": partner,
                "sector_category": sector,
                "primary_chain": chain,
                "protocol_segment": segment,
                "month_key": month_key,
                "announcement_date": ev.get("announcement_date") or date_str,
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
    OUTPUT_JSON.parent.mkdir(parents=True, exist_ok=True)
    with OUTPUT_JSON.open("w", encoding="utf-8") as f:
        json.dump(
            {k: dict(v) for k, v in analytics.items()},
            f,
            indent=2,
            ensure_ascii=False,
        )
    logger.info(f"Saved partnership summary JSON → {OUTPUT_JSON}")


def export_summary_xlsx(analytics: Dict[str, Counter]):
    """Export all counters as separate sheets in one XLSX (if engine is available)."""
    try:
        with pd.ExcelWriter(OUTPUT_XLSX) as writer:
            for name, counter in analytics.items():
                df = (
                    pd.DataFrame(
                        [
                            {"key": k, "count": v}
                            for k, v in sorted(counter.items(), key=lambda kv: kv[1], reverse=True)
                        ]
                    )
                    if counter
                    else pd.DataFrame(columns=["key", "count"])
                )
                sheet_name = name.replace("by_", "")[:31] or "sheet"
                df.to_excel(writer, sheet_name=sheet_name, index=False)
        logger.info(f"Saved partnership summary XLSX → {OUTPUT_XLSX}")
    except Exception as e:
        logger.warning(
            f"Could not write Excel file {OUTPUT_XLSX} (no engine installed or other error: {e}). "
            f"JSON and CSV outputs are still available."
        )


def export_segment_summary_csv(analytics: Dict[str, Counter]):
    """Export the by_segment counter to JSON + CSV for quick analytics."""
    by_segment = analytics.get("by_segment", Counter())
    rows = [
        {"protocol_segment": k, "partnership_count": v}
        for k, v in sorted(by_segment.items(), key=lambda kv: kv[1], reverse=True)
    ]

    # JSON
    SEGMENT_JSON_PATH.parent.mkdir(parents=True, exist_ok=True)
    with SEGMENT_JSON_PATH.open("w", encoding="utf-8") as f:
        json.dump(rows, f, indent=2, ensure_ascii=False)
    logger.info(f"Saved partnership-by-segment JSON → {SEGMENT_JSON_PATH}")

    # CSV
    df = pd.DataFrame(rows)
    df.to_csv(SEGMENT_CSV_PATH, index=False)
    logger.info(f"Saved partnership-by-segment CSV → {SEGMENT_CSV_PATH}")


def print_console_summary(analytics: Dict[str, Counter], top_n: int = 10):
    print("\n=== Partnership Summary ===\n")

    def print_section(title: str, counter: Counter):
        print(f"-- {title} --")
        for key, count in sorted(counter.items(), key=lambda kv: kv[1], reverse=True)[:top_n]:
            print(f"{key:30} {count:5d}")
        print()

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

