#!/bin/sh
# Plain install: macOS. No sudo.
set -eu
cd "$(dirname "$0")/.."
python3 -c "import sys; sys.exit(0 if sys.version_info >= (3,11) else 'Python 3.11+ required')"
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/pip install --no-deps .
mkdir -p work && chmod 700 work
echo "Installed. Next: .venv/bin/echoctl status"
echo "Optional launchd: edit deploy/in.mewlabs.echo-home-control.plist"
echo "  cp deploy/in.mewlabs.echo-home-control.plist ~/Library/LaunchAgents/"
echo "  launchctl load ~/Library/LaunchAgents/in.mewlabs.echo-home-control.plist"
