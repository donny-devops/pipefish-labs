"""Generic REST connector: any bearer/API-key JSON API from env config.

Configure with a base URL and the name of the environment variable that
holds the credential. This is the escape hatch for one-off integrations;
anything that grows business logic graduates to its own connector.
"""

from __future__ import annotations

from typing import Any

from .base import BaseConnector


class GenericRestConnector(BaseConnector):
    name = "generic-rest"

    def __init__(self, *, base_url: str, auth_env: str | None = None,
                 auth_scheme: str = "bearer", **kwargs: Any) -> None:
        super().__init__(base_url=base_url, auth_env=auth_env,
                         auth_scheme=auth_scheme, **kwargs)
