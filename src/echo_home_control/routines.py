"""Routine login, capture summary, encrypted backup, write requests.

Uses vault token only; secrets never printed/logged. All-routines
backups are AES-GCM encrypted, mode 600.
"""
from __future__ import annotations
import asyncio, copy, hashlib, json, logging, os, re, sys, time
from collections import Counter
from pathlib import Path

from . import vault
from .core import validate_routine

logging.disable(logging.CRITICAL)

def _vendor():
    from .adapter import _load_vendor
    alexapy = _load_vendor()
    return alexapy

def _audit(action, detail=""):
    state = vault.state_dir(); state.mkdir(parents=True, exist_ok=True)
    entry = {"ts": int(time.time()), "action": action,
             "detail_sha256": hashlib.sha256(detail.encode()).hexdigest()[:16] if detail else None}
    log = state / "audit.log"
    with log.open("a") as f: f.write(json.dumps(entry) + "\n")
    os.chmod(log, 0o600)

async def _login():
    alexapy = _vendor()
    state = vault.state_dir()
    stored = json.loads(vault.load_token(state / "token.vault"))
    account_domain = stored.get("account_domain") or "amazon.in"
    login = alexapy.AlexaLogin(
        url=account_domain, email="echo-home-control@localhost", password="",
        outputpath=lambda p: str(state / Path(p).name),
        oauth={"refresh_token": stored["refresh_token"],
               "mac_dms": stored.get("mac_dms") or {}},
        uuid=stored["serial"])
    login._defer_cookie_save = True
    bound = stored.get("bound_customer_id")
    login.customer_id = bound
    login._matches_customer = lambda c: bool(c.get("id")) and (
        bound is None or c.get("id") == bound)
    ok = await login.test_loggedin()
    if not ok:
        raise RuntimeError("login verify failed")
    return alexapy, login, stored

def _walk_types(obj, counter, key):
    if isinstance(obj, dict):
        v = obj.get(key)
        if isinstance(v, str): counter[v] += 1
        for x in obj.values(): _walk_types(x, counter, key)
    elif isinstance(obj, list):
        for x in obj: _walk_types(x, counter, key)

def capture_summary(routines):
    trig, node, op = Counter(), Counter(), Counter()
    for r in routines or []:
        for t in r.get("triggers") or []:
            if isinstance(t, dict) and t.get("type"): trig[t["type"]] += 1
        _walk_types(r.get("sequence"), node, "@type")
        _walk_types(r.get("sequence"), op, "type")
    return {"count": len(routines or []),
            "routines": [{"name": r.get("name"),
                          "trigger_types": [t.get("type") for t in (r.get("triggers") or []) if isinstance(t, dict)],
                          "status": r.get("status")} for r in routines or []],
            "trigger_types": dict(trig), "node_types": dict(node),
            "operation_types": dict(op),
            "top_level_keys": sorted({k for r in routines or [] for k in r.keys()})}

def backup_routines(routines) -> Path:
    d = vault.state_dir() / "routines-backup"
    d.mkdir(parents=True, exist_ok=True); os.chmod(d, 0o700)
    p = d / f"{int(time.time())}-all-routines.vault"
    vault.save_token(p, json.dumps(routines).encode())
    return p




async def _request(alexapy, login, method, uri, data=None):
    result = await alexapy.AlexaAPI._static_request(
        method, login, uri, data=data, with_status=True,
        additional_headers={"Routines-Version": "3.0.264101",
                            "Content-Type": "application/json"})
    if result is None:
        return None, None, "no response"
    status, response = result
    body = ""
    try: body = await response.text()
    except Exception: pass
    parsed = None
    if body.strip():
        try: parsed = json.loads(body)
        except ValueError: parsed = None
    # Error detail: type/message fields only, truncated, no payload echo.
    err = None
    if status >= 400:
        if isinstance(parsed, dict):
            err = str(parsed.get("message") or parsed.get("error") or
                      parsed.get("errorCode") or parsed.get("code") or "")[:200]
        if not err: err = body[:200]
    return status, parsed, err





if __name__ == "__main__":
    raise SystemExit(main())
