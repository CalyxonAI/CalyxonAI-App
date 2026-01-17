# OpportunityMatcher — End-to-End Documentation

## What This System Does (In Simple Terms)

**OpportunityMatcher** is an AI-powered system that:

> **Reads recent Web3 news & events → understands each user’s business → identifies real, actionable partnership or business opportunities → critically reviews them → saves only high-quality opportunities.**

It is **not** a news summarizer.  
It is **not** generic strategy advice.

It is designed to deliver **elite, executable business opportunities** that a founder or operator could realistically act on **within 3–12 months**.

---

## High-Level Pipeline (Bird’s Eye View)

Database Events (News)
↓
User Business Understanding (AI)
↓
Opportunity Generation (AI)
↓
Critic Review & Scoring (AI)
↓
Opportunity Refinement (AI)
↓
Final Deduplication & Filtering
↓
Saved to Database
↓
Cost & Token Tracking

yaml
Copy code

---

## Core Design Principles

- Actionability over ideas
- Business realism over hype
- Quality over quantity
- Harsh criticism beats false optimism
- Repeatable, auditable outputs

---

## Step-by-Step Pipeline Explanation

---

## 1️⃣ Event Ingestion (What’s happening in the world?)

### Source

Events are pulled from the database table:

final_events

yaml
Copy code

Each event includes:

- Title
- Summary
- Full description
- Publication date
- Source
- URL

### Time Window

Only events from the **last N days** (default: 30) are considered.

### Why This Matters

This ensures:

- Opportunities are timely
- No outdated or irrelevant news
- Decisions are based on current market signals

---

## 2️⃣ User Business Understanding (AI-Generated)

### Goal

Before suggesting opportunities, the system must **truly understand the user’s business**.

### AI Model Used

gpt-4o-mini

yaml
Copy code

### Input

- User name
- Email
- Business description
- Interested categories

### AI Extracts

A **structured business context**, including:

- What the user sells
- Who they sell to
- How they make money
- What opportunities fit
- What opportunities do NOT fit

### Why This Matters

This prevents:

- Irrelevant opportunities
- Cross-sector nonsense
- “Sounds cool but useless” ideas

> This context becomes the **lens** through which all opportunities are judged.

---

## 3️⃣ Batch Processing of Events

Events are processed in **small batches** (default: 50).

If a batch is too large for the AI:

- The batch automatically shrinks
- Retries occur with smaller batches
- Ensures reliability even at scale

---

## 4️⃣ Opportunity Generation (Primary AI Brain)

### AI Model Used

gpt-5.1

markdown
Copy code

### What the AI Is Asked to Do

The AI must identify **REAL business opportunities**, not insights.

Each opportunity must:

- Be executable in **3–12 months**
- Have a clear next action
- Involve:
  - Partnerships
  - Integrations
  - BD outreach
  - Monetizable services
  - Investment / acquisition

### Hard Filters (Auto-Discard)

The AI is explicitly told to discard:

- Generic “partner with X” ideas
- Trend commentary
- Price / trading signals
- Vague growth advice
- “Integrate with everyone” strategies
- Opportunities without a reachable counter-party

### Output (Strict JSON)

Each opportunity includes:

- Title
- Summary
- Why it makes money
- Who to contact
- Outreach angle
- Categories
- Confidence score (0–1)
- Target company
- Supporting event IDs

### Quantity Rule

- Maximum 2 opportunities
- Zero is acceptable if nothing is good enough

---

## 5️⃣ Existing Opportunity Awareness (No Repeats)

Before generating new opportunities, the AI is shown:

- All previously saved opportunities for that user

This ensures:

- No duplication
- No re-phrased repeats
- Continuous discovery, not noise

---

## 6️⃣ Critic AI Review (The Harsh Business Owner)

### AI Model Used

o3-mini

markdown
Copy code

### Role

The critic pretends to be the business owner.

Not a consultant.  
Not a cheerleader.  
A skeptical operator.

### What the Critic Does

For each opportunity:

- **KEEP** → Strong & actionable
- **REFRAME** → Good idea, poor execution
- **DISCARD** → Unrealistic, vague, wrong fit

It also:

- Corrects inflated confidence scores
- Penalizes generic strategies
- Flags unreachable counterparties
- Detects overlaps & duplicates

### Overall Output

- Overall rating (0–10)
- Summary feedback
- Per-opportunity verdicts

---

## 7️⃣ Opportunity Refinement Loop (Quality Control)

If the critic rating is below target:

- Opportunities are refined
- Weak ones are replaced
- Reframed versions are improved

### AI Model Used

gpt-4o-mini

yaml
Copy code

### Rules

- Max 2 refinement cycles
- Max 2 final opportunities
- Confidence must be believable (mostly 0.65–0.82)

### Result

Only the best version survives.

---

## 8️⃣ Final Filtering & Saving

Before saving:

- Confidence must exceed minimum threshold (default: 0.70)
- Opportunities are converted into database objects
- Sources are attached for transparency

Saved into:
opportunities table

yaml
Copy code

---

## 9️⃣ Token & Cost Tracking (Full Transparency)

### What’s Tracked

For each model:

- Input tokens
- Output tokens
- Estimated USD cost

### Output

At the end of the run, the system prints:

- Per-model usage summary
- Total cost summary

This allows:

- Budget control
- Model optimization
- Client-level cost attribution

---

## AI Models & Responsibilities

| Task                   | Model       | Why                             |
| ---------------------- | ----------- | ------------------------------- |
| Business understanding | gpt-4o-mini | Cheap, consistent summarization |
| Opportunity generation | gpt-5.1     | Strong reasoning & synthesis    |
| Critic review          | o3-mini     | Sharp, logical, ruthless        |
| Refinement             | gpt-4o-mini | Cost-efficient rewriting        |

---

## What Makes This System Different

- Not generic strategy
- Not idea dumping
- Not news summarization
- Not hype-driven

This system delivers:

> **“If I were running this business, this is what I would actually do next.”**

---

## Final Outcome for the Client

Each client receives:

- 0–2 elite opportunities
- Clear next steps
- Real counterparties
- Honest confidence scores
- No fluff, no noise
