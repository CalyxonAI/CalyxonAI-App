#!/usr/bin/env python3
"""
Partnership_Analytics.py

Reads:
  Data/events_enriched.json

Produces:
  Data/partnership_edges.csv
  Data/partnership_summary.json
  Data/partnership_summary.xlsx
  Data/partnership_by_segment.json
  Data/partnership_by_segment.csv

Improvements:
- Cleans project/partner names using the same conservative entity cleaner as collector.
- Month bucketing uses announcement_date with robust fallbacks to RSS raw dates.
- Category aggregation supports multi-label (category_names list) and primary category.
"""

import json
import logging
import re
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

import feedparser
import pandas as pd

logging.basicConfig(level=logging.INFO, format="[%(asctime)s] [%(levelname)s] %(message)s")
logger = logging.getLogger("partnership_analytics")

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "Data"

ENRICHED_EVENTS_PATH = DATA_DIR / "events_enriched.json"
OUTPUT_JSON = DATA_DIR / "partnership_summary.json"
OUTPUT_XLSX = DATA_DIR / "partnership_summary.xlsx"
EDGES_CSV = DATA_DIR / "partnership_edges.csv"
SEGMENT_JSON = DATA_DIR / "partnership_by_segment.json"
SEGMENT_CSV = DATA_DIR / "partnership_by_segment.csv"

HTML_TAG_RE = re.compile(r"<[^>]+>")

_BAD_TOKENS = {
    "must", "should", "could", "would", "will", "may", "might",
    "evolve", "benefits", "benefit", "expand", "expands", "expanding",
    "democratized", "democratised", "announces", "announced",
    "launch", "launches", "launched", "build", "builds", "building",
    "introduces", "introduction", "kicking", "include", "includes", "including"
}
_CONNECTOR_PHRASES = [
    " to ", " for ", " with ", " on ", " in ", " into ",
    " has ", " have ", " will ", " is ", " are ", " as part of "
]

def clean_html_like(text: str) -> str:
    if not text:
        return ""
    text = re.sub(HTML_TAG_RE, "", text)
    text = text.replace("&amp;", "&").replace("&nbsp;", " ")
    return " ".join(text.split())

def clean_entity_name(name: str) -> str:
    if not name:
        return ""
    name = clean_html_like(name).strip(" \t-,:.!?")
    lowered = name.lower()

    for prefix in ("the post ", "breaking: ", "news: "):
        if lowered.startswith(prefix):
            name = name[len(prefix):].lstrip(" \t-,:.!?")
            lowered = name.lower()
            break

    for sep in (" - ", " — ", " – ", " | ", ": "):
        if sep in name:
            name = name.split(sep)[0].strip(" \t-,:.!?")
            lowered = name.lower()
            break

    for conn in _CONNECTOR_PHRASES:
        idx = lowered.find(conn)
        if idx != -1:
            name = name[:idx].strip(" \t-,:.!?")
            lowered = name.lower()
            break

    tokens = name.split()
    while tokens and tokens[-1].lower() in {"for", "to", "with", "on", "in", "into", "and"}:
        tokens = tokens[:-1]
    while tokens and tokens[0].lower() in {"the", "a", "an"}:
        tokens = tokens[1:]
    if len(tokens) > 4:
        tokens = tokens[:4]
    return " ".join(tokens)

def is_reasonable_entity(name: str) -> bool:
    if not name:
        return False
    s = name.strip()
    if not s or len(s) < 2:
        return False
    low = s.lower()
    if low.startswith("the "):
        return False
    toks = [t.lower() for t in s.split()]
    if any(t in _BAD_TOKENS for t in toks):
        return False
    return True

def load_events() -> List[Dict[str, Any]]:
    if not ENRICHED_EVENTS_PATH.exists():
        raise FileNotFoundError(f"{ENRICHED_EVENTS_PATH} not found")
    with ENRICHED_EVENTS_PATH.open("r", encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data, list):
        raise ValueError("events_enriched.json must be a JSON array")
    return data

def _month_from_date_string(date_str: str) -> Optional[str]:
    if not date_str:
        return None
    s = date_str.strip()
    m = re.match(r"^(\d{4})-(\d{2})", s)
    if m:
        return f"{m.group(1)}-{m.group(2)}"
    return None

def _month_from_raw_pubdate(raw: Dict[str, Any]) -> Optional[str]:
    if not raw:
        return None
    for key in ("pubDate", "published", "updated"):
        val = raw.get(key)
        if not val:
            continue
        try:
            t = feedparser._parse_date(val)
            if not t:
                continue
            dt = datetime(*t[:6])
            return dt.strftime("%Y-%m")
        except Exception:
            continue
    return None

def get_month_key(ev: Dict[str, Any]) -> str:
    for key in ("announcement_date", "event_date", "published_at"):
        mk = _month_from_date_string(ev.get(key) or "")
        if mk:
            return mk
    raw = ev.get("raw") or {}
    mk = _month_from_raw_pubdate(raw)
    return mk or "Unknown"

def is_partnership_event(ev: Dict[str, Any]) -> bool:
    return (ev.get("event_type") or "").lower() == "partnership"

def collect_partnerships(events: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    out = []
    for ev in events:
        if not is_partnership_event(ev):
            continue
        p = clean_entity_name(ev.get("project_name") or "")
        q = clean_entity_name(ev.get("partner_name") or "")
        if not is_reasonable_entity(p):
            p = (ev.get("project_name") or "").strip() or "Unknown"
        if not is_reasonable_entity(q):
            q = (ev.get("partner_name") or "").strip() or "Unknown"

        sector = ev.get("sector_category") or "Unknown"
        chain = ev.get("primary_chain") or "Unknown"
        segment = ev.get("protocol_segment") or "Unknown"
        month = get_month_key(ev)

        # categories (multi-label)
        cat_names = ev.get("category_names") or []
        if isinstance(cat_names, str):
            cat_names = [cat_names]
        primary_cat = ev.get("primary_category_name") or (cat_names[0] if cat_names else "Uncategorized")

        enriched = dict(ev)
        enriched.update({
            "project_name_clean": p or "Unknown",
            "partner_name_clean": q or "Unknown",
            "sector_category": sector,
            "primary_chain": chain,
            "protocol_segment": segment,
            "month_key": month,
            "primary_category": primary_cat or "Uncategorized",
            "category_names": cat_names,
        })
        out.append(enriched)
    logger.info(f"Partnership events found: {len(out)}")
    return out

def build_analytics(partnerships: List[Dict[str, Any]]) -> Dict[str, Counter]:
    by_project = Counter()
    by_partner = Counter()
    by_sector = Counter()
    by_chain = Counter()
    by_month = Counter()
    by_segment = Counter()
    by_category = Counter()

    for ev in partnerships:
        by_project[ev["project_name_clean"]] += 1
        by_partner[ev["partner_name_clean"]] += 1
        by_sector[ev["sector_category"]] += 1
        by_chain[ev["primary_chain"]] += 1
        by_month[ev["month_key"]] += 1
        by_segment[ev["protocol_segment"]] += 1

        cats = ev.get("category_names") or []
        if cats:
            for c in cats:
                by_category[c] += 1
        else:
            by_category["Uncategorized"] += 1

    return {
        "by_project": by_project,
        "by_partner": by_partner,
        "by_sector": by_sector,
        "by_chain": by_chain,
        "by_month": by_month,
        "by_segment": by_segment,
        "by_category": by_category,
    }

def export_edges_csv(partnerships: List[Dict[str, Any]]):
    rows = []
    for ev in partnerships:
        raw = ev.get("raw") or {}
        title = ev.get("article_title_full") or ev.get("title") or raw.get("title") or ""
        url = ev.get("source_url") or ev.get("url") or ev.get("link") or raw.get("link") or ""
        cat_names = ev.get("category_names") or []
        rows.append({
            "project": ev["project_name_clean"],
            "partner": ev["partner_name_clean"],
            "sector": ev["sector_category"],
            "chain": ev["primary_chain"],
            "segment": ev["protocol_segment"],
            "month": ev["month_key"],
            "primary_category": ev.get("primary_category") or "Uncategorized",
            "categories": "|".join(cat_names) if cat_names else "",
            "source": ev.get("source_name") or ev.get("source") or "",
            "title": title,
            "url": url,
        })
    pd.DataFrame(rows).to_csv(EDGES_CSV, index=False)
    logger.info(f"Saved {len(rows)} partnership edge(s) → {EDGES_CSV}")

def export_summary_json(analytics: Dict[str, Counter]):
    serializable = {k: dict(v) for k, v in analytics.items()}
    with OUTPUT_JSON.open("w", encoding="utf-8") as f:
        json.dump(serializable, f, ensure_ascii=False, indent=2)
    logger.info(f"Saved partnership summary JSON → {OUTPUT_JSON}")

def export_summary_xlsx(analytics: Dict[str, Counter]):
    try:
        with pd.ExcelWriter(OUTPUT_XLSX) as writer:
            for name, counter in analytics.items():
                df = pd.DataFrame([{"key": k, "count": c} for k, c in counter.most_common()])
                df.to_excel(writer, sheet_name=name[:31], index=False)
        logger.info(f"Saved partnership summary XLSX → {OUTPUT_XLSX}")
    except Exception as e:
        logger.warning(f"Could not write Excel summary: {e}")

def export_segment_summary(partnerships: List[Dict[str, Any]], analytics: Dict[str, Counter]):
    rows = [{"segment": seg, "count": cnt} for seg, cnt in analytics["by_segment"].most_common()]
    with SEGMENT_JSON.open("w", encoding="utf-8") as f:
        json.dump(rows, f, ensure_ascii=False, indent=2)
    pd.DataFrame(rows).to_csv(SEGMENT_CSV, index=False)
    logger.info(f"Saved partnership-by-segment JSON → {SEGMENT_JSON}")
    logger.info(f"Saved partnership-by-segment CSV → {SEGMENT_CSV}")

def print_console_summary(analytics: Dict[str, Counter]):
    def section(title: str, counter: Counter, top: int = 20):
        print(f"\n-- {title} --")
        for k, v in counter.most_common(top):
            print(f"{k:35} {v:5d}")

    print("\n=== Partnership Summary ===")
    section("By Project", analytics["by_project"])
    section("By Partner", analytics["by_partner"])
    section("By Sector", analytics["by_sector"])
    section("By Chain", analytics["by_chain"])
    section("By Month", analytics["by_month"])
    section("By Segment", analytics["by_segment"])
    section("By Category", analytics["by_category"])

def main():
    logger.info("Loading enriched events...")
    events = load_events()
    partnerships = collect_partnerships(events)
    analytics = build_analytics(partnerships)
    export_edges_csv(partnerships)
    export_summary_json(analytics)
    export_summary_xlsx(analytics)
    export_segment_summary(partnerships, analytics)
    print_console_summary(analytics)

if __name__ == "__main__":
    main()
