"""PipeFish Labs server platform (Phase 1 scaffold).

Surfaces: DB administration layer, MCP server, FastAPI HTTP API, A2A
communication, and API integrations. See DESIGN.md for the architecture,
the security invariants, and what is Phase 1 vs later phases.

Nothing in this package is production-deployed; it is a reviewed scaffold
that extends (and interoperates with) the existing edge Worker in
``src/index.ts`` and the reference MCP server in ``sdk/mcp_server.py``.
"""

__version__ = "0.1.0"
