"""MCP server logic, offline (no network, retrieve_pdf is replaced by fixtures)."""
import hashlib
import json

import pytest

pytest.importorskip("mcp")
pytest.importorskip("pypdf")

import oacquire.mcp_server as srv
from tests import mcp_fixtures as fx


@pytest.fixture(autouse=True)
def offline(monkeypatch, tmp_path):
    monkeypatch.setenv("OACQUIRE_MCP_OUTDIR", str(tmp_path / "pdfs"))
    monkeypatch.setenv("OACQUIRE_EMAIL", "test@example.org")
    monkeypatch.delenv("OACQUIRE_MCP_TRACE", raising=False)
    monkeypatch.setattr(srv, "retrieve_pdf", fx.fake_retrieve_pdf)


def test_retrieved_pdf_is_stored_under_stable_id_and_readable_as_resource(tmp_path):
    r = srv.retrieve(fx.PDF_DOI)
    assert r.status == "retrieved" and r.source == "PMC" and r.reason is None
    assert r.pmcid == "PMC0000001"
    assert r.pdf.doc_id == srv.doc_id_for(fx.PDF_DOI)
    assert r.pdf.local_path.endswith(f"{r.pdf.doc_id}.pdf")
    assert r.pdf.pages == 3
    data = srv.pdf_bytes(r.pdf.doc_id)
    assert hashlib.sha256(data).hexdigest() == r.pdf.sha256
    meta = json.loads((tmp_path / "pdfs" / f"{r.pdf.doc_id}.json").read_text())
    assert meta["doi"] == fx.PDF_DOI and meta["source"] == "PMC"


def test_second_call_is_served_from_disk_without_retrieving(monkeypatch):
    srv.retrieve(fx.PDF_DOI)
    monkeypatch.setattr(srv, "retrieve_pdf", lambda **kw: pytest.fail("should use the stored PDF"))
    r = srv.retrieve(fx.PDF_DOI.upper())          # DOIs are case-insensitive
    assert r.status == "retrieved" and r.source == "PMC"
    assert r.trail == ["get:cache:already_retrieved_from:PMC"]


def test_clean_negative_is_not_found_even_with_index_404():
    r = srv.retrieve(fx.NOT_FOUND_DOI)
    assert (r.status, r.reason) == ("not_found", "no_oa_copy_located")
    assert r.pdf is None and len(r.trail) == 5


def test_lookup_errors_are_a_failure_not_a_negative():
    r = srv.retrieve(fx.LOOKUP_ERROR_DOI)
    assert (r.status, r.reason) == ("failed", "lookup_errors")


def test_blocked_candidates_are_a_failure():
    r = srv.retrieve(fx.BLOCKED_DOI)
    assert (r.status, r.reason) == ("failed", "candidates_unusable")
    assert "403" in r.diagnostic


def test_invalid_identifier_does_not_call_oacquire(monkeypatch):
    monkeypatch.setattr(srv, "retrieve_pdf", lambda **kw: pytest.fail("must not be called"))
    r = srv.retrieve("not a doi")
    assert (r.status, r.reason) == ("failed", "invalid_identifier")


def test_time_budget(monkeypatch):
    monkeypatch.setenv("OACQUIRE_MCP_TIME_BUDGET", "0.5")
    r = srv.retrieve(fx.SLOW_DOI)
    assert (r.status, r.reason) == ("failed", "time_budget_exceeded")
    assert r.elapsed_seconds < 3


def test_api_keys_never_reach_the_agent(monkeypatch):
    monkeypatch.setenv("OPENALEX_API_KEY", "SUPERSECRET")
    r = srv.retrieve(fx.LEAK_DOI)
    dumped = r.model_dump_json()
    assert "SUPERSECRET" not in dumped and "api_key=REDACTED" in dumped


def test_missing_email_is_reported_as_warning(monkeypatch):
    monkeypatch.delenv("OACQUIRE_EMAIL")
    assert any("OACQUIRE_EMAIL" in w for w in srv.retrieve(fx.NOT_FOUND_DOI).warnings)


def test_read_fulltext_pages_and_continuation():
    srv.retrieve(fx.PDF_DOI)
    full = srv.read_text(fx.PDF_DOI)
    assert full.status == "ok" and full.page_count == 3 and full.next_page is None
    assert "Sample article page 3" in full.text
    part = srv.read_text(fx.PDF_DOI, start_page=1, max_chars=500)
    assert part.status == "ok" and part.truncated
    assert part.next_page == part.end_page + 1


def test_read_fulltext_before_retrieval():
    r = srv.read_text(fx.NOT_FOUND_DOI)
    assert r.status == "not_retrieved" and r.text == ""


def test_resource_rejects_unknown_or_unsafe_ids():
    for bad in ("../etc/passwd", "doi-xyz", "doi-0123456789abcdef"):
        with pytest.raises(ValueError):
            srv.pdf_bytes(bad)


def test_trace_logs_calls_without_full_text(monkeypatch, tmp_path):
    trace = tmp_path / "trace.jsonl"
    monkeypatch.setenv("OACQUIRE_MCP_TRACE", str(trace))
    srv.retrieve_fulltext(fx.PDF_DOI)
    srv.read_fulltext(fx.PDF_DOI)
    rows = [json.loads(line) for line in trace.read_text().splitlines()]
    assert [r["tool"] for r in rows] == ["retrieve_fulltext", "read_fulltext"]
    assert rows[0]["arguments"]["doi"] == fx.PDF_DOI
    assert rows[0]["result"]["status"] == "retrieved"
    assert "text" not in rows[1]["result"] and rows[1]["result"]["text_chars"] > 0
