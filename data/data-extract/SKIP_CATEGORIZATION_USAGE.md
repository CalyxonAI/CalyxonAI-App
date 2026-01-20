# AI Pipeline - Skip Categorization Mode

## Overview

Modified `AI_pipeline_category.py` to support two modes:

### 1. Normal Mode (Default)

- Runs opportunity gate → categorization → enrichment
- Only enriches events flagged as opportunities with high confidence
- Outputs `opportunity_flag`, category predictions, and enrichment

### 2. Skip-Categorization Mode (`--skip-categorization`)

- **Skips**: Opportunity gate, categorization, opportunity flagging
- **Always runs**: AI enrichment for all events
- **Output**: Enrichment fields only (entities, tokens, chains, key_points, why_it_matters, recommended_action, contact_leads)
- **Summary**: Generated from enrichment key_points + why_it_matters

## Usage

### Skip-Categorization Mode (Enrichment Only)

```bash
python AI_pipeline_category.py --skip-categorization
```

**Input**: `Data/events_enriched.jsonl` (430 events with 15,000 char body text)  
**Output**: `Data/events_ai_enriched.jsonl` (all events enriched, no categories)

### With Custom Paths

```bash
python AI_pipeline_category.py \
    --skip-categorization \
    --input ../path/to/input.jsonl \
    --output ../path/to/output.jsonl
```

### Dry Run (Test without OpenAI)

```bash
python AI_pipeline_category.py --skip-categorization --dry-run
```

### Adjust Enrichment Parameters

```bash
python AI_pipeline_category.py \
    --skip-categorization \
    --model gpt-5.1 \
    --enrich-max-event-chars 2000 \
    --enrich-max-output-tokens 600
```

## Output Schema (Skip-Categorization Mode)

Each event in output will have:

```json
{
  "event_id": "...",
  "title": "...",
  "description": "...",
  "url": "...",
  "published_date": "...",
  "summary_text": "AI-generated summary from key_points + why_it_matters",
  "rss_summary_text": "Original RSS/preprocessed summary (preserved)",
  "opportunity_flag": "N/A",
  "ai_category": null,
  "ai_primary_category_id": null,
  "ai_secondary_category_ids": [],
  "ai_category_confidence": null,
  "ai_category_predictions": [],
  "ai_category_predictions_thresholded": [],
  "ai_enrichment": {
    "event_type": "announcement|partnership|funding|launch|regulatory|other",
    "entities": ["Bitcoin", "Ethereum", "Coinbase", ...],
    "tokens": ["BTC", "ETH", "SOL", ...],
    "chains": ["Ethereum", "Solana", "Polygon", ...],
    "key_points": [
      "Short bullet 1",
      "Short bullet 2",
      "Short bullet 3"
    ],
    "why_it_matters": [
      "Reason 1",
      "Reason 2"
    ],
    "recommended_action": "One sentence recommendation",
    "contact_leads": [
      {
        "name": "John Doe",
        "role": "CEO",
        "email": "john@example.com",
        "url": "https://linkedin.com/in/johndoe"
      }
    ],
    "confidence": 0.85,
    "skipped": false,
    "skipped_reason": null,
    "created_at": "2026-01-20T12:34:56Z",
    "model": "gpt-4.1-mini",
    "version": "enrich-v1-skip-cat",
    "min_confidence_gate": null,
    "max_event_chars": 1600,
    "max_output_tokens": 450
  }
}
```

## Cost Estimation

- **430 events** @ ~$0.0007 per event ≈ **$0.30 total**
- Uses `gpt-4.1-mini` by default (very cost-efficient)
- Enrichment call: ~1600 input chars + 450 output tokens

## Next Steps After Enrichment

1. Import enriched events to PostgreSQL database
2. Run `OpportunityMatcher_Model2.py` separately for opportunity finding
3. Use enrichment fields for filtering, analysis, and UI display

## Normal Mode (For Reference)

To use the original 3-stage pipeline (gate → categorization → enrichment):

```bash
python AI_pipeline_category.py
# Or explicitly:
python AI_pipeline_category.py --opportunity-min-confidence 0.70 --min-confidence 0.70
```
