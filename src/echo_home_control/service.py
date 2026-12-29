"""Live service: one login session, allowlist Echo wrapper on top.

Used identically by CLI, HTTP API and MCP server. Device resolution:
explicit name, else the vault allowlisted Echo Dot. Serials never
leave this layer in returned data.
"""
from __future__ import annotations
import json
from pathlib import Path

from . import vault
from .adapter import AlexapyAdapter, vendor_import_ok
from .core import Echo


def state_dir() -> Path:
    return vault.state_dir()


def status() -> dict:
    state = state_dir()
    return {"service": "echo-home-control", "version": "0.1.0",
            "vendor_import_ok": vendor_import_ok(),
            "token_vault_present": (state / "token.vault").exists(),
            "http_token_present": (state / "http.token").exists()}


class LiveService:
    def __init__(self):
        self._alexapy = None
        self._login = None
        self._stored = None
        self._echo: Echo | None = None
        self._devices: list[dict] = []

    async def __aenter__(self):
        from .routines import _login
        self._alexapy, self._login, self._stored = await _login()
        allow = (self._stored.get("allowlisted_device") or {})
        allowlist = {allow.get("serial"), allow.get("name")} - {None}
        self._echo = Echo(AlexapyAdapter(self._login), allowlist=allowlist,
                          state_dir=state_dir())
        return self

    async def __aexit__(self, *exc):
        if self._login and self._login.session and not self._login.session.closed:
            await self._login.session.close()

    @property
    def customer_id(self):
        return self._login.customer_id if self._login else None

    def allowlisted_device(self) -> dict:
        return dict(self._stored.get("allowlisted_device") or {})

    async def _resolve(self, name=None) -> dict:
        if not self._devices:
            self._devices = await self._echo.adapter.list_devices()
        if name:
            for d in self._devices:
                if (d.get("accountName") or d.get("name") or "").casefold() == name.casefold():
                    return {"name": d.get("accountName") or d.get("name"),
                            "serial": d.get("serialNumber"),
                            "type": d.get("deviceType"),
                            "locale": d.get("locale") or "en-IN",
                            "deviceFamily": d.get("deviceFamily")}
            raise ValueError(f"device not found: {name}")
        dev = self.allowlisted_device()
        if not dev.get("serial"):
            raise RuntimeError("no allowlisted device in vault; login first")
        return dev

    async def devices(self):
        return await self._echo.list_devices()

    async def speak(self, text, device=None):
        await self._echo.speak(await self._resolve(device), text)
        return {"sent": True, "action": "speak"}

    async def announce(self, text, device=None):
        await self._echo.announce(await self._resolve(device), text)
        return {"sent": True, "action": "announce"}

    async def set_volume(self, volume, device=None):
        await self._echo.set_volume(await self._resolve(device), int(volume))
        return {"sent": True, "action": "volume", "volume": int(volume)}

    async def stop(self, device=None):
        await self._echo.stop(await self._resolve(device))
        return {"sent": True, "action": "stop"}

    async def routines(self):
        return await self._echo.list_routines()

    async def run_routine(self, name_or_id, device=None):
        await self._echo.run_routine(await self._resolve(device), name_or_id)
        return {"sent": True, "action": "run_routine"}

    async def create_routine(self, write_body, approve_dangerous=False):
        # Core validates read-shape; write body carries same name.
        payload = {"name": write_body.get("name"),
                   "triggers": [{"type": "CustomUtterance"}],
                   "sequence": json.loads(write_body.get("sequenceJson") or "{}")}
        result = await self._echo.create_routine(
            _WritePayload(payload, write_body), approve_dangerous)
        return {"created": True, "result_status": (result or {}).get("status")}

    async def edit_routine(self, routine_id, write_body, confirm=False,
                           approve_dangerous=False):
        payload = {"name": write_body.get("name"),
                   "triggers": [{"type": "CustomUtterance"}],
                   "sequence": json.loads(write_body.get("sequenceJson") or "{}")}
        result = await self._echo.edit_routine(
            routine_id, _WritePayload(payload, write_body),
            confirm=confirm, approve_dangerous=approve_dangerous)
        return {"edited": True, "result_status": (result or {}).get("status")}

    async def delete_routine(self, routine_id, confirm=False):
        result = await self._echo.delete_routine(routine_id, confirm=confirm)
        return {"deleted": True, "result_status": (result or {}).get("status")}

    async def backup_routines(self):
        from .routines import backup_routines
        routines = await self._echo.adapter.list_routines()
        p = backup_routines(routines)
        return {"backup_file": p.name, "routines": len(routines),
                "encrypted": True, "mode": oct(p.stat().st_mode)[-3:]}


class _WritePayload(dict):
    """Read-shape for core validation/audit, write body for adapter.

    Adapter checks flat keys on the dict it receives, so this dict
    carries both: validation keys plus triggerJson/sequenceJson."""
    def __init__(self, read_payload, write_body):
        super().__init__(read_payload)
        self.update(write_body)
