-- Latest table structure for opportunities_events_centric
-- Updated: remove for_email, add event_url (pipe-separated URLs)

CREATE TABLE IF NOT EXISTS opportunities_events_centric (
    opportunity_id UUID PRIMARY KEY,
    title TEXT NOT NULL,
    summary TEXT,
    reason TEXT,
    who_to_contact TEXT,
    suggested_outreach_angle TEXT,
    categories TEXT[],
    time_found TIMESTAMPTZ,
    confidence NUMERIC(6,4),
    tags TEXT[],
    target_company TEXT,
    sources TEXT[],
    event_ids TEXT,
    event_titles TEXT,
    event_url TEXT
);
