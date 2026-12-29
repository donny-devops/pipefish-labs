/**
 * PipeFish Labs — Voice webhook authentication
 * Routes under test (src/index.ts, sections 5a and 5b):
 *   POST /api/v1/webhooks/voice/twilio  — X-Twilio-Signature (HMAC-SHA1, auth token)
 *   POST /api/v1/webhooks/voice/vapi    — Vapi server URL secret (X-Vapi-Secret or Bearer)
 *
 * Drives the real Worker fetch handler. src/index.ts is imported directly, which
 * needs Node >= 22.18 (native TypeScript type stripping, no build step).
 *
 * The TWILIO_VECTORS signatures were produced with the official twilio-node helper
 * (twilio@5, `getExpectedTwilioSignature` / `getExpectedBodyHash`), so these tests
 * pin interoperability with Twilio's own signer, not only self-consistency.
 *
 * Runner: node:test / node:assert
 */

import { test, describe, before, beforeEach, afterEach, mock } from 'node:test';
import assert from 'node:assert/strict';
import crypto from 'node:crypto';

const TWILIO_URL = 'https://pipefishlabs.io/api/v1/webhooks/voice/twilio';
const VAPI_URL = 'https://pipefishlabs.io/api/v1/webhooks/voice/vapi';
const TWILIO_TOKEN = 'test_twilio_auth_token_0123456789';
const TWILIO_PREVIOUS_TOKEN = 'test_twilio_auth_token_previous_98765';
const VAPI_SECRET = 'test_vapi_server_secret_edge_suite';
const VAPI_PREVIOUS_SECRET = 'test_vapi_server_secret_previous';
const EXEC_CTX = { waitUntil() {}, passThroughOnException() {} };

const FORM_PARAMS = { CallSid: 'CA1234567890ABCDE', CallStatus: 'no-answer', From: '+14158675309', To: '+18005551212' };
const JSON_BODY = '{"CallSid":"CA1234567890ABCDE","CallStatus":"completed","From":"+14158675309"}';
const TWILIO_VECTORS = {
  form: 'x/8gbOiJoMAelh1zOE3rZiqIiC0=',
  formSignedWithPort: 'dRo71iONxdY8uHYTSX9X63AmjTw=',
  multiValue: 'RdT4qR6JkpCuBull9sEYRFr/Snc=',
  jsonBodyHash: 'be39a68db5f65f0b27609877c1efa02b2946ed928b172ce864493805cf72496f',
  json: 'PteSG2ZZmHHG5AB1yYP4NSweNlY=',
  legacyQuery: 'CzJAmTlt8es7ZSwCBDh54kTHdmM=',
  legacyQueryWithPort: 'Oddkfcwi4bLDfmxMJBwtSTNRhPs=',
  numericLegacyQuery: 'jMGZJly/x4oHs5907Wm3t7KSRJU=',
  bomJsonBodyHash: 'b35d770170aaca69d897bd8e5bb73f93bd307687a600255b21f0cf22be8f7fda',
  bomJson: 'sGuaOUJxKFbdH/KtI2TO+hJFmBo=',
};

const VAPI_PAYLOAD = JSON.stringify({
  message: {
    type: 'end-of-call-report',
    call: { id: 'vapi_call_test', customer: { number: '+14155550199' } },
    transcript: 'Caller asked about enterprise pricing.',
  },
});

let worker;
let warnSpy;

/** Independent Twilio signer used for cases the pinned vectors do not cover. */
function twilioSign(url, params, token = TWILIO_TOKEN) {
  const data = Object.keys(params)
    .sort()
    .reduce((acc, key) => {
      const values = Array.isArray(params[key]) ? [...new Set(params[key])].sort() : [params[key]];
      return acc + values.map((v) => key + v).join('');
    }, url);
  return crypto.createHmac('sha1', token).update(Buffer.from(data, 'utf-8')).digest('base64');
}

function formBody(params) {
  const usp = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    for (const v of Array.isArray(value) ? value : [value]) usp.append(key, v);
  }
  return usp.toString();
}

function twilioRequest(body, headers = {}, url = TWILIO_URL, contentType = 'application/x-www-form-urlencoded') {
  return new Request(url, { method: 'POST', headers: { 'Content-Type': contentType, ...headers }, body });
}

function vapiRequest(headers = {}, body = VAPI_PAYLOAD) {
  return new Request(VAPI_URL, { method: 'POST', headers: { 'Content-Type': 'application/json', ...headers }, body });
}

function loggedEvents() {
  return warnSpy.mock.calls.map((call) => JSON.parse(call.arguments[0]));
}

async function assertRejected(request, env, { status, provider, reason }) {
  const res = await worker.fetch(request, env, EXEC_CTX);
  assert.equal(res.status, status);
  assert.match(res.headers.get('Content-Type') ?? '', /application\/json/, 'a rejection must not render TwiML');
  const json = await res.json();
  if (status === 401) {
    assert.equal(json.error, 'Unauthorized webhook payload');
    if (reason) assert.match(json.details, reason);
    const event = loggedEvents().find((e) => e.event === 'webhook.signature_rejected');
    assert.ok(event, 'expected a structured webhook.signature_rejected warning');
    assert.equal(event.provider, provider);
    assert.equal(event.status, 401);
  } else {
    assert.equal(json.error, 'Webhook receiver unavailable');
    const event = loggedEvents().find((e) => e.event === 'webhook.secret_unconfigured');
    assert.ok(event, 'expected a structured webhook.secret_unconfigured warning');
    assert.equal(event.provider, provider);
    assert.equal(event.status, 503);
  }
  assert.equal(json.carrier, undefined, 'a rejected payload must not be processed');
  return json;
}

before(async () => {
  assert.ok(
    process.features.typescript,
    'tests/voice_webhook_auth.test.js imports src/index.ts directly and needs Node >= 22.18 (native TypeScript type stripping).',
  );
  ({ default: worker } = await import('../src/index.ts'));
});

beforeEach(() => {
  warnSpy = mock.method(console, 'warn', () => {});
});

afterEach(() => {
  mock.restoreAll();
});

describe('Twilio voice webhook: fails closed without TWILIO_AUTH_TOKEN', () => {
  for (const [label, token] of [['unset', undefined], ['empty', ''], ['whitespace', '   '], ['separators only', ' , ']]) {
    test(`returns 503 when the auth token is ${label}, even for a correctly signed request`, async () => {
      const req = twilioRequest(formBody(FORM_PARAMS), { 'X-Twilio-Signature': TWILIO_VECTORS.form });
      const json = await assertRejected(req, { TWILIO_AUTH_TOKEN: token }, { status: 503, provider: 'twilio' });
      assert.equal(json.details, undefined, 'the 503 body must stay generic');
      const event = loggedEvents().find((e) => e.event === 'webhook.secret_unconfigured');
      assert.match(event.remediation, /wrangler secret put TWILIO_AUTH_TOKEN/);
    });
  }
});

describe('Twilio voice webhook: rejects unauthenticated requests', () => {
  const env = { TWILIO_AUTH_TOKEN: TWILIO_TOKEN };

  test('401 when X-Twilio-Signature is missing', async () => {
    await assertRejected(twilioRequest(formBody(FORM_PARAMS)), env, {
      status: 401, provider: 'twilio', reason: /Missing X-Twilio-Signature/,
    });
  });

  for (const [label, header] of [['empty', ''], ['not base64', 'not-a-signature!'], ['wrong length', 'AAAA'], ['hex digest', 'a'.repeat(40)]]) {
    test(`401 when X-Twilio-Signature is malformed (${label})`, async () => {
      await assertRejected(twilioRequest(formBody(FORM_PARAMS), { 'X-Twilio-Signature': header }), env, {
        status: 401, provider: 'twilio', reason: /Malformed X-Twilio-Signature/,
      });
    });
  }

  test('401 when signed with a different auth token', async () => {
    const sig = twilioSign(TWILIO_URL, FORM_PARAMS, 'some_other_account_token');
    await assertRejected(twilioRequest(formBody(FORM_PARAMS), { 'X-Twilio-Signature': sig }), env, {
      status: 401, provider: 'twilio', reason: /signature mismatch/,
    });
  });

  test('401 when a signed form parameter is tampered with', async () => {
    const tampered = formBody({ ...FORM_PARAMS, CallStatus: 'completed' });
    await assertRejected(twilioRequest(tampered, { 'X-Twilio-Signature': TWILIO_VECTORS.form }), env, {
      status: 401, provider: 'twilio', reason: /signature mismatch/,
    });
  });

  test('401 when an unsigned form parameter is added', async () => {
    const extended = formBody({ ...FORM_PARAMS, Injected: '1' });
    await assertRejected(twilioRequest(extended, { 'X-Twilio-Signature': TWILIO_VECTORS.form }), env, {
      status: 401, provider: 'twilio', reason: /signature mismatch/,
    });
  });

  test('401 when the signature was computed for a different URL', async () => {
    const sig = twilioSign('https://attacker.example/api/v1/webhooks/voice/twilio', FORM_PARAMS);
    await assertRejected(twilioRequest(formBody(FORM_PARAMS), { 'X-Twilio-Signature': sig }), env, {
      status: 401, provider: 'twilio', reason: /signature mismatch/,
    });
  });

  test('401 when a JSON body carries no signed bodySHA256', async () => {
    const sig = twilioSign(TWILIO_URL, {});
    await assertRejected(twilioRequest(JSON_BODY, { 'X-Twilio-Signature': sig }, TWILIO_URL, 'application/json'), env, {
      status: 401, provider: 'twilio', reason: /not covered by the signature/,
    });
  });

  test('401 when a JSON body does not match the signed bodySHA256', async () => {
    const url = `${TWILIO_URL}?bodySHA256=${TWILIO_VECTORS.jsonBodyHash}`;
    const tampered = JSON_BODY.replace('completed', 'no-answer');
    await assertRejected(twilioRequest(tampered, { 'X-Twilio-Signature': TWILIO_VECTORS.json }, url, 'application/json'), env, {
      status: 401, provider: 'twilio', reason: /bodySHA256/,
    });
  });
});

describe('Twilio voice webhook: accepts genuine Twilio requests', () => {
  const env = { TWILIO_AUTH_TOKEN: TWILIO_TOKEN };

  async function assertTwiml(request, envOverride = env) {
    const res = await worker.fetch(request, envOverride, EXEC_CTX);
    assert.equal(res.status, 200);
    assert.match(res.headers.get('Content-Type'), /text\/xml/);
    const body = await res.text();
    assert.ok(body.includes('<Response>') && body.includes('<Say voice="Polly.Danielle-Neural">'));
    assert.equal(loggedEvents().length, 0, 'an accepted request must not log a rejection');
    return res;
  }

  test('form-encoded request signed by twilio-node is accepted and routed', async () => {
    const res = await assertTwiml(twilioRequest(formBody(FORM_PARAMS), { 'X-Twilio-Signature': TWILIO_VECTORS.form }));
    assert.equal(res.headers.get('X-PipeFish-Agent'), 'missedcalltextback');
    assert.equal(res.headers.get('X-PipeFish-CallSid'), FORM_PARAMS.CallSid);
  });

  test('signature computed over the URL with an explicit :443 is accepted', async () => {
    await assertTwiml(twilioRequest(formBody(FORM_PARAMS), { 'X-Twilio-Signature': TWILIO_VECTORS.formSignedWithPort }));
  });

  test('repeated parameters are signed with sorted distinct values (twilio-node vector)', async () => {
    const params = { CallSid: 'CA1', CallStatus: 'ringing', Digits: ['9', '1', '9'], From: '+1' };
    await assertTwiml(twilioRequest(formBody(params), { 'X-Twilio-Signature': TWILIO_VECTORS.multiValue }));
  });

  test('JSON request with a matching signed bodySHA256 is accepted (twilio-node vector)', async () => {
    const url = `${TWILIO_URL}?bodySHA256=${TWILIO_VECTORS.jsonBodyHash}`;
    const res = await assertTwiml(twilioRequest(JSON_BODY, { 'X-Twilio-Signature': TWILIO_VECTORS.json }, url, 'application/json'));
    assert.equal(res.headers.get('X-PipeFish-Agent'), 'receptionist');
  });

  test('query signed in the legacy querystring form is accepted (twilio-node vector)', async () => {
    // WHATWG leaves "/:@" raw in the query; the legacy form percent-encodes them and groups repeated
    // names, so only the legacy URL candidate (path=a%2Fb%3Ac%40d&path=z&tag=x) can match this vector.
    const url = `${TWILIO_URL}?path=a/b:c@d&tag=x&path=z`;
    assert.notEqual(twilioSign(url, FORM_PARAMS), TWILIO_VECTORS.legacyQuery, 'vector must not match the raw URL');
    await assertTwiml(twilioRequest(formBody(FORM_PARAMS), { 'X-Twilio-Signature': TWILIO_VECTORS.legacyQuery }, url));
  });

  test('query signed in the legacy form over a URL with an explicit :443 is accepted', async () => {
    // Signed over https://pipefishlabs.io:443/...?path=a%2Fb%3Ac%40d&path=z&tag=x: the port and the
    // legacy query encoding must survive together in one candidate.
    const url = `${TWILIO_URL}?path=a/b:c@d&tag=x&path=z`;
    await assertTwiml(twilioRequest(formBody(FORM_PARAMS), { 'X-Twilio-Signature': TWILIO_VECTORS.legacyQueryWithPort }, url));
  });

  test('legacy query with integer-like names uses object key order (twilio-node vector)', async () => {
    // querystring.parse builds a plain object, so "1" sorts before "2" whatever the received order:
    // Twilio signed ?1=c%2Fd&2=a%2Fb&tag=x for a request that arrives as ?2=a/b&1=c/d&tag=x.
    const url = `${TWILIO_URL}?2=a/b&1=c/d&tag=x`;
    assert.notEqual(twilioSign(`${TWILIO_URL}?2=a%2Fb&1=c%2Fd&tag=x`, FORM_PARAMS), TWILIO_VECTORS.numericLegacyQuery,
      'vector must not match the insertion-order re-encoding');
    await assertTwiml(twilioRequest(formBody(FORM_PARAMS), { 'X-Twilio-Signature': TWILIO_VECTORS.numericLegacyQuery }, url));
  });

  test('a signed bodySHA256 body is parsed as JSON whatever the unsigned Content-Type says', async () => {
    // Content-Type is not signed. Relabelling a captured JSON callback as form-encoded must not swap
    // its signed CallSid/CallStatus for defaults and re-route the call to another agent.
    const body = '{"CallSid":"CA0123456789MISSED","CallStatus":"no-answer","From":"+14158675309"}';
    const hash = crypto.createHash('sha256').update(body).digest('hex');
    const url = `${TWILIO_URL}?bodySHA256=${hash}`;
    const signature = twilioSign(url, {});
    for (const contentType of ['application/json', 'application/x-www-form-urlencoded', 'text/plain']) {
      const res = await assertTwiml(twilioRequest(body, { 'X-Twilio-Signature': signature }, url, contentType));
      assert.equal(res.headers.get('X-PipeFish-Agent'), 'missedcalltextback', contentType);
      assert.equal(res.headers.get('X-PipeFish-CallSid'), 'CA0123456789MISSED', contentType);
    }
  });

  test('JSON body starting with a UTF-8 BOM is hashed as received (twilio-node vector)', async () => {
    // request.text() drops the BOM, so hashing a decoded copy would never match the signed bodySHA256.
    const body = Buffer.concat([Buffer.from([0xef, 0xbb, 0xbf]), Buffer.from(JSON_BODY)]);
    assert.equal(crypto.createHash('sha256').update(body).digest('hex'), TWILIO_VECTORS.bomJsonBodyHash);
    const url = `${TWILIO_URL}?bodySHA256=${TWILIO_VECTORS.bomJsonBodyHash}`;
    await assertTwiml(twilioRequest(body, { 'X-Twilio-Signature': TWILIO_VECTORS.bomJson }, url, 'application/json'));
  });

  test('either token is accepted while rotating to the secondary auth token', async () => {
    const rotatingEnv = { TWILIO_AUTH_TOKEN: `${TWILIO_PREVIOUS_TOKEN}, ${TWILIO_TOKEN}` };
    await assertTwiml(twilioRequest(formBody(FORM_PARAMS), { 'X-Twilio-Signature': TWILIO_VECTORS.form }), rotatingEnv);
    const oldSig = twilioSign(TWILIO_URL, FORM_PARAMS, TWILIO_PREVIOUS_TOKEN);
    await assertTwiml(twilioRequest(formBody(FORM_PARAMS), { 'X-Twilio-Signature': oldSig }), rotatingEnv);
  });
});

describe('Twilio voice webhook: rejects signed callbacks it cannot route unambiguously', () => {
  // X-Twilio-Signature covers the concatenation of sorted name+value pairs, with no separator. So the
  // same signature also verifies a body whose characters are moved between a name and its value, or
  // between neighbouring parameters, and it does not cover the order of a repeated name's values.
  // twilio-node's validateRequest accepts these bodies too, so the handler must refuse to guess.
  const env = { TWILIO_AUTH_TOKEN: TWILIO_TOKEN };

  async function assertInvalidCallback(request, reason) {
    const res = await worker.fetch(request, env, EXEC_CTX);
    assert.equal(res.status, 400);
    assert.match(res.headers.get('Content-Type') ?? '', /application\/json/, 'a rejection must not render TwiML');
    assert.equal(res.headers.get('X-PipeFish-Agent'), null, 'a rejected callback must not be routed');
    const json = await res.json();
    assert.equal(json.error, 'Invalid Twilio callback');
    assert.match(json.details, reason);
    const event = loggedEvents().find((e) => e.event === 'webhook.payload_rejected');
    assert.ok(event, 'expected a structured webhook.payload_rejected warning');
    assert.equal(event.provider, 'twilio');
    assert.equal(event.status, 400);
    assert.match(event.reason, reason);
  }

  const encoded = (pairs) => pairs.map(([k, v]) => `${encodeURIComponent(k)}=${encodeURIComponent(v)}`).join('&');

  test('a CallStatus name/value boundary moved under the same signature is rejected', async () => {
    const split = { CallSid: FORM_PARAMS.CallSid, 'CallStatusno-': 'answer', From: FORM_PARAMS.From, To: FORM_PARAMS.To };
    assert.equal(twilioSign(TWILIO_URL, split), TWILIO_VECTORS.form, 'the genuine signature must still verify');
    await assertInvalidCallback(twilioRequest(formBody(split), { 'X-Twilio-Signature': TWILIO_VECTORS.form }), /CallStatus/);
  });

  test('a CallStatus folded into the CallSid value under the same signature is rejected', async () => {
    const merged = { CallSid: `${FORM_PARAMS.CallSid}CallStatus${FORM_PARAMS.CallStatus}`, From: FORM_PARAMS.From, To: FORM_PARAMS.To };
    assert.equal(twilioSign(TWILIO_URL, merged), TWILIO_VECTORS.form, 'the genuine signature must still verify');
    await assertInvalidCallback(twilioRequest(formBody(merged), { 'X-Twilio-Signature': TWILIO_VECTORS.form }), /CallStatus/);
  });

  test('repeated CallStatus values, whose order the signature does not cover, are rejected', async () => {
    const signature = twilioSign(TWILIO_URL, { ...FORM_PARAMS, CallStatus: ['no-answer', 'completed'] });
    for (const order of [['completed', 'no-answer'], ['no-answer', 'completed']]) {
      const body = encoded([['CallSid', FORM_PARAMS.CallSid], ...order.map((v) => ['CallStatus', v]), ['From', FORM_PARAMS.From], ['To', FORM_PARAMS.To]]);
      await assertInvalidCallback(twilioRequest(body, { 'X-Twilio-Signature': signature }), /CallStatus/);
    }
  });

  test('repeated CallSid values are rejected', async () => {
    const params = { ...FORM_PARAMS, CallSid: ['CA1111', 'CA2222'] };
    const body = encoded([['CallSid', 'CA2222'], ['CallSid', 'CA1111'], ['CallStatus', 'no-answer'], ['From', FORM_PARAMS.From], ['To', FORM_PARAMS.To]]);
    await assertInvalidCallback(twilioRequest(body, { 'X-Twilio-Signature': twilioSign(TWILIO_URL, params) }), /CallSid/);
  });

  test('a signed form with no CallStatus, or an unknown one, is rejected', async () => {
    const missing = { CallSid: FORM_PARAMS.CallSid, From: FORM_PARAMS.From };
    await assertInvalidCallback(twilioRequest(formBody(missing), { 'X-Twilio-Signature': twilioSign(TWILIO_URL, missing) }), /CallStatus/);
    const unknown = { ...FORM_PARAMS, CallStatus: 'no-answerCalled' };
    await assertInvalidCallback(twilioRequest(formBody(unknown), { 'X-Twilio-Signature': twilioSign(TWILIO_URL, unknown) }), /CallStatus/);
  });

  test('a signed form with no CallSid, or one that is not a call SID, is rejected', async () => {
    const missing = { CallStatus: 'no-answer', From: FORM_PARAMS.From };
    await assertInvalidCallback(twilioRequest(formBody(missing), { 'X-Twilio-Signature': twilioSign(TWILIO_URL, missing) }), /CallSid/);
    const malformed = { ...FORM_PARAMS, CallSid: 'CA12 34' };
    await assertInvalidCallback(twilioRequest(formBody(malformed), { 'X-Twilio-Signature': twilioSign(TWILIO_URL, malformed) }), /CallSid/);
  });

  test('an empty signed body is rejected instead of being routed with defaults', async () => {
    await assertInvalidCallback(twilioRequest('', { 'X-Twilio-Signature': twilioSign(TWILIO_URL, {}) }), /CallStatus/);
  });

  test('a signed bodySHA256 JSON body without routing fields, or that is not JSON, is rejected', async () => {
    for (const body of ['{"CallSid":"CA0123456789ABCDEF","From":"+14158675309"}', '{"CallSid":"CA01","CallStatus":7}', 'CallStatus=no-answer']) {
      const url = `${TWILIO_URL}?bodySHA256=${crypto.createHash('sha256').update(body).digest('hex')}`;
      await assertInvalidCallback(twilioRequest(body, { 'X-Twilio-Signature': twilioSign(url, {}) }, url, 'application/json'), /CallStatus|JSON/);
    }
  });
});

describe('Vapi voice webhook: fails closed without VAPI_WEBHOOK_SECRET', () => {
  for (const [label, secret] of [['unset', undefined], ['empty', ''], ['whitespace', '  ']]) {
    test(`returns 503 when the secret is ${label}, even with a matching header`, async () => {
      const json = await assertRejected(vapiRequest({ 'X-Vapi-Secret': VAPI_SECRET }), { VAPI_WEBHOOK_SECRET: secret }, {
        status: 503, provider: 'vapi',
      });
      assert.equal(json.details, undefined, 'the 503 body must stay generic');
      const event = loggedEvents().find((e) => e.event === 'webhook.secret_unconfigured');
      assert.match(event.remediation, /wrangler secret put VAPI_WEBHOOK_SECRET/);
    });
  }
});

describe('Vapi voice webhook: rejects unauthenticated requests', () => {
  const env = { VAPI_WEBHOOK_SECRET: VAPI_SECRET };

  test('401 when no secret header or Bearer credential is sent', async () => {
    await assertRejected(vapiRequest(), env, { status: 401, provider: 'vapi', reason: /Missing X-Vapi-Secret/ });
  });

  test('401 when X-Vapi-Secret is wrong', async () => {
    await assertRejected(vapiRequest({ 'X-Vapi-Secret': 'not-the-secret' }), env, {
      status: 401, provider: 'vapi', reason: /Vapi secret mismatch/,
    });
  });

  test('401 when X-Vapi-Secret is a prefix of the real secret', async () => {
    await assertRejected(vapiRequest({ 'X-Vapi-Secret': VAPI_SECRET.slice(0, -1) }), env, {
      status: 401, provider: 'vapi', reason: /Vapi secret mismatch/,
    });
  });

  test('401 when the Bearer credential is wrong', async () => {
    await assertRejected(vapiRequest({ Authorization: 'Bearer not-the-secret' }), env, {
      status: 401, provider: 'vapi', reason: /Vapi secret mismatch/,
    });
  });

  test('401 when Authorization uses a scheme other than Bearer', async () => {
    await assertRejected(vapiRequest({ Authorization: `Basic ${VAPI_SECRET}` }), env, {
      status: 401, provider: 'vapi', reason: /Missing X-Vapi-Secret/,
    });
  });

  test('a present but empty X-Vapi-Secret is authoritative and is not rescued by a valid Bearer', async () => {
    await assertRejected(vapiRequest({ 'X-Vapi-Secret': '', Authorization: `Bearer ${VAPI_SECRET}` }), env, {
      status: 401, provider: 'vapi', reason: /Missing X-Vapi-Secret/,
    });
  });
});

describe('Vapi voice webhook: accepts authenticated requests', () => {
  const env = { VAPI_WEBHOOK_SECRET: VAPI_SECRET };

  async function assertAccepted(request, envOverride = env) {
    const res = await worker.fetch(request, envOverride, EXEC_CTX);
    assert.equal(res.status, 200);
    const json = await res.json();
    assert.equal(json.status, 'ACCEPTED');
    assert.equal(json.carrier, 'vapi_neural_voice');
    assert.equal(json.message_type, 'end-of-call-report');
    assert.equal(json.transcript_summary, 'Caller asked about enterprise pricing.');
    assert.equal(loggedEvents().length, 0, 'an accepted request must not log a rejection');
  }

  test('matching X-Vapi-Secret is accepted', async () => {
    await assertAccepted(vapiRequest({ 'X-Vapi-Secret': VAPI_SECRET }));
  });

  test('matching Bearer credential is accepted', async () => {
    await assertAccepted(vapiRequest({ Authorization: `Bearer ${VAPI_SECRET}` }));
  });

  test('either secret is accepted during rotation', async () => {
    const rotatingEnv = { VAPI_WEBHOOK_SECRET: `${VAPI_SECRET},${VAPI_PREVIOUS_SECRET}` };
    await assertAccepted(vapiRequest({ 'X-Vapi-Secret': VAPI_PREVIOUS_SECRET }), rotatingEnv);
    await assertAccepted(vapiRequest({ 'X-Vapi-Secret': VAPI_SECRET }), rotatingEnv);
  });

  test('an authenticated but malformed JSON body returns 400', async () => {
    const res = await worker.fetch(vapiRequest({ 'X-Vapi-Secret': VAPI_SECRET }, '{not json'), env, EXEC_CTX);
    assert.equal(res.status, 400);
    assert.equal((await res.json()).error, 'Invalid Vapi webhook payload');
  });
});
