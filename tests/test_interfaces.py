import asyncio, json, os, sys, tempfile, threading, urllib.request, urllib.error
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
from echo_home_control import builder
from echo_home_control.core import Blocked
from echo_home_control.http_api import make_server, ensure_http_token
from echo_home_control.mcp_server import TOOLS, handle

DEV = {"name": "Echo Dot", "serial": "S1", "type": "ECHO", "locale": "en-IN"}


def test_builder_utterance_speak_music_volume():
    body = builder.build_utterance_routine(
        "Evening", "evening mode",
        [{"kind": "volume", "volume": 30},
         {"kind": "speak", "text": "Good <b>evening</b>"},
         {"kind": "music", "phrase": "devotional songs"}],
        DEV, "C1")
    seq = json.loads(body["sequenceJson"])
    nodes = seq["startNode"]["nodesToExecute"]
    assert [n["type"] for n in nodes] == [
        "Alexa.DeviceControls.Volume", "Alexa.Speak", "Alexa.Music.PlaySearchPhrase"]
    assert "<" not in nodes[1]["operationPayload"]["textToSpeak"]
    trig = json.loads(body["triggerJson"])
    assert json.loads(trig["payload"])["utterance"] == "evening mode"
    for bad in ("alexa evening", "echo test"):
        try:
            builder.build_utterance_routine("X", bad, [{"kind": "weather"}], DEV, "C1")
            assert False
        except ValueError:
            pass


def test_builder_schedule_weather_validation():
    body = builder.build_schedule_routine(
        "Wake", "06:30", [{"kind": "weather"}, {"kind": "wait", "seconds": 5}],
        DEV, "C1", days=["MO", "TU", "WE", "TH", "FR"])
    trig = json.loads(body["triggerJson"])
    assert trig["type"] == "AbsoluteTimeSchedule"
    payload = json.loads(trig["payload"])
    assert payload["schedule"]["time"] == "06:30:00"
    assert payload["schedule"]["recurrence"]["byDay"] == ["MO", "TU", "WE", "TH", "FR"]
    for fn in (lambda: builder.schedule_trigger("25:00"),
               lambda: builder.schedule_trigger("06:30", ["XX"]),
               lambda: builder.volume_action(101, DEV, "C1"),
               lambda: builder.build_actions([], DEV, "C1"),
               lambda: builder.build_actions([{"kind": "purchase"}], DEV, "C1")):
        try:
            fn(); assert False
        except ValueError:
            pass


def test_builder_dangerous_blocked():
    try:
        builder.build_utterance_routine(
            "Bad", "bad mode", [{"kind": "speak", "text": "unlock front door"}],
            DEV, "C1")
        assert False
    except Blocked:
        pass


def test_clone_template_and_write_body():
    template = {"automationId": "r9", "name": "Morning", "status": "ENABLED",
                "triggers": [{"type": "CustomUtterance",
                              "payload": {"utterance": "morning", "locale": "en-IN",
                                          "marketplaceId": "M1", "customField": 7}}],
                "sequence": {"@type": "com.amazon.alexa.behaviors.model.Sequence",
                             "startNode": {"@type": "x.SerialNode", "nodesToExecute": [
                                 {"type": "Alexa.Speak",
                                  "operationPayload": {"textToSpeak": "hi"}},
                                 {"type": "Alexa.DeviceControls.Volume",
                                  "operationPayload": {"volume": 10}},
                                 {"type": "Alexa.Music.PlaySearchPhrase",
                                  "operationPayload": {"searchPhrase": "old"}}]}}}
    cloned = builder.clone_template(template, "Evening", utterance="evening mode",
                                    speak_text="Good evening", volume=25,
                                    music_phrase="jazz")
    assert "automationId" not in cloned and cloned["name"] == "Evening"
    assert cloned["triggers"][0]["payload"]["customField"] == 7  # unknown kept
    body = builder.read_to_write_body(cloned)
    seq = json.loads(body["sequenceJson"])
    nodes = seq["startNode"]["nodesToExecute"]
    assert nodes[0]["operationPayload"]["textToSpeak"] == "Good evening"
    assert nodes[1]["operationPayload"]["volume"] == 25
    assert nodes[2]["operationPayload"]["searchPhrase"] == "jazz"
    trig = json.loads(body["triggerJson"])
    assert json.loads(trig["payload"])["utterance"] == "evening mode"


class FakeService:
    def __init__(self): self.calls = []
    async def __aenter__(self): return self
    async def __aexit__(self, *a): pass
    async def devices(self): return [{"name": "Echo Dot", "online": True}]
    async def routines(self): return [{"id": "r1", "name": "Morning"}]
    async def speak(self, text, device=None):
        self.calls.append(("speak", text)); return {"sent": True}
    async def announce(self, text, device=None): return {"sent": True}
    async def set_volume(self, v, device=None): return {"volume": v}
    async def stop(self, device=None): return {"sent": True}
    async def run_routine(self, n, device=None): return {"sent": True}
    async def create_routine(self, body, approve_dangerous=False):
        return {"created": True, "name": body.get("name")}
    async def edit_routine(self, rid, body, confirm=False, approve_dangerous=False):
        if not confirm: raise Blocked("confirm required")
        return {"edited": True}
    async def delete_routine(self, rid, confirm=False):
        if not confirm: raise Blocked("confirm required")
        return {"deleted": True}
    async def backup_routines(self): return {"routines": 1}


def _req(port, method, path, token=None, body=None):
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", method=method,
        data=json.dumps(body).encode() if body is not None else None,
        headers={"Content-Type": "application/json",
                 **({"Authorization": f"Bearer {token}"} if token else {})})
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def test_http_api_auth_and_endpoints():
    with tempfile.TemporaryDirectory() as td:
        fake = FakeService()
        server = make_server("127.0.0.1", 0, service_factory=lambda: fake,
                             state=Path(td))
        port = server.server_address[1]
        t = threading.Thread(target=server.serve_forever, daemon=True); t.start()
        try:
            token = ensure_http_token(Path(td))
            assert oct((Path(td) / "http.token").stat().st_mode)[-3:] == "600"
            assert _req(port, "GET", "/health")[0] == 200
            assert _req(port, "GET", "/devices")[0] == 401
            assert _req(port, "GET", "/devices", "wrong")[0] == 401
            code, out = _req(port, "GET", "/devices", token)
            assert code == 200 and out["result"][0]["name"] == "Echo Dot"
            code, out = _req(port, "POST", "/speak", token, {"text": "hello"})
            assert code == 200 and fake.calls == [("speak", "hello")]
            assert _req(port, "DELETE", "/routines/r1", token, {})[0] == 403
            assert _req(port, "DELETE", "/routines/r1", token,
                        {"confirm": True})[0] == 200
            assert _req(port, "POST", "/purchase", token, {})[0] == 404
            assert _req(port, "GET", "/status", token)[0] == 200
        finally:
            server.shutdown(); server.server_close()


def test_http_refuses_lan_by_default():
    with tempfile.TemporaryDirectory() as td:
        try:
            make_server("0.0.0.0", 0, state=Path(td)); assert False
        except ValueError:
            pass


def test_mcp_tools_and_call():
    names = [t["name"] for t in TOOLS]
    assert "echo_speak" in names and "echo_delete_routine" in names
    assert not any("purchase" in n or "call" in n for n in names)
    resp = handle({"jsonrpc": "2.0", "id": 1, "method": "initialize"})
    assert resp["result"]["serverInfo"]["name"] == "echo-home-control"
    resp = handle({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
    assert len(resp["result"]["tools"]) == len(TOOLS)
    fake = FakeService()
    resp = handle({"jsonrpc": "2.0", "id": 3, "method": "tools/call",
                   "params": {"name": "echo_speak", "arguments": {"text": "hi"}}},
                  service_factory=lambda: fake)
    assert resp["result"]["isError"] is False
    assert fake.calls == [("speak", "hi")]
    resp = handle({"jsonrpc": "2.0", "id": 4, "method": "tools/call",
                   "params": {"name": "echo_delete_routine",
                              "arguments": {"routine_id": "r1"}}},
                  service_factory=lambda: fake)
    assert resp["result"]["isError"] is True  # confirm required


def test_cli_help_and_status(capsys=None):
    from echo_home_control.cli import main
    assert main(["status"]) == 0
    try:
        main(["--help"]); assert False
    except SystemExit as e:
        assert e.code == 0
