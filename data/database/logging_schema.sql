-- Comprehensive logging schema for OpportunityMatcher

-- Log each execution run
CREATE TABLE IF NOT EXISTS opportunity_runs (
    run_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    started_at TIMESTAMP DEFAULT NOW(),
    completed_at TIMESTAMP,
    user_email TEXT,
    model TEXT,
    total_batches INTEGER,
    total_opportunities_created INTEGER,
    total_input_tokens INTEGER,
    total_output_tokens INTEGER,
    total_cost DECIMAL(10, 4),
    status TEXT -- 'running', 'completed', 'failed'
);

-- Log each batch processing
CREATE TABLE IF NOT EXISTS opportunity_batches (
    batch_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    run_id UUID REFERENCES opportunity_runs(run_id),
    batch_number INTEGER,
    user_email TEXT,
    event_count INTEGER,
    started_at TIMESTAMP DEFAULT NOW(),
    completed_at TIMESTAMP,
    best_rating DECIMAL(3, 1),
    total_cycles INTEGER,
    final_opportunity_count INTEGER
);

-- Log each refinement cycle
CREATE TABLE IF NOT EXISTS opportunity_cycles (
    cycle_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    batch_id UUID REFERENCES opportunity_batches(batch_id),
    cycle_number INTEGER,
    stage TEXT, -- 'initial', 'critic', 'refinement'
    
    -- Prompt and response
    system_prompt TEXT,
    user_prompt TEXT,
    response_raw TEXT,
    
    -- Metadata
    model TEXT,
    temperature DECIMAL(3, 2),
    max_tokens INTEGER,
    input_tokens INTEGER,
    output_tokens INTEGER,
    
    -- For initial/refinement stages
    opportunities_generated JSONB,
    
    -- For critic stage
    rating DECIMAL(3, 1),
    overall_feedback TEXT,
    opportunity_feedback JSONB,
    
    created_at TIMESTAMP DEFAULT NOW()
);

-- Log all opportunities (including discarded ones)
CREATE TABLE IF NOT EXISTS opportunity_history (
    history_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    cycle_id UUID REFERENCES opportunity_cycles(cycle_id),
    batch_id UUID REFERENCES opportunity_batches(batch_id),
    
    -- Opportunity data
    opportunity_data JSONB,
    
    -- Status tracking
    status TEXT, -- 'generated', 'kept', 'reframed', 'discarded', 'saved'
    critic_feedback TEXT,
    corrected_confidence DECIMAL(4, 3),
    
    -- Final disposition
    was_saved BOOLEAN DEFAULT FALSE,
    final_opportunity_id UUID, -- Links to opportunities table if saved
    
    created_at TIMESTAMP DEFAULT NOW()
);

-- Indexes for common queries
CREATE INDEX IF NOT EXISTS idx_opportunity_runs_user ON opportunity_runs(user_email);
CREATE INDEX IF NOT EXISTS idx_opportunity_runs_started ON opportunity_runs(started_at);
CREATE INDEX IF NOT EXISTS idx_opportunity_batches_run ON opportunity_batches(run_id);
CREATE INDEX IF NOT EXISTS idx_opportunity_cycles_batch ON opportunity_cycles(batch_id);
CREATE INDEX IF NOT EXISTS idx_opportunity_history_cycle ON opportunity_history(cycle_id);
CREATE INDEX IF NOT EXISTS idx_opportunity_history_status ON opportunity_history(status);

-- View for analyzing refinement effectiveness
CREATE OR REPLACE VIEW refinement_analysis AS
SELECT 
    r.user_email,
    b.batch_number,
    b.total_cycles,
    b.best_rating,
    b.final_opportunity_count,
    COUNT(DISTINCT h.history_id) as total_opportunities_generated,
    COUNT(DISTINCT CASE WHEN h.was_saved THEN h.history_id END) as opportunities_saved,
    AVG(CASE WHEN c.stage = 'critic' THEN c.rating END) as avg_rating,
    MAX(CASE WHEN c.stage = 'critic' THEN c.rating END) as max_rating
FROM opportunity_runs r
JOIN opportunity_batches b ON r.run_id = b.run_id
JOIN opportunity_cycles c ON b.batch_id = c.batch_id
LEFT JOIN opportunity_history h ON c.cycle_id = h.cycle_id
GROUP BY r.user_email, b.batch_number, b.total_cycles, b.best_rating, b.final_opportunity_count;
