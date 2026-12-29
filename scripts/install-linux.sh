#!/bin/sh
# Plain install: Linux / Raspberry Pi / VPS. No sudo, no services.
set -eu
cd "$(dirname "$0")/.."
python3 -c "import sys; sys.exit(0 if sys.version_info >= (3,11) else 'Python 3.11+ required')"
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/pip install --no-deps .
mkdir -p work && chmod 700 work
echo "Installed. Next:"
echo "  .venv/bin/echoctl status"
echo "  .venv/bin/echoctl login-url   # login in your browser"
echo "  .venv/bin/echoctl serve       # http://127.0.0.1:8765"
