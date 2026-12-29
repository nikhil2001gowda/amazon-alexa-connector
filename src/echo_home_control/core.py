"""Echo Home Control: original hardened wrapper. Open source.

Allowlisted actions only. Routine editing IS included (important,
core requirement) with safeguards, not removal.
Other dangerous capabilities (purchases, calls/Drop In, voice
history, lists, Guard, locks, reboot, account settings) have no
method, no CLI verb, and no adapter passthrough.
"""
from __future__ import annotations
import hashlib, html, json, os, re, time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

MAX_TEXT = 500
DAILY_CAP = 60
ROUTINE_EDIT_DAILY_CAP = 20
MAX_ROUTINE_BYTES = 65536
BURST_PER_MIN = 5
ALLOWED_HOSTS = (
    "amazon.com", "amazon.in", "amazonalexa.com",
    "na-api-alexa.amazon.com", "eu-api-alexa.amazon.com",
    "fe-api-alexa.amazon.com", "alexa.amazon.in", "alexa.amazon.com",
    "api.amazon.com", "api.amazon.in", "api.amazonalexa.com",
)

class Blocked(PermissionError): pass
class RateLimited(RuntimeError): pass

def clean_text(text: str) -> str:
    if not isinstance(text, str) or not text.strip():
        raise ValueError("text required")
    # Strip any SSML/XML tags, escape remainder: no SSML injection.
    text = re.sub(r"<[^>]*>", " ", text)
    text = html.escape(" ".join(text.split()), quote=False)
    if len(text) > MAX_TEXT:
        raise ValueError(f"text over {MAX_TEXT} chars")
    return text

def check_host(url: str) -> str:
    from urllib.parse import urlparse
    host = (urlparse(url).hostname or "").lower()
    if host not in ALLOWED_HOSTS and not host.endswith(".amazon.com") \
       and not host.endswith(".amazon.in"):
        raise Blocked(f"host not allowlisted: {host}")
    return url

_DANGEROUS = [
 (r"purchase|checkout|place.?order|buy.?now", "purchase"),
 (r"drop.?in|make.?call|phone.?call|video.?call", "call/Drop In"),
 (r"guard.*(disarm|off|away.*off)|disarm.*guard", "Guard disarm"),
 (r"unlock|lock.*unlock", "unlock lock"),
]
def validate_routine(payload: Any, approve_dangerous: bool=False) -> dict:
    if not isinstance(payload, dict): raise ValueError("routine payload must be object")
    raw=json.dumps(payload, sort_keys=True)
    if len(raw.encode())>MAX_ROUTINE_BYTES: raise ValueError("routine payload too large")
    name=payload.get("name")
    if not isinstance(name,str) or not name.strip() or len(name)>128:
        raise ValueError("routine name 1-128 chars required")
    triggers=payload.get("triggers", [])
    if not isinstance(triggers,list) or len(triggers)>10: raise ValueError("triggers list max 10")
    for t in triggers:
        if not isinstance(t,dict) or not isinstance(t.get("type"),str):
            raise ValueError("each trigger needs string type")
    seq=payload.get("sequence")
    if seq is not None and not isinstance(seq,dict): raise ValueError("sequence must be object")
    if seq is None and not payload.get("actions"): raise ValueError("sequence or actions required")
    if not approve_dangerous:
        low=raw.lower()
        for pat,label in _DANGEROUS:
            if re.search(pat,low): raise Blocked(f"dangerous routine action blocked: {label}; needs explicit per-routine approval")
    return payload

class Adapter(Protocol):
    async def list_devices(self) -> list[dict[str, Any]]: ...
    async def speak(self, device: dict, text: str) -> Any: ...
    async def announce(self, device: dict, text: str) -> Any: ...
    async def set_volume(self, device: dict, volume: int) -> Any: ...
    async def get_volume(self, device: dict) -> int | None: ...
    async def stop(self, device: dict) -> Any: ...
    async def run_routine(self, device: dict, name_or_id: str) -> Any: ...
    async def list_routines(self) -> list[dict[str, Any]]: ...
    async def create_routine(self, payload: dict) -> Any: ...
    async def edit_routine(self, routine_id: str, payload: dict) -> Any: ...
    async def delete_routine(self, routine_id: str) -> Any: ...

@dataclass
class Echo:
    adapter: Adapter
    allowlist: set[str] = field(default_factory=set)  # serials or names
    state_dir: Path = Path.home() / ".local" / "state" / "echo-home-control"
    daily_cap: int = DAILY_CAP
    burst_per_min: int = BURST_PER_MIN
    routine_edit_daily_cap: int = ROUTINE_EDIT_DAILY_CAP

    def _state(self) -> dict:
        p = self.state_dir / "rate.json"
        try: return json.loads(p.read_text())
        except Exception: return {"sends": []}
    def _save(self, s: dict) -> None:
        self.state_dir.mkdir(parents=True, exist_ok=True)
        p = self.state_dir / "rate.json"
        p.write_text(json.dumps(s)); os.chmod(p, 0o600)
    def _gate(self, action: str, device: dict, text: str = "") -> None:
        ident = {str(device.get(k, "")) for k in ("serial", "serialNumber", "name", "accountName")}
        if self.allowlist and not (ident & self.allowlist):
            raise Blocked("device not in allowlist")
        now = time.time(); s = self._state()
        sends = [t for t in s.get("sends", []) if now - t < 86400]
        if len(sends) >= self.daily_cap: raise RateLimited("daily cap 60")
        if len([t for t in sends if now - t < 60]) >= self.burst_per_min:
            raise RateLimited("burst cap 5/min")
        sends.append(now); s["sends"] = sends; self._save(s)
        self.state_dir.mkdir(parents=True, exist_ok=True)
        log = self.state_dir / "audit.log"
        entry = {"ts": int(now), "action": action,
                 "device": device.get("name") or device.get("accountName"),
                 "text_len": len(text),
                 "text_sha256": hashlib.sha256(text.encode()).hexdigest()[:16] if text else None}
        with log.open("a") as f: f.write(json.dumps(entry) + "\n")
        os.chmod(log, 0o600)

    async def list_devices(self):
        devs = await self.adapter.list_devices()
        out = []
        for d in devs:  # expose name/model/online only, never serials by default
            out.append({"name": d.get("name") or d.get("accountName"),
                        "model": d.get("model") or d.get("deviceType"),
                        "online": bool(d.get("online", d.get("isOnline", False)))})
        return out
    async def speak(self, device, text):
        text = clean_text(text); self._gate("speak", device, text)
        return await self.adapter.speak(device, text)
    async def announce(self, device, text):
        text = clean_text(text); self._gate("announce", device, text)
        return await self.adapter.announce(device, text)
    async def set_volume(self, device, volume: int):
        if not isinstance(volume, int) or not 0 <= volume <= 100:
            raise ValueError("volume 0-100")
        self._gate("set_volume", device)
        return await self.adapter.set_volume(device, volume)
    async def get_volume(self, device):
        return await self.adapter.get_volume(device)
    async def stop(self, device):
        self._gate("stop", device); return await self.adapter.stop(device)
    async def run_routine(self, device, name_or_id: str):
        if not name_or_id or len(name_or_id) > 128: raise ValueError("routine name/id")
        self._gate("run_routine", device, name_or_id)
        return await self.adapter.run_routine(device, name_or_id)

    # --- Routine editing (important; safeguards, not removal) ---
    def _audit_routine(self, action, name, rid, payload, phase):
        self.state_dir.mkdir(parents=True, exist_ok=True)
        raw=json.dumps(payload,sort_keys=True) if payload is not None else ""
        entry={"ts":int(time.time()),"action":action,"phase":phase,
               "routine_name":name,"routine_id":rid,
               "payload_sha256":hashlib.sha256(raw.encode()).hexdigest()[:16] if raw else None}
        log=self.state_dir/"audit.log"
        with log.open("a") as f: f.write(json.dumps(entry)+"\n")
        os.chmod(log,0o600)
    def _routine_edit_gate(self):
        now=time.time(); s=self._state()
        edits=[t for t in s.get("routine_edits",[]) if now-t<86400]
        if len(edits)>=self.routine_edit_daily_cap: raise RateLimited("routine edit cap 20/day")
        edits.append(now); s["routine_edits"]=edits; self._save(s)
    async def _backup_routine(self, routine_id):
        routines=await self.adapter.list_routines()
        found=None
        for r in routines or []:
            if str(r.get("automationId") or r.get("id") or "")==str(routine_id) or r.get("name")==routine_id:
                found=r; break
        if found is None: raise ValueError(f"routine not found: {routine_id}")
        d=self.state_dir/"routines-backup"; d.mkdir(parents=True,exist_ok=True)
        safe=re.sub(r"[^A-Za-z0-9_.-]+","_",str(found.get("name") or routine_id))[:64]
        p=d/f"{int(time.time())}-{safe}.vault"
        from . import vault as _vault
        # Encrypted with same vault key; state_dir may differ in tests,
        # so encrypt directly rather than via vault.state_dir().
        import base64 as _b64
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM as _AES
        _nonce=os.urandom(12)
        p.write_bytes(_nonce+_AES(_vault.ensure_vault_key()).encrypt(
            _nonce,json.dumps(found,sort_keys=True).encode(),b"echo-home-control-v1"))
        os.chmod(p,0o600)
        return found,p
    async def list_routines(self):
        routines=await self.adapter.list_routines()
        out=[]
        for r in routines or []:
            trig=r.get("triggers") or []
            out.append({"id":r.get("automationId") or r.get("id"),"name":r.get("name"),
                        "trigger_types":[t.get("type") for t in trig if isinstance(t,dict)],
                        "status":r.get("status")})
        return out
    async def create_routine(self,payload,approve_dangerous=False):
        payload=validate_routine(payload,approve_dangerous)
        self._routine_edit_gate()
        self._audit_routine("create_routine",payload["name"],None,payload,"before")
        result=await self.adapter.create_routine(payload)
        self._audit_routine("create_routine",payload["name"],None,payload,"after")
        return result
    async def edit_routine(self,routine_id,payload,confirm=False,approve_dangerous=False):
        if not confirm: raise Blocked("edit existing routine needs explicit confirm=True")
        payload=validate_routine(payload,approve_dangerous)
        existing,_=await self._backup_routine(routine_id)
        self._routine_edit_gate()
        rid=str(existing.get("automationId") or existing.get("id") or routine_id)
        self._audit_routine("edit_routine",payload["name"],rid,payload,"before")
        result=await self.adapter.edit_routine(rid,payload)
        self._audit_routine("edit_routine",payload["name"],rid,payload,"after")
        return result
    async def delete_routine(self,routine_id,confirm=False):
        if not confirm: raise Blocked("delete routine needs explicit confirm=True")
        existing,_=await self._backup_routine(routine_id)
        self._routine_edit_gate()
        rid=str(existing.get("automationId") or existing.get("id") or routine_id)
        self._audit_routine("delete_routine",existing.get("name"),rid,existing,"before")
        result=await self.adapter.delete_routine(rid)
        self._audit_routine("delete_routine",existing.get("name"),rid,existing,"after")
        return result
