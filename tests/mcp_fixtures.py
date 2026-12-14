"""Offline fixtures for the MCP server tests: a tiny real PDF and fake retrievals."""
from __future__ import annotations

import time
from pathlib import Path

from oacquire.config import DownloadResult, format_trail


def make_pdf(pages):
    """Return the bytes of a valid PDF with one text line per page (Helvetica)."""
    objs = ["<< /Type /Catalog /Pages 2 0 R >>", None,
            "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    kids = []
    for text in pages:
        safe = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        stream = f"BT /F1 12 Tf 72 720 Td ({safe}) Tj ET"
        objs.append(f"<< /Length {len(stream)} >>\nstream\n{stream}\nendstream")
        content_id = len(objs)
        objs.append("<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
                    f"/Resources << /Font << /F1 3 0 R >> >> /Contents {content_id} 0 R >>")
        kids.append(f"{len(objs)} 0 R")
    objs[1] = f"<< /Type /Pages /Kids [{' '.join(kids)}] /Count {len(kids)} >>"
    out, offsets = b"%PDF-1.4\n", []
    for i, body in enumerate(objs, start=1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n{body}\nendobj\n".encode("latin-1")
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode()
    for off in offsets:
        out += f"{off:010d} 00000 n \n".encode()
    out += (f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\n"
            f"startxref\n{xref}\n%%EOF\n").encode()
    return out


PDF_DOI = "10.1234/fixture.pdf"
NOT_FOUND_DOI = "10.1234/fixture.closed"
LOOKUP_ERROR_DOI = "10.1234/fixture.offline"
BLOCKED_DOI = "10.1234/fixture.blocked"
SLOW_DOI = "10.1234/fixture.slow"
LEAK_DOI = "10.1234/fixture.leak"

PAGES = [f"Sample article page {i}: methods and results text. " + "lorem ipsum " * 20
         for i in range(1, 4)]


def fake_retrieve_pdf(**kw):
    """Stand-in for oacquire.core.retrieve_pdf, keyed by DOI."""
    doi = kw.get("doi", "")
    outdir = Path(kw["outdir"])
    if doi == PDF_DOI:
        outdir.mkdir(parents=True, exist_ok=True)
        path = outdir / "10.1234_fixture.pdf.pdf"
        path.write_bytes(make_pdf(PAGES))
        return DownloadResult(status="downloaded", source="PMC", pdf_path=path, doi=doi,
                              pmcid_resolved="PMC0000001", note="downloaded",
                              trail=format_trail(["find:PMC:idconv_pmcid_found",
                                                  "find:PMC:pmc_aws_pdf_found:v1",
                                                  "get:PMC:downloaded"]))
    if doi == NOT_FOUND_DOI:
        return DownloadResult(status="not_found", doi=doi, note="no_pdf_url_found",
                              trail=format_trail([
                                  "find:PMC:idconv_pmcid_not_found",
                                  "find:EuropePMC:europepmc_no_results",
                                  "find:Unpaywall:unpaywall_candidates:0",
                                  "find:Crossref:crossref_lookup_error:404 Client Error: Not Found for url: x",
                                  "find:LandingPage:landing_candidates:0"]))
    if doi == LOOKUP_ERROR_DOI:
        return DownloadResult(status="not_found", doi=doi,
                              note="no_pdf_url_found:with_lookup_errors",
                              trail=format_trail([
                                  "find:PMC:idconv_error:ConnectionError(timed out)",
                                  "find:Unpaywall:unpaywall_lookup_error:ConnectionError"]))
    if doi == BLOCKED_DOI:
        return DownloadResult(status="failed", doi=doi,
                              note="all_candidates_failed:Crossref:http_error:403 Client Error",
                              trail=format_trail([
                                  "find:Crossref:crossref_candidates:1",
                                  "get:Crossref:http_error:403 Client Error: Forbidden"]))
    if doi == SLOW_DOI:
        time.sleep(5)
        return DownloadResult(status="not_found", doi=doi, note="no_pdf_url_found")
    if doi == LEAK_DOI:
        return DownloadResult(status="not_found", doi=doi,
                              note="no_pdf_url_found:with_lookup_errors",
                              trail=format_trail([
                                  ("find:OpenAlex:openalex_lookup_error:Max retries for url: "
                                  "/works/x?select=id&api_key=SUPERSECRET (Caused by timeout)")]))
    return DownloadResult(status="not_found", doi=doi, note="no_pdf_url_found")
