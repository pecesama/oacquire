"""PMC Cloud Service (AWS) adapter and trail tests — offline, with a fake session."""
import json

import requests

from oacquire import config
from oacquire.config import DiscoveryConfig, format_trail
from oacquire.sources import (_collect_pdf_candidates, find_pmc_pdf, parse_pmc_metadata_keys,
                              pick_pmc_version, pmc_s3_to_https)

BASE = config.PMC_AWS_BASE

LISTING = """<?xml version="1.0" encoding="UTF-8"?>
<ListBucketResult xmlns="http://s3.amazonaws.com/doc/2006-03-01/">
  <Name>pmc-oa-opendata</Name>
  <Prefix>metadata/PMC123.</Prefix>
  <Contents><Key>metadata/PMC123.1.json</Key></Contents>
  <Contents><Key>metadata/PMC123.2.json</Key></Contents>
</ListBucketResult>"""

EMPTY_LISTING = """<?xml version="1.0" encoding="UTF-8"?>
<ListBucketResult xmlns="http://s3.amazonaws.com/doc/2006-03-01/">
  <Name>pmc-oa-opendata</Name><KeyCount>0</KeyCount>
</ListBucketResult>"""

V1_MANUSCRIPT = {
    "pmcid": "PMC123", "version": 1, "is_manuscript": True, "is_pmc_openaccess": False,
    "pdf_url": "s3://pmc-oa-opendata/PMC123.1/PMC123.1.pdf?md5=aaa",
}
V2_PUBLISHED = {
    "pmcid": "PMC123", "version": 2, "is_manuscript": False, "is_pmc_openaccess": True,
    "pdf_url": "s3://pmc-oa-opendata/PMC123.2/PMC123.2.pdf?md5=bbb",
}


class FakeResponse:
    def __init__(self, status=200, text="", payload=None):
        self.status_code = status
        self.text = text if payload is None else json.dumps(payload)
        self._payload = payload

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(f"{self.status_code} Error")

    def json(self):
        return self._payload if self._payload is not None else json.loads(self.text)


class FakeSession:
    """Maps URL prefixes to responses; records every URL requested."""

    def __init__(self, routes):
        self.routes = routes
        self.calls = []

    def get(self, url, timeout=None, **kwargs):
        self.calls.append(url)
        for prefix, resp in self.routes.items():
            if url.startswith(prefix):
                if isinstance(resp, Exception):
                    raise resp
                return resp
        return FakeResponse(status=404)


def test_s3_url_becomes_public_https_without_md5():
    assert pmc_s3_to_https(V2_PUBLISHED["pdf_url"]) == f"{BASE}/PMC123.2/PMC123.2.pdf"


def test_non_bucket_url_is_left_alone():
    url = "https://example.org/paper.pdf?token=1"
    assert pmc_s3_to_https(url) == url


def test_listing_keeps_only_exact_pmcid():
    xml = LISTING.replace("</ListBucketResult>",
                          "<Contents><Key>metadata/PMC1234.1.json</Key></Contents></ListBucketResult>")
    assert parse_pmc_metadata_keys(xml, "PMC123") == [
        (1, "metadata/PMC123.1.json"), (2, "metadata/PMC123.2.json")]


def test_published_version_beats_manuscript_regardless_of_number():
    flipped = [dict(V2_PUBLISHED, version=1), dict(V1_MANUSCRIPT, version=2)]
    assert pick_pmc_version(flipped)["is_manuscript"] is False


def test_versions_without_pdf_are_not_eligible():
    assert pick_pmc_version([dict(V2_PUBLISHED, pdf_url="")]) is None


def test_find_pmc_pdf_end_to_end():
    session = FakeSession({
        f"{BASE}/?list-type=2": FakeResponse(text=LISTING),
        f"{BASE}/metadata/PMC123.1.json": FakeResponse(payload=V1_MANUSCRIPT),
        f"{BASE}/metadata/PMC123.2.json": FakeResponse(payload=V2_PUBLISHED),
    })
    url, note = find_pmc_pdf(session, "123", timeout=5)
    assert url == f"{BASE}/PMC123.2/PMC123.2.pdf"
    assert note == "pmc_aws_pdf_found:v2"
    assert "prefix=metadata%2FPMC123." in session.calls[0]


def test_find_pmc_pdf_not_in_dataset():
    session = FakeSession({f"{BASE}/?list-type=2": FakeResponse(text=EMPTY_LISTING)})
    assert find_pmc_pdf(session, "PMC999", timeout=5) == ("", "pmc_aws_not_in_dataset")


def test_find_pmc_pdf_network_error_is_reported_not_raised():
    session = FakeSession({f"{BASE}/?list-type=2": requests.ConnectionError("boom")})
    url, note = find_pmc_pdf(session, "PMC123", timeout=5)
    assert url == "" and note.startswith("pmc_aws_list_error:")


def test_trail_separates_network_errors_from_absence():
    """A lookup error must be visible even when no candidate is found."""
    session = FakeSession({
        "https://pmc.ncbi.nlm.nih.gov/tools/idconv": FakeResponse(payload={"records": [{}]}),
        "https://api.unpaywall.org": requests.ConnectionError("unreachable"),
        "https://api.crossref.org": FakeResponse(payload={"message": {"link": []}}),
    })
    cfg = DiscoveryConfig(email="a@b.org", use_europepmc=False, use_landing_page=False)
    trail = []
    _, candidates = _collect_pdf_candidates(
        session, doi="10.1/x", pmcid="", pmid="", title="", cfg=cfg, trail=trail)
    assert candidates == []
    assert "find:PMC:idconv_pmcid_not_found" in trail
    assert any(t.startswith("find:Unpaywall:unpaywall_lookup_error:") for t in trail)
    assert "find:Crossref:crossref_candidates:0" in trail


def test_format_trail_is_csv_safe():
    out = format_trail(["find:A:x\ny", "get:B:" + "z" * 500, "c | d"])
    parts = out.split(config.TRAIL_SEPARATOR)
    assert parts[0] == "find:A:x y"
    assert len(parts[1]) == config.TRAIL_ENTRY_MAX_CHARS
    assert parts[2] == "c / d"


def test_not_found_is_flagged_when_a_lookup_errored(monkeypatch, tmp_path):
    import oacquire.core as core

    def fake_collect(session, *, trail, **kw):
        trail.append("find:Unpaywall:unpaywall_lookup_error:timeout")
        return "", []

    monkeypatch.setattr(core, "_collect_pdf_candidates", fake_collect)
    r = core.retrieve_pdf(doi="10.1/x", outdir=tmp_path, session=FakeSession({}))
    assert r.status == "not_found"
    assert r.note == "no_pdf_url_found:with_lookup_errors"
    assert r.trail_entries == ["find:Unpaywall:unpaywall_lookup_error:timeout"]
