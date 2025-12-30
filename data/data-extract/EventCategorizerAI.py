#!/usr/bin/env python3
"""
EventCategorizerAI.py

Category-master-driven event categorization.

Goal
----
For each event record (JSONL), map to Category Master IDs using:
- Rule-based keyword + regex matching (category_rules.json)
- Weighted scoring (title vs body) + tie-break priority
- Conservative multi-label output (default max_labels=2)
- Confidence estimation + short reasoning (matched signals)

Inputs / Outputs
----------------
Input  (default):  ./Data/events_enriched.jsonl  (falls back to ./Data/events_clean.jsonl if missing)
Output (default): ./Data/events_categorized.jsonl

Config
------
Category master: category_master.json
Category rules : category_rules.json

Both are expected to be in the same folder as this script OR you can pass paths.

Dependencies
------------
Standard library only.

Usage
-----
python EventCategorizerAI.py

# Disable multi-label (only top-1)
python EventCategorizerAI.py --max-labels 1

# Debug scores per category
python EventCategorizerAI.py --debug-scores
"""

from __future__ import annotations

import argparse
import json
import math
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple


# -----------------------------
# Defaults (relative to script)
# -----------------------------

SCRIPT_DIR = Path(__file__).resolve().parent
DATA_DIR = SCRIPT_DIR / "Data"

DEFAULT_INPUT_PRIMARY = DATA_DIR / "events_enriched.jsonl"
DEFAULT_INPUT_FALLBACK = DATA_DIR / "events_clean.jsonl"
DEFAULT_OUTPUT = DATA_DIR / "events_categorized.jsonl"

DEFAULT_MASTER = SCRIPT_DIR / "category_master.json"
DEFAULT_RULES = SCRIPT_DIR / "category_rules.json"


# -----------------------------
# Data models
# -----------------------------

@dataclass
class RuleDefaults:
    max_labels: int = 2
    threshold: float = 2.0
    title_weight: float = 2.0
    body_weight: float = 1.0
    min_title_hits_for_auto: int = 1


@dataclass
class CategoryRule:
    category_id: int
    keywords: List[str]
    regex: List[str]


# -----------------------------
# IO helpers
# -----------------------------

def iter_jsonl(path: Path) -> Iterable[Dict[str, Any]]:
    """
    Robust JSONL reader.

    - Standard case: one JSON object per line.
    - Defensive case: if a line contains trailing text or multiple JSON objects,
      parse what we can using JSONDecoder.raw_decode.
    """
    decoder = json.JSONDecoder()
    with path.open("r", encoding="utf-8", errors="ignore") as f:
        for line in f:
            s = line.strip()
            if not s:
                continue

            # Fast path
            try:
                yield json.loads(s)
                continue
            except json.JSONDecodeError:
                pass

            # Slow path: attempt to decode one or more JSON objects from the line
            idx = 0
            n = len(s)
            while idx < n:
                # Skip whitespace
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
                    # If we cannot decode further, abandon this line.
                    break

def write_jsonl(path: Path, rows: Iterable[Dict[str, Any]]) -> int:
    path.parent.mkdir(parents=True, exist_ok=True)
    n = 0
    with path.open("w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
            n += 1
    return n


# -----------------------------
# Text + matching
# -----------------------------

_WORD = re.compile(r"[A-Za-z0-9]+")


def normalize(s: str) -> str:
    s = (s or "").lower()
    # Keep it simple and stable: lowercase and collapse whitespace.
    s = " ".join(s.split())
    return s


def count_keyword_hits(text: str, keyword: str) -> int:
    """
    Conservative keyword hit count:
    - If keyword has spaces, do substring match
    - Else, match as a word boundary token
    """
    if not text or not keyword:
        return 0
    k = keyword.strip().lower()
    if not k:
        return 0

    if " " in k:
        # phrase match
        return text.count(k)

    # token match
    # using regex boundary around alphanumerics
    pat = re.compile(rf"(?<![A-Za-z0-9]){re.escape(k)}(?![A-Za-z0-9])")
    return len(pat.findall(text))


def compile_regex_list(patterns: List[str]) -> List[re.Pattern]:
    compiled: List[re.Pattern] = []
    for p in patterns or []:
        try:
            compiled.append(re.compile(p, flags=re.IGNORECASE))
        except re.error:
            # ignore invalid patterns rather than crashing
            continue
    return compiled


def match_category(
    title: str,
    body: str,
    rule: CategoryRule,
    defaults: RuleDefaults,
    compiled_regex: List[re.Pattern],
) -> Tuple[float, Dict[str, Any]]:
    """
    Returns (score, evidence)
    evidence contains matched keywords/regex and hit counts split by title/body.
    """
    title_n = normalize(title)
    body_n = normalize(body)

    kw_hits_title: Dict[str, int] = {}
    kw_hits_body: Dict[str, int] = {}

    total_title_hits = 0
    total_body_hits = 0

    for kw in rule.keywords:
        ht = count_keyword_hits(title_n, kw)
        hb = count_keyword_hits(body_n, kw)
        if ht:
            kw_hits_title[kw] = ht
            total_title_hits += ht
        if hb:
            kw_hits_body[kw] = hb
            total_body_hits += hb

    rx_hits_title: List[str] = []
    rx_hits_body: List[str] = []

    for rx in compiled_regex:
        if title_n and rx.search(title_n):
            rx_hits_title.append(rx.pattern)
            total_title_hits += 1
        if body_n and rx.search(body_n):
            rx_hits_body.append(rx.pattern)
            total_body_hits += 1

    score = (total_title_hits * defaults.title_weight) + (total_body_hits * defaults.body_weight)

    evidence = {
        "category_id": rule.category_id,
        "title_hits": total_title_hits,
        "body_hits": total_body_hits,
        "keywords_title": kw_hits_title,
        "keywords_body": kw_hits_body,
        "regex_title": rx_hits_title,
        "regex_body": rx_hits_body,
    }
    return score, evidence


# -----------------------------
# Confidence + selection
# -----------------------------

def logistic(x: float) -> float:
    return 1.0 / (1.0 + math.exp(-x))


def estimate_confidence(score_top: float, score_2nd: float, threshold: float) -> float:
    """
    Converts scores to a confidence in [0, 1].
    Uses:
    - how far above threshold the top score is
    - the margin between top and second score
    """
    # base: how far above threshold
    base = logistic((score_top - threshold) / max(1.0, threshold))
    # margin contribution (stabilizes ties)
    margin = logistic((score_top - score_2nd) / 2.0) if score_2nd is not None else 0.75
    conf = 0.55 * base + 0.45 * margin
    # clamp to sensible display range
    return max(0.01, min(0.99, conf))


def pick_labels(
    scored: List[Tuple[int, float, Dict[str, Any]]],
    defaults: RuleDefaults,
    tie_break_priority: List[int],
) -> Tuple[List[int], int, float, List[Dict[str, Any]]]:
    """
    Choose up to max_labels categories above threshold.
    Returns (category_ids, primary_id, confidence, chosen_evidence)
    """
    # Sort by score desc, then by tie-break priority (lower index = higher priority), then by category_id
    priority_rank = {cid: i for i, cid in enumerate(tie_break_priority or [])}

    def sort_key(item):
        cid, score, _ev = item
        return (-score, priority_rank.get(cid, 10_000), cid)

    scored_sorted = sorted(scored, key=sort_key)

    # Select labels above threshold
    chosen = [x for x in scored_sorted if x[1] >= defaults.threshold]
    chosen = chosen[: max(1, defaults.max_labels)]  # always at least one label

    # If nothing meets threshold, still take top-1 (noise reduction still needs a bucket)
    if not chosen and scored_sorted:
        chosen = [scored_sorted[0]]

    category_ids = [cid for cid, _s, _e in chosen]
    primary_id = category_ids[0] if category_ids else None

    top_score = chosen[0][1] if chosen else 0.0
    second_score = scored_sorted[1][1] if len(scored_sorted) > 1 else 0.0
    conf = estimate_confidence(top_score, second_score, defaults.threshold)

    chosen_evidence = [ev for _cid, _s, ev in chosen]
    return category_ids, primary_id, conf, chosen_evidence


def short_reasoning(category_lookup: Dict[int, str], evidence: Dict[str, Any]) -> str:
    """
    Generate short reasoning string from evidence.
    """
    cid = evidence.get("category_id")
    name = category_lookup.get(cid, f"Category {cid}")
    parts: List[str] = [name]

    # Pull top signals
    kw_t = list(evidence.get("keywords_title", {}).keys())[:2]
    kw_b = list(evidence.get("keywords_body", {}).keys())[:2]
    rx_t = evidence.get("regex_title", [])[:1]
    rx_b = evidence.get("regex_body", [])[:1]

    signals = []
    if kw_t:
        signals.append(f"title:{', '.join(kw_t)}")
    if kw_b:
        signals.append(f"body:{', '.join(kw_b)}")
    if rx_t:
        signals.append("title:regex")
    if rx_b:
        signals.append("body:regex")

    if signals:
        parts.append("signals=" + "; ".join(signals))

    return " | ".join(parts)


# -----------------------------
# Main
# -----------------------------

def load_master(path: Path) -> Dict[int, Dict[str, Any]]:
    data = json.load(path.open("r", encoding="utf-8"))
    out: Dict[int, Dict[str, Any]] = {}
    for c in data.get("categories", []):
        cid = int(c["category_id"])
        out[cid] = c
    return out


def load_rules(path: Path) -> Tuple[RuleDefaults, List[int], List[CategoryRule]]:
    data = json.load(path.open("r", encoding="utf-8"))
    d = data.get("defaults", {}) or {}
    defaults = RuleDefaults(
        max_labels=int(d.get("max_labels", 2)),
        threshold=float(d.get("threshold", 2.0)),
        title_weight=float(d.get("title_weight", 2.0)),
        body_weight=float(d.get("body_weight", 1.0)),
        min_title_hits_for_auto=int(d.get("min_title_hits_for_auto", 1)),
    )
    tie_break = [int(x) for x in (data.get("tie_break_priority") or [])]

    cats: List[CategoryRule] = []
    for k, v in (data.get("categories") or {}).items():
        cid = int(k)
        keywords = list(v.get("keywords") or [])
        regex = list(v.get("regex") or [])
        cats.append(CategoryRule(category_id=cid, keywords=keywords, regex=regex))
    return defaults, tie_break, cats


def main() -> int:
    ap = argparse.ArgumentParser(description="Categorize events into Category Master IDs.")
    ap.add_argument("--input", default="", help="Input JSONL. Default: Data/events_enriched.jsonl (fallback to events_clean.jsonl)")
    ap.add_argument("--output", default=str(DEFAULT_OUTPUT), help=f"Output JSONL. Default: {DEFAULT_OUTPUT}")
    ap.add_argument("--category-master", default=str(DEFAULT_MASTER), help=f"Category master JSON. Default: {DEFAULT_MASTER}")
    ap.add_argument("--category-rules", default=str(DEFAULT_RULES), help=f"Category rules JSON. Default: {DEFAULT_RULES}")
    ap.add_argument("--max-labels", type=int, default=None, help="Override max_labels (multi-label).")
    ap.add_argument("--threshold", type=float, default=None, help="Override scoring threshold.")
    ap.add_argument("--debug-scores", action="store_true", help="Include per-category scores in output (larger files).")
    args = ap.parse_args()

    in_path = Path(args.input) if args.input else (DEFAULT_INPUT_PRIMARY if DEFAULT_INPUT_PRIMARY.exists() else DEFAULT_INPUT_FALLBACK)
    out_path = Path(args.output)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    master = load_master(Path(args.category_master))
    category_lookup = {cid: c.get("category_name", str(cid)) for cid, c in master.items()}

    defaults, tie_break, cat_rules = load_rules(Path(args.category_rules))

    # overrides
    if args.max_labels is not None:
        defaults.max_labels = max(1, int(args.max_labels))
    if args.threshold is not None:
        defaults.threshold = float(args.threshold)

    # precompile regex per category
    compiled = {r.category_id: compile_regex_list(r.regex) for r in cat_rules}

    rows_out: List[Dict[str, Any]] = []
    total = 0

    for ev in iter_jsonl(in_path):
        total += 1

        title = str(ev.get("title_text") or ev.get("title_raw") or ev.get("title") or "")
        # "body" here is everything beyond title for matching
        body = "\n".join([
            str(ev.get("summary_text") or ""),
            str(ev.get("body_text") or ""),
            str(ev.get("categorization_text") or ""),
        ]).strip()

        scored: List[Tuple[int, float, Dict[str, Any]]] = []
        for r in cat_rules:
            s, evidence = match_category(
                title=title,
                body=body,
                rule=r,
                defaults=defaults,
                compiled_regex=compiled.get(r.category_id, []),
            )
            scored.append((r.category_id, s, evidence))

        category_ids, primary_id, conf, chosen_evidence = pick_labels(scored, defaults, tie_break)

        # Short reasoning: one line per chosen label
        reasons = [short_reasoning(category_lookup, evd) for evd in chosen_evidence]

        out_ev = dict(ev)
        out_ev.update({
            "category_ids": category_ids,
            "primary_category_id": primary_id,
            "category_confidence": round(conf * 100.0, 1),  # percent
            "category_reasoning": reasons,
        })

        if args.debug_scores:
            # include compact score map
            out_ev["category_scores"] = {cid: round(score, 3) for cid, score, _e in sorted(scored, key=lambda x: (-x[1], x[0]))}

        rows_out.append(out_ev)

    written = write_jsonl(out_path, rows_out)

    print(f"[EventCategorizerAI] Input:  {in_path}")
    print(f"[EventCategorizerAI] Output: {out_path}")
    print(f"[EventCategorizerAI] Records read:    {total}")
    print(f"[EventCategorizerAI] Records written: {written}")
    print(f"[EventCategorizerAI] max_labels={defaults.max_labels}, threshold={defaults.threshold}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
