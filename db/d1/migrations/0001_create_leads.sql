-- ==============================================================================
-- PipeFish Labs — Cloudflare D1 (SQLite) lead intake store
-- Binding: LEADS_DB (wrangler.jsonc) · Writer: src/leads.ts (POST /api/v1/leads)
--
-- Apply with:
--   npx wrangler d1 migrations apply pipefish-leads --remote
--
-- Values are validated and length-capped in the Worker before insert; the
-- CHECK constraints below are a second line of defence so a bad deploy cannot
-- write rows the triage tooling does not expect. No client IP or user agent is
-- stored (data minimisation).
-- ==============================================================================

CREATE TABLE IF NOT EXISTS leads (
  id          TEXT PRIMARY KEY CHECK (id GLOB 'pfl_lead_*' AND length(id) <= 64),
  created_at  TEXT NOT NULL,
  plan        TEXT NOT NULL CHECK (plan IN ('capture', 'capture-recover', 'operations', 'custom')),
  name        TEXT NOT NULL CHECK (length(name) BETWEEN 1 AND 120),
  email       TEXT NOT NULL CHECK (length(email) BETWEEN 3 AND 254 AND email = lower(email)),
  company     TEXT NOT NULL CHECK (length(company) BETWEEN 1 AND 160),
  phone       TEXT CHECK (phone IS NULL OR length(phone) <= 40),
  usecase     TEXT CHECK (usecase IS NULL OR length(usecase) <= 2000),
  source      TEXT CHECK (source IS NULL OR length(source) <= 200),
  status      TEXT NOT NULL DEFAULT 'new'
              CHECK (status IN ('new', 'contacted', 'qualified', 'disqualified', 'spam'))
) STRICT;

-- Triage queue: newest first, optionally filtered by status.
CREATE INDEX IF NOT EXISTS idx_leads_status_created_at ON leads (status, created_at DESC);

-- Duplicate / follow-up lookups by address.
CREATE INDEX IF NOT EXISTS idx_leads_email_created_at ON leads (email, created_at DESC);
