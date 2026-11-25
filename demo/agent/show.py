"""Print a Claude Code stream-json run as it happens: each tool call on one line, then the final answer."""

import json
import sys

ARG_KEYS = ("bank_transaction", "description", "account", "other_account", "rule_name", "status", "search")

for line in sys.stdin:
    try:
        event = json.loads(line)
    except ValueError:
        continue
    if event.get("type") == "assistant":
        for part in event["message"].get("content", []):
            if part.get("type") == "tool_use":
                name = part["name"].removeprefix("mcp__eat__")
                args = ", ".join(f"{part['input'][k]}" for k in ARG_KEYS if part["input"].get(k))
                color = "\033[33m" if name.startswith("propose") else "\033[2m"
                print(f"  {color}{name}\033[0m({args})", flush=True)
    elif event.get("type") == "result":
        print("\n" + (event.get("result") or ""), flush=True)
