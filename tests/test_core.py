import asyncio, base64, os, sys, tempfile
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
from echo_home_control import Echo, Blocked, RateLimited, clean_text, check_host
from echo_home_control import vault

class Mock:
    def __init__(self): self.calls = []
    async def list_devices(self):
        return [{"name": "Echo Dot", "model": "Echo Dot", "online": True,
                 "serial": "SECRET-SERIAL"}]
    async def speak(self, d, t): self.calls.append(("speak", t)); return True
    async def announce(self, d, t): self.calls.append(("announce", t)); return True
    async def set_volume(self, d, v): self.calls.append(("vol", v)); return True
    async def get_volume(self, d): return 40
    async def stop(self, d): self.calls.append(("stop",)); return True
    async def run_routine(self, d, n): self.calls.append(("routine", n)); return True

def run(c): return asyncio.run(c)
DEV = {"name": "Echo Dot", "serial": "S1"}

def test_ssml_stripped():
    assert "<" not in clean_text('<speak><audio src="x"/>hi & bye</speak>')
def test_text_cap():
    try: clean_text("x" * 501); assert False
    except ValueError: pass
def test_host_allowlist():
    check_host("https://fe-api-alexa.amazon.com/x")
    try: check_host("https://evil.example/x"); assert False
    except Blocked: pass
def test_allowlist_and_speak():
    with tempfile.TemporaryDirectory() as td:
        m = Mock(); e = Echo(m, allowlist={"Echo Dot"}, state_dir=Path(td))
        assert run(e.speak(DEV, "hello"))
        try: run(e.speak({"name": "Other"}, "hi")); assert False
        except Blocked: pass
        devs = run(e.list_devices())
        assert devs == [{"name": "Echo Dot", "model": "Echo Dot", "online": True}]
        assert "SECRET" not in str(devs)
def test_rate_cap():
    with tempfile.TemporaryDirectory() as td:
        e = Echo(Mock(), allowlist={"Echo Dot"}, state_dir=Path(td),
                 daily_cap=60, burst_per_min=2)
        run(e.speak(DEV, "a")); run(e.speak(DEV, "b"))
        try: run(e.speak(DEV, "c")); assert False
        except RateLimited: pass
def test_volume_bounds():
    with tempfile.TemporaryDirectory() as td:
        e = Echo(Mock(), allowlist={"Echo Dot"}, state_dir=Path(td))
        assert run(e.set_volume(DEV, 30))
        try: run(e.set_volume(DEV, 101)); assert False
        except ValueError: pass
def test_no_dangerous_methods():
    for name in ["purchase", "call", "drop_in", "voice_history", "lists",
                 "guard", "lock",
                 "reboot", "settings"]:
        assert not hasattr(Echo, name), name
def test_vault_roundtrip():
    os.environ["ECHO_HOME_CONTROL_VAULT_KEY"] = base64.urlsafe_b64encode(os.urandom(32)).decode()
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "token.enc"
        vault.save_token(p, b"secret-token")
        assert b"secret-token" not in p.read_bytes()
        assert vault.load_token(p) == b"secret-token"
        assert oct(p.stat().st_mode)[-3:] == "600"

# --- routine editing restored ---
class RoutineMock(Mock):
    def __init__(self):
        super().__init__()
        self.routines=[{"automationId":"r1","name":"Morning","status":"ENABLED",
                        "triggers":[{"type":"CustomUtterance","payload":{"utterance":"morning"}}],
                        "sequence":{"startNode":{"nodesToExecute":[]}}}]
    async def list_routines(self): return list(self.routines)
    async def create_routine(self,p): self.calls.append(("create",p["name"])); return {"id":"r2"}
    async def edit_routine(self,rid,p): self.calls.append(("edit",rid,p["name"])); return True
    async def delete_routine(self,rid): self.calls.append(("delete",rid)); return True

GOOD={"name":"Evening","triggers":[{"type":"CustomUtterance","payload":{"utterance":"evening"}}],
      "sequence":{"startNode":{"nodesToExecute":[{"type":"Alexa.Speak"}]}}}

def test_list_and_create_routine():
    with tempfile.TemporaryDirectory() as td:
        m=RoutineMock(); e=Echo(m,state_dir=Path(td))
        lst=run(e.list_routines())
        assert lst[0]["name"]=="Morning" and lst[0]["trigger_types"]==["CustomUtterance"]
        assert run(e.create_routine(GOOD))=={"id":"r2"}
        audit=(Path(td)/"audit.log").read_text()
        assert audit.count("create_routine")==2 and "payload_sha256" in audit

def test_routine_validation_and_dangerous_block():
    with tempfile.TemporaryDirectory() as td:
        e=Echo(RoutineMock(),state_dir=Path(td))
        for bad in [{}, {"name":"x"}, {"name":"x","triggers":[{"nope":1}],"sequence":{}}]:
            try: run(e.create_routine(bad)); assert False
            except ValueError: pass
        danger=dict(GOOD); danger["sequence"]={"startNode":{"action":"unlock front door"}}
        try: run(e.create_routine(danger)); assert False
        except Blocked: pass
        assert run(e.create_routine(danger,approve_dangerous=True))

def test_edit_delete_confirm_backup_audit():
    with tempfile.TemporaryDirectory() as td:
        m=RoutineMock(); e=Echo(m,state_dir=Path(td))
        try: run(e.edit_routine("r1",GOOD)); assert False
        except Blocked: pass
        try: run(e.delete_routine("r1")); assert False
        except Blocked: pass
        assert run(e.edit_routine("r1",GOOD,confirm=True))
        backups=list((Path(td)/"routines-backup").glob("*.vault"))
        assert backups and b"Morning" not in backups[0].read_bytes()
        assert oct(backups[0].stat().st_mode)[-3:]=="600"
        assert run(e.delete_routine("r1",confirm=True))
        audit=(Path(td)/"audit.log").read_text()
        assert audit.count("edit_routine")==2 and audit.count("delete_routine")==2

def test_routine_edit_rate_cap():
    with tempfile.TemporaryDirectory() as td:
        e=Echo(RoutineMock(),state_dir=Path(td),routine_edit_daily_cap=2)
        run(e.create_routine(GOOD)); run(e.create_routine(GOOD))
        try: run(e.create_routine(GOOD)); assert False
        except RateLimited: pass

def test_login_pending_and_maplanding():
    from echo_home_control.login import create_pending, parse_maplanding
    pend = create_pending("amazon.in")
    assert pend["authorize_url"].startswith("https://www.amazon.com/ap/register?")
    assert "amazon.in" not in pend["authorize_url"]
    assert "en_IN" in pend["authorize_url"] and "code_challenge" in pend["authorize_url"]
    code = parse_maplanding("https://www.amazon.com/ap/maplanding?openid.oa2.authorization_code=ABC123")
    assert code == "ABC123"
    for bad in ["https://evil.example/ap/maplanding?code=x",
                "https://www.amazon.com/ap/maplanding"]:
        try: parse_maplanding(bad); assert False
        except ValueError: pass


def test_login_url_cli_encrypted_pending(monkeypatch=None):
    import hashlib as _h
    from urllib.parse import urlparse, parse_qs
    from echo_home_control.login import generate_login_url, load_pending
    with tempfile.TemporaryDirectory() as td:
        os.environ.pop("ECHO_HOME_CONTROL_VAULT_KEY", None)
        os.environ["ECHO_HOME_CONTROL_STATE"] = td
        try:
            url = generate_login_url("amazon.in")
            q = parse_qs(urlparse(url).query)
            assert url.startswith("https://www.amazon.com/ap/register?")
            assert q["openid.return_to"] == ["https://www.amazon.com/ap/maplanding"]
            assert q["language"] == ["en_IN"]
            assert q["openid.oa2.scope"] == ["device_auth_access offline_access"]
            assert q["openid.oa2.client_id"][0].startswith("device:")
            pend = load_pending()
            chal = base64.urlsafe_b64encode(_h.sha256(pend["code_verifier"].encode()).digest()).rstrip(b"=").decode()
            assert q["openid.oa2.code_challenge"] == [chal]
            raw = (Path(td)/"pending.vault").read_bytes()
            assert pend["code_verifier"].encode() not in raw
            assert oct((Path(td)/"vault.key").stat().st_mode)[-3:] == "600"
            assert oct((Path(td)/"pending.vault").stat().st_mode)[-3:] == "600"
        finally:
            os.environ.pop("ECHO_HOME_CONTROL_STATE", None)


def test_capture_summary_and_builder_write_body():
    import json as _json
    from echo_home_control import routines as R
    from echo_home_control import builder as B
    routines=[{"name":"Morning","status":"ENABLED",
               "triggers":[{"type":"CustomUtterance","payload":{"utterance":"morning","locale":"en-IN"}}],
               "sequence":{"@type":"com.amazon.alexa.behaviors.model.Sequence",
                           "startNode":{"@type":"com.amazon.alexa.behaviors.model.OpaquePayloadOperationNode","type":"Alexa.Speak"}}}]
    summary=R.capture_summary(routines)
    assert summary["count"]==1 and summary["trigger_types"]=={"CustomUtterance":1}
    body=B.build_utterance_routine("Test","home control test",
        [{"kind":"speak","text":"Routine editing works"}],
        {"serial":"S1","type":"ECHO","locale":"en-IN"},"C1")
    trig=_json.loads(body["triggerJson"])
    assert isinstance(trig["payload"], str)  # double-encoded
    assert _json.loads(trig["payload"])["utterance"]=="home control test"
    seq=_json.loads(body["sequenceJson"])
    assert seq["startNode"]["type"]=="Alexa.Speak"
    assert seq["startNode"]["operationPayload"]["textToSpeak"]=="Routine editing works"
    assert "behaviorId" not in body
