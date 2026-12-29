"""Browser login preparation. No password/OTP ever handled here.

Flow: login always starts on amazon.com, also for other marketplaces
(e.g. amazon.in account, language en_IN), lands amazon.com/ap/maplanding.
1. create_pending() -> authorize URL + pending state (PKCE verifier,
   device uuid). Pending state is sensitive: store ONLY encrypted in
   the AES-GCM vault, never plain/chat/git/logs.
2. User opens URL in his own browser, logs in on Amazon's page
   (password/2FA typed only there), lands on blank maplanding page.
3. Final maplanding URL contains a one-time authorization code:
   treat as a secret, submit via secure entry only, never chat.
4. parse_maplanding() validates host/path and extracts code in
   memory; exchange happens in adapter login step, code never logged.
"""
from __future__ import annotations
import base64, hashlib, json, secrets, time
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlparse
from uuid import uuid4

LOGIN_HOST = "amazon.com"  # always, regardless of account marketplace

def create_pending(domain: str = "amazon.in", language: str = "en_IN") -> dict:
    verifier = base64.urlsafe_b64encode(secrets.token_bytes(32)).rstrip(b"=").decode()
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    uuid = uuid4().hex.upper()
    deviceid = uuid.encode().hex() + "23413249564c5635564d32573831"
    # Vendor enrollment shape, but register + maplanding host is ALWAYS
    # amazon.com (proven python-amazon-echo/alexapy paste-URL flow);
    # account marketplace only sets language/region, not login host.
    if domain not in ("amazon.in", "amazon.com"):
        raise ValueError("unsupported Amazon domain")
    query = {
        "openid.return_to": f"https://www.{LOGIN_HOST}/ap/maplanding",
        "openid.assoc_handle": "amzn_dp_project_dee_ios",
        "openid.identity": "http://specs.openid.net/auth/2.0/identifier_select",
        "pageId": "amzn_dp_project_dee_ios",
        "accountStatusPolicy": "P1",
        "openid.claimed_id": "http://specs.openid.net/auth/2.0/identifier_select",
        "openid.mode": "checkid_setup",
        "openid.ns.oa2": "http://www.amazon.com/ap/ext/oauth/2",
        "openid.oa2.client_id": f"device:{deviceid}",
        "openid.ns.pape": "http://specs.openid.net/extensions/pape/1.0",
        "openid.oa2.response_type": "code",
        "openid.ns": "http://specs.openid.net/auth/2.0",
        "openid.pape.max_auth_age": "0",
        "openid.oa2.scope": "device_auth_access offline_access",
        "openid.oa2.code_challenge_method": "S256",
        "openid.oa2.code_challenge": challenge,
        "language": language,
    }
    url = f"https://www.{LOGIN_HOST}/ap/register?" + urlencode(query)
    return {"authorize_url": url, "domain": domain, "login_host": LOGIN_HOST, "language": language, "uuid": uuid,
            "code_verifier": verifier, "code_challenge": challenge}

def parse_maplanding(url: str) -> str:
    """Extract authorization code; raise without echoing the URL/code."""
    p = urlparse(url.strip())
    if p.scheme != "https" or p.hostname not in ("www.amazon.com", "www.amazon.in") or p.path != "/ap/maplanding":
        raise ValueError("not a valid Amazon maplanding URL")
    qs = parse_qs(p.query)
    code = (qs.get("openid.oa2.authorization_code") or qs.get("code") or [None])[0]
    if not code:
        raise ValueError("maplanding URL has no authorization code")
    return code

LOGIN_INSTRUCTIONS = """One login step for you:
1. Open the authorize URL we generate (echoctl login-url) in your own browser.
2. Log in on Amazon's page (amazon.com host, en_IN) with your amazon.in account; password/2FA only there, never in chat.
3. You land on blank www.amazon.com/ap/maplanding page. Copy the full address-bar URL.
4. Save that URL to a local file and run: echoctl login-exchange < maplanding.txt
   (it contains a one-time code — never share it; delete the file after).
Then the code is exchanged, token stored encrypted, first Echo device allowlisted. No message is spoken automatically."""


def generate_login_url(domain: str = "amazon.in") -> str:
    """Create pending PKCE state, store it encrypted in work/pending.vault
    (key work/vault.key 600), return authorize URL only."""
    from . import vault
    pend = create_pending(domain)
    pend["created_at"] = int(time.time())
    state = vault.state_dir()
    vault.ensure_vault_key()
    vault.save_token(state / "pending.vault",
                     json.dumps(pend).encode())
    return pend["authorize_url"]

def load_pending() -> dict:
    from . import vault
    return json.loads(vault.load_token(vault.state_dir() / "pending.vault"))
