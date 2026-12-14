"""End-to-end over the MCP protocol: a real MCP client spawns the server (stdio).

Network retrieval is replaced by fixtures inside the server process, so the
test runs offline; the transport, protocol and payloads are the real ones.
"""
import asyncio
import base64
import hashlib
import json
import os
import sys
from pathlib import Path

import pytest

pytest.importorskip("mcp")
pytest.importorskip("pypdf")

from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client

from tests import mcp_fixtures as fx

ROOT = Path(__file__).resolve().parents[1]


def _payload(result):
    """Structured output if the client exposes it, else the JSON text block."""
    structured = getattr(result, "structuredContent", None) or getattr(result, "structured_content", None)
    if structured:
        return structured.get("result", structured)
    return json.loads(result.content[0].text)


async def _session_run(tmp_path, steps):
    env = dict(os.environ, OACQUIRE_MCP_OUTDIR=str(tmp_path / "pdfs"),
               OACQUIRE_MCP_TRACE=str(tmp_path / "trace.jsonl"),
               OACQUIRE_EMAIL="test@example.org", PYTHONPATH=str(ROOT))
    params = StdioServerParameters(command=sys.executable,
                                   args=[str(ROOT / "tests" / "mcp_fake_server.py")],
                                   env=env, cwd=str(ROOT))
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            return await steps(session)


def test_tools_resource_and_trace_over_stdio(tmp_path):
    async def steps(session):
        tools = {t.name: t for t in (await session.list_tools()).tools}
        assert set(tools) == {"retrieve_fulltext", "read_fulltext"}
        schema = getattr(tools["retrieve_fulltext"], "input_schema", None) or \
            tools["retrieve_fulltext"].inputSchema          # SDK 2.x / 1.x attribute names
        assert schema["required"] == ["doi"]

        ok = _payload(await session.call_tool("retrieve_fulltext", {"doi": fx.PDF_DOI}))
        assert ok["status"] == "retrieved" and ok["source"] == "PMC"

        res = await session.read_resource(ok["pdf"]["resource_uri"])
        blob = base64.b64decode(res.contents[0].blob)
        assert blob.startswith(b"%PDF-")
        assert hashlib.sha256(blob).hexdigest() == ok["pdf"]["sha256"]

        text = _payload(await session.call_tool("read_fulltext", {"doi": fx.PDF_DOI}))
        assert text["status"] == "ok" and "methods and results" in text["text"]

        neg = _payload(await session.call_tool("retrieve_fulltext", {"doi": fx.NOT_FOUND_DOI}))
        assert (neg["status"], neg["reason"]) == ("not_found", "no_oa_copy_located")
        return ok

    ok = asyncio.run(_session_run(tmp_path, steps))
    # Same machine: the client can also open the server-side path directly.
    assert Path(ok["pdf"]["local_path"]).read_bytes().startswith(b"%PDF-")
    tools_called = [json.loads(l)["tool"] for l in (tmp_path / "trace.jsonl").read_text().splitlines()]
    assert tools_called == ["retrieve_fulltext", "read_fulltext", "retrieve_fulltext"]
