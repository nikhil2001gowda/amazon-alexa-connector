<p align="center">
  <img src="assets/echo-home-control-logo.png" alt="Echo Home Control logo" width="120">
</p>

<h1 align="center">Echo Home Control</h1>

<p align="center">
  <strong>Speak, announce, set volume, and edit routines on your Echo —<br>
  from any server, PC, or small device you own.</strong>
</p>

<p align="center">
  By <a href="https://mewlabs.in/echo-home-control">Mewlabs</a> · Open source · No password seen · Key stays on your device
</p>

<p align="center">
  <img src="https://img.shields.io/badge/Python-3.11%2B-3776AB?style=flat-square&logo=python&logoColor=white" alt="Python 3.11+">
  <img src="https://img.shields.io/badge/Interfaces-CLI%20%C2%B7%20HTTP%20API%20%C2%B7%20MCP-5B8DEF?style=flat-square" alt="CLI, HTTP API, MCP">
  <img src="https://img.shields.io/badge/Licence-Apache--2.0-2EA44F?style=flat-square" alt="Apache-2.0 licence">
  <img src="https://img.shields.io/badge/Status-v0.1.0-E8A33D?style=flat-square" alt="Version 0.1.0">
</p>

Live-tested on Linux. Packaging is included for macOS, Windows,
Raspberry Pi, VPS, and Docker, not yet live-verified there. You get a
CLI, a localhost HTTP API, and an MCP server over one allowlist core:
only speak, announce, volume, stop, and routine actions exist.

> [!WARNING]
> Not affiliated with Amazon. Amazon offers no public API for Echo
> speech or routine editing, so this uses an unofficial API. Amazon
> may cut access at any time, and use may affect your account.
> Use at your own risk. Amazon, Alexa, and Echo are trademarks of
> Amazon.com, Inc.

## Features

- List Echo devices (name, type, online status)
- Speak text, or announce with a chime
- Set volume and stop playback
- **Routine editing:** list, back up, create, edit, delete, and run
  routines, with confirmation, automatic backup, and audit logging
- Routine builder for voice-phrase triggers (live-verified with a
  speak action) and schedule triggers with speak, volume, music,
  weather, and wait actions (shapes not yet live-verified)
- Three interfaces over one allowlist core: CLI, localhost HTTP API,
  and MCP server (12 tools)
- Python 3.11+; service files for systemd, launchd, and Windows
  Scheduled Task, plus a Dockerfile

## Security by design

- Login happens only on Amazon's own page in your browser. Your
  password and one-time codes are never seen or stored by this code.
- The resulting refresh token is stored AES-256-GCM encrypted,
  in a file with `600` permissions, outside git. By default the
  vault key is a separate `600` file in the same state folder
  (or set `ECHO_HOME_CONTROL_VAULT_KEY`); protect the whole folder.
- Allowlist wrapper: only the actions above are exposed.
  Purchases, calls, Drop In, Guard, locks, voice history, and
  lists have no wrapper method and are blocked in routine
  payloads by a text-pattern guard, unless you explicitly
  approve a specific routine.
- HTTP API binds `127.0.0.1` by default, requires a bearer token,
  and refuses non-loopback binding unless you opt in.
- SSML is escaped, text and payload sizes are capped, sends are
  rate-limited (60/day, 5/min by default), and send/routine
  actions are audit-logged (hashes only, no message text).
- No telemetry and no update checks. Network calls go to Amazon
  endpoints; installing dependencies contacts PyPI as usual.

Read [docs/SECURITY.md](docs/SECURITY.md) before use. The refresh
token has broad scope on Amazon's side; treat its storage like a
password. You can revoke access anytime in Amazon under
Manage Your Content and Devices → Devices → deregister the Alexa
app registration created at login.

## Install

Requires Python 3.11 or newer.

| Platform | Install | Run |
|---|---|---|
| Linux / VPS / Raspberry Pi | `scripts/install-linux.sh` | `.venv/bin/echoctl serve` |
| macOS | `scripts/install-macos.sh` | `.venv/bin/echoctl serve` |
| Windows | `scripts/install-windows.ps1` | `.venv\Scripts\echoctl serve` |
| Docker | `docker compose up -d` | `http://127.0.0.1:8765/health` |

Service files are in `deploy/` — edit the placeholder user/paths
in them first. For Docker, log in inside the container so the
token lands in its state volume:
`docker compose exec echo-home-control echoctl login-url`, then
exchange the maplanding URL the same way with `login-exchange`.

## Login (once)

Use the installed path (`.venv/bin/echoctl`, or
`.venv\Scripts\echoctl` on Windows); `echoctl` below is shorthand.
Tested with an amazon.in account; `--domain amazon.com` exists
but is untested, and other marketplaces are not supported yet.
Defaults are en-IN locale and Asia/Kolkata schedule timezone.

```text
echoctl login-url
```

Open the printed URL in your own browser and sign in on Amazon's
page. You will land on a blank `amazon.com/ap/maplanding` page —
that is expected. Copy the full address-bar URL into a local file
and exchange it:

```text
echoctl login-exchange < maplanding.txt
```

The one-time code in that URL is exchanged for a refresh token,
stored encrypted, and the first Echo device found is allowlisted
as the default target. No message is spoken automatically.
Delete `maplanding.txt` afterwards. Never share that URL, your
password, or one-time codes with anyone.

## Usage

```text
echoctl status
echoctl devices
echoctl speak "Hello from Echo Home Control"
echoctl announce "Dinner is ready"
echoctl volume 40
echoctl stop
echoctl routines list
echoctl routines backup
echoctl routines run "Good Morning"
echoctl serve        # localhost HTTP API on 127.0.0.1:8765
echoctl mcp          # MCP server over stdio
```

Routine create/edit/delete are available under `echoctl routines`
— run `echoctl routines create --help` for builder options.
Edit and delete require confirmation and take an automatic backup
first. Cloning an existing routine as a template is the safest way
to build new ones.

State (encrypted token vault and its key file, HTTP token, audit
log, encrypted routine backups) lives in
`$ECHO_HOME_CONTROL_STATE` if set, else `work/` in a source
checkout, else a per-user state directory. Never commit or share
that directory.

## Docs

- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) — design and
  cross-platform matrix
- [docs/SECURITY.md](docs/SECURITY.md) — security in simple words
- [docs/RESEARCH.md](docs/RESEARCH.md) — options compared
- [docs/ROADMAP.md](docs/ROADMAP.md) — roadmap and risks

## Roadmap

- Live verification of schedule/music routine shapes
- OS keychain token stores (macOS Keychain, Windows DPAPI,
  Linux Secret Service)
- Health check and stale-token alerts
- Optional fallback adapter if Amazon cuts unofficial access

## More from Mewlabs

Echo Home Control is a [Mewlabs](https://mewlabs.in/) project.
Project page: https://mewlabs.in/echo-home-control

- [TestMyRig](https://testmyrig.mewlabs.in/) — browser hardware
  and controller diagnostics
- [NextCue](https://nextcue.mewlabs.in/) — movies & OTT guide
  (Android closed beta)
- [DRISHYA](https://drishya.mewlabs.in/) — media discovery
- [OpenHalo](https://github.com/nikhil2001gowda/OpenHalo) —
  open-source macOS Dynamic Island utility
- [qaxel.in](https://qaxel.in/) — Mewlabs sister site
- All projects: https://mewlabs.in/projects
- Contact: mewlabs.in@gmail.com

## Licence

Original Echo Home Control code: Apache License 2.0 — see
[LICENSE](LICENSE).

`vendor/alexapy/` is a stripped fork of
[alexapy](https://pypi.org/project/AlexaPy/) 1.41.0, Apache
License 2.0. Attribution and modifications are documented in
`vendor/LICENSE-alexapy` and `vendor/STRIPPED.md`.
