# fin.track 1.0.0-rc.4 — review alignment and financial reset

- The extraction confirmation checkbox now has explicit horizontal alignment, fixed checkbox dimensions and a wrapping text label using the shared theme.
- Clear Data uses a single journaled backend transaction to clear income sources/records, expenses, budgets, payslip import history and document metadata. This also resets duplicate-detection history, so the same PDF can be rediscovered and imported again. Pending and imported documents are both cleared.
- After a successful reset, the UI clears the active preview, extracted results, import queue, status, search and history, and refreshes financial views without a restart. Stale preview tokens are invalidated on the backend. If the result is uncertain, edits are blocked until retry/recovery.
- Original PDFs, settings, API credentials, categories and recurring rules are retained. Previously generated recurring payment references are retained to prevent resurrection; newly due payments can still be generated. Existing backups (including the local recovery snapshot) are retained: Clear Data is not secure erasure.
- RC.3 bulk selection and update features remain intact. No new dependencies or data migration required.

Validation: 192 backend tests passed, including four new clear-data tests. Chromium UI smoke test passed, including checkbox alignment in both themes, immediate clearing and re-discovery of the same files. The error-recovery UI test also passed, including a failed reset followed by retry. Native Windows testing, live AI tests and public distribution gates remain open.
