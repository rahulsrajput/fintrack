# Windows build and release — 1.0.0-rc.5

This is a private source/build candidate, not an already compiled Windows installer. The Linux development environment cannot compile or validate native Windows PyInstaller output. No GitHub repository or release was created. Version 1.0.0-rc.5 and Windows x64 are provisional release choices.

## Build locally

Install 64-bit Python 3.12 (with Python launcher), Inno Setup 6.3 or newer, and Microsoft Edge WebView2 Runtime. Use Windows 11 x64. Open PowerShell in the extracted project and run:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\build-windows.ps1
```

The process creates an isolated build environment, installs dependencies, executes the backend suite and dependency audit, then builds an onedir executable and compiles the installer. A failed command stops the build; resolve audit findings rather than bypassing the audit. Dependency versions are bounded but not fully locked; build-environment.txt records the resolved versions. Use `-InnoCompiler 'C:\path\ISCC.exe'` if necessary, or `-PortableOnly` to skip Inno Setup.

Expected output (not yet built):
- release/FinTrack-Setup-1.0.0-rc.5-x64.exe
- release/FinTrack-Portable-1.0.0-rc.5-x64.zip (extract the entire directory, including _internal)
- release/SHA256SUMS.txt
- release/build-environment.txt

End users need no separately installed Python. WebView2 must already be installed; no runtime bootstrapper is bundled. The application uses Edge Chromium explicitly on Windows, not the legacy renderer. The binary is unsigned; Windows may warn. Do not instruct users to bypass warnings for untrusted downloads.

## GitHub candidate build

After resolving licensing and repository access, place the source in a private repository, enable Actions, select Windows candidate build, then Run workflow. Download the resulting candidate artifact if the run succeeds. The workflow has read-only repository permissions and does not create a public release. Review action versions and pin reviewed commit SHAs before a production release. Hosted builds and Inno Setup installation have not been exercised here.

## Upgrade and uninstall

The installer uses a stable app ID, current-user installation under `%LOCALAPPDATA%\Programs\FinTrack`, and a running-app mutex shared with older phases. Close all instances and wait for Saved locally; manually back up `%LOCALAPPDATA%\FinTrack` before upgrading. The installer does not touch financial storage, does not automatically migrate old installer versions, and does not implement a downgrade guard. Do not install an older build over a newer one. Uninstall retains financial files and Windows vault credentials. Portable builds use the same per-user data directory, not a self-contained portable database.

Recovery is explicit: after backing up data and closing the app, run `FinTrack.exe --restore-last-good` from the installed folder. This changes active financial data to the previous committed snapshot, preserving replaced files. The app displays a recovery result dialog on Windows.

## Release gates — do not publish yet

See RELEASE_CHECKS.md. Native startup, dialogs, WebView2, credential storage, close/save, installation/upgrade/uninstall, actual AI extraction and dependency audit still require validation. Verify third-party licensing and notices, including PyMuPDF AGPL/commercial licensing and applicable Inno Setup license, before redistribution; no project license is selected here. Build unsigned candidates privately only as permitted by applicable licenses. Production code signing, immutable dependency locking, artifact verification and review of the GitHub workflow are outstanding.

Update version.py, packaging/version_resource.py, packaging/fintrack.iss, build-windows.ps1 and documentation together for future versions. In-app update checks and verified installer downloads are included; automatic execution of unsigned installers is not. See RC3_RELEASE_NOTES.md and RC2_RELEASE_NOTES.md.
