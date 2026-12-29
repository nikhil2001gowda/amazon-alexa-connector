"""Adapter to stripped vendored alexapy (folder-only, Apache-2.0).

Only allowlisted operations are exposed. Routine create/edit/delete
verified live: non-v2 /api/behaviors/automations
write body with stringified triggerJson/sequenceJson, double-encoded
trigger payload, operation/validate first. See routines.py.
No login/contact with Amazon happens at import or construction.
"""
from __future__ import annotations
import os, sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

def _load_vendor():
    try:
        import alexapy  # installed package (pip/Docker)
        return alexapy
    except ImportError:
        pass
    import os
    candidates = [os.environ.get("ECHO_HOME_CONTROL_VENDOR"),
                  str(Path(__file__).resolve().parents[2] / "vendor"),
                  str(Path.cwd() / "vendor")]
    for c in candidates:
        if c and (Path(c) / "alexapy").is_dir():
            if c not in sys.path:
                sys.path.insert(0, c)
            break
    import alexapy  # stripped fork, folder-only
    return alexapy

class AlexapyAdapter:
    def __init__(self, login: Any):
        self._alexapy = _load_vendor()
        self._login = login
        self._devices: list[dict] = []

    def _api(self, device: dict):
        dev = SimpleNamespace(
            device_serial_number=device.get("serialNumber") or device.get("serial"),
            _device_type=device.get("deviceType") or device.get("model"),
            _locale=device.get("locale") or "en-IN",
            _cluster_members=[],
            _device_family=device.get("deviceFamily"),
        )
        return self._alexapy.AlexaAPI(dev, self._login)

    async def list_devices(self) -> list[dict]:
        devs = await self._alexapy.AlexaAPI.get_devices(self._login) or []
        self._devices = devs
        return devs

    async def speak(self, device, text):
        return await self._api(device).send_tts(text)

    async def announce(self, device, text):
        return await self._api(device).send_announcement(text, method="speak")

    async def set_volume(self, device, volume: int):
        return await self._api(device).set_volume(volume / 100)

    async def get_volume(self, device):
        return None  # upstream get_state stripped; 

    async def stop(self, device):
        return await self._api(device).stop()

    async def run_routine(self, device, name_or_id: str):
        return await self._api(device).run_routine(name_or_id)

    async def list_routines(self) -> list[dict]:
        return await self._alexapy.AlexaAPI.get_automations(self._login) or []

    async def _write(self, method, uri, payload=None):
        from .routines import _request
        if payload is not None and not {"name", "triggerJson", "sequenceJson"} <= set(payload):
            raise ValueError("routine write payload must be flat write body "
                             "(name/triggerJson/sequenceJson); see routines.build_write_body")
        status, parsed, err = await _request(self._alexapy, self._login, method, uri, data=payload)
        if status not in (200, 201, 204):
            raise RuntimeError(f"routine {method} failed status={status} err={err}")
        return {"status": status, "result": parsed}

    async def create_routine(self, payload: dict):
        return await self._write("post", "/api/behaviors/automations", payload)

    async def edit_routine(self, routine_id: str, payload: dict):
        return await self._write("put", f"/api/behaviors/automations/{routine_id}", payload)

    async def delete_routine(self, routine_id: str):
        return await self._write("delete", f"/api/behaviors/automations/{routine_id}")

def vendor_import_ok() -> bool:
    _load_vendor()
    return True
