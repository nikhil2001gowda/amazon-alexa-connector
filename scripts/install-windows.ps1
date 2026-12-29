# Plain install: Windows PowerShell, no admin needed.
$ErrorActionPreference = "Stop"
Set-Location (Join-Path $PSScriptRoot "..")
py -3 -c "import sys; sys.exit(0 if sys.version_info >= (3,11) else 'Python 3.11+ required')"
py -3 -m venv .venv
.venv\Scripts\pip install -r requirements.txt
.venv\Scripts\pip install --no-deps .
New-Item -ItemType Directory -Force work | Out-Null
Write-Host "Note: Windows file permissions differ; keep the work folder private to your user account."
Write-Host "Installed. Next: .venv\Scripts\echoctl status"
Write-Host "Serve: .venv\Scripts\echoctl serve"
