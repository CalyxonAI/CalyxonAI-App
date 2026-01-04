#!/usr/bin/env python3
"""
EventAICategorizer_OpenAI.py

Hybrid AI categorization for RSS events:
1) Local semantic shortlist using SentenceTransformer (fast, $0)
2) Final primary/secondary selection using OpenAI LLM with Structured Outputs JSON schema

Reads:  Data/events_enriched.jsonl (JSON Lines)
Writes: Data/events_ai.jsonl (JSON Lines) with an added "ai_category" block

Key constraints ("limits baked in"):
- shortlists categories to top_k (default 12)
- truncates event text to max_event_chars (default 4000)
- caps OpenAI output tokens (default 250)
- caching: skips event_ids already written to output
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


DEFAULT_MODEL = "gpt-4o-mini"
DEFAULT_EMBED_MODEL = "sentence-transformers/all-MiniLM-L6-v2"

DEFAULT_TOP_K = 12
DEFAULT_MAX_EVENT_CHARS = 4000
DEFAULT_MAX_OUTPUT_TOKENS = 250

CACHE_EMB_FILENAME = "category_embeddings.npz"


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


def build_event_text(ev: Dict[str, Any], max_chars: int) -> str:
    text = (ev.get("categorization_text") or "").strip()
    if not text:
        title = (ev.get("title_text") or ev.get("title_raw") or "").strip()
        summ = (ev.get("summary_text") or "").strip()
        body = (ev.get("body_text") or "").strip()
        text = "\n".join([t for t in [title, summ, body] if t])
    return safe_truncate(text, max_chars)


def shortlist_categories(
    model: SentenceTransformer,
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


def openai_json_schema() -> Dict[str, Any]:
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
    client: OpenAI,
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
                response_format={"type": "json_schema", "json_schema": openai_json_schema()},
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
    parser = argparse.ArgumentParser(description="AI categorization: SentenceTransformer shortlist + OpenAI final.")
    parser.add_argument("--input", type=str, default="", help="Input JSONL path. Default: Data/events_enriched.jsonl")
    parser.add_argument("--output", type=str, default="", help="Output JSONL path. Default: Data/events_ai.jsonl")
    parser.add_argument(
        "--category-master",
        type=str,
        default="",
        help="Category master JSON path. Default: ./Data/category_master.json if exists else ./category_master.json",
    )
    parser.add_argument("--model", type=str, default=DEFAULT_MODEL, help="OpenAI model name (default gpt-4o-mini).")
    parser.add_argument("--embed-model", type=str, default=DEFAULT_EMBED_MODEL, help="SentenceTransformer model name.")
    parser.add_argument("--top-k", type=int, default=DEFAULT_TOP_K, help="Number of candidate categories to send to LLM.")
    parser.add_argument("--max-event-chars", type=int, default=DEFAULT_MAX_EVENT_CHARS, help="Max chars from event text.")
    parser.add_argument("--max-output-tokens", type=int, default=DEFAULT_MAX_OUTPUT_TOKENS, help="Max OpenAI output tokens.")
    parser.add_argument("--max-retries", type=int, default=3, help="Retries for OpenAI calls.")
    parser.add_argument("--sleep", type=float, default=0.15, help="Base sleep seconds for retry backoff.")
    parser.add_argument("--dry-run", action="store_true", help="Do everything except call OpenAI; writes shortlist only.")
    args = parser.parse_args()

    script_dir = Path(__file__).resolve().parent
    data_dir = script_dir / "Data"
    data_dir.mkdir(parents=True, exist_ok=True)

    in_path = Path(args.input) if args.input else (data_dir / "events_enriched.jsonl")
    out_path = Path(args.output) if args.output else (data_dir / "events_ai.jsonl")

    if args.category_master:
        cat_master_path = Path(args.category_master)
    else:
        p1 = data_dir / "category_master.json"
        p2 = script_dir / "category_master.json"
        cat_master_path = p1 if p1.exists() else p2

    if not in_path.exists():
        print(f"[EventAICategorizer_OpenAI] ERROR: input not found: {in_path}")
        return 2
    if not cat_master_path.exists():
        print(f"[EventAICategorizer_OpenAI] ERROR: category master not found: {cat_master_path}")
        return 2

    cats = load_category_master(cat_master_path)
    if not cats:
        print("[EventAICategorizer_OpenAI] ERROR: No categories found.")
        return 2

    if SentenceTransformer is None:
        print("sentence-transformers is not installed. Run: pip install sentence-transformers")
        return 2

    st_model = SentenceTransformer(args.embed_model)
    cat_emb, cat_ids, cat_map = build_or_load_category_embeddings(data_dir, cats, args.embed_model)

    client = None
    if not args.dry_run:
        if OpenAI is None:
            print("openai is not installed. Run: pip install openai")
            return 2
        if not os.getenv("OPENAI_API_KEY"):
            print("[EventAICategorizer_OpenAI] ERROR: OPENAI_API_KEY environment variable not set.")
            return 2
        client = OpenAI()

    done_ids = load_existing_event_ids(out_path)

    total = 0
    written = 0
    started = time.time()

    out_path.parent.mkdir(parents=True, exist_ok=True)
    with out_path.open("a", encoding="utf-8") as fout:
        for ev in read_jsonl(in_path):
            total += 1
            eid = ev.get("event_id")
            if eid and eid in done_ids:
                continue

            event_text = build_event_text(ev, args.max_event_chars)
            top = shortlist_categories(st_model, event_text, cat_emb, cat_ids, args.top_k)
            candidates = [(cid, cat_map[cid].category_name, sim) for cid, sim in top]

            ai_block: Dict[str, Any] = {
                "candidate_categories": [{"id": cid, "name": name, "sim": round(sim, 4)} for cid, name, sim in candidates],
                "model": args.model if not args.dry_run else "dry-run",
                "embed_model": args.embed_model,
                "max_event_chars": args.max_event_chars,
                "top_k": args.top_k,
                "created_at": _now_iso(),
                "version": "ai-v1",
            }

            if args.dry_run:
                ai_block.update(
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
                    max_output_tokens=args.max_output_tokens,
                    max_retries=args.max_retries,
                    sleep_s=args.sleep,
                )
                ai_block.update(result)
                ai_block["method"] = "sentence-transformers+openai"

            out_ev = dict(ev)
            out_ev["ai_category"] = ai_block
            write_jsonl_line(fout, out_ev)
            written += 1
            if eid:
                done_ids.add(eid)

            if written > 0 and written % 25 == 0:
                elapsed = time.time() - started
                rate = written / elapsed if elapsed > 0 else 0.0
                print(f"[EventAICategorizer_OpenAI] processed={written} rate={rate:.2f} ev/s")

    print(f"[EventAICategorizer_OpenAI] Input:  {in_path}")
    print(f"[EventAICategorizer_OpenAI] Output: {out_path}")
    print(f"[EventAICategorizer_OpenAI] Records scanned:   {total}")
    print(f"[EventAICategorizer_OpenAI] Records appended: {written}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
