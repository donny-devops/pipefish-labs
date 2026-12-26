/**
 * PipeFish Labs: Worker request-security tests (src/index.ts).
 * Imports the real Worker module (Node strips the TypeScript types) and calls its
 * fetch handler, so these cover the code that ships, not a copy of it.
 * Runner: node:test / node:assert
 */

import { test, describe, before, after } from 'node:test';
import assert from 'node:assert/strict';
import { createHmac } from 'node:crypto';

const worker = (await import('../src/index.ts')).default;

const SECRET = 'whsec_test_secret_unit_only';
const RETIRED_DEFAULT = 'whsec_pipefish_labs_default_edge_secret';
const ctx = { waitUntil() {}, passThroughOnException() {} };
const BODY = JSON.stringify({ event: 'invoice.overdue', invoice_id: 'inv_123' });

function sign(secret, body, timestamp = Math.floor(Date.now() / 1000)) {
  const v1 = createHmac('sha256', secret).update(`${timestamp}.${body}`).digest('hex');
  return `t=${timestamp},v1=${v1}`;
}

function webhook(agent, { body = BODY, signature, header = 'X-PipeFish-Signature' } = {}) {
  const headers = { 'Content-Type': 'application/json' };
  if (signature) headers[header] = signature;
  return new Request(`https://pipefishlabs.io/api/v1/webhooks/${agent}`, { method: 'POST', headers, body });
}

const env = (overrides = {}) => ({ ASSETS: { fetch: () => new Response('asset') }, ...overrides });

describe('Generic webhook authentication (/api/v1/webhooks/:agent_key)', () => {
  let originalConsoleError;
  before(() => { originalConsoleError = console.error; console.error = () => {}; });
  after(() => { console.error = originalConsoleError; });

  test('refuses every request when WEBHOOK_SECRET is unset, even with a signature', async () => {
    for (const secretValue of [undefined, '', ' , ']) {
      const res = await worker.fetch(webhook('finops', { signature: sign(SECRET, BODY) }), env({ WEBHOOK_SECRET: secretValue }), ctx);
      assert.equal(res.status, 503, `WEBHOOK_SECRET=${JSON.stringify(secretValue)}`);
    }
  });

  test('no longer accepts the retired public default secret', async () => {
    const forged = sign(RETIRED_DEFAULT, BODY);
    const unset = await worker.fetch(webhook('finops', { signature: forged }), env(), ctx);
    assert.equal(unset.status, 503);
    const configured = await worker.fetch(webhook('finops', { signature: forged }), env({ WEBHOOK_SECRET: SECRET }), ctx);
    assert.equal(configured.status, 401);
  });

  test('rejects a request with no signature header', async () => {
    const res = await worker.fetch(webhook('finops'), env({ WEBHOOK_SECRET: SECRET }), ctx);
    assert.equal(res.status, 401);
    const data = await res.json();
    assert.equal(data.error, 'Unauthorized webhook payload');
  });

  test('rejects a wrong signature, a tampered body and an expired timestamp', async () => {
    const cases = [
      webhook('finops', { signature: sign('whsec_test_secret_wrong', BODY) }),
      webhook('finops', { body: BODY.replace('inv_123', 'inv_999'), signature: sign(SECRET, BODY) }),
      webhook('finops', { signature: sign(SECRET, BODY, Math.floor(Date.now() / 1000) - 3600) }),
      webhook('finops', { signature: 'v1=deadbeef' }),
    ];
    for (const req of cases) {
      const res = await worker.fetch(req, env({ WEBHOOK_SECRET: SECRET }), ctx);
      assert.equal(res.status, 401);
    }
  });

  test('authenticates before routing, so unsigned probes cannot enumerate agents', async () => {
    const res = await worker.fetch(webhook('not-a-real-agent'), env({ WEBHOOK_SECRET: SECRET }), ctx);
    assert.equal(res.status, 401);
  });

  test('accepts a valid signature (202 Accepted), including the X-Signature alias and a rotated secret', async () => {
    const ok = await worker.fetch(webhook('finops', { signature: sign(SECRET, BODY) }), env({ WEBHOOK_SECRET: SECRET }), ctx);
    assert.equal(ok.status, 202);

    const alias = await worker.fetch(
      webhook('finops', { signature: sign(SECRET, BODY), header: 'X-Signature' }),
      env({ WEBHOOK_SECRET: SECRET }),
      ctx,
    );
    assert.equal(alias.status, 202);

    const rotated = await worker.fetch(
      webhook('finops', { signature: sign(SECRET, BODY) }),
      env({ WEBHOOK_SECRET: `whsec_test_secret_new, ${SECRET}` }),
      ctx,
    );
    assert.equal(rotated.status, 202);
  });

  test('rejects a non-numeric timestamp, which used to make the signature never expire', async () => {
    // Before the strict parser, t=abc became NaN, the drift check (NaN > 300) passed,
    // and an HMAC over "NaN.<body>" was accepted at any time.
    const neverExpires = `t=abc,v1=${createHmac('sha256', SECRET).update(`NaN.${BODY}`).digest('hex')}`;
    const ts = Math.floor(Date.now() / 1000);
    const lenient = `t=${ts}abc,v1=${createHmac('sha256', SECRET).update(`${ts}.${BODY}`).digest('hex')}`;
    const duplicateT = `t=${ts},t=${ts},v1=${createHmac('sha256', SECRET).update(`${ts}.${BODY}`).digest('hex')}`;
    for (const signature of [neverExpires, lenient, duplicateT]) {
      const res = await worker.fetch(webhook('finops', { signature }), env({ WEBHOOK_SECRET: SECRET }), ctx);
      assert.equal(res.status, 401, signature.slice(0, 24));
    }
  });

  test('rejects signatures that are not 64 hex characters', async () => {
    const ts = Math.floor(Date.now() / 1000);
    const good = sign(SECRET, BODY, ts).split('v1=')[1];
    for (const v1 of [good.slice(0, 63), `${good}00`, `0x${good.slice(2)}`, good.replace(/[0-9a-f]$/, 'z')]) {
      const res = await worker.fetch(webhook('finops', { signature: `t=${ts},v1=${v1}` }), env({ WEBHOOK_SECRET: SECRET }), ctx);
      assert.equal(res.status, 401, v1.slice(-8));
    }
  });

  test('accepts upper-case hex and any one valid v1 among several', async () => {
    const ts = Math.floor(Date.now() / 1000);
    const good = sign(SECRET, BODY, ts).split('v1=')[1];
    const wrong = sign('whsec_test_secret_wrong', BODY, ts).split('v1=')[1];
    for (const signature of [`t=${ts},v1=${good.toUpperCase()}`, `t=${ts},v1=${wrong},v1=${good}`, ` v1=${good} , t=${ts} `]) {
      const res = await worker.fetch(webhook('finops', { signature }), env({ WEBHOOK_SECRET: SECRET }), ctx);
      assert.equal(res.status, 202, signature.slice(0, 24));
    }
  });

  test('a signed request for an unknown agent still gets 400', async () => {
    const res = await worker.fetch(webhook('not-a-real-agent', { signature: sign(SECRET, BODY) }), env({ WEBHOOK_SECRET: SECRET }), ctx);
    assert.equal(res.status, 400);
  });
});

describe('Lead confirmation email (/api/v1/leads)', () => {
  let originalFetch;
  let sent;
  before(() => {
    originalFetch = globalThis.fetch;
    globalThis.fetch = async (url, init) => {
      sent.push({ url: String(url), body: JSON.parse(init.body) });
      return new Response('{}', { status: 200 });
    };
  });
  after(() => { globalThis.fetch = originalFetch; });

  async function submitLead(fields) {
    sent = [];
    const req = new Request('https://pipefishlabs.io/api/v1/leads', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ name: 'Jane Doe', email: 'jane@example.com', company: 'Acme', ...fields }),
    });
    const res = await worker.fetch(req, env({ RESEND_API_KEY: 'test_key_not_real' }), ctx);
    return { res, data: await res.json(), email: sent.find((c) => c.url === 'https://api.resend.com/emails')?.body };
  }

  test('names the selected plan from the server-side allowlist', async () => {
    const { data, email } = await submitLead({ plan: 'operations', tier: 'operations' });
    assert.equal(data.status, 'success');
    assert.equal(data.plan, 'operations');
    assert.match(email.html, /about the <strong>Operations<\/strong> plan/);
    assert.match(email.html, /intent=fit/);
    assert.doesNotMatch(email.html, /intent=audit|PQC Encrypted/);
  });

  test('maps legacy tier keys from older pages', async () => {
    const { data, email } = await submitLead({ tier: 'Growth' });
    assert.equal(data.plan, 'capture-recover');
    assert.match(email.html, /<strong>Capture \+ Recover<\/strong>/);
  });

  test('never puts request input into the email HTML', async () => {
    const payload = '<img src=x onerror=alert(1)><a href="https://evil.example">claim</a>';
    for (const fields of [{ tier: payload }, { plan: payload }, { plan: '__proto__' }, { plan: 'toString' }]) {
      const { data, email } = await submitLead(fields);
      assert.equal(data.status, 'success');
      assert.equal(data.plan, null);
      assert.doesNotMatch(email.html, /onerror|evil\.example|<img/);
      assert.doesNotMatch(email.html, /about the/);
    }
  });
});
