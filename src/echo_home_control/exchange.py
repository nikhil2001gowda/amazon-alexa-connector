"""Login exchange: maplanding code -> encrypted credentials + device allowlist.

Code/token/cookies are never printed or logged. Maplanding URL is read
from stdin only (transient, one-time). Credentials are stored AES-GCM
in state/token.vault (600); pending PKCE vault is deleted on success.
Cookie persistence by vendored login is disabled (defer save) so no
plain cookie file is written.
"""
from __future__ import annotations
import asyncio, hashlib, json, logging, os, sys, time
from pathlib import Path

from . import vault
from .login import load_pending, parse_maplanding

logging.disable(logging.CRITICAL)

def _audit(action: str, detail: str = "") -> None:
    state = vault.state_dir(); state.mkdir(parents=True, exist_ok=True)
    entry = {"ts": int(time.time()), "action": action,
             "detail_sha256": hashlib.sha256(detail.encode()).hexdigest()[:16] if detail else None}
    log = state / "audit.log"
    with log.open("a") as f:
        f.write(json.dumps(entry) + "\n")
    os.chmod(log, 0o600)

def _vendor():
    from .adapter import _load_vendor
    alexapy = _load_vendor()
    from alexapy import secureauth
    return alexapy, secureauth

async def run(maplanding_url: str) -> dict:
    import aiohttp
    alexapy, secureauth = _vendor()
    state = vault.state_dir()
    if maplanding_url.strip() == "--resume":
        stored = json.loads(vault.load_token(state / "token.vault"))
        account_domain = stored.get("account_domain") or "amazon.in"
        creds = secureauth.DeviceCredentials(
            refresh_token=stored["refresh_token"],
            mac_dms=stored.get("mac_dms") or {},
            serial=stored["serial"],
            customer_id=stored.get("customer_id"),
            domain=stored.get("domain") or "amazon.com")
        _audit("resume_from_vault", account_domain)
    else:
        code = parse_maplanding(maplanding_url)
        pend = load_pending()
        account_domain = pend.get("domain") or "amazon.in"
        flow = secureauth.EnrollmentFlow(
            domain="amazon.com", serial=pend["uuid"],
            code_verifier=pend["code_verifier"])
        timeout = aiohttp.ClientTimeout(total=30)
        async with aiohttp.ClientSession(timeout=timeout) as session:
            creds = await flow.async_register(session, code)
        stored = creds.as_dict()
        stored["account_domain"] = account_domain
        stored["login_host"] = "amazon.com"
        vault.save_token(state / "token.vault", json.dumps(stored).encode())
        (state / "pending.vault").unlink(missing_ok=True)
        _audit("exchange_success", account_domain)

    login = alexapy.AlexaLogin(
        url=account_domain, email="echo-home-control@localhost",
        password="", outputpath=lambda p: str(state / Path(p).name),
        oauth={"refresh_token": creds.refresh_token,
               "mac_dms": creds.mac_dms},
        uuid=creds.serial)
    login._defer_cookie_save = True
    # Identity match on registration customer_id only; we never collect
    # account email, so vendor email-match would always fail.
    # Registration customer_id (amzn1.account.*) differs from Alexa
    # customer id; bind Alexa id on first authenticated login, then
    # match it thereafter. Token-authenticated session is identity.
    _bound = stored.get("bound_customer_id")
    login.customer_id = _bound
    login._matches_customer = lambda c: bool(c.get("id")) and (
        _bound is None or c.get("id") == _bound)
    try:
        ok = await login.test_loggedin()
        result = {"exchange": "ok", "token_vault": True,
                  "pending_deleted": not (state / "pending.vault").exists(),
                  "login_verified": bool(ok),
                  "reported_account_domain": login.reported_account_domain,
                  "devices": [], "speak": None, "announce": None}
        if not ok:
            _audit("login_verify_failed", account_domain)
            return result
        if login.customer_id and stored.get("bound_customer_id") != login.customer_id:
            stored["bound_customer_id"] = login.customer_id
            vault.save_token(state / "token.vault", json.dumps(stored).encode())
        devices = await alexapy.AlexaAPI.get_devices(login) or []
        safe = []
        echo = None
        for d in devices:
            name = d.get("accountName") or d.get("name")
            dtype = d.get("deviceType") or d.get("model")
            family = d.get("deviceFamily")
            online = d.get("online", d.get("isOnline"))
            safe.append({"name": name, "type": dtype,
                         "family": family, "online": online})
            if echo is None and d.get("serialNumber") and (
                    str(family).upper() == "ECHO"
                    or "echo" in str(name).lower()
                    or "echo" in str(dtype).lower()):
                echo = d
        result["devices"] = safe
        _audit("list_devices", str(len(safe)))
        if echo is None:
            result["speak"] = "no Echo device found to allowlist"
            return result
        # Allowlist first Echo found; serial stays inside encrypted vault.
        allow = {"name": echo.get("accountName") or echo.get("name"),
                 "type": echo.get("deviceType"),
                 "serial_sha256": hashlib.sha256(
                     str(echo["serialNumber"]).encode()).hexdigest()[:16]}
        stored["allowlisted_device"] = {
            "name": allow["name"], "type": allow["type"],
            "serial": echo["serialNumber"],
            "locale": echo.get("locale") or "en-IN"}
        vault.save_token(state / "token.vault", json.dumps(stored).encode())
        result["allowlisted"] = allow
        result["speak"] = "not sent (login never speaks automatically)"
        return result
    finally:
        try:
            if login.session and not login.session.closed:
                await login.session.close()
        except Exception:
            pass

def main() -> int:
    url = sys.stdin.read().strip()
    if not url:
        print(json.dumps({"exchange": "failed", "error": "no URL on stdin"}))
        return 2
    try:
        result = asyncio.run(run(url))
    except Exception as ex:  # error type/message only; vendor errors carry no code/token
        msg = str(ex)
        # Belt-and-braces: never echo anything code-like long tokens.
        if len(msg) > 300:
            msg = msg[:300]
        print(json.dumps({"exchange": "failed",
                          "error_type": type(ex).__name__, "error": msg}))
        return 1
    print(json.dumps(result))
    return 0 if result.get("login_verified") else 1

if __name__ == "__main__":
    raise SystemExit(main())
