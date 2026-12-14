# OAcquire MCP server

Exposes OAcquire to MCP-capable agents (CrewAI, Claude Desktop, Cursor, custom
harnesses). It wraps the same `retrieve_pdf()` cascade; it adds no retrieval
logic of its own.

## Install and start

```bash
pip install "oacquire[mcp]"          # Python >= 3.10; works with mcp 1.x and 2.x
export OACQUIRE_EMAIL="you@institution.edu"
oacquire-mcp                          # stdio server; normally the client starts it
```

| Variable | Purpose | Default |
|---|---|---|
| `OACQUIRE_EMAIL` | Contact for Unpaywall/Crossref. Without it Unpaywall is skipped. | — |
| `OPENALEX_API_KEY` / `S2_API_KEY` | Enable OpenAlex / Semantic Scholar. | off |
| `OACQUIRE_MCP_OUTDIR` | Where PDFs are stored (`<doc_id>.pdf` + provenance `.json`). | `./oacquire_pdfs` |
| `OACQUIRE_MCP_TRACE` | JSONL log of every tool call (arguments and result). | off |
| `OACQUIRE_MCP_TIME_BUDGET` | Seconds per retrieval before answering `time_budget_exceeded`. | 25 |
| `OACQUIRE_MCP_TIMEOUT` | Seconds per HTTP request. | 10 |

## Tools

**`retrieve_fulltext(doi, pmid="", pmcid="", title="")`** returns:

| `status` | Meaning | `reason` |
|---|---|---|
| `retrieved` | PDF stored and validated (`%PDF-`, size). `pdf` has `doc_id`, `resource_uri`, `local_path`, `bytes`, `sha256`, `pages`. | — |
| `not_found` | Every source answered and none had an open-access copy. A 404 from an index counts as an answer. | `no_oa_copy_located` |
| `failed` | No conclusion could be reached. | `lookup_errors` (a source did not answer), `candidates_unusable` (a URL existed but did not yield a valid PDF, e.g. HTTP 403), `time_budget_exceeded`, `invalid_identifier`, `internal_error` |

Every result carries `source`, `diagnostic` (OAcquire's note), `trail` (each
discovery step and download attempt), `warnings` and a `guidance` line telling
the agent what it may conclude. API keys are redacted from all of them.

**`read_fulltext(doi, start_page=1, max_chars=12000)`** returns the text of a
retrieved PDF page by page (`status` `ok` / `not_retrieved` / `unreadable`,
`next_page` to continue).

**Resource `oacquire://pdf/{doc_id}`** returns the PDF bytes. Use it when the
client does not share the server's file system; `local_path` is only valid on
the server's machine.

## CrewAI

```python
from crewai import Agent
from crewai.mcp import MCPServerStdio

agent = Agent(..., mcps=[MCPServerStdio(command="oacquire-mcp", args=[],
                                        env={**os.environ, "OACQUIRE_MCP_TRACE": "traza.jsonl"})])
```

Two CrewAI behaviours shape the server's design:

- CrewAI names tools after the server command and truncates long names with a
  hash. Launch the server as `oacquire-mcp` so the tools are called
  `oacquire_mcp_retrieve_fulltext` and `oacquire_mcp_read_fulltext`.
- The native `mcps=` integration starts a server process per tool call and caps
  each call at 30 s. The server is therefore stateless (PDFs are found again on
  disk by DOI) and answers within `OACQUIRE_MCP_TIME_BUDGET`.

CrewAI 1.15 requires `mcp<2`; the server supports both SDK lines so it can be
installed in the same environment.

## Minimal client

`examples/mcp_client.py` starts the server, retrieves one DOI and reads the
text when a PDF was retrieved: the same three steps any agent framework runs.

```bash
python examples/mcp_client.py 10.3390/ijms18010127
```
