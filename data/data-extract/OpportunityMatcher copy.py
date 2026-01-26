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
import math
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Dict, List, Optional
from queue import Queue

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


class TokenTracker:
    """
    Track OpenAI token usage and estimated costs
    with per-model and total summaries.
    """

    def __init__(self):
        # Per-model tracking
        self.model_usage = {}
        # Global totals
        self.total_input_tokens = 0
        self.total_output_tokens = 0
        self.total_estimated_cost = 0.0

    def get_pricing(self, model: str):
        """
        Return (input_cost_per_1m, output_cost_per_1m)
        Prices are in USD per 1K tokens.
        """
        pricing = {
            "gpt-4o": (2.5, 10.0),
            "gpt-4o-mini": (0.15, 0.6),
            "o3": (2.0, 8.0),
            "gpt-5.1": (1.25, 10),
            "o3-mini": (1.1, 4.4),
            "gpt-5-mini": (0.25, 2),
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
        """
        Add usage from an OpenAI response.
        Expects usage.prompt_tokens and usage.completion_tokens.
        """
        if not usage:
            return

        pricing = self.get_pricing(model)
        if not pricing:
            raise ValueError(f"No pricing found for model: {model}")

        self._ensure_model(model)

        input_tokens = getattr(usage, "prompt_tokens", 0)
        output_tokens = getattr(usage, "completion_tokens", 0)

        input_cost_per_1m, output_cost_per_1m = pricing

        cost = (
            (input_tokens / 1000000) * input_cost_per_1m
            + (output_tokens / 1000000) * output_cost_per_1m
        )

        # Per-model
        self.model_usage[model]["input_tokens"] += input_tokens
        self.model_usage[model]["output_tokens"] += output_tokens
        self.model_usage[model]["estimated_cost"] += cost

        # Totals
        self.total_input_tokens += input_tokens
        self.total_output_tokens += output_tokens
        self.total_estimated_cost += cost

    def print_summary(self):
        """Print model-wise summary followed by total summary."""
        print("\n" + "=" * 72)
        print("[TokenTracker] MODEL-WISE USAGE SUMMARY")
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
        print("[TokenTracker] TOTAL USAGE SUMMARY")
        print("=" * 72)

        total_tokens = self.total_input_tokens + self.total_output_tokens
        print(f"  Total input tokens:   {self.total_input_tokens:,}")
        print(f"  Total output tokens:  {self.total_output_tokens:,}")
        print(f"  Grand total tokens:   {total_tokens:,}")
        print(f"  Total estimated cost: ${self.total_estimated_cost:.4f}")
        print("=" * 72)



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


def deduplicate_opportunities(opportunities: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Remove duplicate opportunities based on title and target company similarity."""
    if not opportunities:
        return []
    
    unique = []
    seen_keys = set()
    
    for opp in opportunities:
        # Create a normalized key from title and target company
        title = opp.get('title', '').lower().strip()
        target = opp.get('target_company', '').lower().strip() if opp.get('target_company') else ''
        key = f"{title}|{target}"
        
        if key not in seen_keys:
            seen_keys.add(key)
            unique.append(opp)
    
    return unique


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

        # Store connection parameters for reconnection
        self.host = host
        self.port = port
        self.user = user
        self.password = password
        self.database = database
        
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

        # Retry logic for connection failures
        max_retries = 3
        for attempt in range(1, max_retries + 1):
            try:
                # Check connection health
                self.check_connection()
                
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
                
            except (psycopg2.OperationalError, psycopg2.InterfaceError) as e:
                print(f"[OpportunityMatcher] WARNING: Database error on attempt {attempt}/{max_retries}: {e}")
                try:
                    self.conn.rollback()
                except:
                    pass
                
                if attempt < max_retries:
                    time.sleep(2 * attempt)  # Backoff: 2s, 4s, 6s
                    continue
                else:
                    print(f"[OpportunityMatcher] ERROR: Failed to save opportunities after {max_retries} attempts")
                    raise
        
        return 0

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
    
    def check_connection(self):
        """Check if database connection is alive, reconnect if needed."""
        try:
            with self.conn.cursor() as cur:
                cur.execute("SELECT 1")
        except (psycopg2.OperationalError, psycopg2.InterfaceError) as e:
            print(f"[OpportunityMatcher] WARNING: Database connection lost, reconnecting...")
            try:
                self.conn.close()
            except:
                pass
            # Reconnect using stored parameters
            self.conn = psycopg2.connect(
                host=self.host,
                port=self.port,
                user=self.user,
                password=self.password,
                database=self.database
            )
            self.conn.autocommit = False
            print(f"[OpportunityMatcher] Database reconnected successfully")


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


def openai_feedback_schema() -> Dict[str, Any]:
    """Schema for critic AI feedback response."""
    return {
        "name": "opportunity_feedback",
        "schema": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "overall_rating": {
                    "type": "number",
                    "description": "Overall rating of the opportunity set from 0-10"
                },
                "overall_feedback": {
                    "type": "string",
                    "description": "General feedback on the quality of opportunities"
                },
                "opportunity_feedback": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "additionalProperties": False,
                        "properties": {
                            "index": {"type": "number"},
                            "status": {
                                "type": "string",
                                "enum": ["keep", "reframe", "discard"]
                            },
                            "feedback": {"type": "string"},
                            "corrected_confidence": {"type": ["number", "null"]},
                            "reframed_opportunity": {
                                "type": ["object", "null"],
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
                                ]
                            }
                        },
                        "required": ["index", "status", "feedback", "corrected_confidence", "reframed_opportunity"]
                    }
                }
            },
            "required": ["overall_rating", "overall_feedback", "opportunity_feedback"],
        },
        "strict": True,
    }


# ---------------------------
# OpenAI Call
# ---------------------------

def get_detailed_user_context(
    client: OpenAI,
    model: str,
    user: User,
    tracker: TokenTracker = None
) -> str:
    start_time = time.time()
    resp = client.chat.completions.create(
        model=model,
        messages=[
            {
                "role": "system",
                "content": (
                    "You are a senior B2B strategist for our business.\n"
                    "Our business tries to find actionable/profitable opportunities for our customer in the Web3 Sector, according to the latest events/news"
                    "Extract the user's TRUE business model which we can use as user context for better opportunity finding, according to the business details we give:\n"
                    "- What they sell\n"
                    "- Who they sell to\n"
                    "- How they make money\n"
                    "- What opportunities FIT\n"
                    "- What opportunities DO NOT FIT"
                    "NOTE: You will be given business details of multiple businesses seperated by ';;;'. You also have to return each of their summaries seperated by ';;;'"
                ),
            },
            {"role": "user", "content": user.get_context()},
        ],
        temperature=0.2,
        max_tokens=500,
    )
    if tracker:
        tracker.add_usage(resp.usage, model)
    return resp.choices[0].message.content.strip().split(";;;")


def call_critic_ai(
    client: OpenAI,
    model: str,
    user: User,
    opportunities: List[Dict[str, Any]],
    categories: dict,
    tracker: TokenTracker = None,
) -> Dict[str, Any]:
    only_include_keys = ["title", "summary", "reason", "who_to_contact", "suggested_outreach_angle", "categories", "confidence", "tags", "target_company"]
    short_opps = [ {key: opp[key] for key in only_include_keys if key in opp} for opp in opportunities]

    """Critic AI evaluates opportunities from the business owner's perspective."""
    
    system_prompt = """You are the BUSINESS OWNER receiving these partnership opportunity recommendations.

Your role: Evaluate these opportunities with BRUTAL HONESTY from a business operator's perspective.

For EACH opportunity, determine:
1. KEEP - Strong, actionable, realistic opportunity that excites you
2. REFRAME - Has potential but poorly framed, wrong angle, or weak execution clarity → provide corrected version
3. DISCARD - Not actionable, wrong fit, unrealistic, or too vague

CONFIDENCE CORRECTION:
- If confidence seems inflated (opportunity is weaker than scored), provide corrected_confidence
- Be realistic: most opportunities should be 0.65-0.82
- Only truly exceptional fits deserve >0.85

REFRAMING GUIDELINES:
When reframing, fix:
- Unclear value proposition
- Wrong business angle
- Missing execution details
- Weak "who to contact"
- Categories not ordered by relevance (primary first) BUT DONT CHANGE THE CATEGORY ID'S EACH OPPORTUNITY IS MAPPED TO
- Confidence mismatch
- Integration surface and details (for Integration Opportunities)
- Target Product and Flow, if needed

OVERALL RATING (0-10):
- 9-10: Excellent set, highly actionable, great fit
- 7-8: Good opportunities with minor issues
- 5-6: Mixed quality, some weak opportunities
- 3-4: Mostly weak or poorly framed
- 0-2: Not useful

- GENERAL BUSINESS STRATEGIES  (like Vague Partnerships - General Partnerships/Collaborations with General Platforms/Influencers, Integrate with X Chain, Generic Growth Advice, Repackaged Obvious Truths, Generic Tasks, Trend Chasing, Over-Broad Monetization Ideas or Investor Outreach - All these are generic business activity/plans, and are already known by founders), unless extremely customized, targeted, and actionable, with clear execution plan and mentioned counter-party, must be penalized.
- Absent Target-Company and not mentioned Counter-Party, must be penalized, unless extremely customized, and actionable, and with clear execution plan
- Opportunities, which is on different sector than the current user/business must be penalized, unless they are really good ones and actionable
- Vague Opportunities, without a clear summary and reason, must be reframed (if good), or discarded and lead to penalization.
- Duplicate or well overlapping opportunities must be penalized. The best one should be kept and rest dropped
- Opportunities, which are more like feature addition or brainstorm, or future plannings should be penalized. We need to only deliver actual ACTIONABLE BUSINESS OPPORTUNITIES
- If the counterparty is a DAO-governed protocol, the opportunity must involve: Governance proposal, Technical PR, Liquidity incentive program —not “reach out to BD”
- Opportunity must be actionable - target company reachable. It must not be a dream-like: not a big company which will not care about small companies
- Opportunity must be operational, not like - “Partnership with DeFi Protocols like Aave or Uniswap”, which cannot be done, due to Aave and Uniswap not doing BD integrations like this
- Risk must be taken into account for confidence 

Be a TOUGH critic - business owners don't want noise, they want signal."""

    user_prompt = f"""BUSINESS CONTEXT:
{user.detailed_user_context}

PROPOSED OPPORTUNITIES:
{json.dumps(short_opps, separators=(",", ":"))}

---

EVALUATE each opportunity:
- Would YOU (as the business owner) act on this?
- Is it realistic and actionable?
- Is the confidence score accurate?
- Does it genuinely fit your business model?

For weak/wrong opportunities: either REFRAME them properly or DISCARD.
Provide an overall rating (0-10) and feedback."""

    start_time = time.time()
    try:
        resp = client.chat.completions.create(
            model=model,
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            response_format={
                "type": "json_schema",
                "json_schema": openai_feedback_schema(),
            },
            max_completion_tokens=2500,
        )
        
        elapsed = time.time() - start_time
        raw = resp.choices[0].message.content
        
        if not raw or not raw.strip():
            print(f"[OpportunityMatcher] WARNING: Empty response from Critic AI ({elapsed:.2f}s)")
            return {
                "overall_rating": 5,
                "overall_feedback": "Critic returned empty response",
                "opportunity_feedback": []
            }
        
        if tracker:
            tracker.add_usage(resp.usage, model)
        
        try:
            feedback = json.loads(raw)
        except json.JSONDecodeError as je:
            print(f"[OpportunityMatcher] WARNING: Critic JSON parse error ({elapsed:.2f}s): {je}")
            print(f"[OpportunityMatcher] Response preview: {raw[:200]}...")
            return {
                "overall_rating": 5,
                "overall_feedback": "Critic response was invalid JSON",
                "opportunity_feedback": []
            }
        
        print(f"[OpportunityMatcher]       Critic completed ({elapsed:.2f}s)")
        return feedback
        
    except Exception as e:
        elapsed = time.time() - start_time
        print(f"[OpportunityMatcher] WARNING: Critic AI failed ({elapsed:.2f}s): {e}")
        # Return default feedback if critic fails
        return {
            "overall_rating": 5,
            "overall_feedback": "Critic evaluation failed",
            "opportunity_feedback": []
        }

def refine_opportunities_with_feedback(
    client: OpenAI,
    model: str,
    user: User,
    events: List[Event],
    original_opportunities: List[Dict[str, Any]],
    feedback: Dict[str, Any],
    categories: dict,
    max_output_tokens: int,
    tracker: TokenTracker = None,
) -> List[Dict[str, Any]]:
    """Regenerate opportunities based on critic feedback, keeping good ones and fixing bad ones."""
    
    events_payload = [ev.to_dict() for ev in events]
    only_include_keys = ["title", "summary", "reason", "who_to_contact", "suggested_outreach_angle", "categories", "confidence", "tags", "target_company"]
    short_opps = [ {key: opp[key] for key in only_include_keys if key in opp} for opp in original_opportunities]
    
    system_prompt = """B2B analyst identifying ACTIONABLE opportunities user can execute in 3-12 months.

You are REFINING a previous set of opportunities based on critical feedback.

DISCARD: News without action, price/trading signals, wrong business fit, missing capabilities, - GENERAL BUSINESS STRATEGIES  (like Vague Partnerships - General Partnerships/Collaborations with General Platforms/Influencers, Integrate with X Chain, Generic Growth Advice, Repackaged Obvious Truths, Generic Tasks, Trend Chasing, Over-Broad Monetization Ideas or Investor Outreach - All these are generic business activity/plans, and are already known by founders), unless extremely customized, targeted, and actionable, and with clear execution plan and mentioned counter-party, Absent Target Company (unless necessary)


MUST HAVE: Partnership/collaboration OR Integration OR Investment/acquisition OR BD outreach OR Monetizable service.

ACTIONABILITY GATE (MANDATORY):
An opportunity MUST clearly imply at least one of:
- Partnership or collaboration
- Technical or commercial integration
- Strategic outreach for business development
- Investment, acquisition, or purchasing decision
- Monetizable service, tooling, or data opportunity

If you cannot answer "What would the user DO next week?" → discard it.

QUALITY OVER QUANTITY:
- It is perfectly acceptable to return FEWER opportunities than before
- MAXIMUM 2 opportunities total
- Only return opportunities that would genuinely excite a strong business operator
- Every opportunity must be ELITE quality

CONFIDENCE SCORING (STRICT & BELIEVABLE):
Confidence is NOT optimism.
Score confidence based on:
1) Business model fit (opportunities must match the business sector)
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

WHAT'S MISSING (MANDATORY ENRICHMENT):
Every opportunity summary MUST include:
- What is currently missing or required to execute this (partnerships, technical gaps, data access, approvals, timing dependencies)

SOURCE QUALITY:
- Strongly prefer opportunities supported by multiple related events and sources

FINAL RULES:
- Do NOT duplicate opportunities
- Do NOT repeat or rephrase existing opportunities
- If an idea overlaps, discard it
- Only return genuinely new or improved opportunities"""

    user_prompt = f"""USER BUSINESS:
{user.detailed_user_context}

EVENTS:
{json.dumps(events_payload, default=_json_safe, separators=(",", ":"))}

CRITIC FEEDBACK:
Overall Rating: {feedback.get('overall_rating', 0)}/10
Feedback: {feedback.get('overall_feedback', '')}

ORIGINAL OPPORTUNITIES WITH DETAILED FEEDBACK:
{json.dumps(list(zip(short_opps, feedback.get('opportunity_feedback', []))), separators=(",", ":"))}

AVAILABLE CATEGORIES:
{json.dumps(categories, separators=(",", ":"))}

---

TASK:
Generate IMPROVED opportunity set based on feedback.

INSTRUCTIONS:
1) For opportunities marked "keep": include them as-is (they're already good)
2) For opportunities marked "reframe": use the reframed version from feedback
3) For opportunities marked "discard": REPLACE with NEW, BETTER opportunities (or omit if no better option exists)

PROCESS YOU MUST FOLLOW:
1) Check business model compatibility — discard mismatches
2) Check actionability — discard anything without a clear next step
3) Ensure high signal, low noise
4) Enrich with "what's missing" execution details
5) Assign conservative, believable confidence scores

For each opportunity, provide:

- title: Clear, action-oriented (e.g., "Partnership Opportunity with X for Y")

- summary: 2–4 sentences explaining:
  • The opportunity itself
  • Why it is valuable for THIS user
  • What is currently missing or required to execute it

- reason: Why this is a profitable, realistic opportunity for THIS specific business model

- who_to_contact: At minimum a ROLE or TEAM (e.g., "Head of Partnerships at X", "BD team")

- suggested_outreach_angle: Concrete talking points or approach the user could actually send

- categories: Ordered by relevance — PRIMARY category first. Must use IDs from available categories list.

- confidence: Conservative decimal score (0–1) based on business fit, execution feasibility, timing, evidence

- tags: Relevant, specific tags

- target_company: The main organization this opportunity involves

- source_event_ids: Event IDs this opportunity is based on (prefer 2+ related events)

IMPORTANT:
- MAXIMUM 2 opportunities total
- Only include opportunities with confidence ≥ 0.65
- If nothing truly actionable exists, return fewer opportunities
- QUALITY over quantity — we want ELITE opportunities only
"""

    start_time = time.time()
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
            temperature=0.2,
            max_tokens=max_output_tokens,
        )
        
        elapsed = time.time() - start_time
        raw = resp.choices[0].message.content
        
        if not raw or not raw.strip():
            print(f"[OpportunityMatcher] WARNING: Empty response from Refinement ({elapsed:.2f}s)")
            return original_opportunities
        
        if tracker:
            tracker.add_usage(resp.usage, model)
        
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError as je:
            print(f"[OpportunityMatcher] WARNING: Refinement JSON parse error ({elapsed:.2f}s): {je}")
            print(f"[OpportunityMatcher] Response preview: {raw[:200]}...")
            return original_opportunities
        
        print(f"[OpportunityMatcher]       Refinement completed ({elapsed:.2f}s)")
        return parsed.get("opportunities", [])
        
    except Exception as e:
        elapsed = time.time() - start_time
        print(f"[OpportunityMatcher] WARNING: Refinement failed ({elapsed:.2f}s): {e}")
        return original_opportunities  # Return originals if refinement fails


def call_openai_opportunity_finder(
    client: OpenAI,
    model: str,
    user: User,
    events: List[Event],
    existingOpps: List[Opportunity],
    categories: dict,
    max_output_tokens: int,
    tracker: TokenTracker = None,
) -> List[Dict[str, Any]]:

    events_payload = [ev.to_dict() for ev in events]

    only_include_keys = ["title", "summary", "target_company"]
    existing_opps_payload = [opp.to_dict() for opp in existingOpps]
    short_opps = [ {key: opp[key] for key in only_include_keys if key in opp} for opp in existing_opps_payload]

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
- GENERAL BUSINESS STRATEGIES  (like Vague Partnerships - General Partnerships/Collaborations with General Platforms/Influencers, Integrate with X Chain, Generic Growth Advice, Repackaged Obvious Truths, Generic Tasks, Trend Chasing, Over-Broad Monetization Ideas or Investor Outreach - All these are generic business activity/plans, and are already known by founders), unless extremely customized, targeted, and actionable, and with clear execution plan and mentioned counter-party. Each Opportunities must have a target company, unless necessary

ACTIONABILITY GATE (MANDATORY):
An opportunity MUST clearly imply at least one of:
- Partnership or collaboration
- Technical or commercial integration
- Strategic outreach for business development
- Investment, acquisition, or purchasing decision
- Monetizable service, tooling, or data opportunity

If you cannot answer “What would the user DO next week?” → discard it.

QUALITY OVER QUANTITY:
- MAXIMUM 2 opportunities (be HIGHLY selective)
- It is perfectly acceptable to return ZERO opportunities
- Only return opportunities that would genuinely excite a strong business operator
- Every opportunity must be ELITE quality — if in doubt, discard it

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
{json.dumps(events_payload, default=_json_safe, separators=(",", ":"))}

EXISTING OPPORTUNITIES:
{json.dumps(short_opps, default=_json_safe, separators=(",", ":"))}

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
  Categories must be given from this list: {json.dumps(categories, default=_json_safe, separators=(",", ":"))}, which is in form of (category_id: category_name). You MUST ONLY RETURN THE CATEGORY ID'S WHICH EXIST IN THIS LIST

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
- MAXIMUM 2 opportunities (be HIGHLY selective)
- Only include opportunities with confidence ≥ 0.65
- If nothing truly actionable exists, return fewer or zero opportunities
- We want ELITE EXECUTABLE BUSINESS OPPORTUNITIES, not insights or commentary

"""

    for attempt in range(1, MAX_OPENAI_RETRIES + 1):
        start_time = time.time()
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
                max_completion_tokens=max_output_tokens,
            )

            elapsed = time.time() - start_time
            raw = resp.choices[0].message.content
            
            # Validate response content
            if not raw or not raw.strip():
                print(f"\n[OpportunityMatcher] WARNING: Empty response from OpenAI (attempt {attempt}/{MAX_OPENAI_RETRIES})")
                if attempt < MAX_OPENAI_RETRIES:
                    time.sleep(OPENAI_RETRY_BACKOFF * attempt)
                    continue
                return []
            
            if tracker:
                tracker.add_usage(resp.usage, model)
            
            try:
                parsed = json.loads(raw)
            except json.JSONDecodeError as je:
                print(f"\n[OpportunityMatcher] WARNING: JSON parse error (attempt {attempt}/{MAX_OPENAI_RETRIES}): {je}")
                print(f"[OpportunityMatcher] Response preview: {raw[:200]}...")
                if attempt < MAX_OPENAI_RETRIES:
                    time.sleep(OPENAI_RETRY_BACKOFF * attempt)
                    continue
                return []
            
            print(f"({elapsed:.2f}s)", end=" ")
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
            
            # Handle rate limit with specific wait time
            if "rate_limit" in msg.lower() or "Rate limit" in msg:
                # Extract wait time from error message
                import re
                wait_match = re.search(r'try again in ([\d.]+)s', msg)
                if wait_match:
                    wait_time = float(wait_match.group(1)) + 1.0  # Add 1s buffer
                    print(f"[OpportunityMatcher] Rate limit hit, waiting {wait_time:.1f}s...")
                    time.sleep(wait_time)
                    if attempt < MAX_OPENAI_RETRIES:
                        continue
                else:
                    print(f"[OpportunityMatcher] Rate limit hit, waiting {OPENAI_RETRY_BACKOFF}s...")
                    time.sleep(OPENAI_RETRY_BACKOFF)
                    if attempt < MAX_OPENAI_RETRIES:
                        continue
            
            if "Request too large" in msg or "TPM" in msg:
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
    tracker: TokenTracker = None,
) -> int:

    user_start_time = time.time()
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
                # Initial generation
                raw_opps = call_openai_opportunity_finder(
                    client, "gpt-5.1", user, batch_events, existing_opps, categories, max_output_tokens, tracker
                )
                
                # Deduplicate immediately
                # raw_opps = deduplicate_opportunities(raw_opps)
                
                # Feedback-based refinement loop
                MAX_CYCLES = 1
                TARGET_RATING = 9.0
                MIN_OPPORTUNITIES = 0
                
                best_opps = raw_opps
                best_rating = 0
                
                for cycle in range(1, MAX_CYCLES + 1):
                    # Skip feedback loop if no opportunities at all
                    if not raw_opps:
                        print(f"\n[OpportunityMatcher]     Cycle {cycle}: No opportunities generated, ending loop")
                        break

                    # Stop if this is the last cycle
                    if cycle > MAX_CYCLES:
                        print(f"[OpportunityMatcher]     Max cycles reached, using best version (rating: {best_rating})")
                        break
                    
                    # Get critic feedback (always evaluate, even if <3 opportunities)
                    print(f"\n[OpportunityMatcher]     Cycle {cycle}: Getting critic feedback...")
                    feedback = call_critic_ai(client, "gpt-5-mini", user, raw_opps, categories, tracker)
                    rating = feedback.get('overall_rating', 0)
                    
                    print(f"[OpportunityMatcher]     Rating: {rating}/10 - {feedback.get('overall_feedback', '')}")
                    
                    # Track best version
                    if rating > best_rating:
                        best_rating = rating
                        best_opps = raw_opps
                    
                    # Check if we've reached target (need both good rating AND enough opportunities)
                    if rating >= TARGET_RATING and len(raw_opps) >= MIN_OPPORTUNITIES:
                        print(f"[OpportunityMatcher]     ✓ Target rating achieved!")
                        break
                                       
                    # Refine based on feedback (continue even if <3 opportunities, AI might generate more)
                    print(f"[OpportunityMatcher]     Refining opportunities based on feedback...")
                    raw_opps = refine_opportunities_with_feedback(
                        client, "gpt-4o-mini", user, batch_events, raw_opps, feedback, categories, max_output_tokens, tracker
                    )
                    
                    # Deduplicate after refinement
                    # raw_opps = deduplicate_opportunities(raw_opps)
                
                # Use best version
                raw_opps = best_opps
                print(f"\n[OpportunityMatcher]     Final: {len(raw_opps)} opportunities (best rating: {best_rating}/10)")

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


    user_elapsed = time.time() - user_start_time
    if all_opps:
        saved = db.save_opportunities(all_opps)
        print(f"[OpportunityMatcher]   Saved {saved} new opportunities")
        print(f"[OpportunityMatcher]   User processing completed in {user_elapsed:.2f}s")
        return saved

    print(f"[OpportunityMatcher]   No opportunities found")
    print(f"[OpportunityMatcher]   User processing completed in {user_elapsed:.2f}s")
    return 0


# ---------------------------
# Entry Point
# ---------------------------

def main() -> int:
    script_start_time = time.time()
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", default=DEFAULT_MODEL)
    parser.add_argument("--days-back", type=int, default=30)
    parser.add_argument("--max-events-per-batch", type=int, default=DEFAULT_MAX_EVENTS_PER_BATCH)
    parser.add_argument("--max-output-tokens", type=int, default=DEFAULT_MAX_OUTPUT_TOKENS)
    parser.add_argument("--min-confidence", type=float, default=DEFAULT_MIN_CONFIDENCE)
    parser.add_argument("--user-email")

    args = parser.parse_args()
    print(f"[OpportunityMatcher] Script started at {datetime.utcnow().strftime('%Y-%m-%d %H:%M:%S')} UTC")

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

    # Create token tracker
    tracker = TokenTracker()

    events = db.fetch_events(days_back=args.days_back)
    print(f"[OpportunityMatcher] Loaded {len(events)} events")

    categories = db.get_categories()
    print(f"[OpportunityMatcher] Loaded {len(categories)} categories")

    users = db.fetch_users()
    users = [users[1]] # , users[2], users[3], users[0]]
    if args.user_email:
        users = [u for u in users if u.email == args.user_email]

    print(f"[OpportunityMatcher]   Business context generation started")
    userBatchLength = 10
    batches = math.ceil(len(users)/userBatchLength)
    for ind, usersBatch in enumerate([users[i*userBatchLength:(i+1)*batches] for i in range(batches)]):
        detailed_users_context = get_detailed_user_context(client, "gpt-4o-mini", ";;;".join(usersBatch), tracker)
        for detailed_user_context in detailed_users_context:
            u.detailed_user_context = detailed_user_context
        elapsed = time.time() - script_start_time        
        print(f"[OpportunityMatcher]   ----   Business context generation BATCH {ind}/{batches} done; ({elapsed:.2f}s)")
    elapsed = time.time() - script_start_time
    print(f"[OpportunityMatcher]   Business contexts generated ({elapsed:.2f}s)")

    total = 0
    for u in users:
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
            tracker,
        )

    script_elapsed = time.time() - script_start_time
    print(f"\n[OpportunityMatcher] COMPLETE — Total opportunities created: {total}")
    print(f"[OpportunityMatcher] Total execution time: {script_elapsed:.2f}s ({script_elapsed/60:.2f} minutes)")
    
    # Print cost summary
    tracker.print_summary()
    
    db.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
