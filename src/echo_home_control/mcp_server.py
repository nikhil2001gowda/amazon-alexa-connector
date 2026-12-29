"""MCP server over stdio (JSON-RPC 2.0, no extra dependency).

Tools mirror the allowlist exactly. Routine edit/delete require
confirm=true argument. Speak/announce text goes through core
clean_text + rate caps + audit via LiveService.
"""
from __future__ import annotations
import asyncio, json, sys

TOOLS = [
    {"name": "echo_status", "description": "Echo Home Control status (no secrets)",
     "inputSchema": {"type": "object", "properties": {}}},
    {"name": "echo_devices", "description": "List Echo devices name/model/online",
     "inputSchema": {"type": "object", "properties": {}}},
    {"name": "echo_speak", "description": "Speak text on allowlisted Echo Dot",
     "inputSchema": {"type": "object", "required": ["text"],
                     "properties": {"text": {"type": "string"},
                                    "device": {"type": "string"}}}},
    {"name": "echo_announce", "description": "Announce (chime + speech) on Echo Dot",
     "inputSchema": {"type": "object", "required": ["text"],
                     "properties": {"text": {"type": "string"},
                                    "device": {"type": "string"}}}},
    {"name": "echo_volume", "description": "Set Echo volume 0-100",
     "inputSchema": {"type": "object", "required": ["volume"],
                     "properties": {"volume": {"type": "integer", "minimum": 0, "maximum": 100},
                                    "device": {"type": "string"}}}},
    {"name": "echo_stop", "description": "Stop Echo playback",
     "inputSchema": {"type": "object", "properties": {"device": {"type": "string"}}}},
    {"name": "echo_routines", "description": "List routines id/name/triggers/status",
     "inputSchema": {"type": "object", "properties": {}}},
    {"name": "echo_run_routine", "description": "Run routine by name or id",
     "inputSchema": {"type": "object", "required": ["name"],
                     "properties": {"name": {"type": "string"},
                                    "device": {"type": "string"}}}},
    {"name": "echo_create_routine", "description": "Create routine from builder write_body",
     "inputSchema": {"type": "object", "required": ["write_body"],
                     "properties": {"write_body": {"type": "object"}}}},
    {"name": "echo_edit_routine", "description": "Edit routine (confirm=true, auto-backup)",
     "inputSchema": {"type": "object", "required": ["routine_id", "write_body", "confirm"],
                     "properties": {"routine_id": {"type": "string"},
                                    "write_body": {"type": "object"},
                                    "confirm": {"type": "boolean"}}}},
    {"name": "echo_delete_routine", "description": "Delete routine (confirm=true, auto-backup)",
     "inputSchema": {"type": "object", "required": ["routine_id", "confirm"],
                     "properties": {"routine_id": {"type": "string"},
                                    "confirm": {"type": "boolean"}}}},
    {"name": "echo_backup_routines", "description": "Encrypted backup of all routines",
     "inputSchema": {"type": "object", "properties": {}}},
]


async def call_tool(name, args, service_factory=None):
    from .service import LiveService, status
    args = args or {}
    if name == "echo_status":
        return status()
    factory = service_factory or LiveService
    async with factory() as svc:
        if name == "echo_devices":
            return await svc.devices()
        if name == "echo_speak":
            return await svc.speak(args.get("text", ""), args.get("device"))
        if name == "echo_announce":
            return await svc.announce(args.get("text", ""), args.get("device"))
        if name == "echo_volume":
            return await svc.set_volume(args.get("volume"), args.get("device"))
        if name == "echo_stop":
            return await svc.stop(args.get("device"))
        if name == "echo_routines":
            return await svc.routines()
        if name == "echo_run_routine":
            return await svc.run_routine(args.get("name", ""), args.get("device"))
        if name == "echo_create_routine":
            return await svc.create_routine(args.get("write_body") or {})
        if name == "echo_edit_routine":
            return await svc.edit_routine(args.get("routine_id", ""),
                                          args.get("write_body") or {},
                                          confirm=bool(args.get("confirm")))
        if name == "echo_delete_routine":
            return await svc.delete_routine(args.get("routine_id", ""),
                                            confirm=bool(args.get("confirm")))
        if name == "echo_backup_routines":
            return await svc.backup_routines()
    raise ValueError(f"unknown tool: {name}")


def handle(msg, service_factory=None):
    method = msg.get("method")
    mid = msg.get("id")
    if method == "initialize":
        return {"jsonrpc": "2.0", "id": mid, "result": {
            "protocolVersion": "2024-11-05",
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "echo-home-control", "version": "0.1.0"}}}
    if method == "ping":
        return {"jsonrpc": "2.0", "id": mid, "result": {}}
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": mid, "result": {"tools": TOOLS}}
    if method == "tools/call":
        params = msg.get("params") or {}
        try:
            result = asyncio.run(call_tool(params.get("name"),
                                           params.get("arguments"),
                                           service_factory))
            return {"jsonrpc": "2.0", "id": mid, "result": {
                "content": [{"type": "text", "text": json.dumps(result)}],
                "isError": False}}
        except Exception as e:
            return {"jsonrpc": "2.0", "id": mid, "result": {
                "content": [{"type": "text",
                             "text": f"{type(e).__name__}: {str(e)[:200]}"}],
                "isError": True}}
    if mid is None:
        return None  # notification
    return {"jsonrpc": "2.0", "id": mid,
            "error": {"code": -32601, "message": f"method not found: {method}"}}


def serve_stdio(stdin=None, stdout=None):
    stdin = stdin or sys.stdin
    stdout = stdout or sys.stdout
    for line in stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except ValueError:
            continue
        resp = handle(msg)
        if resp is not None:
            stdout.write(json.dumps(resp) + "\n")
            stdout.flush()
    return 0
