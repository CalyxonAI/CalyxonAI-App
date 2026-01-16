# OpportunityMatcher Logging System

## Setup

Run the SQL schema to create logging tables:

```bash
psql -U your_user -d calyxonai -f logging_schema.sql
```

## What Gets Logged

### 1. **opportunity_runs** - Each execution

- Run ID, timestamps, user, model
- Total batches, opportunities created
- Token usage and costs

### 2. **opportunity_batches** - Each batch of events

- Batch number, event count
- Best rating achieved, total cycles
- Final opportunity count

### 3. **opportunity_cycles** - Every AI call

- Full prompts (system + user)
- Complete responses (raw JSON)
- Token counts, temperature, model
- For critics: rating + feedback
- For generation: opportunities produced

### 4. **opportunity_history** - Every opportunity

- All generated opportunities (kept, reframed, discarded)
- Critic feedback per opportunity
- Corrected confidence scores
- Links to final saved opportunities

## Querying Your Data

### See all prompts and responses for a specific user:

```sql
SELECT
    c.cycle_number,
    c.stage,
    c.system_prompt,
    c.user_prompt,
    c.response_raw,
    c.rating
FROM opportunity_cycles c
JOIN opportunity_batches b ON c.batch_id = b.batch_id
WHERE b.user_email = 'cameron.j.guild@gmail.com'
ORDER BY c.created_at;
```

### Analyze refinement effectiveness:

```sql
SELECT * FROM refinement_analysis
WHERE user_email = 'cameron.j.guild@gmail.com';
```

### See all discarded opportunities:

```sql
SELECT
    opportunity_data->>'title' as title,
    status,
    critic_feedback
FROM opportunity_history
WHERE status = 'discarded'
ORDER BY created_at DESC;
```

### Cost analysis per user:

```sql
SELECT
    user_email,
    SUM(total_opportunities_created) as total_opps,
    SUM(total_cost) as total_cost,
    AVG(total_cost) as avg_cost_per_run
FROM opportunity_runs
WHERE status = 'completed'
GROUP BY user_email;
```

## Why Ratings Stay at 7-8

Looking at your logs, the critic AI is being **constructively critical but realistic**. The updated prompt now:

1. **Encourages 9-10 ratings** for genuinely strong opportunities
2. **More constructive** - focuses on improvement not just criticism
3. **Clearer guidelines** - "reward excellent work, don't artificially cap"

The issue was the old prompt said "Be a TOUGH critic" which made the AI overly conservative. The new prompt is fair but still honest.

### Expected Results After Update:

- Cycle 1: 7-8 (initial opportunities)
- Cycle 2: 8-9 (refined based on feedback)
- Cycle 3: 9+ (if opportunities are genuinely strong)

If you still get stuck at 8, it might mean:

- Opportunities need more specific execution details
- Business fit could be stronger
- Need more multi-source citations
- Consider adjusting `TARGET_RATING` to 8.5 instead of 9.0

## Storage Impact

Estimated DB size per run (4 users, 183 events):

- Runs: ~1 KB
- Batches: ~4 KB (4 users × 4 batches)
- Cycles: ~50 MB (prompts + responses are large)
- History: ~10 MB (all opportunities)

**Total: ~60 MB per full run**

Consider archiving old logs after 30-90 days if storage becomes an issue.
