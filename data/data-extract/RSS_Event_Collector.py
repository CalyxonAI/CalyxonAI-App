#!/usr/bin/env python3
"""
RSS_Event_Collector.py

Purpose
------- collect_rss_events
Fetch RSS feeds from a configured list of sources and write a unified event stream.

This collector is intentionally "dumb":
- It does NOT try to detect funding/partnership/etc.
- It emits one record per RSS item (entry).
- It preserves raw RSS fields (often HTML) and adds minimal normalization.
- Downstream steps (EventCleaner.py, EventCategorizerAI.py) perform cleaning + AI classification.

Outputs
-------
Default output: Data/events.json  (JSON array)
Optional output: Data/events.jsonl (JSON Lines)

Config
------
Expects funding_rss_sources.json in the same folder as this script (kept for backwards compatibility).
Format:
[
  {"name": "CoinDesk", "url": "https://example.com/rss"},
  ...
]

Dependencies
------------
pip install feedparser requests beautifulsoup4 lxml python-dateutil

Usage
-----
python RSS_Event_Collector.py
python RSS_Event_Collector.py --output-format jsonl --dedupe --max-items-per-feed 50
python RSS_Event_Collector.py --fetch-html  (optional; slower)
"""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

import feedparser
import requests
from bs4 import BeautifulSoup
from dateutil import parser as dateparser


# ---------------- Paths ----------------

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "Data"
DATA_DIR.mkdir(parents=True, exist_ok=True)

CONFIG_PATH = BASE_DIR / "Web3_rss_sources.json"   # keep existing name to avoid breaking setup
EVENTS_JSON_PATH = DATA_DIR / "events.json"
EVENTS_JSONL_PATH = DATA_DIR / "events.jsonl"


# ---------------- Logging ----------------

logging.basicConfig(
    level=logging.INFO,
    format="[%(asctime)s] [%(levelname)s] %(message)s",
)
logger = logging.getLogger("RSS_Event_Collector")


UTC = timezone.utc


# ---------------- Helpers ----------------

def _dt_from_parsed_tuple(t: Optional[Tuple]) -> Optional[datetime]:
    if not t:
        return None
    try:
        return datetime(*t[:6], tzinfo=UTC)
    except Exception:
        return None


def parse_published_at(entry: dict) -> Tuple[str, str]:
    """
    Return (published_at_iso_utc, published_at_source).
    Prefer feedparser parsed tuples. Fall back to parsing strings. Final fallback = now.
    """
    dt = _dt_from_parsed_tuple(entry.get("published_parsed")) or _dt_from_parsed_tuple(entry.get("updated_parsed"))
    if dt:
        return dt.astimezone(UTC).isoformat(), "feedparser_parsed"

    # Try common string fields
    for k in ("published", "updated", "pubDate", "date"):
        s = entry.get(k)
        if not s:
            continue
        try:
            parsed = dateparser.parse(str(s))
            if parsed is None:
                continue
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=UTC)
            return parsed.astimezone(UTC).isoformat(), f"dateutil:{k}"
        except Exception:
            continue

    return datetime.now(UTC).isoformat(), "fallback_now"


def stable_event_id(source_name: str, guid: str, link: str, published_at: str, title: str) -> str:
    """
    Stable-ish unique ID for dedupe & downstream processing.
    """
    basis = "|".join([
        (source_name or "").strip().lower(),
        (guid or "").strip() or (link or "").strip(),
        (published_at or "").strip(),
        (title or "").strip()[:200],
    ])
    return hashlib.sha256(basis.encode("utf-8", errors="ignore")).hexdigest()[:24]


def clean_html_like(html: str) -> str:
    """
    Lightweight HTML -> text cleanup for collector-level excerpting.
    Full cleaning is done in EventCleaner.py; this is only to reduce noise in stored excerpts.
    """
    if not html:
        return ""
    soup = BeautifulSoup(html, "lxml")
    for tag in soup(["script", "style", "noscript"]):
        tag.decompose()
    text = soup.get_text(separator=" ")
    return " ".join(text.split()).strip()


def fetch_article_title_and_excerpt(session: requests.Session, url: str, timeout: int = 15, max_chars: int = 2000) -> Tuple[str, str]:
    """
    Optional: fetch article page HTML and extract title + excerpt.
    Note: This is best-effort and can be disabled for speed.
    """
    if not url:
        return "", ""
    try:
        resp = session.get(url, timeout=timeout, headers={"User-Agent": "CalyxonAI-RSSCollector/1.0"})
        if resp.status_code >= 400:
            return "", ""
        soup = BeautifulSoup(resp.text, "lxml")
        for tag in soup(["script", "style", "noscript"]):
            tag.decompose()
        page_title = ""
        if soup.title and soup.title.string:
            page_title = soup.title.string.strip()

        # naive excerpt: collect paragraph text
        paras = [p.get_text(" ", strip=True) for p in soup.find_all("p")]
        excerpt = " ".join([p for p in paras if p])
        excerpt = " ".join(excerpt.split()).strip()
        if len(excerpt) > max_chars:
            excerpt = excerpt[:max_chars].rstrip()

        return page_title, excerpt
    except Exception:
        return "", ""


def load_rss_sources(config_path: Path) -> List[Dict[str, str]]:
    if not config_path.exists():
        logger.error(f"RSS sources config not found: {config_path}")
        return []
    try:
        with config_path.open("r", encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, list):
            logger.error("RSS sources config must be a JSON array.")
            return []
        sources: List[Dict[str, str]] = []
        for obj in data:
            if not isinstance(obj, dict):
                continue
            name = str(obj.get("name") or "").strip()
            url = str(obj.get("url") or "").strip()
            if name and url:
                sources.append({"name": name, "url": url})
        return sources
    except Exception as e:
        logger.exception(f"Failed to load RSS sources: {e}")
        return []


def entry_content_raw(entry: dict) -> str:
    """
    Extract HTML-ish content from a feedparser entry.
    Prefers content[0].value; falls back to summary/detail.
    """
    # content:encoded often lands here
    content = entry.get("content")
    if isinstance(content, list) and content:
        val = content[0].get("value")
        if val:
            return str(val)

    # summary/detail
    if entry.get("summary"):
        return str(entry.get("summary"))

    sd = entry.get("summary_detail") or {}
    if isinstance(sd, dict) and sd.get("value"):
        return str(sd.get("value"))

    # description sometimes exists
    if entry.get("description"):
        return str(entry.get("description"))

    return ""


def collect_feed_events(
    session: requests.Session,
    source_name: str,
    feed_url: str,
    max_items: int,
    fetch_html: bool,
    timeout: int = 20,
) -> List[Dict[str, Any]]:
    events: List[Dict[str, Any]] = []

    logger.info(f"Fetching RSS feed: {source_name} ({feed_url})")
    try:
        # Fetch feed with timeout to prevent hanging on unresponsive servers
        resp = session.get(feed_url, timeout=timeout, headers={"User-Agent": "CalyxonAI-RSSCollector/1.0"})
        resp.raise_for_status()
        feed = feedparser.parse(resp.content)
    except requests.exceptions.Timeout:
        logger.warning(f"Feed request timeout for {source_name}: {feed_url} (timeout={timeout}s)")
        return events
    except requests.exceptions.RequestException as e:
        logger.warning(f"Feed request error for {source_name}: {e}")
        return events
    except Exception as e:
        logger.exception(f"Feed parse error for {source_name}: {e}")
        return events

    entries = feed.entries or []
    if max_items > 0:
        entries = entries[:max_items]

    for entry in entries:
        title = str(entry.get("title") or "").strip()
        link = str(entry.get("link") or "").strip()
        guid = str(entry.get("id") or entry.get("guid") or "").strip()

        published_at, published_src = parse_published_at(entry)

        # RSS raw fields (often HTML)
        description_raw = str(entry.get("summary") or entry.get("description") or "")
        content_raw = entry_content_raw(entry)

        # Optional: fetch full article and store an excerpt (best-effort)
        page_title = ""
        page_excerpt = ""
        if fetch_html and link:
            page_title, page_excerpt = fetch_article_title_and_excerpt(session, link)

        event_id = stable_event_id(
            source_name=source_name,
            guid=guid,
            link=link,
            published_at=published_at,
            title=title
        )

        events.append({
            "event_id": event_id,
            "source_name": source_name,
            "feed_url": feed_url,
            "link": link,
            "guid": guid,
            "published_at": published_at,
            "published_at_source": published_src,

            # Raw RSS payload (keep for traceability)
            "title_raw": title,
            "description_raw": description_raw,
            "content_raw": content_raw,

            # Optional fetched page data (may be empty)
            "page_title_raw": page_title,
            "page_excerpt_raw": page_excerpt,

            "created_at": datetime.now(UTC).isoformat(),

            # Original entry snapshot (small subset to avoid bloat)
            "raw_entry": {
                "title": title,
                "link": link,
                "id": guid,
                "published": entry.get("published"),
                "updated": entry.get("updated"),
            }
        })

    logger.info(f"Collected {len(events)} items from {source_name}")
    return events


def dedupe_events(events: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    seen = set()
    out: List[Dict[str, Any]] = []
    for e in events:
        eid = e.get("event_id") or ""
        if not eid:
            continue
        if eid in seen:
            continue
        seen.add(eid)
        out.append(e)
    return out


def save_events_json(events: List[Dict[str, Any]], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        json.dump(events, f, ensure_ascii=False, indent=2)
    logger.info(f"Saved {len(events)} events to {path}")


def save_events_jsonl(events: List[Dict[str, Any]], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        for e in events:
            f.write(json.dumps(e, ensure_ascii=False) + "\n")
    logger.info(f"Saved {len(events)} events to {path}")


def main() -> None:
    ap = argparse.ArgumentParser(description="Collect RSS items as events (one per entry).")
    ap.add_argument("--output-format", choices=["json", "jsonl"], default="json", help="Output file format")
    ap.add_argument("--max-items-per-feed", type=int, default=100, help="Max items per feed (0 = no limit)")
    ap.add_argument("--dedupe", action="store_true", help="De-duplicate by event_id")
    ap.add_argument("--fetch-html", action="store_true", help="Fetch article HTML for excerpt (slower)")
    ap.add_argument("--feed-timeout", type=int, default=30, help="Feed fetch timeout in seconds (default: 30)")
    args = ap.parse_args()

    sources = load_rss_sources(CONFIG_PATH)
    if not sources:
        logger.error("No RSS sources configured. Exiting.")
        return

    all_events: List[Dict[str, Any]] = []
    with requests.Session() as session:
        for src in sources:
            name = src["name"]
            url = src["url"]
            all_events.extend(collect_feed_events(
                session=session,
                source_name=name,
                feed_url=url,
                max_items=args.max_items_per_feed,
                fetch_html=args.fetch_html,
                timeout=args.feed_timeout,
            ))

    if args.dedupe:
        all_events = dedupe_events(all_events)

    # Sort newest first
    def _key(e: Dict[str, Any]) -> str:
        return str(e.get("published_at") or "")

    all_events.sort(key=_key, reverse=True)

    if args.output_format == "jsonl":
        save_events_jsonl(all_events, EVENTS_JSONL_PATH)
    else:
        save_events_json(all_events, EVENTS_JSON_PATH)


if __name__ == "__main__":
    main()

