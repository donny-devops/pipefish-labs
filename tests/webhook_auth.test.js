/**
 * PipeFish Labs — Generic inbound webhook authentication
 * Route under test: POST /api/v1/webhooks/:agent_key (src/index.ts, section 5c)
 *
 * Drives the real Worker fetch handler. src/index.ts is imported directly, which
 * needs Node >= 22.18 (native TypeScript type stripping, no build step).
 *
 * Runner: node:test / node:assert
 */

import { test, describe, before, beforeEach, afterEach, mock } from 'node:test';
import assert from 'node:assert/strict';
import crypto from 'node:crypto';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const BASE_URL = 'https://pipefishlabs.io';
const TEST_SECRET = 'whsec_test_secret_edge_webhook_suite';
const PREVIOUS_SECRET = 'whsec_test_secret_edge_webhook_previous';
// The fallback secret that used to be hard-coded in the Worker. Built from parts so
// the literal never reappears in the repository.
const LEAKED_DEFAULT_SECRET = ['whsec', 'pipefish', 'labs', 'default', 'edge', 'secret'].join('_');
const EXEC_CTX = { waitUntil() {}, passThroughOnException() {} };
const PAYLOAD = JSON.stringify({ event: 'invoice.payment_failed', data: { invoice_id: 'in_test_001' } });

let worker;
let warnSpy;

function nowSeconds() {
  return Math.floor(Date.now() / 1000);
}

function sign(body, { secret = TEST_SECRET, timestamp = nowSeconds() } = {}) {
  const digest = crypto.createHmac('sha256', secret).update(`${timestamp}.${body}`).digest('hex');
  return `t=${timestamp},v1=${digest}`;
}

function webhookRequest(agentKey, body, headers = {}) {
  return new Request(`${BASE_URL}/api/v1/webhooks/${agentKey}`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', ...headers },
    body,
  });
}

async function dispatch(request, env = { WEBHOOK_SECRET: TEST_SECRET }) {
  const res = await worker.fetch(request, env, EXEC_CTX);
  return { res, json: await res.json() };
}

function loggedEvents() {
  return warnSpy.mock.calls.map((call) => JSON.parse(call.arguments[0]));
}

async function assertUnauthorized(request, env) {
  const { res, json } = await dispatch(request, env);
  assert.equal(res.status, 401);
  assert.equal(json.error, 'Unauthorized webhook payload');
  assert.equal(json.status, undefined, 'a rejected payload must not be accepted');
  assert.equal(json.liv_state_envelope, undefined, 'a rejected payload must not be dispatched');
  const rejection = loggedEvents().find((e) => e.event === 'webhook.signature_rejected');
  assert.ok(rejection, 'expected a structured webhook.signature_rejected warning');
  assert.equal(rejection.level, 'warn');
  return json;
}

before(async () => {
  assert.ok(
    process.features.typescript,
    'tests/webhook_auth.test.js imports src/index.ts directly and needs Node >= 22.18 (native TypeScript type stripping).',
  );
  ({ default: worker } = await import('../src/index.ts'));
});

beforeEach(() => {
  warnSpy = mock.method(console, 'warn', () => {});
});

afterEach(() => {
  warnSpy.mock.restore();
});

describe('POST /api/v1/webhooks/:agent_key fails closed without WEBHOOK_SECRET', () => {
  for (const [label, env] of [
    ['unset', {}],
    ['empty', { WEBHOOK_SECRET: '' }],
    ['whitespace only', { WEBHOOK_SECRET: '   ' }],
    ['separators only', { WEBHOOK_SECRET: ' , ,' }],
  ]) {
    test(`returns 503 and logs a structured warning when the secret is ${label}`, async () => {
      const request = webhookRequest('finops', PAYLOAD, { 'X-PipeFish-Signature': sign(PAYLOAD) });
      const { res, json } = await dispatch(request, env);

      assert.equal(res.status, 503);
      assert.deepEqual(json, { error: 'Webhook receiver unavailable' });

      const events = loggedEvents();
      assert.equal(events.length, 1);
      assert.equal(events[0].level, 'warn');
      assert.equal(events[0].event, 'webhook.secret_unconfigured');
      assert.equal(events[0].status, 503);
      assert.equal(events[0].path, '/api/v1/webhooks/finops');
    });
  }

  test('a payload signed with the old hard-coded default secret is not accepted', async () => {
    const forged = sign(PAYLOAD, { secret: LEAKED_DEFAULT_SECRET });

    const unconfigured = await dispatch(webhookRequest('finops', PAYLOAD, { 'X-PipeFish-Signature': forged }), {});
    assert.equal(unconfigured.res.status, 503);

    await assertUnauthorized(webhookRequest('finops', PAYLOAD, { 'X-PipeFish-Signature': forged }));
  });
});

describe('POST /api/v1/webhooks/:agent_key requires a signature', () => {
  test('returns 401 when neither X-PipeFish-Signature nor X-Signature is sent', async () => {
    const json = await assertUnauthorized(webhookRequest('finops', PAYLOAD));
    assert.equal(json.details, 'Missing X-PipeFish-Signature header');
  });

  test('returns 401 for an empty signature header', async () => {
    await assertUnauthorized(webhookRequest('receptionist', PAYLOAD, { 'X-PipeFish-Signature': '' }));
  });

  test('an empty X-PipeFish-Signature is authoritative and does not fall back to X-Signature', async () => {
    const json = await assertUnauthorized(
      webhookRequest('receptionist', PAYLOAD, { 'X-PipeFish-Signature': '', 'X-Signature': sign(PAYLOAD) }),
    );
    assert.equal(json.details, 'Missing X-PipeFish-Signature header');
  });

  test('rejects an unsigned request before routing, so unknown agents also get 401', async () => {
    await assertUnauthorized(webhookRequest('not-a-real-agent', PAYLOAD));
  });
});

describe('POST /api/v1/webhooks/:agent_key rejects bad signatures', () => {
  test('returns 401 for a signature made with the wrong secret', async () => {
    const header = sign(PAYLOAD, { secret: 'whsec_test_secret_attacker_guess' });
    const json = await assertUnauthorized(webhookRequest('finops', PAYLOAD, { 'X-PipeFish-Signature': header }));
    assert.equal(json.details, 'HMAC signature mismatch');
  });

  test('returns 401 when the body was changed after signing', async () => {
    const header = sign(PAYLOAD);
    const tampered = PAYLOAD.replace('in_test_001', 'in_test_999');
    await assertUnauthorized(webhookRequest('finops', tampered, { 'X-PipeFish-Signature': header }));
  });

  test('returns 401 for a correctly signed payload outside the 300 s replay window', async (t) => {
    // Freeze the clock: with a live clock, a second boundary crossed between signing and verifying
    // turns the +301 s case into a 300 s drift, which is correctly accepted, and the test flakes.
    const frozenMs = 1_767_225_600_500; // mid-second, so neither boundary case rounds across it
    t.mock.method(Date, 'now', () => frozenMs);
    const now = Math.floor(frozenMs / 1000);
    for (const timestamp of [now - 301, now + 301]) {
      const header = sign(PAYLOAD, { timestamp });
      const json = await assertUnauthorized(webhookRequest('finops', PAYLOAD, { 'X-PipeFish-Signature': header }));
      assert.match(json.details, /^Timestamp outside tolerance/);
    }
    for (const timestamp of [now - 300, now + 300]) {
      const { res } = await dispatch(webhookRequest('finops', PAYLOAD, { 'X-PipeFish-Signature': sign(PAYLOAD, { timestamp }) }));
      assert.equal(res.status, 202, `drift of exactly 300 s is inside the window (t=${timestamp})`);
    }
  });

  test('returns 401 for malformed signature headers', async () => {
    const validDigest = sign(PAYLOAD).split('v1=')[1];
    const malformed = [
      'sha256=deadbeef',
      `v1=${validDigest}`,
      `t=${nowSeconds()}`,
      `t=not-a-number,v1=${validDigest}`,
      `t=${nowSeconds()}abc,v1=${validDigest}`,
      `t=${nowSeconds()},v1=${validDigest.slice(0, 63)}`,
      `t=${nowSeconds()},v1=${'z'.repeat(64)}`,
    ];
    for (const header of malformed) {
      const json = await assertUnauthorized(webhookRequest('finops', PAYLOAD, { 'X-PipeFish-Signature': header }));
      assert.match(json.details, /^Malformed signature header/, `header should be rejected as malformed: ${header}`);
    }
  });
});

describe('POST /api/v1/webhooks/:agent_key dispatches correctly signed payloads', () => {
  test('returns 202 and dispatches to the target agent for a valid X-PipeFish-Signature', async () => {
    const request = webhookRequest('finops', PAYLOAD, { 'X-PipeFish-Signature': sign(PAYLOAD) });
    const { res, json } = await dispatch(request);

    assert.equal(res.status, 202);
    assert.equal(json.status, 'ACCEPTED');
    assert.equal(json.target_agent, 'FinTech Ops Agent');
    assert.match(json.execution_id, /^exec_/);
    assert.equal(json.liv_state_envelope.target_agent, 'finops');
    assert.deepEqual(json.liv_state_envelope.data, JSON.parse(PAYLOAD));
    assert.equal(json.liv_state_envelope.security_attestation.verified, true);
    assert.equal(loggedEvents().length, 0, 'an accepted payload should not log a warning');
  });

  test('accepts the X-Signature fallback header and upper-case hex digests', async () => {
    const header = sign(PAYLOAD).replace(/v1=([0-9a-f]+)/, (_, hex) => `v1=${hex.toUpperCase()}`);
    const { res, json } = await dispatch(webhookRequest('codescan', PAYLOAD, { 'X-Signature': header }));
    assert.equal(res.status, 202);
    assert.equal(json.liv_state_envelope.target_agent, 'codescan');
  });

  test('verifies the raw body bytes, including a UTF-8 BOM that request.text() would drop', async () => {
    const body = Buffer.concat([Buffer.from([0xef, 0xbb, 0xbf]), Buffer.from(PAYLOAD)]);
    const ts = nowSeconds();
    const digest = crypto.createHmac('sha256', TEST_SECRET).update(`${ts}.`).update(body).digest('hex');
    const { res } = await dispatch(webhookRequest('finops', body, { 'X-PipeFish-Signature': `t=${ts},v1=${digest}` }));
    assert.equal(res.status, 202);
    const stripped = crypto.createHmac('sha256', TEST_SECRET).update(`${ts}.${PAYLOAD}`).digest('hex');
    await assertUnauthorized(webhookRequest('finops', body, { 'X-PipeFish-Signature': `t=${ts},v1=${stripped}` }));
  });

  test('accepts a payload signed with the previous secret during rotation', async () => {
    const env = { WEBHOOK_SECRET: `${TEST_SECRET}, ${PREVIOUS_SECRET}` };
    const header = sign(PAYLOAD, { secret: PREVIOUS_SECRET });
    const { res } = await dispatch(webhookRequest('receptionist', PAYLOAD, { 'X-PipeFish-Signature': header }), env);
    assert.equal(res.status, 202);
  });

  test('resolves agent aliases after authentication', async () => {
    const { res, json } = await dispatch(webhookRequest('growth', PAYLOAD, { 'X-PipeFish-Signature': sign(PAYLOAD) }));
    assert.equal(res.status, 202);
    assert.equal(json.liv_state_envelope.target_agent, 'revops');
  });

  test('returns 400 for an unknown agent only once the request is authenticated', async () => {
    const { res, json } = await dispatch(
      webhookRequest('not-a-real-agent', PAYLOAD, { 'X-PipeFish-Signature': sign(PAYLOAD) }),
    );
    assert.equal(res.status, 400);
    assert.match(json.error, /^Invalid target agent node/);
  });
});

describe('Webhook signing secret never ships in source or config', () => {
  for (const relPath of ['src/index.ts', 'sdk/index.html', 'wrangler.jsonc', 'security/secret_scanner_manager.py']) {
    test(`${relPath} does not contain the old hard-coded default secret`, () => {
      const content = fs.readFileSync(path.join(ROOT, relPath), 'utf-8');
      assert.ok(!content.includes(LEAKED_DEFAULT_SECRET), `${relPath} must not contain the leaked default secret`);
    });
  }

  test('sdk/index.html never collects or uses a signing secret (the page loads third-party analytics)', () => {
    const html = fs.readFileSync(path.join(ROOT, 'sdk/index.html'), 'utf-8');
    assert.match(html, /googletagmanager\.com/, 'precondition: the SDK page loads Google Tag Manager / gtag.js');
    const secretFields = [...html.matchAll(/<(?:input|textarea)\b[^>]*>/gi)].map((m) => m[0]).filter((tag) => /secret/i.test(tag));
    assert.deepEqual(secretFields, [], 'no form field on an analytics-enabled page may ask for a secret');
    assert.ok(!/subtle\.(?:importKey|sign)\b/.test(html), 'the page must not compute HMACs in the browser; snippets sign locally');
    assert.ok(!/['"]X-PipeFish-Signature['"]\s*:\s*currentSignature/.test(html), 'dispatch must not attach a page-computed signature');
  });

  test('wrangler.jsonc does not define WEBHOOK_SECRET as a plain-text var', () => {
    const content = fs.readFileSync(path.join(ROOT, 'wrangler.jsonc'), 'utf-8');
    assert.ok(!content.includes('WEBHOOK_SECRET'), 'WEBHOOK_SECRET must be set with `wrangler secret put`, not in vars');
  });
});
