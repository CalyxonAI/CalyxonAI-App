#!/usr/bin/env python3
"""
Funding_RSS_Collector.py

Fixes in this build:
- Correct regex escaping (previous version had double-escaped backslashes, causing re.PatternError).
- Keeps the stricter entity cleaning/validation to reduce false project/partner strings.
- Paths anchored to script folder (BASE_DIR) so it runs from any CWD.
- Better date normalization (uses feedparser parsed timestamps when available).
- Uses a single requests.Session() for HTML fetch connection pooling (performance).
"""

import json
import logging
import os
import re
import socket
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import feedparser
import requests
from bs4 import BeautifulSoup

# ------------- Logging -------------

logging.basicConfig(level=logging.INFO, format="[%(asctime)s] [%(levelname)s] %(message)s")
logger = logging.getLogger("web3_rss")

# ------------- Paths / Config -------------

BASE_DIR = Path(__file__).resolve().parent
CONFIG_PATH = BASE_DIR / "funding_rss_sources.json"

DATA_DIR = BASE_DIR / "Data"
EVENTS_OUTPUT_PATH = DATA_DIR / "events.json"
FUNDING_OUTPUT_PATH = DATA_DIR / "funding.json"

HTML_SCRAPE_ENABLED = os.environ.get("HTML_SCRAPE_ENABLED", "1") == "1"
try:
    MAX_HTML_FETCHES = int(os.environ.get("MAX_HTML_FETCHES", "200"))
except ValueError:
    MAX_HTML_FETCHES = 200

_html_fetch_count = 0

HTML_TAG_RE = re.compile(r"<[^>]+>")

# Connection pooling for HTML fetches
_SESSION = requests.Session()
_SESSION.headers.update({"User-Agent": "Mozilla/5.0 (compatible; Web3IntelBot/1.0)"})


# ---------------- Utilities ----------------

def clean_html_like(text: str) -> str:
    if not text:
        return ""
    text = re.sub(HTML_TAG_RE, "", text)
    text = text.replace("&amp;", "&").replace("&nbsp;", " ")
    return " ".join(text.split())


_BAD_TOKENS = {
    "must", "should", "could", "would", "will", "may", "might",
    "evolve", "benefits", "benefit", "light", "first", "but",
    "expand", "expands", "expanding", "democratized", "democratised",
    "announces", "announced", "launch", "launches", "launched",
    "build", "builds", "building", "introduces", "introduction",
    "kicking", "include", "includes", "including"
}

_CONNECTOR_PHRASES = [
    " to ", " for ", " with ", " on ", " in ", " into ",
    " has ", " have ", " will ", " is ", " are ", " as part of "
]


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


# ---------------- Date parsing ----------------

def _dt_from_parsed_tuple(t: Optional[Tuple]) -> Optional[datetime]:
    if not t:
        return None
    try:
        return datetime(*t[:6], tzinfo=UTC)
    except Exception:
        return None


def parse_announcement_date(pub_date_str: Optional[str], entry: Optional[dict] = None) -> Optional[str]:
    # Prefer feedparser parsed tuple
    if entry:
        dt = _dt_from_parsed_tuple(entry.get("published_parsed")) or _dt_from_parsed_tuple(entry.get("updated_parsed"))
        if dt:
            return dt.date().isoformat()

    if not pub_date_str:
        return None

    try:
        t = feedparser._parse_date(pub_date_str)
        dt = _dt_from_parsed_tuple(t)
        return dt.date().isoformat() if dt else None
    except Exception:
        return None


# ---------------- HTML article extraction ----------------

def fetch_article_title_and_excerpt(url: str) -> Tuple[Optional[str], Optional[str]]:
    global _html_fetch_count
    if not HTML_SCRAPE_ENABLED or _html_fetch_count >= MAX_HTML_FETCHES:
        return None, None

    _html_fetch_count += 1
    try:
        resp = _SESSION.get(url, timeout=8)
        resp.raise_for_status()
    except Exception as e:
        logger.debug(f"Could not fetch article HTML for {url}: {e}")
        return None, None

    soup = BeautifulSoup(resp.text, "html.parser")

    title_text = None
    h1 = soup.find("h1")
    if h1 and h1.get_text(strip=True):
        title_text = h1.get_text(strip=True)

    if not title_text:
        og = soup.find("meta", property="og:title")
        if og and og.get("content"):
            title_text = og["content"].strip()

    if not title_text and soup.title and soup.title.get_text(strip=True):
        title_text = soup.title.get_text(strip=True)

    MAX_WORDS = 500
    pieces = []
    total = 0
    for p in soup.find_all("p"):
        txt = p.get_text(" ", strip=True)
        if not txt or len(txt) < 40:
            continue
        words = txt.split()
        remain = MAX_WORDS - total
        if remain <= 0:
            break
        if len(words) > remain:
            words = words[:remain]
            txt = " ".join(words)
        pieces.append(txt)
        total += len(words)
        if total >= MAX_WORDS:
            break

    excerpt = " ".join(pieces) if pieces else None
    return title_text, excerpt


# ---------------- Funding detection ----------------
# IMPORTANT: correct escaping (single backslashes inside raw string)
FUNDING_REGEX = re.compile(
    r"(?P<project>[\w\-\&\s\.]+?)\s+(raises|raised|lands?|bags?|secures?|closes?)\s+"
    r"(?P<amount>\$?\d[\d,\.]*)\s*(?P<unit>k|K|thousand|m|M|mm|MM|million|b|B|bn|BN|billion)?",
    re.IGNORECASE,
)

def parse_funding_amount(amount_str: str, unit: Optional[str]) -> float:
    if not amount_str:
        return 0.0
    amount_str = amount_str.replace("$", "").replace(",", "")
    try:
        base = float(amount_str)
    except ValueError:
        return 0.0
    u = (unit or "").lower().strip()
    if u in ("k", "thousand"):
        return base * 1_000
    if u in ("m", "mm", "million"):
        return base * 1_000_000
    if u in ("b", "bn", "billion"):
        return base * 1_000_000_000
    return base


def parse_funding_event_from_text(title: str, description: str, link: str, pub_date: Optional[str], source: str, entry: Optional[dict]) -> Optional[Dict[str, Any]]:
    text = f"{clean_html_like(title)}. {clean_html_like(description)}"
    m = FUNDING_REGEX.search(text)
    if not m:
        return None

    project_name = clean_entity_name(m.group("project") or "")
    if not is_reasonable_entity(project_name):
        return None

    amount_usd = parse_funding_amount(m.group("amount") or "", m.group("unit"))
    if amount_usd <= 0:
        return None

    ann = parse_announcement_date(pub_date, entry)
    return {
        "id": f"funding:{project_name}:{link}",
        "event_type": "funding",
        "project_name": project_name,
        "project_slug": project_name.lower().replace(" ", "-"),
        "amount_raised_usd": amount_usd,
        "raised_currency": "USD",
        "announcement_date": ann,
        "source_name": source,
        "source_url": link,
        "created_at": datetime.now(UTC).isoformat(),
        "raw": {"title": title, "description": description, "pubDate": pub_date},
    }


# ---------------- Partnership detection ----------------

ENTITY_PATTERN = r"[A-Z][\w\-\& ]{1,80}"

_PARTNER_PATTERN = re.compile(
    rf"({ENTITY_PATTERN})\s+"
    r"(partners? up\s+with|partners?\s+with|partnered\s+with|teams?\s+up\s+with|teamed\s+up\s+with|"
    r"collaborat(?:es|ed)\s+with|integrat(?:es|ed)\s+with|joins?\s+forces\s+with)"
    rf"\s+({ENTITY_PATTERN})",
    re.IGNORECASE,
)

def parse_partnership_events_from_text(title: str, description: str, link: str, pub_date: Optional[str], source: str, entry: Optional[dict]) -> List[Dict[str, Any]]:
    clean_title = clean_html_like(title)
    clean_desc = clean_html_like(description)
    text = f"{clean_title}. {clean_desc}"

    matches = list(_PARTNER_PATTERN.finditer(text))
    if not matches:
        return []

    ann = parse_announcement_date(pub_date, entry)
    out: List[Dict[str, Any]] = []

    for m in matches:
        left = clean_entity_name(m.group(1))
        right = clean_entity_name(m.group(3))
        verb = (m.group(2) or "").lower()

        if not (is_reasonable_entity(left) and is_reasonable_entity(right)):
            continue

        project = left
        partner = right
        if right and clean_title.lower().startswith(right.lower()):
            project, partner = right, left

        out.append({
            "id": f"partnership:{project}:{partner}:{link}",
            "event_type": "partnership",
            "project_name": project,
            "project_slug": project.lower().replace(" ", "-"),
            "partner_name": partner,
            "partner_slug": partner.lower().replace(" ", "-"),
            "partnership_verb": verb,
            "announcement_date": ann,
            "source_name": source,
            "source_url": link,
            "created_at": datetime.now(UTC).isoformat(),
            "raw": {"title": title, "description": description, "pubDate": pub_date},
        })

    return out


# ---------------- Expansion detection ----------------

_EXP_PATTERNS = [
    (re.compile(rf"({ENTITY_PATTERN})\s+expands?\s+to\s+({ENTITY_PATTERN})", re.IGNORECASE), "expands to"),
    (re.compile(rf"({ENTITY_PATTERN})\s+launches?\s+in\s+({ENTITY_PATTERN})", re.IGNORECASE), "launches in"),
    (re.compile(rf"({ENTITY_PATTERN})\s+deploys?\s+on\s+({ENTITY_PATTERN})", re.IGNORECASE), "deploys on"),
    (re.compile(rf"({ENTITY_PATTERN})\s+goes?\s+live\s+on\s+({ENTITY_PATTERN})", re.IGNORECASE), "goes live on"),
]

def parse_expansion_events_from_text(title: str, description: str, link: str, pub_date: Optional[str], source: str, entry: Optional[dict]) -> List[Dict[str, Any]]:
    clean_title = clean_html_like(title)
    clean_desc = clean_html_like(description)
    text = f"{clean_title}. {clean_desc}"

    ann = parse_announcement_date(pub_date, entry)
    out: List[Dict[str, Any]] = []

    for regex, verb in _EXP_PATTERNS:
        for m in regex.finditer(text):
            left = clean_entity_name(m.group(1))
            right = clean_entity_name(m.group(2))
            if not (is_reasonable_entity(left) and is_reasonable_entity(right)):
                continue
            out.append({
                "id": f"expansion:{left}:{right}:{link}",
                "event_type": "expansion",
                "project_name": left,
                "project_slug": left.lower().replace(" ", "-"),
                "expansion_target": right,
                "expansion_verb": verb,
                "announcement_date": ann,
                "source_name": source,
                "source_url": link,
                "created_at": datetime.now(UTC).isoformat(),
                "raw": {"title": title, "description": description, "pubDate": pub_date},
            })

    return out


# ---------------- Orchestrator ----------------

def extract_events_from_article(title: str, description: str, link: str, pub_date: Optional[str], source: str, entry: Optional[dict]) -> List[Dict[str, Any]]:
    events: List[Dict[str, Any]] = []
    fe = parse_funding_event_from_text(title, description, link, pub_date, source, entry)
    if fe:
        events.append(fe)
    events.extend(parse_partnership_events_from_text(title, description, link, pub_date, source, entry))
    events.extend(parse_expansion_events_from_text(title, description, link, pub_date, source, entry))
    return events


def load_rss_sources(config_path: Path) -> List[Dict[str, str]]:
    if not config_path.exists():
        logger.warning(f"Config file {config_path.name} not found. Using empty source list.")
        return []
    with config_path.open("r", encoding="utf-8") as f:
        sources = json.load(f)
    if not isinstance(sources, list):
        logger.error("Config must be a JSON list of sources.")
        return []
    logger.info(f"Loaded {len(sources)} RSS sources from {config_path}")
    return sources


def collect_events_from_feed(source: Dict[str, str]) -> List[Dict[str, Any]]:
    url = source["url"]
    name = source.get("name", url)
    logger.info(f"Fetching RSS feed: {name} ({url})")

    old_timeout = socket.getdefaulttimeout()
    socket.setdefaulttimeout(20)

    try:
        feed = feedparser.parse(url)
        if feed.bozo:
            ex = getattr(feed, "bozo_exception", None)
            if ex:
                logger.info(f"Feed parsing issue for {url}: {ex}")

        events: List[Dict[str, Any]] = []
        for entry in feed.entries:
            title = (entry.get("title") or "").strip()
            description = (entry.get("summary") or entry.get("description") or "").strip()
            link = (entry.get("link") or "").strip()
            pub_date = (entry.get("published") or entry.get("pubDate") or entry.get("updated") or "").strip()

            if not title or not link:
                continue

            article_title_full, article_text_excerpt = fetch_article_title_and_excerpt(link)

            item_events = extract_events_from_article(title, description, link, pub_date, name, entry)
            for ev in item_events:
                ev["article_title_full"] = article_title_full or clean_html_like(title)
                ev["article_text_excerpt"] = article_text_excerpt or clean_html_like(description)

            events.extend(item_events)

        logger.info(f"Detected {len(events)} event(s) from feed: {name}")
        return events

    except socket.timeout:
        logger.error(f"Timeout while fetching RSS feed: {name} ({url}) - skipping this feed")
        return []
    except Exception as e:
        logger.error(f"Error fetching RSS feed {name} ({url}): {e} - skipping this feed")
        return []
    finally:
        socket.setdefaulttimeout(old_timeout)


def collect_all_events(sources: List[Dict[str, str]]) -> List[Dict[str, Any]]:
    all_events: List[Dict[str, Any]] = []
    seen = set()
    for src in sources:
        for ev in collect_events_from_feed(src):
            eid = ev.get("id")
            if eid and eid in seen:
                continue
            if eid:
                seen.add(eid)
            all_events.append(ev)
    logger.info(f"Total unique events collected from all feeds: {len(all_events)}")
    return all_events


def save_events(events: List[Dict[str, Any]], path: Path, label: str):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        json.dump(events, f, ensure_ascii=False, indent=2)
    logger.info(f"Saved {len(events)} {label} to {path}")


def main():
    sources = load_rss_sources(CONFIG_PATH)
    if not sources:
        logger.error("No RSS sources configured. Exiting.")
        return

    events = collect_all_events(sources)
    save_events(events, EVENTS_OUTPUT_PATH, "events")

    funding_events = [e for e in events if (e.get("event_type") == "funding")]
    save_events(funding_events, FUNDING_OUTPUT_PATH, "funding events")


if __name__ == "__main__":
    main()
