#!/usr/bin/env python3
"""
EventAIEnricher_OpenAI.py

AI enrichment for HIGH-CONFIDENCE events only.

Input:  Data/events_ai.jsonl  (output of EventAICategorizer_OpenAI.py)
Output: Data/events_ai_enriched.jsonl

What it does
------------
For each event:
- If ai_category.confidence >= --min-confidence (default 0.85):
    Call OpenAI once to extract structured enrichment fields:
      - event_type (controlled vocabulary)
      - entities (organizations / projects / protocols)
      - tokens (symbols)
      - chains (networks)
      - key_points (1-3 bullets)
      - why_it_matters (1-2 bullets)
      - recommended_action (1 short sentence)
      - contact_leads (optional: names/roles/emails/urls found in the text)
    Writes results under "ai_enrichment" block.
- Otherwise:
    Writes the record unchanged (optionally still adds ai_enrichment with skipped_reason).

Hard limits baked in (cost/latency control)
------------------------------------------
- Event text truncated to --max-event-chars (default 4500)
- OpenAI output tokens capped at --max-output-tokens (default 450)
- Caching: skips event_ids already enriched in the output file
- Optional --only-high-confidence: if set, low-confidence events are not written to output

Requirements
------------
pip install openai

Env:
  OPENAI_API_KEY must be set
"""

from __future__ import annotations

import argparse
import json
import os
import time
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

try:
    from openai import OpenAI
except Exception:
    OpenAI = None  # type: ignore


DEFAULT_MODEL = "gpt-4.1-mini"
DEFAULT_MIN_CONF = 0.85
DEFAULT_MAX_EVENT_CHARS = 4500
DEFAULT_MAX_OUTPUT_TOKENS = 450


def _now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def read_jsonl(path: Path) -> Iterable[Dict[str, Any]]:
    with path.open("r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            yield json.loads(line)


def write_jsonl_line(f, obj: Dict[str, Any]) -> None:
    f.write(json.dumps(obj, ensure_ascii=False) + "\n")


def safe_truncate(text: str, max_chars: int) -> str:
    if not text:
        return ""
    if len(text) <= max_chars:
        return text
    return text[: max_chars - 1] + "…"


def build_event_text(ev: Dict[str, Any], max_chars: int) -> str:
    text = (ev.get("categorization_text") or "").strip()
    if not text:
        title = (ev.get("title_text") or ev.get("title_raw") or "").strip()
        summ = (ev.get("summary_text") or "").strip()
        body = (ev.get("body_text") or "").strip()
        text = "\n".join([t for t in [title, summ, body] if t])

    contact = ev.get("contact") or {}
    hints: List[str] = []
    if isinstance(contact, dict):
        emails = contact.get("emails") or []
        if emails:
            hints.append("Known emails: " + ", ".join([str(e) for e in emails[:10]]))
        author = contact.get("author_name")
        if author:
            hints.append(f"Known author: {author}")
        urls = contact.get("contact_urls") or []
        if urls:
            hints.append("Known contact urls: " + ", ".join([str(u) for u in urls[:5]]))
    if hints:
        text = text + "\n\nContact hints:\n" + "\n".join(hints)

    return safe_truncate(text, max_chars)


def openai_enrichment_schema() -> Dict[str, Any]:
    return {
        "name": "event_enrichment",
        "schema": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "event_type": {
                    "type": "string",
                    "enum": [
                        "regulatory",
                        "security_incident",
                        "market_update",
                        "funding",
                        "partnership",
                        "integration",
                        "product_launch",
                        "protocol_upgrade",
                        "listing",
                        "governance",
                        "research_report",
                        "other",
                    ],
                },
                "entities": {"type": "array", "items": {"type": "string"}},
                "tokens": {"type": "array", "items": {"type": "string"}},
                "chains": {"type": "array", "items": {"type": "string"}},
                "key_points": {"type": "array", "items": {"type": "string"}},
                "why_it_matters": {"type": "array", "items": {"type": "string"}},
                "recommended_action": {"type": "string"},
                "contact_leads": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "additionalProperties": False,
                        "properties": {
                            "name": {"type": ["string", "null"]},
                            "role": {"type": ["string", "null"]},
                            "email": {"type": ["string", "null"]},
                            "url": {"type": ["string", "null"]},
                        },
                        "required": ["name", "role", "email", "url"],
                    },
                },
                "confidence": {"type": "number", "minimum": 0.0, "maximum": 1.0},
            },
            "required": [
                "event_type",
                "entities",
                "tokens",
                "chains",
                "key_points",
                "why_it_matters",
                "recommended_action",
                "contact_leads",
                "confidence",
            ],
        },
        "strict": True,
    }


def call_openai_enricher(
    client: OpenAI,
    model: str,
    event_text: str,
    category_context: Dict[str, Any],
    max_output_tokens: int,
    max_retries: int,
    sleep_s: float,
) -> Dict[str, Any]:
    system = (
        "You are a Web3 intelligence analyst. "
        "Extract structured enrichment from the given event text. "
        "Do NOT invent facts. If a field is not present, return empty lists or nulls as allowed. "
        "Keep key_points to 1-3 bullets, why_it_matters to 1-2 bullets, and recommended_action to one sentence."
    )

    cat_line = ""
    try:
        pid = category_context.get("primary_category_id")
        sec = category_context.get("secondary_category_ids") or []
        cat_line = f"Category context: primary={pid}, secondary={sec}\n"
    except Exception:
        cat_line = ""

    user = (
        f"{cat_line}"
        f"Event text:\n{event_text}\n\n"
        "Rules:\n"
        "- event_type must be one of the enum values.\n"
        "- entities: organization/project/protocol names only (no generic words).\n"
        "- tokens: symbols like BTC, ETH; omit if not present.\n"
        "- chains: network names like Ethereum, Solana; omit if not present.\n"
        "- key_points: 1-3 short bullets.\n"
        "- why_it_matters: 1-2 short bullets.\n"
        "- recommended_action: one sentence.\n"
        "- contact_leads: only include leads explicitly present (names/roles/emails/urls). If none, return [].\n"
        "- confidence: 0-1 reflecting certainty in the enrichment.\n"
    )

    last_err: Optional[Exception] = None
    for attempt in range(1, max_retries + 1):
        try:
            resp = client.chat.completions.create(
                model=model,
                messages=[
                    {"role": "system", "content": system},
                    {"role": "user", "content": user},
                ],
                response_format={"type": "json_schema", "json_schema": openai_enrichment_schema()},
                max_tokens=max_output_tokens,
            )
            raw = resp.choices[0].message.content
            data = json.loads(raw)

            def _uniq_clean(xs: List[str], max_n: int) -> List[str]:
                out = []
                seen = set()
                for x in xs:
                    x = str(x).strip()
                    if not x:
                        continue
                    k = x.lower()
                    if k in seen:
                        continue
                    seen.add(k)
                    out.append(x)
                    if len(out) >= max_n:
                        break
                return out

            data["entities"] = _uniq_clean(data.get("entities", []), 12)
            data["tokens"] = _uniq_clean(data.get("tokens", []), 12)
            data["chains"] = _uniq_clean(data.get("chains", []), 12)
            data["key_points"] = _uniq_clean(data.get("key_points", []), 3)
            data["why_it_matters"] = _uniq_clean(data.get("why_it_matters", []), 2)

            conf = float(data.get("confidence", 0.0))
            data["confidence"] = max(0.0, min(1.0, conf))

            leads = data.get("contact_leads") or []
            clean_leads = []
            for ld in leads[:5]:
                if not isinstance(ld, dict):
                    continue
                clean_leads.append(
                    {
                        "name": ld.get("name") if ld.get("name") is not None else None,
                        "role": ld.get("role") if ld.get("role") is not None else None,
                        "email": ld.get("email") if ld.get("email") is not None else None,
                        "url": ld.get("url") if ld.get("url") is not None else None,
                    }
                )
            data["contact_leads"] = clean_leads

            return data
        except Exception as e:
            last_err = e
            time.sleep(sleep_s * attempt)
            continue

    raise RuntimeError(f"OpenAI enrichment failed after {max_retries} attempts: {last_err}")


def load_existing_event_ids(out_path: Path) -> set:
    if not out_path.exists():
        return set()
    ids = set()
    try:
        for ev in read_jsonl(out_path):
            eid = ev.get("event_id")
            if eid:
                ids.add(eid)
    except Exception:
        return set()
    return ids


def main() -> int:
    parser = argparse.ArgumentParser(description="AI enrichment for high-confidence events (OpenAI).")
    parser.add_argument("--input", type=str, default="", help="Input JSONL path. Default: Data/events_ai.jsonl")
    parser.add_argument("--output", type=str, default="", help="Output JSONL path. Default: Data/events_ai_enriched.jsonl")
    parser.add_argument("--model", type=str, default=DEFAULT_MODEL, help="OpenAI model name (default gpt-4.1-mini).")
    parser.add_argument("--min-confidence", type=float, default=DEFAULT_MIN_CONF, help="Only enrich when ai_category.confidence >= this.")
    parser.add_argument("--max-event-chars", type=int, default=DEFAULT_MAX_EVENT_CHARS, help="Max chars from event text sent to LLM.")
    parser.add_argument("--max-output-tokens", type=int, default=DEFAULT_MAX_OUTPUT_TOKENS, help="Max OpenAI output tokens.")
    parser.add_argument("--max-retries", type=int, default=3, help="Retries for OpenAI calls.")
    parser.add_argument("--sleep", type=float, default=0.15, help="Base sleep seconds for retry backoff.")
    parser.add_argument("--only-high-confidence", action="store_true", help="If set, only write enriched high-confidence events.")
    parser.add_argument("--dry-run", action="store_true", help="No OpenAI calls; marks enrichment as skipped.")
    args = parser.parse_args()

    script_dir = Path(__file__).resolve().parent
    data_dir = script_dir / "Data"
    data_dir.mkdir(parents=True, exist_ok=True)

    in_path = Path(args.input) if args.input else (data_dir / "events_ai.jsonl")
    out_path = Path(args.output) if args.output else (data_dir / "events_ai_enriched.jsonl")

    if not in_path.exists():
        print(f"[EventAIEnricher] ERROR: input not found: {in_path}")
        return 2

    if OpenAI is None and not args.dry_run:
        print("openai is not installed. Run: pip install openai")
        return 2
    if not args.dry_run and not os.getenv("OPENAI_API_KEY"):
        print("[EventAIEnricher] ERROR: OPENAI_API_KEY environment variable not set.")
        return 2

    client = None if args.dry_run else OpenAI()

    done_ids = load_existing_event_ids(out_path)

    scanned = 0
    enriched = 0
    written = 0
    skipped_low = 0
    skipped_cached = 0
    started = time.time()

    out_path.parent.mkdir(parents=True, exist_ok=True)
    with out_path.open("a", encoding="utf-8") as fout:
        for ev in read_jsonl(in_path):
            scanned += 1
            eid = ev.get("event_id")
            if eid and eid in done_ids:
                skipped_cached += 1
                continue

            ai_cat = ev.get("ai_category") or {}
            conf = float(ai_cat.get("confidence", 0.0) or 0.0)

            if conf < args.min_confidence:
                skipped_low += 1
                if args.only_high_confidence:
                    continue

                out_ev = dict(ev)
                out_ev["ai_enrichment"] = {
                    "skipped": True,
                    "skipped_reason": f"ai_category.confidence {conf:.3f} < {args.min_confidence:.3f}",
                    "created_at": _now_iso(),
                    "model": args.model if not args.dry_run else "dry-run",
                    "version": "enrich-v1",
                }
                write_jsonl_line(fout, out_ev)
                written += 1
                if eid:
                    done_ids.add(eid)
                continue

            event_text = build_event_text(ev, args.max_event_chars)

            if args.dry_run:
                enrichment = {
                    "event_type": "other",
                    "entities": [],
                    "tokens": [],
                    "chains": [],
                    "key_points": [],
                    "why_it_matters": [],
                    "recommended_action": "",
                    "contact_leads": [],
                    "confidence": 0.0,
                }
                enrich_meta = {
                    "skipped": True,
                    "skipped_reason": "dry-run (no OpenAI call)",
                }
            else:
                enrichment = call_openai_enricher(
                    client=client,  # type: ignore[arg-type]
                    model=args.model,
                    event_text=event_text,
                    category_context=ai_cat,
                    max_output_tokens=args.max_output_tokens,
                    max_retries=args.max_retries,
                    sleep_s=args.sleep,
                )
                enrich_meta = {"skipped": False, "skipped_reason": None}

            out_ev = dict(ev)
            out_ev["ai_enrichment"] = {
                **enrichment,
                **enrich_meta,
                "created_at": _now_iso(),
                "model": args.model if not args.dry_run else "dry-run",
                "min_confidence_gate": args.min_confidence,
                "max_event_chars": args.max_event_chars,
                "max_output_tokens": args.max_output_tokens,
                "version": "enrich-v1",
            }

            write_jsonl_line(fout, out_ev)
            written += 1
            if not enrich_meta["skipped"]:
                enriched += 1
            if eid:
                done_ids.add(eid)

            if written > 0 and written % 25 == 0:
                elapsed = time.time() - started
                rate = written / elapsed if elapsed > 0 else 0.0
                print(f"[EventAIEnricher] written={written} enriched={enriched} skipped_low={skipped_low} rate={rate:.2f} ev/s")

    print(f"[EventAIEnricher] Input:  {in_path}")
    print(f"[EventAIEnricher] Output: {out_path}")
    print(f"[EventAIEnricher] Scanned: {scanned}")
    print(f"[EventAIEnricher] Written: {written}")
    print(f"[EventAIEnricher] Enriched (OpenAI calls): {enriched}")
    print(f"[EventAIEnricher] Skipped low-confidence: {skipped_low}")
    print(f"[EventAIEnricher] Skipped cached: {skipped_cached}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
