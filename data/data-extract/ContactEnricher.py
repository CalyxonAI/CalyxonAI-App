#!/usr/bin/env python3
"""
ContactEnricher.py (defaults: fetch article + contact pages)

Purpose
-------
Best-effort extraction of contact information for each RSS event, suitable for UI display
and downstream outreach workflows.

DEFAULT BEHAVIOR (per your request)
-----------------------------------
- Fetch article HTML: ON
- Fetch likely contact pages: ON
- Sleep between fetches: 0.3 seconds

You can disable at runtime with:
- --no-fetch-article
- --no-fetch-contact-pages
- --sleep <seconds>

Input  (default):  ./Data/events_clean.jsonl
Output (default): ./Data/events_enriched.jsonl

Dependencies
------------
pip install requests beautifulsoup4 lxml

Usage
-----
# Default (fetch article + contact pages, sleep 0.3)
python ContactEnricher.py

# Disable contact page crawl
python ContactEnricher.py --no-fetch-contact-pages

# Disable all fetching (fastest)
python ContactEnricher.py --no-fetch-article --no-fetch-contact-pages

# Change politeness delay
python ContactEnricher.py --sleep 0.1
"""

from __future__ import annotations

import argparse
import json
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple
from urllib.parse import urljoin, urlparse

import requests
from bs4 import BeautifulSoup

progress_every = 10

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
    with path.open("w", encoding="utf-8", newline="\n") as f:
        for r in records:
            f.write(json.dumps(r, ensure_ascii=False))
            f.write("\n")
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
        if not blob:
            return
        sources_used.add(label)

        for e in EMAIL_RE.findall(blob):
            if is_bad_email(e):
                continue
            if not base_domain:
                continue
            dom = e.split("@")[-1].lower()
            if dom == base_domain or dom.endswith("." + base_domain):
                emails.add(e)

        for sk, pat in SOCIAL_PATTERNS.items():
            for u in pat.findall(blob):
                social[sk].add(u)

        # Pull contact-like links if HTML
        if "<" in blob and "href" in blob:
            try:
                soup = BeautifulSoup(blob, "lxml")
                for a in soup.find_all("a"):
                    href = a.get("href")
                    if not href:
                        continue
                    u = urljoin(base_url, href)
                    if base_domain and same_domain(u, base_domain):
                        path = (urlparse(u).path or "").lower()
                        if any(h in path for h in CONTACT_PATH_HINTS):
                            contact_urls.add(u)
            except Exception:
                pass

    # Existing fields (no network)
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
    contact_urls_out = sorted([u for u in contact_urls if base_domain and same_domain(u, base_domain)])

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

    # Defaults requested: fetching ON
    ap.add_argument("--no-fetch-article", action="store_true", help="Disable fetching article HTML (default is ON).")
    ap.add_argument("--no-fetch-contact-pages", action="store_true", help="Disable fetching contact pages (default is ON).")

    ap.add_argument("--timeout", type=int, default=15, help="HTTP timeout (seconds).")
    ap.add_argument("--max-html-chars", type=int, default=2_000_000, help="Max HTML chars kept per fetch.")
    ap.add_argument("--sleep", type=float, default=0.3, help="Sleep between fetches (seconds). Default: 0.3")
    args = ap.parse_args()

    cfg = FetchConfig(
        fetch_article=not bool(args.no_fetch_article),
        fetch_contact_pages=not bool(args.no_fetch_contact_pages),
        timeout=int(args.timeout),
        max_html_chars=int(args.max_html_chars),
        sleep_s=float(args.sleep),
    )

    in_path = Path(args.input)
    out_path = Path(args.output)

    total = 0
    enriched: List[Dict[str, Any]] = []
    t0 = time.perf_counter()

    with requests.Session() as session:
        for event in iter_jsonl(in_path):
            total += 1
            if total % progress_every == 0:
                elapsed = time.perf_counter() - t0
                rate = (total / elapsed) if elapsed > 0 else 0.0
                print(f"[ContactEnricher] {total} events processed | elapsed={elapsed:.1f}s | avg_rate={rate:.2f} events/s")
            enriched.append(enrich_one(event, session=session, cfg=cfg))

    written = write_jsonl(out_path, enriched)

    print(f"[ContactEnricher] Input:  {in_path}")
    print(f"[ContactEnricher] Output: {out_path}")
    print(f"[ContactEnricher] Records read:    {total}")
    print(f"[ContactEnricher] Records written: {written}")
    print(f"[ContactEnricher] Fetch article:       {'ON' if cfg.fetch_article else 'OFF'}")
    print(f"[ContactEnricher] Fetch contact pages: {'ON' if cfg.fetch_contact_pages else 'OFF'}")
    print(f"[ContactEnricher] Sleep: {cfg.sleep_s}s")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())

