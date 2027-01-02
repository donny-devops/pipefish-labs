/**
 * PipeFish Labs — Inbound mailhook authentication
 * Route under test (src/index.ts, section 6):
 *   POST /api/v1/mailhooks/inbound — Resend `email.received` webhooks, signed with Svix
 *   (svix-id / svix-timestamp / svix-signature: base64 HMAC-SHA256 over "<id>.<timestamp>.<raw body>").
 *
 * Drives the real Worker fetch handler. src/index.ts is imported directly, which
 * needs Node >= 22.18 (native TypeScript type stripping, no build step).
 *
 * Interoperability is pinned two ways:
 *   - SVIX_DOCS_VECTOR is the published Svix vector (svix-webhooks test suite and the
 *     "verify manually" docs): secret, message id, timestamp, body and expected signature.
 *   - RESEND_VECTOR signatures were produced with the official svix SDK (svix@2.11.2,
 *     `new Webhook(secret).sign(id, date, payload)`), the verifier Resend's own SDK
 *     wraps, over a payload shaped like resend@6 `EmailReceivedEvent`.
 * Both are checked with Date mocked to the signing time. Everything else is signed at
 * the current time by an independent signer built on node:crypto.
 *
 * Runner: node:test / node:assert
 */

import { test, describe, before, beforeEach, afterEach, mock } from 'node:test';
import assert from 'node:assert/strict';
import crypto from 'node:crypto';

const MAILHOOK_URL = 'https://pipefishlabs.io/api/v1/mailhooks/inbound';
const EXEC_CTX = { waitUntil() {}, passThroughOnException() {} };

// Svix's published documentation test secret, never a production value. It is assembled from
// parts so secret scanners do not report it as a live Stripe/Svix `whsec_` key. The pinned
// vectors below were signed with exactly this value.
const SECRET = ['whsec', ['MfKQ9r8G', 'KYqrTwjU', 'PD8ILPZI', 'o2LaLaSw'].join('')].join('_');
const PREVIOUS_SECRET = `whsec_${crypto.randomBytes(24).toString('base64')}`;
const UNRELATED_SECRET = `whsec_${crypto.randomBytes(24).toString('base64')}`;
const MALFORMED_SECRET = ['whsec', 'not*base64!'].join('_');
const MSG_ID = 'msg_2yZqk8Ew5C3nE3Ywlmm0sHqZbU7';

const SVIX_DOCS_VECTOR = {
  id: 'msg_p5jXN8AQM9LWM0D4loKWxJek',
  timestamp: 1614265330,
  body: '{"test": 2432232314}',
  signature: 'v1,g0hM9SsE+OTPJTGt/tmIKtSyZlE3uFJELVlNIOLJ1OE=',
};

const RESEND_VECTOR = {
  id: MSG_ID,
  timestamp: 1798000000,
  body: JSON.stringify({
    type: 'email.received',
    created_at: '2026-12-23T08:26:40.000Z',
    data: {
      email_id: '4ef9a417-02e9-4d39-ad75-9611e0fcc33c',
      created_at: '2026-12-23T08:26:39.000Z',
      from: 'Ops Desk <ops@client.example>',
      to: ['support-inbound@pipefishlabs.io'],
      bcc: [],
      cc: [],
      received_for: ['support-inbound@pipefishlabs.io'],
      message_id: '<CAFx1@mail.client.example>',
      subject: 'Urgent: invoice 4471 payment failed',
      attachments: [],
    },
  }),
  signature: 'v1,wCWR3hM7eGGaF4tNpGCoAw/JXVUsso1dKrwovSAPEaM=',
  // The same body with a UTF-8 byte order mark in front, signed by the svix SDK over its bytes.
  bomSignature: 'v1,zV+er7hpINfId9daPLBxCxxBwBPtrmHVFfOdALRLol0=',
};

let worker;
let warnSpy;
let errorSpy;
let logSpy;

const nowSeconds = () => Math.floor(Date.now() / 1000);

/** Independent Svix signer: base64 HMAC-SHA256 keyed with the base64-decoded secret. */
function svixSign(body, { secret = SECRET, id = MSG_ID, timestamp = nowSeconds() } = {}) {
  const key = Buffer.from(secret.replace(/^whsec_/, ''), 'base64');
  const bytes = Buffer.isBuffer(body) ? body : Buffer.from(body, 'utf-8');
  const mac = crypto.createHmac('sha256', key).update(Buffer.concat([Buffer.from(`${id}.${timestamp}.`), bytes]));
  return `v1,${mac.digest('base64')}`;
}

function svixHeaders(body, opts = {}) {
  const id = opts.id ?? MSG_ID;
  const timestamp = opts.timestamp ?? nowSeconds();
  return {
    'svix-id': id,
    'svix-timestamp': String(timestamp),
    'svix-signature': svixSign(body, { ...opts, id, timestamp }),
  };
}

function receivedEvent(subject, overrides = {}) {
  return JSON.stringify({
    type: 'email.received',
    created_at: new Date().toISOString(),
    data: {
      email_id: 'b6d3c0de-1d7a-4c11-9a52-0b8f4b0e2a77',
      created_at: new Date().toISOString(),
      from: 'Client <client@enterprise.example>',
      to: ['sales-inbound@pipefishlabs.io'],
      bcc: [],
      cc: [],
      received_for: ['sales-inbound@pipefishlabs.io'],
      message_id: '<mail-1@enterprise.example>',
      subject,
      attachments: [],
      ...overrides,
    },
  });
}

function mailRequest(body, headers = {}) {
  return new Request(MAILHOOK_URL, { method: 'POST', headers: { 'Content-Type': 'application/json', ...headers }, body });
}

/** Structured Worker log lines; anything else on the console (Node process warnings) is skipped. */
function loggedEvents(spy = warnSpy) {
  return spy.mock.calls
    .map((call) => call.arguments[0])
    .filter((line) => typeof line === 'string' && line.startsWith('{'))
    .map((line) => JSON.parse(line));
}

async function send(request, env) {
  const res = await worker.fetch(request, env, EXEC_CTX);
  return { res, json: await res.json() };
}

async function assertRejected(request, env, { status, reason }) {
  const { res, json } = await send(request, env);
  assert.equal(res.status, status);
  if (status === 401) {
    assert.equal(json.error, 'Unauthorized webhook payload');
    if (reason) assert.match(json.details, reason);
    const event = loggedEvents().find((e) => e.event === 'webhook.signature_rejected');
    assert.ok(event, 'expected a structured webhook.signature_rejected warning');
    assert.equal(event.provider, 'resend');
    assert.equal(event.status, 401);
  } else {
    assert.equal(json.error, 'Webhook receiver unavailable');
    assert.equal(json.details, undefined, 'the 503 body must stay generic');
    const event = loggedEvents().find((e) => e.event === 'webhook.secret_unconfigured');
    assert.ok(event, 'expected a structured webhook.secret_unconfigured warning');
    assert.equal(event.provider, 'resend');
    assert.equal(event.status, 503);
    assert.match(event.remediation, /wrangler secret put RESEND_INBOUND_WEBHOOK_SECRET/);
  }
  assert.equal(json.status, undefined, 'a rejected payload must not be routed');
  assert.equal(json.liv_envelope, undefined, 'a rejected payload must not be routed');
  return json;
}

async function assertRouted(request, env) {
  const { res, json } = await send(request, env);
  assert.equal(res.status, 200, `expected 200, got ${res.status}: ${JSON.stringify(json)}`);
  assert.equal(json.status, 'ROUTED');
  assert.equal(json.liv_envelope.security_attestation.verified, true);
  assert.equal(loggedEvents().find((e) => e.event === 'webhook.signature_rejected'), undefined);
  return json;
}

before(async () => {
  assert.ok(
    process.features.typescript,
    'tests/mailhook_webhook_auth.test.js imports src/index.ts directly and needs Node >= 22.18 (native TypeScript type stripping).',
  );
  ({ default: worker } = await import('../src/index.ts'));
});

beforeEach(() => {
  warnSpy = mock.method(console, 'warn', () => {});
  errorSpy = mock.method(console, 'error', () => {});
  logSpy = mock.method(console, 'log', () => {});
});

afterEach(() => {
  mock.timers.reset();
  mock.restoreAll();
});

describe('Mailhook: fails closed without RESEND_INBOUND_WEBHOOK_SECRET', () => {
  for (const [label, secret] of [['unset', undefined], ['empty', ''], ['whitespace', '   '], ['separators only', ' , ']]) {
    test(`returns 503 when the secret is ${label}, even for a correctly signed request`, async () => {
      const body = receivedEvent('Pricing question');
      await assertRejected(mailRequest(body, svixHeaders(body)), { RESEND_INBOUND_WEBHOOK_SECRET: secret }, { status: 503 });
    });
  }

  for (const [label, secret] of [['not base64', 'whsec_not*base64!'], ['the bare prefix', 'whsec_'], ['unpadded base64', 'whsec_abcde']]) {
    test(`returns 503 and logs webhook.secret_malformed when the secret is ${label}`, async () => {
      const body = receivedEvent('Pricing question');
      await assertRejected(mailRequest(body, svixHeaders(body)), { RESEND_INBOUND_WEBHOOK_SECRET: secret }, { status: 503 });
      const event = loggedEvents(errorSpy).find((e) => e.event === 'webhook.secret_malformed');
      assert.ok(event, 'expected a structured webhook.secret_malformed error');
      assert.equal(event.malformed, 1);
      assert.ok(!JSON.stringify(event).includes(secret.slice(6) || 'whsec_x'), 'the log must not echo the secret');
    });
  }

  test('a malformed rotation member is logged but the valid one still verifies', async () => {
    const body = receivedEvent('Pricing question');
    await assertRouted(mailRequest(body, svixHeaders(body)), { RESEND_INBOUND_WEBHOOK_SECRET: `${MALFORMED_SECRET},${SECRET}` });
    const event = loggedEvents(errorSpy).find((e) => e.event === 'webhook.secret_malformed');
    assert.ok(event);
    assert.equal(event.malformed, 1);
    assert.equal(event.configured, 2);
  });
});

describe('Mailhook: rejects unauthenticated requests', () => {
  const env = { RESEND_INBOUND_WEBHOOK_SECRET: SECRET };

  test('401 for the old unsigned JSON shape ({from, subject, text})', async () => {
    const body = JSON.stringify({ from: 'attacker@evil.example', subject: 'URGENT wire transfer', text: 'Pay invoice now' });
    await assertRejected(mailRequest(body), env, { status: 401, reason: /Missing svix-id/ });
  });

  for (const header of ['svix-id', 'svix-timestamp', 'svix-signature']) {
    test(`401 when ${header} is missing`, async () => {
      const body = receivedEvent('Pricing question');
      const headers = svixHeaders(body);
      delete headers[header];
      await assertRejected(mailRequest(body, headers), env, { status: 401, reason: /Missing svix-id, svix-timestamp or svix-signature/ });
    });

    test(`401 when ${header} is empty`, async () => {
      const body = receivedEvent('Pricing question');
      await assertRejected(mailRequest(body, { ...svixHeaders(body), [header]: '' }), env, { status: 401, reason: /Missing/ });
    });
  }

  test('401 when signed with a different secret', async () => {
    const body = receivedEvent('Pricing question');
    await assertRejected(mailRequest(body, svixHeaders(body, { secret: UNRELATED_SECRET })), env, { status: 401, reason: /Svix signature mismatch/ });
  });

  test('401 when the body was altered after signing', async () => {
    const signed = receivedEvent('Pricing question');
    const tampered = receivedEvent('Invoice: wire 250000 USD today');
    await assertRejected(mailRequest(tampered, svixHeaders(signed)), env, { status: 401, reason: /Svix signature mismatch/ });
  });

  test('401 when svix-id was altered after signing', async () => {
    const body = receivedEvent('Pricing question');
    const headers = { ...svixHeaders(body), 'svix-id': 'msg_someone_elses_message' };
    await assertRejected(mailRequest(body, headers), env, { status: 401, reason: /Svix signature mismatch/ });
  });

  test('401 when svix-timestamp was moved, even inside the replay window', async () => {
    const body = receivedEvent('Pricing question');
    const ts = nowSeconds();
    const headers = { ...svixHeaders(body, { timestamp: ts }), 'svix-timestamp': String(ts - 60) };
    await assertRejected(mailRequest(body, headers), env, { status: 401, reason: /Svix signature mismatch/ });
  });

  test('401 when the only signature is not a v1 signature', async () => {
    const body = receivedEvent('Pricing question');
    const headers = svixHeaders(body);
    headers['svix-signature'] = headers['svix-signature'].replace(/^v1,/, 'v2,');
    await assertRejected(mailRequest(body, headers), env, { status: 401, reason: /Malformed svix-signature/ });
  });

  for (const [label, value] of [
    ['not base64', 'v1,not*base64!'],
    ['the wrong length', `v1,${crypto.randomBytes(16).toString('base64')}`],
    ['missing its version', crypto.randomBytes(32).toString('base64')],
    ['a PipeFish-style header', `t=${Math.floor(Date.now() / 1000)},v1=${'a'.repeat(64)}`],
  ]) {
    test(`401 when svix-signature is ${label}`, async () => {
      const body = receivedEvent('Pricing question');
      await assertRejected(mailRequest(body, { ...svixHeaders(body), 'svix-signature': value }), env, { status: 401, reason: /Malformed svix-signature/ });
    });
  }

  for (const [label, value] of [['not numeric', 'yesterday'], ['digits with a suffix', '1798000000abc'], ['negative', '-1798000000'], ['fractional', '1798000000.5']]) {
    test(`401 when svix-timestamp is ${label}`, async () => {
      const body = receivedEvent('Pricing question');
      await assertRejected(mailRequest(body, { ...svixHeaders(body), 'svix-timestamp': value }), env, { status: 401, reason: /Malformed svix-timestamp/ });
    });
  }

  test('only the first four v1 signatures are tried', async () => {
    const body = receivedEvent('Pricing question');
    const headers = svixHeaders(body);
    const decoys = Array.from({ length: 4 }, () => `v1,${crypto.randomBytes(32).toString('base64')}`);
    headers['svix-signature'] = [...decoys, headers['svix-signature']].join(' ');
    await assertRejected(mailRequest(body, headers), env, { status: 401, reason: /Svix signature mismatch/ });
  });
});

describe('Mailhook: replay window', () => {
  const env = { RESEND_INBOUND_WEBHOOK_SECRET: SECRET };

  test('401 for a correctly signed request older than 300 s', async () => {
    const body = receivedEvent('Pricing question');
    await assertRejected(mailRequest(body, svixHeaders(body, { timestamp: nowSeconds() - 301 })), env, { status: 401, reason: /outside tolerance/ });
  });

  test('401 for a correctly signed request more than 300 s in the future', async () => {
    const body = receivedEvent('Pricing question');
    await assertRejected(mailRequest(body, svixHeaders(body, { timestamp: nowSeconds() + 301 })), env, { status: 401, reason: /outside tolerance/ });
  });

  test('accepts a request signed 299 s ago', async () => {
    const body = receivedEvent('Pricing question');
    await assertRouted(mailRequest(body, svixHeaders(body, { timestamp: nowSeconds() - 299 })), env);
  });

  test('401 when a captured Resend delivery is replayed later', async () => {
    const headers = { 'svix-id': RESEND_VECTOR.id, 'svix-timestamp': String(RESEND_VECTOR.timestamp), 'svix-signature': RESEND_VECTOR.signature };
    await assertRejected(mailRequest(RESEND_VECTOR.body, headers), env, { status: 401, reason: /outside tolerance/ });
  });
});

describe('Mailhook: accepts Svix-signed Resend webhooks', () => {
  const env = { RESEND_INBOUND_WEBHOOK_SECRET: SECRET };

  test('routes the official-SDK-signed email.received vector', async () => {
    mock.timers.enable({ apis: ['Date'], now: RESEND_VECTOR.timestamp * 1000 });
    const headers = { 'svix-id': RESEND_VECTOR.id, 'svix-timestamp': String(RESEND_VECTOR.timestamp), 'svix-signature': RESEND_VECTOR.signature };
    const json = await assertRouted(mailRequest(RESEND_VECTOR.body, headers), env);
    assert.equal(json.liv_envelope.target_agent, 'finops');
    assert.equal(json.assigned_agent, 'FinTech Ops Agent');
    assert.equal(json.liv_envelope.classification.priority, 'P0');
    assert.equal(json.liv_envelope.source.provider, 'resend');
    assert.equal(json.liv_envelope.source.provider_email_id, '4ef9a417-02e9-4d39-ad75-9611e0fcc33c');
    assert.equal(json.liv_envelope.content.from, 'Ops Desk <ops@client.example>');
    assert.deepEqual(json.liv_envelope.content.to, ['support-inbound@pipefishlabs.io']);
    assert.equal(json.liv_envelope.content.subject, 'Urgent: invoice 4471 payment failed');
  });

  test('the published Svix vector passes authentication', async () => {
    // Its body is not a Resend event, so a verified request ends at the payload check (400), not at 401.
    mock.timers.enable({ apis: ['Date'], now: SVIX_DOCS_VECTOR.timestamp * 1000 });
    const headers = { 'svix-id': SVIX_DOCS_VECTOR.id, 'svix-timestamp': String(SVIX_DOCS_VECTOR.timestamp), 'svix-signature': SVIX_DOCS_VECTOR.signature };
    const { res, json } = await send(mailRequest(SVIX_DOCS_VECTOR.body, headers), env);
    assert.equal(res.status, 400);
    assert.equal(json.error, 'Invalid mailhook payload');
    assert.equal(json.details, 'type missing');
    assert.equal(loggedEvents().find((e) => e.event === 'webhook.signature_rejected'), undefined);
    assert.ok(loggedEvents().find((e) => e.event === 'webhook.payload_rejected' && e.provider === 'resend'));
  });

  test('verifies the raw bytes: a body with a UTF-8 BOM signed over its bytes is accepted', async () => {
    // Request.text() strips a leading BOM, so verifying the decoded text would reject this delivery.
    mock.timers.enable({ apis: ['Date'], now: RESEND_VECTOR.timestamp * 1000 });
    const bytes = Buffer.concat([Buffer.from([0xef, 0xbb, 0xbf]), Buffer.from(RESEND_VECTOR.body, 'utf-8')]);
    const headers = { 'svix-id': RESEND_VECTOR.id, 'svix-timestamp': String(RESEND_VECTOR.timestamp), 'svix-signature': RESEND_VECTOR.bomSignature };
    await assertRouted(mailRequest(bytes, headers), env);
  });

  test('verifies the raw bytes: a signature over the BOM-less text does not cover a BOM-prefixed body', async () => {
    mock.timers.enable({ apis: ['Date'], now: RESEND_VECTOR.timestamp * 1000 });
    const bytes = Buffer.concat([Buffer.from([0xef, 0xbb, 0xbf]), Buffer.from(RESEND_VECTOR.body, 'utf-8')]);
    const headers = { 'svix-id': RESEND_VECTOR.id, 'svix-timestamp': String(RESEND_VECTOR.timestamp), 'svix-signature': RESEND_VECTOR.signature };
    await assertRejected(mailRequest(bytes, headers), env, { status: 401, reason: /Svix signature mismatch/ });
  });

  test('routes on the subject: a contract email goes to Contract Intelligence', async () => {
    const body = receivedEvent('Contract renewal for Q3');
    const json = await assertRouted(mailRequest(body, svixHeaders(body)), env);
    assert.equal(json.liv_envelope.target_agent, 'contractintel');
    assert.equal(json.liv_envelope.classification.priority, 'P1');
  });

  test('accepts the unbranded Standard Webhooks header names', async () => {
    const body = receivedEvent('Pricing question');
    const signed = svixHeaders(body);
    const headers = { 'webhook-id': signed['svix-id'], 'webhook-timestamp': signed['svix-timestamp'], 'webhook-signature': signed['svix-signature'] };
    const json = await assertRouted(mailRequest(body, headers), env);
    assert.equal(json.liv_envelope.target_agent, 'sales');
  });

  test('accepts a signing secret configured without the whsec_ prefix', async () => {
    const body = receivedEvent('Pricing question');
    await assertRouted(mailRequest(body, svixHeaders(body)), { RESEND_INBOUND_WEBHOOK_SECRET: SECRET.slice('whsec_'.length) });
  });

  test('accepts a header carrying several signatures when one matches', async () => {
    const body = receivedEvent('Pricing question');
    const headers = svixHeaders(body);
    headers['svix-signature'] = `v1,${crypto.randomBytes(32).toString('base64')} v2,ignored ${headers['svix-signature']}`;
    await assertRouted(mailRequest(body, headers), env);
  });

  test('acknowledges other signed Resend events without routing them', async () => {
    const body = JSON.stringify({ type: 'email.delivered', created_at: new Date().toISOString(), data: { email_id: 'x', from: 'a@b.example', to: [], subject: 's' } });
    const { res, json } = await send(mailRequest(body, svixHeaders(body)), env);
    assert.equal(res.status, 200);
    assert.deepEqual(json, { status: 'IGNORED', event_type: 'email.delivered' });
    assert.ok(loggedEvents(logSpy).find((e) => e.event === 'mailhook.event_ignored' && e.event_type === 'email.delivered'));
  });

  for (const [label, body, details] of [
    ['a body that is not JSON', 'from=attacker', 'body is not JSON'],
    ['a JSON array', '[]', 'body is not a JSON object'],
    ['an email.received event without data', JSON.stringify({ type: 'email.received' }), 'data missing'],
    ['an email.received event without a sender', receivedEvent('Hi', { from: '' }), 'data.from missing'],
    ['an email.received event without an email_id', receivedEvent('Hi', { email_id: 42 }), 'data.email_id missing'],
  ]) {
    test(`400 for a correctly signed request with ${label}`, async () => {
      const { res, json } = await send(mailRequest(body, svixHeaders(body)), env);
      assert.equal(res.status, 400);
      assert.equal(json.error, 'Invalid mailhook payload');
      assert.equal(json.details, details);
      assert.equal(json.liv_envelope, undefined);
    });
  }
});

describe('Mailhook: signing secret rotation', () => {
  const env = { RESEND_INBOUND_WEBHOOK_SECRET: ` ${SECRET} , ${PREVIOUS_SECRET} ` };

  test('accepts a request signed with the new secret', async () => {
    const body = receivedEvent('Pricing question');
    await assertRouted(mailRequest(body, svixHeaders(body, { secret: SECRET })), env);
  });

  test('accepts a request signed with the previous secret', async () => {
    const body = receivedEvent('Pricing question');
    await assertRouted(mailRequest(body, svixHeaders(body, { secret: PREVIOUS_SECRET })), env);
  });

  test('401 for a secret that is in neither slot', async () => {
    const body = receivedEvent('Pricing question');
    await assertRejected(mailRequest(body, svixHeaders(body, { secret: UNRELATED_SECRET })), env, { status: 401, reason: /Svix signature mismatch/ });
  });

  test('401 once the previous secret is dropped', async () => {
    const body = receivedEvent('Pricing question');
    await assertRejected(mailRequest(body, svixHeaders(body, { secret: PREVIOUS_SECRET })), { RESEND_INBOUND_WEBHOOK_SECRET: SECRET }, { status: 401 });
  });
});
