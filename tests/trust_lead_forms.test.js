/**
 * PipeFish Labs: /trust/ lead forms (CISO audit package, mutual NDA) -> lead intake contract.
 *
 * Runs the page's inline script in a node:vm sandbox against a minimal DOM stub,
 * captures the POSTs it sends to /api/v1/leads and checks them against the real
 * validator and handler in src/leads.ts, so a contract drift fails here first.
 * Runner: node:test / node:assert (Node >= 22.18 for .ts type stripping).
 */

import { test, describe } from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import { fileURLToPath } from 'node:url';

import { validateLeadPayload, handleLeadIntake, LEAD_FIELD_LIMITS, INSERT_LEAD_SQL } from '../src/leads.ts';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const PAGE = fs.readFileSync(path.join(ROOT, 'trust', 'index.html'), 'utf-8');
const SCRIPT = (() => {
  const blocks = [...PAGE.matchAll(/<script>([\s\S]*?)<\/script>/g)].map((m) => m[1]);
  const matches = blocks.filter((block) => block.includes('function generateCisoPackage'));
  assert.equal(matches.length, 1, 'expected exactly one inline script defining generateCisoPackage');
  return matches[0];
})();

const FRAMEWORK_IDS = ['chk-soc2', 'chk-hipaa', 'chk-nist', 'chk-pqc', 'chk-sbom', 'chk-openapi'];
const ORIGINAL_BUTTON_LABEL = '⚡ Compile &amp; Download Cryptographically Sealed Audit Package (.json)';
const VALID = { 'ciso-name': '  Jordan Rivera ', 'ciso-email': ' CISO@Example.com ', 'ciso-company': ' Global Enterprise Inc. ' };
const VALID_NDA = { 'nda-name': ' Morgan Lee ', 'nda-email': ' Legal@Example.com ', 'nda-company': ' Enterprise Corp, LLC ' };

function makeElement(tag, id = '', hooks = {}) {
  const el = {
    tagName: String(tag).toUpperCase(),
    id,
    value: '',
    checked: true,
    disabled: false,
    textContent: '',
    style: {},
    attributes: {},
    children: [],
    innerHTMLWrites: [],
    setAttribute(name, value) { this.attributes[name] = String(value); },
    getAttribute(name) { return Object.prototype.hasOwnProperty.call(this.attributes, name) ? this.attributes[name] : null; },
    appendChild(child) { this.children.push(child); return child; },
    removeChild(child) { this.children = this.children.filter((c) => c !== child); return child; },
    replaceChildren(...nodes) { this.children = nodes; },
    click() { if (hooks.onClick) hooks.onClick(this); },
    resets: 0,
    reset() { this.resets++; },
  };
  let html = '';
  Object.defineProperty(el, 'innerHTML', {
    get() { return html; },
    set(value) { html = String(value); el.innerHTMLWrites.push(html); },
  });
  return el;
}

function textOf(el) {
  return el.textContent + el.children.map(textOf).join('');
}

function walk(el, visit) {
  visit(el);
  for (const child of el.children) walk(child, visit);
}

function jsonResponse(status, body) {
  return Promise.resolve({ ok: status >= 200 && status < 300, status, json: () => Promise.resolve(body) });
}

function loadPage({ leadFetch, values = VALID, ndaValues = VALID_NDA, unchecked = [], digest } = {}) {
  const elements = {};
  const downloads = [];
  const blobs = new Map();
  const leadCalls = [];

  for (const id of FRAMEWORK_IDS) {
    elements[id] = makeElement('input', id);
    elements[id].checked = !unchecked.includes(id);
  }
  for (const [id, value] of Object.entries({ ...values, ...ndaValues })) {
    elements[id] = makeElement('input', id);
    elements[id].value = value;
  }
  for (const [id, tag] of [['nda-form', 'form'], ['nda-feedback', 'div'], ['btn-nda', 'button']]) {
    elements[id] = makeElement(tag, id);
  }
  elements['ciso-receipt-banner'] = makeElement('div', 'ciso-receipt-banner');
  const button = makeElement('button', 'btn-gen-ciso');
  // Seed through the setter, then forget the write: only writes made by the script count.
  button.innerHTML = ORIGINAL_BUTTON_LABEL;
  button.innerHTMLWrites.length = 0;
  elements['btn-gen-ciso'] = button;

  const onClick = (link) => downloads.push({ href: link.href, filename: link.download, blob: blobs.get(link.href) });
  let blobSeq = 0;
  const subtle = digest ? { digest } : globalThis.crypto.subtle;

  const sandbox = {
    document: {
      getElementById: (id) => elements[id] || null,
      createElement: (tag) => makeElement(tag, '', { onClick }),
      body: makeElement('body'),
    },
    location: { pathname: '/trust/' },
    console: { warn() {}, log() {}, error() {} },
    crypto: { subtle },
    TextEncoder,
    Blob,
    URL: {
      createObjectURL(blob) { const href = `blob:test/${++blobSeq}`; blobs.set(href, blob); return href; },
      revokeObjectURL() {},
    },
    fetch: (url, init = {}) => {
      if (url !== '/api/v1/leads') return Promise.resolve({ ok: false, status: 404, json: () => Promise.resolve({}) });
      leadCalls.push({ url, init, body: JSON.parse(init.body) });
      return leadFetch ? leadFetch(url, init) : jsonResponse(200, { status: 'success', lead_id: 'pfl_lead_0123456789abcdef0123', plan: 'custom' });
    },
  };
  sandbox.window = sandbox;
  vm.createContext(sandbox);
  vm.runInContext(SCRIPT, sandbox, { filename: 'trust/index.html#inline' });

  return {
    elements,
    banner: elements['ciso-receipt-banner'],
    button,
    downloads,
    leadCalls,
    ndaForm: elements['nda-form'],
    ndaFeedback: elements['nda-feedback'],
    ndaButton: elements['btn-nda'],
    submit: () => sandbox.generateCisoPackage({ preventDefault() {} }),
    submitNda: () => sandbox.handleNDARequest({ preventDefault() {} }),
  };
}

// A leadFetch that serves the page's request with the real Worker handler and a recording D1 stub.
function realIntake() {
  const state = { binds: [], prepared: [], served: null };
  const env = {
    LEADS_DB: {
      prepare(sql) {
        state.prepared.push(sql);
        const stmt = { bind: (...values) => { state.binds.push(...values); return stmt; }, run: async () => ({ success: true }) };
        return stmt;
      },
    },
  };
  state.leadFetch = async (url, init) => {
    const request = new Request(`https://pipefishlabs.io${url}`, {
      method: init.method,
      headers: { ...init.headers, Origin: 'https://pipefishlabs.io', 'CF-Connecting-IP': '203.0.113.7' },
      body: init.body,
    });
    state.served = await handleLeadIntake(request, env, { waitUntil() {} }, { log() {} });
    return jsonResponse(state.served.status, state.served.body);
  };
  return state;
}

function inputAttributes(id) {
  const tag = PAGE.match(new RegExp(`<input[^>]*\\bid="${id}"[^>]*>`));
  assert.ok(tag, `missing <input id="${id}">`);
  const attrs = {};
  for (const m of tag[0].matchAll(/([a-z-]+)(?:="([^"]*)")?/g)) attrs[m[1]] = m[2] ?? '';
  return attrs;
}

describe('/trust/ CISO form: lead payload', () => {
  test('posts the new lead format and none of the legacy keys', async () => {
    const page = loadPage();
    await page.submit();

    assert.equal(page.leadCalls.length, 1);
    const [{ init, body }] = page.leadCalls;
    assert.equal(init.method, 'POST');
    assert.equal(init.headers['Content-Type'], 'application/json');
    assert.deepEqual(Object.keys(body).sort(), ['company', 'email', 'name', 'plan', 'source', 'usecase']);
    assert.equal(body.name, 'Jordan Rivera');
    assert.equal(body.email, 'CISO@Example.com');
    assert.equal(body.company, 'Global Enterprise Inc.');
    assert.equal(body.plan, 'custom');
    assert.equal(body.source, '/trust/');
    for (const legacy of ['work_email', 'tier', 'ops', 'seal_hash']) assert.equal(legacy in body, false, legacy);
  });

  test('passes the server-side validator unchanged', async () => {
    const page = loadPage();
    await page.submit();

    const result = validateLeadPayload(page.leadCalls[0].body);
    assert.equal(result.ok, true, JSON.stringify(result.fields));
    assert.equal(result.lead.plan, 'custom');
    assert.equal(result.lead.email, 'ciso@example.com');
    assert.equal(result.lead.source, '/trust/');
  });

  test('records the selected frameworks, the package id and the seal of the downloaded file', async () => {
    const page = loadPage({ unchecked: ['chk-hipaa', 'chk-sbom'] });
    await page.submit();

    const { usecase } = page.leadCalls[0].body;
    assert.ok([...usecase].length <= LEAD_FIELD_LIMITS.usecase);
    assert.match(usecase, /SOC 2 Type II/);
    assert.match(usecase, /OpenAPI 3\.1\.0/);
    assert.doesNotMatch(usecase, /HIPAA/);
    assert.doesNotMatch(usecase, /CycloneDX/);

    assert.equal(page.downloads.length, 1);
    const pkg = JSON.parse(await page.downloads[0].blob.text());
    assert.ok(usecase.includes(`Package: ${pkg.package_id}`));
    assert.ok(usecase.includes(`SHA-256 seal: ${pkg.cryptographic_integrity_seal}`));
    assert.equal(pkg.recipient_name, 'Jordan Rivera');
    assert.equal('hipaa_hitech' in pkg.audit_modules, false);
  });

  test('form fields on both forms are required and capped at the server limits', () => {
    for (const [id, field, autocomplete] of [
      ['ciso-name', 'name', 'name'],
      ['ciso-email', 'email', 'email'],
      ['ciso-company', 'company', 'organization'],
      ['nda-name', 'name', 'name'],
      ['nda-email', 'email', 'email'],
      ['nda-company', 'company', 'organization'],
    ]) {
      const attrs = inputAttributes(id);
      assert.ok('required' in attrs, `${id} must be required`);
      assert.equal(Number(attrs.maxlength), LEAD_FIELD_LIMITS[field], `${id} maxlength`);
      assert.equal(attrs.autocomplete, autocomplete);
      assert.ok(new RegExp(`<label[^>]*for="${id}"`).test(PAGE), `${id} needs a label`);
    }
    assert.equal(inputAttributes('ciso-email').type, 'email');
    assert.equal(inputAttributes('nda-email').type, 'email');
  });

  test('round-trips through handleLeadIntake and shows the stored lead id', async () => {
    const intake = realIntake();
    const page = loadPage({ leadFetch: intake.leadFetch });
    await page.submit();

    const { binds, prepared, served } = intake;
    assert.equal(served.status, 200);
    assert.deepEqual(prepared, [INSERT_LEAD_SQL]);
    const [id, , plan, name, email, company, phone, usecase, source] = binds;
    assert.equal(id, served.body.lead_id);
    assert.deepEqual([plan, name, email, company, phone, source], ['custom', 'Jordan Rivera', 'ciso@example.com', 'Global Enterprise Inc.', null, '/trust/']);
    assert.match(usecase, /^CISO compliance audit package download\./);

    assert.equal(page.banner.getAttribute('data-state'), 'ok');
    assert.ok(textOf(page.banner).includes(`Lead reference: ${served.body.lead_id}`));
  });
});

describe('/trust/ CISO form: confirmation banner', () => {
  test('shows the lead id from the edge only after a confirmed write', async () => {
    const page = loadPage();
    await page.submit();

    const text = textOf(page.banner);
    assert.equal(page.banner.style.display, 'block');
    assert.equal(page.banner.getAttribute('data-state'), 'ok');
    assert.match(text, /Request recorded\./);
    assert.match(text, /Lead reference: pfl_lead_0123456789abcdef0123/);
    assert.equal(page.downloads.length, 1);
    assert.match(page.downloads[0].filename, /^PipeFish-Labs-CISO-Audit-Package-Global_Enterprise_Inc_\.json$/);
  });

  test('renders user-supplied values as text, never as HTML', async () => {
    const hostile = '<img src=x onerror=alert(1)>';
    const page = loadPage({
      values: { 'ciso-name': '<script>alert(1)</script>', 'ciso-email': 'ciso@example.com', 'ciso-company': hostile },
    });
    await page.submit();

    assert.deepEqual(page.banner.innerHTMLWrites, []);
    assert.ok(textOf(page.banner).includes(hostile));
    const tags = new Set();
    walk(page.banner, (el) => tags.add(el.tagName));
    tags.delete('DIV');
    assert.deepEqual([...tags].sort(), ['SPAN', 'STRONG']);
    assert.deepEqual(page.button.innerHTMLWrites.at(-1), ORIGINAL_BUTTON_LABEL);
  });
});

describe('/trust/ CISO form: lead failure paths', () => {
  const cases = [
    {
      name: 'validation_failed names the offending fields',
      fetch: () => jsonResponse(400, { status: 'error', error: 'validation_failed', message: 'x', fields: { email: 'invalid_format', company: 'too_long' } }),
      expect: /Please check your work email, organization name and submit again\./,
    },
    {
      name: 'validation_failed on non-form fields falls back to a generic hint',
      fetch: () => jsonResponse(400, { status: 'error', error: 'validation_failed', fields: { plan: 'not_allowed', constructor: 'x' } }),
      expect: /Please check your details and submit again\./,
    },
    { name: 'rate limited', fetch: () => jsonResponse(429, { status: 'error', error: 'rate_limited' }), expect: /Wait a minute/ },
    { name: 'intake unavailable', fetch: () => jsonResponse(503, { status: 'error', error: 'lead_intake_unavailable' }), expect: /temporarily unavailable/ },
    { name: 'network error', fetch: () => Promise.reject(new TypeError('Failed to fetch')), unconfirmed: true },
    { name: '200 without a lead id', fetch: () => jsonResponse(200, { status: 'success' }), unconfirmed: true },
    {
      name: '200 with a non-JSON body',
      fetch: () => Promise.resolve({ ok: true, status: 200, json: () => Promise.reject(new SyntaxError('bad json')) }),
      unconfirmed: true,
    },
    {
      name: 'non-JSON error body',
      fetch: () => Promise.resolve({ ok: false, status: 500, json: () => Promise.reject(new SyntaxError('bad json')) }),
      expect: /Unexpected response \(HTTP 500\)/,
    },
  ];

  for (const c of cases) {
    test(`${c.name}: reports ${c.unconfirmed ? '"unconfirmed"' : '"not recorded"'} and never fabricates a receipt`, async () => {
      const page = loadPage({ leadFetch: c.fetch });
      await page.submit();

      const text = textOf(page.banner);
      assert.equal(page.banner.getAttribute('data-state'), 'warn');
      if (c.unconfirmed) {
        assert.match(text, /we could not confirm that your request was recorded\./);
        assert.match(text, /please do not submit again/);
        assert.match(text, /pipefish\.labs@gmail\.com/);
        assert.doesNotMatch(text, /not recorded|submit again shortly|Check your connection/);
      } else {
        assert.match(text, /your request was not recorded\./);
        assert.match(text, c.expect);
      }
      assert.doesNotMatch(text, /Lead reference|0xLEAD|receipt/i);
      assert.equal(page.downloads.length, 1, 'the locally generated package is still delivered');
      assert.equal(page.button.disabled, false);
      assert.equal(page.button.innerHTML, ORIGINAL_BUTTON_LABEL);
    });
  }

  test('downloads the package without waiting for the lead request to finish', async () => {
    let respond;
    const page = loadPage({ leadFetch: () => new Promise((resolve) => { respond = resolve; }) });
    const submitted = page.submit();
    // The seal uses the real WebCrypto digest, which completes on libuv's thread pool, so wait on
    // wall-clock time rather than a fixed number of event-loop turns. The fetch stays pending until
    // respond() below, so a download seen here can only come from not awaiting the lead request.
    const deadline = Date.now() + 5000;
    while (page.downloads.length === 0 && Date.now() < deadline) await new Promise((r) => setTimeout(r, 5));

    assert.equal(page.downloads.length, 1, 'download must not wait for the network');
    assert.equal(page.leadCalls.length, 1);
    assert.equal(page.button.disabled, true, 'button stays busy until the request settles');

    respond(jsonResponse(200, { status: 'success', lead_id: 'pfl_lead_late0001' }));
    await submitted;
    assert.equal(page.banner.getAttribute('data-state'), 'ok');
    assert.match(textOf(page.banner), /pfl_lead_late0001/);
    assert.equal(page.downloads.length, 1);
  });

  test('shows an error and restores the button when the seal cannot be computed', async () => {
    const page = loadPage({ digest: () => Promise.reject(new Error('SubtleCrypto unavailable')) });
    await page.submit();

    assert.equal(page.banner.getAttribute('data-state'), 'error');
    assert.match(textOf(page.banner), /Could not generate the audit package/);
    assert.equal(page.leadCalls.length, 0);
    assert.equal(page.downloads.length, 0);
    assert.equal(page.button.disabled, false);
    assert.equal(page.button.innerHTML, ORIGINAL_BUTTON_LABEL);
  });
});

describe('/trust/ mutual NDA form: lead intake', () => {
  test('posts the lead format as a custom-plan request and passes the validator', async () => {
    const page = loadPage();
    await page.submitNda();

    assert.equal(page.leadCalls.length, 1);
    const [{ init, body }] = page.leadCalls;
    assert.equal(init.method, 'POST');
    assert.equal(init.headers['Content-Type'], 'application/json');
    assert.deepEqual(Object.keys(body).sort(), ['company', 'email', 'name', 'plan', 'source', 'usecase']);
    assert.deepEqual(
      [body.name, body.email, body.company, body.plan, body.source],
      ['Morgan Lee', 'Legal@Example.com', 'Enterprise Corp, LLC', 'custom', '/trust/'],
    );
    assert.match(body.usecase, /^Mutual NDA request/);

    const result = validateLeadPayload(body);
    assert.equal(result.ok, true, JSON.stringify(result.fields));
  });

  test('round-trips through handleLeadIntake and confirms with the stored reference', async () => {
    const intake = realIntake();
    const page = loadPage({ leadFetch: intake.leadFetch });
    await page.submitNda();

    assert.equal(intake.served.status, 200);
    const [id, , plan, name, email, company, phone, usecase, source] = intake.binds;
    assert.equal(id, intake.served.body.lead_id);
    assert.deepEqual([plan, name, email, company, phone, source], ['custom', 'Morgan Lee', 'legal@example.com', 'Enterprise Corp, LLC', null, '/trust/']);
    assert.match(usecase, /^Mutual NDA request/);

    assert.equal(page.ndaFeedback.getAttribute('data-state'), 'ok');
    assert.equal(page.ndaFeedback.style.display, 'block');
    assert.equal(page.ndaFeedback.textContent, `✅ NDA request received (reference ${id}). Our team will follow up by email.`);
    assert.equal(page.ndaForm.resets, 1);
    assert.equal(page.ndaButton.disabled, false);
  });

  test('locks the button while the request is in flight', async () => {
    let release;
    const page = loadPage({
      leadFetch: () => new Promise((resolve) => { release = () => resolve(jsonResponse(200, { status: 'success', lead_id: 'pfl_lead_aaaaaaaaaaaaaaaaaaaa' })); }),
    });
    const pending = page.submitNda();
    assert.equal(page.ndaButton.disabled, true);
    release();
    await pending;
    assert.equal(page.ndaButton.disabled, false);
  });

  test('renders user-supplied values as text, never as HTML', async () => {
    const hostile = '<img src=x onerror=alert(1)>';
    const page = loadPage({
      ndaValues: { 'nda-name': hostile, 'nda-email': 'legal@example.com', 'nda-company': hostile },
      leadFetch: () => jsonResponse(400, { status: 'error', error: 'validation_failed', fields: { name: 'invalid_characters' } }),
    });
    await page.submitNda();

    assert.deepEqual(page.ndaFeedback.innerHTMLWrites, []);
    assert.equal(page.ndaFeedback.children.length, 0);
    assert.match(page.ndaFeedback.textContent, /Please check your name and submit again\./);
  });

  const failures = [
    {
      name: 'validation_failed uses the NDA form labels',
      fetch: () => jsonResponse(400, { status: 'error', error: 'validation_failed', fields: { email: 'invalid_format', company: 'required' } }),
      expect: /Please check your work email, company name and submit again\./,
    },
    { name: 'rate limited', fetch: () => jsonResponse(429, { status: 'error', error: 'rate_limited' }), expect: /Wait a minute/ },
    { name: 'intake unavailable', fetch: () => jsonResponse(503, { status: 'error', error: 'lead_intake_unavailable' }), expect: /temporarily unavailable/ },
    { name: 'non-JSON error body', fetch: () => Promise.resolve({ ok: false, status: 500, json: () => Promise.reject(new SyntaxError('bad json')) }), expect: /Unexpected response \(HTTP 500\)/ },
    { name: 'network error', fetch: () => Promise.reject(new TypeError('Failed to fetch')), unconfirmed: true },
    { name: '200 without a lead id', fetch: () => jsonResponse(200, { status: 'success' }), unconfirmed: true },
  ];

  for (const c of failures) {
    test(`${c.name}: says ${c.unconfirmed ? '"unconfirmed"' : '"not recorded"'} and keeps the form filled in`, async () => {
      const page = loadPage({ leadFetch: c.fetch });
      await page.submitNda();

      assert.equal(page.ndaFeedback.getAttribute('data-state'), 'warn');
      if (c.unconfirmed) {
        assert.match(page.ndaFeedback.textContent, /^⚠️ We could not confirm that your NDA request was recorded\. /);
        assert.match(page.ndaFeedback.textContent, /please do not submit again/);
        assert.doesNotMatch(page.ndaFeedback.textContent, /not recorded|Check your connection/);
      } else {
        assert.match(page.ndaFeedback.textContent, /^⚠️ Your NDA request was not recorded\. /);
        assert.match(page.ndaFeedback.textContent, c.expect);
      }
      assert.doesNotMatch(page.ndaFeedback.textContent, /reference|received|inbox/i);
      assert.equal(page.ndaForm.resets, 0);
      assert.equal(page.ndaButton.disabled, false);
    });
  }

  test('no longer promises a pre-signed NDA or an inbox delivery', () => {
    assert.doesNotMatch(PAGE, /Pre-Signed|Check your inbox|NDA generated/i);
    assert.match(PAGE, /<button type="submit" id="btn-nda"[^>]*>\s*🔒 Request Mutual NDA &rarr;\s*<\/button>/);
  });
});
