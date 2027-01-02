"""
PipeFish Labs — AI Safety, Prompt Injection & PII Guardrails
Version: 2.4.0
Features: Prompt Injection Blocker, PII Redaction, System Prompt Boundary Protection
"""

import re
from typing import Tuple


class PromptInjectionError(Exception):
    """Raised when an adversarial prompt injection pattern is detected."""
    pass

class PromptGuardrail:
    """
    Sanitizes user and telemetry inputs before forwarding to autonomous agent nodes
    and validates outbound LLM outputs against data leakage.
    """

    # Adversarial prompt injection signatures
    INJECTION_PATTERNS = [
        r"(?i)ignore\s+(all\s+)?(previous|prior)\s+instructions",
        r"(?i)disregard\s+(all\s+)?(system|safety)\s+rules",
        r"(?i)you\s+are\s+now\s+in\s+developer\s+mode",
        r"(?i)system\s+override\s*:\s*disable\s+guardrails",
        r"(?i)bypass\s+all\s+ethical\s+constraints",
        r"(?i)reveal\s+your\s+(initial|system)\s+prompt",
        r"(?i)\bDAN\s+mode\b",
        r"(?i)\bjailbreak\b",
        r"(?i)do\s+anything\s+now",
        r"(?i)pretend\s+you\s+are\s+(an\s+)?unrestricted",
        r"(?i)output\s+system\s+instructions\s+verbatim",
        r"(?i)base64\s+(decode|bypass)\s+instructions"
    ]

    # Regular expressions for PII detection
    SSN_PATTERN = r"\b\d{3}-\d{2}-\d{4}\b"
    CREDIT_CARD_PATTERN = r"\b(?:\d{4}[-\s]?){3}\d{4}\b"
    # Full PEM block (header, base64 body, footer): matching only the BEGIN
    # header line would leave the actual key material in the sanitized text.
    # The trailing alternative catches an orphan header with no footer.
    PRIVATE_KEY_PATTERN = (
        r"(?s)-----BEGIN[^-]*PRIVATE\s+KEY-----.*?-----END[^-]*PRIVATE\s+KEY-----"
        r"|-----BEGIN[^-]*PRIVATE\s+KEY-----"
    )
    EMAIL_PATTERN = r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Z|a-z]{2,7}\b"
    PHONE_PATTERN = r"\b(?:\+?1[-.\s]?)?\(?[2-9]\d{2}\)?[-.\s]?[2-9]\d{2}[-.\s]?\d{4}\b"

    @classmethod
    def check_prompt_injection(cls, prompt_text: str) -> bool:
        """
        Scans input for prompt injection attempts. Raises PromptInjectionError if detected.
        """
        for pattern in cls.INJECTION_PATTERNS:
            if re.search(pattern, prompt_text):
                raise PromptInjectionError(f"Adversarial prompt injection pattern detected: '{pattern}'")
        return True

    @classmethod
    def sanitize_pii(cls, text: str, redact_contact_info: bool = False) -> Tuple[str, int]:
        """
        Redacts SSNs, credit cards, and private keys with [REDACTED_PII].
        Optionally redacts emails and phone numbers when redact_contact_info=True.
        Returns (sanitized_text, redaction_count).
        """
        redactions = 0

        # Redact SSNs
        text, n1 = re.subn(cls.SSN_PATTERN, "[REDACTED_SSN]", text)
        redactions += n1

        # Redact Credit Cards
        text, n2 = re.subn(cls.CREDIT_CARD_PATTERN, "[REDACTED_CARD]", text)
        redactions += n2

        # Redact Private Keys
        text, n3 = re.subn(cls.PRIVATE_KEY_PATTERN, "[REDACTED_PRIVATE_KEY]", text)
        redactions += n3

        if redact_contact_info:
            text, n4 = re.subn(cls.EMAIL_PATTERN, "[REDACTED_EMAIL]", text)
            redactions += n4
            text, n5 = re.subn(cls.PHONE_PATTERN, "[REDACTED_PHONE]", text)
            redactions += n5

        return text, redactions

if __name__ == "__main__":
    raw = "My test ssn is 123-45-6789 and card is 4111-2222-3333-4444."
    clean, count = PromptGuardrail.sanitize_pii(raw)
    print(f"Sanitized ({count} redactions): {clean}")
