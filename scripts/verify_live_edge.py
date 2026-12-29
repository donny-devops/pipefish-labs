import base64
import hashlib
import hmac
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

base = 'https://pipefishlabs.io'

# Voice webhooks and the mailhook fail closed. With TWILIO_AUTH_TOKEN / VAPI_WEBHOOK_SECRET /
# RESEND_INBOUND_WEBHOOK_SECRET exported locally the script signs its requests and expects 200;
# without them it expects the unsigned request to be rejected (401, or 503 while the Worker secret
# is unset).


def first_secret(raw):
    return next((s.strip() for s in (raw or '').split(',') if s.strip()), None)


def twilio_signature(auth_token, url, params):
    """X-Twilio-Signature: base64 HMAC-SHA1(auth token, URL + sorted name/value pairs)."""
    data = url + ''.join(f'{key}{params[key]}' for key in sorted(params))
    digest = hmac.new(auth_token.encode('utf-8'), data.encode('utf-8'), hashlib.sha1).digest()
    return base64.b64encode(digest).decode('ascii')


def svix_signature(secret, msg_id, timestamp, body):
    """Svix signature (Resend webhooks): base64 HMAC-SHA256(base64-decoded whsec_ secret, "<id>.<ts>.<body>")."""
    key = base64.b64decode(secret.removeprefix('whsec_'))
    digest = hmac.new(key, f'{msg_id}.{timestamp}.'.encode('utf-8') + body, hashlib.sha256).digest()
    return 'v1,' + base64.b64encode(digest).decode('ascii')


def expect_fail_closed(label, req):
    try:
        res = urllib.request.urlopen(req, timeout=10)
    except urllib.error.HTTPError as err:
        raw = err.read().decode('utf-8', errors='replace')
        # Status first: a gateway error page is HTML, and the status is the useful diagnostic.
        assert err.code in (401, 503), f"{label} Expected 401/503 for an unsigned request, got {err.code}: {raw[:200]}"
        try:
            body = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise AssertionError(f"{label} Expected a JSON rejection body with HTTP {err.code}, got: {raw[:200]}") from exc
        assert isinstance(body, dict) and body.get('error') in ('Unauthorized webhook payload', 'Webhook receiver unavailable'), f"{label} Unexpected rejection body: {body}"
        return err.code, ('secret not set on the Worker' if err.code == 503 else 'unsigned request rejected')
    raise AssertionError(f"{label} Expected 401/503 for an unsigned request, got {res.getcode()}")

def test_endpoints():
    print("Testing live PipeFish Cloudflare edge deployment at https://pipefishlabs.io ...\n")

    # 1. API Docs
    req = urllib.request.Request(f'{base}/api-docs/', headers={'User-Agent': 'PipeFishVerifier/1.0'})
    res = urllib.request.urlopen(req, timeout=10)
    body = res.read().decode('utf-8')
    assert res.getcode() == 200, f"Expected 200, got {res.getcode()}"
    assert "Scalar" in body or "scalar" in body, "Scalar not found in /api-docs/"
    print(f"[PASS] 1. GET  /api-docs/                    -> HTTP {res.getcode()} (Scalar UI rendered, {len(body)} bytes)")

    # 2. Trust Center
    req = urllib.request.Request(f'{base}/trust/', headers={'User-Agent': 'PipeFishVerifier/1.0'})
    res = urllib.request.urlopen(req, timeout=10)
    body = res.read().decode('utf-8')
    assert res.getcode() == 200, f"Expected 200, got {res.getcode()}"
    assert "Enterprise Trust Center" in body, "Trust Center header missing"
    print(f"[PASS] 2. GET  /trust/                       -> HTTP {res.getcode()} (Trust Center rendered, {len(body)} bytes)")

    # 3. Booking / Leads Endpoint
    # Sends a payload that must fail validation, so a production check proves the
    # endpoint is live and validating without storing a lead or emailing the team.
    lead_data = json.dumps({'name': 'Edge Verifier', 'email': 'verifier@example.com', 'company': 'PipeFish Labs', 'plan': 'not-a-plan'}).encode('utf-8')
    req = urllib.request.Request(f'{base}/api/v1/leads', data=lead_data, headers={'Content-Type': 'application/json', 'User-Agent': 'PipeFishVerifier/1.0'})
    try:
        res = urllib.request.urlopen(req, timeout=10)
        raise AssertionError(f"Expected 400 for an invalid plan, got {res.getcode()}")
    except urllib.error.HTTPError as err:
        lead_status = err.code
        lead_resp = json.loads(err.read().decode('utf-8'))
    assert lead_status == 400, f"Expected 400 for an invalid plan, got {lead_status}"
    assert lead_resp.get("error") == "validation_failed", f"Unexpected lead response: {lead_resp}"
    assert lead_resp.get("fields", {}).get("plan") == "not_allowed", f"Unexpected lead response: {lead_resp}"
    print(f"[PASS] 3. POST /api/v1/leads                 -> HTTP {lead_status} (plan allowlist enforced, nothing stored)")

    # 4. Twilio Voice Webhook (X-Twilio-Signature)
    tw_url = f'{base}/api/v1/webhooks/voice/twilio'
    tw_params = {'From': '+14155552671', 'CallSid': 'CAtest123', 'CallStatus': 'ringing'}
    twilio_token = first_secret(os.environ.get('TWILIO_AUTH_TOKEN'))
    tw_headers = {'Content-Type': 'application/x-www-form-urlencoded', 'User-Agent': 'TwilioProxy/1.1'}
    if twilio_token:
        tw_headers['X-Twilio-Signature'] = twilio_signature(twilio_token, tw_url, tw_params)
    req = urllib.request.Request(tw_url, data=urllib.parse.urlencode(tw_params).encode('utf-8'), headers=tw_headers)
    if twilio_token:
        res = urllib.request.urlopen(req, timeout=10)
        tw_body = res.read().decode('utf-8')
        assert res.getcode() == 200, f"Expected 200, got {res.getcode()}"
        assert "<Response>" in tw_body and "<Say voice=\"Polly.Danielle-Neural\">" in tw_body, "TwiML XML response malformed"
        print(f"[PASS] 4. POST /api/v1/webhooks/voice/twilio -> HTTP {res.getcode()} (signed; TwiML Voice XML valid)")
    else:
        code, outcome = expect_fail_closed('4.', req)
        print(f"[PASS] 4. POST /api/v1/webhooks/voice/twilio -> HTTP {code} (fail-closed: {outcome}; export TWILIO_AUTH_TOKEN to test the signed path)")

    # 5. Vapi Voice Webhook (X-Vapi-Secret)
    vapi_data = json.dumps({'type': 'end-of-call-report', 'call': {'customer': {'number': '+14155552671'}, 'transcript': 'Test transcript'}}).encode('utf-8')
    vapi_secret = first_secret(os.environ.get('VAPI_WEBHOOK_SECRET'))
    vapi_headers = {'Content-Type': 'application/json', 'User-Agent': 'VapiWebhook/1.0'}
    if vapi_secret:
        vapi_headers['X-Vapi-Secret'] = vapi_secret
    req = urllib.request.Request(f'{base}/api/v1/webhooks/voice/vapi', data=vapi_data, headers=vapi_headers)
    if vapi_secret:
        res = urllib.request.urlopen(req, timeout=10)
        vapi_resp = json.loads(res.read().decode('utf-8'))
        assert res.getcode() == 200, f"Expected 200, got {res.getcode()}"
        assert vapi_resp.get("status") in ["ACCEPTED", "ingested"]
        assert vapi_resp.get("carrier") == "vapi_neural_voice"
        print(f"[PASS] 5. POST /api/v1/webhooks/voice/vapi   -> HTTP {res.getcode()} (signed; Carrier: {vapi_resp['carrier']}, Status: {vapi_resp['status']})")
    else:
        code, outcome = expect_fail_closed('5.', req)
        print(f"[PASS] 5. POST /api/v1/webhooks/voice/vapi   -> HTTP {code} (fail-closed: {outcome}; export VAPI_WEBHOOK_SECRET to test the signed path)")

    # 6. Status Page UI
    req = urllib.request.Request(f'{base}/status/', headers={'User-Agent': 'PipeFishVerifier/1.0'})
    res = urllib.request.urlopen(req, timeout=10)
    status_body = res.read().decode('utf-8')
    assert res.getcode() == 200, f"Expected 200, got {res.getcode()}"
    assert "Live Edge Mesh Status" in status_body, "Status page title missing"
    print(f"[PASS] 6. GET  /status/                      -> HTTP {res.getcode()} (Status Dashboard rendered, {len(status_body)} bytes)")

    # 7. Mesh Status API Endpoint
    req = urllib.request.Request(f'{base}/api/v1/status', headers={'User-Agent': 'PipeFishVerifier/1.0'})
    res = urllib.request.urlopen(req, timeout=10)
    api_status = json.loads(res.read().decode('utf-8'))
    assert res.getcode() == 200, f"Expected 200, got {res.getcode()}"
    assert api_status.get("status") == "OPERATIONAL"
    assert api_status.get("total_registered_agents") == 26
    print(f"[PASS] 7. GET  /api/v1/status                 -> HTTP {res.getcode()} (Mesh: {api_status['status']}, Swarms: {len(api_status['swarms'])}, Agents: {api_status['total_registered_agents']})")

    # 8. Chaos Status API Endpoint
    req = urllib.request.Request(f'{base}/api/v1/chaos/status', headers={'User-Agent': 'PipeFishVerifier/1.0'})
    res = urllib.request.urlopen(req, timeout=10)
    chaos_status = json.loads(res.read().decode('utf-8'))
    assert res.getcode() == 200, f"Expected 200, got {res.getcode()}"
    assert chaos_status.get("mesh_health") == "OPERATIONAL"
    assert chaos_status.get("self_healing_engine") == "ACTIVE"
    print(f"[PASS] 8. GET  /api/v1/chaos/status           -> HTTP {res.getcode()} (Mesh: {chaos_status['mesh_health']}, Engine: {chaos_status['self_healing_engine']})")

    # 9. Chaos Injection API Endpoint
    chaos_payload = json.dumps({'fault_type': 'packet_loss', 'target': 'IAD_Edge_PoP'}).encode('utf-8')
    req = urllib.request.Request(f'{base}/api/v1/chaos/inject', data=chaos_payload, headers={'Content-Type': 'application/json', 'User-Agent': 'PipeFishVerifier/1.0'})
    res = urllib.request.urlopen(req, timeout=10)
    chaos_inject = json.loads(res.read().decode('utf-8'))
    assert res.getcode() == 200, f"Expected 200, got {res.getcode()}"
    assert chaos_inject.get("status") == "CHAOS_INJECTED"
    assert chaos_inject.get("mesh_status") == "SELF_HEALED"
    print(f"[PASS] 9. POST /api/v1/chaos/inject           -> HTTP {res.getcode()} (Fault: {chaos_inject['fault_type']}, Failover: {chaos_inject['ebpf_reroute']['failover_latency_ms']}ms, Status: {chaos_inject['mesh_status']})")

    # 10. Resend Inbound Mailhook (Svix signature)
    now_iso = time.strftime('%Y-%m-%dT%H:%M:%S.000Z', time.gmtime())
    mail_data = json.dumps({
        'type': 'email.received',
        'created_at': now_iso,
        'data': {
            'email_id': str(uuid.uuid4()),
            'created_at': now_iso,
            'from': 'Edge Verifier <verifier@pipefishlabs.io>',
            'to': ['support-inbound@pipefishlabs.io'],
            'bcc': [],
            'cc': [],
            'received_for': ['support-inbound@pipefishlabs.io'],
            'message_id': f'<{uuid.uuid4()}@pipefishlabs.io>',
            'subject': 'Edge verification: pricing question',
            'attachments': [],
        },
    }).encode('utf-8')
    resend_secret = first_secret(os.environ.get('RESEND_INBOUND_WEBHOOK_SECRET'))
    mail_headers = {'Content-Type': 'application/json', 'User-Agent': 'PipeFishVerifier/1.0'}
    if resend_secret:
        msg_id = f'msg_{uuid.uuid4().hex}'
        timestamp = int(time.time())
        mail_headers['svix-id'] = msg_id
        mail_headers['svix-timestamp'] = str(timestamp)
        mail_headers['svix-signature'] = svix_signature(resend_secret, msg_id, timestamp, mail_data)
    req = urllib.request.Request(f'{base}/api/v1/mailhooks/inbound', data=mail_data, headers=mail_headers)
    if resend_secret:
        res = urllib.request.urlopen(req, timeout=10)
        mail_resp = json.loads(res.read().decode('utf-8'))
        assert res.getcode() == 200, f"Expected 200, got {res.getcode()}"
        assert mail_resp.get("status") == "ROUTED", f"Expected ROUTED, got {mail_resp.get('status')}"
        print(f"[PASS] 10. POST /api/v1/mailhooks/inbound     -> HTTP {res.getcode()} (signed; Status: {mail_resp['status']}, Agent: {mail_resp['liv_envelope']['target_agent']})")
    else:
        code, outcome = expect_fail_closed('10.', req)
        print(f"[PASS] 10. POST /api/v1/mailhooks/inbound     -> HTTP {code} (fail-closed: {outcome}; export RESEND_INBOUND_WEBHOOK_SECRET to test the signed path)")

    print("\nALL 10 LIVE PRODUCTION EDGE ENDPOINTS VERIFIED SUCCESSFULLY!")

if __name__ == '__main__':
    test_endpoints()
