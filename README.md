# fin.track — Phase 3: automatic recurring expenses

Development build. Reuses Phase 1's PyWebView window and existing fin.track HTML. No database, hosted service, Node.js runtime, or custom REST server is required. No AI requests are enabled. Phase 3 retains Phase 2 storage and adds the recurring payment scheduler.

## Upgrade from Phase 2 (Windows)

1. Wait for **Saved locally** in Phase 2 and close the window. Do not run both versions together.
2. As a precaution, copy `%LOCALAPPDATA%\FinTrack` to a private backup folder. These files can contain sensitive financial and masking values.
3. Extract Phase 3 into a new project folder. Open PowerShell in `fintrack_phase3`.
4. With Python installed, run:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe main.py
```

After dependency installation, `start.bat` also launches the application. PyWebView may require the Windows WebView2 runtime. This is still a development build, not an installer.

The first successful launch automatically migrates Phase 1's `state.json`, adding missing record IDs and source metadata, and retaining all valid financial values and supported settings. The original `state.json` remains untouched as a migration safety copy; Phase 2 does not write to it. Do not continue editing records in Phase 1 after upgrading: old and new files are independent. Invalid or corrupt legacy data causes a visible load error rather than being discarded. Contact the developer with the error text, not your actual financial data.

A new installation starts empty (apart from a default Salary source in the UI and standard categories). No user records or credentials are bundled.

## Active storage layout

The data lives outside the project folder, under `%LOCALAPPDATA%\FinTrack` on Windows. On other platforms, the fallback is `~/.local/share/FinTrack` unless LOCALAPPDATA is set.

```text
FinTrack/
├── state.json                      # only if migrated; original Phase 1 file
├── data/
│   ├── income_sources.json
│   ├── income.json
│   ├── expenses.json
│   ├── categories.json
│   ├── budgets.json
│   ├── recurring_expenses.json
│   ├── sync_history.json           # empty, reserved for Phase 4
│   └── documents.json              # empty, reserved for document integration
├── config/
│   ├── settings.json
│   ├── mask_config.json
│   └── storage_config.json
└── backups/
    └── last_good.json              # created after a changed save; previous committed snapshot
```

Each active file has a `schema_version` and `data` wrapper. Income sources store column metadata and stable IDs; income rows reference a source ID and have their own ID. Expenses, budgets and recurring rules have IDs. A missing optional income field is equivalent to null, and the UI shows a dash (not zero). Explicit nulls are also supported. A new source or column does not alter unrelated sources. Editing a record retains its ID.

## Storage and validation

- `storage/base_storage.py`: backend-neutral read/write adapter contract.
- `storage/storage_manager.py`: selects the active JSON adapter. SQL/NoSQL adapters are future work.
- `storage/json_storage.py`: separate domain files, schema versioning, atomic replacement, in-process lock, write-ahead recovery journal and rolling previous-state backup.
- `storage/schema_validator.py`: allowlisted state keys; valid dates and months; finite monetary amounts; positive expenses and budget limits; unique IDs; one income row per source/month and one budget per category/month; known categories; source-specific columns; supported configuration values.
- `main.py`: PyWebView bridge and the shared Windows mutex (prevents opening Phase 1 and Phase 2 concurrently).
- `frontend/index.html`: existing UI with stable IDs, null rendering, backend-validated financial backup restore, and save error messages.

The UI still uses the existing load/save snapshot bridge. All submitted state is validated by Python, and only changed domain files are rewritten. The rolling recovery backup is a complete snapshot and is also rewritten on changed commits. This is not yet a per-record transactional service or suitable for multiple concurrent users. There is a 25 MB serialized state limit, retained from Phase 1. Future database support will need further adapter development.

## Backup and recovery

A normal interrupted multi-file commit leaves `.pending-transaction.json`, which is validated and replayed at the next load. Do not edit or delete the journal. The last committed state before a changed save is kept in `backups/last_good.json`. If no valid recovery journal exists and a data file is corrupt or missing, the application refuses to overwrite it.

For explicit rollback to the previous committed snapshot, close the app and run:

```powershell
.\.venv\Scripts\python.exe main.py --restore-last-good
```

This replaces the active domain files with the validated previous snapshot. It preserves replaced files in a timestamp-independent `backups/before_restore_*` quarantine folder. Changes after the backup are not included in the restored active state. If there is no recovery backup yet, preserve all files and use the original Phase 1 migration copy or a user-created backup rather than attempting deletion. The rollback command uses the same Windows single-instance guard.

The UI's Export backup and Restore backup features continue to handle financial-only backups (income, expenses, budgets, categories). Restore is now validated in Python before confirmation. They exclude masking values and credentials. The internal local recovery snapshot **does** include masking values/settings, as does the original migration copy. Keep backups private. JSON files are plaintext; they are not encrypted. No API key is stored. Secure key storage will be implemented with AI integration.

## Verify on your Windows computer

1. Open the new version; check existing Phase 1 records and settings.
2. Add/edit/delete income and expenses and check the corresponding JSON file.
3. Add a company-specific column; existing rows should display a dash until filled.
4. Try a duplicate income month or invalid amount; it should be rejected.
5. Add a budget and edit a category or recurring rule; verify saved records are consistent.
6. Close and reopen after **Saved locally** appears; verify your records, settings, and IDs persist.
7. Check the `data/` and `config/` directories and rolling backup.

Do not close while a save is pending or failed. The previous close confirmation remains; a guaranteed pending-save shutdown guard is still pending. The application shows save errors and allows retry from the status indicator. If migration or save fails, keep backups and don't delete original files.

## Automated tests

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

34 backend tests pass on synthetic fixtures, including migration, duplicate IDs and months, invalid amounts/dates, null optional fields, selective file updates, interrupted migration/commit recovery, corrupt/missing file protection, and explicit backup recovery. JavaScript syntax validation also passes.

An optional Chromium smoke test (`tests/smoke_ui.py`) exercises the real HTML with the real Python bridge methods exposed through a test harness. Install Playwright and Chromium separately if running it yourself; neither is a runtime dependency:

```powershell
.\.venv\Scripts\python.exe -m pip install playwright
.\.venv\Scripts\python.exe -m playwright install chromium
.\.venv\Scripts\python.exe tests/smoke_ui.py
```

The smoke test passed: income add/edit, optional column, expense add/edit/remove, budget, masking configuration and reopen. Native Windows PyWebView startup, native backup download behavior and long-press gestures were not tested in this environment. Interruption tests simulate an exception during writes; they are not guarantees against all OS or hardware failures. Maintain separate backups for important records.

## Next phases

Phase 4: folder scanning, real sync history, document processing, simplified PDF masking, AI integrations, secure credentials, approvals and automation, final recovery/security tests, Windows installer and GitHub release. The existing sample import workflow is still a demo and does not save real AI results.

## Phase 3 scheduler

- On startup, after rule changes, every minute while the UI is open, and via Settings → Recurring expenses → Check due payments. No background service runs while the app is closed.
- New enabled rules catch up from their chosen start date, including historical months; dates before start, after end, or in the future are excluded. Day 29–31 clamps to the month's last day when needed.
- Editing or re-enabling an existing rule takes effect on the local calendar date of the change. Past due dates are not backfilled under the edited rule; existing expenses are unchanged. Disabled rules do not generate entries.
- Generated rows are marked Recurring and represent expected payments, not verified transactions. Editing/deleting them is allowed. The persistent backend-owned ledger in config/settings.json remembers generated rule/month references even if the expense is deleted. The journal commits both the ledger and expenses together. A stale UI snapshot cannot erase newly generated rows.
- Clearing financial records does not delete recurring rules or reset the ledger. Disable rules to stop future payments. Financial-only exports do not include the recurring rules or ledger; full internal recovery backups do. Restoring an older full recovery snapshot restores the ledger to that snapshot as well.
- No new data files or database are required; Phase 2 files are compatible, and the ledger is created as needed. Back up the data folder before upgrading.
- New scheduler tests include leap years, catch-up, start/end limits, disabled rules, resume, edits, deletion, stale snapshots and interrupted generation. The Chromium smoke test additionally creates a recurring rule, verifies generation and reopen, deletes it, and verifies it is not recreated. Native Windows desktop behavior remains unverified.

## Phase 4 — local income PDF discovery

Close Phase 3 before launching this version. Existing modular JSON files are reused; no migration or extra dependency is required. Back up the FinTrack data directory before upgrading.

In Settings → Payslip sync & history, enter an absolute folder path and Save folder, or use Browse. Click Sync payslips from Earnings or Settings. The scanner reads PDF candidates directly in the selected folder (not subfolders), hashes their content with SHA-256, and persists discovery metadata in `data/sync_history.json`. Select income PDF uses the native desktop file picker to register individual PDFs by path, without copying or uploading their contents. The original files are unchanged. Header checking is preliminary, not full PDF validation; encrypted, damaged or scanned PDFs may be rejected in Phase 5. Only regular non-symlink PDF candidates are accepted. A document that changes while being read is rejected for retry.

New PDFs are pending masking. Identical content is deduplicated even if renamed; already-imported hashes are skipped. A changed file at an existing path receives a new pending entry with the previous hash recorded. Pending history survives reopening and financial edits. Errors are reported with retry; invalid files can be corrected and rescanned. History is searchable and paginated. Demo history is isolated from real history and can be dismissed via Show local history. No real import can be marked successful in this phase; that requires actual extraction and approval in later phases. Pending file paths can become stale when originals are removed; Phase 5 must recheck hashes before processing. No PDF data or filename is sent to AI.

Tests: `python -m pytest -q` (45 tests); optional Chromium bridge smoke test `python tests/smoke_ui.py` (set CHROMIUM_PATH if needed). Native Windows file/folder dialogs and WebView2 launch still need Windows verification. JSON data and local path metadata are not encrypted.

## Phase 5 — Local masking and review
Install the updated requirements (PyMuPDF is now required). Settings > Masking configuration: add literal sensitive values; a company name may be omitted if the user wants it visible. Sync the saved folder or select PDFs, then click **Prepare preview** on a pending history row. The real masked page images are generated in memory and checked locally. Review all pages; if needed, update masking values, return to history and prepare again. Approve the preview locally or close it. No AI calls or income imports are enabled in this phase. Approval and original-value mapping are held in memory only and expire on restart, discard or configuration change. Approval also rechecks the source hash. The preview always requires explicit approval at this milestone, independent of the future automation preferences. History remains pending until later phases implement import commits.

Limitations: text-based PDFs only; encrypted, repaired, rotated, annotated/form PDFs, files over 25 MiB or 15 pages are rejected. Masking is not a guarantee of anonymity: configured text can miss variants, number words and vector artwork may remain, and short values can create very small placeholder text. Always inspect all pages. No original documents, personal masking configurations or API keys are included in the distribution. Native Windows WebView2 testing remains pending. Run `python -m pytest -q` for the backend tests (56 passed in development); optional Chromium smoke test also passed with the real Python bridge. PyMuPDF uses AGPL/commercial dual licensing; assess distribution obligations before public release.

## Phase 5.1 — Error handling and recovery

This upgrade preserves the Phase 5 storage schema and UI. Close the previous version, back up the local data directory, and launch `start.bat` (no new runtime dependencies).

- Startup storage failure: recovery screen with retry and explicit backup/rollback instructions. Failure before WebView initialization: Windows error dialog or terminal error. No automatic data reset.
- Save failure: persistent error banner, retry of latest in-memory state, and the existing save-status indicator. The UI uses a browser beforeunload guard for pending or failed saves and retains native close confirmation; native Windows close behavior is not verified. Wait for Saved locally.
- Per-file sync errors: file name and reason in the UI; no file names or paths in the diagnostic log.
- Masking/approval: actionable error messages, red inline approval failure and regenerate retry. No AI calls are enabled.
- Backup and recurring failures: persistent error panels and relevant retry actions. Unexpected JS exceptions and promise rejections: generic messages, not raw exception text.
- Slow bridge operations: warning after 30 seconds; no unsafe forced cancellation or concurrent retry of an unfinished write. Missing desktop bridge: startup warning after 15 seconds. A hung native process can still require manual recovery.
- Diagnostics: `logs/errors.log` under the FinTrack data folder, rotating at 256 KiB with three retained backups. Only timestamps and allowlisted event codes are written. No filenames, document content, values, keys, mappings, arbitrary messages or stack traces. Logs are best effort; an unavailable log folder will not block error reporting. Internal application recovery backups still contain sensitive application data and are plaintext.

Tests: `python -m pytest -q` — 65 passed; optional Chromium tests `python tests/smoke_ui.py` and `python tests/smoke_errors.py` passed. The latter injects a startup failure, a failed save and an unexpected frontend error, checks retry and confirms secret text is not logged. This is not a guarantee of handling all operating-system faults, crashes or hangs. Native Windows WebView2, file dialogs and shutdown behavior remain to be tested. AI-related error handling is reserved for Phase 6.

## Phase 6 — Gemini extraction (development milestone)

Install updated requirements (`python -m pip install -r requirements.txt` in the existing virtual environment). Back up the FinTrack data folder before upgrades. In Settings → AI provider, enter a Gemini API key and a model ID available to your key (the UI suggests `gemini-2.5-flash`; availability depends on Google). Save preferences. Optionally remember the key in Windows Credential Manager; otherwise the entered key is held in memory for this application session. Previously remembered credentials are removed only with Remove key. No plaintext credential fallback. Test connection checks model metadata and supported generation methods; it does not prove image extraction works. OpenAI and Anthropic are not implemented.

Sync a text-based PDF, prepare its actual masked preview, inspect every page, approve, then select Extract with Gemini. Only the rendered, sanitized PNG pages and fixed extraction instructions are transmitted via HTTPS to Google's fixed API endpoint. No original PDF bytes, local filename, mapping or masking config are sent. Unconfigured information may still be visible, so approval is mandatory regardless of preferences in this phase. Check the AI provider's terms and costs before sending any document. Google can process and retain submitted content according to applicable service terms.

The backend rechecks original hash, masking configuration and preview token immediately before transmission. Unknown/duplicate placeholders, missing or multiple net pay fields, malformed responses and unsupported monetary formats are rejected. Returned field labels and mappings can still be wrong; compare all results against the original. Actual results are displayed locally in the preview section; nothing is saved to income or marked imported. Editing, source/month confirmation, persistence and automation follow in later phases. The original mapping is held only in memory. Close or regenerate the preview to discard it. Retry is explicit and may incur another API charge. Requests are limited to 18 MB of base64 image data and have HTTPX connect/read timeouts. Provider response bodies and credential values are not included in diagnostic logs.

Tests in this build: 81 pytest tests passed, plus Chromium frontend smoke tests (including mocked Gemini extraction with actual local masking and restoration) and error smoke tests. No live API request was made, and Windows Credential Manager/native PyWebView testing remains pending. PyMuPDF licensing and provider model compatibility require review before public distribution.

## Phase 6.1 — Multi-provider AI

This milestone supersedes the Gemini-only restrictions in Phase 6. No new dependencies or manual data migration are needed. Close the old app, back up the data folder, and start this version as usual.

- Settings → AI provider: choose Gemini, OpenAI, Anthropic Claude, or a custom OpenAI-compatible HTTPS API. Enter an available vision model ID, enter the corresponding key, then Save preferences and Test connection. The selected provider/model and optional endpoint persist in JSON; credentials do not. Gemini retains its previous credential scope. Each provider has a separate session/Windows credential entry; custom endpoints are scoped to their exact normalized base URL. Remove key applies to the saved provider/endpoint. Changing an endpoint clears any key entered in the form. Remembered credentials remain in Windows Credential Manager until explicitly removed.
- Custom API base URL example: `https://provider.example/v1`. Must support GET /models/{model}, POST /chat/completions, image_url (base64 PNG data URLs), and JSON object response format. No HTTP, credential-bearing URLs, query parameters, fragments, redirects, or automatic retries. Not every OpenAI-compatible service implements these features. Use only a trusted endpoint; it receives the API key and sanitized images. Local HTTP/Ollama is not supported by this adapter.
- OpenAI uses Chat Completions with JSON object mode and store=false; Claude uses Messages with base64 image blocks and JSON instructions. All outputs pass the same local strict extraction/placeholder validation. Models must accept images and the relevant request options. Connection tests verify model metadata only, not vision or extraction accuracy. No live provider tests were run.
- Privacy approval remains mandatory. The preview shows the saved destination. Changing provider/endpoint after approval blocks extraction until another approval. Only sanitized PNG images and fixed instructions are transmitted; the original amounts, PDF bytes, filename, and mapping stay local. A masked preview can still contain unconfigured information. Provider data handling and costs vary. No automatic income saving yet.
- Tests: `python -m pytest -q` (108 passed), `CHROMIUM_PATH=/usr/bin/chromium python tests/smoke_ui.py`, and `CHROMIUM_PATH=/usr/bin/chromium python tests/smoke_errors.py` passed in the development environment. On Windows, set CHROMIUM_PATH only if necessary for optional Playwright tests. New tests use mocked HTTP transports and bridge calls; no live keys or real financial documents are included. Native Windows credential vault and desktop behavior remain unverified.

Next: Phase 7 — review, destination confirmation, column mapping, and committed income/import history.

## Phase 7 — Confirmed income import

Close the previous app and back up the local FinTrack data folder before upgrading. No new runtime dependencies or migration are required. Sync a PDF, prepare and inspect the masked preview, approve and extract using your configured AI provider. The actual extracted-income panel lets you edit names, types and amounts, add or remove fields, choose an existing company (suggestions) or enter a new company, and select the pay month. Unknown periods are deliberately left blank. The required checkbox confirms company, month and reviewed amounts; editing resets confirmation. Exactly one net field is mandatory. Net maps to the source's net column; other fields reuse matching labels/keys or create new stable columns. Missing amounts in other months remain blank. No arithmetic reconciliation of gross, deduction and net is guaranteed; compare the original document.

An existing source/month record is never silently overwritten. Choose a different destination or explicitly select replacement, then save again. The replacement replaces the entire monthly row (omitted amounts become blank), retains the record ID, and checks the current row revision. The backend checks the document fingerprint and extracted-preview token. Income and import history are committed together via the existing recoverable journal. History is marked imported only by the committed transaction. A retry after an interrupted commit replays the transaction without creating another record. If the save outcome is uncertain, other UI edits are blocked until retry or restart. Closing/discarding the review before saving leaves the PDF pending. Deleting a saved income record does not automatically clear the imported-document fingerprint. Reimport/reset-history controls are not included at this milestone.

Both privacy and income review remain mandatory in Phase 7 regardless of stored automation preferences. Automatic queue processing and optional review bypass are Phase 8 work. The review uses native month input and field-type selection; additional UI polish may be needed on Windows. No live AI calls were tested. Native Windows PyWebView and credential storage remain unverified. Tests: `python -m pytest -q` (121 passed), Chromium `tests/smoke_ui.py` and `tests/smoke_errors.py` passed using the actual bridge and mocked extraction. Do not downgrade to older builds after importing without first restoring a compatible backup.

## Phase 8 — sequential import queue and optional reviews

1. Save the payslip folder, configure an AI provider/key/model and sync or select PDFs. Scanning remains local-only.
2. In Settings, leave privacy and income reviews enabled (recommended), or explicitly disable either after reading its warning. The saved privacy preference alone never starts an AI request.
3. Click **Process pending PDFs**, read the destination and consent dialog, then Start queue. All registered, unimported PDFs are included, not just the visible page or filtered list. Each file is processed individually. With privacy review disabled, local masking and validation are still mandatory; the selected destination must match the one confirmed at queue start. With manual privacy review enabled, approve the preview and click Extract with AI for each file. Individual Prepare preview actions outside the queue remain manual.
4. With detailed income review disabled, the compact destination screen is shown only if a unique positive gross and net pay reconcile with earnings and deductions to within 0.01. Other/ambiguous components or inconsistent/incomplete totals force full review. This is a conservative arithmetic check, not proof of AI accuracy. Users can reveal/edit all fields. Conflicts reveal detailed fields and require explicit replacement confirmation.
5. Confirm company and month, then save. No unattended income writes. The next PDF is prepared after the successful transaction. Skip current PDF or Stop queue between operations. On an error use Retry, regenerate the preview if necessary, or skip. No automatic paid API retries. A running network call is not forcibly cancelled.
6. Pending and imported states persist in sync history. The in-memory queue position, extraction, approval and per-run skip count do not persist; reopen and use Process pending PDFs to rebuild the queue from pending files. Original PDFs are not modified. Imported hashes are excluded. No background scanning or transmission occurs on launch.

Tests: `python -m pytest -q` (133 tests), plus `CHROMIUM_PATH=/usr/bin/chromium python tests/smoke_ui.py` and `CHROMIUM_PATH=/usr/bin/chromium python tests/smoke_errors.py` in the development environment. Queue UI test covers two pending documents, automatic masking approval/extraction with mock AI, forced detailed review, skip, confirmed save, queue completion, and stopping a subsequent run. Native Windows UI/credential storage and real provider requests remain unverified. No new runtime dependencies or schema migration. Do not disable privacy review unless you accept the risk of unconfigured sensitive information remaining in sanitized images.

## Phase 9 — regression and pre-release hardening

This build adds bounded provider response streaming, stricter JSON parsing, safer Gemini response shape handling and PDF scan/render/preview resource limits. See `RELEASE_CHECKS.md` for the observed test results, reproducible commands and outstanding release gates. No new runtime dependencies or storage schema migration. 161 automated tests passed and both Chromium smoke tests passed in the Linux development environment. No live provider calls or native Windows tests were performed. Do not treat this as a completed independent security audit or a publicly distributable installer; review the remaining licensing, dependency and native Windows gates first.

## Phase 10 — Windows candidate packaging

See [WINDOWS_RELEASE.md](WINDOWS_RELEASE.md) for the latest build instructions and release gates. Earlier phase headings are historical. The source includes a PyInstaller build script, Inno Setup installer definition, icon and manually dispatched GitHub Actions workflow. No Windows binary has been compiled in the Linux development environment.

## RC.2 update and live-testing fixes
See `RC2_RELEASE_NOTES.md` for the updated build instructions, UI fixes, updater configuration, GitHub workflow and remaining release gates. The source ZIP is not a compiled installer. The existing RC.1 installer does not contain an update checker; install the new RC.2 candidate manually once.

## RC.3 — Comprehensive extraction & bulk field selection

In Settings > Import preferences, turn on Comprehensive financial extraction to request additional supported monetary fields from all four AI adapters. The default remains essential-only. Comprehensive mode requires detailed review regardless of the optional income review preference. In review, all returned validated amounts are visible in a scrollable selection list; essential fields are preselected, supplementary ones are unchecked. Use Select all, Select filtered, Clear filtered, Essentials only, Net pay only, search or the field-type filter. The selected fields alone are saved; a unique net pay is required and Summary continues to use net pay alone. Additional financial fields are ordinary dynamic columns with horizontal scrolling. Unselected fields are not archived and no personal identifier or nonmonetary extraction is intended. Explicit YTD/projection/employer-contribution labels are conservatively treated as supplementary in comprehensive mode, but users should still verify categories and amounts. See RC3_RELEASE_NOTES.md.

## RC.4 — clear data and confirmation layout

See `RC4_RELEASE_NOTES.md`. Clear Data now resets financial records and payslip history together, including active review sessions, without deleting original PDFs or settings. Existing backups remain; this is not secure erasure.

## RC.5 — Selective data reset and close behavior

See `RC5_RELEASE_NOTES.md`. The Clear Data dialog now defaults to no selection and requires explicit confirmation of selected domains. The native routine exit confirmation is disabled.
