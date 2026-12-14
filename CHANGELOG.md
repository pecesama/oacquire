# Changelog

All notable changes to this project are documented here.
Format follows [Keep a Changelog](https://keepachangelog.com/); versioning follows [SemVer](https://semver.org/).

## [2.1.0] — 2026-12-14

### Added
- MCP server (`oacquire-mcp`, extra `oacquire[mcp]`): tools `retrieve_fulltext`
  and `read_fulltext`, resource `oacquire://pdf/{doc_id}`, optional JSONL trace
  of every call. Results distinguish `retrieved`, `not_found` and `failed` (with
  a reason) and never include API keys. Supports MCP SDK 1.x and 2.x. See
  `docs/MCP.md`.
- `examples/mcp_client.py`: minimal MCP client (retrieve one DOI, read its text).
- Test workflow (`.github/workflows/tests.yml`): the offline suite on Linux,
  macOS and Windows, Python 3.10–3.13, and the MCP tests against SDK 1.x and 2.x.

### Changed
- Requires Python 3.10 or later. Python 3.9 reached end of life in October 2025
  and could no longer be set up on GitHub's Ubuntu runners; users on 3.9 can
  stay on 2.0.1.
- Citation: OAcquire is cited as software through its Zenodo record. `oacquire
  --citation`, `oacquire.CITATION`, `CITATION.cff` and the README now give the
  concept DOI and the installed version; the references to a companion paper
  (arXiv preprint) were removed.

### Removed
- `oacquire.egg-info/`, committed by mistake in 2.0.1; build outputs and tool
  caches are now git-ignored.
- `requirements.txt`, which duplicated `pyproject.toml`; the dev container
  installs `.[app]` instead.
- `examples/sample_download_report.csv` (unreferenced; outdated report schema).
- Unused imports in every module and the unused `_SOURCE_FLAG_NAMES` constant.
- `zenodo.json`: Zenodo only reads `.zenodo.json`, so it was never used;
  `CITATION.cff` remains the single source of citation metadata.

### Fixed
- Encoding damage (byte-order mark, mojibake) in `CHANGELOG.md` and `CITATION.cff`.
- README now documents the `trail` field and the `no_pdf_url_found` notes.
- Web app URL in `pyproject.toml` and `CITATION.cff`: https://openacquire.streamlit.app.

## [2.0.1] — 2026-12-09

### Fixed
- **PMC source restored.** PMC removed the OA Web Service API (`oa.fcgi`) and
  the legacy FTP article files in August 2026, so the PMC source had stopped
  returning candidates. It now reads the per-article metadata JSON in the PMC
  Cloud Service (`pmc-oa-opendata` on AWS Open Data) and downloads the PDF of
  the chosen version. Version choice follows PMC's guidance: published version
  over author manuscript, OA Subset over the rest, version number only as a
  tie-breaker. Europe PMC's PMCID fallback uses the same route.
- `--citation` printed a placeholder Zenodo DOI in the 2.0.0 wheel on PyPI.
- The User-Agent still identified the tool as `open-pdf-downloader`.

### Added
- `trail` field on `DownloadResult` and `trail` column (last) in the CSV report:
  every discovery step (`find:<Source>:<note>`) and download attempt
  (`get:<Source>:<note>`), so a failed cascade shows what each source did, not
  only the last error.
- Unpaywall, Crossref and the landing-page scanner now report lookup errors and
  candidate counts instead of failing silently.
- `not_found` results whose discovery hit a lookup error carry the note
  `no_pdf_url_found:with_lookup_errors`, so a network outage is no longer
  indistinguishable from a work with no OA copy.

### Note for benchmark users
Results from 2.0.0 understate PMC and Europe PMC for runs after August 2026.

## [2.0.0] — 2026-07-12

Renamed from `open_pdf_downloader` to **OAcquire**, reflecting what the tool
actually is: an acquisition layer for research pipelines, not a download script.

### Added
- Installable package (`pip install oacquire`) with an `oacquire` console script.
- Public API surface via `oacquire/__init__.py` (`retrieve_pdf`, `build_session`,
  `DownloadResult`, `DiscoveryConfig`).
- Offline test suite (29 tests, no network access) and CI across
  Linux/macOS/Windows × Python 3.9/3.11/3.12.
- `--version` and `--citation` flags; the canonical citation is now emitted by
  the tool itself.
- `CITATION.cff` with a `preferred-citation` block.
- `CONTRIBUTING.md` documenting the source-adapter contract.

### Changed
- **BREAKING:** module renamed `open_pdf_downloader` → `oacquire`. The old
  import path still works via a deprecation shim and will be removed in v3.0.0.
- Monolithic 1,296-line module split along its existing layer boundaries into
  `config` / `http` / `parsing` / `sources` / `core` / `cli`.
- `DownloadResult` fields now have defaults; constructing one no longer requires
  all ten positional arguments. The CSV report schema is unchanged.

### Migration
```python
# before
from open_pdf_downloader import retrieve_pdf
# after
from oacquire import retrieve_pdf
```
```bash
# before
python open_pdf_downloader.py --input lit.csv
# after
oacquire --input lit.csv
```

## [1.1] — 2026-04-17
- Streamlit web interface; fixes to the candidate cascade.

## [1.0] — 2026-04-16
- Initial release: seven-source cascade, CLI, CSV audit log.

