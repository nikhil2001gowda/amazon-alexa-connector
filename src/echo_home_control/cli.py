"""echoctl CLI: complete allowlisted verbs, live via LiveService.

Examples:
  echoctl status | devices | speak "Hello" | announce "Dinner ready"
  echoctl volume 30 | stop | routine "Good Morning"
  echoctl routines list|run NAME|backup
  echoctl routines create --name Evening --utterance "evening mode" --speak "Good evening"
  echoctl routines create --name Wake --schedule 06:30 --days MO,TU,WE,TH,FR --music devotional
  echoctl routines delete ROUTINE_ID --confirm
  echoctl serve --port 8765   # localhost HTTP API
  echoctl mcp                 # MCP stdio server
  echoctl login-url           # then: echoctl login-exchange < maplanding.txt
"""
import argparse, asyncio, json, sys
from pathlib import Path


def _out(obj):
    print(json.dumps(obj, indent=2) if not isinstance(obj, str) else obj)
    return 0


def _actions(a):
    out = []
    if a.volume_action is not None:
        out.append({"kind": "volume", "volume": a.volume_action})
    if a.speak:
        out.append({"kind": "speak", "text": a.speak})
    if a.music:
        out.append({"kind": "music", "phrase": a.music})
    if a.weather:
        out.append({"kind": "weather"})
    if a.wait:
        out.append({"kind": "wait", "seconds": a.wait})
    return out


async def _live(fn):
    from .service import LiveService
    async with LiveService() as svc:
        return await fn(svc)


def main(argv=None):
    p = argparse.ArgumentParser(prog="echoctl",
        description="Echo Home Control (allowlist only)")
    sub = p.add_subparsers(dest="verb", required=True)
    sub.add_parser("status")
    sub.add_parser("devices")
    sub.add_parser("list-devices")
    for verb in ("speak", "announce"):
        s = sub.add_parser(verb); s.add_argument("text"); s.add_argument("--device")
    s = sub.add_parser("volume"); s.add_argument("volume", type=int); s.add_argument("--device")
    s = sub.add_parser("stop"); s.add_argument("--device")
    s = sub.add_parser("routine"); s.add_argument("name"); s.add_argument("--device")
    r = sub.add_parser("routines"); rsub = r.add_subparsers(dest="rverb", required=True)
    rsub.add_parser("list"); rsub.add_parser("backup")
    s = rsub.add_parser("run"); s.add_argument("name"); s.add_argument("--device")
    for verb in ("create", "edit"):
        s = rsub.add_parser(verb)
        if verb == "edit":
            s.add_argument("routine_id"); s.add_argument("--confirm", action="store_true")
        s.add_argument("--name", required=True)
        s.add_argument("--utterance"); s.add_argument("--schedule")
        s.add_argument("--days", help="MO,TU,WE,TH,FR,SA,SU")
        s.add_argument("--timezone", default="Asia/Kolkata")
        s.add_argument("--speak"); s.add_argument("--music")
        s.add_argument("--weather", action="store_true")
        s.add_argument("--volume-action", type=int)
        s.add_argument("--wait", type=int)
        s.add_argument("--file", help="JSON write_body file instead of builder flags")
        s.add_argument("--dry-run", action="store_true")
    s = rsub.add_parser("delete"); s.add_argument("routine_id")
    s.add_argument("--confirm", action="store_true")
    sub.add_parser("list-routines")
    s = sub.add_parser("delete-routine"); s.add_argument("routine_id")
    s.add_argument("--confirm", action="store_true")
    s = sub.add_parser("serve"); s.add_argument("--host", default="127.0.0.1")
    s.add_argument("--port", type=int, default=8765)
    s.add_argument("--allow-lan", action="store_true",
                   help="Docker/Tailscale only; bearer token still required")
    sub.add_parser("mcp")
    s = sub.add_parser("http-token"); s.add_argument("--rotate", action="store_true")
    s.add_argument("--show", action="store_true", help="print token (local terminal only)")
    s = sub.add_parser("login-url"); s.add_argument("--domain", default="amazon.in")
    sub.add_parser("login-instructions")
    sub.add_parser("login-exchange", help="read maplanding URL from stdin")
    a = p.parse_args(argv)
    try:
        if a.verb == "status":
            from .service import status
            return _out(status())
        if a.verb in ("devices", "list-devices"):
            return _out(asyncio.run(_live(lambda svc: svc.devices())))
        if a.verb == "speak":
            return _out(asyncio.run(_live(lambda svc: svc.speak(a.text, a.device))))
        if a.verb == "announce":
            return _out(asyncio.run(_live(lambda svc: svc.announce(a.text, a.device))))
        if a.verb == "volume":
            return _out(asyncio.run(_live(lambda svc: svc.set_volume(a.volume, a.device))))
        if a.verb == "stop":
            return _out(asyncio.run(_live(lambda svc: svc.stop(a.device))))
        if a.verb == "routine":
            return _out(asyncio.run(_live(lambda svc: svc.run_routine(a.name, a.device))))
        if a.verb == "list-routines":
            return _out(asyncio.run(_live(lambda svc: svc.routines())))
        if a.verb == "delete-routine":
            return _out(asyncio.run(_live(
                lambda svc: svc.delete_routine(a.routine_id, confirm=a.confirm))))
        if a.verb == "routines":
            return _routines(a)
        if a.verb == "serve":
            from .http_api import serve
            return serve(a.host, a.port, allow_lan=a.allow_lan)
        if a.verb == "mcp":
            from .mcp_server import serve_stdio
            return serve_stdio()
        if a.verb == "http-token":
            from .http_api import ensure_http_token, rotate_http_token
            from . import vault
            path = rotate_http_token() if a.rotate else vault.state_dir() / "http.token"
            token = ensure_http_token()
            return _out({"token_file": str(path), "mode": "600",
                         "token": token if a.show else "(hidden; --show to print)"})
        if a.verb == "login-url":
            from .login import generate_login_url
            return _out(generate_login_url(a.domain))
        if a.verb == "login-instructions":
            from .login import LOGIN_INSTRUCTIONS
            return _out(LOGIN_INSTRUCTIONS)
        if a.verb == "login-exchange":
            from .exchange import main as exchange_main
            return exchange_main()
    except Exception as e:
        print(json.dumps({"error": f"{type(e).__name__}: {str(e)[:300]}"}), file=sys.stderr)
        return 1
    return 2


def _routines(a):
    if a.rverb == "list":
        return _out(asyncio.run(_live(lambda svc: svc.routines())))
    if a.rverb == "backup":
        return _out(asyncio.run(_live(lambda svc: svc.backup_routines())))
    if a.rverb == "run":
        return _out(asyncio.run(_live(lambda svc: svc.run_routine(a.name, a.device))))
    if a.rverb == "delete":
        return _out(asyncio.run(_live(
            lambda svc: svc.delete_routine(a.routine_id, confirm=a.confirm))))
    if a.rverb in ("create", "edit"):
        async def build_and_send(svc):
            from . import builder
            if a.file:
                body = json.loads(Path(a.file).read_text())
                body = body.get("write_body") or body
            else:
                device, actions = svc.allowlisted_device(), _actions(a)
                if not actions:
                    raise ValueError("give --speak/--music/--weather/--volume-action")
                if a.schedule:
                    body = builder.build_schedule_routine(
                        a.name, a.schedule, actions, device, svc.customer_id,
                        days=a.days.split(",") if a.days else None, timezone=a.timezone)
                elif a.utterance:
                    body = builder.build_utterance_routine(
                        a.name, a.utterance, actions, device, svc.customer_id)
                else:
                    raise ValueError("give --utterance or --schedule")
            if a.dry_run:
                text = json.dumps(body)
                for secret in (svc.allowlisted_device().get("serial"), svc.customer_id):
                    if secret:
                        text = text.replace(str(secret), "<redacted>")
                return {"dry_run": True, "write_body": json.loads(text)}
            if a.rverb == "create":
                return await svc.create_routine(body)
            body["behaviorId"] = a.routine_id
            return await svc.edit_routine(a.routine_id, body, confirm=a.confirm)
        return _out(asyncio.run(_live(build_and_send)))
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
