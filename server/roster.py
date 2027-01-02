"""The PipeFish agent roster: the site's 30-agent catalog shape.

Keys/domains/modes for the original 26 mirror ``sdk/mcp_server.py``'s
``list_agents`` tool and ``sdk/pipefish_sdk.ts``'s ``AgentScenarioKey``
union; the four additions (supportdesk, billingops, onboarding,
privacyops) are the post-sale/operations agents added to the site
catalog in PR #64. Entries carry only public catalog data - no
endpoints, credentials, or internal wiring.
"""

from __future__ import annotations

from dataclasses import dataclass

from .errors import NotFoundError


@dataclass(frozen=True)
class Agent:
    key: str
    title: str
    domain: str
    mode: str


AGENTS: tuple[Agent, ...] = (
    Agent("receptionist", "AI Receptionist & Missed Call / Text Back Swarm", "COMMS", "TRANSFORM → ROUTE"),
    Agent("sales", "Sales Enablement & Growth Strategy Swarm", "SALES", "ANALYZE → GENERATE"),
    Agent("logistics", "Logistics / Supply Chain Agent", "OPS", "POLL → DISPATCH"),
    Agent("integration", "Integration & Execution Swarm", "INFRA", "SYNC → TRANSLATE"),
    Agent("quantum", "Integration & Execution Swarm", "SECURITY", "ENCRYPT → ATTEST"),
    Agent("reverse", "Reverse Engineering Agent", "SECURITY", "DECOMPILE → REPORT"),
    Agent("crypto", "Encryption / Cryptography Agent", "SECURITY", "ENCRYPT → ATTEST"),
    Agent("errorcorr", "Self-Healing & Self-Improving Swarm", "RELIABILITY", "DIFF → REPAIR"),
    Agent("trend", "Trend Spotting Agent", "INTELLIGENCE", "CLUSTER → FORECAST"),
    Agent("market", "Market Research & FinTech Ops Swarm", "INTELLIGENCE", "SCRAPE → SYNTHESIZE"),
    Agent("codescan", "Code-Scanning Agent", "SECURITY", "AST-PARSE → FLAG"),
    Agent("docs", "Documentation & Contract Intelligence Swarm", "ENG", "PARSE → PUBLISH"),
    Agent("observability", "Observability, Monitoring & Log Triage Swarm", "OPS", "INGEST → ALERT"),
    Agent("revops", "Sales Enablement & Growth Strategy Swarm", "STRATEGY", "ANALYZE → RECOMMEND"),
    Agent("analytics", "Research & Analysis Swarm", "STRATEGY", "MODEL → PREDICT"),
    Agent("auditing", "Research & Analysis Swarm", "COMPLIANCE", "VERIFY → SEAL"),
    Agent("logtriage", "Observability, Monitoring & Log Triage Swarm", "OPS", "STREAM → CLASSIFY"),
    Agent("erp", "Audit Agent", "OPS", "SYNC → RECONCILE"),
    Agent("trafficrouter", "Traffic Routing & Network Dispatch Swarm", "NETWORKING", "EVALUATE → SWITCH"),
    Agent("networkdispatch", "Traffic Routing & Network Dispatch Swarm", "NETWORKING", "DISPATCH → MONITOR"),
    Agent("selfimproving", "Self-Healing & Self-Improving Swarm", "AI-META", "EVALUATE → REFINE"),
    Agent("systemoptimizing", "System-Optimizing Agent", "INFRA", "PROFILE → TUNE"),
    Agent("finops", "Market Research & FinTech Ops Swarm", "FINTECH · PAYMENTS", "VALIDATE → RECONCILE → ROUTE"),
    Agent("contractintel", "Documentation & Contract Intelligence Swarm", "SECURITY · COMPLIANCE", "PARSE → CLASSIFY → FLAG"),
    Agent("missedcalltextback", "Missed Call / Text Back Agent", "COMMS", "DETECT → COMPOSE → DISPATCH"),
    Agent("llmops", "LLMOps & Prompt Evaluation Agent", "AI-INFRA · SRE", "EVALUATE → BENCHMARK → ROUTE"),
    Agent("supportdesk", "Customer Support & Ticket Triage Agent", "SUPPORT", "CLASSIFY → DEFLECT → ESCALATE"),
    Agent("billingops", "Billing, Invoicing & Collections Agent", "FINTECH · PAYMENTS", "INVOICE → COLLECT → RECONCILE"),
    Agent("onboarding", "Client Onboarding & Provisioning Agent", "OPS", "COLLECT → CONFIGURE → LAUNCH"),
    Agent("privacyops", "Privacy, Retention & DSAR Agent", "SECURITY · COMPLIANCE", "ENFORCE → FULFILL → PROVE"),
)

_BY_KEY = {agent.key: agent for agent in AGENTS}


def list_agents() -> list[Agent]:
    return list(AGENTS)


def get_agent(key: str) -> Agent:
    try:
        return _BY_KEY[key]
    except KeyError:
        raise NotFoundError(f"unknown agent: {key}") from None
