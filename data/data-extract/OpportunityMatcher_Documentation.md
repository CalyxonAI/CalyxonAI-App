# OpportunityMatcher.py - Complete Documentation

## Overview

**OpportunityMatcher** is an AI-powered system that analyzes Web3 events and news to identify personalized, actionable business partnership opportunities for users. It uses a multi-stage AI pipeline with critic feedback loops to ensure high-quality, relevant opportunities.

---

## Table of Contents

1. [Core Purpose](#core-purpose)
2. [Architecture Overview](#architecture-overview)
3. [Pipeline Flow](#pipeline-flow)
4. [Data Models](#data-models)
5. [AI Prompts & Strategies](#ai-prompts--strategies)
6. [Token Tracking & Cost Management](#token-tracking--cost-management)
7. [Configuration](#configuration)
8. [Detailed Function Reference](#detailed-function-reference)
9. [Error Handling](#error-handling)
10. [Performance Optimization](#performance-optimization)

---

## Core Purpose

The system solves a critical problem: **identifying relevant business opportunities from high-volume event streams**.

### Key Objectives:

- **User-Centric**: Opportunities tailored to each user's specific business model
- **Actionable**: Must have clear next steps (who to contact, outreach angle)
- **High Quality**: Multi-stage refinement with AI critic feedback
- **Efficiency**: Batch processing with adaptive sizing and cost tracking

---

## Architecture Overview

```
┌─────────────────────────────────────────────────────────────────┐
│                         DATABASE                                 │
│  ┌──────────────┐  ┌──────────────┐  ┌──────────────┐         │
│  │   Events     │  │    Users     │  │ Opportunities│         │
│  └──────────────┘  └──────────────┘  └──────────────┘         │
└─────────────────────────────────────────────────────────────────┘
                              │
                              ▼
┌─────────────────────────────────────────────────────────────────┐
│                    OpportunityMatcher                            │
│                                                                   │
│  1. Fetch Events (last 30 days)                                 │
│  2. Fetch Users (business descriptions + interests)             │
│  3. FOR EACH USER:                                              │
│     ┌────────────────────────────────────────────────┐         │
│     │ a) Extract Detailed Business Context (AI)      │         │
│     │ b) Process Events in Batches (50 events)       │         │
│     │ c) Initial Opportunity Generation (AI)          │         │
│     │ d) REFINEMENT LOOP (Max 2 Cycles):             │         │
│     │    • Critic AI Evaluation (0-10 rating)        │         │
│     │    • If rating < 9: Refine with feedback       │         │
│     │    • Track best version                         │         │
│     │ e) Save Opportunities to Database               │         │
│     └────────────────────────────────────────────────┘         │
│  4. Print Token Usage & Cost Summary                            │
└─────────────────────────────────────────────────────────────────┘
```

---

## Pipeline Flow

### Stage 1: Initialization

```python
# Load environment variables
DB credentials, OpenAI API key

# Connect to database
DatabaseManager(host, port, user, password, database)

# Initialize tracking
TokenTracker() - tracks API costs per model
```

### Stage 2: Data Loading

```python
events = fetch_events(days_back=30)
# Returns: List[Event] with title, summary, description, tags, etc.

users = fetch_users()
# Returns: List[User] with email, name, business_description, interested_categories

categories = get_categories()
# Returns: dict {category_id: category_name}
```

### Stage 3: User Processing Loop

For **each user**:

#### 3.1 Business Context Extraction

```
Input: User's business description + interested categories
Model: gpt-4o-mini (cheap, fast)
Output: Detailed business model analysis

Extracts:
- What they sell
- Who they sell to
- How they make money
- What opportunities FIT
- What opportunities DO NOT FIT

Time logged: ~2-5 seconds
```

#### 3.2 Batch Processing (Events → Opportunities)

Events are processed in batches of **50** (configurable):

```python
for batch in events (size=50):
    # Step A: Initial Generation
    opportunities = call_openai_opportunity_finder(
        model="gpt-5.1",
        events=batch,
        user_context=detailed_context,
        existing_opportunities=already_generated
    )
    # Time: ~10-30 seconds
    # Returns: 0-2 opportunities (MAXIMUM 2)

    # Step B: Refinement Loop (Max 2 Cycles)
    for cycle in range(1, 3):
        if no opportunities:
            break

        # Critic Evaluation
        feedback = call_critic_ai(
            model="o3-mini",
            opportunities=opportunities,
            user_context=detailed_context
        )
        # Time: ~5-15 seconds
        # Returns: Rating (0-10) + detailed feedback

        if feedback.rating >= 9.0:
            ✓ Target achieved, stop refinement
            break

        if cycle == MAX_CYCLES:
            break

        # Refine based on feedback
        opportunities = refine_opportunities_with_feedback(
            model="gpt-4o-mini",
            original=opportunities,
            feedback=feedback
        )
        # Time: ~8-20 seconds
        # Returns: Improved opportunities

    # Step C: Save to Database
    save_opportunities(best_opportunities)
```

---

## Data Models

### Event

Represents a Web3 news/event item:

```python
@dataclass
class Event:
    event_id: str           # Unique identifier
    title: str              # Event headline
    summary: str            # Brief description
    description: str        # Full body text
    tags: List[str]         # Classification tags
    published_at: str       # ISO timestamp
    source: str             # Source publication
    url: str                # Link to original article
```

### User

Represents a business user seeking opportunities:

```python
@dataclass
class User:
    email: str                        # User identifier
    name: str                         # User name
    business_description: str         # What they do
    interested_categories: List[str]  # Categories of interest
    detailed_user_context: str        # AI-extracted business model
```

### Opportunity

Represents an identified business opportunity:

```python
@dataclass
class Opportunity:
    opportunity_id: str                   # UUID
    for_email: str                        # Target user
    title: str                            # Opportunity name
    summary: str                          # What it is + what's missing
    reason: str                           # Why it fits user's business
    who_to_contact: str                   # Person/role to reach out to
    suggested_outreach_angle: str         # Talking points
    categories: List[str]                 # Relevance categories (ordered)
    time_found: str                       # ISO timestamp
    confidence: float                     # 0.0-1.0 confidence score
    tags: List[str]                       # Descriptive tags
    target_company: str                   # Main counterparty
    sources: List[str]                    # URLs of supporting events
    event_ids: List[str]                  # IDs of source events
```

---

## AI Prompts & Strategies

### 1. Business Context Extraction

**Model**: `gpt-4o-mini`  
**Purpose**: Extract true business model from user description  
**Temperature**: 0.2 (deterministic)  
**Max Tokens**: 500

#### System Prompt:

```
You are a senior B2B strategist for our business.
Our business tries to find actionable/profitable opportunities for our customer
in the Web3 Sector, according to the latest events/news

Extract the user's TRUE business model which we can use as user context for
better opportunity finding, according to the business detail we give:
- What they sell
- Who they sell to
- How they make money
- What opportunities FIT
- What opportunities DO NOT FIT
```

#### User Prompt:

```
User: {name}
Email: {email}

Business Description:
{business_description}

Interested Opportunity Categories: {categories}
```

---

### 2. Opportunity Finder (Initial Generation)

**Model**: `gpt-5.1`  
**Purpose**: Generate 0-2 elite opportunities from events  
**Temperature**: 0.0 (maximum determinism)  
**Max Tokens**: 1500 (configurable)

#### System Prompt - Key Rules:

**DISCARD Criteria:**

- News without action
- Price/trading signals
- Wrong business fit
- Missing capabilities
- Generic business strategies (unless hyper-specific)

**MUST HAVE:**

- Partnership/collaboration OR
- Integration OR
- Investment/acquisition OR
- BD outreach OR
- Monetizable service

**Actionability Gate:**
Must answer: "What would the user DO next week?"

**Quality Standards:**

- MAXIMUM 2 opportunities per batch
- Acceptable to return ZERO if nothing fits
- Every opportunity must be ELITE quality

**Confidence Scoring:**
Based on:

1. Business model fit (sector alignment critical)
2. Ability to act now
3. Clarity of execution path
4. Strength of evidence

Guidelines:

- 0.6-0.7 → weak but plausible
- 0.7-0.8 → solid, actionable
- 0.8-0.85 → strong opportunity
- 0.85-0.90 → very strong fit
- > 0.90 → exceptional (rare)

Most should be 0.65-0.82.

**Mandatory Enrichment:**
Every summary MUST include what's missing to execute (partnerships needed, technical gaps, approvals, etc.)

#### User Prompt Structure:

```
USER BUSINESS:
{detailed_user_context}

EVENTS:
[
  {event_id, title, summary, description, tags, published_at, source, url},
  ...
]

EXISTING OPPORTUNITIES:
[{title, summary, categories, event_ids}, ...]

---

TASK: Identify REAL, ACTIONABLE BUSINESS OPPORTUNITIES

For each opportunity, provide:
- title: Action-oriented
- summary: What it is + why valuable + what's missing
- reason: Why it fits THIS business
- who_to_contact: Role or team
- suggested_outreach_angle: Concrete talking points
- categories: Ordered by relevance (primary first)
- confidence: Conservative 0-1 score
- tags: Relevant tags
- target_company: Main counterparty
- source_event_ids: Supporting event IDs (prefer 2+)
```

---

### 3. Critic AI (Evaluation)

**Model**: `o3-mini`  
**Purpose**: Brutally honest evaluation from business owner perspective  
**Max Tokens**: 3000

#### System Prompt - Critic Persona:

```
You are the BUSINESS OWNER receiving these partnership opportunity recommendations.

Your role: Evaluate with BRUTAL HONESTY from a business operator's perspective.

For EACH opportunity, determine:
1. KEEP - Strong, actionable, realistic opportunity
2. REFRAME - Has potential but poorly framed → provide corrected version
3. DISCARD - Not actionable, wrong fit, unrealistic

CONFIDENCE CORRECTION:
- If inflated, provide corrected_confidence
- Most should be 0.65-0.82
- Only exceptional fits deserve >0.85

REFRAMING GUIDELINES:
Fix:
- Unclear value proposition
- Wrong business angle
- Missing execution details
- Weak "who to contact"
- Category ordering
- Confidence mismatch

OVERALL RATING (0-10):
- 9-10: Excellent set, highly actionable
- 7-8: Good with minor issues
- 5-6: Mixed quality
- 3-4: Mostly weak
- 0-2: Not useful

PENALIZE:
- Generic business strategies (unless hyper-targeted)
- Absent target company (unless justified)
- Wrong sector for user
- Vague opportunities
- Duplicates
- Feature additions (not business opportunities)
- Unreachable counterparties (e.g., "Partner with Aave" - not realistic)
- High risk without acknowledgment

Be a TOUGH critic - signal over noise.
```

#### User Prompt:

```
BUSINESS CONTEXT:
{detailed_user_context}

INTERESTED CATEGORIES:
{categories}

AVAILABLE CATEGORY IDS:
{category_id: category_name dict}

PROPOSED OPPORTUNITIES:
{opportunities JSON}

---

EVALUATE each opportunity:
- Would YOU act on this?
- Is it realistic and actionable?
- Is confidence accurate?
- Does it fit your business model?

For weak/wrong: REFRAME or DISCARD.
Provide overall rating (0-10) and feedback.
```

#### Response Schema:

```json
{
  "overall_rating": 7.5,
  "overall_feedback": "General assessment...",
  "opportunity_feedback": [
    {
      "index": 0,
      "status": "reframe|keep|discard",
      "feedback": "Specific issues...",
      "corrected_confidence": 0.72,
      "reframed_opportunity": {
        // Full opportunity object with fixes
      }
    }
  ]
}
```

---

### 4. Refinement (Feedback-Based Regeneration)

**Model**: `gpt-4o-mini`  
**Purpose**: Improve opportunities based on critic feedback  
**Temperature**: 0.2  
**Max Tokens**: 1500

#### System Prompt:

```
B2B analyst identifying ACTIONABLE opportunities user can execute in 3-12 months.

You are REFINING a previous set based on critical feedback.

QUALITY OVER QUANTITY:
- Acceptable to return FEWER opportunities
- MAXIMUM 2 opportunities total
- Only return ELITE quality

PROCESS:
1) For "keep": include as-is
2) For "reframe": use reframed version from feedback
3) For "discard": REPLACE with NEW, BETTER (or omit if none exist)

All quality gates from initial generation still apply.
```

#### User Prompt:

```
USER BUSINESS:
{detailed_user_context}

EVENTS:
{events JSON}

CRITIC FEEDBACK:
Overall Rating: {rating}/10
Feedback: {feedback}

ORIGINAL OPPORTUNITIES WITH DETAILED FEEDBACK:
{zipped opportunities + feedback JSON}

AVAILABLE CATEGORIES:
{categories dict}

---

TASK: Generate IMPROVED opportunity set based on feedback.

Follow all quality rules.
MAXIMUM 2 opportunities.
Only include confidence ≥ 0.65.
```

---

## Token Tracking & Cost Management

### TokenTracker Class

Tracks usage per model and calculates costs:

```python
class TokenTracker:
    def __init__(self):
        self.model_usage = {}  # Per-model stats
        self.total_input_tokens = 0
        self.total_output_tokens = 0
        self.total_estimated_cost = 0.0

    def get_pricing(self, model: str):
        """Returns (input_cost_per_1m, output_cost_per_1m) in USD"""
        pricing = {
            "gpt-4o": (2.5, 10.0),
            "gpt-4o-mini": (0.15, 0.6),
            "o3": (2.0, 8.0),
            "gpt-5.1": (1.25, 10),
            "o3-mini": (1.1, 4.4),
        }
        return pricing.get(model)
```

### Cost Calculation:

```python
cost = (input_tokens / 1_000_000) * input_price_per_1m
     + (output_tokens / 1_000_000) * output_price_per_1m
```

### Example Output:

```
========================================================================
[TokenTracker] MODEL-WISE USAGE SUMMARY
========================================================================

Model: gpt-4o-mini
------------------------------------------------------------------------
  Input tokens:   45,234
  Output tokens:  12,456
  Total tokens:   57,690
  Estimated cost: $0.0150

Model: gpt-5.1
------------------------------------------------------------------------
  Input tokens:   123,456
  Output tokens:  34,567
  Total tokens:   158,023
  Estimated cost: $0.5000

Model: o3-mini
------------------------------------------------------------------------
  Input tokens:   67,890
  Output tokens:  23,456
  Total tokens:   91,346
  Estimated cost: $0.1800

========================================================================
[TokenTracker] TOTAL USAGE SUMMARY
========================================================================
  Total input tokens:   236,580
  Total output tokens:  70,479
  Grand total tokens:   307,059
  Total estimated cost: $0.6950
========================================================================
```

---

## Configuration

### Default Constants:

```python
DEFAULT_MODEL = "gpt-4o"                  # Base model (overridable)
DEFAULT_MAX_EVENTS_PER_BATCH = 50         # Events per batch
DEFAULT_MAX_OUTPUT_TOKENS = 1500          # AI response limit
DEFAULT_MIN_CONFIDENCE = 0.70             # Filter threshold

MAX_OPENAI_RETRIES = 3                    # Retry attempts
OPENAI_RETRY_BACKOFF = 3.0                # Backoff seconds

BATCH_SHRINK_STEP = 5                     # Reduce batch by N on error
MIN_EVENTS_PER_BATCH = 5                  # Minimum batch size
```

### Refinement Loop:

```python
MAX_CYCLES = 2                            # Maximum refinement iterations
TARGET_RATING = 9.0                       # Stop if achieved
MIN_OPPORTUNITIES = 0                     # Minimum required (0 = any)
```

### Command Line Arguments:

```bash
python OpportunityMatcher.py \
  --model gpt-4o \
  --days-back 30 \
  --max-events-per-batch 50 \
  --max-output-tokens 1500 \
  --min-confidence 0.70 \
  --user-email specific@user.com
```

---

## Detailed Function Reference

### Database Operations

#### `fetch_events(limit=None, days_back=30)`

Fetches events from `final_events` table.

```sql
SELECT event_id, title, summary_text, body_text, published_at, source, url
FROM final_events
WHERE published_at >= NOW() - INTERVAL '30 days'
ORDER BY published_at DESC
```

#### `fetch_users()`

Fetches all users from `users` table.

```sql
SELECT email, name, business_summary, categories
FROM users
```

#### `get_existing_opportunities(email)`

Fetches existing opportunities for a user (to avoid duplicates).

```sql
SELECT * FROM opportunities WHERE for_email = %s
```

#### `save_opportunities(opportunities)`

Bulk insert with conflict handling:

```sql
INSERT INTO opportunities (...) VALUES (...)
ON CONFLICT (opportunity_id) DO NOTHING
```

### AI Functions

#### `get_detailed_user_context(client, model, user, tracker)`

**Time**: ~2-5 seconds  
**Model**: gpt-4o-mini  
Extracts business model from user description.

#### `call_openai_opportunity_finder(client, model, user, events, existing, categories, max_tokens, tracker)`

**Time**: ~10-30 seconds  
**Model**: gpt-5.1  
Generates 0-2 opportunities from event batch.

**Error Handling**:

- Retries on connection/timeout (3 attempts)
- Handles rate limits (extracts wait time)
- Raises `OpenAIRequestTooLarge` if batch too big

#### `call_critic_ai(client, model, user, opportunities, categories, tracker)`

**Time**: ~5-15 seconds  
**Model**: o3-mini  
Evaluates opportunities with rating + feedback.

**Fallback**: Returns default rating of 5 if fails.

#### `refine_opportunities_with_feedback(client, model, user, events, original, feedback, categories, max_tokens, tracker)`

**Time**: ~8-20 seconds  
**Model**: gpt-4o-mini  
Regenerates opportunities based on critic feedback.

**Fallback**: Returns original opportunities if fails.

---

## Error Handling

### Adaptive Batching

If OpenAI returns "Request too large":

```python
try:
    opportunities = call_openai_opportunity_finder(batch_size=50, ...)
except OpenAIRequestTooLarge:
    batch_size -= 5  # Shrink by BATCH_SHRINK_STEP
    retry with smaller batch
```

### Rate Limit Handling

Extracts wait time from error message:

```python
if "rate_limit" in error:
    wait_match = re.search(r'try again in ([\d.]+)s', error)
    if wait_match:
        wait_time = float(wait_match.group(1)) + 1.0
        time.sleep(wait_time)
        retry
```

### Connection Failures

```python
except (APIConnectionError, APITimeoutError):
    if attempt < MAX_RETRIES:
        time.sleep(OPENAI_RETRY_BACKOFF * attempt)
        retry
```

### Database Transactions

```python
self.conn.autocommit = False  # Manual transaction control
# ... operations ...
self.conn.commit()  # Explicit commit
```

---

## Performance Optimization

### 1. Batch Processing

Events processed in configurable batches (default 50) to:

- Reduce API calls
- Stay within token limits
- Enable progress tracking

### 2. Adaptive Sizing

If batch too large (token limit hit):

- Automatically reduces by 5 events
- Retries with smaller batch
- Minimum: 5 events per batch

### 3. Early Stopping

Refinement loop stops if:

- Rating ≥ 9.0 (target achieved)
- No opportunities generated
- Max cycles reached (2)

### 4. Model Selection

- **Business context**: gpt-4o-mini (cheap, fast)
- **Generation**: gpt-5.1 (balanced quality/cost)
- **Critic**: o3-mini (good evaluation, affordable)
- **Refinement**: gpt-4o-mini (cheap, effective)

### 5. Deduplication

Built-in deduplication (currently commented out):

```python
def deduplicate_opportunities(opportunities):
    """Remove duplicates by title + target_company"""
    seen_keys = set()
    for opp in opportunities:
        key = f"{title.lower()}|{target_company.lower()}"
        if key not in seen_keys:
            yield opp
```

### 6. Time Logging

Every major operation logs execution time:

```
[OpportunityMatcher]   Business context generated (3.24s)
[OpportunityMatcher]   Batch 1 (50 events)... (12.45s) found 2 opportunities
[OpportunityMatcher]     Cycle 1: Getting critic feedback...
[OpportunityMatcher]       Critic completed (8.67s)
[OpportunityMatcher]     Rating: 7.5/10 - Good opportunities, minor issues
[OpportunityMatcher]     Refining opportunities based on feedback...
[OpportunityMatcher]       Refinement completed (10.23s)
[OpportunityMatcher]   User processing completed in 45.67s
[OpportunityMatcher] Total execution time: 45.67s (0.76 minutes)
```

---

## Execution Flow Summary

```
START
  ↓
Load environment variables & config
  ↓
Connect to PostgreSQL database
  ↓
Initialize TokenTracker
  ↓
Fetch events (last 30 days) → List[Event]
Fetch users → List[User]
Fetch categories → dict
  ↓
FOR EACH USER:
  ↓
  Extract business context (AI: gpt-4o-mini) ~3s
  ↓
  FOR EACH BATCH of 50 events:
    ↓
    Generate opportunities (AI: gpt-5.1) ~12s
      ↓ Returns 0-2 opportunities
    ↓
    REFINEMENT LOOP (max 2 cycles):
      ↓
      Critic evaluation (AI: o3-mini) ~8s
        ↓ Returns rating 0-10 + feedback
      ↓
      IF rating < 9.0:
        ↓
        Refine with feedback (AI: gpt-4o-mini) ~10s
          ↓ Returns improved opportunities
      ↓
      Track best version
    ↓
    Save best opportunities to database
  ↓
  Log user processing time
  ↓
END FOR EACH USER
  ↓
Print total opportunities created
Print execution time
Print token usage & cost summary (per model + total)
  ↓
Close database connection
  ↓
END
```

---

## Example Run Output

```
[OpportunityMatcher] Script started at 2026-01-17 14:30:00 UTC
[OpportunityMatcher] Connected to database
[OpportunityMatcher] Loaded 1,234 events
[OpportunityMatcher] Loaded 15 categories

[OpportunityMatcher] Processing user: john@example.com
[OpportunityMatcher]   Business context generated (3.24s)
[OpportunityMatcher]   Existing opportunities: 5
[OpportunityMatcher]   Batch 1 (50 events)... (12.45s)
[OpportunityMatcher]     Cycle 1: Getting critic feedback...
[OpportunityMatcher]       Critic completed (8.67s)
[OpportunityMatcher]     Rating: 7.5/10 - Opportunities are good but need clearer execution details
[OpportunityMatcher]     Refining opportunities based on feedback...
[OpportunityMatcher]       Refinement completed (10.23s)
[OpportunityMatcher]     Cycle 2: Getting critic feedback...
[OpportunityMatcher]       Critic completed (8.12s)
[OpportunityMatcher]     Rating: 9.2/10 - Excellent opportunities, highly actionable
[OpportunityMatcher]     ✓ Target rating achieved!

[OpportunityMatcher]     Final: 2 opportunities (best rating: 9.2/10)
found 2 opportunities
[OpportunityMatcher]   Batch 2 (50 events)... (11.89s)
[OpportunityMatcher]     Cycle 1: Getting critic feedback...
[OpportunityMatcher]       Critic completed (7.45s)
[OpportunityMatcher]     Rating: 8.0/10 - Solid opportunities
[OpportunityMatcher]     Refining opportunities based on feedback...
[OpportunityMatcher]       Refinement completed (9.67s)
[OpportunityMatcher]     Cycle 2: Getting critic feedback...
[OpportunityMatcher]       Critic completed (7.23s)
[OpportunityMatcher]     Rating: 8.5/10 - Good quality
[OpportunityMatcher]     Max cycles reached, using best version (rating: 8.5)

[OpportunityMatcher]     Final: 2 opportunities (best rating: 8.5/10)
found 2 opportunities
[OpportunityMatcher]   Saved 4 new opportunities
[OpportunityMatcher]   User processing completed in 89.34s

[OpportunityMatcher] COMPLETE — Total opportunities created: 4
[OpportunityMatcher] Total execution time: 92.58s (1.54 minutes)

========================================================================
[TokenTracker] MODEL-WISE USAGE SUMMARY
========================================================================

Model: gpt-4o-mini
------------------------------------------------------------------------
  Input tokens:   67,234
  Output tokens:  18,456
  Total tokens:   85,690
  Estimated cost: $0.0211

Model: gpt-5.1
------------------------------------------------------------------------
  Input tokens:   234,567
  Output tokens:  45,678
  Total tokens:   280,245
  Estimated cost: $0.7500

Model: o3-mini
------------------------------------------------------------------------
  Input tokens:   123,456
  Output tokens:  34,567
  Total tokens:   158,023
  Estimated cost: $0.2878

========================================================================
[TokenTracker] TOTAL USAGE SUMMARY
========================================================================
  Total input tokens:   425,257
  Total output tokens:  98,701
  Grand total tokens:   523,958
  Total estimated cost: $1.0589
========================================================================
```

---

## Key Design Decisions

### 1. Maximum 2 Opportunities Per Batch

**Rationale**: Quality over quantity. Forces AI to be selective and only return truly exceptional opportunities.

### 2. Multi-Stage Refinement

**Rationale**: Initial generation often produces generic opportunities. Critic feedback + refinement dramatically improves quality.

### 3. Confidence Scoring (0.65-0.82 range)

**Rationale**: Prevents AI optimism. Most opportunities have uncertainties. >0.85 should be rare.

### 4. "What's Missing" Enrichment

**Rationale**: Makes opportunities actionable. User knows exactly what they need to execute (partnerships, technical work, approvals, etc.).

### 5. Existing Opportunities Context

**Rationale**: Prevents duplicates by showing AI what's already been generated for this user.

### 6. Per-Model Cost Tracking

**Rationale**: Enables cost optimization. Can identify expensive stages and switch models.

### 7. Adaptive Batch Sizing

**Rationale**: Handles token limit errors gracefully without manual intervention.

### 8. Strict Actionability Gate

**Rationale**: Filters out news/commentary that doesn't lead to concrete business actions.

---

## Future Enhancements

### Potential Improvements:

1. **Parallel User Processing**: Process multiple users concurrently
2. **Caching**: Cache business contexts and category embeddings
3. **Smart Batching**: Group similar events for better context
4. **Opportunity Scoring**: ML model for confidence prediction
5. **Feedback Learning**: Store critic ratings to improve future generations
6. **Web Scraping**: Enrich events with additional context from URLs
7. **Email Notifications**: Auto-send top opportunities to users
8. **API Endpoint**: Real-time opportunity generation on demand

---

## Troubleshooting

### Common Issues:

**1. "No pricing found for model: X"**

- Solution: Add model pricing to `TokenTracker.get_pricing()`

**2. Rate limit errors**

- Solution: Automatic retry with extracted wait time
- Alternative: Reduce `max_events_per_batch`

**3. "Request too large"**

- Solution: Automatic batch shrinking by 5 events
- Alternative: Reduce `max_output_tokens`

**4. Zero opportunities generated**

- Check: Are events relevant to user's business?
- Check: Is `min_confidence` too high? (default 0.70)
- Check: Review AI logs for DISCARD reasons

**5. Low critic ratings consistently**

- Solution: Adjust prompts to be more specific
- Solution: Add more context to user business descriptions
- Solution: Review category definitions

---

## Conclusion

OpportunityMatcher is a sophisticated AI pipeline that transforms raw event data into actionable business opportunities through:

1. **Intelligent filtering** (actionability gates)
2. **Personalization** (user business context)
3. **Quality assurance** (critic feedback loops)
4. **Cost optimization** (smart model selection + tracking)
5. **Scalability** (batch processing + adaptive sizing)

The system prioritizes **signal over noise**, ensuring users receive only elite, executable opportunities tailored to their specific business model.
