"""API integration framework.

``BaseConnector`` provides the shared behavior: auth from the
environment, retry with backoff on 429/5xx, idempotency keys on
mutating calls, and structured error mapping. Concrete connectors:
Resend (email) and a generic REST connector.

Stripe is intentionally NOT re-implemented here: the repo already has
Stripe payments/entitlements in the PipeFish middleware and Stripe
secrets wired on the edge Worker. See DESIGN.md.
"""

from .base import BaseConnector, ConnectorError
from .generic import GenericRestConnector
from .resend import ResendConnector

__all__ = ["BaseConnector", "ConnectorError", "GenericRestConnector", "ResendConnector"]
