#!/usr/bin/env python3
"""AI_pipeline.py

Purpose 
-------
Single AI stage that merges:
  1) EventAICategorizer_OpenAI.py (SentenceTransformer shortlist + OpenAI category scoring)
  2) EventAIEnricher_OpenAI.py    (OpenAI enrichment for high-confidence events)

Defaults
--------
Input : ./Data/events_enriched.jsonl
Output: ./Data/events_ai_enriched.jsonl

Behavior
--------
- Caches by event_id against the *final* output file (skips already-written event_ids)
- For every new event_id:
    - compute ai_category.category_predictions: confidence for each (event, category) candidate
      using LLM over an embedding-based shortlist (top-k).
    - derive ai_primary_category_id for backward compatibility as argmax(category_predictions[].confidence)
    - if ai_primary_category_confidence >= --min-confidence (default 0.85): compute ai_enrichment
      else write a skipped ai_enrichment block (unless --only-high-confidence)

Requirements
------------
pip install openai sentence-transformers numpy

Env:
  OPENAI_API_KEY must be set unless --dry-run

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
# Token Tracking & Cost Estimation
# ---------------------------

class TokenTracker:
    """Track OpenAI token usage and estimated costs."""

    def __init__(self):
        self.model_usage = {}
        self.total_input_tokens = 0
        self.total_output_tokens = 0
        self.total_estimated_cost = 0.0

    def get_pricing(self, model: str):
        """Return (input_cost_per_1m, output_cost_per_1m) in USD per 1M tokens."""
        pricing = {
            "gpt-4o": (2.5, 10.0),
            "gpt-4o-mini": (0.15, 0.6),
            "gpt-4.1-mini": (0.15, 0.6),  # Alias
            "o3": (2.0, 8.0),
            "o3-mini": (1.1, 4.4),
            "gpt-5.1": (1.25, 10.0),
            "gpt-5-mini": (0.25, 2.0),
        }
        return pricing.get(model)

    def _ensure_model(self, model: str):
        if model not in self.model_usage:
            self.model_usage[model] = {
                "input_tokens": 0,
                "output_tokens": 0,
                "estimated_cost": 0.0,
            }

    def add_usage(self, usage, model: str = "gpt-4o"):
        if not usage:
            return

        pricing = self.get_pricing(model)
        if not pricing:
            raise ValueError(f"No pricing found for model: {model}")

        self._ensure_model(model)

        input_tokens = getattr(usage, "prompt_tokens", 0)
        output_tokens = getattr(usage, "completion_tokens", 0)

        input_cost_per_1m, output_cost_per_1m = pricing

        cost = (input_tokens / 1_000_000) * input_cost_per_1m + (output_tokens / 1_000_000) * output_cost_per_1m

        self.model_usage[model]["input_tokens"] += input_tokens
        self.model_usage[model]["output_tokens"] += output_tokens
        self.model_usage[model]["estimated_cost"] += cost

        self.total_input_tokens += input_tokens
        self.total_output_tokens += output_tokens
        self.total_estimated_cost += cost

    def print_summary(self):
        print("\n" + "=" * 72)
        print("[AI_pipeline] MODEL-WISE USAGE SUMMARY")
        print("=" * 72)

        for model, data in self.model_usage.items():
            total_tokens = data["input_tokens"] + data["output_tokens"]
            print(f"\nModel: {model}")
            print("-" * 72)
            print(f"  Input tokens:   {data['input_tokens']:,}")
            print(f"  Output tokens:  {data['output_tokens']:,}")
            print(f"  Total tokens:   {total_tokens:,}")
            print(f"  Estimated cost: ${data['estimated_cost']:.4f}")

        print("\n" + "=" * 72)
        print("[AI_pipeline] TOTAL USAGE SUMMARY")
        print("=" * 72)

        total_tokens = self.total_input_tokens + self.total_output_tokens
        print(f"  Total input tokens:   {self.total_input_tokens:,}")
        print(f"  Total output tokens:  {self.total_output_tokens:,}")
        print(f"  Grand total tokens:   {total_tokens:,}")
        print(f"  Total estimated cost: ${self.total_estimated_cost:.4f}")
        print("=" * 72)


# ---------------------------
# Defaults / constants
# ---------------------------

DEFAULT_MODEL = "gpt-4.1-mini"
DEFAULT_EMBED_MODEL = "sentence-transformers/all-MiniLM-L6-v2"

DEFAULT_TOP_K = 8
DEFAULT_MAX_EVENT_CHARS_CAT = 1600
DEFAULT_MAX_OUTPUT_TOKENS_CAT = 500

DEFAULT_OPP_GATE_MIN_CONF = 0.70
DEFAULT_GATE_MAX_EVENT_CHARS = 1600
DEFAULT_GATE_MAX_OUTPUT_TOKENS = 450

DEFAULT_MIN_CONF = 0.70
DEFAULT_MAX_EVENT_CHARS_ENRICH = 1600
DEFAULT_MAX_OUTPUT_TOKENS_ENRICH = 450


def _is_insufficient_quota(err: Exception) -> bool:
    """Return True if the OpenAI error indicates exhausted quota (insufficient_quota).

    Note: this is different from transient 429 rate-limit errors; sleeping will not resolve it.
    """
    msg = str(err)
    return (
        'insufficient_quota' in msg
        or 'You exceeded your current quota' in msg
        or 'check your plan and billing details' in msg
    )



CACHE_EMB_FILENAME = "category_embeddings.npz"

# Master file (Category taxonomy)
DEFAULT_MASTER_FILENAME = "category_master.json"


def _now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _opportunity_flag(is_opportunity: bool) -> str:
    return "Yes" if bool(is_opportunity) else "No"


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


def heuristic_gate_summary(ev: Dict[str, Any]) -> str:
    """Deterministic fallback summary used in --dry-run or if OpenAI is unavailable.

    Produces a short neutral summary (<= 450 chars) using available event fields.
    """
    title = (ev.get("title_text") or ev.get("title_raw") or ev.get("title") or "").strip()
    summ = (ev.get("summary_text") or "").strip()
    body = (ev.get("body_text") or "").strip()
    blob = " ".join([x for x in [summ, body] if x]).strip()
    if not blob:
        blob = (ev.get("categorization_text") or "").strip()

    if title and blob:
        s = f"{title}. {blob}"
    elif title:
        s = title
    else:
        s = blob
    s = " ".join(s.split()).strip()
    if len(s) > 450:
        s = s[:449].rstrip() + "…"
    return s


def heuristic_opportunity_gate(ev: Dict[str, Any]) -> Dict[str, Any]:
    """Dry-run / fallback opportunity gate output."""
    return {
        "summary": heuristic_gate_summary(ev),
        "is_opportunity": False,
        "confidence": 0.0,
        "opportunity_types": [],
        "primary_company": "",
        "related_companies": [],
        "recommended_action": "",
        "tags": [],
        "exclusion_reason": "dry-run (no OpenAI call)",
    }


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
    """Load Category taxonomy from JSON.

    Expected format:
    {
      "version": "...",
      "categories": [
        {"category_id": 1, "category_name": "...", "category_description": "..."},
        ...
      ]
    }

    No legacy Category keys are supported (clean Category-only development mode).
    """
    data = json.loads(path.read_text(encoding="utf-8"))
    items = data.get("categories") or data.get("Opportunities")
    if not isinstance(items, list):
        raise ValueError("Category master format not recognized (expected a list under 'categories').")

    out: List[Category] = []
    for o in items:
        if not isinstance(o, dict):
            continue
        oid = o.get("category_id")
        name = o.get("category_name")
        if oid is None or name is None:
            raise ValueError("Each category must include category_id and category_name.")
        desc = str(o.get("category_description") or o.get("category_desc") or "").strip()
        out.append(Category(category_id=int(oid), category_name=str(name).strip(), category_description=desc))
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


def build_or_load_opportunity_embeddings(
    data_dir: Path,
    opps: List[Category],
    embed_model_name: str,
) -> Tuple[np.ndarray, List[int], Dict[int, Category]]:
    if SentenceTransformer is None:
        raise RuntimeError("sentence-transformers is not installed. Run: pip install sentence-transformers")

    cache_path = data_dir / CACHE_EMB_FILENAME
    opp_map = {o.category_id: o for o in opps}
    opp_ids = [o.category_id for o in opps]
    profile_texts = [o.to_profile_text() for o in opps]

    cache_key = {
        "embed_model": embed_model_name,
        "opp_hash": stable_hash(
            [{"id": o.category_id, "name": o.category_name, "desc": o.category_description} for o in opps]
        ),
    }

    if cache_path.exists():
        try:
            npz = np.load(str(cache_path), allow_pickle=False)
            meta = json.loads(str(npz["meta"].tolist()))
            if meta.get("embed_model") == cache_key["embed_model"] and meta.get("opp_hash") == cache_key["opp_hash"]:
                emb = npz["emb"]
                ids = npz["ids"].astype(int).tolist()
                if ids == opp_ids:
                    return emb, ids, opp_map
        except Exception:
            pass

    model = SentenceTransformer(embed_model_name)
    emb = model.encode(profile_texts, normalize_embeddings=False, show_progress_bar=True)
    emb = np.asarray(emb, dtype=np.float32)

    meta = json.dumps(cache_key, ensure_ascii=False)
    np.savez_compressed(str(cache_path), emb=emb, ids=np.asarray(opp_ids, dtype=np.int32), meta=np.asarray(meta))
    return emb, opp_ids, opp_map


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


def shortlist_opportunities(
    model: "SentenceTransformer",
    event_text: str,
    opp_emb: np.ndarray,
    opp_ids: List[int],
    top_k: int,
) -> List[Tuple[int, float]]:
    ev_emb = model.encode([event_text], normalize_embeddings=False, show_progress_bar=False)
    ev_emb = np.asarray(ev_emb[0], dtype=np.float32)
    sims = cosine_sim_matrix(ev_emb, opp_emb)
    k = min(top_k, len(opp_ids))
    top_idx = np.argpartition(-sims, kth=k - 1)[:k]
    top_sorted = top_idx[np.argsort(-sims[top_idx])]
    return [(opp_ids[i], float(sims[i])) for i in top_sorted]


def openai_categorization_schema() -> Dict[str, Any]:
    """Schema for per-category confidence predictions (Stage A).

    Strict mode rules (OpenAI): all object properties must be required; no additional properties.
    """
    return {
        "name": "event_category_scoring",
        "schema": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "category_predictions": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "additionalProperties": False,
                        "properties": {
                            "category_id": {"type": "integer"},
                            "confidence": {"type": "number", "minimum": 0.0, "maximum": 1.0},
                            "reason": {"type": "string"},
                        },
                        "required": ["category_id", "confidence", "reason"],
                    },
                }
            },
            "required": ["category_predictions"],
        },
        "strict": True,
    }


def openai_opportunity_gate_schema() -> Dict[str, Any]:
    """Schema for Stage 0: Opportunity qualification + summary.

    Notes for strict mode (OpenAI): all properties required; no additional properties.
    """
    return {
        "name": "opportunity_gate",
        "schema": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "summary": {"type": "string"},
                "is_opportunity": {"type": "boolean"},
                "confidence": {"type": "number", "minimum": 0.0, "maximum": 1.0},
                "opportunity_types": {"type": "array", "items": {"type": "string"}},
                "primary_company": {"type": "string"},
                "related_companies": {"type": "array", "items": {"type": "string"}},
                "recommended_action": {"type": "string"},
                "tags": {"type": "array", "items": {"type": "string"}},
                "exclusion_reason": {"type": "string"},
            },
            "required": [
                "summary",
                "is_opportunity",
                "confidence",
                "opportunity_types",
                "primary_company",
                "related_companies",
                "recommended_action",
                "tags",
                "exclusion_reason",
            ],
        },
        "strict": True,
    }


def build_event_text_for_gate(ev: Dict[str, Any], max_chars: int) -> str:
    """Build a compact, information-dense text for the opportunity gate."""
    parts: List[str] = []
    title = (ev.get("title_text") or ev.get("title_raw") or ev.get("title") or "").strip()
    if title:
        parts.append(f"Title: {title}")

    src = (ev.get("source") or ev.get("source_name") or "").strip()
    if src:
        parts.append(f"Source: {src}")

    url = (ev.get("link") or ev.get("url") or "").strip()
    if url:
        parts.append(f"URL: {url}")

    summary = (ev.get("summary_text") or "").strip()
    if summary:
        parts.append(f"Summary: {summary}")

    body = (ev.get("body_text") or "").strip()
    if body:
        parts.append(f"Body: {body}")

    # Fallback to categorization_text if present
    cat_text = (ev.get("categorization_text") or "").strip()
    if cat_text and (not body or len(body) < 200):
        parts.append(f"Text: {cat_text}")

    return safe_truncate("\n".join(parts).strip(), max_chars)


def call_openai_opportunity_gate(
    client: "OpenAI",
    model: str,
    event_text: str,
    max_output_tokens: int,
    max_retries: int,
    sleep_s: float,
    tracker: Optional[TokenTracker] = None,
) -> Dict[str, Any]:
    """Stage 0: Determine if the event is an actionable business opportunity.

    Always returns a summary (even for non-opportunities).
    """
    if OpenAI is None:
        raise RuntimeError("openai package is not installed. Run: pip install openai")

    system = (
        "You are a senior Web3 SaaS business development analyst. "
        "Your job is to separate actionable business/partnership opportunities from general crypto news. "
        "An item is an opportunity ONLY if a BD/partnerships professional could take a concrete action within 1–4 weeks "
        "(outreach, integration, partnership pitch, vendor sourcing, sales lead, RFP/grant application, pilot proposal). "
        "If it is primarily market commentary, price action, macro narrative, general product announcements without a clear partnership angle, "
        "or speculative discussion, it is NOT an opportunity. "
        "Always write a concise factual summary based only on the event text. "
        "Do not invent facts."
    )

    user = (
        "Analyze the event below and return JSON that matches the schema.\n\n"
        "Event text:\n"
        f"{event_text}\n\n"
        "Instructions:\n"
        "1) summary: 2–3 sentences, neutral and factual (<= 450 characters).\n"
        "2) is_opportunity: true only if actionable within 1–4 weeks.\n"
        "3) confidence: 0..1 for the is_opportunity decision.\n"
        "4) opportunity_types: choose relevant types such as Partner/Integration, BD Lead/Sales, Grants/RFP, Hiring/Outsourcing, "
        "Co-marketing, Liquidity/Market-making, Infrastructure Vendor, Exchange Listing, Compliance/RegTech, Ecosystem Program.\n"
        "5) primary_company: the main org/project in focus, else ''.\n"
        "6) related_companies: other orgs/projects mentioned, else [].\n"
        "7) recommended_action: if is_opportunity=true, give one concrete next action; else ''.\n"
        "8) tags: 3–8 short tags grounded in the text (e.g., 'L2', 'stablecoin', 'custody', 'SDK').\n"
        "9) exclusion_reason: if is_opportunity=false, briefly say why (<= 140 chars); else ''.\n"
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
                response_format={"type": "json_schema", "json_schema": openai_opportunity_gate_schema()},
                max_tokens=max_output_tokens,
                temperature=0,
            )
            if tracker:
                tracker.add_usage(resp.usage, model)
            raw = resp.choices[0].message.content or ""
            data = json.loads(raw)
            if not isinstance(data, dict):
                raise ValueError("Opportunity gate response is not a JSON object")

            # Defensive cleanup
            data["summary"] = str(data.get("summary", "") or "").strip()[:600]
            data["primary_company"] = str(data.get("primary_company", "") or "").strip()[:140]
            data["recommended_action"] = str(data.get("recommended_action", "") or "").strip()[:220]
            data["exclusion_reason"] = str(data.get("exclusion_reason", "") or "").strip()[:180]

            try:
                data["confidence"] = max(0.0, min(1.0, float(data.get("confidence", 0.0) or 0.0)))
            except Exception:
                data["confidence"] = 0.0

            data["opportunity_types"] = [str(x).strip()[:60] for x in (data.get("opportunity_types") or []) if str(x).strip()]
            data["related_companies"] = [str(x).strip()[:80] for x in (data.get("related_companies") or []) if str(x).strip()]
            data["tags"] = [str(x).strip()[:40] for x in (data.get("tags") or []) if str(x).strip()]

            data["is_opportunity"] = bool(data.get("is_opportunity"))
            return data
        except Exception as e:
            # Quota exhaustion is not transient; do not waste retries.
            if _is_insufficient_quota(e):
                raise RuntimeError(
                    'OpenAI API quota exhausted (insufficient_quota). '
                    'Update billing / add credits for your OpenAI project, or use a different API key. '
                    'This is not a rate-limit error, so retry/sleep will not fix it.'
                ) from e

            last_err = e
            time.sleep(sleep_s * attempt)
            continue

    raise RuntimeError(f"OpenAI opportunity gate failed after {max_retries} attempts: {last_err}")

def call_openai_classifier(
    client: "OpenAI",
    model: str,
    event_text: str,
    candidates: List[Tuple[int, str, float]],
    max_output_tokens: int,
    max_retries: int,
    sleep_s: float,
    tracker: Optional[TokenTracker] = None,
) -> Dict[str, Any]:
    """Stage A: score each candidate category with confidence + short reason.

    Returns:
      {"category_predictions": [{"category_id": int, "confidence": float, "reason": str}, ...]}
    """
    if OpenAI is None:
        raise RuntimeError("openai package is not installed. Run: pip install openai")

    # Keep candidate list compact to reduce tokens. Prompts
    cand_lines = "\n".join([f"- {cid}: {name}" for cid, name, _sim in candidates])

    system = (
        "You are an expert Web3 SaaS business development classifier. "
        "The event has already been qualified as an actionable opportunity. "
        "Score how well the opportunity matches EACH candidate category. "
        "Use ONLY the provided candidate categories. "
        "Return a confidence in [0,1] for every candidate. "
        "Keep each reason to 1 short sentence, grounded only in the event text."
    )

    user = (
        f"Event text:\n{event_text}\n\n"
        f"Candidate categories (score ALL of these IDs):\n{cand_lines}\n\n"
        "Rules:\n"
        "- Output MUST include every candidate category exactly once.\n"
        "- confidence must be between 0 and 1.\n"
        "- reason must be 1 short sentence grounded in the event text (max 160 chars).\n"
        "- Do not invent facts.\n"
    )

    last_err: Optional[Exception] = None
    allowed = {cid for cid, _, _ in candidates}
    cand_pos = {cid: i for i, (cid, _, _) in enumerate(candidates)}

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
                temperature=0,
            )
            if tracker:
                tracker.add_usage(resp.usage, model)
            raw = resp.choices[0].message.content or ""

            try:
                data = json.loads(raw)
            except json.JSONDecodeError as je:
                print(f"[AI_pipeline_category] JSON decode error on attempt {attempt}: {je}", flush=True)
                print(f"[AI_pipeline_category] Raw head(800): {raw[:800]!r}", flush=True)
                print(f"[AI_pipeline_category] Raw tail(800): {raw[-800:]!r}", flush=True)
                raise

            preds_in = data.get("category_predictions") or []
            if not isinstance(preds_in, list):
                preds_in = []

            pred_map: Dict[int, Dict[str, Any]] = {}
            for p_ in preds_in:
                if not isinstance(p_, dict):
                    continue
                cid = p_.get("category_id")
                if cid is None:
                    continue
                try:
                    cid_i = int(cid)
                except Exception:
                    continue
                if cid_i not in allowed:
                    continue

                try:
                    conf_f = float(p_.get("confidence", 0.0) or 0.0)
                except Exception:
                    conf_f = 0.0
                conf_f = max(0.0, min(1.0, conf_f))

                reason = str(p_.get("reason", "") or "").strip()[:160]

                pred_map[cid_i] = {"category_id": cid_i, "confidence": conf_f, "reason": reason}

            # Fill missing candidates deterministically.
            for cid, name, _ in candidates:
                if cid not in pred_map:
                    pred_map[cid] = {
                        "category_id": cid,
                        "confidence": 0.0,
                        "reason": f"No clear evidence for {name} in the event text."[:160],
                    }

            preds = list(pred_map.values())
            preds.sort(key=lambda x: (-float(x.get("confidence", 0.0)), cand_pos.get(int(x["category_id"]), 10**9)))

            return {"category_predictions": preds}

        except Exception as e:
            # Quota exhaustion is not transient; do not waste retries.
            if _is_insufficient_quota(e):
                raise RuntimeError(
                    'OpenAI API quota exhausted (insufficient_quota). '
                    'Update billing / add credits for your OpenAI project, or use a different API key. '
                    'This is not a rate-limit error, so retry/sleep will not fix it.'
                ) from e

            last_err = e
            time.sleep(sleep_s * attempt)
            continue

    raise RuntimeError(f"OpenAI category scoring failed after {max_retries} attempts: {last_err}")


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


def openai_summary_and_enrichment_schema() -> Dict[str, Any]:
    """Combined schema for summary + enrichment in one LLM call."""
    return {
        "name": "summary_and_enrichment",
        "schema": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "summary": {"type": "string"},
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
                "summary",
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


def call_openai_summary_and_enrichment(
    client: "OpenAI",
    model: str,
    event_text: str,
    max_output_tokens: int,
    max_retries: int,
    sleep_s: float,
    tracker: Optional[TokenTracker] = None,
) -> Dict[str, Any]:
    """Combined call: generates summary + enrichment in one LLM call."""
    system = (
        "You are a Web3 intelligence analyst. "
        "For the given event, provide: "
        "1) A concise 2-3 sentence summary explaining what happened and why it matters. "
        "2) Structured enrichment data (entities, tokens, chains, key points, etc.). "
        "Do NOT invent facts. If a field is not present, return empty lists or nulls. "
        "Keep key_points to 1-3 bullets, why_it_matters to 1-2 bullets, recommended_action to one sentence."
    )

    user = (
        f"Event text:\n{event_text}\n\n"
        "Rules:\n"
        "- summary: 2-3 sentences explaining what happened and why it matters.\n"
        "- event_type: must be one of the enum values.\n"
        "- entities: organization/project/protocol names only (no generic words).\n"
        "- tokens: symbols like BTC, ETH; omit if not present.\n"
        "- chains: network names like Ethereum, Solana; omit if not present.\n"
        "- key_points: 1-3 short bullets.\n"
        "- why_it_matters: 1-2 short bullets.\n"
        "- recommended_action: one sentence.\n"
        "- contact_leads: only include leads explicitly present (names/roles/emails/urls). If none, return [].\n"
        "- confidence: 0-1 reflecting certainty.\n"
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
                response_format={"type": "json_schema", "json_schema": openai_summary_and_enrichment_schema()},
                max_tokens=max_output_tokens,
            )
            if tracker:
                tracker.add_usage(resp.usage, model)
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

            summary = str(data.get("summary", "")).strip()
            data["summary"] = summary

            return data
        except Exception as e:
            if _is_insufficient_quota(e):
                raise RuntimeError(
                    'OpenAI API quota exhausted (insufficient_quota). '
                    'Update billing / add credits for your OpenAI project, or use a different API key. '
                    'This is not a rate-limit error, so retry/sleep will not fix it.'
                ) from e

            last_err = e
            time.sleep(sleep_s * attempt)
            continue

    raise RuntimeError(f"OpenAI summary+enrichment call failed after {max_retries} attempts: {last_err}")


def call_openai_enricher(
    client: "OpenAI",
    model: str,
    event_text: str,
    opportunity_context: Dict[str, Any],
    max_output_tokens: int,
    max_retries: int,
    sleep_s: float,
    tracker: Optional[TokenTracker] = None,
) -> Dict[str, Any]:
    system = (
        "You are a Web3 intelligence analyst. "
        "Extract structured enrichment from the given event text. "
        "Do NOT invent facts. If a field is not present, return empty lists or nulls as allowed. "
        "Keep key_points to 1-3 bullets, why_it_matters to 1-2 bullets, and recommended_action to one sentence."
    )

    cat_line = ""
    try:
        pid = opportunity_context.get("primary_category_id")
        sec = opportunity_context.get("secondary_category_ids") or []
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
            if tracker:
                tracker.add_usage(resp.usage, model)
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
            # Quota exhaustion is not transient; do not waste retries.
            if _is_insufficient_quota(e):
                raise RuntimeError(
                    'OpenAI API quota exhausted (insufficient_quota). '
                    'Update billing / add credits for your OpenAI project, or use a different API key. '
                    'This is not a rate-limit error, so retry/sleep will not fix it.'
                ) from e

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
        help=(
            "Category master JSON path. Default: ./category_master.json "
        ),
    )

    # Categorization knobs
    parser.add_argument("--model", type=str, default=DEFAULT_MODEL, help="OpenAI model name (default gpt-4.1-mini).")
    parser.add_argument("--embed-model", type=str, default=DEFAULT_EMBED_MODEL, help="SentenceTransformer model name.")
    parser.add_argument(
        "--top-k",
        type=int,
        default=DEFAULT_TOP_K,
        help="Number of candidate categories to score via LLM (embedding shortlist size).",
    )
    parser.add_argument(
        "--pair-threshold",
        type=float,
        default=0.70,
        help="Emit category-event pairs only if confidence >= this threshold (default 0.70).",
    )

    # Opportunity gate
    parser.add_argument(
        "--opportunity-min-confidence",
        type=float,
        default=DEFAULT_OPP_GATE_MIN_CONF,
        help="Stage 0 opportunity gate: treat as opportunity only if gate confidence >= this (default 0.70).",
    )

    parser.add_argument(
        "--gate-max-event-chars",
        type=int,
        default=DEFAULT_GATE_MAX_EVENT_CHARS,
        help="Max chars from event text sent to the opportunity gate.",
    )
    parser.add_argument(
        "--gate-max-output-tokens",
        type=int,
        default=DEFAULT_GATE_MAX_OUTPUT_TOKENS,
        help="Max OpenAI output tokens for the opportunity gate.",
    )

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
        help="Only enrich when ai_category.confidence >= this (default 0.70).",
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
    parser.add_argument(
        "--skip-categorization",
        action="store_true",
        help="If set, skip opportunity gate and categorization; only run AI enrichment + summary for all events.",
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
        opp_master_path = Path(args.category_master)
    else:
        p1 = data_dir / DEFAULT_MASTER_FILENAME
        p2 = script_dir / DEFAULT_MASTER_FILENAME
        if p1.exists():
            opp_master_path = p1
        else:
            opp_master_path = p2

    if not in_path.exists():
        print(f"[AI_pipeline] ERROR: input not found: {in_path}")
        return 2
    if not opp_master_path.exists():
        print(f"[AI_pipeline] ERROR: category master not found: {opp_master_path}")
        return 2
    if SentenceTransformer is None:
        print("sentence-transformers is not installed. Run: pip install sentence-transformers")
        return 2

    opps = load_category_master(opp_master_path)
    if not opps:
        print("[AI_pipeline] ERROR: No categories found.")
        return 2

    st_model = SentenceTransformer(args.embed_model)
    opp_emb, opp_ids, opp_map = build_or_load_opportunity_embeddings(data_dir, opps, args.embed_model)

    client: Optional[OpenAI] = None
    if not args.dry_run:
        if OpenAI is None:
            print("openai is not installed. Run: pip install openai")
            return 2
        if not os.getenv("OPENAI_API_KEY"):
            print("[AI_pipeline] ERROR: OPENAI_API_KEY environment variable not set.")
            return 2
        client = OpenAI()

    # Initialize token tracker
    tracker = TokenTracker()

    # Clear caching - always write all events with opportunity_flag
    scanned = 0
    written = 0
    enriched_calls = 0
    skipped_low = 0
    started = time.time()

    out_path.parent.mkdir(parents=True, exist_ok=True)
    with out_path.open("w", encoding="utf-8") as fout:
        for ev in read_jsonl(in_path):
            scanned += 1
            out_ev = dict(ev)

            # Ensure ingested_at is set (used downstream for ordering + DB columns)
            if not (out_ev.get("ingested_at") or "").__str__().strip():
                out_ev["ingested_at"] = _now_iso()

            # ===============================================================
            # SKIP-CATEGORIZATION MODE: Only AI enrichment + summary, no opportunity flagging
            # ===============================================================
            if args.skip_categorization:
                # Preserve original preprocessed summary
                if "rss_summary_text" not in out_ev:
                    out_ev["rss_summary_text"] = out_ev.get("summary_text")

                # ---- Generate AI Summary + Enrichment in ONE LLM call ----
                # Use up to 6000 chars from the 15,000 char body
                event_text = build_event_text_for_enrichment(out_ev, 6000)
                
                if args.dry_run:
                    combined = {
                        "summary": "Dry-run summary",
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
                    combined = call_openai_summary_and_enrichment(
                        client=client,
                        model=args.model,
                        event_text=event_text,
                        max_output_tokens=800,  # Increased for summary + enrichment
                        max_retries=int(args.max_retries),
                        sleep_s=float(args.sleep),
                        tracker=tracker,
                    )
                    meta = {"skipped": False, "skipped_reason": None}
                    enriched_calls += 1

                # Set AI-generated summary
                summary = combined.get("summary", "").strip()
                if summary:
                    out_ev["summary_text"] = summary

                # Build enrichment object (excluding summary)
                enrichment = {k: v for k, v in combined.items() if k != "summary"}
                
                ai_enrichment = {
                    **enrichment,
                    **meta,
                    "created_at": _now_iso(),
                    "model": args.model if not args.dry_run else "dry-run",
                    "version": "enrich-v2-combined",
                    "max_event_chars": 6000,
                    "max_output_tokens": 800,
                }

                # No categorization or opportunity flagging
                out_ev["opportunity_flag"] = "N/A"
                out_ev["ai_category"] = None
                out_ev["ai_primary_category_id"] = None
                out_ev["ai_secondary_category_ids"] = []
                out_ev["ai_category_confidence"] = None
                out_ev["ai_category_predictions"] = []
                out_ev["ai_category_predictions_thresholded"] = []
                out_ev["ai_enrichment"] = ai_enrichment

                write_jsonl_line(fout, out_ev)
                written += 1

                if written > 0 and written % 25 == 0:
                    elapsed = time.time() - started
                    rate = written / elapsed if elapsed > 0 else 0.0
                    print(
                        f"[AI_pipeline] written={written} openai_enrich_calls={enriched_calls} rate={rate:.2f} ev/s"
                    )
                continue

            # ===============================================================
            # NORMAL MODE: Opportunity gate + categorization + enrichment
            # ===============================================================

            # ---- Stage 0: Opportunity gate (always runs; always returns summary) ----
            gate_text = build_event_text_for_gate(out_ev, int(args.gate_max_event_chars))
            if args.dry_run:
                gate = heuristic_opportunity_gate(out_ev)
            else:
                assert client is not None
                gate = call_openai_opportunity_gate(
                    client=client,
                    model=args.model,
                    event_text=gate_text,
                    max_output_tokens=int(args.gate_max_output_tokens),
                    max_retries=int(args.max_retries),
                    sleep_s=float(args.sleep),
                    tracker=tracker,
                )

            is_opp = bool(gate.get("is_opportunity")) and float(gate.get("confidence") or 0.0) >= float(
                args.opportunity_min_confidence
            )
            out_ev["opportunity_flag"] = _opportunity_flag(is_opp)

            # Preserve original preprocessed summary (RSS/description-based) for traceability
            if "rss_summary_text" not in out_ev:
                out_ev["rss_summary_text"] = out_ev.get("summary_text")

            # Always provide a summary for downstream UI/email.
            gate_summary = str(gate.get("summary") or "").strip()
            if gate_summary:
                out_ev["summary_text"] = gate_summary

            # ---- Stage 1: Categorization (ONLY for opportunities) ----
            ai_category: Dict[str, Any] = {
                "model": args.model if not args.dry_run else "dry-run",
                "embed_model": args.embed_model,
                "created_at": _now_iso(),
                "version": "ai-v3",
                "opportunity_gate": gate,
            }

            if not is_opp:
                # Non-opportunity: store gate info and skip categorization/enrichment
                ai_category.update(
                    {
                        "method": "opportunity-gate-only",
                        "candidate_opportunities": [],
                        "category_predictions": [],
                        "category_predictions_thresholded": [],
                        "primary_category_id": None,
                        "secondary_category_ids": [],
                        "confidence": 0.0,
                        "reasoning": "",
                    }
                )

                ai_enrichment = {
                    "skipped": True,
                    "skipped_reason": "not an opportunity (stage0)",
                    "created_at": _now_iso(),
                    "model": args.model if not args.dry_run else "dry-run",
                    "version": "enrich-v1",
                    "min_confidence_gate": float(args.min_confidence),
                    "max_event_chars": int(args.enrich_max_event_chars),
                    "max_output_tokens": int(args.enrich_max_output_tokens),
                }

                out_ev["ai_category"] = ai_category
                out_ev["ai_primary_category_id"] = None
                out_ev["ai_secondary_category_ids"] = []
                out_ev["ai_category_confidence"] = 0.0
                out_ev["ai_category_predictions"] = []
                out_ev["ai_category_predictions_thresholded"] = []
                out_ev["ai_enrichment"] = ai_enrichment
                write_jsonl_line(fout, out_ev)
                written += 1
                continue

            # Opportunity: run categorization
            event_text = build_event_text_for_categorization(out_ev, int(args.max_event_chars))
            top = shortlist_opportunities(st_model, event_text, opp_emb, opp_ids, int(args.top_k))
            candidates = [(oid, opp_map[oid].category_name, sim) for oid, sim in top]

            ai_category["candidate_opportunities"] = [
                {"id": oid, "name": name, "sim": round(sim, 4)} for oid, name, sim in candidates
            ]
            ai_category["max_event_chars"] = int(args.max_event_chars)
            ai_category["top_k"] = int(args.top_k)

            if args.dry_run:
                ai_category["category_predictions"] = [
                    {"category_id": oid, "confidence": 0.0, "reason": "dry-run (no OpenAI call)"}
                    for oid, _, _ in candidates
                ]
                ai_category["method"] = "sentence-transformers-only"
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
                    tracker=tracker,
                )
                ai_category.update(result)
                ai_category["method"] = "sentence-transformers+openai"

            preds = ai_category.get("category_predictions") or []
            if not isinstance(preds, list):
                preds = []

            # Primary category = top confidence prediction (single-category contract)
            primary_id = candidates[0][0] if candidates else None
            primary_conf = 0.0
            primary_reason = ""
            if preds:
                try:
                    primary_id = int(preds[0].get("category_id"))
                    primary_conf = float(preds[0].get("confidence", 0.0))
                    primary_reason = str(preds[0].get("reason", "")).strip()
                except Exception:
                    pass

            ai_category["primary_category_id"] = primary_id
            ai_category["secondary_category_ids"] = []
            ai_category["confidence"] = max(0.0, min(1.0, float(primary_conf)))
            ai_category["reasoning"] = primary_reason

            # Downstream convenience: only keep primary prediction if it passes pair_threshold
            if preds and float(primary_conf) >= float(args.pair_threshold):
                ai_category["category_predictions_thresholded"] = [preds[0]]
            else:
                ai_category["category_predictions_thresholded"] = []

            conf = float(ai_category.get("confidence", 0.0) or 0.0)

            # ---- Stage 2: Enrich (ONLY for opportunities; gated by category confidence) ----
            if conf < float(args.min_confidence):
                skipped_low += 1
                if args.only_high_confidence:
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
                    enrich_text = build_event_text_for_enrichment(out_ev, int(args.enrich_max_event_chars))
                    enrichment = call_openai_enricher(
                        client=client,
                        model=args.model,
                        event_text=enrich_text,
                        opportunity_context={
                            "primary_category_id": ai_category.get("primary_category_id"),
                            "secondary_category_ids": [],
                        },
                        max_output_tokens=int(args.enrich_max_output_tokens),
                        max_retries=int(args.max_retries),
                        sleep_s=float(args.sleep),
                        tracker=tracker,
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

            out_ev["ai_category"] = ai_category
            out_ev["ai_primary_category_id"] = ai_category.get("primary_category_id")
            out_ev["ai_secondary_category_ids"] = []
            out_ev["ai_category_confidence"] = ai_category.get("confidence")
            out_ev["ai_category_predictions"] = ai_category.get("category_predictions")
            out_ev["ai_category_predictions_thresholded"] = ai_category.get("category_predictions_thresholded")
            out_ev["ai_enrichment"] = ai_enrichment
            write_jsonl_line(fout, out_ev)
            written += 1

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

    # Print token usage and cost summary
    if not args.dry_run:
        tracker.print_summary()

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
