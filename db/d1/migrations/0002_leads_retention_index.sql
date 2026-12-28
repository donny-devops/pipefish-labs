-- ==============================================================================
-- PipeFish Labs — lead retention support
-- Lead rows are a documented contact-data exception to the ZDR policy: they are
-- kept for LEADS_RETENTION_DAYS (default 90) and then deleted by the Worker's
-- scheduled handler (purgeExpiredLeads in src/leads.ts):
--   DELETE FROM leads WHERE created_at < ?1
-- This index keeps that range delete off a full table scan.
-- ==============================================================================

CREATE INDEX IF NOT EXISTS idx_leads_created_at ON leads (created_at);
