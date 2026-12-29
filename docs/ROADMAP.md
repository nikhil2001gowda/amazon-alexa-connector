# Roadmap — Echo Home Control

## Done
- Browser login with encrypted token vault (password never stored)
- Speak, announce, volume, stop, device listing
- Routine list, backup, create, edit, delete, run
- CLI, localhost HTTP API, MCP server
- Docker, systemd, launchd, Windows packaging
- Routine builder: voice-phrase/schedule triggers,
  speak/volume/music/weather/wait actions

## Next
- Live verification of schedule/music routine shapes
- OS keychain token stores (macOS Keychain, Windows DPAPI,
  Linux Secret Service)
- Health check and stale-token alerts
- Optional fallback adapter if Amazon cuts unofficial access
- Multi-device and multi-account isolation

## Risks
Amazon may change or cut unofficial API access at any time.
Routine payload shapes may change; template-cloning existing
routines limits breakage. Token storage must be protected like
a password — see SECURITY.md.
