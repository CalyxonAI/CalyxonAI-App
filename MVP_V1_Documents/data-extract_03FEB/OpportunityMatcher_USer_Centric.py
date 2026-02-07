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
import threading
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Callable
from queue import Queue, Empty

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
    Thread-safe implementation.
    """

    def __init__(self):
        # Per-model tracking
        self.model_usage = {}
        # Global totals
        self.total_input_tokens = 0
        self.total_output_tokens = 0
        self.total_estimated_cost = 0.0
        self.lock = threading.Lock()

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

        # Thread-safe updates
        with self.lock:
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


class APIQueueManager:
    """
    Manages queued API calls with a single consumer thread.
    Producer threads queue API calls with unique IDs.
    Consumer thread executes calls and stores results.
    """
    
    def __init__(self):
        self.api_queue = Queue()
        self.results = {}  # {call_id: result}
        self.results_lock = threading.Lock()
        self.consumer_thread = None
        self.stop_flag = threading.Event()
        
    def start_consumer(self):
        """Start the consumer thread that processes API calls"""
        self.consumer_thread = threading.Thread(target=self._consume_api_calls, daemon=True)
        self.consumer_thread.start()
        print("[APIQueueManager] Consumer thread started")
        
    def stop_consumer(self):
        """Signal consumer thread to stop"""
        self.stop_flag.set()
        # Add poison pill to unblock queue.get()
        self.api_queue.put(None)
        if self.consumer_thread:
            self.consumer_thread.join(timeout=5)
        print("[APIQueueManager] Consumer thread stopped")
        
    def queue_api_call(self, function: Callable, args: tuple, kwargs: dict) -> str:
        """
        Queue an API call for execution.
        Returns a unique ID to retrieve the result later.
        """
        call_id = str(uuid.uuid4())
        self.api_queue.put({
            "id": call_id,
            "function": function,
            "args": args,
            "kwargs": kwargs
        })
        return call_id
        
    def get_result(self, call_id: str, timeout: float = 300) -> Any:
        """
        Wait for and retrieve the result of an API call.
        Blocks until result is available or timeout.
        """
        start_time = time.time()
        while time.time() - start_time < timeout:
            with self.results_lock:
                if call_id in self.results:
                    result = self.results.pop(call_id)
                    if isinstance(result, Exception):
                        raise result
                    return result
            time.sleep(0.1)  # Poll every 100ms
        raise TimeoutError(f"API call {call_id} timed out after {timeout}s")
        
    def _consume_api_calls(self):
        """Consumer thread: execute queued API calls"""
        print("[APIQueueManager] Consumer thread running")
        while not self.stop_flag.is_set():
            try:
                item = self.api_queue.get(timeout=1)
                
                # Check for poison pill
                if item is None:
                    break
                    
                call_id = item["id"]
                function = item["function"]
                args = item["args"]
                kwargs = item["kwargs"]
                
                try:
                    # Execute the API call
                    result = function(*args, **kwargs)
                    
                    # Store result
                    with self.results_lock:
                        self.results[call_id] = result
                        
                except Exception as e:
                    # Store exception as result
                    print(f"[APIQueueManager] ERROR in call {call_id[:8]}")
                    with self.results_lock:
                        self.results[call_id] = e
                        
                finally:
                    self.api_queue.task_done()
                    
            except Empty:
                continue
                
        print("[APIQueueManager] Consumer thread exiting")


# ---------------------------
# Configuration
# ---------------------------

DEFAULT_MODEL = "gpt-4o-2024-11-20"  # 50% cheaper than base gpt-4o
DEFAULT_CRITIC_MODEL = "gpt-4o-mini"  # 99% cheaper for critic evaluations
DEFAULT_MAX_EVENTS_PER_BATCH = 25
DEFAULT_MAX_OUTPUT_TOKENS = 2000
DEFAULT_MIN_CONFIDENCE = 0.70

MAX_OPENAI_RETRIES = 3
OPENAI_RETRY_BACKOFF = 3.0

# Adaptive batching
BATCH_SHRINK_STEP = 5
MIN_EVENTS_PER_BATCH = 5



def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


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
    detailed_user_context: str = ""  # Full context for finder
    compressed_context: str = ""      # Compressed for critic/refiner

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
    users: List[User],  # Now accepts a list of users
    tracker: TokenTracker = None
) -> List[str]:
    """Generate detailed business context for multiple users in a single API call."""
    start_time = time.time()
    
    # Build combined context for all users
    combined_context = ";;;".join([user.get_context() for user in users])
    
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
            {"role": "user", "content": combined_context},
        ],
        temperature=0.2,
        max_tokens=500 * len(users),  # Scale tokens with number of users
    )
    if tracker:
        tracker.add_usage(resp.usage, model)
    
    elapsed = time.time() - start_time
    print(f" ({elapsed:.2f}s)")
    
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


def call_critic_ai_pair(
    client: OpenAI,
    model: str,
    users: List[User],  # 2 users
    opportunities_dict: Dict[str, List[Dict[str, Any]]],  # email -> opportunities
    categories: dict,
    tracker: TokenTracker = None,
) -> Dict[str, Dict[str, Any]]:  # Returns {email: feedback}
    """
    Evaluate opportunities for 2 users together in a single API call.
    Returns feedback for each user separately.
    """
    
    only_include_keys = ["title", "summary", "reason", "who_to_contact", "suggested_outreach_angle", "categories", "confidence", "tags", "target_company"]
    
    # Build combined prompt
    user_contexts = []
    for idx, user in enumerate(users, start=1):
        user_opps = opportunities_dict.get(user.email, [])
        short_opps = [{key: opp[key] for key in only_include_keys if key in opp} for opp in user_opps]
        # Use compressed context to save tokens
        context_to_use = user.compressed_context if user.compressed_context else user.detailed_user_context
        
        user_contexts.append(f"""
USER {idx} ({user.email}):
BUSINESS CONTEXT:
{context_to_use}

PROPOSED OPPORTUNITIES FOR USER {idx}:
{json.dumps(short_opps, separators=(",", ":"))}
""")
    
    combined_context = "\n---USER SEPARATOR---\n".join(user_contexts)
    
    system_prompt = """You are evaluating partnership opportunities for MULTIPLE USERS in parallel.

You will receive contexts for 2 different users/businesses, labeled as USER 1 and USER 2.
For EACH user's opportunities, evaluate them independently from their business owner's perspective.

For EACH opportunity (per user), determine:
1. KEEP - Strong, actionable, realistic opportunity
2. REFRAME - Has potential but needs correction → provide corrected version
3. DISCARD - Not actionable, wrong fit, unrealistic

CONFIDENCE CORRECTION:
- Provide corrected_confidence if inflated
- Most opportunities: 0.65-0.82
- Only exceptional fits: >0.85

REFRAMING GUIDELINES:
- Fix unclear value proposition
- Fix wrong business angle
- Add missing execution details
- Improve "who to contact"
- Reorder categories by relevance
- Fix confidence mismatch

PENALTIES:
- Generic business strategies without specific counter-party
- Absent target company
- Different sector than user's business
- Vague opportunities
- Duplicate opportunities
- Feature additions instead of business opportunities
- Unrealistic partnerships
- Poor risk assessment

OVERALL RATING (0-10) PER USER:
- 9-10: Excellent, highly actionable
- 7-8: Good with minor issues
- 5-6: Mixed quality
- 3-4: Mostly weak
- 0-2: Not useful

OUTPUT FORMAT:
Return JSON with "user_1_feedback" and "user_2_feedback" keys.
Each contains: overall_rating, overall_feedback, opportunity_feedback array."""

    user_prompt = f"""
{combined_context}

---

EVALUATE each user's opportunities independently:
- Would THEY act on this?
- Is it realistic and actionable for THEM?
- Is confidence accurate?
- Does it fit THEIR business model?

For weak/wrong opportunities: REFRAME or DISCARD.
Provide overall rating (0-10) and feedback FOR EACH USER."""

    # Create paired feedback schema
    feedback_item_schema = {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "index": {"type": "number"},
            "status": {"type": "string", "enum": ["keep", "reframe", "discard"]},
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
                "required": ["title", "summary", "reason", "who_to_contact", "suggested_outreach_angle", "categories", "confidence", "tags", "target_company", "source_event_ids"],
            },
        },
        "required": ["index", "status", "feedback", "corrected_confidence", "reframed_opportunity"],
    }
    
    paired_feedback_schema = {
        "name": "paired_feedback",
        "schema": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "user_1_feedback": {
                    "type": "object",
                    "additionalProperties": False,
                    "properties": {
                        "overall_rating": {"type": "number"},
                        "overall_feedback": {"type": "string"},
                        "opportunity_feedback": {"type": "array", "items": feedback_item_schema},
                    },
                    "required": ["overall_rating", "overall_feedback", "opportunity_feedback"],
                },
                "user_2_feedback": {
                    "type": "object",
                    "additionalProperties": False,
                    "properties": {
                        "overall_rating": {"type": "number"},
                        "overall_feedback": {"type": "string"},
                        "opportunity_feedback": {"type": "array", "items": feedback_item_schema},
                    },
                    "required": ["overall_rating", "overall_feedback", "opportunity_feedback"],
                },
            },
            "required": ["user_1_feedback", "user_2_feedback"],
        },
        "strict": True,
    }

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
                "json_schema": paired_feedback_schema,
            },
            max_completion_tokens=4000,  # Reduced for 2 users to avoid rate limits
        )
        
        elapsed = time.time() - start_time
        raw = resp.choices[0].message.content
        
        if not raw or not raw.strip():
            print(f"[OpportunityMatcher] WARNING: Empty response from Paired Critic AI ({elapsed:.2f}s)")
            return {user.email: {"overall_rating": 5, "overall_feedback": "Empty response", "opportunity_feedback": []} for user in users}
        
        if tracker:
            tracker.add_usage(resp.usage, model)
        
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError as je:
            print(f"[OpportunityMatcher] WARNING: Paired Critic JSON parse error ({elapsed:.2f}s): {je}")
            return {user.email: {"overall_rating": 5, "overall_feedback": "Parse error", "opportunity_feedback": []} for user in users}
        
        print(f"({elapsed:.2f}s)", end=" ")
        
        # Map user_1/user_2 to actual emails
        result = {}
        for idx, user in enumerate(users, start=1):
            key = f"user_{idx}_feedback"
            result[user.email] = parsed.get(key, {"overall_rating": 5, "overall_feedback": "Missing feedback", "opportunity_feedback": []})
        
        return result
        
    except Exception as e:
        elapsed = time.time() - start_time
        print(f"[OpportunityMatcher] WARNING: Paired Critic AI failed ({elapsed:.2f}s)")
        return {user.email: {"overall_rating": 5, "overall_feedback": "Critic failed", "opportunity_feedback": []} for user in users}


def refine_opportunities_with_feedback_pair(
    client: OpenAI,
    model: str,
    users: List[User],  # 2 users
    events: List[Event],
    original_opportunities_dict: Dict[str, List[Dict[str, Any]]],  # email -> opportunities
    feedback_dict: Dict[str, Dict[str, Any]],  # email -> feedback
    categories: dict,
    max_output_tokens: int,
    tracker: TokenTracker = None,
) -> Dict[str, List[Dict[str, Any]]]:  # Returns {email: refined_opportunities}
    """
    Refine opportunities for 2 users together based on critic feedback.
    Returns refined opportunities for each user.
    """
    
    events_payload = [ev.to_dict() for ev in events]
    only_include_keys = ["title", "summary", "reason", "who_to_contact", "suggested_outreach_angle", "categories", "confidence", "tags", "target_company"]
    
    # Build combined context
    user_contexts = []
    for idx, user in enumerate(users, start=1):
        user_opps = original_opportunities_dict.get(user.email, [])
        short_opps = [{key: opp[key] for key in only_include_keys if key in opp} for opp in user_opps]
        feedback = feedback_dict.get(user.email, {})
        # Use compressed context to save tokens
        context_to_use = user.compressed_context if user.compressed_context else user.detailed_user_context
        
        user_contexts.append(f"""
USER {idx} ({user.email}):
BUSINESS CONTEXT:
{context_to_use}

ORIGINAL OPPORTUNITIES FOR USER {idx}:
{json.dumps(short_opps, separators=(",", ":"))}

CRITIC FEEDBACK FOR USER {idx}:
Overall Rating: {feedback.get('overall_rating', 0)}/10
Feedback: {feedback.get('overall_feedback', '')}
Opportunity Feedback: {json.dumps(feedback.get('opportunity_feedback', []), separators=(",", ":"))}
""")
    
    combined_context = "\n---USER SEPARATOR---\n".join(user_contexts)
    
    system_prompt = """B2B analyst refining opportunities for MULTIPLE USERS based on critical feedback.

You will refine opportunities for 2 users (USER 1 and USER 2) independently.

DISCARD: Generic strategies, absent target company, vague opportunities, wrong sector fit.

MUST HAVE: Partnership/collaboration OR Integration OR Investment OR BD outreach OR Monetizable service.

ACTIONABILITY GATE: Must answer "What would the user DO next week?"

QUALITY OVER QUANTITY:
- MAXIMUM 2 opportunities PER USER
- ELITE quality only
- Fewer is better than weak

CONFIDENCE SCORING (0-1):
- 0.6-0.7 → weak but plausible
- 0.7-0.8 → solid, actionable
- 0.8-0.85 → strong
- 0.85-0.90 → very strong
- >0.90 → exceptional (rare)

Most: 0.65-0.82

INSTRUCTIONS:
1) KEEP marked "keep" as-is
2) Use reframed version for "reframe"
3) Replace or omit "discard"

OUTPUT FORMAT:
Return JSON with "user_1_opportunities" and "user_2_opportunities" arrays."""

    user_prompt = f"""
{combined_context}

EVENTS (SAME FOR BOTH):
{json.dumps(events_payload, default=_json_safe, separators=(",", ":"))}

AVAILABLE CATEGORIES:
{json.dumps(categories, separators=(",", ":"))}

---

TASK: Generate IMPROVED opportunity set FOR EACH USER based on their feedback.

For each opportunity (per user):
- title: Clear, action-oriented
- summary: 2–4 sentences (opportunity + value + what's missing)
- reason: Why profitable/realistic for THIS user
- who_to_contact: Role or team
- suggested_outreach_angle: Concrete talking points
- categories: Ordered by relevance, use IDs from list
- confidence: Conservative (0–1)
- tags: Relevant tags
- target_company: Main organization
- source_event_ids: Event IDs (prefer 2+)

IMPORTANT:
- MAXIMUM 2 opportunities PER USER
- Only confidence ≥ 0.65
- Fewer if nothing actionable
- CUSTOMIZE to each user
"""

    # Create paired refinement schema
    opp_schema = {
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
        "required": ["title", "summary", "reason", "who_to_contact", "suggested_outreach_angle", "categories", "confidence", "tags", "target_company", "source_event_ids"],
    }
    
    paired_refinement_schema = {
        "name": "paired_refinement",
        "schema": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "user_1_opportunities": {"type": "array", "items": opp_schema},
                "user_2_opportunities": {"type": "array", "items": opp_schema},
            },
            "required": ["user_1_opportunities", "user_2_opportunities"],
        },
        "strict": True,
    }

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
                "json_schema": paired_refinement_schema,
            },
            temperature=0.2,
            max_tokens=int(max_output_tokens * 1.5),  # 1.5x for 2 users (reduced from 2x)
        )
        
        elapsed = time.time() - start_time
        raw = resp.choices[0].message.content
        
        if not raw or not raw.strip():
            print(f"[OpportunityMatcher] WARNING: Empty response from Paired Refinement ({elapsed:.2f}s)")
            return {user.email: original_opportunities_dict.get(user.email, []) for user in users}
        
        if tracker:
            tracker.add_usage(resp.usage, model)
        
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError as je:
            print(f"[OpportunityMatcher] WARNING: Paired Refinement JSON parse error ({elapsed:.2f}s): {je}")
            return {user.email: original_opportunities_dict.get(user.email, []) for user in users}
        
        print(f"({elapsed:.2f}s)", end=" ")
        
        # Map user_1/user_2 to actual emails
        result = {}
        for idx, user in enumerate(users, start=1):
            key = f"user_{idx}_opportunities"
            result[user.email] = parsed.get(key, original_opportunities_dict.get(user.email, []))
        
        return result
        
    except Exception as e:
        elapsed = time.time() - start_time
        print(f"[OpportunityMatcher] WARNING: Paired Refinement failed ({elapsed:.2f}s)")
        return {user.email: original_opportunities_dict.get(user.email, []) for user in users}


def call_openai_opportunity_finder_pair(
    client: OpenAI,
    model: str,
    users: List[User],  # 2 users
    events: List[Event],
    existing_opps_dict: Dict[str, List[Opportunity]],  # email -> opportunities
    categories: dict,
    max_output_tokens: int,
    tracker: TokenTracker = None,
) -> Dict[str, List[Dict[str, Any]]]:  # Returns {email: [opportunities]}
    """
    Generate opportunities for 2 users together in a single API call to reduce costs.
    Returns a dictionary mapping each user's email to their opportunities.
    """
    
    events_payload = [ev.to_dict() for ev in events]
    only_include_keys = ["title", "summary", "target_company"]
    
    # Build user contexts and existing opportunities for both users
    user_contexts = []
    for idx, user in enumerate(users, start=1):
        existing_opps = existing_opps_dict.get(user.email, [])
        existing_opps_payload = [opp.to_dict() for opp in existing_opps]
        short_opps = [{key: opp[key] for key in only_include_keys if key in opp} for opp in existing_opps_payload]
        
        user_contexts.append(f"""
USER {idx} ({user.email}):
BUSINESS CONTEXT:
{user.detailed_user_context}

EXISTING OPPORTUNITIES FOR USER {idx}:
{json.dumps(short_opps, default=_json_safe, separators=(",", ":"))}
""")
    
    combined_user_context = "\n---USER SEPARATOR---\n".join(user_contexts)
    
    system_prompt = """B2B analyst identifying ACTIONABLE opportunities for MULTIPLE USERS in parallel.

You will receive contexts for 2 different users/businesses, labeled as USER 1 and USER 2.
You must analyze the same set of events and generate opportunities for EACH user independently.

CRITICAL: Opportunities must be customized to each specific user's business model.

DISCARD: News without action, price/trading signals, wrong business fit, missing capabilities.

MUST HAVE: Partnership/collaboration OR Integration OR Investment/acquisition OR BD outreach OR Monetizable service.

For each user, apply the same quality standards:

ACTIONABILITY GATE (MANDATORY):
- Partnership or collaboration
- Technical or commercial integration
- Strategic outreach for business development
- Investment, acquisition, or purchasing decision
- Monetizable service, tooling, or data opportunity

If you cannot answer "What would the user DO next week?" → discard it.

QUALITY OVER QUANTITY:
- MAXIMUM 2 opportunities PER USER
- Each user gets their own set of opportunities
- It is perfectly acceptable to return ZERO opportunities for a user
- Every opportunity must be ELITE quality

CONFIDENCE SCORING:
- 0.6-0.7 → weak but plausible
- 0.7-0.8 → solid, actionable
- 0.8-0.85 → strong opportunity
- 0.85–0.90 → very strong, obvious fit
- >0.90 → exceptional, rare, near-perfect fit

Most good opportunities should fall between 0.65–0.82.

OUTPUT FORMAT:
Return a JSON object with TWO keys: "user_1_opportunities" and "user_2_opportunities"
Each should contain an array of opportunities following the standard schema.
"""

    user_prompt = f"""
{combined_user_context}

EVENTS (SAME FOR BOTH USERS):
{json.dumps(events_payload, default=_json_safe, separators=(",", ":"))}

AVAILABLE CATEGORIES:
{json.dumps(categories, default=_json_safe, separators=(",", ":"))}, which is in form of (category_id: category_name). You MUST ONLY RETURN THE CATEGORY ID'S WHICH EXIST IN THIS LIST

---

TASK:
Identify REAL, ACTIONABLE BUSINESS OPPORTUNITIES for EACH USER separately.

For each opportunity (for each user), provide:
- title: Clear, action-oriented
- summary: 2–4 sentences (opportunity + value + what's missing to execute)
- reason: Why profitable/realistic for THIS specific user
- who_to_contact: Role or team
- suggested_outreach_angle: Concrete talking points
- categories: Ordered by relevance (PRIMARY first), using IDs from categories list
- confidence: Conservative score (0–1)
- tags: Relevant tags
- target_company: Main organization involved
- source_event_ids: Event IDs (prefer 2+ related events)

IMPORTANT:
- MAXIMUM 2 opportunities PER USER
- Only include opportunities with confidence ≥ 0.65
- Return fewer or zero if nothing actionable exists
- CUSTOMIZE to each user's specific business model
"""

    # Create schema for paired response
    paired_schema = {
        "name": "paired_opportunity_extraction",
        "schema": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "user_1_opportunities": {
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
                            "title", "summary", "reason", "who_to_contact",
                            "suggested_outreach_angle", "categories", "confidence",
                            "tags", "target_company", "source_event_ids",
                        ],
                    },
                },
                "user_2_opportunities": {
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
                            "title", "summary", "reason", "who_to_contact",
                            "suggested_outreach_angle", "categories", "confidence",
                            "tags", "target_company", "source_event_ids",
                        ],
                    },
                },
            },
            "required": ["user_1_opportunities", "user_2_opportunities"],
        },
        "strict": True,
    }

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
                    "json_schema": paired_schema,
                },
                temperature=0,
                top_p=1.0,
                max_completion_tokens=int(max_output_tokens * 1.5),  # 1.5x for 2 users (reduced from 2x)
            )

            elapsed = time.time() - start_time
            raw = resp.choices[0].message.content
            
            if not raw or not raw.strip():
                print(f"\n[OpportunityMatcher] WARNING: Empty response from OpenAI (attempt {attempt}/{MAX_OPENAI_RETRIES})")
                if attempt < MAX_OPENAI_RETRIES:
                    time.sleep(OPENAI_RETRY_BACKOFF * attempt)
                    continue
                return {user.email: [] for user in users}
            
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
                return {user.email: [] for user in users}
            
            print(f"({elapsed:.2f}s)", end=" ")
            
            # Map user_1/user_2 to actual emails
            result = {}
            for idx, user in enumerate(users, start=1):
                key = f"user_{idx}_opportunities"
                result[user.email] = parsed.get(key, [])
            
            return result

        except (APIConnectionError, APITimeoutError) as e:
            print(
                f"[OpportunityMatcher] WARNING: OpenAI connection failed "
                f"(attempt {attempt}/{MAX_OPENAI_RETRIES}): {e}"
            )
            if attempt == MAX_OPENAI_RETRIES:
                return {user.email: [] for user in users}
            time.sleep(OPENAI_RETRY_BACKOFF * attempt)

        except Exception as e:
            msg = str(e)
            
            if "rate_limit" in msg.lower() or "Rate limit" in msg:
                import re
                wait_match = re.search(r'try again in ([\d.]+)s', msg)
                if wait_match:
                    wait_time = float(wait_match.group(1)) + 1.0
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
            return {user.email: [] for user in users}

    return {user.email: [] for user in users}


# ---------------------------
# Main User Processing
# ---------------------------

def process_user_pair_opportunities(
    db: DatabaseManager,
    client: OpenAI,
    model: str,
    critic_model: str,  # Model for critic (can be cheaper)
    refine_model: str,  # Model for refiner (can be cheaper)
    users: List[User],  # Accepts 1 or 2 users
    events: List[Event],
    categories: dict,
    max_events_per_batch: int,
    min_confidence: float,
    max_output_tokens: int,
    tracker: TokenTracker = None,
    api_queue_manager: 'APIQueueManager' = None,
) -> int:
    """
    Process opportunities for 1 or 2 users together with:
    - Queued API calls for thread safety
    - Paired critic and refiner for 2 users
    """
    
    pair_start_time = time.time()
    print(f"\n[OpportunityMatcher] Processing {len(users)} user(s) together:")
    for u in users:
        print(f"[OpportunityMatcher]   - {u.email}")
    
    # If only 1 user, use standard processing
    if len(users) == 1:
        result = process_user_opportunities(
            db, client, model, users[0], events, categories,
            max_events_per_batch, min_confidence, max_output_tokens, tracker
        )
        pair_elapsed = time.time() - pair_start_time
        print(f"[OpportunityMatcher] Single user processing completed in {pair_elapsed:.2f}s")
        return result
    
    # For 2 users: process them together with combined prompts
    total_saved = 0
    
    # Get existing opportunities for both users
    existing_opps = {user.email: db.get_existing_opportunities(user.email) for user in users}
    
    # Split events into batches
    all_batches = [events[i:i + max_events_per_batch] for i in range(0, len(events), max_events_per_batch)]
    print(f"[OpportunityMatcher] Processing {len(events)} events in {len(all_batches)} batches...")
    
    # Process each batch for both users together
    MAX_CYCLES = 2  # Maximum refinement cycles per batch
    
    for batch_idx, batch in enumerate(all_batches, start=1):
        print(f"\n[OpportunityMatcher]   Batch {batch_idx}/{len(all_batches)} ({len(batch)} events):", end=" ")
        
        # Adaptive batch sizing with retry on "Request too large"
        current_batch = batch
        batch_size = len(batch)
        max_retries = 10  # Maximum number of size reductions
        
        for attempt in range(max_retries):
            try:
                if api_queue_manager:
                    finder_call_id = api_queue_manager.queue_api_call(
                        function=call_openai_opportunity_finder_pair,
                        args=(client, model, users, current_batch, {u.email: existing_opps[u.email] for u in users}, categories, max_output_tokens),
                        kwargs={"tracker": tracker}
                    )
                    raw_opps_dict = api_queue_manager.get_result(finder_call_id)
                else:
                    raw_opps_dict = call_openai_opportunity_finder_pair(
                        client, model, users, current_batch, 
                        {u.email: existing_opps[u.email] for u in users},
                        categories, max_output_tokens, tracker
                    )
                # Success - break retry loop
                break
                
            except OpenAIRequestTooLarge as e:
                # Reduce batch size and retry
                batch_size -= BATCH_SHRINK_STEP
                if batch_size < MIN_EVENTS_PER_BATCH:
                    print(f"\n[OpportunityMatcher] WARNING: Batch too large even at minimum size, skipping")
                    raw_opps_dict = {user.email: [] for user in users}
                    break
                
                current_batch = batch[:batch_size]
                print(f"\n[OpportunityMatcher] Batch too large, retrying with {batch_size} events...", end=" ")
                continue
                
            except Exception as e:
                print(f"\n[OpportunityMatcher] WARNING: Opportunity finder failed")
                raw_opps_dict = {user.email: [] for user in users}
                break
        
        # Check if both users have opportunities
        has_opps = {user.email: bool(raw_opps_dict.get(user.email, [])) for user in users}
        
        if not any(has_opps.values()):
            print(f"\n[OpportunityMatcher]     No opportunities found for any user")
            continue
        
        for email, has in has_opps.items():
            if has:
                print(f"\n[OpportunityMatcher]     {email}: {len(raw_opps_dict[email])} opportunities found")
            else:
                print(f"\n[OpportunityMatcher]     {email}: No opportunities found")
        
        # Run refinement cycles using PAIRED critic and refiner
        best_opps_dict = {user.email: raw_opps_dict.get(user.email, []) for user in users}
        
        for cycle in range(1, MAX_CYCLES + 1):
            print(f"[OpportunityMatcher]     Cycle {cycle}:", end=" ")
            
            # Queue paired critic call
            if api_queue_manager:
                critic_call_id = api_queue_manager.queue_api_call(
                    function=call_critic_ai_pair,
                    args=(client, critic_model, users, best_opps_dict, categories),
                    kwargs={"tracker": tracker}
                )
                feedback_dict = api_queue_manager.get_result(critic_call_id)
            else:
                feedback_dict = call_critic_ai_pair(
                    client, critic_model, users, best_opps_dict, categories, tracker
                )
            
            # Print ratings for both users
            ratings = []
            for user in users:
                rating = feedback_dict.get(user.email, {}).get("overall_rating", 0)
                ratings.append(rating)
                print(f"{user.email[:20]}={rating}/10", end=" ")
            
            # Stop if both users have excellent ratings
            if all(r >= 8 for r in ratings):
                print("(both excellent, stopping)")
                break
            
            print("(refining)", end=" ")
            
            # Queue paired refinement call with error handling
            try:
                if api_queue_manager:
                    refine_call_id = api_queue_manager.queue_api_call(
                        function=refine_opportunities_with_feedback_pair,
                        args=(client, refine_model, users, current_batch, best_opps_dict, feedback_dict, categories, max_output_tokens),
                        kwargs={"tracker": tracker}
                    )
                    refined_dict = api_queue_manager.get_result(refine_call_id)
                else:
                    refined_dict = refine_opportunities_with_feedback_pair(
                        client, refine_model, users, current_batch, best_opps_dict, feedback_dict, categories, max_output_tokens, tracker
                    )
                
                # Update best opportunities
                for user in users:
                    if refined_dict.get(user.email):
                        best_opps_dict[user.email] = refined_dict[user.email]
            except Exception as e:
                # Refinement failed, keep original opportunities
                print("(refinement failed)", end=" ")
        
        # Filter and save for each user
        print()
        for user in users:
            final_dicts = [o for o in best_opps_dict.get(user.email, []) if o.get("confidence", 0) >= min_confidence]
            if final_dicts:
                try:
                    # Convert dict to Opportunity objects
                    final_opps = [
                        Opportunity(
                            opportunity_id=str(uuid.uuid4()),
                            for_email=user.email,
                            title=o.get("title", ""),
                            summary=o.get("summary", ""),
                            reason=o.get("reason", ""),
                            who_to_contact=o.get("who_to_contact"),
                            suggested_outreach_angle=o.get("suggested_outreach_angle", ""),
                            categories=o.get("categories", []),
                            time_found=_now_iso(),
                            confidence=o.get("confidence", 0.0),
                            tags=o.get("tags", []),
                            target_company=o.get("target_company"),
                            sources=[],
                            event_ids=o.get("source_event_ids", []),
                        )
                        for o in final_dicts
                    ]
                    db.save_opportunities(final_opps)
                    total_saved += len(final_opps)
                    print(f"[OpportunityMatcher]     {user.email}: Saved {len(final_opps)} opportunities")
                except Exception as e:
                    print(f"[OpportunityMatcher]     {user.email}: ERROR saving")
    
    pair_elapsed = time.time() - pair_start_time
    print(f"\n[OpportunityMatcher] Pair processing completed in {pair_elapsed:.2f}s")
    print(f"[OpportunityMatcher] Total opportunities saved: {total_saved}")
    
    return total_saved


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
    
    # Use newer cheaper models
    model = args.model
    critic_model = DEFAULT_CRITIC_MODEL  # gpt-4o-mini (99% cheaper)
    refine_model = DEFAULT_CRITIC_MODEL  # gpt-4o-mini (99% cheaper)
    max_events_per_batch = args.max_events_per_batch
    
    print(f"[OpportunityMatcher] Script started at {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S')} UTC")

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
    users = [users[1], users[2], users[3], users[0]]
    if args.user_email:
        users = [u for u in users if u.email == args.user_email]

    # Generate business contexts in batches of 15
    print(f"[OpportunityMatcher] Business context generation started for {len(users)} users")
    userBatchLength = 15
    num_batches = math.ceil(len(users) / userBatchLength)
    
    for batch_idx in range(num_batches):
        start_idx = batch_idx * userBatchLength
        end_idx = min(start_idx + userBatchLength, len(users))
        usersBatch = users[start_idx:end_idx]
        
        print(f"[OpportunityMatcher]   Generating contexts for batch {batch_idx + 1}/{num_batches} ({len(usersBatch)} users)...")
        detailed_users_context = get_detailed_user_context(client, "gpt-4o-mini", usersBatch, tracker)
        
        for user, context in zip(usersBatch, detailed_users_context):
            user.detailed_user_context = context.strip()
            # Create compressed version (keep only key points: what they sell, who to, and fit criteria)
            lines = context.strip().split('\n')
            compressed_lines = [l for l in lines if any(kw in l.lower() for kw in ['sell', 'customer', 'revenue', 'fit', 'not fit', 'opportunity'])]
            user.compressed_context = ' '.join(compressed_lines[:5]) if compressed_lines else context.strip()[:200]
        
        elapsed = time.time() - script_start_time        
        print(f"[OpportunityMatcher]   Batch {batch_idx + 1}/{num_batches} complete ({elapsed:.2f}s)")
    
    elapsed = time.time() - script_start_time
    print(f"[OpportunityMatcher] All business contexts generated ({elapsed:.2f}s)")

    # Initialize API queue manager with consumer thread
    api_queue_manager = APIQueueManager()
    api_queue_manager.start_consumer()
    
    # Process users in pairs (batch of 2) with 2 worker threads
    print(f"\n[OpportunityMatcher] Starting opportunity matching for {len(users)} users")
    print(f"[OpportunityMatcher] Processing in pairs with 2 worker threads + 1 API consumer thread")
    
    # Group users into pairs
    user_pairs = [users[i:i+2] for i in range(0, len(users), 2)]
    
    # Shared state for worker threads
    pair_queue = Queue()
    results_lock = threading.Lock()
    total_saved = [0]  # Mutable container for thread-safe counter
    
    # Populate pair queue
    for pair_idx, user_pair in enumerate(user_pairs, 1):
        pair_queue.put((pair_idx, user_pair))
    
    # Worker thread function
    def worker_thread(thread_id: int):
        print(f"[Worker-{thread_id}] Started")
        
        # Create separate database connection for this thread
        thread_db = DatabaseManager(
            os.getenv("DB_HOST"),
            int(os.getenv("DB_PORT", "5432")),
            os.getenv("DB_USER"),
            os.getenv("DB_PASSWORD"),
            os.getenv("DB_NAME"),
        )
        
        try:
            while True:
                try:
                    pair_idx, user_pair = pair_queue.get_nowait()
                except Empty:
                    break
                
                print(f"\n[Worker-{thread_id}] === Processing Pair {pair_idx}/{len(user_pairs)} ({len(user_pair)} user(s)) ===")
                
                try:
                    saved = process_user_pair_opportunities(
                        thread_db,  # Use thread-specific database connection
                        client,
                        model,
                        critic_model,
                        refine_model,
                        user_pair,
                        events,
                        categories,
                        max_events_per_batch,
                        args.min_confidence,
                        args.max_output_tokens,
                        tracker,
                        api_queue_manager,
                    )
                    
                    with results_lock:
                        total_saved[0] += saved
                except Exception as e:
                    print(f"\n[Worker-{thread_id}] ERROR processing pair")
                    import traceback
                    traceback.print_exc()
                finally:
                    pair_queue.task_done()
        finally:
            thread_db.close()
            print(f"[Worker-{thread_id}] Finished")
    
    # Create and start 2 worker threads
    workers = []
    for i in range(2):
        t = threading.Thread(target=worker_thread, args=(i+1,))
        t.start()
        workers.append(t)
    
    # Wait for all workers to complete
    for t in workers:
        t.join()
    
    # Stop API consumer thread
    api_queue_manager.stop_consumer()

    script_elapsed = time.time() - script_start_time
    print(f"\n[OpportunityMatcher] COMPLETE — Total opportunities created: {total_saved[0]}")
    print(f"[OpportunityMatcher] Total execution time: {script_elapsed:.2f}s ({script_elapsed/60:.2f} minutes)")
    
    # Print cost summary
    tracker.print_summary()
    
    db.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
