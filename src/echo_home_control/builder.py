"""Generic routine builder + template-clone helpers (

Speak/utterance shape is live-verified. Schedule/music/
volume/weather node shapes are constructed from the captured
operation catalogue captured from real routines and are NOT live-verified yet:
prefer template-clone helpers, which mutate a captured routine
payload in place and keep every unknown field Amazon sent us.
All builders validate locally and run the dangerous-action check.
"""
from __future__ import annotations
import copy, json, re
from typing import Any

from .core import clean_text, validate_routine, Blocked

DAYS = ("MO", "TU", "WE", "TH", "FR", "SA", "SU")
_STRIP_KEYS = ("automationId", "id", "creationTime", "lastUpdatedTime",
               "creationTimeEpochMillis", "lastUpdatedTimeEpochMillis",
               "lastTriggerTime", "source", "isDeleted", "identifiers",
               "groupId", "clientAlias", "owner", "behaviorId")


def _check_name(name):
    if not isinstance(name, str) or not name.strip() or len(name) > 128:
        raise ValueError("routine name 1-128 chars required")
    return name.strip()


def _device_fields(device, customer_id):
    if not device.get("serial"):
        raise ValueError("device serial required (from vault allowlist)")
    return {"deviceType": device.get("type") or device.get("deviceType"),
            "deviceSerialNumber": device["serial"],
            "locale": device.get("locale") or "en-IN",
            "customerId": customer_id}


def utterance_trigger(utterance, device, customer_id, marketplace_id=None):
    u = clean_text(utterance).lower()
    if "alexa" in u or "echo" in u:
        raise ValueError("utterance must not contain wake word (Amazon rejects it)")
    payload = {"@type": "com.amazon.alexa.behaviors.model.CustomUtteranceTriggerPayload",
               "locale": device.get("locale") or "en-IN",
               "utterance": u, "utterances": [u],
               "customerId": customer_id, "person": None}
    if marketplace_id:
        payload["marketplaceId"] = marketplace_id
    return {"@type": "com.amazon.alexa.behaviors.model.Trigger", "id": None,
            "skillId": None, "type": "CustomUtterance",
            "payload": json.dumps(payload)}


def schedule_trigger(time_hhmm, days=None, timezone="Asia/Kolkata"):
    """AbsoluteTimeSchedule trigger. Shape from captured catalogue;
    not live-verified — template-clone a schedule routine if possible."""
    m = re.fullmatch(r"([01]\d|2[0-3]):([0-5]\d)", time_hhmm or "")
    if not m:
        raise ValueError("schedule time must be HH:MM 24h")
    days = list(days or DAYS)
    if not days or any(d not in DAYS for d in days):
        raise ValueError(f"days must be subset of {DAYS}")
    payload = {"@type": "com.amazon.alexa.behaviors.model.AbsoluteTimeScheduleTriggerPayload",
               "schedule": {"time": f"{m.group(1)}:{m.group(2)}:00",
                            "timeZoneId": timezone,
                            "recurrence": {"byDay": days, "freq": "WEEKLY"}}}
    return {"@type": "com.amazon.alexa.behaviors.model.Trigger", "id": None,
            "skillId": None, "type": "AbsoluteTimeSchedule",
            "payload": json.dumps(payload)}


def _node(op_type, payload, skill_id=None):
    return {"@type": "com.amazon.alexa.behaviors.model.OpaquePayloadOperationNode",
            "type": op_type, "skillId": skill_id,
            "operationPayload": payload, "context": None}


def speak_action(text, device, customer_id):
    op = {**_device_fields(device, customer_id), "textToSpeak": clean_text(text)}
    return _node("Alexa.Speak", op)


def volume_action(volume, device, customer_id):
    if not isinstance(volume, int) or not 0 <= volume <= 100:
        raise ValueError("volume 0-100")
    op = {**_device_fields(device, customer_id), "volume": volume}
    return _node("Alexa.DeviceControls.Volume", op)


def music_action(phrase, device, customer_id):
    phrase = clean_text(phrase)
    op = {**_device_fields(device, customer_id), "searchPhrase": phrase}
    return _node("Alexa.Music.PlaySearchPhrase", op)


def weather_action(device, customer_id):
    return _node("Alexa.Weather.Play", _device_fields(device, customer_id))


def wait_action(seconds):
    if not isinstance(seconds, int) or not 1 <= seconds <= 3600:
        raise ValueError("wait seconds 1-3600")
    return {"@type": "com.amazon.alexa.behaviors.model.WaitNode",
            "type": "Alexa.Wait", "waitTimeInSeconds": seconds}


ACTION_BUILDERS = {"speak": speak_action, "volume": volume_action,
                   "music": music_action, "weather": weather_action,
                   "wait": wait_action}


def build_actions(specs, device, customer_id):
    """specs: [{'kind':'speak','text':..},{'kind':'volume','volume':30},
    {'kind':'music','phrase':..},{'kind':'weather'},{'kind':'wait','seconds':5}]"""
    if not specs or len(specs) > 20:
        raise ValueError("1-20 actions required")
    nodes = []
    for s in specs:
        kind = s.get("kind")
        if kind == "speak":
            nodes.append(speak_action(s.get("text", ""), device, customer_id))
        elif kind == "volume":
            nodes.append(volume_action(s.get("volume"), device, customer_id))
        elif kind == "music":
            nodes.append(music_action(s.get("phrase", ""), device, customer_id))
        elif kind == "weather":
            nodes.append(weather_action(device, customer_id))
        elif kind == "wait":
            nodes.append(wait_action(s.get("seconds")))
        else:
            raise ValueError(f"unknown action kind: {kind}")
    if len(nodes) == 1:
        return nodes[0]
    return {"@type": "com.amazon.alexa.behaviors.model.SerialNode",
            "nodesToExecute": nodes}


def build_write_body(name, trigger, actions, device, customer_id,
                     behavior_id=None, approve_dangerous=False):
    """Flat behaviors write body (verified envelope)."""
    name = _check_name(name)
    start = build_actions(actions, device, customer_id)
    sequence = {"@type": "com.amazon.alexa.behaviors.model.Sequence",
                "startNode": start}
    trig_type = trigger.get("type") if isinstance(trigger, dict) else None
    validate_routine({"name": name, "triggers": [{"type": trig_type}],
                      "sequence": sequence}, approve_dangerous)
    body = {"name": name, "status": "ENABLED",
            "triggerJson": json.dumps(trigger),
            "triggerJsonList": [json.dumps(trigger)],
            "sequenceJson": json.dumps(sequence)}
    if behavior_id:
        body["behaviorId"] = behavior_id
    if len(json.dumps(body).encode()) > 65536:
        raise ValueError("routine write body too large")
    return body


def build_utterance_routine(name, utterance, actions, device, customer_id, **kw):
    return build_write_body(name, utterance_trigger(utterance, device, customer_id),
                            actions, device, customer_id, **kw)


def build_schedule_routine(name, time_hhmm, actions, device, customer_id,
                           days=None, timezone="Asia/Kolkata", **kw):
    return build_write_body(name, schedule_trigger(time_hhmm, days, timezone),
                            actions, device, customer_id, **kw)


# --- Template clone: safest path, keeps unknown Amazon fields ---

def _mutate(obj, fn):
    if isinstance(obj, dict):
        fn(obj)
        for v in obj.values():
            _mutate(v, fn)
    elif isinstance(obj, list):
        for v in obj:
            _mutate(v, fn)


def clone_template(template, name, utterance=None, speak_text=None,
                   volume=None, music_phrase=None, approve_dangerous=False):
    """Clone a captured routine (read shape), rename, optionally swap
    utterance / speak text / volume / music phrase wherever present.
    Returns read-shape payload; convert with read_to_write_body()."""
    if not isinstance(template, dict):
        raise ValueError("template routine object required")
    payload = copy.deepcopy(template)
    for k in _STRIP_KEYS:
        payload.pop(k, None)
    payload["name"] = _check_name(name)
    payload["status"] = "ENABLED"
    if utterance is not None:
        u = clean_text(utterance).lower()
        if "alexa" in u or "echo" in u:
            raise ValueError("utterance must not contain wake word")
        found = False
        for t in payload.get("triggers") or []:
            if isinstance(t, dict) and t.get("type") == "CustomUtterance":
                p = t.get("payload")
                if isinstance(p, str):
                    p = json.loads(p)
                if isinstance(p, dict):
                    p["utterance"] = u
                    p["utterances"] = [u]
                    t["payload"] = p
                    found = True
        if not found:
            raise ValueError("template has no CustomUtterance trigger to clone")
    def swap(d):
        op = d.get("operationPayload")
        if isinstance(op, dict):
            if speak_text is not None and "textToSpeak" in op:
                op["textToSpeak"] = clean_text(speak_text)
            if volume is not None and "volume" in op:
                if not isinstance(volume, int) or not 0 <= volume <= 100:
                    raise ValueError("volume 0-100")
                op["volume"] = volume
            if music_phrase is not None and "searchPhrase" in op:
                op["searchPhrase"] = clean_text(music_phrase)
    _mutate(payload.get("sequence"), swap)
    return validate_routine(payload, approve_dangerous)


def read_to_write_body(payload, behavior_id=None, approve_dangerous=False):
    """Convert read-shape routine to flat write body, preserving
    trigger/sequence objects as captured (payloads double-encoded)."""
    validate_routine(payload, approve_dangerous)
    triggers = []
    for t in payload.get("triggers") or []:
        trig = copy.deepcopy(t)
        trig.setdefault("@type", "com.amazon.alexa.behaviors.model.Trigger")
        trig.setdefault("id", None)
        trig.setdefault("skillId", None)
        if isinstance(trig.get("payload"), dict):
            trig["payload"] = json.dumps(trig["payload"])
        triggers.append(trig)
    if not triggers:
        raise ValueError("routine has no triggers")
    sequence = copy.deepcopy(payload.get("sequence") or {})
    sequence.setdefault("@type", "com.amazon.alexa.behaviors.model.Sequence")
    body = {"name": payload["name"], "status": payload.get("status") or "ENABLED",
            "triggerJson": json.dumps(triggers[0]),
            "triggerJsonList": [json.dumps(t) for t in triggers],
            "sequenceJson": json.dumps(sequence)}
    if behavior_id:
        body["behaviorId"] = behavior_id
    if len(json.dumps(body).encode()) > 65536:
        raise ValueError("routine write body too large")
    return body
