#!/usr/bin/env python3
"""OpportunityMatcher.py

Purpose
-------
User-centric opportunity finder: For each business user, analyze events from the database
and identify personalized partnership opportunities using AI.

Process Flow
------------
1. Fetch all relevant events from database (title, summary, description, tags, published_at, source)
2. Fetch all users with their business descriptions and interested opportunity categories
3. For each user:
   - Build deep business model understanding
   - Iterate through events in batches
   - Generate candidate opportunities
   - HARD FILTER by business model + actionability
   - Reframe weak but usable signals
   - Run feedback / critique pass
   - Assign calibrated confidence
   - Save opportunities to database
"""

from __future__ import annotations

import argparse
import json
import os
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

# ---------------------------
# Optional Imports
# ---------------------------

try:
    import psycopg2
    from psycopg2.extras import RealDictCursor
except Exception:
    psycopg2 = None

try:
    from openai import OpenAI, APIConnectionError, APITimeoutError
except Exception:
    OpenAI = None

try:
    from dotenv import load_dotenv
except Exception:
    load_dotenv = None


class OpenAIRequestTooLarge(Exception):
    pass


# ---------------------------
# Configuration
# ---------------------------

DEFAULT_MODEL = "gpt-4o"
DEFAULT_MAX_EVENTS_PER_BATCH = 50
DEFAULT_MAX_OUTPUT_TOKENS = 2200
DEFAULT_MIN_CONFIDENCE = 0.70

MAX_OPENAI_RETRIES = 3
OPENAI_RETRY_BACKOFF = 3.0
MAX_AI_ITERATIONS = 3

BATCH_SHRINK_STEP = 5
MIN_EVENTS_PER_BATCH = 5


# ---------------------------
# Helpers
# ---------------------------

def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _json_safe(obj: Any) -> Any:
    if isinstance(obj, datetime):
        return obj.isoformat()
    return obj


def _safe_json_load(raw: str) -> Optional[Dict[str, Any]]:
    try:
        return json.loads(raw)
    except Exception:
        return None


def normalize_confidence(value) -> float:
    if isinstance(value, (int, float)):
        return max(0.0, min(1.0, float(value)))

    if isinstance(value, str):
        v = value.lower().strip()
        mapping = {
            "very high": 0.9,
            "high": 0.8,
            "medium": 0.6,
            "low": 0.4,
            "very low": 0.2,
        }
        if v in mapping:
            return mapping[v]
        try:
            return float(v)
        except ValueError:
            return 0.0
    return 0.0


# ---------------------------
# Models
# ---------------------------

@dataclass
class Event:
    event_id: str
    title: Optional[str]
    summary: Optional[str]
    description: Optional[str]
    tags: List[str]
    published_at: Optional[str]
    source: Optional[str]
    url: Optional[str]

    def to_dict(self) -> Dict[str, Any]:
        return {
            "event_id": self.event_id,
            "title": self.title or "",
            "summary": self.summary or "",
            "description": self.description or "",
            "tags": self.tags or [],
            "published_at": self.published_at or "",
            "source": self.source or "",
            "url": self.url or "",
        }


@dataclass
class User:
    email: str
    name: Optional[str]
    business_description: Optional[str]
    interested_categories: List[str]

    def get_context(self) -> str:
        parts = []
        if self.name:
            parts.append(f"User: {self.name}")
        parts.append(f"Email: {self.email}")
        if self.business_description:
            parts.append(f"\nBusiness Description:\n{self.business_description}")
        if self.interested_categories:
            parts.append(
                f"\nInterested Opportunity Categories: {', '.join(self.interested_categories)}"
            )
        return "\n".join(parts)


@dataclass
class Opportunity:
    opportunity_id: str
    for_email: str
    title: str
    summary: str
    reason: str
    who_to_contact: Optional[str]
    suggested_outreach_angle: str
    categories: List[str]
    time_found: str
    confidence: float
    tags: List[str]
    target_company: Optional[str]
    sources: List[str]
    event_ids: List[str]


# ---------------------------
# Database
# ---------------------------

class DatabaseManager:
    def __init__(self, host, port, user, password, database):
        if psycopg2 is None:
            raise RuntimeError("psycopg2 not installed")

        self.conn = psycopg2.connect(
            host=host, port=port, user=user, password=password, database=database
        )
        self.conn.autocommit = False

    def fetch_events(self, days_back=30):
        query = """
        SELECT event_id, title, summary_text, body_text, published_at, source, url
        FROM final_events
        WHERE published_at >= NOW() - INTERVAL %s
        ORDER BY published_at DESC
        """
        with self.conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(query, (f"{days_back} days",))
            rows = cur.fetchall()

        return [
            Event(
                event_id=r["event_id"],
                title=r.get("title"),
                summary=r.get("summary_text"),
                description=r.get("body_text"),
                tags=[],
                published_at=r["published_at"].isoformat() if r.get("published_at") else None,
                source=r.get("source"),
                url=r.get("url"),
            )
            for r in rows
        ]

    def fetch_users(self):
        with self.conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute("SELECT email, name, business_summary, categories FROM users")
            rows = cur.fetchall()

        return [
            User(
                email=r["email"],
                name=r.get("name"),
                business_description=r.get("business_summary"),
                interested_categories=r.get("categories") or [],
            )
            for r in rows
        ]

    def save_opportunities(self, opportunities: List[Opportunity]) -> int:
        if not opportunities:
            return 0

        query = """
        INSERT INTO opportunities (
            opportunity_id, for_email, title, summary, reason,
            who_to_contact, suggested_outreach_angle, categories,
            time_found, confidence, tags, target_company, sources, event_ids
        ) VALUES (
            %s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s
        )
        ON CONFLICT (opportunity_id) DO NOTHING
        """

        with self.conn.cursor() as cur:
            for o in opportunities:
                cur.execute(query, (
                    o.opportunity_id,
                    o.for_email,
                    o.title,
                    o.summary,
                    o.reason,
                    o.who_to_contact,
                    o.suggested_outreach_angle,
                    o.categories,
                    o.time_found,
                    o.confidence,
                    o.tags,
                    o.target_company,
                    o.sources,
                    o.event_ids,
                ))

        self.conn.commit()
        return len(opportunities)

    def get_existing_opportunity_count(self, email):
        with self.conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute("SELECT COUNT(*) cnt FROM opportunities WHERE for_email=%s", (email,))
            return cur.fetchone()["cnt"]

    def close(self):
        self.conn.close()


# ---------------------------
# OpenAI Core Call
# ---------------------------

def _openai_call(client: OpenAI, **kwargs):
    for attempt in range(1, MAX_OPENAI_RETRIES + 1):
        try:
            return client.chat.completions.create(**kwargs)
        except (APIConnectionError, APITimeoutError) as e:
            print(f"[OpportunityMatcher] WARNING OpenAI retry {attempt}: {e}")
            time.sleep(OPENAI_RETRY_BACKOFF * attempt)
        except Exception as e:
            if "TPM" in str(e) or "Request too large" in str(e):
                raise OpenAIRequestTooLarge(str(e))
            raise
    return None


# ---------------------------
# AI: Business Context
# ---------------------------

def generate_business_context(client, model, user: User) -> str:
    resp = _openai_call(
        client,
        model=model,
        messages=[
            {
                "role": "system",
                "content": (
                    "You are a senior B2B strategist.\n"
                    "Extract the user's TRUE business model:\n"
                    "- What they sell\n"
                    "- Who they sell to\n"
                    "- How they make money\n"
                    "- What opportunities FIT\n"
                    "- What opportunities DO NOT FIT"
                ),
            },
            {"role": "user", "content": user.get_context()},
        ],
        temperature=0.2,
        max_tokens=500,
    )
    print("[OpportunityMatcher]   Business context generated")
    return resp.choices[0].message.content.strip()


# ---------------------------
# AI: Multi-step Opportunity Pipeline
# ---------------------------

def call_openai_opportunity_pipeline(
    client: OpenAI,
    model: str,
    business_context: str,
    events: List[Event],
    max_output_tokens: int,
) -> List[Dict[str, Any]]:

    payload = json.dumps([e.to_dict() for e in events], default=_json_safe)

    system_prompt = """
You are an AI opportunity analyst.

PIPELINE YOU MUST FOLLOW INTERNALLY:
1) HARD FILTER by business model (discard mismatches)
2) Identify actionable opportunities ONLY
3) Reframe weak but usable signals into concrete actions
4) Explicitly state WHAT IS MISSING to execute
5) Self-CRITIQUE: remove vague or speculative ideas
6) Assign conservative confidence (numeric 0–1)

DISCARD:
- Market commentary
- News without execution
- Wrong business fit
- Ideas requiring capabilities the user lacks

RETURN ONLY JSON:
{ "opportunities": [...] }
"""

    user_prompt = f"""
BUSINESS CONTEXT:
{business_context}

EVENTS:
{payload}

Each opportunity MUST include:
- title
- summary (include WHAT IS MISSING)
- reason (why profitable for THIS business)
- who_to_contact (role/team)
- suggested_outreach_angle
- categories (ordered)
- confidence (0–1, conservative)
- tags
- target_company
- source_event_ids

If nothing actionable exists, return an empty array.
"""

    resp = _openai_call(
        client,
        model=model,
        messages=[
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        temperature=0.25,
        max_tokens=max_output_tokens,
    )

    parsed = _safe_json_load(resp.choices[0].message.content)
    return parsed.get("opportunities", []) if parsed else []


# ---------------------------
# Main Processing
# ---------------------------

def process_user_opportunities(
    db, client, model, user, events,
    max_events_per_batch, min_confidence, max_output_tokens
):

    print(f"\n[OpportunityMatcher] Processing user: {user.email}")
    print(f"[OpportunityMatcher]   Existing opportunities: {db.get_existing_opportunity_count(user.email)}")

    business_context = generate_business_context(client, model, user)
    all_opps: List[Opportunity] = []

    cursor = 0
    iteration = 0

    while iteration < MAX_AI_ITERATIONS and cursor < len(events):
        iteration += 1
        print(f"[OpportunityMatcher]   AI iteration {iteration}")

        batch_size = min(max_events_per_batch, len(events) - cursor)

        while batch_size >= MIN_EVENTS_PER_BATCH:
            batch = events[cursor: cursor + batch_size]
            print(f"[OpportunityMatcher]   Batch ({len(batch)} events)...", end=" ")

            try:
                raw_opps = call_openai_opportunity_pipeline(
                    client, model, business_context, batch, max_output_tokens
                )

                for ro in raw_opps:
                    conf = normalize_confidence(ro.get("confidence"))
                    if conf < min_confidence:
                        continue

                    sources = []
                    for eid in ro.get("source_event_ids", []):
                        for ev in batch:
                            if ev.event_id == eid and ev.url:
                                sources.append(ev.url)

                    all_opps.append(
                        Opportunity(
                            opportunity_id=str(uuid.uuid4()),
                            for_email=user.email,
                            title=ro["title"],
                            summary=ro["summary"],
                            reason=ro["reason"],
                            who_to_contact=ro.get("who_to_contact"),
                            suggested_outreach_angle=ro["suggested_outreach_angle"],
                            categories=ro.get("categories", []),
                            time_found=_now_iso(),
                            confidence=conf,
                            tags=ro.get("tags", []),
                            target_company=ro.get("target_company"),
                            sources=sources,
                            event_ids=ro.get("source_event_ids", []),
                        )
                    )

                print(f"found {len(raw_opps)} opportunities")
                cursor += batch_size
                break

            except OpenAIRequestTooLarge:
                batch_size -= BATCH_SHRINK_STEP
                print(f"\n[OpportunityMatcher] WARNING: shrinking batch to {batch_size}")

    if all_opps:
        saved = db.save_opportunities(all_opps)
        print(f"[OpportunityMatcher]   Saved {saved} new opportunities")
        return saved

    print("[OpportunityMatcher]   No opportunities found")
    return 0


# ---------------------------
# Entry Point
# ---------------------------

def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", default=DEFAULT_MODEL)
    parser.add_argument("--days-back", type=int, default=30)
    parser.add_argument("--max-events-per-batch", type=int, default=DEFAULT_MAX_EVENTS_PER_BATCH)
    parser.add_argument("--max-output-tokens", type=int, default=DEFAULT_MAX_OUTPUT_TOKENS)
    parser.add_argument("--min-confidence", type=float, default=DEFAULT_MIN_CONFIDENCE)
    parser.add_argument("--user-email")
    args = parser.parse_args()

    if load_dotenv:
        load_dotenv()

    if not os.getenv("OPENAI_API_KEY"):
        print("[OpportunityMatcher] ERROR: OPENAI_API_KEY not set")
        return 1

    client = OpenAI()

    db = DatabaseManager(
        os.getenv("DB_HOST"),
        int(os.getenv("DB_PORT", "5432")),
        os.getenv("DB_USER"),
        os.getenv("DB_PASSWORD"),
        os.getenv("DB_NAME"),
    )

    print("[OpportunityMatcher] Connected to database")

    events = db.fetch_events(days_back=args.days_back)
    print(f"[OpportunityMatcher] Loaded {len(events)} events")

    users = db.fetch_users()
    if args.user_email:
        users = [u for u in users if u.email == args.user_email]

    total = 0
    for u in users:
        total += process_user_opportunities(
            db, client, args.model, u, events,
            args.max_events_per_batch,
            args.min_confidence,
            args.max_output_tokens,
        )

    print(f"\n[OpportunityMatcher] COMPLETE — Total opportunities created: {total}")
    db.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
