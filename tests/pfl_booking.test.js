/**
 * PipeFish Labs: booking drawer behaviour (assets/pfl-booking.js).
 * Runs the browser script in a node:vm sandbox against a minimal DOM stub.
 * Runner: node:test / node:assert
 */

import { test, describe } from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import { fileURLToPath } from 'node:url';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const SOURCE = fs.readFileSync(path.join(ROOT, 'assets', 'pfl-booking.js'), 'utf-8');

const DRAWER_IDS = [
  'booking-modal', 'booking-modal-drawer', 'modal-selected-tier', 'modal-selected-price',
  'booking-form-view', 'booking-success-view', 'booking-receipt-hash',
  'lead-name', 'lead-email', 'lead-company', 'lead-phone', 'lead-usecase', 'lead-submit-btn',
];

function makeElement(id, registry) {
  const el = {
    id,
    style: {},
    textContent: '',
    value: '',
    disabled: false,
    attributes: {},
    setAttribute(name, value) { this.attributes[name] = value; },
    focus() {},
  };
  el.parentNode = {
    insertBefore(child) { if (child.id) registry[child.id] = child; },
  };
  return el;
}

function loadDrawer({ fetchImpl } = {}) {
  const elements = {};
  for (const id of DRAWER_IDS) elements[id] = makeElement(id, elements);
  const listeners = {};
  const fetchCalls = [];
  const sandbox = {
    document: {
      getElementById: (id) => elements[id] || null,
      createElement: () => makeElement('', elements),
      addEventListener: (type, fn) => { (listeners[type] ||= []).push(fn); },
    },
    location: { pathname: '/services-solutions/', href: '' },
    setTimeout: (fn) => fn(),
    fetch: (url, init) => {
      fetchCalls.push({ url, init, body: JSON.parse(init.body) });
      return fetchImpl ? fetchImpl(url, init) : new Promise(() => {});
    },
  };
  sandbox.window = sandbox;
  vm.createContext(sandbox);
  vm.runInContext(SOURCE, sandbox, { filename: 'pfl-booking.js' });
  return { win: sandbox, elements, listeners, fetchCalls };
}

function fillForm(elements, overrides = {}) {
  const values = { 'lead-name': 'Jane Doe', 'lead-email': 'jane@example.com', 'lead-company': 'Acme Home Services', ...overrides };
  for (const [id, value] of Object.entries(values)) elements[id].value = value;
}

const settle = () => new Promise((resolve) => setImmediate(resolve));

function jsonResponse(status, body) {
  return Promise.resolve({ ok: status >= 200 && status < 300, status, json: () => Promise.resolve(body) });
}

describe('Plan catalog', () => {
  test('exposes the four public plans with frozen pricing', () => {
    const { win } = loadDrawer();
    assert.deepEqual(Object.keys(win.PFL_PLANS), ['capture', 'capture-recover', 'operations', 'custom']);
    assert.equal(win.PFL_PLANS.capture.monthly, 499);
    assert.equal(win.PFL_PLANS['capture-recover'].foundingSetup, 1250);
    assert.equal(win.PFL_PLANS.operations.standardSetup, 5000);
    assert.equal(win.PFL_PLANS.custom.discovery, 750);
    assert.ok(Object.isFrozen(win.PFL_PLANS) && Object.isFrozen(win.PFL_PLANS.capture));
  });
});

describe('openBookingModal', () => {
  test('shows founding setup and monthly price for a standard plan', () => {
    const { win, elements } = loadDrawer();
    win.openBookingModal('operations');
    assert.equal(elements['modal-selected-tier'].textContent, 'Operations');
    assert.equal(elements['modal-selected-price'].textContent, '$2,500 founding setup \u00b7 $1,499 / mo');
    assert.equal(elements['booking-modal'].style.display, 'flex');
    assert.equal(elements['booking-modal-drawer'].style.transform, 'translateX(0)');
  });

  test('maps legacy tier keys and falls back to the default plan', () => {
    const { win, elements } = loadDrawer();
    win.openBookingModal('growth');
    assert.equal(elements['modal-selected-tier'].textContent, 'Capture + Recover');
    win.openBookingModal('enterprise');
    assert.equal(elements['modal-selected-price'].textContent, '$750 discovery (credited) \u00b7 from $2,500 / mo');
    win.openBookingModal('<script>');
    assert.equal(elements['modal-selected-tier'].textContent, 'Capture + Recover');
  });
});

describe('submitLeadBooking', () => {
  test('blocks submission until required fields are valid', () => {
    const { win, elements, fetchCalls } = loadDrawer();
    win.openBookingModal('capture');
    win.submitLeadBooking();
    assert.equal(fetchCalls.length, 0);
    assert.match(elements['booking-error'].textContent, /name, work email and business name/);

    fillForm(elements, { 'lead-email': 'not-an-email' });
    win.submitLeadBooking();
    assert.equal(fetchCalls.length, 0);
    assert.match(elements['booking-error'].textContent, /valid email/);
  });

  test('posts the plan key and shows the server reference on success', async () => {
    const { win, elements, fetchCalls } = loadDrawer({
      fetchImpl: () => jsonResponse(200, { status: 'success', lead_id: 'pfl_lead_1234abcd', receipt_hash: '0xABC' }),
    });
    win.openBookingModal('capture-recover');
    fillForm(elements);
    win.submitLeadBooking();
    await settle();

    assert.equal(fetchCalls.length, 1);
    assert.equal(fetchCalls[0].url, '/api/v1/leads');
    assert.equal(fetchCalls[0].body.plan, 'capture-recover');
    assert.equal(fetchCalls[0].body.tier, 'capture-recover');
    assert.equal('price' in fetchCalls[0].body, false, 'client must not send a price');
    assert.equal(elements['booking-success-view'].style.display, 'flex');
    assert.equal(elements['booking-form-view'].style.display, 'none');
    assert.equal(elements['booking-receipt-hash'].textContent, 'pfl_lead_1234abcd');
    assert.equal(elements['lead-submit-btn'].disabled, false);
  });

  test('reports a network failure instead of faking success', async () => {
    const { win, elements } = loadDrawer({ fetchImpl: () => Promise.reject(new TypeError('Failed to fetch')) });
    win.openBookingModal('capture');
    fillForm(elements);
    win.submitLeadBooking();
    await settle();

    assert.notEqual(elements['booking-success-view'].style.display, 'flex');
    assert.equal(elements['booking-error'].style.display, 'block');
    assert.match(elements['booking-error'].textContent, /pipefish\.labs@gmail\.com/);
    assert.equal(elements['lead-submit-btn'].disabled, false);
  });

  test('treats non-2xx and unconfirmed responses as failures', async () => {
    for (const response of [() => jsonResponse(500, { error: 'boom' }), () => jsonResponse(200, { status: 'queued' })]) {
      const { win, elements } = loadDrawer({ fetchImpl: response });
      win.openBookingModal('capture');
      fillForm(elements);
      win.submitLeadBooking();
      await settle();
      assert.notEqual(elements['booking-success-view'].style.display, 'flex');
      assert.equal(elements['booking-error'].style.display, 'block');
    }
  });

  test('ignores repeat clicks while a request is in flight', () => {
    const { win, elements, fetchCalls } = loadDrawer();
    win.openBookingModal('capture');
    fillForm(elements);
    win.submitLeadBooking();
    win.submitLeadBooking();
    assert.equal(fetchCalls.length, 1);
    assert.equal(elements['lead-submit-btn'].disabled, true);
  });
});
