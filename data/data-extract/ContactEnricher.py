#!/usr/bin/env python3
"""
ContactEnricher.py

Purpose
-------
Best-effort extraction of contact information for each RSS event, suitable for UI display
and downstream outreach workflows.

Conservative by design:
- Prioritizes public, site-owned contact methods (same domain as the article link).
- Extracts author name/profile if present in the RSS item.
- Extracts emails + contact/press/about URLs + social links.
- Enforces same-domain rule to avoid collecting unrelated contact details.

Input  (default):  ./Data/events_clean.jsonl
Output (default): ./Data/events_enriched.jsonl

Dependencies
------------
pip install requests beautifulsoup4 lxml

Usage
-----
# Fast mode (no network fetch)
python ContactEnricher.py

# Fetch article HTML (slower, better coverage)
python ContactEnricher.py --fetch-article

# Also fetch likely contact pages (same domain) (slowest, best coverage)
python ContactEnricher.py --fetch-article --fetch-contact-pages --sleep 0.2
"""

from __future__ import annotations

import argparse
import json
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple
from urllib.parse import urljoin, urlparse, urlsplit, urlunsplit

import requests
from bs4 import BeautifulSoup


SCRIPT_DIR = Path(__file__).resolve().parent
DATA_DIR = SCRIPT_DIR / "Data"
DEFAULT_INPUT = DATA_DIR / "events_clean.jsonl"
DEFAULT_OUTPUT = DATA_DIR / "events_enriched.jsonl"


EMAIL_RE = re.compile(r"\\b[A-Za-z0-9._%+\\-]+@[A-Za-z0-9.\\-]+\\.[A-Za-z]{2,}\\b")
SOCIAL_PATTERNS = {
    "x": re.compile(r"https?://(?:www\\.)?(?:x\\.com|twitter\\.com)/[A-Za-z0-9_]{1,30}"),
    "linkedin": re.compile(r"https?://(?:www\\.)?linkedin\\.com/(?:company|in)/[A-Za-z0-9\\-_%/]+"),
    "discord": re.compile(r"https?://(?:www\\.)?discord(?:app)?\\.com/(?:invite|channels)/[A-Za-z0-9\\-_/]+"),
    "telegram": re.compile(r"https?://(?:t\\.me|telegram\\.me)/[A-Za-z0-9_]+"),
    "github": re.compile(r"https?://(?:www\\.)?github\\.com/[A-Za-z0-9_.\\-]+"),
}

CONTACT_PATH_HINTS = ["/contact", "/contact-us", "/support", "/help", "/press", "/media", "/about", "/team"]

# Limit contact URLs to avoid runaway collection (e.g., press release archives)
MAX_CONTACT_URLS = 5

# Only allow a small set of canonical "contact-like" paths. Deny deep press-release/article paths.
CONTACT_URL_ALLOW_RE = re.compile(
    r"^/(contact|contact-us|contacts?|about|team|press|media)(/)?$",
    re.IGNORECASE,
)
CONTACT_URL_DENY_RE = re.compile(
    r"/press-releases?/[^/]+",  # individual press-release articles
    re.IGNORECASE,
)

def normalize_url(u: str) -> str:
    """Drop fragments and query params for stable de-duplication of contact-like pages."""
    try:
        p = urlsplit(u)
        return urlunsplit((p.scheme, p.netloc, p.path, "", ""))
    except Exception:
        return u

def is_contact_url_candidate(u: str, base_domain: str) -> bool:
    """
    Conservative contact URL filter:
      - same domain
      - path contains a contact hint
      - but only keep canonical endpoints (contact/about/team/press/media), not deep article paths
    """
    if not u or not base_domain or not same_domain(u, base_domain):
        return False
    try:
        path = (urlparse(u).path or "").strip()
        if not path:
            return False

        p = path.lower()
        if CONTACT_URL_DENY_RE.search(p):
            return False

        # If it's an exact canonical endpoint, allow
        if CONTACT_URL_ALLOW_RE.match(p):
            return True

        # Otherwise, allow only very shallow paths (one segment) that include hints
        # Example: /contact/ or /about-us/ is fine; /press-releases/some-article is not.
        if any(h in p for h in CONTACT_PATH_HINTS):
            segments = [s for s in p.split("/") if s]
            if len(segments) <= 2:
                return True
        return False
    except Exception:
        return False

def extract_mailto_emails(soup: "BeautifulSoup") -> List[str]:
    emails: List[str] = []
    try:
        for a in soup.find_all("a"):
            href = a.get("href") or ""
            if href.lower().startswith("mailto:"):
                addr = href.split(":", 1)[1].strip()
                # remove query parameters (mailto:foo@bar.com?subject=...)
                addr = addr.split("?", 1)[0].strip()
                if addr:
                    emails.append(addr)
    except Exception:
        pass
    return emails

def extract_jsonld_author_and_emails(html: str) -> Tuple[Optional[str], Optional[str], Set[str]]:
    """
    Best-effort JSON-LD parsing to extract author name/url and email fields where present.
    Handles objects, lists, and @graph structures.
    """
    found_emails: Set[str] = set()
    found_name: Optional[str] = None
    found_url: Optional[str] = None

    def walk(obj):
        nonlocal found_name, found_url
        if isinstance(obj, dict):
            # Direct email/name/url
            email = obj.get("email")
            if isinstance(email, str) and EMAIL_RE.search(email) and not is_bad_email(email):
                found_emails.add(email.strip())

            # Identify Person/Organization objects
            otype = obj.get("@type") or obj.get("type")
            if isinstance(otype, str):
                t = otype.lower()
            else:
                t = ""

            # author can be nested
            if "author" in obj:
                walk(obj["author"])

            if t in ("person", "organization"):
                name = obj.get("name")
                url = obj.get("url")
                if found_name is None and isinstance(name, str) and name.strip():
                    found_name = name.strip()
                if found_url is None and isinstance(url, str) and url.strip():
                    found_url = url.strip()

            # common wrappers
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
            raw = s.string or s.text or ""
            raw = raw.strip()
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


BAD_EMAIL_PREFIXES = (
    "noreply", "no-reply", "do-not-reply", "donotreply",
    "notifications@", "mailer-daemon"
)

BAD_EMAIL_DOMAINS = {"example.com", "email.com", "domain.com"}


@dataclass
class FetchConfig:
    fetch_article: bool
    fetch_contact_pages: bool
    timeout: int
    max_html_chars: int
    sleep_s: float


def iter_jsonl(path: Path) -> Iterable[Dict[str, Any]]:
    with path.open("r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            yield json.loads(line)


def write_jsonl(path: Path, records: Iterable[Dict[str, Any]]) -> int:
    path.parent.mkdir(parents=True, exist_ok=True)
    n = 0
    with path.open("w", encoding="utf-8") as f:
        for r in records:
            f.write(json.dumps(r, ensure_ascii=False) + "\\n")
            n += 1
    return n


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
        resp = session.get(url, timeout=timeout, headers={"User-Agent": "CalyxonAI-ContactEnricher/1.0"})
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


def enrich_one(event: Dict[str, Any], session: requests.Session, cfg: FetchConfig) -> Dict[str, Any]:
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

        # Email extraction:
        # - Always accept non-bad emails from contact/about/press pages (or when we fetched HTML),
        #   because publishers often use generic domains (e.g., gmail) for tips/press.
        # - Otherwise, prefer emails on the same domain to avoid pulling unrelated addresses.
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

        # Pull contact-like links (and mailto) if HTML
        if "<" in blob and ("href" in blob or "mailto:" in blob or "ld+json" in blob):
            try:
                soup = BeautifulSoup(blob, "lxml")

                # mailto: extraction
                for me in extract_mailto_emails(soup):
                    if not is_bad_email(me):
                        emails.add(me)

                # JSON-LD extraction (author/email) when available
                if "ld+json" in blob:
                    j_name, j_url, j_emails = extract_jsonld_author_and_emails(blob)
                    if j_name and not author_name:
                        author_name = j_name
                    if j_url and not author_url:
                        author_url = j_url
                    for je in j_emails:
                        if not is_bad_email(je):
                            emails.add(je)

                # Contact URL candidates (conservative + capped)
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

    # Existing fields (no network)
    for k in ("summary_html", "description_raw", "content_raw", "page_excerpt_raw", "categorization_text"):
        v = event.get(k)
        if isinstance(v, str) and v.strip():
            process_blob(k, v, link)

    fetched_any = False
    article_links: List[str] = []

    # Fetch article HTML if enabled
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

    # Fetch contact pages if enabled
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


def main() -> int:
    ap = argparse.ArgumentParser(description="Enrich events with contact info (best-effort, conservative).")
    ap.add_argument("--input", default=str(DEFAULT_INPUT), help=f"Input JSONL. Default: {DEFAULT_INPUT}")
    ap.add_argument("--output", default=str(DEFAULT_OUTPUT), help=f"Output JSONL. Default: {DEFAULT_OUTPUT}")
    ap.add_argument("--fetch-article", action="store_true", help="Fetch article HTML for better coverage (slower).")
    ap.add_argument("--fetch-contact-pages", action="store_true", help="Also fetch likely contact pages (same domain) (slower).")
    ap.add_argument("--timeout", type=int, default=15, help="HTTP timeout (seconds).")
    ap.add_argument("--max-html-chars", type=int, default=2_000_000, help="Max HTML chars kept per fetch.")
    ap.add_argument("--sleep", type=float, default=0.0, help="Sleep between fetches (seconds).")
    args = ap.parse_args()

    in_path = Path(args.input)
    out_path = Path(args.output)

    cfg = FetchConfig(
        fetch_article=bool(args.fetch_article),
        fetch_contact_pages=bool(args.fetch_contact_pages),
        timeout=int(args.timeout),
        max_html_chars=int(args.max_html_chars),
        sleep_s=float(args.sleep),
    )

    total = 0
    enriched: List[Dict[str, Any]] = []

    with requests.Session() as session:
        for event in iter_jsonl(in_path):
            total += 1
            enriched.append(enrich_one(event, session=session, cfg=cfg))

    written = write_jsonl(out_path, enriched)

    print(f"[ContactEnricher] Input:  {in_path}")
    print(f"[ContactEnricher] Output: {out_path}")
    print(f"[ContactEnricher] Records read:    {total}")
    print(f"[ContactEnricher] Records written: {written}")
    print(f"[ContactEnricher] Fetch article:       {'ON' if cfg.fetch_article else 'OFF'}")
    print(f"[ContactEnricher] Fetch contact pages: {'ON' if cfg.fetch_contact_pages else 'OFF'}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
