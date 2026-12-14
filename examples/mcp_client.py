#!/usr/bin/env python3
"""Minimal MCP client for the OAcquire server: retrieve one DOI and read it.

Any MCP-capable agent framework does the same three steps: start the server,
call retrieve_fulltext, and call read_fulltext only if the PDF was retrieved.

    pip install "oacquire[mcp]"
    export OACQUIRE_EMAIL=you@institution.edu
    python examples/mcp_client.py 10.3390/ijms18010127
"""
import argparse
import asyncio
import json
import os
import shutil
import sys

from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client


def payload(result):
    """Tool result as a dict (structured output if present, else the JSON text)."""
    data = getattr(result, "structured_content", None) or getattr(result, "structuredContent", None)
    if data:
        return data.get("result", data)
    return json.loads(result.content[0].text)


async def run(doi, command):
    params = StdioServerParameters(command=command[0], args=command[1:], env=dict(os.environ))
    async with stdio_client(params) as (read, write), ClientSession(read, write) as session:
        await session.initialize()
        found = payload(await session.call_tool("retrieve_fulltext", {"doi": doi}))
        print(json.dumps({k: found.get(k) for k in ("doi", "status", "reason", "source", "diagnostic")},
                         indent=2))
        if found["status"] != "retrieved":
            print("No full text: the agent must not claim to have read this paper.")
            return
        print(f"PDF: {found['pdf']['bytes']} bytes, sha256 {found['pdf']['sha256']}")
        text = payload(await session.call_tool("read_fulltext", {"doi": doi, "max_chars": 1500}))
        print(f"\n--- pages {text['start_page']}-{text['end_page']} of {text['page_count']} ---")
        print(text["text"])


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("doi")
    ap.add_argument("--server", default="", help="Server command (default: oacquire-mcp).")
    args = ap.parse_args()
    if args.server:
        command = args.server.split()
    elif shutil.which("oacquire-mcp"):
        command = ["oacquire-mcp"]
    else:
        command = [sys.executable, "-m", "oacquire.mcp_server"]
    asyncio.run(run(args.doi, command))


if __name__ == "__main__":
    main()
