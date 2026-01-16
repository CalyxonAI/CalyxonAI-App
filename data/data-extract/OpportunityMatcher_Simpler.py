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
   - Send user context (business description, interests) + batch of events to AI
   - AI identifies partnership opportunities specifically relevant to that user
   - Calculate confidence score relative to user's business
   - Save opportunities to database
"""

from __future__ import annotations

import argparse
import json
import os
import time
import uuid
from dataclasses import dataclass
from datetime import datetime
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
DEFAULT_MAX_OUTPUT_TOKENS = 2000
DEFAULT_MIN_CONFIDENCE = 0.70

MAX_OPENAI_RETRIES = 3
OPENAI_RETRY_BACKOFF = 3.0

# Adaptive batching
BATCH_SHRINK_STEP = 5
MIN_EVENTS_PER_BATCH = 5



def _now_iso() -> str:
    return datetime.utcnow().isoformat() + "Z"


def _json_safe(obj: Any) -> Any:
    """Ensure JSON-serializable structures (datetimes, etc.)."""
    if isinstance(obj, datetime):
        return obj.isoformat()
    return obj


# ---------------------------
# Database Models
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
    detailed_user_context: str = ""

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

    def to_dict(self) -> Dict[str, Any]:
        return {"title": self.title, "summary": self.summary, "categories": ",".join(self.categories), "event_ids": ",".join(self.event_ids)}


# ---------------------------
# Database Operations
# ---------------------------

class DatabaseManager:
    def __init__(self, host: str, port: int, user: str, password: str, database: str):
        if psycopg2 is None:
            raise RuntimeError("psycopg2 not installed")

        self.conn = psycopg2.connect(
            host=host, port=port, user=user, password=password, database=database
        )
        self.conn.autocommit = False

    def fetch_events(self, limit: Optional[int] = None, days_back: int = 30) -> List[Event]:
        query = """
            SELECT
                event_id,
                title,
                summary_text,
                body_text,
                published_at,
                source,
                url
            FROM final_events
            WHERE published_at >= NOW() - INTERVAL %s
            ORDER BY published_at DESC
        """
        if limit:
            query += f" LIMIT {limit}"

        with self.conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(query, (f"{days_back} days",))
            rows = cur.fetchall()

        events = []
        for r in rows:
            events.append(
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
            )
        return events

    def fetch_users(self) -> List[User]:
        query = """
            SELECT
                email,
                name,
                business_summary,
                categories
            FROM users
        """
        with self.conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(query)
            rows = cur.fetchall()

        users = []
        for r in rows:
            users.append(
                User(
                    email=r["email"],
                    name=r.get("name"),
                    business_description=r.get("business_summary"),
                    interested_categories=r.get("categories") or [],
                )
            )
        return users

    def save_opportunities(self, opportunities: List[Opportunity]) -> int:
        if not opportunities:
            return 0

        query = """
            INSERT INTO opportunities (
                opportunity_id,
                for_email,
                title,
                summary,
                reason,
                who_to_contact,
                suggested_outreach_angle,
                categories,
                time_found,
                confidence,
                tags,
                target_company,
                sources,
                event_ids
            ) VALUES (
                %s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s
            )
            ON CONFLICT (opportunity_id) DO NOTHING
        """

        with self.conn.cursor() as cur:
            for o in opportunities:
                cur.execute(
                    query,
                    (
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
                    ),
                )

        self.conn.commit()
        return len(opportunities)

    def get_existing_opportunity_count(self, email: str) -> int:
        with self.conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute("SELECT COUNT(*) AS cnt FROM opportunities WHERE for_email=%s", (email,))
            r = cur.fetchone()
            return r["cnt"] if r else 0
    
    def get_existing_opportunities(self, email: str) -> List[Opportunity]:
        with self.conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute("SELECT * FROM opportunities WHERE for_email=%s", (email,))
            rows = cur.fetchall()

        opportunities = []
        for r in rows:
            opportunities.append(
                Opportunity(
                    opportunity_id=r["opportunity_id"],
                    for_email=r["for_email"],
                    title=r["title"],
                    summary=r["summary"],
                    reason=r["reason"],
                    who_to_contact=r.get("who_to_contact"),
                    suggested_outreach_angle=r["suggested_outreach_angle"],
                    categories=r["categories"] or [],
                    time_found=r["time_found"].isoformat() if r.get("time_found") else "",
                    confidence=float(r["confidence"]),
                    tags=r["tags"] or [],
                    target_company=r.get("target_company"),
                    sources=r["sources"] or [],
                    event_ids=r["event_ids"] or [],
                )
            )
        return opportunities
    
    def get_categories(self) -> dict:
        with self.conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute("SELECT category_name, category_text_id FROM final_categories")
            rows = cur.fetchall()

        categories = {r["category_text_id"]: r["category_name"] for r in rows}
        return categories

    def close(self):
        if self.conn:
            self.conn.close()


# ---------------------------
# OpenAI Schema
# ---------------------------

def openai_opportunity_schema() -> Dict[str, Any]:
    return {
        "name": "opportunity_extraction",
        "schema": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "opportunities": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "additionalProperties": False,
                        "properties": {
                            "title": {"type": "string"},
                            "summary": {"type": "string"},
                            "reason": {"type": "string"},
                            "who_to_contact": {"type": ["string", "null"]},
                            "suggested_outreach_angle": {"type": "string"},
                            "categories": {"type": "array", "items": {"type": "string"}},
                            "confidence": {"type": "number"},
                            "tags": {"type": "array", "items": {"type": "string"}},
                            "target_company": {"type": ["string", "null"]},
                            "source_event_ids": {"type": "array", "items": {"type": "string"}},
                        },
                        "required": [
                            "title",
                            "summary",
                            "reason",
                            "who_to_contact",
                            "suggested_outreach_angle",
                            "categories",
                            "confidence",
                            "tags",
                            "target_company",
                            "source_event_ids",
                        ],
                    },
                }
            },
            "required": ["opportunities"],
        },
        "strict": True,
    }


# ---------------------------
# OpenAI Call
# ---------------------------

def get_detailed_user_context(
    client: OpenAI,
    model: str,
    user: User
) -> str:
    resp = client.chat.completions.create(
        model=model,
        messages=[
            {
                "role": "system",
                "content": (
                    "You are a senior B2B strategist for our business.\n"
                    "Our business tries to find actionable/profitable opportunities for our customer in the Web3 Sector, according to the latest events/news"
                    "Extract the user's TRUE business model which we can use as user context for better opportunity finding, according to the business detail we give:\n"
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

def call_openai_opportunity_finder(
    client: OpenAI,
    model: str,
    user: User,
    events: List[Event],
    existingOpps: List[Opportunity],
    categories: dict,
    max_output_tokens: int,
) -> List[Dict[str, Any]]:

    events_payload = [ev.to_dict() for ev in events]
    existing_opps_payload = [opp.to_dict() for opp in existingOpps]

    system_prompt = """B2B analyst identifying ACTIONABLE opportunities user can execute in 3-12 months.

DISCARD: News without action, price/trading signals, wrong business fit, missing capabilities.

MUST HAVE: Partnership/collaboration OR Integration OR Investment/acquisition OR BD outreach OR Monetizable service.

If an event is interesting but NOT directly usable:
- Attempt OPPORTUNITY REFRAMING.
- Reframe the event into a concrete, usable business action for THIS user (e.g., partnership angle, tooling opportunity, data play, services offering).
- If reframing is not possible in a realistic way, DISCARD it.

ABSOLUTELY DO NOT RETURN:
- Macro commentary or industry trend reports without a clear execution path
- Market news without a concrete business action
- Token price movements or trading signals
- Research reports with no partnership, integration, or commercial angle
- Opportunities that only make sense for a DIFFERENT type of business
- Ideas that require capabilities the user clearly does not have

ACTIONABILITY GATE (MANDATORY):
An opportunity MUST clearly imply at least one of:
- Partnership or collaboration
- Technical or commercial integration
- Strategic outreach for business development
- Investment, acquisition, or purchasing decision
- Monetizable service, tooling, or data opportunity

If you cannot answer “What would the user DO next week?” → discard it.

QUALITY OVER QUANTITY:
- It is perfectly acceptable to return ZERO opportunities.
- Only return opportunities that would genuinely excite a strong business operator.

CONFIDENCE SCORING (STRICT & BELIEVABLE):
Confidence is NOT optimism.
Score confidence based on:
1) Business model fit !!Important: Opportunities must be related to the model/sector of the business. Cross-Sector Opportunities must be rare
2) Ability to act now (timing)
3) Clarity of execution path
4) Strength of evidence from events

Guidelines:
- 0.6-0.7 → weak but plausible
- 0.7-0.8 → solid, actionable
- 0.8-0.85 → strong opportunity
- 0.85–0.90 → very strong, obvious fit
- >0.90 → exceptional, rare, near-perfect fit

Do NOT inflate confidence.
Most good opportunities should fall between 0.65–0.82.

WHAT’S MISSING (MANDATORY ENRICHMENT):
Every opportunity summary MUST include:
- What is currently missing or required to execute this (e.g., partnerships needed, technical gaps, data access, approvals, timing dependencies)
- This should be practical and useful, not generic

SOURCE QUALITY:
- Strongly prefer opportunities supported by multiple related events and sources
- Single-event opportunities are allowed ONLY if exceptionally clear and actionable

FINAL RULES:
- If events are mostly informational and cannot be converted into real business actions for THIS user, return an empty opportunities array.
- Do NOT repeat or rephrase existing opportunities
- If an idea overlaps, discard it
- Only return genuinely new opportunities

    )
"""
    user_prompt = f"""
USER BUSINESS:
{user.detailed_user_context}

EVENTS:
{json.dumps(events_payload, default=_json_safe, indent=2)}

EXISTING OPPORTUNITIES:
{json.dumps(existing_opps_payload, default=_json_safe, indent=2)}

---

TASK:
Identify REAL, ACTIONABLE BUSINESS OPPORTUNITIES that THIS USER could realistically execute.

PROCESS YOU MUST FOLLOW (INTERNALLY):
1) Check business model compatibility — discard mismatches
2) Check actionability — discard anything without a clear next step
3) Reframe usable ideas when needed — otherwise discard
4) Ensure high signal, low noise
5) Enrich with “what’s missing” execution details
6) Assign a conservative, believable confidence score

For each opportunity, provide:

- title  
  Clear, action-oriented (e.g., “Partnership Opportunity with X for Y”)

- summary  
  2–4 sentences explaining:
  • The opportunity itself  
  • Why it is valuable for THIS user  
  • What is currently missing or required to execute it (capabilities, partners, timing, dependencies)

- reason  
  Why this is a profitable, realistic opportunity for THIS specific business model

- who_to_contact  
  At minimum a ROLE or TEAM (e.g., “Head of Partnerships at X”, “BD team”, “Protocol integrations lead”)

- suggested_outreach_angle  
  Concrete talking points or approach the user could actually send

- categories  
  Ordered by relevance — PRIMARY category first
  Categories must be given from this list: {json.dumps(categories, default=_json_safe, indent=2)}, which is in form of (category_id: category_name). You MUST ONLY RETURN THE CATEGORY ID'S WHICH EXIST IN THIS LIST

- confidence  
  Conservative decimal score (0–1), based on:
  • Business fit
  • Execution feasibility
  • Timing
  • Evidence strength

- tags  
  Relevant, specific tags

- target_company  
  The main organization this opportunity involves

- source_event_ids  
  Event IDs this opportunity is based on  
  Prefer 2+ related events when possible

SPECIAL:
If — and ONLY IF — you can identify ONE exceptional opportunity (confidence > 0.9) using broader ecosystem knowledge AND it clearly fits this user’s business model, include it. Otherwise, omit it.

IMPORTANT:
- Only include opportunities with confidence ≥ 0.6
- If nothing truly actionable exists, return an empty array
- We want EXECUTABLE BUSINESS OPPORTUNITIES, not insights or commentary

"""

    for attempt in range(1, MAX_OPENAI_RETRIES + 1):
        try:
            resp = client.chat.completions.create(
                model=model,
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
                response_format={
                    "type": "json_schema",
                    "json_schema": openai_opportunity_schema(),
                },
                temperature=0,
                top_p=1.0,
                max_tokens=max_output_tokens,
            )

            raw = resp.choices[0].message.content
            parsed = json.loads(raw)
            return parsed.get("opportunities", [])

        except (APIConnectionError, APITimeoutError) as e:
            print(
                f"[OpportunityMatcher] WARNING: OpenAI connection failed "
                f"(attempt {attempt}/{MAX_OPENAI_RETRIES}): {e}"
            )
            if attempt == MAX_OPENAI_RETRIES:
                return []
            time.sleep(OPENAI_RETRY_BACKOFF * attempt)

        except Exception as e:
            msg = str(e)
            if "Request too large" in msg or "TPM" in msg or "rate_limit_exceeded" in msg:
                raise OpenAIRequestTooLarge(msg)

            print(f"[OpportunityMatcher] WARNING: OpenAI failed: {e}")
            return []

    return []


# ---------------------------
# Main User Processing
# ---------------------------

def process_user_opportunities(
    db: DatabaseManager,
    client: OpenAI,
    model: str,
    user: User,
    events: List[Event],
    categories: dict,
    max_events_per_batch: int,
    min_confidence: float,
    max_output_tokens: int,
) -> int:

    print(f"\n[OpportunityMatcher] Processing user: {user.email}")
    existing = db.get_existing_opportunity_count(user.email)
    print(f"[OpportunityMatcher]   Existing opportunities: {existing}")

    all_opps: List[Opportunity] = []

    existing_opps: List[Opportunity] = db.get_existing_opportunities(user.email)

    cursor = 0
    total_events = len(events)
    batch_num = 0

    while cursor < total_events:
        batch_num += 1
        batch_size = min(max_events_per_batch, total_events - cursor)

        while batch_size >= MIN_EVENTS_PER_BATCH:
            batch_events = events[cursor : cursor + batch_size]
            print(
                f"[OpportunityMatcher]   Batch {batch_num} ({len(batch_events)} events)...",
                end=" "
            )

            try:
                raw_opps = call_openai_opportunity_finder(
                    client, model, user, batch_events, existing_opps, categories, max_output_tokens
                )

                time_found = _now_iso()

                for ro in raw_opps:
                    conf = float(ro.get("confidence", 0))
                    if conf < min_confidence:
                        continue

                    sources = []
                    for eid in ro.get("source_event_ids", []):
                        for ev in batch_events:
                            if ev.event_id == eid:
                                if ev.url:
                                    sources.append(
                                        f"{ev.source}: {ev.url}" if ev.source else ev.url
                                    )
                                elif ev.source:
                                    sources.append(ev.source)

                    opport = Opportunity(
                            opportunity_id=str(uuid.uuid4()),
                            for_email=user.email,
                            title=ro["title"],
                            summary=ro["summary"],
                            reason=ro["reason"],
                            who_to_contact=ro.get("who_to_contact"),
                            suggested_outreach_angle=ro["suggested_outreach_angle"],
                            categories=ro.get("categories", []),
                            time_found=time_found,
                            confidence=conf,
                            tags=ro.get("tags", []),
                            target_company=ro.get("target_company"),
                            sources=sources,
                            event_ids=ro.get("source_event_ids", []),
                        )
                    all_opps.append(opport)
                    existing_opps.append(opport)

                print(f"found {len(raw_opps)} opportunities")
                cursor += batch_size
                time.sleep(0.4)
                break

            except OpenAIRequestTooLarge:
                batch_size -= BATCH_SHRINK_STEP
                print(
                    f"\n[OpportunityMatcher] WARNING: "
                    f"Batch too large, retrying with {batch_size} events"
                )
                continue


    if all_opps:
        saved = db.save_opportunities(all_opps)
        print(f"[OpportunityMatcher]   Saved {saved} new opportunities")
        return saved

    print(f"[OpportunityMatcher]   No opportunities found")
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

    categories = db.get_categories()
    print(f"[OpportunityMatcher] Loaded {len(categories)} categories")

    users = db.fetch_users()
    if args.user_email:
        users = [u for u in users if u.email == args.user_email]

    total = 0
    for u in users:
        u.detailed_user_context = get_detailed_user_context(client, args.model, u)
        total += process_user_opportunities(
            db,
            client,
            args.model,
            u,
            events,
            categories,
            args.max_events_per_batch,
            args.min_confidence,
            args.max_output_tokens,
        )

    print(f"\n[OpportunityMatcher] COMPLETE — Total opportunities created: {total}")
    db.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
