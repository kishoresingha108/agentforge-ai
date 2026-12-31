$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
. (Join-Path $PSScriptRoot 'oauth_config.ps1')
try { Import-AgentForgeOAuth } catch { Write-Warning 'Saved OAuth configuration could not be loaded; using current terminal settings.' }
Write-Host 'Starting AgentForge AI v0.5.0...'
$python = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $python)) {
    & py -m venv .venv
    if ($LASTEXITCODE -ne 0) { exit 1 }
}
# Import check without printing dependency probe warnings.
& $python -c 'import importlib.util,sys; sys.exit(not all(importlib.util.find_spec(n) for n in ("fastapi","uvicorn","httpx")))'
if ($LASTEXITCODE -ne 0) {
    & $python -m pip install -r requirements.txt
    if ($LASTEXITCODE -ne 0) { exit 1 }
}
Write-Host 'Open http://127.0.0.1:8002 in your browser.'
Write-Host 'Keep this window running. Press Ctrl+C to stop.'
& $python -m uvicorn agentforge.main:app --host 127.0.0.1 --port 8002 --no-access-log
exit $LASTEXITCODE
