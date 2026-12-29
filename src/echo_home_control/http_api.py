"""Localhost HTTP API (stdlib only).

Default bind 127.0.0.1. Bearer token generated into state/http.token
(mode 600), constant-time compared. Non-loopback bind refused unless
explicit allow_lan=True (Docker container internal / Tailscale) —
compose publishes loopback only on the host. Same allowlist as CLI:
no dangerous capability has an endpoint.
"""
from __future__ import annotations
import asyncio, hashlib, hmac, json, os, secrets, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse, unquote

from . import vault
from .core import Blocked, RateLimited

MAX_BODY = 65536
LOOPBACK = ("127.0.0.1", "localhost", "::1")


def ensure_http_token(state: Path | None = None) -> str:
    state = state or vault.state_dir()
    state.mkdir(parents=True, exist_ok=True)
    p = state / "http.token"
    if p.exists():
        return p.read_text().strip()
    token = secrets.token_urlsafe(32)
    fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(token)
    os.chmod(p, 0o600)
    return token


def rotate_http_token(state: Path | None = None) -> Path:
    state = state or vault.state_dir()
    p = state / "http.token"
    p.unlink(missing_ok=True)
    ensure_http_token(state)
    return p


def _audit(state, action, ok):
    state.mkdir(parents=True, exist_ok=True)
    log = state / "audit.log"
    entry = {"ts": int(time.time()), "action": f"http:{action}", "ok": bool(ok)}
    with log.open("a") as f:
        f.write(json.dumps(entry) + "\n")
    os.chmod(log, 0o600)


class _Handler(BaseHTTPRequestHandler):
    server_version = "EchoHomeControl/0.1.0"
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):  # never log paths/tokens
        pass

    def _send(self, code, obj):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _authed(self):
        auth = self.headers.get("Authorization", "")
        token = auth[7:] if auth.startswith("Bearer ") else ""
        return bool(token) and hmac.compare_digest(token, self.server.http_token)

    def _body(self):
        length = int(self.headers.get("Content-Length") or 0)
        if length > MAX_BODY:
            raise ValueError("body too large")
        raw = self.rfile.read(length) if length else b"{}"
        return json.loads(raw or b"{}")

    def _dispatch(self, method):
        path = urlparse(self.path).path.rstrip("/") or "/"
        if path == "/health" and method == "GET":
            return self._send(200, {"ok": True, "service": "echo-home-control"})
        if not self._authed():
            _audit(self.server.state, "auth_rejected", False)
            return self._send(401, {"error": "bearer token required"})
        try:
            body = self._body() if method in ("POST", "PUT", "DELETE") else {}
            result = asyncio.run(self.server.route(method, path, body))
            _audit(self.server.state, f"{method} {path}", True)
            return self._send(200, {"ok": True, "result": result})
        except KeyError:
            return self._send(404, {"error": "no such endpoint"})
        except Blocked as e:
            return self._send(403, {"error": str(e)})
        except RateLimited as e:
            return self._send(429, {"error": str(e)})
        except (ValueError, json.JSONDecodeError) as e:
            return self._send(400, {"error": str(e)[:200]})
        except Exception as e:
            return self._send(502, {"error": f"{type(e).__name__}: {str(e)[:200]}"})

    def do_GET(self): self._dispatch("GET")
    def do_POST(self): self._dispatch("POST")
    def do_PUT(self): self._dispatch("PUT")
    def do_DELETE(self): self._dispatch("DELETE")


def make_server(host="127.0.0.1", port=8765, service_factory=None,
                state=None, allow_lan=False):
    if host not in LOOPBACK and not allow_lan:
        raise ValueError("non-loopback bind refused; pass allow_lan=True "
                         "only inside Docker/Tailscale with bearer token")
    state = state or vault.state_dir()
    server = ThreadingHTTPServer((host, port), _Handler)
    server.http_token = ensure_http_token(state)
    server.state = state

    async def route(method, path, body):
        from .service import LiveService, status
        if method == "GET" and path == "/status":
            return status()
        factory = service_factory or LiveService
        async with factory() as svc:
            if method == "GET" and path == "/devices":
                return await svc.devices()
            if method == "GET" and path == "/routines":
                return await svc.routines()
            if method == "POST" and path == "/speak":
                return await svc.speak(body.get("text", ""), body.get("device"))
            if method == "POST" and path == "/announce":
                return await svc.announce(body.get("text", ""), body.get("device"))
            if method == "POST" and path == "/volume":
                return await svc.set_volume(body.get("volume"), body.get("device"))
            if method == "POST" and path == "/stop":
                return await svc.stop(body.get("device"))
            if method == "POST" and path == "/routines/run":
                return await svc.run_routine(body.get("name", ""), body.get("device"))
            if method == "POST" and path == "/routines/backup":
                return await svc.backup_routines()
            if method == "POST" and path == "/routines":
                return await svc.create_routine(body.get("write_body") or body,
                                                bool(body.get("approve_dangerous")))
            if method == "PUT" and path.startswith("/routines/"):
                rid = unquote(path.split("/", 2)[2])
                return await svc.edit_routine(rid, body.get("write_body") or body,
                                              confirm=bool(body.get("confirm")),
                                              approve_dangerous=bool(body.get("approve_dangerous")))
            if method == "DELETE" and path.startswith("/routines/"):
                rid = unquote(path.split("/", 2)[2])
                return await svc.delete_routine(rid, confirm=bool(body.get("confirm")))
        raise KeyError(path)

    server.route = route
    return server


def serve(host="127.0.0.1", port=8765, allow_lan=False):
    server = make_server(host, port, allow_lan=allow_lan)
    print(json.dumps({"listening": f"http://{host}:{port}",
                      "token_file": str(vault.state_dir() / "http.token")}))
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0
