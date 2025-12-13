#!/usr/bin/env python3
"""
Module 2: Web3 Intelligence (RSS-based, multi-event, WITH HTML scraping for article context)

Step 1: RSS-based discovery
- Read a config file funding_rss_sources.json
- For each RSS feed, fetch items (title, description, link, pubDate, source)

Step 2: Event detection from RSS text
- Use title + description
- Detect:
    - Funding events        ("raises $X million", "seed round", etc.)
    - Partnerships          ("X partners with Y", "collaborates with", etc.)
    - Expansion / growth    ("expands to", "launches in", "deploys on", etc.)

Each detected event has:
- event_type: "funding", "partnership", "expansion", ...
- project_name, source_url, announcement_date, raw title/description, etc.
- PLUS: article_title_full, article_text_excerpt (from HTML)

Saves:
- All events into Data/events.json
- Funding-only subset into Data/funding.json (for backward compatibility)
"""

import json
import logging
import re
import os
from pathlib import Path
from datetime import datetime, UTC
from typing import List, Dict, Any, Optional
import socket

import feedparser
import requests
from bs4 import BeautifulSoup


# ------------- Logging -------------

logging.basicConfig(
    level=logging.INFO,
    format="[%(asctime)s] [%(levelname)s] %(message)s",
)
logger = logging.getLogger("web3_rss")


# ------------- Paths & Config -------------

# Base directory = folder where this script lives
BASE_DIR = Path(__file__).resolve().parent

# Config file is alongside this script:
#   App/data/data-extract/funding_rss_sources.json
CONFIG_PATH = BASE_DIR / "funding_rss_sources.json"

# Data dir is:
#   App/data/data-extract/Data
DATA_DIR = BASE_DIR / "Data"
EVENTS_OUTPUT_PATH = DATA_DIR / "events.json"
FUNDING_OUTPUT_PATH = DATA_DIR / "funding.json"  # backward compatibility

# --- HTML scraping controls (performance knob) ---
# Set HTML_SCRAPE_ENABLED=0 in the environment to completely disable article HTML fetching.
# Adjust MAX_HTML_FETCHES to cap how many articles we hit per run.
HTML_SCRAPE_ENABLED = os.environ.get("HTML_SCRAPE_ENABLED", "1") == "1"
try:
    MAX_HTML_FETCHES = int(os.environ.get("MAX_HTML_FETCHES", "200"))
except ValueError:
    MAX_HTML_FETCHES = 200

_html_fetch_count = 0

HTML_TAG_RE = re.compile(r"<[^>]+>")


def clean_html_like(text: str) -> str:
    """
    Remove simple HTML tags and common entities.
    This fixes issues like project_name starting with '<p style=...'.
    """
    if not text:
        return ""
    text = re.sub(HTML_TAG_RE, "", text)
    text = text.replace("&amp;", "&").replace("&nbsp;", " ")
    return " ".join(text.split())


def clean_entity_name(name: str) -> str:
    """
    Clean up entity names like project/partner/target:
    - Strip HTML
    - Remove leading/trailing punctuation and filler
    - Remove common news boilerplate like "The post ..."
    - Cut off headline suffixes after ' - ', ' | ', ':', etc.
    - Cut off trailing clauses introduced by ' to / for / with / on / in / into / has / will / is'
    - Limit to a small number of tokens (to avoid long phrases)
    """
    if not name:
        return ""
    name = clean_html_like(name)
    name = name.strip(" \t-,:.!?")

    # Remove leading boilerplate phrases
    lowered = name.lower()
    for prefix in ["the post ", "breaking: ", "news: "]:
        if lowered.startswith(prefix):
            name = name[len(prefix):].lstrip(" \t-,:.!?")
            lowered = name.lower()
            break

    # Cut at common headline separators
    for sep in [" - ", " — ", " – ", " | ", ": "]:
        if sep in name:
            name = name.split(sep)[0].strip(" \t-,:.!?")
            lowered = name.lower()
            break

    # Cut at internal connectors that usually start a clause, keeping only the head entity
    connector_phrases = [
        " to ",
        " for ",
        " with ",
        " on ",
        " in ",
        " into ",
        " has ",
        " will ",
        " is ",
    ]
    lowered = name.lower()
    for conn in connector_phrases:
        idx = lowered.find(conn)
        if idx != -1:
            name = name[:idx].strip(" \t-,:.!?")
            lowered = name.lower()
            break

    # If the name ends with connectors like "for", "to", "with", trim that dangling word
    tokens = name.split()
    if tokens and tokens[-1].lower() in {"for", "to", "with", "on"}:
        tokens = tokens[:-1]

    # Limit to at most 4 tokens
    if len(tokens) > 4:
        tokens = tokens[:4]

    name = " ".join(tokens)
    return name


def is_reasonable_entity(name: str) -> bool:
    """
    Simple sanity check to avoid garbage entity names.
    """
    if not name:
        return False
    name = name.strip()
    if not name:
        return False
    if len(name) < 3 and " " not in name:
        return False
    if name.lower() in {"and", "or", "the"}:
        return False
    return True


def fetch_article_title_and_excerpt(url: str):
    """
    Fetch the article HTML and extract:
    - the main <h1> (or <title> / og:title fallback)
    - a text excerpt built from the first <p> paragraphs (up to ~500 words)

    Returns (article_title_full, article_text_excerpt), either can be None.
    We keep this BEST-EFFORT: failures are logged at debug level and we fall back
    to RSS title/description.

    This function is gated by HTML_SCRAPE_ENABLED and MAX_HTML_FETCHES to avoid
    hammering news sites or slowing down the pipeline.
    """
    global _html_fetch_count

    if not HTML_SCRAPE_ENABLED:
        return None, None

    if _html_fetch_count >= MAX_HTML_FETCHES:
        return None, None

    _html_fetch_count += 1

    try:
        resp = requests.get(
            url,
            timeout=8,
            headers={
                "User-Agent": "Mozilla/5.0 (compatible; Web3IntelBot/1.0)"
            },
        )
        resp.raise_for_status()
    except Exception as e:
        logger.debug(f"Could not fetch article HTML for {url}: {e}")
        return None, None

    soup = BeautifulSoup(resp.text, "html.parser")

    # --- Title ---
    title_text = None

    # 1) Try <h1>
    h1 = soup.find("h1")
    if h1 and h1.get_text(strip=True):
        title_text = h1.get_text(strip=True)

    # 2) Try og:title
    if not title_text:
        og = soup.find("meta", property="og:title")
        if og and og.get("content"):
            title_text = og["content"].strip()

    # 3) Fallback: <title>
    if not title_text:
        if soup.title and soup.title.get_text(strip=True):
            title_text = soup.title.get_text(strip=True)

    # --- Excerpt ---
    MAX_WORDS = 500
    paragraphs = soup.find_all("p")

    pieces = []
    total_words = 0

    for p in paragraphs:
        txt = p.get_text(" ", strip=True)
        if not txt:
            continue

        if len(txt) < 40:
            continue

        words = txt.split()
        if not words:
            continue

        remaining = MAX_WORDS - total_words
        if remaining <= 0:
            break

        if len(words) > remaining:
            # Truncate this paragraph to fit the limit
            words = words[:remaining]
            txt = " ".join(words)

        pieces.append(txt)
        total_words += len(words)

        if total_words >= MAX_WORDS:
            break

    excerpt = " ".join(pieces) if pieces else None

    return title_text, excerpt


def load_rss_sources(config_path: Path) -> List[Dict[str, str]]:
    if not config_path.exists():
        logger.warning(f"Config file {config_path} not found. Using empty source list.")
        return []
    with config_path.open("r", encoding="utf-8") as f:
        sources = json.load(f)
    if not isinstance(sources, list):
        logger.error("Config file must be a JSON list of sources.")
        return []
    logger.info(f"Loaded {len(sources)} RSS sources from {config_path}")
    return sources


# ---------------- Date Parsing ----------------

def parse_announcement_date(pub_date: Optional[str]) -> Optional[str]:
    """
    Normalize RSS pubDate into an ISO-8601 date string (YYYY-MM-DD).
    """
    if not pub_date:
        return None

    try:
        dt = feedparser._parse_date(pub_date)
        if dt is None:
            return None
        dt = datetime(*dt[:6], tzinfo=UTC)
        return dt.date().isoformat()
    except Exception:
        return None


# ---------------- Funding detection ----------------

FUNDING_REGEX = re.compile(
    r"""
    (?P<project>[\w\-\&\s\.]+?)   # project name (lazy)
    \s+
    (raises|raised|lands?|bags?|secures?|closes?) # funding verb
    \s+
    (?P<amount>\$?\d[\d,\.]*)     # amount like $10M or 10,000,000
    \s*
    (?P<unit>k|K|thousand|m|M|mm|MM|million|b|B|bn|BN|billion)?  # unit
    """,
    re.IGNORECASE | re.VERBOSE,
)


def parse_funding_amount(amount_str: str, unit: Optional[str]) -> float:
    if not amount_str:
        return 0.0
    amount_str = amount_str.replace("$", "").replace(",", "")
    try:
        base = float(amount_str.replace(",", ""))
    except ValueError:
        return 0.0

    unit = (unit or "").lower().strip()

    if unit in ("k", "thousand"):
        return base * 1_000

    if unit in ("million", "m", "mm", "mio"):
        return base * 1_000_000

    if unit in ("billion", "bn", "b"):
        return base * 1_000_000_000

    # No explicit unit -> assume the amount_str is already in full units (e.g. 50000000)
    return base


def parse_funding_event_from_text(
    title: str,
    description: str,
    link: str,
    pub_date: Optional[str],
    source_name: str,
) -> Optional[Dict[str, Any]]:
    text = f"{clean_html_like(title)}. {clean_html_like(description)}"
    m = FUNDING_REGEX.search(text)
    if not m:
        return None

    project_raw = m.group("project") or ""
    amount_str = m.group("amount") or ""
    unit_str = m.group("unit")

    project_name = clean_entity_name(project_raw)
    if not is_reasonable_entity(project_name):
        return None

    amount_usd = parse_funding_amount(amount_str, unit_str)
    if amount_usd <= 0:
        return None

    announcement_date_iso = parse_announcement_date(pub_date)

    event: Dict[str, Any] = {
        "id": f"funding:{project_name}:{link}",
        "event_type": "funding",
        "project_name": project_name,
        "project_slug": project_name.lower().replace(" ", "-"),
        "website": None,
        "round_type": None,
        "amount_raised_usd": amount_usd,
        "raised_currency": "USD",
        "raised_amount_original": amount_usd,
        "announcement_date": announcement_date_iso,
        "investors_lead": [],
        "investors_others": [],
        "sector_tags": [],
        "source_name": source_name,
        "source_url": link,
        "created_at": datetime.now(UTC).isoformat(),
        "raw": {
            "title": title,
            "description": description,
            "pubDate": pub_date,
        },
    }
    return event


# ------------- Partnership detection -------------

ENTITY_PATTERN = r"[A-Z][\w\-\& ]{1,80}"


def parse_partnership_events_from_text(
    title: str,
    description: str,
    link: str,
    pub_date: Optional[str],
    source_name: str,
) -> List[Dict[str, Any]]:
    """
    Detect partnership events like "X partners with Y".
    """
    clean_title = clean_html_like(title)
    clean_desc = clean_html_like(description)
    text = f"{clean_title}. {clean_desc}"

    events: List[Dict[str, Any]] = []
    if not text:
        return events

    pattern = re.compile(
        rf"({ENTITY_PATTERN})\s+"
        r"(partners? up\s+with|partners?\s+with|partnered\s+with|"
        r"teams?\s+up\s+with|teamed\s+up\s+with|"
        r"collaborat(?:es|ed)\s+with|"
        r"integrat(?:es|ed)\s+with|"
        r"joins?\s+forces\s+with)"
        rf"\s+({ENTITY_PATTERN})",
        re.IGNORECASE,
    )

    matches = list(pattern.finditer(text))
    if not matches:
        return events

    announcement_date_iso = parse_announcement_date(pub_date)

    for m in matches:
        left_raw = m.group(1)
        verb = m.group(2)
        right_raw = m.group(3)

        left = clean_entity_name(left_raw)
        right = clean_entity_name(right_raw)
        if not left or not right:
            continue

        project_candidate = left
        partner_candidate = right

        if left and left in clean_title and clean_title.index(left) == 0:
            project_candidate = left
            partner_candidate = right
        elif right and right in clean_title and clean_title.index(right) == 0:
            project_candidate = right
            partner_candidate = left

        project_name = clean_entity_name(project_candidate)
        partner_name = clean_entity_name(partner_candidate)

        if not is_reasonable_entity(project_name) or not is_reasonable_entity(partner_name):
            continue

        event: Dict[str, Any] = {
            "id": f"partnership:{project_name}:{partner_name}:{link}",
            "event_type": "partnership",
            "project_name": project_name,
            "project_slug": project_name.lower().replace(" ", "-"),
            "partner_name": partner_name,
            "partner_slug": partner_name.lower().replace(" ", "-"),
            "partnership_verb": verb.lower(),
            "announcement_date": announcement_date_iso,
            "source_name": source_name,
            "source_url": link,
            "created_at": datetime.now(UTC).isoformat(),
            "raw": {
                "title": title,
                "description": description,
                "pubDate": pub_date,
            },
        }
        events.append(event)

    return events


# ------------- Expansion / growth detection -------------

def parse_expansion_events_from_text(
    title: str,
    description: str,
    link: str,
    pub_date: Optional[str],
    source_name: str,
) -> List[Dict[str, Any]]:
    """
    Detect expansion / growth events like:
    - "X expands to Y"
    - "X launches in Y"
    - "X deploys on Y"
    """
    clean_title = clean_html_like(title)
    clean_desc = clean_html_like(description)
    text = f"{clean_title}. {clean_desc}"

    events: List[Dict[str, Any]] = []
    if not text:
        return events

    patterns = [
        (r"({entity})\s+expands?\s+to\s+({entity})", "expands to"),
        (r"({entity})\s+launches?\s+in\s+({entity})", "launches in"),
        (r"({entity})\s+deploys?\s+on\s+({entity})", "deploys on"),
        (r"({entity})\s+goes?\s+live\s+on\s+({entity})", "goes live on"),
    ]
    compiled = [
        (re.compile(pat.format(entity=ENTITY_PATTERN), re.IGNORECASE), verb)
        for pat, verb in patterns
    ]

    announcement_date_iso = parse_announcement_date(pub_date)

    for regex, verb in compiled:
        for m in regex.finditer(text):
            left_raw = m.group(1)
            right_raw = m.group(2)

            left = clean_entity_name(left_raw)
            right = clean_entity_name(right_raw)
            if not left or not right:
                continue

            project_name = left
            expansion_target = right

            if not is_reasonable_entity(project_name) or not is_reasonable_entity(expansion_target):
                continue

            event: Dict[str, Any] = {
                "id": f"expansion:{project_name}:{expansion_target}:{link}",
                "event_type": "expansion",
                "project_name": project_name,
                "project_slug": project_name.lower().replace(" ", "-"),
                "expansion_target": expansion_target,
                "expansion_verb": verb,
                "announcement_date": announcement_date_iso,
                "source_name": source_name,
                "source_url": link,
                "created_at": datetime.now(UTC).isoformat(),
                "raw": {
                    "title": title,
                    "description": description,
                    "pubDate": pub_date,
                },
            }
            events.append(event)

    return events


# ------------- Article-to-events orchestrator -------------

def extract_events_from_article(
    title: str,
    description: str,
    link: str,
    pub_date: Optional[str],
    source_name: str,
) -> List[Dict[str, Any]]:
    events: List[Dict[str, Any]] = []

    funding_event = parse_funding_event_from_text(
        title=title,
        description=description,
        link=link,
        pub_date=pub_date,
        source_name=source_name,
    )
    if funding_event:
        events.append(funding_event)

    partnership_events = parse_partnership_events_from_text(
        title=title,
        description=description,
        link=link,
        pub_date=pub_date,
        source_name=source_name,
    )
    events.extend(partnership_events)

    expansion_events = parse_expansion_events_from_text(
        title=title,
        description=description,
        link=link,
        pub_date=pub_date,
        source_name=source_name,
    )
    events.extend(expansion_events)

    return events


def collect_events_from_feed(source: Dict[str, str]) -> List[Dict[str, Any]]:
    url = source["url"]
    name = source.get("name", url)
    logger.info(f"Fetching RSS feed: {name} ({url})")

    old_timeout = socket.getdefaulttimeout()
    socket.setdefaulttimeout(20)

    try:
        feed = feedparser.parse(url)
        if feed.bozo:
            msg = getattr(feed, "bozo_exception", None)
            if msg:
                logger.info(f"Feed parsing issue for {url}: {msg}")

        events: List[Dict[str, Any]] = []

        for entry in feed.entries:
            title = entry.get("title", "").strip()
            description = (
                entry.get("summary", "").strip()
                or entry.get("description", "").strip()
            )
            link = entry.get("link", "")
            pub_date = entry.get("published", "") or entry.get("pubDate", "")

            if not title or not link:
                continue

            # Fetch full article HTML to get full title + excerpt (~500 words)
            article_title_full, article_text_excerpt = fetch_article_title_and_excerpt(link)

            item_events = extract_events_from_article(
                title=title,
                description=description,
                link=link,
                pub_date=pub_date,
                source_name=name,
            )

            # Attach article context to each event from this RSS item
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
    seen_ids = set()

    for src in sources:
        src_events = collect_events_from_feed(src)
        for ev in src_events:
            ev_id = ev.get("id")
            if not ev_id:
                all_events.append(ev)
                continue
            if ev_id in seen_ids:
                continue
            seen_ids.add(ev_id)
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

    # Save all events (funding + partnerships + expansions)
    save_events(events, EVENTS_OUTPUT_PATH, label="events")

    # Backward-compatible funding-only file
    funding_events = [e for e in events if e.get("event_type") == "funding"]
    save_events(funding_events, FUNDING_OUTPUT_PATH, label="funding events")


if __name__ == "__main__":
    main()

