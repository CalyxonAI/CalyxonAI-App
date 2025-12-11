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
from pathlib import Path
from datetime import datetime, UTC
from typing import List, Dict, Any, Optional
import socket
import os

import feedparser
import requests
from bs4 import BeautifulSoup


# ------------- Logging -------------

logging.basicConfig(
    level=logging.INFO,
    format="[%(asctime)s] [%(levelname)s] %(message)s",
)
logger = logging.getLogger("web3_rss")


# ------------- Config -------------

CONFIG_PATH = Path("funding_rss_sources.json")
DATA_DIR = Path("Data")
EVENTS_OUTPUT_PATH = DATA_DIR / "events.json"
FUNDING_OUTPUT_PATH = DATA_DIR / "funding.json"  # backward compatibility

HTML_TAG_RE = re.compile(r"<[^>]+>")


# Optional rules config (for funding keyword tuning; used later)
RULES_CONFIG_PATH = DATA_DIR / "funding_rules_config.json"


def _load_rules_config() -> Dict[str, Any]:
    if RULES_CONFIG_PATH.is_file():
        try:
            with RULES_CONFIG_PATH.open("r", encoding="utf-8") as f:
                return json.load(f)
        except Exception as e:
            logger.warning(f"Could not load {RULES_CONFIG_PATH}: {e}")
    return {}


_RULES_CONFIG = _load_rules_config()

# Default keyword sets for funding detection
DEFAULT_FUNDING_POSITIVE_KEYWORDS = [
    "seed round",
    "pre-seed",
    "pre seed",
    "series a",
    "series b",
    "series c",
    "series d",
    "series e",
    "funding round",
    "equity round",
    "raises funding",
    "raised funding",
    "venture round",
    "token sale",
    "private sale",
    "strategic round",
    "bridge round",
]

DEFAULT_FUNDING_WEAK_POSITIVE_KEYWORDS = [
    "seed funding",
    "series funding",
    "venture funding",
]

DEFAULT_FUNDING_NEGATIVE_KEYWORDS = [
    "etf",
    "etfs",
    "exchange traded fund",
    "exchange-traded fund",
    "assets under management",
    "aum",
    "donation",
    "donations",
    "charity",
    "relief fund",
    "grant program",
    "grants program",
    "total funding volume",
    "global funding volume",
    "market report",
    "quarterly funding report",
]

FUNDING_POSITIVE_KEYWORDS = _RULES_CONFIG.get(
    "funding_positive_keywords", DEFAULT_FUNDING_POSITIVE_KEYWORDS
)
FUNDING_WEAK_POSITIVE_KEYWORDS = _RULES_CONFIG.get(
    "funding_weak_positive_keywords", DEFAULT_FUNDING_WEAK_POSITIVE_KEYWORDS
)
FUNDING_NEGATIVE_KEYWORDS = _RULES_CONFIG.get(
    "funding_negative_keywords", DEFAULT_FUNDING_NEGATIVE_KEYWORDS
)

# HTML scraping controls (performance)
HTML_SCRAPE_ENABLED = os.environ.get("HTML_SCRAPE_ENABLED", "1") == "1"
MAX_HTML_FETCHES = int(os.environ.get("MAX_HTML_FETCHES", "200"))
_html_fetch_count = 0



def clean_html_like(text: str) -> str:
    """
    Remove simple HTML tags and common entities.
    This fixes issues like project_name starting with '<p style=...'.
    """
    if not text:
        return ""
    text = HTML_TAG_RE.sub(" ", text)
    text = text.replace("&nbsp;", " ")
    text = text.replace("&amp;", "&")
    text = re.sub(r"\s+", " ", text)
    return text.strip()


def clean_entity_name(name: str) -> str:
    """
    Clean up entity names like project/partner/target:
    - Strip HTML
    - Remove leading/trailing punctuation and filler
    - Cut off headline suffixes after ' - ', ' | ', etc.
    - Limit to a small number of tokens (to avoid long phrases)
    - Remove WordPress-style prefixes like 'The post'
    - Trim trailing phrases like 'for X', 'to Y' to keep the core entity
    """
    if not name:
        return ""
    name = clean_html_like(name)
    name = name.strip(" \t-,:.!?")

    # Remove WordPress/Medium style prefix "The post X"
    lowered = name.lower()
    if lowered.startswith("the post "):
        name = name[9:].lstrip()
        lowered = name.lower()

    # Cut at common headline separators
    for sep in [" - ", " — ", " – ", " | ", ": "]:
        if sep in name:
            name = name.split(sep)[0].strip(" \t-,:.!?")
            break

    # Drop trailing explanatory phrases like "for cost-effective payments"
    # or "to strengthen security"
    name = re.sub(r"\s+(for|to)\b.+$", "", name, flags=re.IGNORECASE).strip(" \t-,:.!?")

    # Limit to at most 4 tokens
    tokens = name.split()
    if len(tokens) > 4:
        name = " ".join(tokens[:4])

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
    """
    global _html_fetch_count

    # ---- performance guardrails ----
    if not HTML_SCRAPE_ENABLED:
        # HTML scraping disabled; caller will fall back to RSS fields
        return None, None

    if _html_fetch_count >= MAX_HTML_FETCHES:
        # Hard cap per run
        return None, None

    _html_fetch_count += 1
    # --------------------------------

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
    if not title_text and soup.title and soup.title.get_text(strip=True):
        title_text = soup.title.get_text(strip=True)

    # --- Excerpt (first few paragraphs up to 500 words) ---
    pieces: List[str] = []
    total_words = 0
    MAX_WORDS = 500

    for p in soup.find_all("p"):
        txt = p.get_text(" ", strip=True)
        # Skip very short / nav-like bits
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
    logger.info(f"Loaded {len(sources)} RSS sources from {config_path}")
    return sources


# ------------- Shared helpers -------------

def slugify(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.strip().lower()).strip("-")


def parse_announcement_date(pub_date: Optional[str]) -> Optional[str]:
    """
    Parse RSS pubDate / published into YYYY-MM-DD (UTC date).
    """
    if not pub_date:
        return None
    try:
        dt_tuple = feedparser._parse_date(pub_date)  # type: ignore[attr-defined]
        if not dt_tuple:
            return None
        dt = datetime(*dt_tuple[:6])
        return dt.date().isoformat()
    except Exception:
        return None


def make_event_id(event_type: str, project_name: str, url: str, extra: str = "") -> str:
    """
    Stable-ish ID based on event type, project, URL, and optional extra (e.g. partner).
    """
    base = slugify(project_name) or "unknown-project"
    extra_slug = slugify(extra) if extra else ""
    key = f"{event_type}:{project_name}:{url}:{extra}"
    suffix = abs(hash(key)) % (10**9)
    if extra_slug:
        return f"{event_type}-{base}-{extra_slug}-{suffix}"
    return f"{event_type}-{base}-{suffix}"


# ------------- Funding detection helpers -------------

ROUND_KEYWORDS = [
    "pre-seed",
    "seed",
    "series a",
    "series b",
    "series c",
    "series d",
    "strategic round",
    "private round",
    "public sale",
    "token sale",
    "funding round",
    "venture round",
]


def is_probable_startup_round(text: str) -> bool:
    """
    Filter out ETF flows, global funding summaries, donations, etc.
    We only keep items that look like clear funding rounds.

    Keyword sets are configurable via Data/funding_rules_config.json
    (override funding_positive_keywords, funding_weak_positive_keywords,
    funding_negative_keywords).
    """
    if not text:
        return False

    t = text.lower()

    # Negative first: exclude macro stats, ETFs, charities, etc.
    if any(n in t for n in FUNDING_NEGATIVE_KEYWORDS):
        return False

    # Strong positive patterns
    if any(p in t for p in FUNDING_POSITIVE_KEYWORDS):
        return True

    # Weak positive phrases + "raises"
    if any(w in t for w in FUNDING_WEAK_POSITIVE_KEYWORDS) and "raises" in t:
        return True

    return False


def normalize_amount(amount_str: str, unit: str) -> float:
    """
    Convert strings like:
      - 10, 10.5
      - $10m, $10M, $10 million
      - $1b, $1B, $1 bn, $1 billion
      - $500k, $500K, $500 thousand
    into float USD.
    """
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

    return base


def detect_round_type(text: str) -> Optional[str]:
    lower = text.lower()
    for kw in ROUND_KEYWORDS:
        if kw in lower:
            return kw.title()
    return None


def parse_funding_event_from_text(
    title: str,
    description: str,
    link: str,
    pub_date: Optional[str],
    source_name: str,
) -> Optional[Dict[str, Any]]:
    """
    Detect a funding event from title + description.
    Returns a single event dict with event_type='funding' or None.
    """
    clean_title = clean_html_like(title)
    clean_desc = clean_html_like(description)
    text = f"{clean_title}. {clean_desc}"

    if not is_probable_startup_round(text):
        return None

    context_pattern = re.compile(
        r"([A-Z][A-Za-z0-9&()\-\s]{1,80})\s+"
        r"(has\s+raised|raises|raised|"
        r"secures|secured|"
        r"closes|closed|"
        r"lands|landed|"
        r"bags|bagged|"
        r"snags|snagged|"
        r"scores|scored)"
        r"\s+\$(\d[\d,.]*)"
        r"(?:\s*(k|thousand|million|billion|m|bn|b))?",
        re.IGNORECASE,
    )

    match = context_pattern.search(text)
    project_name: Optional[str] = None
    amount_str: Optional[str] = None
    unit: Optional[str] = None

    if match:
        project_name = clean_entity_name(match.group(1))
        amount_str = match.group(3)
        unit = match.group(4) or ""
    else:
        amount_pattern = re.compile(
            r"\$(\d[\d,.]*)"
            r"(?:\s*(k|thousand|million|billion|m|bn|b))?",
            re.IGNORECASE,
        )
        funding_keywords = ["seed", "series", "round", "funding", "investment"]

        sentences = re.split(r"[.!?]\s+", text)
        fallback_found = False

        for sent in sentences:
            if "$" not in sent:
                continue
            lower_sent = sent.lower()
            if not any(kw in lower_sent for kw in funding_keywords):
                continue

            m_amt = amount_pattern.search(sent)
            if not m_amt:
                continue

            amount_str = m_amt.group(1)
            unit = m_amt.group(2) or ""

            if not unit:
                window = lower_sent[m_amt.end(): m_amt.end() + 40]
                if "billion" in window:
                    unit = "billion"
                elif "million" in window:
                    unit = "million"
                elif "thousand" in window:
                    unit = "thousand"

            title_clean = clean_title
            trigger_words = [
                "raises", "raised", "has raised",
                "secures", "secured",
                "closes", "closed",
                "lands", "landed",
                "bags", "bagged",
                "snags", "snagged",
                "scores", "scored",
                "secures funding", "lands funding",
            ]
            lower_title = title_clean.lower()
            cut_pos: Optional[int] = None
            for tw in trigger_words:
                idx = lower_title.find(tw)
                if idx != -1:
                    cut_pos = idx
                    break

            if cut_pos is not None:
                proj = title_clean[:cut_pos]
            else:
                title_words = title_clean.split()
                if title_words:
                    proj = title_words[0]
                else:
                    words = clean_html_like(sent).strip().split()
                    proj = " ".join(words[:5])

            project_name = clean_entity_name(proj)
            if project_name.lower().startswith(("the ", "this ", "that ", "these ", "those ", "a ", "an ")):
                title_words = title_clean.split()
                if title_words:
                    project_name = clean_entity_name(title_words[0])

            fallback_found = True
            break

        if not fallback_found:
            return None

    if not project_name or not amount_str:
        return None

    bad_prefixes = ("<", "as ", "we are ", "after securing ", "following ", "according ")
    if project_name.lower().startswith(bad_prefixes):
        words = clean_title.split()
        project_name = clean_entity_name(" ".join(words[:3]))
        if not project_name:
            return None

    amount_usd = normalize_amount(amount_str, unit or "")
    MAX_SINGLE_ROUND_USD = 20_000_000_000
    if amount_usd <= 0 or amount_usd > MAX_SINGLE_ROUND_USD:
        return None

    round_type = detect_round_type(text)
    announcement_date_iso = parse_announcement_date(pub_date)

    event: Dict[str, Any] = {
        "id": make_event_id("funding", project_name, link),
        "event_type": "funding",
        "project_name": project_name,
        "project_slug": slugify(project_name),
        "website": None,
        "round_type": round_type,
        "amount_raised_usd": amount_usd,
        "raised_currency": "USD",
        "raised_amount_original": amount_usd,
        "announcement_date": announcement_date_iso,
        "investors_lead": [],
        "investors_others": [],
        "sector_tags": [],
        "chain_tags": [],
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

ENTITY_TOKEN = r"[A-Z][A-Za-z0-9&()\-]*"
ENTITY_PATTERN = rf"{ENTITY_TOKEN}(?:\s+(?:{ENTITY_TOKEN}|of|the|and|&))*"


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
            "id": make_event_id("partnership", project_name, link, extra=partner_name),
            "event_type": "partnership",
            "project_name": project_name,
            "project_slug": slugify(project_name),
            "partner_name": partner_name,
            "partner_slug": slugify(partner_name),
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
    - "X enters the Y market"
    """
    clean_title = clean_html_like(title)
    clean_desc = clean_html_like(description)
    text = f"{clean_title}. {clean_desc}"

    events: List[Dict[str, Any]] = []
    if not text:
        return events

    patterns = [
        re.compile(
            rf"({ENTITY_PATTERN})\s+"
            r"(expands?\s+(?:to|into))\s+"
            rf"({ENTITY_PATTERN})",
            re.IGNORECASE,
        ),
        re.compile(
            rf"({ENTITY_PATTERN})\s+"
            r"(launches?\s+(?:in|on))\s+"
            rf"({ENTITY_PATTERN})",
            re.IGNORECASE,
        ),
        re.compile(
            rf"({ENTITY_PATTERN})\s+"
            r"(deploys?\s+on)\s+"
            rf"({ENTITY_PATTERN})",
            re.IGNORECASE,
        ),
        re.compile(
            rf"({ENTITY_PATTERN})\s+"
            r"(enters?\s+the)\s+"
            rf"({ENTITY_PATTERN})\s+market",
            re.IGNORECASE,
        ),
    ]

    announcement_date_iso = parse_announcement_date(pub_date)

    for pat in patterns:
        for m in pat.finditer(text):
            left_raw = m.group(1)
            verb = m.group(2)
            target_raw = m.group(3)

            project_name = clean_entity_name(left_raw)
            expansion_target = clean_entity_name(target_raw)
            if not is_reasonable_entity(project_name) or not is_reasonable_entity(expansion_target):
                continue

            expansion_verb = verb.lower()

            event: Dict[str, Any] = {
                "id": make_event_id("expansion", project_name, link, extra=expansion_target),
                "event_type": "expansion",
                "project_name": project_name,
                "project_slug": slugify(project_name),
                "expansion_target": expansion_target,
                "expansion_verb": expansion_verb,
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


# ------------- Core multi-event extraction -------------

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
    socket.setdefaulttimeout(10)

    try:
        feed = feedparser.parse(url)

        if feed.bozo:
            ex = feed.bozo_exception
            msg = str(ex)

            if "is not an XML media type" in msg:
                logger.warning(
                    f"{name} at {url} returns HTML instead of RSS "
                    f"(bozo_exception: {msg}). Skipping this source."
                )
                return []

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

    for src in sources:
        events = collect_events_from_feed(src)
        all_events.extend(events)

    unique: Dict[str, Dict[str, Any]] = {}
    for e in all_events:
        unique[e["id"]] = e

    deduped = list(unique.values())
    logger.info(f"Total unique events collected from all feeds: {len(deduped)}")
    return deduped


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

