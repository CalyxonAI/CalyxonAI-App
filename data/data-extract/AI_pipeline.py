#!/usr/bin/env python3
"""AI_pipeline.py

Purpose
-------
Single AI stage that merges:
  1) EventAICategorizer_OpenAI.py (SentenceTransformer shortlist + OpenAI primary/secondary)
  2) EventAIEnricher_OpenAI.py    (OpenAI enrichment for high-confidence events)

Defaults
--------
Input : ./Data/events_enriched.jsonl
Output: ./Data/events_ai_enriched.jsonl

Behavior
--------
- Caches by event_id against the *final* output file (skips already-written event_ids)
- For every new event_id:
    - compute ai_category
    - if ai_category.confidence >= --min-confidence (default 0.85): compute ai_enrichment
      else write a skipped ai_enrichment block (unless --only-high-confidence)

Requirements
------------
pip install openai sentence-transformers numpy

Env:
  OPENAI_API_KEY must be set unless --dry-run
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

import numpy as np

try:
    from sentence_transformers import SentenceTransformer
except Exception:
    SentenceTransformer = None  # type: ignore

try:
    from openai import OpenAI
except Exception:
    OpenAI = None  # type: ignore


# ---------------------------
# Defaults / constants
# ---------------------------

DEFAULT_MODEL = "gpt-4.1-mini"
DEFAULT_EMBED_MODEL = "sentence-transformers/all-MiniLM-L6-v2"

DEFAULT_TOP_K = 12
DEFAULT_MAX_EVENT_CHARS_CAT = 4000
DEFAULT_MAX_OUTPUT_TOKENS_CAT = 250

DEFAULT_MIN_CONF = 0.85
DEFAULT_MAX_EVENT_CHARS_ENRICH = 4500
DEFAULT_MAX_OUTPUT_TOKENS_ENRICH = 450

CACHE_EMB_FILENAME = "category_embeddings.npz"


def _now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


# ---------------------------
# IO helpers
# ---------------------------


def read_jsonl(path: Path) -> Iterable[Dict[str, Any]]:
    """Robust JSONL reader (same logic as EventAICategorizer_OpenAI.py)."""
    decoder = json.JSONDecoder()
    with path.open("r", encoding="utf-8", errors="ignore") as f:
        for line in f:
            s = line.strip()
            if not s:
                continue

            try:
                obj = json.loads(s)
                if isinstance(obj, dict):
                    yield obj
                continue
            except json.JSONDecodeError:
                pass

            idx = 0
            n = len(s)
            while idx < n:
                while idx < n and s[idx].isspace():
                    idx += 1
                if idx >= n:
                    break
                try:
                    obj, end = decoder.raw_decode(s, idx)
                    if isinstance(obj, dict):
                        yield obj
                    idx = end
                except json.JSONDecodeError:
                    print(f"[AI_pipeline] WARNING: could not fully parse line in {path}. Skipping remainder of line.")
                    break


def write_jsonl_line(f, obj: Dict[str, Any]) -> None:
    f.write(json.dumps(obj, ensure_ascii=False) + "\n")


def safe_truncate(text: str, max_chars: int) -> str:
    if not text:
        return ""
    if len(text) <= max_chars:
        return text
    return text[: max_chars - 1] + "…"


# ---------------------------
# Category master + embeddings
# ---------------------------


def stable_hash(obj: Any) -> str:
    raw = json.dumps(obj, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:16]


@dataclass
class Category:
    category_id: int
    category_name: str
    category_description: str = ""

    def to_profile_text(self) -> str:
        if self.category_description:
            return f"{self.category_name}\n{self.category_description}"
        return self.category_name


def load_category_master(path: Path) -> List[Category]:
    data = json.loads(path.read_text(encoding="utf-8"))
    cats = data.get("categories") or data.get("Categories") or data
    out: List[Category] = []
    if isinstance(cats, list):
        for c in cats:
            cid = int(c.get("category_id") or c.get("id"))
            name = str(c.get("category_name") or c.get("name") or "").strip()
            desc = str(c.get("category_description") or c.get("description") or "").strip()
            out.append(Category(category_id=cid, category_name=name, category_description=desc))
    else:
        raise ValueError("category_master.json format not recognized (expected a list under 'categories').")
    return out


def cosine_sim_matrix(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    if a.ndim == 1:
        a_ = a[None, :]
    else:
        a_ = a
    a_norm = a_ / (np.linalg.norm(a_, axis=1, keepdims=True) + 1e-12)
    b_norm = b / (np.linalg.norm(b, axis=1, keepdims=True) + 1e-12)
    sims = a_norm @ b_norm.T
    if a.ndim == 1:
        return sims[0]
    return sims


def build_or_load_category_embeddings(
    data_dir: Path,
    cats: List[Category],
    embed_model_name: str,
) -> Tuple[np.ndarray, List[int], Dict[int, Category]]:
    if SentenceTransformer is None:
        raise RuntimeError("sentence-transformers is not installed. Run: pip install sentence-transformers")

    cache_path = data_dir / CACHE_EMB_FILENAME
    cat_map = {c.category_id: c for c in cats}
    cat_ids = [c.category_id for c in cats]
    profile_texts = [c.to_profile_text() for c in cats]

    cache_key = {
        "embed_model": embed_model_name,
        "cat_hash": stable_hash(
            [{"id": c.category_id, "name": c.category_name, "desc": c.category_description} for c in cats]
        ),
    }

    if cache_path.exists():
        try:
            npz = np.load(str(cache_path), allow_pickle=False)
            meta = json.loads(str(npz["meta"].tolist()))
            if meta.get("embed_model") == cache_key["embed_model"] and meta.get("cat_hash") == cache_key["cat_hash"]:
                emb = npz["emb"]
                ids = npz["ids"].astype(int).tolist()
                if ids == cat_ids:
                    return emb, ids, cat_map
        except Exception:
            pass

    model = SentenceTransformer(embed_model_name)
    emb = model.encode(profile_texts, normalize_embeddings=False, show_progress_bar=True)
    emb = np.asarray(emb, dtype=np.float32)

    meta = json.dumps(cache_key, ensure_ascii=False)
    np.savez_compressed(str(cache_path), emb=emb, ids=np.asarray(cat_ids, dtype=np.int32), meta=np.asarray(meta))
    return emb, cat_ids, cat_map


# ---------------------------
# Categorization
# ---------------------------


def build_event_text_for_categorization(ev: Dict[str, Any], max_chars: int) -> str:
    text = (ev.get("categorization_text") or "").strip()
    if not text:
        title = (ev.get("title_text") or ev.get("title_raw") or "").strip()
        summ = (ev.get("summary_text") or "").strip()
        body = (ev.get("body_text") or "").strip()
        text = "\n".join([t for t in [title, summ, body] if t])
    return safe_truncate(text, max_chars)


def shortlist_categories(
    model: "SentenceTransformer",
    event_text: str,
    cat_emb: np.ndarray,
    cat_ids: List[int],
    top_k: int,
) -> List[Tuple[int, float]]:
    ev_emb = model.encode([event_text], normalize_embeddings=False, show_progress_bar=False)
    ev_emb = np.asarray(ev_emb[0], dtype=np.float32)
    sims = cosine_sim_matrix(ev_emb, cat_emb)
    k = min(top_k, len(cat_ids))
    top_idx = np.argpartition(-sims, kth=k - 1)[:k]
    top_sorted = top_idx[np.argsort(-sims[top_idx])]
    return [(cat_ids[i], float(sims[i])) for i in top_sorted]


def openai_categorization_schema() -> Dict[str, Any]:
    return {
        "name": "event_categorization",
        "schema": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "primary_category_id": {"type": "integer"},
                "secondary_category_ids": {"type": "array", "items": {"type": "integer"}},
                "confidence": {"type": "number", "minimum": 0.0, "maximum": 1.0},
                "reasoning": {"type": "string"},
            },
            "required": ["primary_category_id", "secondary_category_ids", "confidence", "reasoning"],
        },
        "strict": True,
    }


def call_openai_classifier(
    client: "OpenAI",
    model: str,
    event_text: str,
    candidates: List[Tuple[int, str, float]],
    max_output_tokens: int,
    max_retries: int,
    sleep_s: float,
) -> Dict[str, Any]:
    if OpenAI is None:
        raise RuntimeError("openai package is not installed. Run: pip install openai")

    cand_lines = "\n".join([f"- {cid}: {name} (sim={sim:.3f})" for cid, name, sim in candidates])

    system = (
        "You are an expert Web3 intelligence classifier. "
        "Your job: map the event to EXACTLY ONE primary category_id and up to 2 secondary category_ids. "
        "Use ONLY the provided candidate categories. "
        "Return confidence in [0,1] reflecting how certain you are. "
        "Keep reasoning to 1-2 short sentences, factual, based only on the event text."
    )

    user = (
        f"Event text:\n{event_text}\n\n"
        f"Candidate categories (choose ONLY from these IDs):\n{cand_lines}\n\n"
        "Rules:\n"
        "- primary_category_id must be one of the candidate IDs.\n"
        "- secondary_category_ids must be 0-2 items, also from candidate IDs, and must NOT include the primary.\n"
        "- confidence must be between 0 and 1.\n"
        "- reasoning must be short and grounded in the event text.\n"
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
                response_format={"type": "json_schema", "json_schema": openai_categorization_schema()},
                max_tokens=max_output_tokens,
            )
            raw = resp.choices[0].message.content
            data = json.loads(raw)

            allowed = {cid for cid, _, _ in candidates}
            pid = int(data.get("primary_category_id"))
            sec = [int(x) for x in (data.get("secondary_category_ids") or [])]

            if pid not in allowed:
                pid = candidates[0][0]
            sec = [x for x in sec if x in allowed and x != pid][:2]

            conf = float(data.get("confidence", 0.0))
            conf = max(0.0, min(1.0, conf))
            reasoning = str(data.get("reasoning", "")).strip()

            return {
                "primary_category_id": pid,
                "secondary_category_ids": sec,
                "confidence": conf,
                "reasoning": reasoning,
            }
        except Exception as e:
            last_err = e
            time.sleep(sleep_s * attempt)
            continue

    raise RuntimeError(f"OpenAI classification failed after {max_retries} attempts: {last_err}")


# ---------------------------
# Enrichment
# ---------------------------


def build_event_text_for_enrichment(ev: Dict[str, Any], max_chars: int) -> str:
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
    client: "OpenAI",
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


# ---------------------------
# Main
# ---------------------------


def main() -> int:
    parser = argparse.ArgumentParser(
        description="AI pipeline: categorize events then enrich high-confidence events (OpenAI)."
    )

    # IO
    parser.add_argument("--input", type=str, default="", help="Input JSONL path. Default: Data/events_enriched.jsonl")
    parser.add_argument(
        "--output",
        type=str,
        default="",
        help="Output JSONL path. Default: Data/events_ai_enriched.jsonl",
    )
    parser.add_argument(
        "--category-master",
        type=str,
        default="",
        help="Category master JSON path. Default: ./Data/category_master.json if exists else ./category_master.json",
    )

    # Categorization knobs
    parser.add_argument("--model", type=str, default=DEFAULT_MODEL, help="OpenAI model name (default gpt-4.1-mini).")
    parser.add_argument("--embed-model", type=str, default=DEFAULT_EMBED_MODEL, help="SentenceTransformer model name.")
    parser.add_argument("--top-k", type=int, default=DEFAULT_TOP_K, help="Number of candidate categories to send to LLM.")
    parser.add_argument(
        "--max-event-chars",
        type=int,
        default=DEFAULT_MAX_EVENT_CHARS_CAT,
        help="Max chars from event text for categorization.",
    )
    parser.add_argument(
        "--max-output-tokens",
        type=int,
        default=DEFAULT_MAX_OUTPUT_TOKENS_CAT,
        help="Max OpenAI output tokens for categorization.",
    )

    # Enrichment knobs
    parser.add_argument(
        "--min-confidence",
        type=float,
        default=DEFAULT_MIN_CONF,
        help="Only enrich when ai_category.confidence >= this.",
    )
    parser.add_argument(
        "--enrich-max-event-chars",
        type=int,
        default=DEFAULT_MAX_EVENT_CHARS_ENRICH,
        help="Max chars from event text sent to LLM for enrichment.",
    )
    parser.add_argument(
        "--enrich-max-output-tokens",
        type=int,
        default=DEFAULT_MAX_OUTPUT_TOKENS_ENRICH,
        help="Max OpenAI output tokens for enrichment.",
    )
    parser.add_argument(
        "--only-high-confidence",
        action="store_true",
        help="If set, only write enriched high-confidence events to output.",
    )

    # Common
    parser.add_argument("--max-retries", type=int, default=3, help="Retries for OpenAI calls.")
    parser.add_argument("--sleep", type=float, default=0.15, help="Base sleep seconds for retry backoff.")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Do everything except call OpenAI; writes shortlist and marks enrichment as skipped.",
    )
    args = parser.parse_args()

    script_dir = Path(__file__).resolve().parent
    data_dir = script_dir / "Data"
    data_dir.mkdir(parents=True, exist_ok=True)

    in_path = Path(args.input) if args.input else (data_dir / "events_enriched.jsonl")
    out_path = Path(args.output) if args.output else (data_dir / "events_ai_enriched.jsonl")

    if args.category_master:
        cat_master_path = Path(args.category_master)
    else:
        p1 = data_dir / "category_master.json"
        p2 = script_dir / "category_master.json"
        cat_master_path = p1 if p1.exists() else p2

    if not in_path.exists():
        print(f"[AI_pipeline] ERROR: input not found: {in_path}")
        return 2
    if not cat_master_path.exists():
        print(f"[AI_pipeline] ERROR: category master not found: {cat_master_path}")
        return 2
    if SentenceTransformer is None:
        print("sentence-transformers is not installed. Run: pip install sentence-transformers")
        return 2

    cats = load_category_master(cat_master_path)
    if not cats:
        print("[AI_pipeline] ERROR: No categories found.")
        return 2

    st_model = SentenceTransformer(args.embed_model)
    cat_emb, cat_ids, cat_map = build_or_load_category_embeddings(data_dir, cats, args.embed_model)

    client: Optional[OpenAI] = None
    if not args.dry_run:
        if OpenAI is None:
            print("openai is not installed. Run: pip install openai")
            return 2
        if not os.getenv("OPENAI_API_KEY"):
            print("[AI_pipeline] ERROR: OPENAI_API_KEY environment variable not set.")
            return 2
        client = OpenAI()

    done_ids = load_existing_event_ids(out_path)

    scanned = 0
    written = 0
    enriched_calls = 0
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

            # ---- Categorize ----
            event_text = build_event_text_for_categorization(ev, int(args.max_event_chars))
            top = shortlist_categories(st_model, event_text, cat_emb, cat_ids, int(args.top_k))
            candidates = [(cid, cat_map[cid].category_name, sim) for cid, sim in top]

            ai_category: Dict[str, Any] = {
                "candidate_categories": [
                    {"id": cid, "name": name, "sim": round(sim, 4)} for cid, name, sim in candidates
                ],
                "model": args.model if not args.dry_run else "dry-run",
                "embed_model": args.embed_model,
                "max_event_chars": int(args.max_event_chars),
                "top_k": int(args.top_k),
                "created_at": _now_iso(),
                "version": "ai-v1",
            }

            if args.dry_run:
                ai_category.update(
                    {
                        "primary_category_id": candidates[0][0],
                        "secondary_category_ids": [candidates[1][0]] if len(candidates) > 1 else [],
                        "confidence": 0.0,
                        "reasoning": "dry-run (no OpenAI call)",
                        "method": "sentence-transformers-only",
                    }
                )
            else:
                assert client is not None
                result = call_openai_classifier(
                    client=client,
                    model=args.model,
                    event_text=event_text,
                    candidates=candidates,
                    max_output_tokens=int(args.max_output_tokens),
                    max_retries=int(args.max_retries),
                    sleep_s=float(args.sleep),
                )
                ai_category.update(result)
                ai_category["method"] = "sentence-transformers+openai"

            conf = float(ai_category.get("confidence", 0.0) or 0.0)

            # ---- Enrich (gated) ----
            if conf < float(args.min_confidence):
                skipped_low += 1
                if args.only_high_confidence:
                    # Do not write low-confidence events at all
                    continue

                ai_enrichment = {
                    "skipped": True,
                    "skipped_reason": f"ai_category.confidence {conf:.3f} < {float(args.min_confidence):.3f}",
                    "created_at": _now_iso(),
                    "model": args.model if not args.dry_run else "dry-run",
                    "version": "enrich-v1",
                    "min_confidence_gate": float(args.min_confidence),
                    "max_event_chars": int(args.enrich_max_event_chars),
                    "max_output_tokens": int(args.enrich_max_output_tokens),
                }
            else:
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
                    meta = {"skipped": True, "skipped_reason": "dry-run (no OpenAI call)"}
                else:
                    assert client is not None
                    enrich_text = build_event_text_for_enrichment(ev, int(args.enrich_max_event_chars))
                    enrichment = call_openai_enricher(
                        client=client,
                        model=args.model,
                        event_text=enrich_text,
                        category_context=ai_category,
                        max_output_tokens=int(args.enrich_max_output_tokens),
                        max_retries=int(args.max_retries),
                        sleep_s=float(args.sleep),
                    )
                    meta = {"skipped": False, "skipped_reason": None}
                    enriched_calls += 1

                ai_enrichment = {
                    **enrichment,
                    **meta,
                    "created_at": _now_iso(),
                    "model": args.model if not args.dry_run else "dry-run",
                    "version": "enrich-v1",
                    "min_confidence_gate": float(args.min_confidence),
                    "max_event_chars": int(args.enrich_max_event_chars),
                    "max_output_tokens": int(args.enrich_max_output_tokens),
                }

            out_ev = dict(ev)
            out_ev["ai_category"] = ai_category
            out_ev["ai_enrichment"] = ai_enrichment
            write_jsonl_line(fout, out_ev)
            written += 1
            if eid:
                done_ids.add(eid)

            if written > 0 and written % 25 == 0:
                elapsed = time.time() - started
                rate = written / elapsed if elapsed > 0 else 0.0
                print(
                    f"[AI_pipeline] written={written} openai_enrich_calls={enriched_calls} skipped_low={skipped_low} rate={rate:.2f} ev/s"
                )

    print(f"[AI_pipeline] Input:  {in_path}")
    print(f"[AI_pipeline] Output: {out_path}")
    print(f"[AI_pipeline] Scanned: {scanned}")
    print(f"[AI_pipeline] Written: {written}")
    print(f"[AI_pipeline] OpenAI enrichment calls: {enriched_calls}")
    print(f"[AI_pipeline] Skipped low-confidence: {skipped_low}")
    print(f"[AI_pipeline] Skipped cached: {skipped_cached}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
