# Changelog

All notable changes to this project are documented here.
Format follows [Keep a Changelog](https://keepachangelog.com/); versioning follows [SemVer](https://semver.org/).

## [2.0.1] â€” 2026-12-09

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

## [2.0.0] â€” 2026-07-12

Renamed from `open_pdf_downloader` to **OAcquire**, reflecting what the tool
actually is: an acquisition layer for research pipelines, not a download script.

### Added
- Installable package (`pip install oacquire`) with an `oacquire` console script.
- Public API surface via `oacquire/__init__.py` (`retrieve_pdf`, `build_session`,
  `DownloadResult`, `DiscoveryConfig`).
- Offline test suite (29 tests, no network access) and CI across
  Linux/macOS/Windows Ã— Python 3.9/3.11/3.12.
- `--version` and `--citation` flags; the canonical citation is now emitted by
  the tool itself.
- `CITATION.cff` with a `preferred-citation` block.
- `CONTRIBUTING.md` documenting the source-adapter contract.

### Changed
- **BREAKING:** module renamed `open_pdf_downloader` â†’ `oacquire`. The old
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

## [1.1] â€” 2026-04-17
- Streamlit web interface; fixes to the candidate cascade.

## [1.0] â€” 2026-04-16
- Initial release: seven-source cascade, CLI, CSV audit log.

