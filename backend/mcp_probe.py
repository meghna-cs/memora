"""Opt-in, read-only check of Geniffy's native MCP endpoint."""
import json
import sys

import httpx

from .app.config import Settings


def call(client, method, message_id=None, params=None):
    message = {"jsonrpc": "2.0", "method": method}
    if message_id is not None:
        message["id"] = message_id
    if params is not None:
        message["params"] = params
    with client.stream("POST", "/mcp", json=message) as response:
        if not response.is_success:
            raise RuntimeError(f"Geniffy MCP {method} returned HTTP {response.status_code}.")
        if response.headers.get("Mcp-Session-Id"):
            client.headers["Mcp-Session-Id"] = response.headers["Mcp-Session-Id"]
        if message_id is None:
            return None
        if "text/event-stream" in response.headers.get("content-type", ""):
            for line in response.iter_lines():
                if line.startswith("data:"):
                    candidate = json.loads(line[5:])
                    if candidate.get("id") == message_id:
                        return candidate
            raise RuntimeError(f"Geniffy MCP did not complete {method}.")
        return json.loads(response.read())


def main():
    key = Settings.load().key.get_secret_value()
    if not key:
        sys.exit("Configure the restricted Geniffy key before running the MCP probe.")
    with httpx.Client(
        base_url="https://api.geniffy.com", follow_redirects=False, timeout=20,
        headers={"Authorization": f"Bearer {key}", "Accept": "application/json, text/event-stream"},
    ) as client:
        initialization = call(client, "initialize", 1, {
            "protocolVersion": "2025-06-18", "capabilities": {},
            "clientInfo": {"name": "MEMORA MCP probe", "version": "0.1.0"},
        })
        version = initialization.get("result", {}).get("protocolVersion")
        if not version:
            raise RuntimeError("Geniffy did not negotiate an MCP version.")
        client.headers["MCP-Protocol-Version"] = version
        call(client, "notifications/initialized")
        listing = call(client, "tools/list", 2)
        names = {tool["name"] for tool in listing.get("result", {}).get("tools", [])}
        if not {"briefing", "search", "remember"}.issubset(names):
            raise RuntimeError("Expected Geniffy MCP tools were not advertised.")
        called = call(client, "tools/call", 3, {
            "name": "briefing", "arguments": {"cue": "MEMORA artifact configuration and handoff", "project": "MEMORA"},
        })
        result = called.get("result")
        if not result or result.get("isError") or not (result.get("content") or result.get("structuredContent")):
            raise RuntimeError("Geniffy's native briefing tool did not complete.")
        print("PASS Geniffy native MCP initialization, tool discovery, and briefing.")


if __name__ == "__main__":
    main()
