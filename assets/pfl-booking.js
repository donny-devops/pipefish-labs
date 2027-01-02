/*
 * PipeFish Labs: public plan catalog and fit-call booking drawer.
 *
 * Single source of truth for the plan prices shown in the booking drawer on
 * /, /services-solutions/ and /demo/. The plan table on /services-solutions/
 * is static HTML for crawlers; tests/test_plan_catalog.py fails the build if
 * the two drift apart.
 *
 * Exposes: window.PFL_PLANS, openBookingModal(planKey), closeBookingModal(),
 * submitLeadBooking(). The drawer markup (#booking-modal) lives in each page.
 */
(function () {
  'use strict';

  var PLANS = Object.freeze({
    capture: Object.freeze({
      name: 'Capture',
      foundingSetup: 750,
      standardSetup: 1500,
      monthly: 499
    }),
    'capture-recover': Object.freeze({
      name: 'Capture + Recover',
      foundingSetup: 1250,
      standardSetup: 2500,
      monthly: 899
    }),
    operations: Object.freeze({
      name: 'Operations',
      foundingSetup: 2500,
      standardSetup: 5000,
      monthly: 1499
    }),
    custom: Object.freeze({
      name: 'Custom',
      discovery: 750,
      monthlyFrom: 2500
    })
  });

  // Tier keys used by older links, bookmarks and embedded scripts.
  var LEGACY_KEYS = Object.freeze({
    starter: 'capture',
    growth: 'capture-recover',
    enterprise: 'custom'
  });

  var DEFAULT_PLAN = 'capture-recover';
  var LEADS_ENDPOINT = '/api/v1/leads';
  var CONTACT_EMAIL = 'pipefish.labs@gmail.com';
  var SUBMIT_LABEL = 'Request My Executive Strategy Call \u2192';
  var SUBMITTING_LABEL = 'Sending\u2026';
  var EMAIL_PATTERN = /^[^\s@]+@[^\s@]+\.[^\s@]{2,}$/;

  var currentPlan = DEFAULT_PLAN;
  var submitting = false;

  function byId(id) {
    return document.getElementById(id);
  }

  function usd(amount) {
    return '$' + Number(amount).toLocaleString('en-US');
  }

  function resolvePlanKey(key) {
    var normalized = String(key || '').trim().toLowerCase();
    if (Object.prototype.hasOwnProperty.call(LEGACY_KEYS, normalized)) {
      normalized = LEGACY_KEYS[normalized];
    }
    return Object.prototype.hasOwnProperty.call(PLANS, normalized) ? normalized : DEFAULT_PLAN;
  }

  function priceSummary(plan) {
    if (plan.discovery) {
      return usd(plan.discovery) + ' discovery (credited) \u00b7 from ' + usd(plan.monthlyFrom) + ' / mo';
    }
    return usd(plan.foundingSetup) + ' founding setup \u00b7 ' + usd(plan.monthly) + ' / mo';
  }

  function fieldValue(id) {
    var el = byId(id);
    return el && typeof el.value === 'string' ? el.value.trim() : '';
  }

  function setError(message) {
    var el = byId('booking-error');
    if (!el) {
      var anchor = byId('lead-submit-btn');
      if (!anchor || !anchor.parentNode) return;
      el = document.createElement('div');
      el.id = 'booking-error';
      el.setAttribute('role', 'alert');
      el.style.cssText = 'display:none;background:rgba(255,80,80,0.08);border:1px solid rgba(255,80,80,0.4);' +
        'border-radius:6px;padding:10px 12px;color:#FFB4B4;font-size:12.5px;line-height:1.5;';
      anchor.parentNode.insertBefore(el, anchor);
    }
    el.textContent = message || '';
    el.style.display = message ? 'block' : 'none';
  }

  function resetSubmitButton() {
    var btn = byId('lead-submit-btn');
    if (btn) {
      btn.disabled = false;
      btn.textContent = SUBMIT_LABEL;
    }
    submitting = false;
  }

  function openBookingModal(planKey) {
    currentPlan = resolvePlanKey(planKey);
    var plan = PLANS[currentPlan];

    var modal = byId('booking-modal');
    var drawer = byId('booking-modal-drawer');
    var planEl = byId('modal-selected-tier');
    var priceEl = byId('modal-selected-price');
    var formView = byId('booking-form-view');
    var successView = byId('booking-success-view');

    if (planEl) planEl.textContent = plan.name;
    if (priceEl) priceEl.textContent = priceSummary(plan);
    if (formView) formView.style.display = 'flex';
    if (successView) successView.style.display = 'none';
    setError('');
    resetSubmitButton();

    if (!modal || !drawer) {
      window.location.href = '/book-a-demo-contact/?intent=fit&plan=' + encodeURIComponent(currentPlan);
      return;
    }

    modal.style.display = 'flex';
    window.setTimeout(function () {
      drawer.style.transform = 'translateX(0)';
      var first = byId('lead-name');
      if (first && typeof first.focus === 'function') first.focus();
    }, 10);
  }

  function closeBookingModal() {
    var modal = byId('booking-modal');
    var drawer = byId('booking-modal-drawer');
    if (drawer) {
      drawer.style.transform = 'translateX(100%)';
      window.setTimeout(function () {
        if (modal) modal.style.display = 'none';
      }, 300);
    } else if (modal) {
      modal.style.display = 'none';
    }
  }

  function showBookingSuccess(reference) {
    var formView = byId('booking-form-view');
    var successView = byId('booking-success-view');
    var refEl = byId('booking-receipt-hash');

    if (refEl) refEl.textContent = reference || 'Pending';
    if (formView) formView.style.display = 'none';
    if (successView) successView.style.display = 'flex';
  }

  function submitLeadBooking() {
    if (submitting) return;

    var name = fieldValue('lead-name');
    var email = fieldValue('lead-email');
    var company = fieldValue('lead-company');

    if (!name || !email || !company) {
      setError('Please add your name, work email and business name.');
      return;
    }
    if (!EMAIL_PATTERN.test(email)) {
      setError('Please enter a valid email address.');
      return;
    }

    setError('');
    submitting = true;
    var btn = byId('lead-submit-btn');
    if (btn) {
      btn.disabled = true;
      btn.textContent = SUBMITTING_LABEL;
    }

    var plan = PLANS[currentPlan];
    var payload = {
      name: name,
      email: email,
      company: company,
      phone: fieldValue('lead-phone'),
      usecase: fieldValue('lead-usecase'),
      plan: currentPlan,
      plan_name: plan.name,
      tier: currentPlan,
      source: window.location.pathname
    };

    fetch(LEADS_ENDPOINT, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload)
    })
      .then(function (res) {
        if (!res.ok) throw new Error('Lead intake responded with HTTP ' + res.status);
        return res.json();
      })
      .then(function (data) {
        if (!data || data.status !== 'success') throw new Error('Lead intake did not confirm the request');
        showBookingSuccess(data.lead_id || data.receipt_hash);
      })
      .catch(function () {
        setError('We could not send your request. Please email ' + CONTACT_EMAIL +
          ' or use the contact page, and we will get back to you.');
      })
      .then(resetSubmitButton);
  }

  document.addEventListener('keydown', function (e) {
    if (e.key === 'Escape') closeBookingModal();
  });

  document.addEventListener('click', function (e) {
    if (e.target && e.target.id === 'booking-modal') closeBookingModal();
  });

  window.PFL_PLANS = PLANS;
  window.openBookingModal = openBookingModal;
  window.closeBookingModal = closeBookingModal;
  window.submitLeadBooking = submitLeadBooking;
})();
