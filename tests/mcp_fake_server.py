"""Launch the real OAcquire MCP server over stdio with offline retrieval fixtures.

Used by test_mcp_protocol.py: everything (process, stdio transport, MCP
protocol, schemas, resource reads) is real except the network retrieval.
"""
import oacquire.mcp_server as srv
from tests import mcp_fixtures

srv.retrieve_pdf = mcp_fixtures.fake_retrieve_pdf

if __name__ == "__main__":
    raise SystemExit(srv.main([]))
