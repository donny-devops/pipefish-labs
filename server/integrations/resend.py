"""Resend connector: send email via the Resend API.

Credential: ``RESEND_API_KEY`` from the environment (fail closed).
The inbound side of Resend (Svix-signed ``email.received`` webhooks) is
handled by the edge Worker and by ``security.verify_svix`` - this
connector is outbound only.
"""

from __future__ import annotations

from typing import Any

from .base import BaseConnector


class ResendConnector(BaseConnector):
    name = "resend"

    def __init__(self, **kwargs: Any) -> None:
        kwargs.setdefault("base_url", "https://api.resend.com")
        kwargs.setdefault("auth_env", "RESEND_API_KEY")
        super().__init__(**kwargs)

    def send_email(self, *, sender: str, to: str | list[str], subject: str,
                   html: str | None = None, text: str | None = None,
                   idempotency_key: str | None = None) -> Any:
        body: dict[str, Any] = {"from": sender, "to": to, "subject": subject}
        if html is not None:
            body["html"] = html
        if text is not None:
            body["text"] = text
        return self.post("/emails", json_body=body, idempotency_key=idempotency_key)
