/**
 * PipeFish Labs — Lead intake for the fit-call booking drawer (POST /api/v1/leads).
 *
 * Request pipeline, in order:
 *   1. Origin allowlist for browser callers (same-origin is always allowed)
 *   2. Content-Type guard
 *   3. Per-IP rate limit (Cloudflare Rate Limiting binding)
 *   4. Body-size cap, JSON parse, schema validation (required fields, email
 *      format, length caps, control characters, plan allowlist)
 *   5. Per-address rate limit, keyed on a SHA-256 of the address
 *   6. Durable write to D1, then a plain-text notification to the team inbox
 *
 * Success (200 {status: "success", lead_id}) is returned only after the lead is
 * written to D1 or, when D1 is unavailable, after Resend has accepted the team
 * notification. Anything else is a non-2xx JSON error, and the drawer shows its
 * email fallback.
 *
 * The submitter is never emailed. An auto-confirmation to the submitted address
 * would let anyone use this endpoint to send mail to third parties; the drawer
 * shows the lead reference on screen instead.
 */

export interface D1PreparedStatementLike {
  bind(...values: unknown[]): D1PreparedStatementLike;
  run(): Promise<unknown>;
}

export interface D1DatabaseLike {
  prepare(query: string): D1PreparedStatementLike;
}

export interface RateLimiterLike {
  limit(options: { key: string }): Promise<{ success: boolean }>;
}

export interface WaitUntilContext {
  waitUntil(promise: Promise<unknown>): void;
}

export interface LeadEnv {
  /** D1 database holding the `leads` table (db/d1/migrations). */
  LEADS_DB?: D1DatabaseLike;
  /** Rate Limiting binding keyed by client IP. */
  LEADS_IP_RATE_LIMITER?: RateLimiterLike;
  /** Rate Limiting binding keyed by a SHA-256 of the submitted address. */
  LEADS_EMAIL_RATE_LIMITER?: RateLimiterLike;
  /** Worker secret, set with `wrangler secret put RESEND_API_KEY`. */
  RESEND_API_KEY?: string;
  /** Team inbox that receives lead notifications. */
  LEADS_NOTIFY_TO?: string;
  /** Verified Resend sender for lead notifications. */
  LEADS_NOTIFY_FROM?: string;
  /** Days a lead row is kept before the scheduled purge deletes it (1–365, default 90). */
  LEADS_RETENTION_DAYS?: string;
}

export interface LeadLogEntry {
  level: "info" | "warn" | "error";
  event: string;
  [field: string]: unknown;
}

export interface LeadIntakeDeps {
  fetch?: (input: string, init: RequestInit) => Promise<Response>;
  now?: () => Date;
  generateLeadId?: () => string;
  log?: (entry: LeadLogEntry) => void;
}

export interface LeadIntakeResult {
  status: number;
  body: Record<string, unknown>;
  headers: Record<string, string>;
}

export const LEAD_PLANS = Object.freeze({
  capture: "Capture",
  "capture-recover": "Capture + Recover",
  operations: "Operations",
  custom: "Custom",
} as const);

export type LeadPlan = keyof typeof LEAD_PLANS;

/** Maximum length of each accepted field, in Unicode code points after trimming. */
export const LEAD_FIELD_LIMITS = Object.freeze({
  name: 120,
  email: 254,
  company: 160,
  phone: 40,
  usecase: 2000,
  plan: 32,
  tier: 32,
  plan_name: 64,
  source: 200,
} as const);

export type LeadField = keyof typeof LEAD_FIELD_LIMITS;

export type LeadFieldError =
  | "required"
  | "invalid_type"
  | "too_long"
  | "invalid_characters"
  | "invalid_format"
  | "not_allowed"
  | "mismatch";

export interface ValidatedLead {
  name: string;
  email: string;
  company: string;
  phone: string | null;
  usecase: string | null;
  plan: LeadPlan;
  source: string | null;
}

export interface LeadRecord extends ValidatedLead {
  id: string;
  createdAt: string;
}

export type LeadValidationResult =
  | { ok: true; lead: ValidatedLead }
  | { ok: false; fields: Partial<Record<LeadField, LeadFieldError>> };

export const MAX_LEAD_BODY_BYTES = 16 * 1024;

export const ALLOWED_LEAD_ORIGINS: readonly string[] = Object.freeze([
  "https://pipefishlabs.io",
  "https://www.pipefishlabs.io",
]);

export const INSERT_LEAD_SQL =
  "INSERT INTO leads (id, created_at, plan, name, email, company, phone, usecase, source) " +
  "VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9)";

const RESEND_ENDPOINT = "https://api.resend.com/emails";
const NOTIFY_TIMEOUT_MS = 5000;
const RATE_LIMIT_RETRY_AFTER_SECONDS = "60";
const NO_STORE_HEADERS: Readonly<Record<string, string>> = Object.freeze({ "Cache-Control": "no-store" });

// C0 and C1 controls, DEL, line/paragraph separators, bidi embeddings/overrides/isolates.
const SINGLE_LINE_FORBIDDEN = /[\u0000-\u001F\u007F-\u009F\u2028\u2029\u202A-\u202E\u2066-\u2069]/;
// Same set, but free text keeps tab, LF and CR.
const MULTI_LINE_FORBIDDEN = /[\u0000-\u0008\u000B\u000C\u000E-\u001F\u007F-\u009F\u2028\u2029\u202A-\u202E\u2066-\u2069]/;
// Applied to the lower-cased address. The local part is dot-separated atoms (no leading,
// trailing or repeated dots); its 64-character cap is checked separately.
const EMAIL_PATTERN = /^[a-z0-9!#$%&'*+\/=?^_`{|}~-]+(?:\.[a-z0-9!#$%&'*+\/=?^_`{|}~-]+)*@(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$/;
// An optional "+" and an optional "(" before the first digit, so "(555) 010-2030" is accepted.
const PHONE_PATTERN = /^\+?\(?[0-9][0-9 ().-]*(?:\s*(?:x|ext\.?)\s*[0-9]{1,6})?$/i;
const PHONE_EXTENSION = /\s*(?:x|ext\.?)\s*[0-9]{1,6}$/i;
const SOURCE_PATTERN = /^\/[A-Za-z0-9._~!$&'()*+,;=:@%\/-]*$/;

export function isLeadPlan(value: string): value is LeadPlan {
  return Object.prototype.hasOwnProperty.call(LEAD_PLANS, value);
}

function codePointLength(value: string): number {
  let count = 0;
  for (const _ of value) count++;
  return count;
}

function readField(
  input: Record<string, unknown>,
  field: LeadField,
  fields: Partial<Record<LeadField, LeadFieldError>>,
): string | undefined {
  const raw = input[field];
  if (raw === undefined || raw === null) return undefined;
  if (typeof raw !== "string") {
    fields[field] = "invalid_type";
    return undefined;
  }
  const value = raw.normalize("NFC").trim();
  if (value === "") return undefined;
  if (codePointLength(value) > LEAD_FIELD_LIMITS[field]) {
    fields[field] = "too_long";
    return undefined;
  }
  const forbidden = field === "usecase" ? MULTI_LINE_FORBIDDEN : SINGLE_LINE_FORBIDDEN;
  if (forbidden.test(value)) {
    fields[field] = "invalid_characters";
    return undefined;
  }
  return value;
}

function isValidPhone(value: string): boolean {
  if (!PHONE_PATTERN.test(value)) return false;
  const digits = value.replace(PHONE_EXTENSION, "").replace(/[^0-9]/g, "").length;
  return digits >= 7 && digits <= 15;
}

/**
 * Validates a parsed lead payload. Unknown keys are ignored; every known key is
 * type-checked and length-capped. `plan_name` is checked but never stored: the
 * display name is derived from the plan key on the server.
 */
export function validateLeadPayload(input: Record<string, unknown>): LeadValidationResult {
  const fields: Partial<Record<LeadField, LeadFieldError>> = {};

  const name = readField(input, "name", fields);
  const emailRaw = readField(input, "email", fields);
  const company = readField(input, "company", fields);
  const phone = readField(input, "phone", fields);
  const usecase = readField(input, "usecase", fields);
  const planRaw = readField(input, "plan", fields);
  const tierRaw = readField(input, "tier", fields);
  readField(input, "plan_name", fields);
  const sourceRaw = readField(input, "source", fields);

  for (const [field, value] of [["name", name], ["email", emailRaw], ["company", company]] as const) {
    if (value === undefined && fields[field] === undefined) fields[field] = "required";
  }

  let email: string | undefined;
  if (emailRaw !== undefined) {
    const lowered = emailRaw.toLowerCase();
    if (EMAIL_PATTERN.test(lowered) && lowered.lastIndexOf("@") <= 64) {
      email = lowered;
    } else {
      fields.email = "invalid_format";
    }
  }

  if (phone !== undefined && !isValidPhone(phone)) fields.phone = "invalid_format";

  let plan: LeadPlan | undefined;
  const planKey = (planRaw ?? tierRaw)?.toLowerCase();
  if (planKey === undefined) {
    if (fields.plan === undefined && fields.tier === undefined) fields.plan = "required";
  } else if (!isLeadPlan(planKey)) {
    fields[planRaw !== undefined ? "plan" : "tier"] = "not_allowed";
  } else if (planRaw !== undefined && tierRaw !== undefined && tierRaw.toLowerCase() !== planKey) {
    fields.tier = "mismatch";
  } else {
    plan = planKey;
  }

  // `source` is attribution metadata: anything that is not a plain path is dropped, not rejected.
  const source = sourceRaw !== undefined && SOURCE_PATTERN.test(sourceRaw) ? sourceRaw : null;

  if (Object.keys(fields).length > 0 || !name || !email || !company || !plan) {
    return { ok: false, fields };
  }
  return {
    ok: true,
    lead: { name, email, company, phone: phone ?? null, usecase: usecase ?? null, plan, source },
  };
}

/**
 * Browser callers must come from the site itself. Requests without an Origin
 * header (non-browser clients) are allowed through to the rate limits and
 * validation, since CORS cannot constrain them anyway.
 */
export function isAllowedOrigin(origin: string | null, requestOrigin: string): boolean {
  if (origin === null) return true;
  return origin === requestOrigin || ALLOWED_LEAD_ORIGINS.includes(origin);
}

export function generateLeadId(): string {
  const bytes = new Uint8Array(10);
  crypto.getRandomValues(bytes);
  return `pfl_lead_${Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("")}`;
}

export async function sha256Hex(value: string): Promise<string> {
  const digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(value));
  return Array.from(new Uint8Array(digest), (b) => b.toString(16).padStart(2, "0")).join("");
}

/**
 * Builds the internal team notification. It is plain text only (no `html`
 * part), so submitted values are never interpreted as markup, and the subject
 * carries only server-derived values.
 */
export function buildTeamNotification(
  config: { to: string; from: string },
  record: LeadRecord,
): { from: string; to: string[]; reply_to: string; subject: string; text: string } {
  const planName = LEAD_PLANS[record.plan];
  const text = [
    "New fit-call request from the booking drawer.",
    "",
    `Lead ID:  ${record.id}`,
    `Received: ${record.createdAt}`,
    `Plan:     ${planName} (${record.plan})`,
    `Source:   ${record.source ?? "unknown"}`,
    "",
    "Submitted details (unverified user input):",
    `Name:     ${record.name}`,
    `Email:    ${record.email}`,
    `Company:  ${record.company}`,
    `Phone:    ${record.phone ?? "not provided"}`,
    "",
    "Use case:",
    record.usecase ?? "not provided",
  ].join("\n");

  return {
    from: config.from,
    to: [config.to],
    reply_to: record.email,
    subject: `New fit-call request: ${planName} (${record.id})`,
    text,
  };
}

function consoleLog(entry: LeadLogEntry): void {
  const line = JSON.stringify({ component: "lead_intake", ...entry });
  if (entry.level === "error") console.error(line);
  else if (entry.level === "warn") console.warn(line);
  else console.log(line);
}

function errorSummary(err: unknown): string {
  if (err instanceof Error) return `${err.name}: ${err.message}`.slice(0, 200);
  return "non-Error thrown";
}

function failure(
  status: number,
  error: string,
  message: string,
  extraHeaders: Record<string, string> = {},
): LeadIntakeResult {
  return { status, body: { status: "error", error, message }, headers: { ...NO_STORE_HEADERS, ...extraHeaders } };
}

async function readBodyWithLimit(request: Request, maxBytes: number): Promise<string | null> {
  const declared = request.headers.get("Content-Length");
  if (declared !== null && Number(declared) > maxBytes) return null;
  if (request.body === null) return "";

  const reader = request.body.getReader();
  const chunks: Uint8Array[] = [];
  let total = 0;
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    total += value.byteLength;
    if (total > maxBytes) {
      await reader.cancel().catch(() => undefined);
      return null;
    }
    chunks.push(value);
  }

  const bytes = new Uint8Array(total);
  let offset = 0;
  for (const chunk of chunks) {
    bytes.set(chunk, offset);
    offset += chunk.byteLength;
  }
  return new TextDecoder("utf-8", { fatal: true }).decode(bytes);
}

async function withinRateLimit(
  limiter: RateLimiterLike | undefined,
  key: string,
  scope: "ip" | "email",
  log: (entry: LeadLogEntry) => void,
): Promise<boolean> {
  if (!limiter) {
    log({ level: "warn", event: "lead_rate_limit_unavailable", scope, reason: "binding not configured" });
    return true;
  }
  try {
    const { success } = await limiter.limit({ key });
    return success;
  } catch (err) {
    // Fail open: an outage of the limiter must not drop real leads. Volume
    // abuse is still bounded by the other limiter and by validation.
    log({ level: "error", event: "lead_rate_limit_unavailable", scope, error: errorSummary(err) });
    return true;
  }
}

function rateLimited(scope: "ip" | "email", log: (entry: LeadLogEntry) => void): LeadIntakeResult {
  log({ level: "warn", event: "lead_rejected", reason: "rate_limited", scope });
  return failure(429, "rate_limited", "Too many requests. Please wait a minute and try again.", {
    "Retry-After": RATE_LIMIT_RETRY_AFTER_SECONDS,
  });
}

async function storeLead(
  db: D1DatabaseLike | undefined,
  record: LeadRecord,
  log: (entry: LeadLogEntry) => void,
): Promise<boolean> {
  if (!db) {
    log({ level: "warn", event: "lead_store_skipped", lead_id: record.id, reason: "LEADS_DB binding not configured" });
    return false;
  }
  try {
    await db
      .prepare(INSERT_LEAD_SQL)
      .bind(
        record.id,
        record.createdAt,
        record.plan,
        record.name,
        record.email,
        record.company,
        record.phone,
        record.usecase,
        record.source,
      )
      .run();
    return true;
  } catch (err) {
    log({ level: "error", event: "lead_store_failed", lead_id: record.id, error: errorSummary(err) });
    return false;
  }
}

interface NotifyConfig {
  apiKey: string;
  to: string;
  from: string;
}

function notifyConfig(env: LeadEnv): NotifyConfig | null {
  const apiKey = env.RESEND_API_KEY?.trim();
  const to = env.LEADS_NOTIFY_TO?.trim();
  const from = env.LEADS_NOTIFY_FROM?.trim();
  return apiKey && to && from ? { apiKey, to, from } : null;
}

async function notifyTeam(
  config: NotifyConfig,
  record: LeadRecord,
  fetchImpl: (input: string, init: RequestInit) => Promise<Response>,
  log: (entry: LeadLogEntry) => void,
): Promise<boolean> {
  try {
    const res = await fetchImpl(RESEND_ENDPOINT, {
      method: "POST",
      headers: {
        Authorization: `Bearer ${config.apiKey}`,
        "Content-Type": "application/json",
        "Idempotency-Key": record.id,
      },
      body: JSON.stringify(buildTeamNotification(config, record)),
      signal: AbortSignal.timeout(NOTIFY_TIMEOUT_MS),
    });
    if (!res.ok) {
      log({ level: "error", event: "lead_notify_failed", lead_id: record.id, http_status: res.status });
      return false;
    }
    return true;
  } catch (err) {
    log({ level: "error", event: "lead_notify_failed", lead_id: record.id, error: errorSummary(err) });
    return false;
  }
}

export async function handleLeadIntake(
  request: Request,
  env: LeadEnv,
  ctx: WaitUntilContext,
  deps: LeadIntakeDeps = {},
): Promise<LeadIntakeResult> {
  const log = deps.log ?? consoleLog;
  const fetchImpl = deps.fetch ?? ((input: string, init: RequestInit) => fetch(input, init));

  if (!isAllowedOrigin(request.headers.get("Origin"), new URL(request.url).origin)) {
    log({ level: "warn", event: "lead_rejected", reason: "origin_not_allowed" });
    return failure(403, "origin_not_allowed", "Requests from this origin are not accepted.");
  }

  const mediaType = (request.headers.get("Content-Type") ?? "").split(";", 1)[0].trim().toLowerCase();
  if (mediaType !== "application/json") {
    return failure(415, "unsupported_media_type", "Content-Type must be application/json.");
  }

  const clientIp = request.headers.get("CF-Connecting-IP") ?? "unknown";
  if (!(await withinRateLimit(env.LEADS_IP_RATE_LIMITER, `ip:${clientIp}`, "ip", log))) {
    return rateLimited("ip", log);
  }

  let rawBody: string | null;
  try {
    rawBody = await readBodyWithLimit(request, MAX_LEAD_BODY_BYTES);
  } catch {
    return failure(400, "invalid_json", "Request body must be valid UTF-8 JSON.");
  }
  if (rawBody === null) {
    return failure(413, "payload_too_large", `Request body must not exceed ${MAX_LEAD_BODY_BYTES} bytes.`);
  }

  let parsed: unknown;
  try {
    parsed = JSON.parse(rawBody);
  } catch {
    return failure(400, "invalid_json", "Request body must be valid UTF-8 JSON.");
  }
  if (typeof parsed !== "object" || parsed === null || Array.isArray(parsed)) {
    return failure(400, "invalid_payload", "Request body must be a JSON object.");
  }

  const validation = validateLeadPayload(parsed as Record<string, unknown>);
  if (!validation.ok) {
    log({ level: "warn", event: "lead_rejected", reason: "validation_failed", fields: validation.fields });
    return {
      status: 400,
      body: {
        status: "error",
        error: "validation_failed",
        message: "One or more fields are missing or invalid.",
        fields: validation.fields,
      },
      headers: { ...NO_STORE_HEADERS },
    };
  }
  const lead = validation.lead;

  const emailKey = `email:${await sha256Hex(lead.email)}`;
  if (!(await withinRateLimit(env.LEADS_EMAIL_RATE_LIMITER, emailKey, "email", log))) {
    return rateLimited("email", log);
  }

  const record: LeadRecord = {
    ...lead,
    id: (deps.generateLeadId ?? generateLeadId)(),
    createdAt: (deps.now ?? (() => new Date()))().toISOString(),
  };

  const stored = await storeLead(env.LEADS_DB, record, log);

  let forwarded = false;
  const notify = notifyConfig(env);
  if (notify) {
    const sending = notifyTeam(notify, record, fetchImpl, log);
    if (stored) {
      // D1 is the system of record; the notification must not delay or fail the response.
      ctx.waitUntil(sending);
    } else {
      // D1 is unavailable, so the notification is the only durable copy: wait for it.
      forwarded = await sending;
    }
  } else {
    log({ level: "warn", event: "lead_notify_skipped", lead_id: record.id, reason: "notification not configured" });
  }

  if (!stored && !forwarded) {
    log({
      level: "error",
      event: "lead_not_recorded",
      lead_id: record.id,
      d1_configured: Boolean(env.LEADS_DB),
      notify_configured: Boolean(notify),
    });
    return failure(503, "lead_intake_unavailable", "The request could not be recorded. Please try again later.");
  }

  log({
    level: "info",
    event: "lead_accepted",
    lead_id: record.id,
    plan: record.plan,
    // `source` is request-controlled (a path can carry an address), so it is stored but never logged.
    stored,
    forwarded,
  });
  return {
    status: 200,
    body: { status: "success", lead_id: record.id, plan: record.plan },
    headers: { ...NO_STORE_HEADERS },
  };
}

// ------------------------------------------------------------------------------
// Retention: lead rows are a documented contact-data exception to ZDR. They are
// kept only long enough to reply, then deleted by the Worker's scheduled handler.
// ------------------------------------------------------------------------------

export const LEAD_RETENTION_DAYS_DEFAULT = 90;
export const LEAD_RETENTION_DAYS_MAX = 365;
// created_at is an ISO-8601 UTC string, so lexical order is chronological.
// Served by idx_leads_created_at (db/d1/migrations/0002_leads_retention_index.sql).
export const PURGE_EXPIRED_LEADS_SQL = "DELETE FROM leads WHERE created_at < ?1";

export interface LeadPurgeResult {
  cutoff: string;
  retentionDays: number;
  /** Rows deleted, or null when the D1 result did not report a count. */
  purged: number | null;
}

/** Parses LEADS_RETENTION_DAYS; anything other than an integer in 1–365 falls back to the default. */
export function leadRetentionDays(env: Pick<LeadEnv, "LEADS_RETENTION_DAYS">): number {
  const raw = env.LEADS_RETENTION_DAYS?.trim();
  if (!raw || !/^[0-9]{1,3}$/.test(raw)) return LEAD_RETENTION_DAYS_DEFAULT;
  const days = Number(raw);
  return days >= 1 && days <= LEAD_RETENTION_DAYS_MAX ? days : LEAD_RETENTION_DAYS_DEFAULT;
}

function changedRows(result: unknown): number | null {
  if (typeof result !== "object" || result === null) return null;
  const meta = (result as { meta?: unknown }).meta;
  if (typeof meta !== "object" || meta === null) return null;
  const changes = (meta as { changes?: unknown }).changes;
  return typeof changes === "number" && Number.isFinite(changes) ? changes : null;
}

/**
 * Deletes leads older than the retention window. Returns null when no D1 binding is
 * configured. A D1 failure is logged and rethrown so the cron run is marked failed.
 */
export async function purgeExpiredLeads(
  env: LeadEnv,
  deps: Pick<LeadIntakeDeps, "now" | "log"> = {},
): Promise<LeadPurgeResult | null> {
  const log = deps.log ?? consoleLog;
  if (!env.LEADS_DB) {
    log({ level: "warn", event: "lead_purge_skipped", reason: "LEADS_DB binding not configured" });
    return null;
  }
  const retentionDays = leadRetentionDays(env);
  const now = (deps.now ?? (() => new Date()))();
  const cutoff = new Date(now.getTime() - retentionDays * 86_400_000).toISOString();
  try {
    const result = await env.LEADS_DB.prepare(PURGE_EXPIRED_LEADS_SQL).bind(cutoff).run();
    const purged = changedRows(result);
    log({ level: "info", event: "lead_purge_completed", retention_days: retentionDays, cutoff, purged });
    return { cutoff, retentionDays, purged };
  } catch (err) {
    log({
      level: "error",
      event: "lead_purge_failed",
      retention_days: retentionDays,
      cutoff,
      error: err instanceof Error ? err.message.slice(0, 200) : "unknown",
    });
    throw err;
  }
}
