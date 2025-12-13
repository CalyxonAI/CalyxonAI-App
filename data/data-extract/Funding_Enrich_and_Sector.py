#!/usr/bin/env python3
"""Funding_Enrich_and_Sector.py

1. Load:
   - Data/protocols.json
   - Data/funding.json
   - Data/events.json

2. Enrich:
   - funding events  -> Data/funding_enriched.json
   - ALL events      -> Data/events_enriched.json

   Enrichment adds:
     - matched_protocol_name / slug
     - sector_category
     - primary_chain
     - protocol_tvl_usd
     - protocol_segment (infra / defi / other)
     - match_type / match_score / matched

3. Aggregate funding by sector and by protocol_segment, and save:
   - Data/funding_by_sector.json
   - Data/funding_by_sector.xlsx
   - Data/funding_by_segment.json
   - Data/funding_by_segment.csv
"""

import logging
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from collections import defaultdict
from rapidfuzz import fuzz, process
import pandas as pd
import re, json, hashlib
from pathlib import Path
from datetime import datetime, timezone

def _utc_now_iso():
    return datetime.now(timezone.utc).isoformat()

def _norm_text(s):
    if not s:
        return ""
    return " ".join(str(s).replace("\n", " ").replace("\r", " ").split()).strip()

def _safe_get(d, *keys):
    cur = d
    for k in keys:
        if not isinstance(cur, dict) or k not in cur:
            return None
        cur = cur[k]
    return cur

def _article_id_from_url(url: str) -> str:
    url = _norm_text(url).lower()
    return hashlib.sha1(url.encode("utf-8")).hexdigest()[:12]

def _load_json(p: Path):
    with p.open("r", encoding="utf-8") as f:
        return json.load(f)

def _score_text(title, body, rule, defaults):
    title_w = float(defaults.get("title_weight", 2.0))
    body_w  = float(defaults.get("body_weight", 1.0))

    t = (title or "").lower()
    b = (body or "").lower()

    score = 0.0
    signals = []

    for kw in rule.get("keywords", []):
        kw = kw.lower()
        if kw and kw in t:
            score += 1.0 * title_w
            signals.append(f"title_kw:{kw}")
        if kw and kw in b:
            score += 1.0 * body_w
            signals.append(f"body_kw:{kw}")

    for rx in rule.get("regex", []):
        try:
            if re.search(rx, t, flags=re.IGNORECASE):
                score += 1.0 * title_w
                signals.append(f"title_rx:{rx}")
            if re.search(rx, b, flags=re.IGNORECASE):
                score += 1.0 * body_w
                signals.append(f"body_rx:{rx}")
        except re.error:
            continue

    # Optional exchange name boost
    for ex in rule.get("exchange_names", []) or []:
        ex = ex.lower()
        if ex and (ex in t or ex in b):
            score += 1.0 * body_w
            signals.append(f"exchange:{ex}")
            break

    return score, signals

def _categorize_event(ev, rules_obj):
    defaults = rules_obj.get("defaults", {}) or {}
    threshold = float(defaults.get("threshold", 2.0))
    max_labels = int(defaults.get("max_labels", 2))
    tie_priority = [int(x) for x in (rules_obj.get("tie_break_priority", []) or [])]
    pr_index = {cid: i for i, cid in enumerate(tie_priority)}

    # build best-effort text from your collector fields
    title = _norm_text(ev.get("article_title_full") or _safe_get(ev, "raw", "title") or "")
    body_parts = [
        _norm_text(ev.get("article_text_excerpt") or ""),
        _norm_text(_safe_get(ev, "raw", "description") or "")
    ]
    body = " | ".join([p for p in body_parts if p])

    scores = {}
    signals = {}

    # base scoring per category
    cats = rules_obj.get("categories", {}) or {}
    for cid_str, rule in cats.items():
        cid = int(cid_str)
        s, sig = _score_text(title, body, rule, defaults)
        if s > 0:
            scores[cid] = scores.get(cid, 0.0) + s
            signals.setdefault(cid, []).extend(sig)

    # event_type boosts (your pipeline already uses event_type: funding/partnership/expansion)
    et = ev.get("event_type")
    boosts = (rules_obj.get("event_type_boosts", {}) or {}).get(et, []) or []
    for b in boosts:
        try:
            cid = int(b["category_id"])
            sc = float(b.get("score", 0.0))
            scores[cid] = scores.get(cid, 0.0) + sc
            signals.setdefault(cid, []).append(f"event_type:{et}")
        except Exception:
            pass

    # choose top-N above threshold, deterministic tie-break
    candidates = [(cid, s) for cid, s in scores.items() if s >= threshold]

    def sort_key(item):
        cid, s = item
        return (-s, pr_index.get(cid, 10_000), cid)

    candidates.sort(key=sort_key)
    chosen = [cid for cid, _ in candidates[:max_labels]]

    chosen_scores = {str(cid): round(scores.get(cid, 0.0), 3) for cid in chosen}
    chosen_signals = {str(cid): signals.get(cid, []) for cid in chosen}

    return chosen, chosen_scores, chosen_signals


# ---------------- Logging -----

logging.basicConfig(
    level=logging.INFO,
    format="[%(asctime)s] [%(levelname)s] %(message)s",
)
logger = logging.getLogger("funding_enrich_sector")

# ---------------- Paths ----------------

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "Data"

PROTOCOLS_PATH = DATA_DIR / "protocols.json"

FUNDING_PATH = DATA_DIR / "funding.json"
FUNDING_ENRICHED_PATH = DATA_DIR / "funding_enriched.json"

EVENTS_PATH = DATA_DIR / "events.json"
EVENTS_ENRICHED_PATH = DATA_DIR / "events_enriched.json"

SECTOR_JSON_PATH = DATA_DIR / "funding_by_sector.json"
SECTOR_XLSX_PATH = DATA_DIR / "funding_by_sector.xlsx"

SEGMENT_JSON_PATH = DATA_DIR / "funding_by_segment.json"
SEGMENT_CSV_PATH = DATA_DIR / "funding_by_segment.csv"


# ---------------- Utility ----------------

def load_json(path: Path) -> Any:
    if not path.exists():
        raise FileNotFoundError(f"File not found: {path}")
    with path.open("r", encoding="utf-8") as f:
        return json.load(f)


def is_obvious_non_web3_noise(ev: Dict[str, Any]) -> bool:
    """Soft filter for ETF / AUM / macro / donation style items.

    IMPORTANT:
    We do NOT remove them from the enriched JSON, we only avoid counting them
    in the sector/segment aggregation. That way you still have them for debugging.
    """
    title = (ev.get("raw", {}) or {}).get("title", "") or ev.get("title", "") or ""
    desc = (ev.get("raw", {}) or {}).get("description", "") or ev.get("description", "") or ""
    text = f"{title} {desc}".lower()

    bad_keywords = [
        "etf",
        "exchange-traded fund",
        "assets under management",
        "aum",
        "donation",
        "charity",
        "relief fund",
        "red cross",
        "global funding volume",
        "quarterly funding report",
        "market report",
        "outflows",
        "inflows",
    ]

    return any(kw in text for kw in bad_keywords)


def normalize_name(name: str) -> str:
    """Normalize protocol / project names for matching:
    - lowercase
    - strip punctuation
    - collapse whitespace
    """
    if not name:
        return ""
    s = name.strip().lower()
    s = re.sub(r"[^a-z0-9]+", " ", s)
    s = re.sub(r"\s+", " ", s)
    return s.strip()


# ---------------- Build protocol index ----------------

def build_protocol_index(protocols: List[Dict[str, Any]]):
    """Build exact + fuzzy lookup structures for protocols."""
    name_index: Dict[str, List[Dict[str, Any]]] = {}
    slug_index: Dict[str, List[Dict[str, Any]]] = {}

    protocol_names: List[str] = []
    protocol_by_name: Dict[str, Dict[str, Any]] = {}

    for p in protocols:
        name = p.get("name") or ""
        slug = p.get("slug") or ""

        norm_name = normalize_name(name)
        norm_slug = normalize_name(slug)

        if norm_name:
            name_index.setdefault(norm_name, []).append(p)
        if norm_slug:
            slug_index.setdefault(norm_slug, []).append(p)

        if name:
            protocol_names.append(name)
            protocol_by_name[name] = p

    logger.info(
        f"Built protocol index: {len(protocols)} protocols, "
        f"{len(name_index)} unique normalized names, "
        f"{len(slug_index)} unique normalized slugs."
    )

    return name_index, slug_index, protocol_names, protocol_by_name


# ---------------- Matching logic ----------------

def match_protocol_for_project(
    project_name: str,
    name_index: Dict[str, List[Dict[str, Any]]],
    slug_index: Dict[str, List[Dict[str, Any]]],
    protocol_names: List[str],
    protocol_by_name: Dict[str, Dict[str, Any]],
    fuzzy_threshold: int = 80,
) -> Tuple[Optional[Dict[str, Any]], Optional[str], Optional[float]]:
    """Try to find the best protocol for a project's name.

    Returns:
      (matched_protocol_or_None, match_type, score)

    match_type:
      - 'exact_name'
      - 'exact_slug'
      - 'fuzzy'
      - None
    """
    if not project_name:
        return None, None, None

    norm_proj = normalize_name(project_name)

    # 1) Exact by normalized name
    if norm_proj in name_index:
        candidates = name_index[norm_proj]
        return candidates[0], "exact_name", 100.0

    # 2) Exact by slug
    if norm_proj in slug_index:
        candidates = slug_index[norm_proj]
        return candidates[0], "exact_slug", 100.0

    # 3) Fuzzy match against protocol names
    if not protocol_names:
        return None, None, None

    best = process.extractOne(
        project_name,
        protocol_names,
        scorer=fuzz.token_sort_ratio,
    )
    if best is None:
        return None, None, None

    best_name, score, _ = best
    if score < fuzzy_threshold:
        return None, None, None

    matched_protocol = protocol_by_name.get(best_name)
    return matched_protocol, "fuzzy", float(score)


# ---------------- Generic enrichment ----------------

def enrich_events_generic(
    events: List[Dict[str, Any]],
    protocols: List[Dict[str, Any]],
    fuzzy_threshold: int = 80,
) -> List[Dict[str, Any]]:
    """Enrich ANY event list (funding / partnership / expansion)."""
    (
        name_index,
        slug_index,
        protocol_names,
        protocol_by_name,
    ) = build_protocol_index(protocols)

    enriched: List[Dict[str, Any]] = []
    matched_count = 0
    unmatched_count = 0

    for ev in events:
        project_name = ev.get("project_name") or ""

        proto, match_type, score = match_protocol_for_project(
            project_name,
            name_index,
            slug_index,
            protocol_names,
            protocol_by_name,
            fuzzy_threshold=fuzzy_threshold,
        )

        ev_enriched = dict(ev)  # shallow copy

        if proto:
            matched_count += 1
            ev_enriched["matched"] = True
            ev_enriched["match_type"] = match_type
            ev_enriched["match_score"] = score
            ev_enriched["matched_protocol_name"] = proto.get("name")
            ev_enriched["matched_protocol_slug"] = proto.get("slug")
            ev_enriched["sector_category"] = proto.get("category")
            ev_enriched["primary_chain"] = proto.get("chain")
            ev_enriched["protocol_tvl_usd"] = proto.get("tvl_usd")
            # comes from DeFi-API-Scrape normalization
            ev_enriched["protocol_segment"] = proto.get("segment")
        else:
            unmatched_count += 1
            ev_enriched["matched"] = False
            ev_enriched["match_type"] = None
            ev_enriched["match_score"] = None
            ev_enriched["matched_protocol_name"] = None
            ev_enriched["matched_protocol_slug"] = None
            # Keep any sector/chain that might already be set, otherwise None
            ev_enriched["sector_category"] = ev_enriched.get("sector_category")
            ev_enriched["primary_chain"] = ev_enriched.get("primary_chain")
            ev_enriched["protocol_tvl_usd"] = None
            ev_enriched["protocol_segment"] = None

        enriched.append(ev_enriched)

    logger.info(
        f"Generic enrichment done. Total events: {len(events)}, "
        f"matched: {matched_count}, unmatched: {unmatched_count}"
    )
    return enriched


# ---------------- Funding-specific aggregation ----------------

MAX_SINGLE_ROUND_USD = 20_000_000_000  # cap to avoid macro stats etc.


def _iter_valid_funding_events(enriched_events: List[Dict[str, Any]]):
    """Yield only funding events we want to include in aggregates."""
    for e in enriched_events:
        # Soft filter to keep stats focused on "real" projects
        if is_obvious_non_web3_noise(e):
            continue

        amount = e.get("amount_raised_usd") or 0.0
        try:
            amt = float(amount)
        except (TypeError, ValueError):
            continue

        if amt <= 0 or amt > MAX_SINGLE_ROUND_USD:
            continue

        yield e, amt


def aggregate_funding_by_sector(enriched_events: List[Dict[str, Any]]):
    """Aggregate funding by sector_category."""
    sector_funding = defaultdict(float)
    sector_deals = defaultdict(int)

    for e, amt in _iter_valid_funding_events(enriched_events):
        sector = e.get("sector_category") or "Unknown"
        sector_funding[sector] += amt
        sector_deals[sector] += 1

    rows = []
    for sector, total in sector_funding.items():
        rows.append(
            {
                "sector": sector,
                "total_funding_usd": total,
                "deal_count": sector_deals[sector],
            }
        )

    rows.sort(key=lambda x: x["total_funding_usd"], reverse=True)
    return rows


def aggregate_funding_by_segment(enriched_events: List[Dict[str, Any]]):
    """Aggregate funding by protocol_segment (infra / defi / other / Unknown)."""
    segment_funding = defaultdict(float)
    segment_deals = defaultdict(int)

    for e, amt in _iter_valid_funding_events(enriched_events):
        seg = e.get("protocol_segment") or "Unknown"
        segment_funding[seg] += amt
        segment_deals[seg] += 1

    rows = []
    for seg, total in segment_funding.items():
        rows.append(
            {
                "protocol_segment": seg,
                "total_funding_usd": total,
                "deal_count": segment_deals[seg],
            }
        )

    rows.sort(key=lambda x: x["total_funding_usd"], reverse=True)
    return rows


def save_funding_segment_to_json_and_csv(rows: List[Dict[str, Any]]):
    """Save funding-by-segment to JSON and CSV."""
    SEGMENT_JSON_PATH.parent.mkdir(parents=True, exist_ok=True)
    with SEGMENT_JSON_PATH.open("w", encoding="utf-8") as f:
        json.dump(rows, f, indent=2, ensure_ascii=False)
    logger.info(f"Saved funding-by-segment summary to {SEGMENT_JSON_PATH}")

    # CSV via pandas for easy downstream analysis
    df = pd.DataFrame(rows)
    df.to_csv(SEGMENT_CSV_PATH, index=False)
    logger.info(f"Saved funding-by-segment summary CSV to {SEGMENT_CSV_PATH}")


def save_sector_summary_to_json(rows: List[Dict[str, Any]], path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        json.dump(rows, f, indent=2, ensure_ascii=False)
    logger.info(f"Saved funding-by-sector summary to {path}")


def save_sector_summary_to_xlsx(rows: List[Dict[str, Any]]):
    """Save sector funding summary to Excel, if possible."""
    df = pd.DataFrame(rows)
    try:
        with pd.ExcelWriter(SECTOR_XLSX_PATH) as writer:
            df.to_excel(writer, sheet_name="funding_by_sector", index=False)
        logger.info(f"Saved funding-by-sector summary to {SECTOR_XLSX_PATH}")
    except Exception as e:
        logger.warning(
            f"Could not write Excel file {SECTOR_XLSX_PATH} (no engine installed or other error: {e}). "
            f"JSON output is still available."
        )


# ---------------- Main ----------------

def main():
    # Load protocols
    logger.info(f"Loading protocols from {PROTOCOLS_PATH}")
    protocols = load_json(PROTOCOLS_PATH)
    if not isinstance(protocols, list):
        raise ValueError("protocols.json is expected to be a JSON array (list).")
    logger.info(f"Protocols loaded: {len(protocols)}")

    # ---- 1) Enrich FUNDING events ----
    logger.info(f"Loading funding events from {FUNDING_PATH}")
    funding_events = load_json(FUNDING_PATH)
    if not isinstance(funding_events, list):
        raise ValueError("funding.json is expected to be a JSON array (list).")
    logger.info(f"Funding events loaded: {len(funding_events)}")

    funding_enriched = enrich_events_generic(
        funding_events,
        protocols,
        fuzzy_threshold=80,
    )

    FUNDING_ENRICHED_PATH.parent.mkdir(parents=True, exist_ok=True)
    with FUNDING_ENRICHED_PATH.open("w", encoding="utf-8") as f:
        json.dump(funding_enriched, f, indent=2, ensure_ascii=False)
    logger.info(f"Saved enriched funding events to {FUNDING_ENRICHED_PATH}")

    # Aggregate funding by sector
    sector_rows = aggregate_funding_by_sector(funding_enriched)
    save_sector_summary_to_json(sector_rows, SECTOR_JSON_PATH)
    save_sector_summary_to_xlsx(sector_rows)

    # Aggregate funding by segment (infra / defi / other / Unknown)
    segment_rows = aggregate_funding_by_segment(funding_enriched)
    save_funding_segment_to_json_and_csv(segment_rows)

    # Pretty-print to console (sector)
    print("\n=== Funding by Sector (USD) ===")
    print(f"{'Sector':35} {'Funding (USD)':>18} {'Deals':>8}")
    print("-" * 65)
    for row in sector_rows:
        sector = row["sector"]
        total = row["total_funding_usd"]
        deals = row["deal_count"]
        print(f"{sector:35} {total:18,.2f} {deals:8d}")

    # Pretty-print segment summary
    print("\n=== Funding by Segment (USD) ===")
    print(f"{'Segment':20} {'Funding (USD)':>18} {'Deals':>8}")
    print("-" * 50)
    for row in segment_rows:
        seg = row["protocol_segment"]
        total = row["total_funding_usd"]
        deals = row["deal_count"]
        print(f"{seg:20} {total:18,.2f} {deals:8d}")

    # ---- 2) Enrich ALL EVENTS (for partnership / expansion analytics) ----
    if EVENTS_PATH.exists():
        logger.info(f"Loading all events from {EVENTS_PATH}")
        events = load_json(EVENTS_PATH)
        if not isinstance(events, list):
            raise ValueError("events.json is expected to be a JSON array (list).")
        logger.info(f"Events loaded: {len(events)}")

        events_enriched = enrich_events_generic(
            events,
            protocols,
            fuzzy_threshold=80,
        )

        EVENTS_ENRICHED_PATH.parent.mkdir(parents=True, exist_ok=True)
        with EVENTS_ENRICHED_PATH.open("w", encoding="utf-8") as f:
            json.dump(events_enriched, f, indent=2, ensure_ascii=False)
        logger.info(f"Saved enriched events to {EVENTS_ENRICHED_PATH}")
    else:
        logger.warning(f"{EVENTS_PATH} not found. Skipping events_enriched.json.")


if __name__ == "__main__":
    main()

