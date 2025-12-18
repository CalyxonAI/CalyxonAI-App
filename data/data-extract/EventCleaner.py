#!/usr/bin/env python3
"""
EventCleaner.py (with summary_html)

Adds:
- summary_html: sanitized HTML for UI rendering (safe subset, safe links)

Keeps:
- summary_text: plain text for AI
- categorization_text: plain text blob

Defaults:
- Input:  ./Data/events.json
- Output: ./Data/events_clean.jsonl
- Dedupe: ON by default (disable with --nodedupe)

Dependencies
------------
pip install beautifulsoup4 lxml python-dateutil bleach

Usage
-----
python EventCleaner.py
python EventCleaner.py --nodedupe
"""

from __future__ import annotations

import argparse
import datetime as _dt
import hashlib
import html as _html
import json
import re
from pathlib import Path
from typing import Any, Dict, Iterable, Optional, Tuple

from bs4 import BeautifulSoup
from dateutil import parser as dateparser

try:
    import bleach
except Exception:  # pragma: no cover
    bleach = None


SCRIPT_DIR = Path(__file__).resolve().parent
DATA_DIR = SCRIPT_DIR / "Data"
DEFAULT_INPUT = DATA_DIR / "events.json"
DEFAULT_OUTPUT = DATA_DIR / "events_clean.jsonl"

_BOILERPLATE_PHRASES = [
    "subscribe", "sign up", "newsletter", "cookie", "privacy policy", "terms of service",
    "read more", "click here", "advertisement", "sponsored", "all rights reserved"
]

_WS_RE = re.compile(r"\s+")


def html_to_text(html: str) -> str:
    if not html:
        return ""
    soup = BeautifulSoup(html, "lxml")
    for tag in soup(["script", "style", "noscript"]):
        tag.decompose()
    for tag in soup.find_all(["nav", "footer", "header", "aside"]):
        tag.decompose()
    text = soup.get_text(separator=" ")
    return _WS_RE.sub(" ", text).strip()


def normalize_text(text: str, max_chars: int) -> str:
    if not text:
        return ""
    t = _WS_RE.sub(" ", text).strip()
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
    description_raw = item.get("description_raw") or item.get("summary_raw") or item.get("description") or item.get("summary") or ""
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
                yield json.loads(line)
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


ALLOWED_TAGS = ["a", "p", "br", "ul", "ol", "li", "b", "strong", "i", "em", "code", "blockquote"]
ALLOWED_ATTRS = {"a": ["href", "title", "rel", "target"]}
ALLOWED_PROTOCOLS = ["http", "https", "mailto"]


def _bleach_link_callback(attrs, new=False):
    href = attrs.get((None, "href"), "")
    if href and not (href.startswith("http://") or href.startswith("https://") or href.startswith("mailto:")):
        attrs.pop((None, "href"), None)
    attrs[(None, "rel")] = "nofollow noopener noreferrer"
    attrs[(None, "target")] = "_blank"
    return attrs


def sanitize_summary_html(raw_html: str, max_chars: int = 2000) -> str:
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


def main() -> int:
    ap = argparse.ArgumentParser(description="Clean RSS events and emit normalized JSONL (with summary_html).")
    ap.add_argument("--input", default=str(DEFAULT_INPUT), help=f"Input events (.json or .jsonl). Default: {DEFAULT_INPUT}")
    ap.add_argument("--output", default=str(DEFAULT_OUTPUT), help=f"Output .jsonl. Default: {DEFAULT_OUTPUT}")
    ap.add_argument("--max-body-chars", type=int, default=3500, help="Max chars for cleaned body_text")
    ap.add_argument("--max-categorization-chars", type=int, default=3000, help="Max chars for categorization_text")
    ap.add_argument("--max-summary-html-chars", type=int, default=2000, help="Max chars for summary_html")
    ap.add_argument("--nodedupe", action="store_true", help="Disable de-duplication (dedupe is ON by default)")
    args = ap.parse_args()

    in_path = Path(args.input)
    out_path = Path(args.output)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    dedupe_enabled = not args.nodedupe
    seen = set()
    total = 0
    written = 0

    now_iso = _dt.datetime.now(tz=_dt.timezone.utc).isoformat()

    with out_path.open("w", encoding="utf-8") as out:
        for item in iter_items_from_file(in_path):
            total += 1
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
            body_text = normalize_text(html_to_text(content_raw), max_chars=args.max_body_chars)
            if not body_text and summary_text and len(summary_text) > 600:
                body_text = summary_text

            categorization_text = build_categorization_text(
                title_text=title_text,
                summary_text=summary_text,
                body_text=body_text,
                max_chars=args.max_categorization_chars,
            )

            summary_html_source = "description_raw" if description_raw else ("content_raw" if content_raw else "none")
            summary_html = sanitize_summary_html(description_raw or content_raw, max_chars=args.max_summary_html_chars)

            event_id = item.get("event_id") or stable_event_id(
                source=source,
                guid=guid,
                link=link,
                published_iso=published_iso,
                title=title_text or title_raw,
            )

            if dedupe_enabled:
                if event_id in seen:
                    continue
                seen.add(event_id)

            cleaned = dict(item)
            cleaned.update({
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
            })

            out.write(json.dumps(cleaned, ensure_ascii=False) + "\n")
            written += 1

    print(f"[EventCleaner] Input:  {in_path}")
    print(f"[EventCleaner] Output: {out_path}")
    print(f"[EventCleaner] Records read:    {total}")
    print(f"[EventCleaner] Records written: {written}")
    print(f"[EventCleaner] Dedupe: {'ON' if dedupe_enabled else 'OFF'}")
    if dedupe_enabled:
        print(f"[EventCleaner] Unique IDs: {len(seen)}")
    if bleach is None:
        print("[EventCleaner] NOTE: 'bleach' not installed. summary_html is plain-text escaped. Install bleach for real HTML sanitization.")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())

