#!/usr/bin/env python3
"""Preprocess.py

Purpose
-------
Single preprocessing stage that merges:
  1) EventCleaner.py      (normalize RSS events, create AI-ready text fields, summary_html)
  2) ContactEnricher.py   (best-effort contact extraction)

Defaults
--------
Input : ./Data/events.json
Output: ./Data/events_enriched.jsonl

Optional checkpoint
-------------------
--clean-output allows writing the intermediate cleaned file (events_clean.jsonl) for debugging.

Dependencies
------------
pip install beautifulsoup4 lxml python-dateutil bleach requests

Notes
-----
This script is intentionally conservative:
- Cleaner stage dedupes by stable event_id (enabled by default; disable with --nodedupe)
- Contact stage prioritizes same-domain contact methods
"""

from __future__ import annotations

import argparse
import datetime as _dt
import hashlib
import html as _html
import json
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple
from urllib.parse import urljoin, urlparse, urlsplit, urlunsplit

import requests
from bs4 import BeautifulSoup
from dateutil import parser as dateparser

try:
    import bleach
except Exception:  # pragma: no cover
    bleach = None


# ---------------------------
# Paths / defaults
# ---------------------------

SCRIPT_DIR = Path(__file__).resolve().parent
DATA_DIR = SCRIPT_DIR / "Data"

DEFAULT_INPUT = DATA_DIR / "events.json"
DEFAULT_CLEAN_OUTPUT = DATA_DIR / "events_clean.jsonl"
DEFAULT_OUTPUT = DATA_DIR / "events_enriched.jsonl"

# Filter window
# Events older than this many days are dropped during preprocessing.
DEFAULT_MAX_AGE_DAYS = 60

# Lightweight noise filtering
# --------------------------
# The RSS collector intentionally gathers *all* events, while this stage
# can drop obvious low-signal items (e.g., pure price/TA/roundups) to reduce
# downstream AI costs.
#
# This filter is intentionally conservative: it only removes items that are
# very likely to be non-actionable news.


# ---------------------------
# Cleaner helpers (from EventCleaner.py)
# ---------------------------

_BOILERPLATE_PHRASES = [
    "subscribe",
    "sign up",
    "newsletter",
    "cookie",
    "privacy policy",
    "terms of service",
    "read more",
    "click here",
    "advertisement",
    "sponsored",
    "all rights reserved",
]

_WS_RE = re.compile(r"\s+")


# ---------------------------
# Conservative noise filter
# ---------------------------

# These patterns are intended to catch obvious low-signal market commentary
# (price predictions, technical analysis, roundups). They are NOT meant to
# remove legitimate product launches, partnerships, grants, listings, etc.
# 
# Made more lenient to pass more events (removed aggressive patterns that caught
# legitimate news with incidental price mentions).

NOISE_TITLE_PATTERNS: List[re.Pattern] = [
    re.compile(r"\bprice\s+prediction\b", re.IGNORECASE),
    re.compile(r"\btechnical\s+analysis\b", re.IGNORECASE),
    re.compile(r"\bchart\s+analysis\b", re.IGNORECASE),
    re.compile(r"\btrading\s+signals\b", re.IGNORECASE),
    re.compile(r"\b(?:buy|sell)\s+signal\b", re.IGNORECASE),
]

LOW_SIGNAL_DOMAINS = {
    # Keep collecting these sources, but their price/TA content is often noise.
    "bitcoinist.com",
    "newsbtc.com",
    "cryptopotato.com",
    "cryptonews.com",
}


def _noise_score(text: str) -> int:
    if not text:
        return 0
    score = 0
    for pat in NOISE_TITLE_PATTERNS:
        if pat.search(text):
            score += 1
    return score


def is_obvious_noise_item(title_text: str, summary_text: str, link: str) -> Tuple[bool, Optional[str]]:
    """Return (should_drop, reason).

    Conservative rule:
      - Drop if title hits any strong pattern, OR
      - Drop if low-signal domain AND title indicates price/TA.
    """
    t = (title_text or "").strip()
    s = (summary_text or "").strip()
    dom = get_domain(link or "")

    score_t = _noise_score(t)
    score_s = _noise_score(s)

    if score_t >= 1:
        return True, "noise:title_market_ta_or_roundup"

    if dom in LOW_SIGNAL_DOMAINS and (score_t + score_s) >= 1:
        return True, "noise:low_signal_domain_market_ta"

    return False, None


def is_too_old(published_iso: str, now_dt: _dt.datetime, max_age_days: int) -> Tuple[bool, Optional[str]]:
    try:
        dt = dateparser.parse(published_iso)
        if dt is None:
            return False, None
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=_dt.timezone.utc)
        dt = dt.astimezone(_dt.timezone.utc)
        age = now_dt - dt
        if age > _dt.timedelta(days=max_age_days):
            return True, f"old:{age.days}d"
    except Exception:
        return False, None
    return False, None


def html_to_text(html: str) -> str:
    """Convert HTML to mostly-plain text.

    Requirements (per client):
    - Remove HTML tags except paragraph structure.
    - Preserve links inline as 'text (url)' format.
    - Keep at most ~15000 characters after stripping.

    Notes:
    - This function intentionally keeps paragraph breaks (\n\n) so downstream
      models get more coherent context than a single collapsed line.
    """
    if not html:
        return ""

    soup = BeautifulSoup(html, "lxml")

    # Remove common non-content blocks.
    for tag in soup(["script", "style", "noscript", "svg"]):
        tag.decompose()
    for tag in soup.find_all(["nav", "footer", "header", "aside", "figure", "img"]):
        tag.decompose()

    # Preserve links inline: convert <a href="url">text</a> to 'text (url)'
    for link in soup.find_all("a"):
        href = link.get("href", "").strip()
        text = link.get_text(strip=True)
        if href and text:
            link.replace_with(f"{text} ({href})")
        elif text:
            link.replace_with(text)

    # Turn <br> into explicit breaks so we can recover paragraph structure.
    for br in soup.find_all("br"):
        br.replace_with("\n")

    # Prefer block-level elements to preserve natural paragraphs.
    blocks = soup.find_all(["p", "li", "blockquote", "h1", "h2", "h3", "h4", "h5", "h6"])
    paras: List[str] = []
    if blocks:
        for b in blocks:
            t = b.get_text(separator=" ", strip=True)
            if t:
                paras.append(t)
    else:
        raw = soup.get_text(separator="\n")
        paras = [p.strip() for p in re.split(r"\n{2,}", raw) if p and p.strip()]

    # Normalize paragraphs (no limit on paragraph count).
    cleaned_paras: List[str] = []
    for p in paras:
        p2 = _WS_RE.sub(" ", p).strip()
        if p2:
            cleaned_paras.append(p2)

    text = "\n\n".join(cleaned_paras).strip()
    if len(text) > 15000:
        cut = text[:15000].rstrip()
        # Avoid cutting in the middle of a word when feasible.
        if len(cut) > 50 and not cut.endswith((" ", "\n")):
            cut = cut.rsplit(" ", 1)[0].rstrip()
        text = cut

    return text


def normalize_text(text: str, max_chars: int = 15000) -> str:
    if not text:
        return ""
    # Preserve paragraph breaks if present, while still normalizing whitespace.
    raw = str(text)
    if "\n" in raw:
        paras = [p.strip() for p in re.split(r"\n{2,}", raw) if p and p.strip()]
        paras = [_WS_RE.sub(" ", p).strip() for p in paras if p and p.strip()]
        t = "\n\n".join(paras).strip()
    else:
        t = _WS_RE.sub(" ", raw).strip()

    low = t.lower()

    for phrase in _BOILERPLATE_PHRASES:
        idx = low.find(phrase)
        if idx != -1 and idx > 300:
            t = t[:idx].strip()
            low = t.lower()

    if len(t) > max_chars:
        t = t[:max_chars].rstrip()

    return t


def best_effort_parse_datetime(value: Any) -> Tuple[Optional[str], Optional[str]]:
    if value is None:
        return None, None
    if isinstance(value, (int, float)):
        try:
            dt = _dt.datetime.utcfromtimestamp(float(value)).replace(tzinfo=_dt.timezone.utc)
            return dt.isoformat(), "epoch"
        except Exception:
            return None, "unparsed"

    s = str(value).strip()
    if not s:
        return None, None

    try:
        dt = dateparser.parse(s)
        if dt is None:
            return None, "unparsed"
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=_dt.timezone.utc)
        return dt.astimezone(_dt.timezone.utc).isoformat(), "rss"
    except Exception:
        return None, "unparsed"


def stable_event_id(source: str, guid: str, link: str, published_iso: str, title: str) -> str:
    source = (source or "").strip().lower()
    guid = (guid or "").strip()
    link = (link or "").strip()
    published_iso = (published_iso or "").strip()
    title = (title or "").strip()
    basis = "|".join([source, guid or link or "", published_iso or "", title[:200]])
    return hashlib.sha256(basis.encode("utf-8", errors="ignore")).hexdigest()[:24]


def extract_fields(item: Dict[str, Any]) -> Dict[str, Any]:
    title_raw = item.get("title_raw") or item.get("title") or ""
    description_raw = (
        item.get("description_raw")
        or item.get("summary_raw")
        or item.get("description")
        or item.get("summary")
        or ""
    )
    content_raw = item.get("content_raw") or item.get("content") or item.get("content:encoded") or ""

    published_any = (
        item.get("published_at")
        or item.get("published")
        or item.get("pubDate")
        or item.get("date")
        or item.get("updated")
    )

    source = item.get("source") or item.get("source_name") or item.get("feed") or item.get("publisher") or ""
    link = item.get("link") or item.get("url") or item.get("source_link") or ""
    guid = item.get("guid") or item.get("id") or item.get("item_id") or ""

    return {
        "title_raw": title_raw,
        "description_raw": description_raw,
        "content_raw": content_raw,
        "published_any": published_any,
        "source": source,
        "link": link,
        "guid": guid,
    }


def build_categorization_text(title_text: str, summary_text: str, body_text: str, max_chars: int) -> str:
    parts = []
    if title_text:
        parts.append(title_text)
    if summary_text:
        parts.append(summary_text)
    composed = "\n".join(parts).strip()
    if len(composed) < max_chars // 2 and body_text:
        composed = (composed + "\n" + body_text).strip()
    if len(composed) > max_chars:
        composed = composed[:max_chars].rstrip()
    return composed


def iter_items_from_file(path: Path) -> Iterable[Dict[str, Any]]:
    suffix = path.suffix.lower()
    if suffix == ".jsonl":
        with path.open("r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                obj = json.loads(line)
                if isinstance(obj, dict):
                    yield obj
    elif suffix == ".json":
        with path.open("r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, list):
            for obj in data:
                if isinstance(obj, dict):
                    yield obj
        elif isinstance(data, dict):
            items = data.get("items") or data.get("events") or data.get("data")
            if isinstance(items, list):
                for obj in items:
                    if isinstance(obj, dict):
                        yield obj
            else:
                yield data
        else:
            raise ValueError("Unsupported JSON structure in input.")
    else:
        raise ValueError("Input must be .json or .jsonl")


# More aggressive HTML filtering: only allow minimal semantic tags (removed: a, ul, ol, li, code, blockquote)
ALLOWED_TAGS = ["p", "br", "b", "strong", "i", "em"]
ALLOWED_ATTRS = {}
ALLOWED_PROTOCOLS = ["http", "https", "mailto"]


def _bleach_link_callback(attrs, new=False):
    href = attrs.get((None, "href"), "")
    if href and not (href.startswith("http://") or href.startswith("https://") or href.startswith("mailto:")):
        attrs.pop((None, "href"), None)
    attrs[(None, "rel")] = "nofollow noopener noreferrer"
    attrs[(None, "target")] = "_blank"
    return attrs


def sanitize_summary_html(raw_html: str, max_chars: int = 1800) -> str:
    if not raw_html:
        return ""

    if bleach is None:
        text = html_to_text(raw_html)
        text = normalize_text(text, max_chars=max_chars)
        return f"<p>{_html.escape(text)}</p>" if text else ""

    soup = BeautifulSoup(raw_html, "lxml")
    for tag in soup(["script", "style", "noscript"]):
        tag.decompose()
    cleaned_html = str(soup)

    safe = bleach.clean(
        cleaned_html,
        tags=ALLOWED_TAGS,
        attributes=ALLOWED_ATTRS,
        protocols=ALLOWED_PROTOCOLS,
        strip=True,
    )

    safe = bleach.linkify(
        safe,
        callbacks=[_bleach_link_callback],
        skip_tags=["code"],
    )

    safe = safe.strip()
    if len(safe) > max_chars:
        safe = safe[:max_chars].rstrip()

    if safe and not safe.lstrip().startswith("<"):
        safe = f"<p>{safe}</p>"

    return safe


def clean_one_item(
    item: Dict[str, Any],
    now_iso: str,
    max_body_chars: int,
    max_categorization_chars: int,
    max_summary_html_chars: int,
) -> Dict[str, Any]:
    fields = extract_fields(item)

    title_raw = str(fields["title_raw"] or "")
    description_raw = str(fields["description_raw"] or "")
    content_raw = str(fields["content_raw"] or "")
    source = str(fields["source"] or "")
    link = str(fields["link"] or "")
    guid = str(fields["guid"] or "")

    published_iso, published_src = best_effort_parse_datetime(fields["published_any"])
    if not published_iso:
        published_iso = now_iso
        published_src = "fallback_now"

    title_text = normalize_text(html_to_text(title_raw), max_chars=400)
    summary_text = normalize_text(html_to_text(description_raw), max_chars=1200)
    body_text = normalize_text(html_to_text(content_raw), max_chars=max_body_chars)
    if not body_text and summary_text and len(summary_text) > 600:
        body_text = summary_text

    categorization_text = build_categorization_text(
        title_text=title_text,
        summary_text=summary_text,
        body_text=body_text,
        max_chars=max_categorization_chars,
    )

    summary_html_source = "description_raw" if description_raw else ("content_raw" if content_raw else "none")
    summary_html = sanitize_summary_html(description_raw or content_raw, max_chars=max_summary_html_chars)

    event_id = item.get("event_id") or stable_event_id(
        source=source,
        guid=guid,
        link=link,
        published_iso=published_iso,
        title=title_text or title_raw,
    )

    cleaned = dict(item)
    cleaned.update(
        {
            "event_id": event_id,
            "source": source,
            "link": link,
            "guid": guid,
            "published_at": published_iso,
            "published_at_source": published_src,
            "title_raw": title_raw,
            "description_raw": description_raw,
            "content_raw": content_raw,
            "title_text": title_text,
            "summary_text": summary_text,
            "body_text": body_text,
            "summary_html": summary_html,
            "summary_html_source": summary_html_source,
            "categorization_text": categorization_text,
        }
    )
    return cleaned


# ---------------------------
# Contact enrichment helpers (from ContactEnricher.py)
# ---------------------------

EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}\b")
SOCIAL_PATTERNS = {
    "x": re.compile(r"https?://(?:www\.)?(?:x\.com|twitter\.com)/[A-Za-z0-9_]{1,30}"),
    "linkedin": re.compile(r"https?://(?:www\.)?linkedin\.com/(?:company|in)/[A-Za-z0-9\-_%/]+"),
    "discord": re.compile(r"https?://(?:www\.)?discord(?:app)?\.com/(?:invite|channels)/[A-Za-z0-9\-_/]+"),
    "telegram": re.compile(r"https?://(?:t\.me|telegram\.me)/[A-Za-z0-9_]+"),
    "github": re.compile(r"https?://(?:www\.)?github\.com/[A-Za-z0-9_.\-]+"),
}

CONTACT_PATH_HINTS = ["/contact", "/contact-us", "/support", "/help", "/press", "/media", "/about", "/team"]

MAX_CONTACT_URLS = 5

CONTACT_URL_ALLOW_RE = re.compile(
    r"^/(contact|contact-us|contacts?|about|team|press|media)(/)?$",
    re.IGNORECASE,
)
CONTACT_URL_DENY_RE = re.compile(
    r"/press-releases?/[^/]+",
    re.IGNORECASE,
)


def normalize_url(u: str) -> str:
    try:
        p = urlsplit(u)
        return urlunsplit((p.scheme, p.netloc, p.path, "", ""))
    except Exception:
        return u


def get_domain(url: str) -> str:
    try:
        return (urlparse(url).hostname or "").lower()
    except Exception:
        return ""


def same_domain(candidate_url: str, base_domain: str) -> bool:
    d = get_domain(candidate_url)
    if not d or not base_domain:
        return False
    return d == base_domain or d.endswith("." + base_domain)


def is_contact_url_candidate(u: str, base_domain: str) -> bool:
    if not u or not base_domain or not same_domain(u, base_domain):
        return False
    try:
        path = (urlparse(u).path or "").strip()
        if not path:
            return False

        p = path.lower()
        if CONTACT_URL_DENY_RE.search(p):
            return False

        if CONTACT_URL_ALLOW_RE.match(p):
            return True

        if any(h in p for h in CONTACT_PATH_HINTS):
            segments = [s for s in p.split("/") if s]
            if len(segments) <= 2:
                return True
        return False
    except Exception:
        return False


BAD_EMAIL_PREFIXES = (
    "noreply",
    "no-reply",
    "do-not-reply",
    "donotreply",
    "notifications@",
    "mailer-daemon",
)

BAD_EMAIL_DOMAINS = {"example.com", "email.com", "domain.com"}


def is_bad_email(email: str) -> bool:
    e = email.strip().lower()
    if not e or "@" not in e:
        return True
    local, _, dom = e.partition("@")
    if dom in BAD_EMAIL_DOMAINS:
        return True
    for p in BAD_EMAIL_PREFIXES:
        if e.startswith(p) or local.startswith(p):
            return True
    return False


def extract_mailto_emails(soup: "BeautifulSoup") -> List[str]:
    emails: List[str] = []
    try:
        for a in soup.find_all("a"):
            href = a.get("href") or ""
            if href.lower().startswith("mailto:"):
                addr = href.split(":", 1)[1].strip()
                addr = addr.split("?", 1)[0].strip()
                if addr:
                    emails.append(addr)
    except Exception:
        pass
    return emails


def extract_jsonld_author_and_emails(html: str) -> Tuple[Optional[str], Optional[str], Set[str]]:
    found_emails: Set[str] = set()
    found_name: Optional[str] = None
    found_url: Optional[str] = None

    def walk(obj):
        nonlocal found_name, found_url
        if isinstance(obj, dict):
            email = obj.get("email")
            if isinstance(email, str) and EMAIL_RE.search(email) and not is_bad_email(email):
                found_emails.add(email.strip())

            otype = obj.get("@type") or obj.get("type")
            if isinstance(otype, str):
                t = otype.lower()
            else:
                t = ""

            if "author" in obj:
                walk(obj["author"])

            if t in ("person", "organization"):
                name = obj.get("name")
                url = obj.get("url")
                if found_name is None and isinstance(name, str) and name.strip():
                    found_name = name.strip()
                if found_url is None and isinstance(url, str) and url.strip():
                    found_url = url.strip()

            if "@graph" in obj:
                walk(obj["@graph"])

            for v in obj.values():
                walk(v)

        elif isinstance(obj, list):
            for it in obj:
                walk(it)

    try:
        soup = BeautifulSoup(html, "lxml")
        for s in soup.find_all("script"):
            t = (s.get("type") or "").lower()
            if "ld+json" not in t:
                continue
            raw = (s.string or s.text or "").strip()
            if not raw:
                continue
            try:
                data = json.loads(raw)
                walk(data)
            except Exception:
                continue
    except Exception:
        pass

    return found_name, found_url, found_emails


@dataclass
class FetchConfig:
    fetch_article: bool
    fetch_contact_pages: bool
    timeout: int
    max_html_chars: int
    sleep_s: float


def html_to_text_and_links(html: str, base_url: str) -> Tuple[str, List[str]]:
    if not html:
        return "", []
    soup = BeautifulSoup(html, "lxml")
    for tag in soup(["script", "style", "noscript"]):
        tag.decompose()

    links: List[str] = []
    for a in soup.find_all("a"):
        href = a.get("href")
        if not href:
            continue
        links.append(urljoin(base_url, href))

    text = soup.get_text(separator=" ")
    text = " ".join(text.split()).strip()
    return text, links


def fetch_html(session: requests.Session, url: str, timeout: int, max_chars: int) -> str:
    try:
        resp = session.get(url, timeout=timeout, headers={"User-Agent": "CalyxonAI-Preprocess/1.0"})
        if resp.status_code >= 400:
            return ""
        html = resp.text or ""
        if len(html) > max_chars:
            html = html[:max_chars]
        return html
    except Exception:
        return ""


def extract_author_fields(event: Dict[str, Any]) -> Tuple[Optional[str], Optional[str]]:
    for k in ("author", "author_name", "creator", "dc_creator"):
        v = event.get(k)
        if isinstance(v, str) and v.strip():
            return v.strip(), None

    raw = event.get("raw_entry") or {}
    if isinstance(raw, dict):
        for k in ("author", "creator", "dc:creator"):
            v = raw.get(k)
            if isinstance(v, str) and v.strip():
                return v.strip(), None

    authors = event.get("authors")
    if isinstance(authors, list) and authors:
        a0 = authors[0]
        if isinstance(a0, dict):
            name = (a0.get("name") or "").strip() or None
            url = (a0.get("href") or a0.get("url") or "").strip() or None
            return name, url

    return None, None


def pick_contact_page_candidates(links: List[str], base_url: str, base_domain: str) -> List[str]:
    candidates: List[str] = []

    for u in links:
        if not same_domain(u, base_domain):
            continue
        path = (urlparse(u).path or "").lower()
        if any(h in path for h in CONTACT_PATH_HINTS):
            candidates.append(u)

    if not candidates:
        for hint in CONTACT_PATH_HINTS:
            candidates.append(urljoin(base_url, hint))

    seen: Set[str] = set()
    out: List[str] = []
    for u in candidates:
        if u and u not in seen:
            seen.add(u)
            out.append(u)
    return out[:3]


def confidence_label(has_email: bool, has_contact_url: bool, has_author: bool, fetched: bool) -> str:
    score = 0
    if has_author:
        score += 1
    if has_contact_url:
        score += 2
    if has_email:
        score += 3
    if fetched:
        score += 1
    if score >= 6:
        return "high"
    if score >= 3:
        return "medium"
    return "low"


def enrich_contact_one(event: Dict[str, Any], session: requests.Session, cfg: FetchConfig) -> Dict[str, Any]:
    link = str(event.get("link") or "")
    base_domain = get_domain(link)

    author_name, author_url = extract_author_fields(event)

    emails: Set[str] = set()
    contact_urls: Set[str] = set()
    social: Dict[str, Set[str]] = {k: set() for k in SOCIAL_PATTERNS.keys()}
    sources_used: Set[str] = set()

    def process_blob(label: str, blob: str, base_url: str):
        nonlocal author_name, author_url
        if not blob:
            return
        sources_used.add(label)

        for e in EMAIL_RE.findall(blob):
            if is_bad_email(e):
                continue
            dom = e.split("@")[-1].lower()
            strong_context = any(x in label for x in ("contact", "about", "press", "article"))
            if strong_context:
                emails.add(e)
            elif base_domain and (dom == base_domain or dom.endswith("." + base_domain)):
                emails.add(e)

        for sk, pat in SOCIAL_PATTERNS.items():
            for u in pat.findall(blob):
                social[sk].add(u)

        if "<" in blob and ("href" in blob or "mailto:" in blob or "ld+json" in blob):
            try:
                soup = BeautifulSoup(blob, "lxml")

                for me in extract_mailto_emails(soup):
                    if not is_bad_email(me):
                        emails.add(me)

                if "ld+json" in blob:
                    j_name, j_url, j_emails = extract_jsonld_author_and_emails(blob)
                    if j_name and not author_name:
                        author_name = j_name
                    if j_url and not author_url:
                        author_url = j_url
                    for je in j_emails:
                        if not is_bad_email(je):
                            emails.add(je)

                for a in soup.find_all("a"):
                    href = a.get("href")
                    if not href:
                        continue
                    u = urljoin(base_url, href)
                    u_norm = normalize_url(u)
                    if base_domain and is_contact_url_candidate(u_norm, base_domain):
                        if len(contact_urls) < MAX_CONTACT_URLS:
                            contact_urls.add(u_norm)
            except Exception:
                pass

    for k in ("summary_html", "description_raw", "content_raw", "page_excerpt_raw", "categorization_text"):
        v = event.get(k)
        if isinstance(v, str) and v.strip():
            process_blob(k, v, link)

    fetched_any = False
    article_links: List[str] = []

    if cfg.fetch_article and link:
        html = fetch_html(session, link, timeout=cfg.timeout, max_chars=cfg.max_html_chars)
        if html:
            fetched_any = True
            text, links = html_to_text_and_links(html, link)
            article_links = links
            process_blob("article_html", html, link)
            process_blob("article_text", text, link)
        if cfg.sleep_s:
            time.sleep(cfg.sleep_s)

    if cfg.fetch_contact_pages and base_domain:
        candidates = pick_contact_page_candidates(article_links, link, base_domain)
        for cu in candidates:
            if not same_domain(cu, base_domain):
                continue
            html = fetch_html(session, cu, timeout=cfg.timeout, max_chars=cfg.max_html_chars)
            if not html:
                continue
            fetched_any = True
            text, _ = html_to_text_and_links(html, cu)
            process_blob("contact_page_html", html, cu)
            process_blob("contact_page_text", text, cu)
            contact_urls.add(cu)
            if cfg.sleep_s:
                time.sleep(cfg.sleep_s)

    social_out = {k: sorted(v) for k, v in social.items() if v}
    contact_urls_out = sorted([u for u in contact_urls if base_domain and is_contact_url_candidate(u, base_domain)])[:MAX_CONTACT_URLS]

    conf = confidence_label(
        has_email=bool(emails),
        has_contact_url=bool(contact_urls_out),
        has_author=bool(author_name),
        fetched=fetched_any,
    )

    event["contact"] = {
        "author_name": author_name,
        "author_url": author_url,
        "emails": sorted(emails),
        "contact_urls": contact_urls_out,
        "social": social_out,
        "confidence": conf,
        "sources": sorted(sources_used),
        "domain": base_domain or None,
    }
    return event


def write_jsonl_line(f, obj: Dict[str, Any]) -> None:
    f.write(json.dumps(obj, ensure_ascii=False) + "\n")


def main() -> int:
    ap = argparse.ArgumentParser(
        description="Preprocess pipeline: clean events then enrich with contact information."
    )

    # IO
    ap.add_argument("--input", default=str(DEFAULT_INPUT), help=f"Input events (.json or .jsonl). Default: {DEFAULT_INPUT}")
    ap.add_argument(
        "--output",
        default=str(DEFAULT_OUTPUT),
        help=f"Output JSONL with contact block. Default: {DEFAULT_OUTPUT}",
    )
    ap.add_argument(
        "--clean-output",
        default="",
        help=f"Optional intermediate cleaned JSONL path. Example: {DEFAULT_CLEAN_OUTPUT}",
    )

    # Filtering knobs (defaults chosen to work without CLI usage)
    ap.add_argument(
        "--max-age-days",
        type=int,
        default=DEFAULT_MAX_AGE_DAYS,
        help=f"Drop events older than this many days. Default: {DEFAULT_MAX_AGE_DAYS}",
    )
    ap.add_argument(
        "--disable-noise-filter",
        action="store_true",
        help="Disable conservative market/TA/roundup noise filtering.",
    )
    ap.add_argument(
        "--keep-filtered",
        action="store_true",
        help="Write filtered-out items too, marked with preprocess_filtered_out=true (debug).",
    )

    # Cleaner knobs
    ap.add_argument("--max-body-chars", type=int, default=1800, help="Max chars for cleaned body_text")
    ap.add_argument("--max-categorization-chars", type=int, default=1800, help="Max chars for categorization_text")
    ap.add_argument("--max-summary-html-chars", type=int, default=2000, help="Max chars for summary_html")
    ap.add_argument("--nodedupe", action="store_true", help="Disable de-duplication (dedupe is ON by default)")

    # Contact enrichment knobs
    ap.add_argument("--fetch-article", action="store_true", help="Fetch article HTML for better contact coverage (slower).")
    ap.add_argument("--fetch-contact-pages", action="store_true", help="Also fetch likely contact pages (same domain) (slower).")
    ap.add_argument("--timeout", type=int, default=15, help="HTTP timeout (seconds).")
    ap.add_argument("--max-html-chars", type=int, default=2_000_000, help="Max HTML chars kept per fetch.")
    ap.add_argument("--sleep", type=float, default=0.0, help="Sleep between fetches (seconds).")
    args = ap.parse_args()

    DATA_DIR.mkdir(parents=True, exist_ok=True)

    in_path = Path(args.input)
    out_path = Path(args.output)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    clean_out_path = Path(args.clean_output) if args.clean_output else None
    if clean_out_path:
        clean_out_path.parent.mkdir(parents=True, exist_ok=True)

    if not in_path.exists():
        print(f"[Preprocess] ERROR: input not found: {in_path}")
        return 2

    dedupe_enabled = not bool(args.nodedupe)
    seen: Set[str] = set()
    now_dt = _dt.datetime.now(tz=_dt.timezone.utc)
    now_iso = now_dt.isoformat()

    cfg = FetchConfig(
        fetch_article=bool(args.fetch_article),
        fetch_contact_pages=bool(args.fetch_contact_pages),
        timeout=int(args.timeout),
        max_html_chars=int(args.max_html_chars),
        sleep_s=float(args.sleep),
    )

    total_read = 0
    total_cleaned = 0
    total_written = 0
    total_filtered_old = 0
    total_filtered_noise = 0

    clean_f = clean_out_path.open("w", encoding="utf-8") if clean_out_path else None
    try:
        with requests.Session() as session, out_path.open("w", encoding="utf-8") as fout:
            for item in iter_items_from_file(in_path):
                total_read += 1
                cleaned = clean_one_item(
                    item=item,
                    now_iso=now_iso,
                    max_body_chars=int(args.max_body_chars),
                    max_categorization_chars=int(args.max_categorization_chars),
                    max_summary_html_chars=int(args.max_summary_html_chars),
                )

                eid = str(cleaned.get("event_id") or "")
                if dedupe_enabled:
                    if eid and eid in seen:
                        continue
                    if eid:
                        seen.add(eid)

                total_cleaned += 1
                if clean_f is not None:
                    write_jsonl_line(clean_f, cleaned)

                # Age filtering (default: drop older than DEFAULT_MAX_AGE_DAYS)
                too_old, old_reason = is_too_old(
                    published_iso=str(cleaned.get("published_at") or ""),
                    now_dt=now_dt,
                    max_age_days=int(args.max_age_days),
                )
                if too_old:
                    total_filtered_old += 1
                    if not bool(args.keep_filtered):
                        continue
                    cleaned["preprocess_filtered_out"] = True
                    cleaned["preprocess_filter_reason"] = old_reason or "old"
                    cleaned["contact"] = {"skipped": True}
                    write_jsonl_line(fout, cleaned)
                    total_written += 1
                    continue

                # Conservative noise filtering
                if not bool(args.disable_noise_filter):
                    drop, why = is_obvious_noise_item(
                        title_text=str(cleaned.get("title_text") or ""),
                        summary_text=str(cleaned.get("summary_text") or ""),
                        link=str(cleaned.get("link") or ""),
                    )
                    if drop:
                        total_filtered_noise += 1
                        if not bool(args.keep_filtered):
                            continue
                        cleaned["preprocess_filtered_out"] = True
                        cleaned["preprocess_filter_reason"] = why or "noise"
                        cleaned["contact"] = {"skipped": True}
                        write_jsonl_line(fout, cleaned)
                        total_written += 1
                        continue

                enriched = enrich_contact_one(cleaned, session=session, cfg=cfg)
                write_jsonl_line(fout, enriched)
                total_written += 1

                if total_written > 0 and total_written % 100 == 0:
                    print(f"[Preprocess] written={total_written}")

    finally:
        if clean_f is not None:
            clean_f.close()

    print(f"[Preprocess] Input:  {in_path}")
    if clean_out_path:
        print(f"[Preprocess] Clean output: {clean_out_path}")
    print(f"[Preprocess] Output: {out_path}")
    print(f"[Preprocess] Records read:    {total_read}")
    print(f"[Preprocess] Records cleaned: {total_cleaned}")
    print(f"[Preprocess] Records written: {total_written}")
    print(f"[Preprocess] Filtered (old):   {total_filtered_old} (>{int(args.max_age_days)} days)")
    if not bool(args.disable_noise_filter):
        print(f"[Preprocess] Filtered (noise): {total_filtered_noise} (market/TA/roundup)")
    else:
        print("[Preprocess] Filtered (noise): DISABLED")
    print(f"[Preprocess] Dedupe: {'ON' if dedupe_enabled else 'OFF'}")
    print(f"[Preprocess] Fetch article:       {'ON' if cfg.fetch_article else 'OFF'}")
    print(f"[Preprocess] Fetch contact pages: {'ON' if cfg.fetch_contact_pages else 'OFF'}")
    if bleach is None:
        print("[Preprocess] NOTE: 'bleach' not installed. summary_html is plain-text escaped. Install bleach for real HTML sanitization.")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
