"""`eat mcp` with one or two changes, for before-and-after measurements. EAT_BENCH_VARIANT picks them:

  limit     run_rules asks the engine for up to 5,000 lines instead of its default 500. Above 500
            unreconciled lines the default re-reads the same first 500, so the agent never sees the
            leftovers dated after them.
  compact   smaller tool results. Same tools, same ERPNext calls, same answers; only redundant bytes go:
  - JSON results are sent without indentation (the MCP library pretty-prints dict results with indent=2);
  - null and empty-string fields are left out (list_proposals carries four nulls per row);
  - list_accounts drops `company` (the same on every row) and `account_name` (the name without its suffix).

Both wrap src/eat/mcp/server.py rather than changing it, so other sites' agents are unaffected while
they're measured. If the numbers hold, the changes belong in server.py and the engine themselves.
"""

from __future__ import annotations

import os

import pydantic_core
from mcp.server.mcpserver.utilities import func_metadata

from eat.mcp import server

DROP = {"list_accounts": ("company", "account_name")}


class _CompactJSON:
    """pydantic_core as func_metadata uses it, minus the indentation."""

    def __getattr__(self, name):
        return getattr(pydantic_core, name)

    @staticmethod
    def to_json(value, *args, indent=None, **kwargs):
        return pydantic_core.to_json(value, *args, **kwargs)


VARIANT = set(filter(None, os.environ.get("EAT_BENCH_VARIANT", "").split(",")))
if "compact" in VARIANT:
    func_metadata.pydantic_core = _CompactJSON()


def prune(value, drop=()):
    if isinstance(value, dict):
        return {k: prune(v) for k, v in value.items() if v is not None and v != "" and k not in drop}
    if isinstance(value, list):
        return [prune(v, drop) for v in value]
    return value


class VariantTools(server.Tools):
    def get(self, tool, method, **params):
        out = super().get(tool, method, **params)
        return prune(out, DROP.get(tool, ())) if "compact" in VARIANT else out

    def post(self, tool, method, **body):
        if tool == "run_rules" and "limit" in VARIANT:
            body["limit"] = 5000
        out = super().post(tool, method, **body)
        return prune(out) if "compact" in VARIANT else out

    def propose(self, *args, **kwargs):
        out = super().propose(*args, **kwargs)
        return prune(out) if "compact" in VARIANT else out


if __name__ == "__main__":
    unknown = VARIANT - {"compact", "limit"}
    if unknown:
        raise SystemExit(f"Unknown EAT_BENCH_VARIANT: {sorted(unknown)}")
    server.build(VariantTools(server.agent_client())).run("stdio")
