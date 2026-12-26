/**
 * PipeFish Labs: lead intake handler (src/leads.ts, POST /api/v1/leads).
 *
 * Loads the Worker's TypeScript directly through Node's type stripping
 * (Node >= 22.18) and runs it against an in-memory D1 stand-in backed by
 * node:sqlite and the real migration in db/d1/migrations, so the INSERT and
 * the schema's CHECK constraints are exercised, not mocked.
 * Runner: node:test / node:assert
 */

import { test, describe } from 'node:test';
import assert from 'node:assert/strict';
import crypto from 'node:crypto';
import fs from 'node:fs';
import path from 'node:path';
import { DatabaseSync } from 'node:sqlite';
import { fileURLToPath, pathToFileURL } from 'node:url';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const MIGRATIONS_DIR = path.join(ROOT, 'db', 'd1', 'migrations');
// Every migration, in order, as wrangler applies them.
const MIGRATION = fs.readdirSync(MIGRATIONS_DIR).filter((f) => f.endsWith('.sql')).sort()
  .map((f) => fs.readFileSync(path.join(MIGRATIONS_DIR, f), 'utf-8')).join('\n');

const leads = await import(pathToFileURL(path.join(ROOT, 'src', 'leads.ts')).href);
const worker = (await import(pathToFileURL(path.join(ROOT, 'src', 'index.ts')).href)).default;

const TEAM_INBOX = 'team-inbox@pipefishlabs.test';
const NOTIFY_ENV = Object.freeze({
  RESEND_API_KEY: 'test-resend-key-not-real',
  LEADS_NOTIFY_TO: TEAM_INBOX,
  LEADS_NOTIFY_FROM: 'PipeFish Labs Leads <leads@pipefishlabs.test>',
});
const FIXED_NOW = '2026-12-26T12:00:00.000Z';

// Shape the booking drawer (assets/pfl-booking.js) sends.
const VALID = Object.freeze({
  name: 'Jane Doe',
  email: 'Jane@Example.com',
  company: 'Acme Home Services',
  phone: '+1 (555) 010-2030',
  usecase: 'Missed calls after hours',
  plan: 'capture-recover',
  plan_name: 'Capture + Recover',
  tier: 'capture-recover',
  source: '/services-solutions/',
});

function createD1({ failWith } = {}) {
  const sqlite = new DatabaseSync(':memory:');
  sqlite.exec(MIGRATION);
  return {
    rows: () => sqlite.prepare('SELECT * FROM leads ORDER BY created_at, id').all().map((row) => ({ ...row })),
    prepare(query) {
      return {
        bind(...values) {
          if (values.some((value) => value === undefined)) {
            throw new TypeError("D1_TYPE_ERROR: Type 'undefined' not supported");
          }
          return {
            async run() {
              if (failWith) throw failWith;
              const info = sqlite.prepare(query).run(...values);
              return { success: true, meta: { changes: Number(info.changes) } };
            },
          };
        },
      };
    },
  };
}

function createLimiter({ allow = true, throws } = {}) {
  const keys = [];
  return {
    keys,
    async limit({ key }) {
      keys.push(key);
      if (throws) throw throws;
      return { success: allow };
    },
  };
}

function createResend({ status = 200, reject } = {}) {
  const calls = [];
  return {
    calls,
    fetch: async (url, init) => {
      calls.push({ url, init, body: JSON.parse(init.body) });
      if (reject) throw reject;
      return new Response(JSON.stringify({ id: 'email_test' }), { status });
    },
  };
}

function createCtx() {
  const pending = [];
  return {
    pending,
    waitUntil(promise) { pending.push(promise); },
    passThroughOnException() {},
    settle: () => Promise.all(pending),
  };
}

function leadRequest(body, {
  origin = 'https://pipefishlabs.io',
  url = 'https://pipefishlabs.io/api/v1/leads',
  contentType = 'application/json',
  ip = '203.0.113.7',
  raw,
} = {}) {
  const headers = { 'CF-Connecting-IP': ip };
  if (contentType) headers['Content-Type'] = contentType;
  if (origin) headers.Origin = origin;
  return new Request(url, { method: 'POST', headers, body: raw ?? JSON.stringify(body) });
}

function setup({
  d1 = true,
  d1Error,
  notify = false,
  resend = {},
  ipAllow = true,
  emailAllow = true,
  limiterError,
  generateLeadId,
} = {}) {
  const db = d1 ? createD1({ failWith: d1Error }) : undefined;
  const mail = createResend(resend);
  const ipLimiter = createLimiter({ allow: ipAllow, throws: limiterError });
  const emailLimiter = createLimiter({ allow: emailAllow, throws: limiterError });
  const env = {
    LEADS_DB: db,
    LEADS_IP_RATE_LIMITER: ipLimiter,
    LEADS_EMAIL_RATE_LIMITER: emailLimiter,
    ...(notify ? NOTIFY_ENV : {}),
  };
  const ctx = createCtx();
  const logs = [];
  let sequence = 0;
  const deps = {
    fetch: mail.fetch,
    log: (entry) => logs.push(entry),
    now: () => new Date(FIXED_NOW),
    generateLeadId: generateLeadId ?? (() => `pfl_lead_${String(++sequence).padStart(20, '0')}`),
  };
  const call = (body, requestOptions) => leads.handleLeadIntake(leadRequest(body, requestOptions), env, ctx, deps);
  return { env, db, mail, ipLimiter, emailLimiter, ctx, logs, call };
}

function assertRejected(result, status, error) {
  assert.equal(result.status, status);
  assert.equal(result.body.status, 'error');
  assert.equal(result.body.error, error);
  assert.equal('lead_id' in result.body, false, 'a rejected request must not carry a lead_id');
  assert.equal(result.headers['Cache-Control'], 'no-store');
}

const sha256 = (value) => crypto.createHash('sha256').update(value).digest('hex');

describe('Lead intake: success path', () => {
  test('stores the lead in D1, then returns the stored lead_id', async () => {
    const { db, call } = setup();
    const result = await call(VALID);

    assert.equal(result.status, 200);
    assert.deepEqual(result.body, { status: 'success', lead_id: 'pfl_lead_00000000000000000001', plan: 'capture-recover' });
    assert.equal(result.headers['Cache-Control'], 'no-store');

    const rows = db.rows();
    assert.equal(rows.length, 1);
    assert.deepEqual(rows[0], {
      id: result.body.lead_id,
      created_at: FIXED_NOW,
      plan: 'capture-recover',
      name: 'Jane Doe',
      email: 'jane@example.com',
      company: 'Acme Home Services',
      phone: '+1 (555) 010-2030',
      usecase: 'Missed calls after hours',
      source: '/services-solutions/',
      status: 'new',
    });
  });

  test('stores blank optional fields as NULL and drops a source that is not a path', async () => {
    const { db, call } = setup();
    const result = await call({ ...VALID, phone: '', usecase: '   ', source: 'https://evil.example/x' });
    assert.equal(result.status, 200);
    const [row] = db.rows();
    assert.equal(row.phone, null);
    assert.equal(row.usecase, null);
    assert.equal(row.source, null);
  });

  test('ignores unknown and legacy keys such as price and ops', async () => {
    const { db, call } = setup();
    const result = await call({ ...VALID, price: 1, ops: 3000, is_admin: true });
    assert.equal(result.status, 200);
    assert.equal(db.rows().length, 1);
  });

  test('counts lengths in code points, so the cap is the same for any script', async () => {
    const { call } = setup();
    assert.equal((await call({ ...VALID, name: '\u{1F600}'.repeat(120) })).status, 200);
    const over = await call({ ...VALID, name: '\u{1F600}'.repeat(121) });
    assertRejected(over, 400, 'validation_failed');
    assert.deepEqual(over.body.fields, { name: 'too_long' });
  });

  test('generateLeadId returns unique pfl_lead_ ids with 80 random bits', () => {
    const ids = new Set(Array.from({ length: 2000 }, () => leads.generateLeadId()));
    assert.equal(ids.size, 2000);
    for (const id of ids) assert.match(id, /^pfl_lead_[0-9a-f]{20}$/);
  });
});

describe('Lead intake: team notification is plain text', () => {
  const MARKUP = Object.freeze({
    name: '<script>alert(1)</script>',
    email: 'Victim@Third-Party.example',
    company: '<img src=x onerror=alert(2)> & "Co" \'Ltd\'',
    usecase: '</pre><a href="https://evil.example">click</a>\nline two',
    plan: 'operations',
    plan_name: '<b>Free forever</b>',
  });

  test('sends only a text part, to the team inbox, never to the submitted address', async () => {
    const { mail, ctx, call } = setup({ notify: true });
    const result = await call(MARKUP);
    assert.equal(result.status, 200);

    assert.equal(ctx.pending.length, 1, 'notification runs in waitUntil after the D1 write');
    await ctx.settle();
    assert.equal(mail.calls.length, 1, 'exactly one outbound email per lead');

    const [{ url, init, body }] = mail.calls;
    assert.equal(url, 'https://api.resend.com/emails');
    assert.equal(init.headers.Authorization, `Bearer ${NOTIFY_ENV.RESEND_API_KEY}`);
    assert.equal(init.headers['Idempotency-Key'], result.body.lead_id);

    assert.equal('html' in body, false, 'no HTML part, so submitted values are never rendered as markup');
    assert.deepEqual(body.to, [TEAM_INBOX]);
    assert.equal(JSON.stringify(body.to).includes('third-party'), false);
    assert.equal('cc' in body || 'bcc' in body, false);
    assert.equal(body.reply_to, 'victim@third-party.example');
    assert.equal(body.subject, `New fit-call request: Operations (${result.body.lead_id})`);

    // Plain text carries the values verbatim; nothing is interpreted.
    assert.ok(body.text.includes('Name:     <script>alert(1)</script>'));
    assert.ok(body.text.includes(`Company:  ${MARKUP.company}`));
    assert.ok(body.text.endsWith(MARKUP.usecase));
    // The display name is derived server-side; the client-sent plan_name is ignored.
    assert.ok(body.text.includes('Plan:     Operations (operations)'));
    assert.equal(body.text.includes('Free forever'), false);
  });

  test('keeps the subject free of submitted values', () => {
    const message = leads.buildTeamNotification({ to: TEAM_INBOX, from: NOTIFY_ENV.LEADS_NOTIFY_FROM }, {
      id: 'pfl_lead_00000000000000000009',
      createdAt: FIXED_NOW,
      plan: 'custom',
      name: 'Re: invoice overdue',
      email: 'a@example.com',
      company: 'URGENT wire transfer',
      phone: null,
      usecase: null,
      source: null,
    });
    assert.equal(message.subject, 'New fit-call request: Custom (pfl_lead_00000000000000000009)');
    assert.ok(message.text.includes('Phone:    not provided'));
  });

  test('sends no mail at all when the team inbox is not configured', async () => {
    const { mail, ctx, call } = setup({ notify: false });
    const result = await call(MARKUP);
    assert.equal(result.status, 200, 'the D1 write alone is enough to confirm');
    await ctx.settle();
    assert.equal(mail.calls.length, 0);
  });

  test('a failed notification does not undo a stored lead', async () => {
    const { db, mail, ctx, logs, call } = setup({ notify: true, resend: { status: 500 } });
    const result = await call(VALID);
    assert.equal(result.status, 200);
    await ctx.settle();
    assert.equal(mail.calls.length, 1);
    assert.equal(db.rows().length, 1);
    assert.ok(logs.some((entry) => entry.event === 'lead_notify_failed' && entry.http_status === 500));
  });
});

describe('Lead intake: validation rejects', () => {
  const omit = (key) => {
    const copy = { ...VALID };
    delete copy[key];
    return copy;
  };

  const cases = [
    ['missing name', omit('name'), { name: 'required' }],
    ['missing email', omit('email'), { email: 'required' }],
    ['missing company', omit('company'), { company: 'required' }],
    ['whitespace-only required fields', { ...VALID, name: '  ', email: '\t', company: ' ' },
      { name: 'required', email: 'required', company: 'required' }],
    ['null required field', { ...VALID, company: null }, { company: 'required' }],
    ['email without domain dot', { ...VALID, email: 'jane@example' }, { email: 'invalid_format' }],
    ['email with two @', { ...VALID, email: 'jane@@example.com' }, { email: 'invalid_format' }],
    ['email with a space', { ...VALID, email: 'jane doe@example.com' }, { email: 'invalid_format' }],
    ['email in angle brackets', { ...VALID, email: '<jane@example.com>' }, { email: 'invalid_format' }],
    ['email with one-letter TLD', { ...VALID, email: 'jane@example.c' }, { email: 'invalid_format' }],
    ['email domain starting with a hyphen', { ...VALID, email: 'jane@-example.com' }, { email: 'invalid_format' }],
    ['email local part over 64', { ...VALID, email: `${'a'.repeat(65)}@example.com` }, { email: 'invalid_format' }],
    ['email list injection', { ...VALID, email: 'a@example.com,b@example.com' }, { email: 'invalid_format' }],
    ['email local part with a leading dot', { ...VALID, email: '.jane@example.com' }, { email: 'invalid_format' }],
    ['email local part with a trailing dot', { ...VALID, email: 'jane.@example.com' }, { email: 'invalid_format' }],
    ['email local part with repeated dots', { ...VALID, email: 'jane..doe@example.com' }, { email: 'invalid_format' }],
    ['number for name', { ...VALID, name: 42 }, { name: 'invalid_type' }],
    ['array for email', { ...VALID, email: ['jane@example.com'] }, { email: 'invalid_type' }],
    ['object for company', { ...VALID, company: { toString: 'x' } }, { company: 'invalid_type' }],
    ['boolean for plan', { ...VALID, plan: true }, { plan: 'invalid_type' }],
    ['newline in name (header/line injection)', { ...VALID, name: 'Jane\nBcc: x@example.com' }, { name: 'invalid_characters' }],
    ['bidi override in company', { ...VALID, company: 'Acme\u202Emoc.live' }, { company: 'invalid_characters' }],
    ['NUL in email', { ...VALID, email: 'jane\u0000@example.com' }, { email: 'invalid_characters' }],
    ['bell character in usecase', { ...VALID, usecase: 'hello\u0007' }, { usecase: 'invalid_characters' }],
    ['phone with letters', { ...VALID, phone: 'call me maybe' }, { phone: 'invalid_format' }],
    ['phone with too few digits', { ...VALID, phone: '555-01' }, { phone: 'invalid_format' }],
    ['phone with too many digits', { ...VALID, phone: '+1234567890123456' }, { phone: 'invalid_format' }],
    ['phone starting with two parentheses', { ...VALID, phone: '((555) 010-2030' }, { phone: 'invalid_format' }],
  ];

  for (const [label, body, fields] of cases) {
    test(`rejects ${label}`, async () => {
      const { db, mail, ctx, emailLimiter, call } = setup({ notify: true });
      const result = await call(body);
      assertRejected(result, 400, 'validation_failed');
      assert.deepEqual(result.body.fields, fields);
      await ctx.settle();
      assert.equal(db.rows().length, 0);
      assert.equal(mail.calls.length, 0);
      assert.equal(emailLimiter.keys.length, 0, 'per-address limit runs only on valid input');
    });
  }

  for (const [field, limit] of Object.entries(leads.LEAD_FIELD_LIMITS)) {
    test(`rejects ${field} longer than ${limit} characters`, async () => {
      const { db, call } = setup();
      const result = await call({ ...VALID, [field]: 'a'.repeat(limit + 1) });
      assertRejected(result, 400, 'validation_failed');
      assert.deepEqual(result.body.fields, { [field]: 'too_long' });
      assert.equal(db.rows().length, 0);
    });
  }

  test('accepts dotted local parts and parenthesised area codes', async () => {
    for (const body of [
      { ...VALID, email: 'jane.q.doe+leads@example.com' },
      { ...VALID, phone: '(555) 010-2030' },
      { ...VALID, phone: '+1 (555) 010-2030' },
    ]) {
      const { call } = setup({ notify: true });
      const result = await call(body);
      assert.equal(result.status, 200, JSON.stringify(body));
    }
  });

  test('accepts multi-line free text and phone extensions', async () => {
    const { db, call } = setup();
    const result = await call({ ...VALID, usecase: 'Line one\n\tLine two\r\nLine three', phone: '+1 555 010 2030 ext. 12' });
    assert.equal(result.status, 200);
    assert.equal(db.rows()[0].usecase, 'Line one\n\tLine two\r\nLine three');
  });

  for (const [label, raw, error] of [
    ['a JSON array', '[]', 'invalid_payload'],
    ['JSON null', 'null', 'invalid_payload'],
    ['a JSON string', '"jane@example.com"', 'invalid_payload'],
    ['malformed JSON', '{"name":', 'invalid_json'],
    ['an empty body', '', 'invalid_json'],
    ['invalid UTF-8', new Uint8Array([0x7b, 0x22, 0xff, 0x22, 0x7d]), 'invalid_json'],
  ]) {
    test(`rejects ${label}`, async () => {
      const { db, call } = setup();
      assertRejected(await call(null, { raw }), 400, error);
      assert.equal(db.rows().length, 0);
    });
  }

  test('rejects a non-JSON Content-Type with 415 before reading the body', async () => {
    const { ipLimiter, call } = setup();
    for (const contentType of ['text/plain', 'application/x-www-form-urlencoded', 'multipart/form-data; boundary=x', null]) {
      assertRejected(await call(VALID, { contentType }), 415, 'unsupported_media_type');
    }
    assert.equal(ipLimiter.keys.length, 0);
    assert.equal((await call(VALID, { contentType: 'Application/JSON; charset=utf-8' })).status, 200);
  });

  test('rejects a body over 16 KiB with 413, by Content-Length', async () => {
    const { db, call } = setup();
    const result = await call({ ...VALID, padding: 'x'.repeat(leads.MAX_LEAD_BODY_BYTES) });
    assertRejected(result, 413, 'payload_too_large');
    assert.equal(db.rows().length, 0);
  });

  test('rejects a streamed body over 16 KiB with 413, without a Content-Length', async () => {
    const { db, env, ctx } = setup();
    const chunk = new TextEncoder().encode('x'.repeat(4096));
    let sent = 0;
    const stream = new ReadableStream({
      pull(controller) {
        if (sent >= 10) return controller.close();
        sent++;
        controller.enqueue(chunk);
      },
    });
    const request = new Request('https://pipefishlabs.io/api/v1/leads', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', Origin: 'https://pipefishlabs.io' },
      body: stream,
      duplex: 'half',
    });
    assert.equal(request.headers.get('Content-Length'), null);
    const result = await leads.handleLeadIntake(request, env, ctx, { log: () => {} });
    assertRejected(result, 413, 'payload_too_large');
    assert.ok(sent < 10, 'reading stops once the cap is exceeded');
    assert.equal(db.rows().length, 0);
  });
});

describe('Lead intake: plan allowlist', () => {
  for (const plan of ['capture', 'capture-recover', 'operations', 'custom']) {
    test(`accepts and stores plan "${plan}"`, async () => {
      const { db, call } = setup();
      const result = await call({ ...VALID, plan, tier: plan });
      assert.equal(result.status, 200);
      assert.equal(result.body.plan, plan);
      assert.equal(db.rows()[0].plan, plan);
    });
  }

  test('exposes exactly the four public plans', () => {
    assert.deepEqual(Object.keys(leads.LEAD_PLANS), ['capture', 'capture-recover', 'operations', 'custom']);
    assert.ok(Object.isFrozen(leads.LEAD_PLANS));
  });

  for (const plan of ['growth', 'starter', 'enterprise', 'capture recover', 'capture_recover', '<script>',
    'constructor', '__proto__', 'toString', 'hasOwnProperty', 'valueOf']) {
    test(`rejects plan "${plan}"`, async () => {
      const { db, call } = setup();
      const body = { ...VALID, plan };
      delete body.tier;
      const result = await call(body);
      assertRejected(result, 400, 'validation_failed');
      assert.deepEqual(result.body.fields, { plan: 'not_allowed' });
      assert.equal(db.rows().length, 0);
    });
  }

  test('normalises case before checking the allowlist', async () => {
    const { db, call } = setup();
    const result = await call({ ...VALID, plan: 'CAPTURE', tier: 'Capture' });
    assert.equal(result.status, 200);
    assert.equal(db.rows()[0].plan, 'capture');
  });

  test('falls back to tier when plan is absent, under the same allowlist', async () => {
    const { db, call } = setup();
    const accepted = { ...VALID, tier: 'operations' };
    delete accepted.plan;
    assert.equal((await call(accepted)).status, 200);
    assert.equal(db.rows()[0].plan, 'operations');

    const legacy = { ...VALID, tier: 'growth' };
    delete legacy.plan;
    const rejected = await call(legacy);
    assertRejected(rejected, 400, 'validation_failed');
    assert.deepEqual(rejected.body.fields, { tier: 'not_allowed' });
  });

  test('rejects a tier that contradicts the plan', async () => {
    const { call } = setup();
    const result = await call({ ...VALID, plan: 'capture', tier: 'operations' });
    assertRejected(result, 400, 'validation_failed');
    assert.deepEqual(result.body.fields, { tier: 'mismatch' });
  });

  test('requires a plan', async () => {
    const { call } = setup();
    const body = { ...VALID };
    delete body.plan;
    delete body.tier;
    const result = await call(body);
    assertRejected(result, 400, 'validation_failed');
    assert.deepEqual(result.body.fields, { plan: 'required' });
  });
});

describe('Lead intake: persistence failure path', () => {
  const D1_DOWN = new Error('D1_ERROR: no such table: leads: SQLITE_ERROR');

  test('returns 503 and no lead_id when the D1 write fails and nothing else is configured', async () => {
    const { logs, call } = setup({ d1Error: D1_DOWN });
    const result = await call(VALID);
    assertRejected(result, 503, 'lead_intake_unavailable');
    assert.ok(logs.some((entry) => entry.event === 'lead_store_failed'));
    assert.ok(logs.some((entry) => entry.event === 'lead_not_recorded' && entry.d1_configured === true));
  });

  test('confirms only after the forwarded team notification is accepted when D1 fails', async () => {
    const { mail, ctx, call } = setup({ d1Error: D1_DOWN, notify: true });
    const result = await call(VALID);
    assert.equal(result.status, 200);
    assert.equal(ctx.pending.length, 0, 'the notification was awaited, not deferred');
    assert.equal(mail.calls.length, 1);
    assert.ok(mail.calls[0].body.text.includes(`Lead ID:  ${result.body.lead_id}`));
  });

  test('returns 503 when D1 fails and the team notification is refused', async () => {
    const { mail, call } = setup({ d1Error: D1_DOWN, notify: true, resend: { status: 500 } });
    assertRejected(await call(VALID), 503, 'lead_intake_unavailable');
    assert.equal(mail.calls.length, 1);
  });

  test('returns 503 when D1 fails and the team notification cannot be sent', async () => {
    const { call } = setup({ d1Error: D1_DOWN, notify: true, resend: { reject: new TypeError('fetch failed') } });
    assertRejected(await call(VALID), 503, 'lead_intake_unavailable');
  });

  test('forwards to the team inbox when the D1 binding is missing', async () => {
    const { mail, call } = setup({ d1: false, notify: true });
    const result = await call(VALID);
    assert.equal(result.status, 200);
    assert.equal(mail.calls.length, 1);
  });

  test('returns 503 when neither D1 nor the team inbox is configured', async () => {
    const { logs, call } = setup({ d1: false, notify: false });
    assertRejected(await call(VALID), 503, 'lead_intake_unavailable');
    assert.ok(logs.some((entry) => entry.event === 'lead_not_recorded' && entry.d1_configured === false));
  });

  test('a rejected insert (primary key collision) is never reported as success', async () => {
    const { db, call } = setup({ generateLeadId: () => 'pfl_lead_aaaaaaaaaaaaaaaaaaaa' });
    assert.equal((await call(VALID)).status, 200);
    assertRejected(await call({ ...VALID, email: 'second@example.com' }), 503, 'lead_intake_unavailable');
    assert.equal(db.rows().length, 1);
  });
});

describe('Lead intake: abuse controls', () => {
  test('rejects cross-origin browser requests before any limiter or storage call', async () => {
    const { db, ipLimiter, call } = setup();
    for (const origin of ['https://evil.example', 'null', 'http://pipefishlabs.io', 'https://pipefishlabs.io.evil.example']) {
      assertRejected(await call(VALID, { origin }), 403, 'origin_not_allowed');
    }
    assert.equal(ipLimiter.keys.length, 0);
    assert.equal(db.rows().length, 0);
  });

  test('accepts the site origins, same-origin previews and non-browser clients', async () => {
    const { call } = setup();
    assert.equal((await call(VALID, { origin: 'https://www.pipefishlabs.io' })).status, 200);
    assert.equal((await call(VALID, {
      origin: 'https://pipefish-labs.example.workers.dev',
      url: 'https://pipefish-labs.example.workers.dev/api/v1/leads',
    })).status, 200);
    assert.equal((await call(VALID, { origin: null })).status, 200);
  });

  test('per-IP limit returns 429 with Retry-After and skips parsing and storage', async () => {
    const { db, ipLimiter, emailLimiter, call } = setup({ ipAllow: false });
    const result = await call(VALID, { ip: '198.51.100.23' });
    assertRejected(result, 429, 'rate_limited');
    assert.equal(result.headers['Retry-After'], '60');
    assert.deepEqual(ipLimiter.keys, ['ip:198.51.100.23']);
    assert.equal(emailLimiter.keys.length, 0);
    assert.equal(db.rows().length, 0);
  });

  test('per-address limit is keyed on a SHA-256 of the lower-cased address, never the address', async () => {
    const { db, mail, emailLimiter, call } = setup({ emailAllow: false, notify: true });
    assertRejected(await call(VALID), 429, 'rate_limited');
    assertRejected(await call({ ...VALID, email: 'jane@example.com' }), 429, 'rate_limited');
    const expected = `email:${sha256('jane@example.com')}`;
    assert.deepEqual(emailLimiter.keys, [expected, expected]);
    assert.equal(emailLimiter.keys.some((key) => key.includes('@') || key.includes('jane')), false);
    assert.equal(db.rows().length, 0);
    assert.equal(mail.calls.length, 0);
  });

  test('fails open when a limiter errors, so an outage does not drop real leads', async () => {
    const { db, logs, call } = setup({ limiterError: new Error('rate limiter unavailable') });
    assert.equal((await call(VALID)).status, 200);
    assert.equal(db.rows().length, 1);
    assert.equal(logs.filter((entry) => entry.event === 'lead_rate_limit_unavailable').length, 2);
  });

  test('never mails the submitted address, whatever it is', async () => {
    const { mail, ctx, call } = setup({ notify: true });
    for (const email of ['victim@third-party.example', 'ceo@competitor.example', 'list@lists.example']) {
      assert.equal((await call({ ...VALID, email })).status, 200);
    }
    await ctx.settle();
    assert.equal(mail.calls.length, 3);
    for (const { body } of mail.calls) assert.deepEqual(body.to, [TEAM_INBOX]);
  });
});

describe('Lead intake: logging', () => {
  test('structured logs never contain submitted personal data', async () => {
    const { logs, call } = setup({ notify: true, resend: { status: 502 } });
    await call(VALID);
    await call({ ...VALID, plan: 'growth' });
    const failing = setup({ d1Error: new Error('D1_ERROR: disk I/O error') });
    await failing.call(VALID);

    // A path is a valid source, so an address smuggled into it is stored but must not reach the logs.
    await call({ ...VALID, source: '/contact/leak.me%40example.com' });
    await call({ ...VALID, source: '/leak2@example.com/' });

    const serialised = JSON.stringify([...logs, ...failing.logs]);
    for (const value of ['jane@example.com', 'Jane@Example.com', 'Jane Doe', 'Acme Home Services', '010-2030', 'Missed calls', 'leak.me', 'leak2@']) {
      assert.equal(serialised.includes(value), false, `log output leaked "${value}"`);
    }
    assert.ok(logs.some((entry) => entry.event === 'lead_accepted'));
  });
});

describe('Lead retention: purgeExpiredLeads', () => {
  const NOW = new Date('2026-12-26T12:00:00.000Z');
  const DAY = 86_400_000;

  function seed(db, entries) {
    for (const [id, ageDays] of entries) {
      const createdAt = new Date(NOW.getTime() - ageDays * DAY).toISOString();
      db.prepare(leads.INSERT_LEAD_SQL)
        .bind(id, createdAt, 'capture', 'Jane Doe', 'jane@example.com', 'Acme', null, null, '/')
        .run();
    }
  }

  test('LEADS_RETENTION_DAYS accepts 1-365 and falls back to 90 otherwise', () => {
    const cases = [
      [undefined, 90], ['', 90], ['90', 90], ['30', 30], [' 7 ', 7], ['1', 1], ['365', 365],
      ['0', 90], ['366', 90], ['-5', 90], ['12.5', 90], ['1e2', 90], ['abc', 90], ['0030', 90],
    ];
    for (const [raw, expected] of cases) {
      assert.equal(leads.leadRetentionDays({ LEADS_RETENTION_DAYS: raw }), expected, JSON.stringify(raw));
    }
  });

  test('deletes rows older than the window and keeps the rest', async () => {
    const db = createD1();
    seed(db, [
      ['pfl_lead_old00001', 200], ['pfl_lead_old00002', 91], ['pfl_lead_edge0001', 89.999],
      ['pfl_lead_new00001', 30], ['pfl_lead_new00002', 0],
    ]);
    const logs = [];
    const result = await leads.purgeExpiredLeads({ LEADS_DB: db, LEADS_RETENTION_DAYS: '90' }, { now: () => NOW, log: (e) => logs.push(e) });

    assert.deepEqual(result, { cutoff: '2026-09-27T12:00:00.000Z', retentionDays: 90, purged: 2 });
    assert.deepEqual(db.rows().map((r) => r.id).sort(), ['pfl_lead_edge0001', 'pfl_lead_new00001', 'pfl_lead_new00002']);
    assert.deepEqual(logs, [{ level: 'info', event: 'lead_purge_completed', retention_days: 90, cutoff: '2026-09-27T12:00:00.000Z', purged: 2 }]);
  });

  test('honours a shorter configured window', async () => {
    const db = createD1();
    seed(db, [['pfl_lead_a0000001', 8], ['pfl_lead_b0000001', 6]]);
    const result = await leads.purgeExpiredLeads({ LEADS_DB: db, LEADS_RETENTION_DAYS: '7' }, { now: () => NOW, log: () => {} });
    assert.equal(result.purged, 1);
    assert.deepEqual(db.rows().map((r) => r.id), ['pfl_lead_b0000001']);
  });

  test('skips with a warning when LEADS_DB is not bound', async () => {
    const logs = [];
    assert.equal(await leads.purgeExpiredLeads({}, { log: (e) => logs.push(e) }), null);
    assert.equal(logs[0].event, 'lead_purge_skipped');
  });

  test('logs and rethrows a D1 failure so the cron run is marked failed', async () => {
    const logs = [];
    const db = createD1({ failWith: new Error('D1_ERROR: database is locked') });
    await assert.rejects(leads.purgeExpiredLeads({ LEADS_DB: db }, { now: () => NOW, log: (e) => logs.push(e) }), /database is locked/);
    assert.equal(logs[0].level, 'error');
    assert.equal(logs[0].event, 'lead_purge_failed');
  });

  test('the Worker scheduled handler runs the purge', async (t) => {
    t.mock.method(console, 'log', () => {});
    const db = createD1();
    seed(db, [['pfl_lead_stale001', 400]]);
    const pending = [];
    const ctx = { waitUntil: (promise) => pending.push(promise), passThroughOnException() {} };
    await worker.scheduled({ cron: '0 */6 * * *', scheduledTime: Date.now() }, { LEADS_DB: db }, ctx);
    await Promise.all(pending);
    assert.equal(db.rows().length, 0);
  });
});

describe('Lead intake: Worker routing (src/index.ts)', () => {
  test('POST /api/v1/leads is served by the hardened handler with the standard headers', async (t) => {
    t.mock.method(console, 'log', () => {});
    t.mock.method(console, 'warn', () => {});
    const db = createD1();
    const env = { ASSETS: { fetch: () => new Response('asset', { status: 404 }) }, LEADS_DB: db };
    const response = await worker.fetch(leadRequest(VALID), env, createCtx());

    assert.equal(response.status, 200);
    assert.match(response.headers.get('Content-Type'), /^application\/json/);
    assert.equal(response.headers.get('Cache-Control'), 'no-store');
    assert.equal(response.headers.get('X-Content-Type-Options'), 'nosniff');
    const body = await response.json();
    assert.equal(body.status, 'success');
    assert.equal(body.lead_id, db.rows()[0].id);
  });

  test('invalid input through the router is a non-2xx JSON error', async (t) => {
    t.mock.method(console, 'log', () => {});
    t.mock.method(console, 'warn', () => {});
    const env = { ASSETS: { fetch: () => new Response('asset', { status: 404 }) }, LEADS_DB: createD1() };
    const response = await worker.fetch(leadRequest({ ...VALID, plan: 'enterprise', tier: 'enterprise' }), env, createCtx());
    assert.equal(response.status, 400);
    const body = await response.json();
    assert.equal(body.status, 'error');
    assert.deepEqual(body.fields, { plan: 'not_allowed' });
  });
});
