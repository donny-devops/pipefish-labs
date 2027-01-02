# 🛡️ PipeFish Labs — Enterprise Zero-Trust Governance & Agentic IAM Matrix

**Version:** 3.0.0  
**Effective Date:** 2026-09-03  
**Status:** Approved & Enforced  
**Classification:** Enterprise Public Standards  
**Canonical Documentation:** [pipefishlabs.io/legal-privacy-policy/](https://pipefishlabs.io/legal-privacy-policy/)

---

## 1. 🏛️ Executive Summary & Architecture Overview

PipeFish Labs operates an **Autonomous AI Multi-Agent Mesh and Zero-Trust Operating Environment**. This governance framework establishes the institutional, technical, and regulatory requirements governing human identities, autonomous agents, network lanes, data pipelines, and infrastructure layers.

```
       ┌─────────────────────────────────────────────────────────┐
       │   Zero-Trust Ingress & Paid Contact Lane Manager       │
       │   (Cloudflare Edge Proxy + Webhook HMAC Verification)   │
       └────────────────────────────┬────────────────────────────┘
                                    │
       ┌────────────────────────────▼────────────────────────────┐
       │       Adaptive Access Gateway & Security-First IAM       │
       │   (Phishing-Resistant MFA • Device Trust • ITD&R/ISPM)   │
       └────────────────────────────┬────────────────────────────┘
                                    │
       ┌────────────────────────────▼────────────────────────────┐
       │     Autonomous Agent Mesh & Kernel (PipeFish RECON)      │
       │   (OPA Rego v1 • MCP Policy ACL • SLH-DSA Attestation)  │
       └────────────────────────────┬────────────────────────────┘
                                    │
       ┌────────────────────────────▼────────────────────────────┐
       │     Unified Data Lakehouse, Vector & Graph Storage      │
       │   (RAM Enclaves • Zero Data Retention • AES-256/ML-KEM) │
       └─────────────────────────────────────────────────────────┘
```

---

## 2. 🔑 Agentic IAM & Security-First Identity Management

### 2.1 Principle of Least Privilege & RBAC / ABAC
- **Granular Scoping:** All human users, administrators, CI/CD runners, and autonomous AI subagents operate under strict **Role-Based (RBAC)** and **Attribute-Based Access Control (ABAC)**.
- **Dynamic Ephemeral Tokens (design target):** production token issuance via HashiCorp Vault / SPIFFE-SPIRE with a maximum TTL of 300 seconds is the target design and is not yet deployed. The reference MCP servers in sdk/ and src/ simulate Vault lease issuance locally — vault_lease_issue returns a locally generated lease ID with a 300-second TTL parameter and makes no Vault call.
- **Model Context Protocol (MCP) ACLs:** Subagents are bound to deterministic tool registries with parameter-level boundary checks enforced by the RECON kernel policy engine.

### 2.2 Automated Lifecycle Management (Joiner, Mover, Leaver - JML)
- **Automated Provisioning:** Role assignment is orchestrated through Infrastructure as Code (Terraform/Ansible) with automated approval workflows.
- **Just-in-Time (JIT) Escalation:** Elevated administrative access requires multi-party authorization and expires automatically after session completion.
- **Instant Deprovisioning:** Account suspension triggers automated revocation of all active sessions, token caches, OAuth refresh grants, and agent sub-delegations in `< 5 seconds`.

### 2.3 ITD&R (Identity Threat Detection & Response) & ISPM
- **Posture Management (ISPM):** Continuous auditing of identity configuration drifts, dormant accounts, over-privileged roles, and shadow service credentials.
- **Threat Detection (ITD&R):** Real-time behavioral analysis detecting credential stuffing, session hijacking, kerberoasting, and impossible travel patterns.

---

## 3. 🛡️ Authentication, SSO & Phishing-Resistant Defense

### 3.1 Phishing-Resistant MFA & Passwordless Authentication
- **FIDO2 / WebAuthn:** All interactive logins mandate hardware-backed passkeys or FIDO2 security keys. SMS, voice, and push-notification OTPs are prohibited for privileged access.
- **Single Sign-On (SSO):** Centralized SAML 2.0 / OIDC federation with strict device posture assessment.

### 3.2 Device Trust & Adaptive Access Policies
- Access is conditionally granted based on real-time device health:
  1. Validated EDR / MDM agent presence.
  2. Full-disk encryption (BitLocker / FileVault) enabled.
  3. Secure Enclave / TPM 2.0 hardware attestation.
  4. Geolocation and IP risk scoring.

---

## 4. 🌐 Network Security, Edge Proxy & Contact Lane Protocol

### 4.1 Inbound & Outbound Paid Contact Lane Management
- **Inbound Gateways:** Public inbound communications, demo requests, and API webhooks route through rate-buffered edge queues (Cloudflare Workers + Envoy).
- **Spam & Abuse Defense:** Contact lanes enforce cryptographic proof-of-work, IP reputation filtering, and verified payment/deposit authorization for high-volume outbound dispatch.

### 4.2 Webhook & Mailhook Verification Protocol
- Inbound webhooks on the edge Worker require **signature verification**. The generic receiver uses HMAC-SHA256:
  - Header: `X-PipeFish-Signature: t=<unix_seconds>,v1=<hex HMAC-SHA256(secret, "<t>.<raw_body>")>`. `t` must appear once as plain digits; each `v1` must be 64 hex characters, and up to four are accepted to support rotation.
  - Timestamp Replay Window: Maximum allowable skew of `±300 seconds`, using the `t` value signed into the header.
  - Fail-Closed Enforcement: On the authenticated routes (`/api/v1/webhooks/:agent_key`, `/api/v1/webhooks/voice/twilio`, `/api/v1/webhooks/voice/vapi`, `/api/v1/mailhooks/inbound`), requests without a valid signature are rejected with `401`, and each route answers `503` while its secret is unset. There is no default secret.
  - Carrier Webhooks: Twilio voice callbacks are verified with `X-Twilio-Signature` (HMAC-SHA1, keyed with `TWILIO_AUTH_TOKEN`) and Vapi callbacks with the server URL secret (`VAPI_WEBHOOK_SECRET`, constant-time comparison).
  - Mailhooks: `POST /api/v1/mailhooks/inbound` accepts only Resend `email.received` webhooks, verified with Resend's Svix signature: `svix-signature` carries `v1,<base64 HMAC-SHA256>` over `<svix-id>.<svix-timestamp>.<raw body bytes>`, keyed with the decoded `whsec_` secret in `RESEND_INBOUND_WEBHOOK_SECRET` (comma-separated for rotation) and compared in constant time. `svix-timestamp` must be plain digits within the same `±300 seconds` window. Other signed Resend event types are acknowledged (`200`) without being routed. `svix-id` is not deduplicated yet, so the timestamp window is the replay bound.
  - Idempotency: No event-ID deduplication is implemented. Webhook and mailhook handlers do not store event IDs (there is no Redis or other shared dedup cache); duplicate deliveries are possible, so handlers must tolerate them. Replay exposure is bounded by the ±300-second timestamp windows above.

### 4.3 Network Enclaves, VPS & IDS/IPS
- **Micro-Segmentation:** Production agents run in isolated network namespaces with Zero-Trust ingress and egress filtering.
- **Intrusion Detection:** Falco rules (security/falco_rules.yaml) and a Zeek script (security/zeek_agent_monitor.zeek) are authored and version-controlled, but no pipeline in this repository deploys or runs them; no production IDS/IPS is currently in place.

---

## 5. 🗄️ Data Governance, Lakehouses & Ethics Policy

### 5.1 Storage Architecture & Cryptographic Protection
- **Relational / SQL:** PostgreSQL instances protected by multi-AZ replication, IAM authentication, and TLS 1.3 encryption.
- **Data Lakehouse & Blob Storage:** Immutable versioned object stores with customer-managed KMS encryption keys (AES-256-GCM / Post-Quantum ML-KEM-768).
- **Vector & Graph Databases:** High-dimensional vector stores and semantic property graphs partitioned with tenant-level isolation.

### 5.2 Data Ethics & Stewardship Policy
- **Zero-Data Retention (ZDR):** Sensitive user prompts, health records (HIPAA), and customer confidential artifacts are processed in RAM-only enclaves and wiped immediately upon turn finalization.
- **Model Training Privacy:** Customer data is never utilized for foundational model retraining or shared across tenant boundaries.

---

## 6. 📋 Regulatory Standards Crosswalk & Compliance Matrix

| Framework / Standard | Scope & Implementation | Verification Method |
|---|---|---|
| **NIST SP 800-207** | Zero-Trust Architecture: Explicit verification, least privilege, assume breach | Continuous Policy Engine & Envoy Gateways |
| **NIST FIPS 203 / 205** | Post-Quantum Cryptography (migration rehearsal): ML-KEM-768 is simulated in security/pqc_mtls_manager.py (random secrets with HMAC-SHA256 tickets and 300-second rotation). No production ML-KEM or SLH-DSA implementation is deployed. | Python unit tests over the simulation. This repository contains no Rust code. |
| **ISO/IEC 27001:2022** | Information Security Management System (ISMS): Access control, cryptography, operations security | Self-assessment via the compliance-audit CI workflow; no third-party ISMS audit has been completed. |
| **SOC 2 Type II** | Trust Services Criteria (CC6–CC8) used as a control model; no SOC 2 audit has been completed. | Self-assessment: CodeQL/SARIF scanning and the in-repo secret scanner. No third-party attestation. |
| **EU AI Act (2024/1689)** | Annex IV High-Risk Conformity: Risk management, logging, human oversight, cybersecurity | Deterministic Circuit Breakers & eBPF Telemetry |
| **GDPR / CCPA** | Privacy & Data Subject Rights: Automated PII redaction, Right to Erasure (<24h) | Automated Data Purge Pipelines & Zero Data Retention |
| **OSHA / ANSI** | Workplace Ergonomics & Digital Health Standards for Engineering Operations | Environmental Safety Policy & Workstation Guidelines |

---

## 7. 🔄 CI/CD, Release Management & Code Integrity

- **Static Analysis:** CodeQL AST security analysis with SARIF exports for Python and JavaScript/TypeScript.
- **Secret Scanning:** Dual-layer TruffleHog deep scan and Gitleaks pattern matching blocking uncommitted secrets at pre-commit and CI stages.
- **Supply Chain Security:** Trivy 0.35.0+ container image auditing, SLSA provenance, and automated Dependabot updates across pip, npm, Docker, and GitHub Actions.

---

*PipeFish Labs Security & Governance Council — Approved for Global Deployment.*
