[CmdletBinding()]
param([string]$InnoCompiler = '', [switch]$PortableOnly)
$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
if ($env:OS -ne 'Windows_NT') { throw 'Build on Windows 11 x64.' }
if (-not $PortableOnly) {
    if (-not $InnoCompiler) {
        $InnoCompiler = @(${env:ProgramFiles(x86)}, $env:ProgramFiles, (Join-Path $env:LOCALAPPDATA 'Programs')) | Where-Object { $_ } | ForEach-Object { Join-Path $_ 'Inno Setup 6\ISCC.exe' } | Where-Object { Test-Path $_ } | Select-Object -First 1
    }
    if (-not $InnoCompiler -or -not (Test-Path $InnoCompiler)) { throw 'Inno Setup 6.3+ compiler not found. Supply -InnoCompiler or install Inno Setup.' }
}

function Invoke-Checked([string]$Program, [string[]]$Arguments) {
    & $Program @Arguments
    if ($LASTEXITCODE -ne 0) { throw "Build command failed: $Program ($LASTEXITCODE)" }
}
if (-not (Test-Path '.build-venv\Scripts\python.exe')) {
    Invoke-Checked 'py' @('-3.12','-m','venv','.build-venv')
}
$python = Join-Path $PSScriptRoot '.build-venv\Scripts\python.exe'
Invoke-Checked $python @('-c','import sys,platform; assert sys.platform == ''win32'' and platform.machine().lower() == ''amd64'' and sys.version_info[:2] == (3,12)')
Invoke-Checked $python @('-m','pip','install','--upgrade','pip')
Invoke-Checked $python @('-m','pip','install','-r','requirements-build.txt')
Invoke-Checked $python @('-m','pytest','-q')
# Only build candidate artifacts after the installed dependency audit succeeds.
Invoke-Checked $python @('-m','pip_audit','--local','--strict')
$version = & $python -c 'from version import VERSION; print(VERSION)'
if ($LASTEXITCODE -ne 0 -or $version -notmatch '^\d+\.\d+\.\d+(-rc\.\d+)?$') { throw 'Update packaging version metadata before building.' }
Invoke-Checked $python @('-m','PyInstaller','--noconfirm','--clean','--onedir','--windowed','--name','FinTrack','--icon','assets\fintrack.ico','--version-file','packaging\version_resource.py','--add-data','frontend;frontend','--add-data','assets;assets','--collect-all','webview','--collect-all','pymupdf','--collect-all','keyring','--hidden-import','keyring.backends.Windows','--copy-metadata','keyring','--copy-metadata','PyMuPDF','main.py')
if (-not (Test-Path 'dist\FinTrack\FinTrack.exe')) { throw 'Executable missing.' }
Copy-Item packaging\INSTALL_NOTICE.txt,RELEASE_CHECKS.md,WINDOWS_RELEASE.md,RC2_RELEASE_NOTES.md,RC3_RELEASE_NOTES.md,RC4_RELEASE_NOTES.md,RC5_RELEASE_NOTES.md -Destination dist\FinTrack
New-Item -ItemType Directory -Force release | Out-Null
$portable = "release\FinTrack-Portable-$version-x64.zip"
Compress-Archive -Path 'dist\FinTrack' -DestinationPath $portable -Force
$artifacts = @($portable)
if (-not $PortableOnly) {
    Invoke-Checked $InnoCompiler @('packaging\fintrack.iss')
    $setup = "release\FinTrack-Setup-$version-x64.exe"
    if (-not (Test-Path $setup)) { throw 'Installer missing.' }
    $artifacts += $setup
}
$artifacts | ForEach-Object { $h=Get-FileHash $_ -Algorithm SHA256; "$($h.Hash.ToLowerInvariant())  $(Split-Path $_ -Leaf)" } | Set-Content -Encoding ascii 'release\SHA256SUMS.txt'
& $python -m pip freeze | Set-Content -Encoding ascii 'release\build-environment.txt'
Write-Host 'Candidate artifacts in release/. Do not publish before release gates are closed.'
