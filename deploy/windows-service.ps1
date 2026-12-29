# Echo Home Control on Windows (run in PowerShell as Administrator
# only for service registration; echoctl itself needs no admin).
# Uses a Scheduled Task at logon (no third-party NSSM download).
# Assumes the project is at %USERPROFILE%\echo-home-control; edit $Root if not.
$Root = "$env:USERPROFILE\echo-home-control"
$Action = New-ScheduledTaskAction -Execute "$Root\.venv\Scripts\echoctl.exe" `
  -Argument "serve --host 127.0.0.1 --port 8765" -WorkingDirectory $Root
$Trigger = New-ScheduledTaskTrigger -AtLogOn
$Settings = New-ScheduledTaskSettingsSet -RestartCount 5 -RestartInterval (New-TimeSpan -Minutes 1)
Register-ScheduledTask -TaskName "EchoHomeControl" -Action $Action `
  -Trigger $Trigger -Settings $Settings -Force
Write-Host "Registered. Start now: Start-ScheduledTask EchoHomeControl"
Write-Host "API: http://127.0.0.1:8765/health  Token: $Root\work\http.token"
