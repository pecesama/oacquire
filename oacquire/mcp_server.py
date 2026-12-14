"""
LAYER 3b - MCP server: exposes OAcquire to any MCP-capable agent.

Two tools and one resource, all thin wrappers over the existing library:

    retrieve_fulltext(doi, pmid?, pmcid?, title?)  -> structured retrieval result
    read_fulltext(doi, start_page?, max_chars?)    -> text of a retrieved PDF
    oacquire://pdf/{doc_id}                        -> the PDF bytes (resource)

Design constraints (see docs/MCP.md):
- Stateless between calls. Some clients (CrewAI's native ``mcps=``) start a
  new server process for every tool call, so retrieved PDFs live on disk under
  a stable folder and are located again by DOI.
- Bounded time. Clients cap tool execution (CrewAI: 30 s). Retrieval runs
  under a time budget and reports ``time_budget_exceeded`` instead of letting
  the client time out with an opaque error.
- Works with the MCP Python SDK 1.x (FastMCP, required by CrewAI) and 2.x
  (MCPServer).
- No secrets in the output: API keys that OAcquire may copy into diagnostic
  URLs are redacted before they reach the agent or the trace.

Configuration (environment variables):
    OACQUIRE_EMAIL              contact e-mail for Unpaywall / Crossref (recommended)
    OPENALEX_API_KEY            enables the OpenAlex source
    S2_API_KEY                  enables the Semantic Scholar source
    OACQUIRE_MCP_OUTDIR         folder for retrieved PDFs (default: ./oacquire_pdfs)
    OACQUIRE_MCP_TRACE          JSONL file where every tool call is logged
    OACQUIRE_MCP_TIME_BUDGET    seconds per retrieval before giving up (default 25)
    OACQUIRE_MCP_TIMEOUT        seconds per HTTP request (default 10)

Part of OAcquire. Copyright (c) 2026 Pedro C. Santana-Mancilla. MIT License.
"""

from __future__ import annotations

import concurrent.futures
import hashlib
import json
import os
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

try:
    from pydantic import BaseModel, Field
    try:                                    # MCP Python SDK 2.x
        from mcp.server.mcpserver import MCPServer as _Server
    except ImportError:                     # MCP Python SDK 1.x (CrewAI pins mcp<2)
        from mcp.server.fastmcp import FastMCP as _Server
except ImportError as exc:  # pragma: no cover - exercised only without the extra
    raise ImportError(
        "The OAcquire MCP server needs the optional dependencies: "
        'pip install "oacquire[mcp]"'
    ) from exc

from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from .config import TOOL_VERSION
from .core import retrieve_pdf
from .http import build_session
from .parsing import extract_doi, normalize_pmcid, normalize_pmid

# ---------------------------------------------------------------------------
# Settings
# ---------------------------------------------------------------------------

def _env_float(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, "") or default)
    except ValueError:
        return default


def _outdir() -> Path:
    return Path(os.environ.get("OACQUIRE_MCP_OUTDIR", "") or "oacquire_pdfs").resolve()


PDF_URI_PREFIX = "oacquire://pdf/"
MAX_TRAIL_ENTRIES = 30
DEFAULT_MAX_CHARS = 12_000
HARD_MAX_CHARS = 60_000

# ---------------------------------------------------------------------------
# Output models (become the tools' structured output / JSON schema)
# ---------------------------------------------------------------------------

class PdfInfo(BaseModel):
    doc_id: str = Field(description="Stable id of the retrieved PDF (derived from the DOI).")
    resource_uri: str = Field(description="MCP resource that returns the PDF bytes; works for remote clients.")
    local_path: str = Field(description="Path on the SERVER's file system; readable by the client only if it runs on the same machine.")
    bytes: int
    sha256: str
    pages: int | None = None


class RetrievalResult(BaseModel):
    doi: str = ""
    pmid: str = ""
    pmcid: str = ""
    status: Literal["retrieved", "not_found", "failed"]
    reason: str | None = Field(
        default=None,
        description=("Why it was not retrieved: no_oa_copy_located | candidates_unusable | "
                     "lookup_errors | time_budget_exceeded | invalid_identifier | internal_error"))
    source: str | None = Field(default=None, description="Source that produced the PDF.")
    pdf: PdfInfo | None = None
    diagnostic: str | None = Field(default=None, description="OAcquire's note for this record.")
    trail: list[str] = Field(default_factory=list,
                             description="Every discovery step and download attempt, in order.")
    warnings: list[str] = Field(default_factory=list)
    elapsed_seconds: float = 0.0
    oacquire_version: str = TOOL_VERSION
    guidance: str = Field(description="What the agent may and may not conclude from this result.")


class FulltextResult(BaseModel):
    doi: str
    status: Literal["ok", "not_retrieved", "unreadable"]
    doc_id: str | None = None
    page_count: int | None = None
    start_page: int | None = None
    end_page: int | None = None
    next_page: int | None = Field(default=None, description="Call again with this start_page to keep reading.")
    truncated: bool = False
    text: str = ""
    diagnostic: str | None = None


GUIDANCE = {
    "retrieved": ("Full text retrieved. Call read_fulltext with this DOI to read it before "
                  "making any claim about the paper's content."),
    "not_found": ("No open-access copy was located by any source. Screen this record on its "
                  "title/abstract only and say that the full text was not available."),
    "failed": ("Retrieval could not be completed (see reason and trail). Do not claim to have "
               "read this paper. Treat the full text as unavailable; retry at most once."),
}

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

_SECRET_PARAM = re.compile(r"((?:api_key|api-key|apikey|key|token)=)[^&\s'\")]+", re.IGNORECASE)


def redact(text: str) -> str:
    """Remove API keys that OAcquire may copy into diagnostic URLs."""
    text = _SECRET_PARAM.sub(r"\1REDACTED", text or "")
    for var in ("OPENALEX_API_KEY", "S2_API_KEY"):
        value = os.environ.get(var, "").strip()
        if value:
            text = text.replace(value, "REDACTED")
    return text


def doc_id_for(doi: str) -> str:
    """Stable, path-safe id for a DOI (DOIs are case-insensitive)."""
    return "doi-" + hashlib.sha256(doi.lower().encode("utf-8")).hexdigest()[:16]


def _pdf_path_for(doi: str) -> Path:
    """Where the server keeps the PDF of a DOI: <outdir>/<doc_id>.pdf."""
    return _outdir() / f"{doc_id_for(doi)}.pdf"


def _store(doi: str, downloaded: Path, source: str) -> Path:
    """Move a freshly downloaded PDF to its stable name and record provenance."""
    final = _pdf_path_for(doi)
    final.parent.mkdir(parents=True, exist_ok=True)
    if downloaded.resolve() != final.resolve():
        os.replace(downloaded, final)
    meta = {"doi": doi, "source": source, "oacquire_version": TOOL_VERSION,
            "retrieved_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "sha256": hashlib.sha256(final.read_bytes()).hexdigest()}
    final.with_suffix(".json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    return final


def _is_pdf(path: Path) -> bool:
    try:
        with path.open("rb") as fh:
            return fh.read(5) == b"%PDF-"
    except OSError:
        return False


def _page_count(path: Path) -> int | None:
    try:
        from pypdf import PdfReader
        return len(PdfReader(str(path)).pages)
    except Exception:
        return None


def _pdf_info(doi: str, path: Path) -> PdfInfo:
    data = path.read_bytes()
    did = doc_id_for(doi)
    return PdfInfo(doc_id=did, resource_uri=f"{PDF_URI_PREFIX}{did}", local_path=str(path),
                   bytes=len(data), sha256=hashlib.sha256(data).hexdigest(),
                   pages=_page_count(path))


def _lookup_failed(entry: str) -> bool:
    """True for a discovery step that errored without giving an answer.

    A 404 from an index ("this DOI is not here") is an answer, not a failure.
    """
    if not entry.startswith("find:") or "_error:" not in entry:
        return False
    return " 404 " not in entry and ":404 " not in entry and "404 Client Error" not in entry


def _session(timeout: int):
    """OAcquire's session with fewer retries, so one record fits the time budget."""
    session = build_session(timeout)
    retry = Retry(total=1, connect=0, read=1, backoff_factor=0.5,
                  status_forcelist=[429, 500, 502, 503, 504],
                  allowed_methods=["GET", "HEAD"], raise_on_status=False)
    adapter = HTTPAdapter(max_retries=retry)
    session.mount("https://", adapter)
    session.mount("http://", adapter)
    return session


def _trace(tool: str, arguments: dict[str, Any], result: dict[str, Any]) -> None:
    path = os.environ.get("OACQUIRE_MCP_TRACE", "").strip()
    if not path:
        return
    record = {"ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
              "tool": tool, "arguments": arguments, "result": result}
    try:
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, ensure_ascii=False) + "\n")
    except OSError as exc:  # tracing must never break a tool call
        print(f"oacquire-mcp: could not write trace: {exc}", file=sys.stderr)


# ---------------------------------------------------------------------------
# Tool logic (plain functions: testable without an MCP client)
# ---------------------------------------------------------------------------

def retrieve(doi: str, pmid: str = "", pmcid: str = "", title: str = "") -> RetrievalResult:
    t0 = time.monotonic()
    doi_n = extract_doi(doi or "").lower()
    pmid_n, pmcid_n = normalize_pmid(pmid or ""), normalize_pmcid(pmcid or "")
    warnings: list[str] = []
    email = os.environ.get("OACQUIRE_EMAIL", "").strip()
    if not email:
        warnings.append("OACQUIRE_EMAIL is not set: Unpaywall is skipped.")

    def done(**kw: Any) -> RetrievalResult:
        kw.setdefault("doi", doi_n)
        kw.setdefault("pmid", pmid_n)
        kw.setdefault("pmcid", pmcid_n)
        kw.setdefault("guidance", GUIDANCE[kw["status"]])
        return RetrievalResult(warnings=warnings,
                               elapsed_seconds=round(time.monotonic() - t0, 2), **kw)

    if not (doi_n or pmid_n or pmcid_n):
        return done(status="failed", reason="invalid_identifier",
                    diagnostic=f"No DOI, PMID or PMCID could be read from {doi!r}.")

    # Already retrieved earlier (possibly by another server process)
    if doi_n:
        cached = _pdf_path_for(doi_n)
        if cached.exists() and _is_pdf(cached):
            first_source = ""
            try:
                first_source = json.loads(cached.with_suffix(".json").read_text("utf-8"))["source"]
            except (OSError, ValueError, KeyError):
                pass
            return done(status="retrieved", source=first_source or None,
                        pdf=_pdf_info(doi_n, cached), diagnostic="already_retrieved",
                        trail=[f"get:cache:already_retrieved_from:{first_source or 'unknown'}"])

    timeout = int(_env_float("OACQUIRE_MCP_TIMEOUT", 10))
    budget = _env_float("OACQUIRE_MCP_TIME_BUDGET", 25)
    openalex_key = os.environ.get("OPENALEX_API_KEY", "").strip()
    s2_key = os.environ.get("S2_API_KEY", "").strip()
    kwargs = {"doi": doi_n, "pmid": pmid_n, "pmcid": pmcid_n, "title": title or "",
                  "outdir": _outdir() / ".incoming", "email": email, "timeout": timeout,
                  "skip_existing": False,
                  "openalex_api_key": openalex_key, "s2_api_key": s2_key,
                  "use_openalex": bool(openalex_key), "use_semantic_scholar": bool(s2_key),
                  "session": _session(timeout)}

    pool = concurrent.futures.ThreadPoolExecutor(max_workers=1)
    future = pool.submit(retrieve_pdf, **kwargs)
    try:
        r = future.result(timeout=budget)
    except concurrent.futures.TimeoutError:
        pool.shutdown(wait=False)
        return done(status="failed", reason="time_budget_exceeded",
                    diagnostic=f"No answer within {budget:.0f} s.")
    except Exception as exc:  # retrieve_pdf is designed not to raise; be safe anyway
        pool.shutdown(wait=False)
        return done(status="failed", reason="internal_error", diagnostic=redact(repr(exc)))
    pool.shutdown(wait=False)

    trail = [redact(e) for e in r.trail_entries][:MAX_TRAIL_ENTRIES]
    common = {"doi": r.doi or doi_n, "pmid": r.pmid or pmid_n,
                  "pmcid": r.pmcid_resolved or pmcid_n, "diagnostic": redact(r.note), "trail": trail}

    if r.status in ("downloaded", "skipped") and r.pdf_path and _is_pdf(Path(r.pdf_path)):
        key = common["doi"] or doi_n or (pmcid_n or pmid_n)
        stored = _store(key, Path(r.pdf_path), r.source)
        return done(status="retrieved", source=r.source or None,
                    pdf=_pdf_info(key, stored), **common)
    if r.status == "not_found":
        if any(_lookup_failed(e) for e in trail):
            return done(status="failed", reason="lookup_errors", **common)
        return done(status="not_found", reason="no_oa_copy_located", **common)
    if r.status == "failed":
        return done(status="failed", reason="candidates_unusable", **common)
    return done(status="failed", reason="internal_error", **common)


def read_text(doi: str, start_page: int = 1, max_chars: int = DEFAULT_MAX_CHARS) -> FulltextResult:
    doi_n = extract_doi(doi or "").lower()
    if not doi_n:
        return FulltextResult(doi=doi or "", status="not_retrieved",
                              diagnostic="No DOI could be read from the input.")
    path = _pdf_path_for(doi_n)
    did = doc_id_for(doi_n)
    if not (path.exists() and _is_pdf(path)):
        return FulltextResult(doi=doi_n, doc_id=did, status="not_retrieved",
                              diagnostic="Call retrieve_fulltext first; no PDF is stored for this DOI.")
    try:
        from pypdf import PdfReader
        reader = PdfReader(str(path))
        n = len(reader.pages)
    except Exception as exc:
        return FulltextResult(doi=doi_n, doc_id=did, status="unreadable",
                              diagnostic=f"pdf_parse_error:{exc}")

    max_chars = max(500, min(int(max_chars or DEFAULT_MAX_CHARS), HARD_MAX_CHARS))
    start = min(max(1, int(start_page or 1)), max(n, 1))
    parts: list[str] = []
    used, page, truncated = 0, start, False
    while page <= n:
        try:
            chunk = reader.pages[page - 1].extract_text() or ""
        except Exception:
            chunk = ""
        block = f"[page {page}]\n{chunk.strip()}\n"
        if used + len(block) > max_chars and parts:
            truncated = True
            break
        parts.append(block[: max_chars - used])
        used += len(parts[-1])
        if used >= max_chars:
            truncated = page < n
            page += 1
            break
        page += 1
    end = page - 1
    text = "\n".join(parts).strip()
    if not text.replace("[page", "").strip(" \n]0123456789"):
        return FulltextResult(doi=doi_n, doc_id=did, status="unreadable", page_count=n,
                              diagnostic="The PDF has no extractable text (scanned images?).")
    return FulltextResult(doi=doi_n, doc_id=did, status="ok", page_count=n, start_page=start,
                          end_page=end, next_page=(end + 1 if end < n else None),
                          truncated=truncated or end < n, text=text)


def pdf_bytes(doc_id: str) -> bytes:
    """Bytes of a PDF this server stored. Only ids of files in the out folder."""
    if not re.fullmatch(r"doi-[0-9a-f]{16}", doc_id or ""):
        raise ValueError("Unknown document id.")
    path = _outdir() / f"{doc_id}.pdf"
    if path.exists() and _is_pdf(path):
        return path.read_bytes()
    raise ValueError("Unknown document id.")


# ---------------------------------------------------------------------------
# MCP wiring
# ---------------------------------------------------------------------------

INSTRUCTIONS = (
    "OAcquire retrieves legally open-access full texts of scholarly articles. "
    "Use retrieve_fulltext with a DOI; if status is 'retrieved', use read_fulltext "
    "to read the text. If status is 'not_found' or 'failed', the full text is not "
    "available: never describe its content as if you had read it."
)

server = _Server(name="oacquire", instructions=INSTRUCTIONS, log_level="WARNING")


@server.tool(
    name="retrieve_fulltext",
    description=(
        "Retrieve the open-access full-text PDF of one article. Input: its DOI "
        "(PMID, PMCID and title are optional extra identifiers). Returns status "
        "'retrieved' (PDF stored; read it with read_fulltext), 'not_found' (no "
        "open-access copy located) or 'failed' (could not complete; see reason), "
        "plus the source, OAcquire's diagnostic and the full trail of attempts."
    ),
)
def retrieve_fulltext(doi: str, pmid: str = "", pmcid: str = "", title: str = "") -> RetrievalResult:
    result = retrieve(doi, pmid=pmid, pmcid=pmcid, title=title)
    _trace("retrieve_fulltext", {"doi": doi, "pmid": pmid, "pmcid": pmcid, "title": title},
           result.model_dump())
    return result


@server.tool(
    name="read_fulltext",
    description=(
        "Read the text of a PDF previously obtained with retrieve_fulltext, page by "
        "page, up to max_chars characters per call. Use next_page to continue."
    ),
)
def read_fulltext(doi: str, start_page: int = 1, max_chars: int = DEFAULT_MAX_CHARS) -> FulltextResult:
    result = read_text(doi, start_page=start_page, max_chars=max_chars)
    logged = result.model_dump()
    text = logged.pop("text", "")
    logged["text_chars"] = len(text)
    logged["text_sha256"] = hashlib.sha256(text.encode("utf-8")).hexdigest() if text else ""
    logged["text_preview"] = text[:200]
    _trace("read_fulltext", {"doi": doi, "start_page": start_page, "max_chars": max_chars}, logged)
    return result


@server.resource(PDF_URI_PREFIX + "{doc_id}", name="retrieved_pdf",
                 description="Bytes of a PDF retrieved by retrieve_fulltext.",
                 mime_type="application/pdf")
def retrieved_pdf(doc_id: str) -> bytes:
    return pdf_bytes(doc_id)


def main(argv: list[str] | None = None) -> int:
    import argparse
    ap = argparse.ArgumentParser(
        prog="oacquire-mcp",
        description="OAcquire MCP server (stdio). Configure with environment variables; "
                    "see the module docstring or docs/MCP.md.")
    ap.add_argument("--version", action="version", version=f"OAcquire {TOOL_VERSION} (MCP)")
    ap.parse_args(argv)
    server.run(transport="stdio")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
