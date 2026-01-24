-- Migration for opportunities_events_centric
-- Removes deprecated for_email and adds event_url (pipe-separated URLs)

ALTER TABLE opportunities_events_centric
    DROP COLUMN IF EXISTS for_email;

ALTER TABLE opportunities_events_centric
    ADD COLUMN IF NOT EXISTS event_url TEXT;
