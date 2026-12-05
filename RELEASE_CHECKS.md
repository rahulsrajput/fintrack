# Phase 9 — pre-release validation report

Status: development candidate, not a certified production release. Tested against the Phase 8 source archive with synthetic data on Linux. No live credentials, real payslips, or production records were used. This is a targeted regression and source review, not a comprehensive independent security audit.

## Changes

- Unified streamed, bounded response reading across Gemini, OpenAI, Claude and custom adapters. The decoded response body is capped at 2,000,000 bytes before appending chunks. Invalid JSON, duplicate object keys, non-finite JSON constants and excessively nested responses are rejected. Gemini connection/extraction shape checks return safe errors instead of unexpected attribute/type errors.
- Reject PDF files larger than 25 MiB during fingerprinting, with an individual file error. Keep the existing 15-page limit and add page dimension (2,500 points per side), cumulative preview pixel (80 million) and encoded PNG preview (18 million base64 characters) limits. These limits reduce resource exposure but do not sandbox MuPDF or guarantee a hard memory/time ceiling for hostile PDFs.
- Generalized the unexpected connection error message to the selected provider.
- Added 28 regression cases, including end-to-end actual adapter/bridge tests using HTTPX MockTransport for each provider, explicit confirmation, persistence after reopening and duplicate skip. No real provider response accuracy was measured.

## Executed validation

| Command | Observed result |
| --- | --- |
| `python -m pytest -q` on unmodified Phase 8 | 133 passed |
| `python -m pytest -q` after hardening | 161 passed in 5.17s |
| `CHROMIUM_PATH=/usr/bin/chromium python tests/smoke_ui.py` | Passed |
| `CHROMIUM_PATH=/usr/bin/chromium python tests/smoke_errors.py` | Passed |
| `node --check` on extracted inline JavaScript | Passed |
| `python -m compileall -q main.py diagnostics.py storage masking ai tests` | Passed |
| `python tests/benchmark_storage.py` | 10,000 synthetic expenses; count/total/update verified; 0.217s initial write, 0.090s reopen/read, 0.281s update on this container only |

Environment: Python 3.13, HTTPX 0.28.1, PyMuPDF 1.26.7, pytest 9.0.2, Playwright 1.57.0, system Chromium. PyWebView and Keyring were not installed in this Linux environment. The Chromium tests exercise the real HTML against the Python bridge, not a native Windows window. The initial four added E2E cases had a missing fixture import; corrected before the final passing run.

## Release gates still open

- Native Windows 11: actual PyWebView/WebView2 startup, dialogs, keyring/Windows Credential Manager, closing with pending saves, high DPI, installer upgrade/uninstall behavior.
- Real API compatibility, cost, extraction accuracy on varied supported layouts, and actual visual redaction review. Mock tests verify integration rather than extraction correctness. Keep privacy review on by default; unconfigured text, vector graphics and some unusual written amounts may remain visible. No guarantee of anonymization or zero leakage.
- Local financial JSON and backups are not encrypted by fin.track. OS-level access controls, device encryption and backup hygiene are user responsibilities. API keys have separate optional Windows vault storage.
- Dependency vulnerability scanning and clean Windows installation testing are outstanding. No claim of zero vulnerabilities. In-process PDF parsing is not a security sandbox, and HTTP read timeouts are not a hard wall-clock cancellation deadline.
- PyMuPDF/MuPDF licensing: official documentation identifies AGPLv3 or commercial licensing (https://pymupdf.io/licensing). Decide on compliant open-source distribution including notices and corresponding source obligations, a commercial license, or a replacement PDF engine before publishing an installer. No distribution license decision was made on behalf of the user.
- Public GitHub release and Windows executable are not produced by this phase.

## Reproduce

From the project folder, install runtime dependencies and test dependencies (`python -m pip install -r requirements.txt`, then `python -m pip install pytest playwright`). Run `python -m pytest -q`, `python tests/benchmark_storage.py`. For optional browser checks install Playwright Chromium (`python -m playwright install chromium`) or set CHROMIUM_PATH to an installed Chromium executable; run both smoke scripts above. On Windows PowerShell use `$env:CHROMIUM_PATH = 'C:\path\to\chrome.exe'` if using a custom executable.

No data migration or new runtime dependencies. Close the previous version and back up the entire local FinTrack data folder before replacing source files. Historical README phase notes describe earlier limitations; the later sections supersede them.

## Phase 10 packaging validation

Executed in Linux: 161 backend tests passed (5.39s); both Chromium smoke scripts passed; Python version command returned 1.0.0-rc.1; main/version compilation passed; static version/installer mutex consistency, absence of install/uninstall deletion directives, ICO readability and workflow YAML parsing passed. No PowerShell execution, Windows compilation, installer run, dependency vulnerability audit, signing or GitHub workflow execution took place. See WINDOWS_RELEASE.md.

## RC.2 follow-up
The earlier results above apply to the earlier release candidate. See `RC2_RELEASE_NOTES.md` for current scope and validation limitations. RC.2 must be built and smoke-tested on native Windows again before release.

## RC.3 follow-up
188 backend tests passed, including 12 new comprehensive-extraction/selection cases. Both Chromium smoke suites passed. See RC3_RELEASE_NOTES.md; earlier reports are historical, not a claim of native Windows release validation.
