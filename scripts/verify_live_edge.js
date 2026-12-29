#!/usr/bin/env node
/**
 * PipeFish Labs - Live Edge Verification Script (Node.js)
 *
 * Verifies all 10 live production edge endpoints at https://pipefishlabs.io.
 * Pure Node.js using native fetch.
 */

import crypto from 'node:crypto';

const base = 'https://pipefishlabs.io';

/**
 * Voice webhooks and the mailhook fail closed. With TWILIO_AUTH_TOKEN / VAPI_WEBHOOK_SECRET /
 * RESEND_INBOUND_WEBHOOK_SECRET exported locally the script signs its requests and expects 200;
 * without them it expects the unsigned request to be rejected (401, or 503 while the Worker secret
 * is unset).
 */
const firstSecret = (raw) => (raw ?? '').split(',').map((s) => s.trim()).find(Boolean);

/** X-Twilio-Signature: base64 HMAC-SHA1(auth token, URL + sorted name/value pairs). */
function twilioSignature(authToken, url, params) {
  const data = [...new Set(params.keys())]
    .sort()
    .reduce((acc, key) => acc + [...new Set(params.getAll(key))].sort().map((v) => key + v).join(''), url);
  return crypto.createHmac('sha1', authToken).update(Buffer.from(data, 'utf-8')).digest('base64');
}

/**
 * Svix signature (Resend webhooks): base64 HMAC-SHA256(base64-decoded whsec_ secret, "<id>.<ts>.<body>").
 * Signs bytes, as the Worker verifies request.arrayBuffer(): a Buffer body is used as-is, a string as UTF-8.
 */
function svixSignature(secret, id, timestamp, body) {
  const key = Buffer.from(secret.replace(/^whsec_/, ''), 'base64');
  const bodyBytes = Buffer.isBuffer(body) ? body : Buffer.from(body, 'utf8');
  const signedContent = Buffer.concat([Buffer.from(`${id}.${timestamp}.`, 'utf8'), bodyBytes]);
  return `v1,${crypto.createHmac('sha256', key).update(signedContent).digest('base64')}`;
}

async function expectFailClosed(label, res) {
  if (res.status !== 401 && res.status !== 503) {
    throw new Error(`${label} Expected 401/503 for an unsigned request, got ${res.status}`);
  }
  const body = await res.json();
  if (body.error !== 'Unauthorized webhook payload' && body.error !== 'Webhook receiver unavailable') {
    throw new Error(`${label} Unexpected rejection body: ${JSON.stringify(body)}`);
  }
  return res.status === 503 ? 'secret not set on the Worker' : 'unsigned request rejected';
}

export async function testEndpoints() {
  console.log(`Testing live PipeFish Cloudflare edge deployment at ${base} ...\n`);

  // 1. API Docs
  const res1 = await fetch(`${base}/api-docs/`, { headers: { 'User-Agent': 'PipeFishVerifier/1.0' } });
  const body1 = await res1.text();
  if (res1.status !== 200) throw new Error(`1. Expected 200, got ${res1.status}`);
  if (!body1.toLowerCase().includes('scalar')) throw new Error('Scalar not found in /api-docs/');
  console.log(`[PASS] 1. GET  /api-docs/                    -> HTTP ${res1.status} (Scalar UI rendered, ${body1.length} bytes)`);

  // 2. Trust Center
  const res2 = await fetch(`${base}/trust/`, { headers: { 'User-Agent': 'PipeFishVerifier/1.0' } });
  const body2 = await res2.text();
  if (res2.status !== 200) throw new Error(`2. Expected 200, got ${res2.status}`);
  if (!body2.includes('Enterprise Trust Center')) throw new Error('Trust Center header missing');
  console.log(`[PASS] 2. GET  /trust/                       -> HTTP ${res2.status} (Trust Center rendered, ${body2.length} bytes)`);

  // 3. Booking / Leads Endpoint
  // Sends a payload that must fail validation, so a production check proves the
  // endpoint is live and validating without storing a lead or emailing the team.
  const leadPayload = JSON.stringify({ name: 'Edge Verifier', email: 'verifier@example.com', company: 'PipeFish Labs', plan: 'not-a-plan' });
  const res3 = await fetch(`${base}/api/v1/leads`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', 'User-Agent': 'PipeFishVerifier/1.0' },
    body: leadPayload,
  });
  const leadResp = await res3.json();
  if (res3.status !== 400) throw new Error(`3. Expected 400 for an invalid plan, got ${res3.status}`);
  if (leadResp.error !== 'validation_failed' || leadResp.fields?.plan !== 'not_allowed') {
    throw new Error(`3. Expected validation_failed with plan not_allowed, got ${JSON.stringify(leadResp)}`);
  }
  console.log(`[PASS] 3. POST /api/v1/leads                 -> HTTP ${res3.status} (plan allowlist enforced, nothing stored)`);

  // 4. Twilio Voice Webhook (X-Twilio-Signature)
  const twUrl = `${base}/api/v1/webhooks/voice/twilio`;
  const twParams = new URLSearchParams({ From: '+14155552671', CallSid: 'CAtest123', CallStatus: 'ringing' });
  const twilioToken = firstSecret(process.env.TWILIO_AUTH_TOKEN);
  const twHeaders = { 'Content-Type': 'application/x-www-form-urlencoded', 'User-Agent': 'TwilioProxy/1.1' };
  if (twilioToken) twHeaders['X-Twilio-Signature'] = twilioSignature(twilioToken, twUrl, twParams);
  const res4 = await fetch(twUrl, { method: 'POST', headers: twHeaders, body: twParams.toString() });
  if (twilioToken) {
    const twBody = await res4.text();
    if (res4.status !== 200) throw new Error(`4. Expected 200, got ${res4.status}`);
    if (!twBody.includes('<Response>') || !twBody.includes('<Say voice="Polly.Danielle-Neural">')) {
      throw new Error('TwiML XML response malformed');
    }
    console.log(`[PASS] 4. POST /api/v1/webhooks/voice/twilio -> HTTP ${res4.status} (signed; TwiML Voice XML valid)`);
  } else {
    const outcome = await expectFailClosed('4.', res4);
    console.log(`[PASS] 4. POST /api/v1/webhooks/voice/twilio -> HTTP ${res4.status} (fail-closed: ${outcome}; export TWILIO_AUTH_TOKEN to test the signed path)`);
  }

  // 5. Vapi Voice Webhook (X-Vapi-Secret)
  const vapiPayload = JSON.stringify({
    type: 'end-of-call-report',
    call: { customer: { number: '+14155552671' }, transcript: 'Test transcript' },
  });
  const vapiSecret = firstSecret(process.env.VAPI_WEBHOOK_SECRET);
  const vapiHeaders = { 'Content-Type': 'application/json', 'User-Agent': 'VapiWebhook/1.0' };
  if (vapiSecret) vapiHeaders['X-Vapi-Secret'] = vapiSecret;
  const res5 = await fetch(`${base}/api/v1/webhooks/voice/vapi`, { method: 'POST', headers: vapiHeaders, body: vapiPayload });
  if (vapiSecret) {
    const vapiResp = await res5.json();
    if (res5.status !== 200) throw new Error(`5. Expected 200, got ${res5.status}`);
    if (!['ACCEPTED', 'ingested'].includes(vapiResp.status)) throw new Error(`Unexpected vapi status: ${vapiResp.status}`);
    console.log(`[PASS] 5. POST /api/v1/webhooks/voice/vapi   -> HTTP ${res5.status} (signed; Carrier: ${vapiResp.carrier}, Status: ${vapiResp.status})`);
  } else {
    const outcome = await expectFailClosed('5.', res5);
    console.log(`[PASS] 5. POST /api/v1/webhooks/voice/vapi   -> HTTP ${res5.status} (fail-closed: ${outcome}; export VAPI_WEBHOOK_SECRET to test the signed path)`);
  }

  // 6. Status Page UI
  const res6 = await fetch(`${base}/status/`, { headers: { 'User-Agent': 'PipeFishVerifier/1.0' } });
  const statusBody = await res6.text();
  if (res6.status !== 200) throw new Error(`6. Expected 200, got ${res6.status}`);
  if (!statusBody.includes('Live Edge Mesh Status')) throw new Error('Status page title missing');
  console.log(`[PASS] 6. GET  /status/                      -> HTTP ${res6.status} (Status Dashboard rendered, ${statusBody.length} bytes)`);

  // 7. Mesh Status API Endpoint
  const res7 = await fetch(`${base}/api/v1/status`, { headers: { 'User-Agent': 'PipeFishVerifier/1.0' } });
  const apiStatus = await res7.json();
  if (res7.status !== 200) throw new Error(`7. Expected 200, got ${res7.status}`);
  if (apiStatus.status !== 'OPERATIONAL') throw new Error(`Expected OPERATIONAL, got ${apiStatus.status}`);
  if (apiStatus.total_registered_agents !== 26) throw new Error(`Expected 26 agents, got ${apiStatus.total_registered_agents}`);
  console.log(
    `[PASS] 7. GET  /api/v1/status                 -> HTTP ${res7.status} (Mesh: ${apiStatus.status}, Swarms: ${Object.keys(apiStatus.swarms).length}, Agents: ${apiStatus.total_registered_agents})`
  );

  // 8. Chaos Status API Endpoint
  const res8 = await fetch(`${base}/api/v1/chaos/status`, { headers: { 'User-Agent': 'PipeFishVerifier/1.0' } });
  const chaosStatus = await res8.json();
  if (res8.status !== 200) throw new Error(`8. Expected 200, got ${res8.status}`);
  if (chaosStatus.mesh_health !== 'OPERATIONAL') throw new Error(`Expected OPERATIONAL, got ${chaosStatus.mesh_health}`);
  if (chaosStatus.self_healing_engine !== 'ACTIVE') throw new Error(`Expected ACTIVE, got ${chaosStatus.self_healing_engine}`);
  console.log(`[PASS] 8. GET  /api/v1/chaos/status           -> HTTP ${res8.status} (Mesh: ${chaosStatus.mesh_health}, Engine: ${chaosStatus.self_healing_engine})`);

  // 9. Chaos Injection API Endpoint
  const chaosPayload = JSON.stringify({ fault_type: 'packet_loss', target: 'IAD_Edge_PoP' });
  const res9 = await fetch(`${base}/api/v1/chaos/inject`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', 'User-Agent': 'PipeFishVerifier/1.0' },
    body: chaosPayload,
  });
  const chaosInject = await res9.json();
  if (res9.status !== 200) throw new Error(`9. Expected 200, got ${res9.status}`);
  if (chaosInject.status !== 'CHAOS_INJECTED') throw new Error(`Expected CHAOS_INJECTED, got ${chaosInject.status}`);
  if (chaosInject.mesh_status !== 'SELF_HEALED') throw new Error(`Expected SELF_HEALED, got ${chaosInject.mesh_status}`);
  console.log(
    `[PASS] 9. POST /api/v1/chaos/inject           -> HTTP ${res9.status} (Fault: ${chaosInject.fault_type}, Failover: ${chaosInject.ebpf_reroute.failover_latency_ms}ms, Status: ${chaosInject.mesh_status})`
  );

  // 10. Resend Inbound Mailhook (Svix signature)
  const mailPayload = JSON.stringify({
    type: 'email.received',
    created_at: new Date().toISOString(),
    data: {
      email_id: crypto.randomUUID(),
      created_at: new Date().toISOString(),
      from: 'Edge Verifier <verifier@pipefishlabs.io>',
      to: ['support-inbound@pipefishlabs.io'],
      bcc: [],
      cc: [],
      received_for: ['support-inbound@pipefishlabs.io'],
      message_id: `<${crypto.randomUUID()}@pipefishlabs.io>`,
      subject: 'Edge verification: pricing question',
      attachments: [],
    },
  });
  const resendSecret = firstSecret(process.env.RESEND_INBOUND_WEBHOOK_SECRET);
  const mailHeaders = { 'Content-Type': 'application/json', 'User-Agent': 'PipeFishVerifier/1.0' };
  if (resendSecret) {
    const msgId = `msg_${crypto.randomUUID().replaceAll('-', '')}`;
    const timestamp = Math.floor(Date.now() / 1000);
    mailHeaders['svix-id'] = msgId;
    mailHeaders['svix-timestamp'] = String(timestamp);
    mailHeaders['svix-signature'] = svixSignature(resendSecret, msgId, timestamp, mailPayload);
  }
  const res10 = await fetch(`${base}/api/v1/mailhooks/inbound`, { method: 'POST', headers: mailHeaders, body: mailPayload });
  if (resendSecret) {
    const mailResp = await res10.json();
    if (res10.status !== 200) throw new Error(`10. Expected 200, got ${res10.status}`);
    if (mailResp.status !== 'ROUTED') throw new Error(`10. Expected ROUTED, got ${mailResp.status}`);
    console.log(`[PASS] 10. POST /api/v1/mailhooks/inbound     -> HTTP ${res10.status} (signed; Status: ${mailResp.status}, Agent: ${mailResp.liv_envelope.target_agent})`);
  } else {
    const outcome = await expectFailClosed('10.', res10);
    console.log(`[PASS] 10. POST /api/v1/mailhooks/inbound     -> HTTP ${res10.status} (fail-closed: ${outcome}; export RESEND_INBOUND_WEBHOOK_SECRET to test the signed path)`);
  }

  console.log('\nALL 10 LIVE PRODUCTION EDGE ENDPOINTS VERIFIED SUCCESSFULLY!');
}

if (process.argv[1] && process.argv[1].endsWith('verify_live_edge.js')) {
  testEndpoints().catch((err) => {
    console.error('[FAIL]', err.message);
    process.exit(1);
  });
}
