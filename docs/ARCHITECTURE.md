# Architecture — Echo Home Control

## Layers
```
User / scripts / AI assistant
  -> CLI (echoctl) | localhost HTTP API | MCP server (stdio)
  -> echo_home_control core (allowlist, guards, audit, rate caps)
  -> adapter (routine write API) + stripped vendored alexapy fork
  -> Amazon endpoints -> Echo device
```
- **Core** (`src/echo_home_control/`): device allowlist (first Echo
  found at login), speak/announce/volume/stop, routine
  list/backup/create/edit/delete/run, validation, SSML escape,
  audit log, rate caps (60 sends/day, 5/min, 20 routine edits/day).
- **Vendor** (`vendor/alexapy/`): stripped fork of alexapy 1.41.0
  (Apache-2.0, attribution in `vendor/STRIPPED.md`). Blocked
  capabilities have no wrapper method; many upstream methods were
  also removed from the vendor copy. The vendored login code still
  contains upstream password/TOTP login paths, but Echo Home
  Control's login flow never asks for or uses a password — it uses
  browser enrollment only.
- **Interfaces:** CLI, HTTP API bound to 127.0.0.1 by default with
  bearer token, MCP server over stdio (12 tools). All three call
  the same core/service layer.
- **State:** `$ECHO_HOME_CONTROL_STATE` if set; else `work/` in a
  source checkout; else a per-user state directory. Contains the
  encrypted token vault, vault key file, HTTP token, audit log,
  rate state, and encrypted routine backups. There is no config
  file; defaults include amazon.in account domain, en-IN locale,
  and Asia/Kolkata schedule timezone (all overridable where the
  CLI exposes flags).

## Platform support — honest status
Live-tested on Linux (login, speak, announce, routine
create/edit/run/delete with a speak action). Packaging is provided
for macOS (launchd), Windows (Scheduled Task), Raspberry Pi/Linux
(systemd), and Docker, but those paths are **not live-verified**
yet. Token storage is an AES-256-GCM vault file on every platform;
OS keychain storage is roadmap, not implemented. The Docker image
is built from the included Dockerfile (not published to a registry,
not multi-arch tested).

## Routine editing
List/run come from the vendored library. Create/edit/delete use
Amazon's private behaviors write API
(`POST/PUT/DELETE /api/behaviors/automations[/{id}]`), verified
live for a voice-phrase trigger with a speak action. Schedule
triggers and music/volume/weather/wait action shapes are built
from captured routine payloads and are **not live-verified**;
cloning an existing routine as a template is the safest path.
Edit/delete require explicit confirmation and first save an
encrypted backup of the existing routine. There is no
restore-from-backup command yet. Dangerous in-routine actions
(purchase, call/Drop In, Guard disarm, unlock) are blocked by a
text-pattern check unless explicitly approved per routine; this
is a guard, not a guarantee — review routine payloads you import.

## Failure modes
- Amazon cuts the unofficial API or flags the account: the
  program stops working; deregister the login (see SECURITY.md).
  No fallback adapter is implemented.
- Token/session expires: re-run the browser login flow. Passwords
  are never stored, so there is no automatic re-login.
- Offline Echo / Do Not Disturb: Amazon may accept a command that
  is not heard. "Sent" means Amazon accepted it, not that it was
  audible.
- Rate limits: local caps apply first; Amazon may also throttle
  (HTTP 429) — the vendored client backs off on some paths.
- Host offline: nothing is queued; commands simply do not run.
