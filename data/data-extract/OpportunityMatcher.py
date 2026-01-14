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

Output Table: opportunities
- opportunity_id (auto-generated UUID)
- for_email (user's email)
- title
- summary
- reason (why this is relevant to the user's business)
- who_to_contact (suggested contact person/company)
- suggested_outreach_angle
- categories (array)
- time_found (timestamp when opportunity was identified)
- confidence (0-1, relative to user's business)
- tags (array)
- target_company
- sources (array of source names/URLs)
- event_ids (array of source event IDs)

Requirements
------------
pip install openai psycopg2-binary python-dotenv

Env Variables:
  OPENAI_API_KEY
  DB_HOST
  DB_PORT
  DB_USER
  DB_PASSWORD
  DB_NAME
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

try:
    import psycopg2
    from psycopg2.extras import RealDictCursor
except Exception:
    psycopg2 = None

try:
    from openai import OpenAI
except Exception:
    OpenAI = None

try:
    from dotenv import load_dotenv
except Exception:
    load_dotenv = None


# ---------------------------
# Configuration
# ---------------------------

DEFAULT_MODEL = "gpt-4o"
DEFAULT_MAX_EVENTS_PER_BATCH = 50
DEFAULT_MAX_OUTPUT_TOKENS = 2000
DEFAULT_MIN_CONFIDENCE = 0.70


def _now_iso() -> str:
    return datetime.utcnow().isoformat() + "Z"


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
            "tags": self.tags,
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
        """Build user context string for AI prompt."""
        parts = []
        if self.name:
            parts.append(f"User: {self.name}")
        parts.append(f"Email: {self.email}")
        
        if self.business_description:
            parts.append(f"\nBusiness Description:\n{self.business_description}")
        
        if self.interested_categories:
            cats = ", ".join(self.interested_categories)
            parts.append(f"\nInterested Opportunity Categories: {cats}")
        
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
# Database Operations
# ---------------------------


class DatabaseManager:
    def __init__(self, host: str, port: int, user: str, password: str, database: str):
        if psycopg2 is None:
            raise RuntimeError("psycopg2 is not installed. Run: pip install psycopg2-binary")
        
        self.conn = psycopg2.connect(
            host=host,
            port=port,
            user=user,
            password=password,
            database=database
        )
        self.conn.autocommit = False

    def fetch_events(self, limit: Optional[int] = None, days_back: int = 30) -> List[Event]:
        """Fetch recent events from database.
        
        Includes: title, summary, description, tags, published_at, source, url.
        """
        query = """
            SELECT 
                event_id,
                title as title,
                summary_text as summary,
                body_text as description,
                published_at,
                source as source,
                url as url
            FROM final_events
            WHERE published_at >= NOW() - INTERVAL '%s days'
            ORDER BY published_at DESC
        """
        
        if limit:
            query += f" LIMIT {limit}"
        
        with self.conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(query, (days_back,))
            rows = cur.fetchall()
        
        events = []
        for row in rows:
            events.append(Event(
                event_id=row["event_id"],
                title=row.get("title"),
                summary=row.get("summary"),
                description=row.get("description"),
                tags=[],
                published_at=row.get("published_at").isoformat() if row.get("published_at") else None,
                source=row.get("source"),
                url=row.get("url"),
            ))
        
        return events

    def fetch_users(self) -> List[User]:
        """Fetch all active users with their business info and interests."""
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
        for row in rows:
            users.append(User(
                email=row["email"],
                name=row.get("name"),
                business_description=row.get("business_description"),
                interested_categories=row.get("interested_categories") or [],
            ))
        
        return users

    def save_opportunities(self, opportunities: List[Opportunity]) -> int:
        """Save opportunities to database."""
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
                %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s
            )
            ON CONFLICT (opportunity_id) DO NOTHING
        """
        
        with self.conn.cursor() as cur:
            for opp in opportunities:
                cur.execute(query, (
                    opp.opportunity_id,
                    opp.for_email,
                    opp.title,
                    opp.summary,
                    opp.reason,
                    opp.who_to_contact,
                    opp.suggested_outreach_angle,
                    opp.categories,
                    opp.time_found,
                    opp.confidence,
                    opp.tags,
                    opp.target_company,
                    opp.sources,
                    opp.event_ids,
                ))
        
        self.conn.commit()
        return len(opportunities)

    def get_existing_opportunity_count(self, user_email: str) -> int:
        """Count existing opportunities for a user."""
        query = "SELECT COUNT(*) as cnt FROM opportunities WHERE for_email = %s"
        with self.conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(query, (user_email,))
            result = cur.fetchone()
            return result["cnt"] if result else 0

    def close(self):
        if self.conn:
            self.conn.close()


# ---------------------------
# AI Opportunity Matching
# ---------------------------


def openai_opportunity_schema() -> Dict[str, Any]:
    """JSON schema for opportunity extraction."""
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
                            "confidence": {"type": "number", "minimum": 0.0, "maximum": 1.0},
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
                },
            },
            "required": ["opportunities"],
        },
        "strict": True,
    }


def call_openai_opportunity_finder(
    client: "OpenAI",
    model: str,
    user: User,
    events: List[Event],
    max_output_tokens: int,
    max_retries: int,
    sleep_s: float,
) -> List[Dict[str, Any]]:
    """Call OpenAI to find partnership opportunities for a specific user."""
    
    if OpenAI is None:
        raise RuntimeError("openai package is not installed. Run: pip install openai")
    
    user_context = user.get_context()
    
    # Build events context
    events_text = []
    for i, ev in enumerate(events, 1):
        ev_parts = [f"Event {i} [ID: {ev.event_id}]:"]
        if ev.title:
            ev_parts.append(f"Title: {ev.title}")
        if ev.summary:
            ev_parts.append(f"Summary: {ev.summary}")
        if ev.description:
            ev_parts.append(f"Description: {ev.description[:500]}")  # Truncate long descriptions
        if ev.tags:
            ev_parts.append(f"Tags: {', '.join(ev.tags)}")
        if ev.published_at:
            ev_parts.append(f"Published: {ev.published_at}")
        if ev.source:
            ev_parts.append(f"Source: {ev.source}")
        if ev.url:
            ev_parts.append(f"URL: {ev.url}")
        events_text.append("\n".join(ev_parts))
    
    events_context = "\n\n".join(events_text)
    
    system_prompt = """You are an expert Web3 business development analyst specializing in identifying actionable partnership opportunities for Web3/blockchain businesses.

CRITICAL: Your task is to determine whether events represent REAL, ACTIONABLE business opportunities. An opportunity MUST imply a concrete action such as:
- Partnership or collaboration
- Technical integration or interoperability
- Investment or acquisition target
- Strategic outreach for business development
- Ownership purchase or equity opportunities

DO NOT identify as opportunities:
- Pure market news or announcements without actionable business angles
- Price movements, trading signals, or token metrics
- General industry trends or macro commentary
- Technical analysis or research reports (unless they reveal specific partnership/integration possibilities)
- Events useful only to individual users/traders (not B2B opportunities)
- News that is too old to act on (prefer recent, timely opportunities)

Guidelines for valid opportunities:
- PREFER opportunities that connect 2 or more related events (shows a pattern or strategic trend)
- Single-event opportunities are acceptable ONLY if exceptionally relevant, high-value, and clearly actionable
- Each opportunity must represent a PROFITABLE, USEFUL business action for the user's company
- Must be timely - the user should be able to act on it NOW or in the near future
- Each opportunity must have a clear connection to the user's business description and/or interested categories
- Calculate confidence as a precise decimal (0-1) based on relevance - use granular values like 0.73, 0.82, not rounded to 0.5 intervals
- Provide practical outreach angles that the user can immediately act upon
- For who_to_contact: provide specific company/project/person names if identifiable from the events, or null if not clear
- Only return opportunities with confidence >= 0.5
- Target 3-10 high-quality opportunities (don't force it if there aren't any good matches - quality over quantity)
- Be specific in your reasoning - explain WHY this is a profitable business opportunity for THIS user
- Include relevant event_ids in source_event_ids array (use the Event ID from each event)

If events are purely informational without clear B2B partnership/integration/investment angles, return an empty opportunities array. We want BUSINESS OPPORTUNITIES, not news summaries."""

    user_prompt = f"""USER BUSINESS CONTEXT:
{user_context}

---

RECENT EVENTS TO ANALYZE:
{events_context}

---

TASK:
Identify ACTIONABLE BUSINESS OPPORTUNITIES from these events that are specifically relevant to this user's business.

Remember: We want BUSINESS OPPORTUNITIES (partnerships, integrations, investments, strategic outreach), NOT news summaries or market commentary.

For each opportunity, provide:
- title: Clear, action-oriented title (e.g., "Partnership Opportunity with [Company] for [Purpose]")
- summary: 2-3 sentences explaining the BUSINESS opportunity and why it's profitable/useful
- reason: Why this is a PROFITABLE, ACTIONABLE opportunity for THIS specific user/business (reference their business description or interests)
- who_to_contact: Specific company/project/person name if identifiable from events, otherwise null
- suggested_outreach_angle: Specific talking points or approach for reaching out to capitalize on this opportunity
- categories: Relevant opportunity categories (e.g., "partnership", "integration", "funding", "collaboration", "acquisition")
- confidence: Precise decimal score 0-1 (e.g., 0.73, 0.82, 0.91) based on how profitable/actionable this is for THIS user's business
- tags: Relevant tags extracted from the events
- target_company: The main company/project this opportunity involves
- source_event_ids: Array of event IDs this opportunity is based on (use Event ID from brackets) - PREFER 2+ events when possible

Only include opportunities with confidence >= 0.5. If no real business opportunities exist in these events, return an empty array."""

    last_err: Optional[Exception] = None
    for attempt in range(1, max_retries + 1):
        try:
            resp = client.chat.completions.create(
                model=model,
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
                response_format={"type": "json_schema", "json_schema": openai_opportunity_schema()},
                max_tokens=max_output_tokens,
                temperature=0.3,  # Lower temperature for more focused results
            )
            
            raw = resp.choices[0].message.content
            data = json.loads(raw)
            opportunities = data.get("opportunities", [])
            
            # Validate and clean opportunities
            valid_opps = []
            for opp in opportunities:
                try:
                    # Ensure required fields
                    if not opp.get("title") or not opp.get("summary"):
                        continue
                    
                    # Validate confidence
                    conf = float(opp.get("confidence", 0.0))
                    if conf < 0.5:  # Filter low confidence
                        continue
                    opp["confidence"] = max(0.0, min(1.0, conf))
                    
                    # Ensure arrays
                    opp["categories"] = opp.get("categories") or []
                    opp["tags"] = opp.get("tags") or []
                    opp["source_event_ids"] = opp.get("source_event_ids") or []
                    
                    valid_opps.append(opp)
                except Exception:
                    continue
            
            return valid_opps
            
        except Exception as e:
            last_err = e
            if attempt < max_retries:
                time.sleep(sleep_s * attempt)
                continue
            else:
                print(f"[OpportunityMatcher] WARNING: OpenAI call failed for {user.email}: {e}")
                return []
    
    return []


# ---------------------------
# Main Processing
# ---------------------------


def process_user_opportunities(
    db: DatabaseManager,
    client: "OpenAI",
    model: str,
    user: User,
    events: List[Event],
    max_events_per_batch: int,
    max_output_tokens: int,
    max_retries: int,
    sleep_s: float,
    min_confidence: float,
) -> int:
    """Process opportunities for a single user."""
    
    print(f"\n[OpportunityMatcher] Processing user: {user.email}")
    
    # Check existing opportunities
    existing_count = db.get_existing_opportunity_count(user.email)
    print(f"[OpportunityMatcher]   Existing opportunities: {existing_count}")
    
    # Process events in batches
    all_opportunities = []
    num_batches = (len(events) + max_events_per_batch - 1) // max_events_per_batch
    
    for batch_idx in range(num_batches):
        start_idx = batch_idx * max_events_per_batch
        end_idx = min(start_idx + max_events_per_batch, len(events))
        batch_events = events[start_idx:end_idx]
        
        print(f"[OpportunityMatcher]   Batch {batch_idx + 1}/{num_batches} ({len(batch_events)} events)...", end=" ")
        
        # Call OpenAI
        raw_opps = call_openai_opportunity_finder(
            client=client,
            model=model,
            user=user,
            events=batch_events,
            max_output_tokens=max_output_tokens,
            max_retries=max_retries,
            sleep_s=sleep_s,
        )
        
        # Convert to Opportunity objects
        time_found = _now_iso()
        for raw_opp in raw_opps:
            if raw_opp.get("confidence", 0) < min_confidence:
                continue
            
            # Extract sources with URLs from events
            source_event_ids = raw_opp.get("source_event_ids", [])
            sources = []
            for eid in source_event_ids:
                for ev in batch_events:
                    if ev.event_id == eid:
                        # Format: "Source Name: URL" or just "Source Name" if no URL
                        if ev.url:
                            source_str = f"{ev.source}: {ev.url}" if ev.source else ev.url
                        elif ev.source:
                            source_str = ev.source
                        else:
                            continue
                        sources.append(source_str)
                        break
            
            opp = Opportunity(
                opportunity_id=str(uuid.uuid4()),
                for_email=user.email,
                title=raw_opp["title"],
                summary=raw_opp["summary"],
                reason=raw_opp["reason"],
                who_to_contact=raw_opp.get("who_to_contact"),
                suggested_outreach_angle=raw_opp["suggested_outreach_angle"],
                categories=raw_opp.get("categories", []),
                time_found=time_found,
                confidence=raw_opp["confidence"],
                tags=raw_opp.get("tags", []),
                target_company=raw_opp.get("target_company"),
                sources=sources,
                event_ids=source_event_ids,
            )
            all_opportunities.append(opp)
        
        print(f"found {len(raw_opps)} opportunities")
        
        # Small delay between batches
        if batch_idx < num_batches - 1:
            time.sleep(sleep_s)
    
    # Save to database
    if all_opportunities:
        saved = db.save_opportunities(all_opportunities)
        print(f"[OpportunityMatcher]   Saved {saved} new opportunities")
        return saved
    else:
        print(f"[OpportunityMatcher]   No opportunities found")
        return 0


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Find personalized partnership opportunities for business users from events."
    )
    
    # Database
    parser.add_argument("--db-host", type=str, default=os.getenv("DB_HOST", "localhost"))
    parser.add_argument("--db-port", type=int, default=int(os.getenv("DB_PORT", "5432")))
    parser.add_argument("--db-user", type=str, default=os.getenv("DB_USER", "postgres"))
    parser.add_argument("--db-password", type=str, default=os.getenv("DB_PASSWORD", ""))
    parser.add_argument("--db-name", type=str, default=os.getenv("DB_NAME", "calyxonai"))
    
    # Processing
    parser.add_argument("--model", type=str, default=DEFAULT_MODEL, help="OpenAI model (default gpt-4o)")
    parser.add_argument("--max-events", type=int, help="Max events to fetch (default: all recent)")
    parser.add_argument("--days-back", type=int, default=30, help="Fetch events from last N days")
    parser.add_argument(
        "--max-events-per-batch",
        type=int,
        default=DEFAULT_MAX_EVENTS_PER_BATCH,
        help="Max events to send in one AI call",
    )
    parser.add_argument(
        "--max-output-tokens",
        type=int,
        default=DEFAULT_MAX_OUTPUT_TOKENS,
        help="Max tokens for AI response",
    )
    parser.add_argument(
        "--min-confidence",
        type=float,
        default=DEFAULT_MIN_CONFIDENCE,
        help="Minimum confidence to save opportunity",
    )
    parser.add_argument("--max-retries", type=int, default=3, help="Max retries for OpenAI calls")
    parser.add_argument("--sleep", type=float, default=0.5, help="Base sleep seconds between calls")
    parser.add_argument("--user-email", type=str, help="Process only this user (for testing)")
    
    args = parser.parse_args()
    
    # Load environment
    if load_dotenv:
        load_dotenv()
    
    # Validate OpenAI
    if not os.getenv("OPENAI_API_KEY"):
        print("[OpportunityMatcher] ERROR: OPENAI_API_KEY not set")
        return 1
    
    if OpenAI is None:
        print("[OpportunityMatcher] ERROR: openai package not installed. Run: pip install openai")
        return 1
    
    client = OpenAI()
    
    # Connect to database
    try:
        db = DatabaseManager(
            host=args.db_host,
            port=args.db_port,
            user=args.db_user,
            password=args.db_password,
            database=args.db_name,
        )
    except Exception as e:
        print(f"[OpportunityMatcher] ERROR: Database connection failed: {e}")
        return 1
    
    print("[OpportunityMatcher] Connected to database")
    
    # Fetch events
    print(f"[OpportunityMatcher] Fetching events (last {args.days_back} days)...")
    events = db.fetch_events(limit=args.max_events, days_back=args.days_back)
    print(f"[OpportunityMatcher] Loaded {len(events)} events")
    
    if not events:
        print("[OpportunityMatcher] No events found")
        db.close()
        return 0
    
    # Fetch users
    print("[OpportunityMatcher] Fetching users...")
    users = db.fetch_users()
    
    if args.user_email:
        users = [u for u in users if u.email == args.user_email]
        if not users:
            print(f"[OpportunityMatcher] ERROR: User {args.user_email} not found")
            db.close()
            return 1
    
    print(f"[OpportunityMatcher] Processing {len(users)} users")
    
    # Process each user
    total_opportunities = 0
    start_time = time.time()
    
    for idx, user in enumerate(users, 1):
        print(f"\n{'='*80}")
        print(f"[OpportunityMatcher] User {idx}/{len(users)}")
        
        try:
            count = process_user_opportunities(
                db=db,
                client=client,
                model=args.model,
                user=user,
                events=events,
                max_events_per_batch=args.max_events_per_batch,
                max_output_tokens=args.max_output_tokens,
                max_retries=args.max_retries,
                sleep_s=args.sleep,
                min_confidence=args.min_confidence,
            )
            total_opportunities += count
        except Exception as e:
            print(f"[OpportunityMatcher] ERROR processing {user.email}: {e}")
            continue
    
    elapsed = time.time() - start_time
    print(f"\n{'='*80}")
    print(f"[OpportunityMatcher] COMPLETE")
    print(f"[OpportunityMatcher] Users processed: {len(users)}")
    print(f"[OpportunityMatcher] Total opportunities created: {total_opportunities}")
    print(f"[OpportunityMatcher] Time elapsed: {elapsed:.1f}s")
    
    db.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
