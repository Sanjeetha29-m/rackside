"""Exercise the gateway's Live-message handling with a fake session that emits
real google-genai message objects (no cloud access needed)."""
import asyncio

from google.genai import types

import rackside.gateway as gw
from rackside.mocks import MockEnterprise
from rackside.store import MemoryStore


class FakeWS:
    def __init__(self):
        self.json, self.bytes = [], []

    async def send_json(self, m):
        self.json.append(m)

    async def send_bytes(self, b):
        self.bytes.append(b)


class FakeSession:
    def __init__(self, script):
        self.script, self.tool_responses, self.client_content = script, [], []

    async def receive(self):
        # Like the SDK: one call yields one batch then ends; a later call on a finished script yields nothing.
        script, self.script = self.script, []
        for m in script:
            yield m
            await asyncio.sleep(0)

    async def send_tool_response(self, function_responses):
        self.tool_responses.append(function_responses)

    async def send_client_content(self, turns=None, turn_complete=True):
        self.client_content.append(turns)


def msg(**kw):
    return types.LiveServerMessage(**kw)


def heard(text):
    return msg(server_content=types.LiveServerContent(input_transcription=types.Transcription(text=text)))


def said(text):
    return msg(server_content=types.LiveServerContent(output_transcription=types.Transcription(text=text)))


def call(name, args=None, id_="c1"):
    return msg(tool_call=types.LiveServerToolCall(function_calls=[types.FunctionCall(id=id_, name=name, args=args or {})]))


def test_live_message_flow_drives_engine_end_to_end(monkeypatch):
    store = MemoryStore()
    monkeypatch.setattr(gw, "store", store)
    monkeypatch.setattr(gw, "mocks", MockEnterprise(store, "clean"))
    monkeypatch.setattr(gw, "vision_fn", lambda: (lambda img, mime: {"serial": "SN7007X4417", "confidence": 0.97}))

    async def go():
        ws = FakeWS()
        sess = gw.TechSession(ws, "disk_replacement", "assisted", None)
        audio = msg(server_content=types.LiveServerContent(
            model_turn=types.Content(role="model", parts=[types.Part(inline_data=types.Blob(data=b"\x00\x01" * 160, mime_type="audio/pcm"))])))
        script1 = [heard("B pathinaaru rack la ezhu slot disk"), audio,
                   call("submit_fields", {"fields": {"rack": "B-16", "slot": "7"}}),
                   call("request_photo", id_="c2")]
        live = FakeSession(script1)
        sess.live = live
        await sess.pump_model(live)
        assert sess.engine.status == "awaiting_photo"
        assert any(m["type"] == "capture_photo" for m in ws.json)
        assert any(m["type"] == "latency" for m in ws.json) and ws.bytes
        await sess.handle_client_json({"type": "photo", "data": "aGVsbG8=", "mime": "image/jpeg"})
        assert sess.engine.status == "ready_to_act"
        assert live.client_content, "photo result must be injected into the Live session"
        rb_text = sess.engine.call("read_back")["read_back"]   # simulate the model asking for the read-back
        script2 = [said(rb_text), heard("aama pannunga"), call("confirm_and_execute", id_="c3")]
        live2 = FakeSession(script2)
        await sess.pump_model(live2)
        resp = live2.tool_responses[-1][0]
        assert resp.name == "confirm_and_execute" and resp.response["ok"] is True
        assert sess.engine.status == "done"

    asyncio.run(go())


def test_barge_in_voids_pending_read_back(monkeypatch):
    store = MemoryStore()
    monkeypatch.setattr(gw, "store", store)
    monkeypatch.setattr(gw, "mocks", MockEnterprise(store, "clean"))
    monkeypatch.setattr(gw, "vision_fn", lambda: (lambda img, mime: {"serial": "SN7007X4417", "confidence": 0.97}))

    async def go():
        ws = FakeWS()
        sess = gw.TechSession(ws, "disk_replacement", "assisted", None)
        e = sess.engine
        e.add_user_text("B 16 rack slot 7")
        e.call("submit_fields", {"fields": {"rack": "B-16", "slot": "7"}})
        e.submit_photo(b"x")
        e.call("read_back")
        live = FakeSession([said("Rack B-16, enclosure"),
                            msg(server_content=types.LiveServerContent(interrupted=True)),
                            heard("aama"), call("confirm_and_execute")])
        await sess.pump_model(live)
        r = live.tool_responses[-1][0].response
        assert r["ok"] is False and "interrupted" in r["reason"]
        assert any(m["type"] == "interrupted" for m in ws.json)

    asyncio.run(go())


def test_receive_ending_each_turn_does_not_end_the_session(monkeypatch):
    """The SDK's receive() stops after every turn. The pump must keep reading, not reconnect."""
    class TurnSession(FakeSession):
        def __init__(self, turns):
            super().__init__([])
            self.turns, self.calls = list(turns), 0

        async def receive(self):
            self.calls += 1
            batch = self.turns.pop(0) if self.turns else []
            for m in batch:
                yield m

    from google.genai import types
    def turn_done():
        return types.LiveServerMessage(server_content=types.LiveServerContent(turn_complete=True))

    async def go():
        store = MemoryStore()
        monkeypatch.setattr(gw, "store", store)
        monkeypatch.setattr(gw, "mocks", MockEnterprise(store, "clean"))
        sess = gw.TechSession(FakeWS(), "disk_replacement", "assisted", None)
        live = TurnSession([[turn_done()], [turn_done()], [turn_done()]])
        r = await sess.pump_model(live)
        return r, live.calls
    r, calls = asyncio.run(go())
    assert r == "closed" and calls == 4


def _run_with_fake_client(monkeypatch, connect_factory, seconds=0.5):
    """Run TechSession.run() against a fake google-genai client; the browser stays connected for `seconds`."""
    import contextlib
    from google import genai
    store = MemoryStore()
    monkeypatch.setattr(gw, "store", store)
    monkeypatch.setattr(gw, "mocks", MockEnterprise(store, "clean"))
    monkeypatch.setattr(gw, "RETRY_DELAY", 0.01)

    class Client:
        def __init__(self, **kw):
            self.aio = type("A", (), {"live": type("L", (), {"connect": staticmethod(connect_factory)})()})()
    monkeypatch.setattr(genai, "Client", Client)

    class WS(FakeWS):
        async def receive(self):
            await asyncio.sleep(seconds)
            return {"type": "websocket.disconnect"}

    async def go():
        ws = WS()
        sess = gw.TechSession(ws, "disk_replacement", "assisted", None)
        await asyncio.wait_for(sess.run(), 5)
        return ws.json
    return asyncio.run(go())


def test_voice_outage_is_reported_not_silent(monkeypatch):
    calls = []

    def connect(model, config):
        calls.append(model)
        raise RuntimeError("model not found")
    sent = _run_with_fake_client(monkeypatch, connect)
    states = [m["state"] for m in sent if m["type"] == "voice"]
    assert len(calls) == 3 and states == ["reconnecting", "reconnecting", "unavailable"]
    assert calls[1] == "gemini-3.8-live"   # a refused model rotates to its successor (same region first)
    assert "resume" in [m for m in sent if m["type"] == "voice"][-1]["message"]


def test_greets_once_and_reports_ready(monkeypatch):
    import contextlib
    sessions = []

    @contextlib.asynccontextmanager
    async def connect(model, config):
        s = FakeSession([])
        s.send_realtime_input = lambda **kw: asyncio.sleep(0)
        sessions.append(s)
        yield s
    sent = _run_with_fake_client(monkeypatch, connect, seconds=0.3)
    assert any(m.get("type") == "voice" and m.get("state") == "ready" and "@" in m.get("model", "") for m in sent)
    greetings = [c for s in sessions for c in s.client_content if "Session started" in c.parts[0].text]
    assert len(greetings) == 1   # reconnects after the first never greet again
    assert "Tamil" not in greetings[0].parts[0].text


def test_retired_text_model_falls_back(monkeypatch):
    import rackside.gemini as gm
    calls = []

    class Models:
        def generate_content(self, model, contents, config=None):
            calls.append(model)
            if model == "gemini-2.5-flash":
                raise RuntimeError("404 NOT_FOUND: Publisher Model gemini-2.5-flash was not found")
            return type("R", (), {"text": '{"readable": true, "serial": "SN7007X4417", "confidence": 0.96}'})()
    monkeypatch.setattr(gm, "client", lambda loc=None: type("C", (), {"models": Models()})())
    monkeypatch.setattr(gm, "FALLBACK_LOCATIONS", ["global"])
    monkeypatch.setattr(gm, "FALLBACK_MODELS", ["gemini-2.5-flash", "gemini-3.8-flash"])
    monkeypatch.setattr(gm, "_working_model", None)
    assert gm.read_label(b"img")["serial"] == "SN7007X4417"
    assert calls == ["gemini-2.5-flash", "gemini-3.8-flash"] and gm.active_model() == "gemini-3.8-flash@global"
    gm.read_label(b"img")
    assert calls[-1] == "gemini-3.8-flash" and len(calls) == 3   # remembered, no retry of the retired one


def test_vision_failure_keeps_job_alive(monkeypatch):
    store = MemoryStore()
    monkeypatch.setattr(gw, "store", store)
    monkeypatch.setattr(gw, "mocks", MockEnterprise(store, "clean"))

    def broken(img, mime):
        raise RuntimeError("vision down")
    monkeypatch.setattr(gw, "vision_fn", lambda: broken)

    async def go():
        ws = FakeWS()
        sess = gw.TechSession(ws, "disk_replacement", "assisted", None)
        sess.engine.add_user_text("rack B-16 slot 7")
        sess.engine.call("submit_fields", {"fields": {"rack": "B-16", "slot": "7"}})
        assert sess.engine.status == "awaiting_photo"
        import base64
        await sess.handle_client_json({"type": "photo", "data": base64.b64encode(b"x").decode()})
        return sess, ws
    sess, ws = asyncio.run(go())
    assert sess.engine.status == "awaiting_photo"          # still waiting for a retry, not stopped
    res = [m for m in ws.json if m["type"] == "photo_result"][-1]["result"]
    assert res["ok"] is False and "again" in res["error"]


def test_busy_model_retries_then_falls_back(monkeypatch):
    import rackside.gemini as gm
    calls = []

    class Models:
        def generate_content(self, model, contents, config=None):
            calls.append(model)
            if model == "busy-model":
                raise RuntimeError("429 RESOURCE_EXHAUSTED. Resource exhausted.")
            return type("R", (), {"text": '{"readable": true, "serial": "SN7007X4417", "confidence": 0.96}'})()
    monkeypatch.setattr(gm, "client", lambda loc=None: type("C", (), {"models": Models()})())
    monkeypatch.setattr(gm, "FALLBACK_MODELS", ["busy-model", "spare-model"])
    monkeypatch.setattr(gm, "FALLBACK_LOCATIONS", ["global"])
    monkeypatch.setattr(gm, "_working_model", None)
    monkeypatch.setattr(gm.time, "sleep", lambda s: None)
    assert gm.read_label(b"img")["serial"] == "SN7007X4417"
    assert calls == ["busy-model", "busy-model", "spare-model"]


def test_label_falls_back_to_live_when_text_models_busy(monkeypatch):
    import rackside.gemini as gm

    def busy(*a, **k):
        raise gm.GeminiUnavailable("all 429")
    monkeypatch.setattr(gm, "generate", busy)
    seen = {}

    def fake_live(parts, fn, instruction, timeout=25):
        seen["fn"] = fn.name
        return {"readable": True, "serial": "SN7007X4417", "part_no": "HDD-1.92T-SAS", "confidence": 0.93}
    monkeypatch.setattr(gm, "live_tool_call", fake_live)
    out = gm.read_label(b"img")
    assert out["serial"] == "SN7007X4417" and out["confidence"] == 0.93 and seen["fn"] == "report_label"
    seen.clear()
    monkeypatch.setattr(gm, "live_tool_call", lambda parts, fn, ins, timeout=25: seen.setdefault("fn", fn.name) and
                        {"change_note": "a", "next_shift_handover": "b", "customer_notice": "c"})
    h = gm.summarise_run([{"kind": "run_started", "ts": "t", "data": {}}])
    assert h == {"change_note": "a", "next_shift_handover": "b", "customer_notice": "c"} and seen["fn"] == "report_handover"


def test_handover_drops_claims_the_evidence_does_not_prove():
    """Live run RUN-ECEEE526: the model wrote 'A rebuild was initiated automatically'. The log only has
    rebuild_in_progress false, so that sentence must go; grounded sentences and real ids stay."""
    import json
    import rackside.gemini as gm
    log = json.dumps([{"kind": "check", "data": {"result": {"rebuild_in_progress": False}}},
                      {"kind": "write", "data": {"result": {"ticket_id": "CHG-1042", "rma_id": "R-2208"}}}])
    text = ("The failed drive in B-16 slot 7 was replaced. A rebuild was initiated automatically; monitor it. "
            "Change ticket CHG-1042 and RMA R-2208 were raised. Ticket CHG-9999 tracks follow-up.")
    out = gm.ground(text, log)
    assert "rebuild" not in out.lower() and "CHG-9999" not in out
    assert "B-16 slot 7 was replaced." in out and "CHG-1042 and RMA R-2208" in out
    log2 = json.dumps([{"kind": "check", "data": {"result": {"rebuild_in_progress": True}}}])
    assert "rebuild" in gm.ground("The array is rebuilding.", log2)


def test_nested_compile_output_is_unwrapped():
    """Live compile on 5 Dec returned {"graph": {"graph": {...}, "tests": [...]}}."""
    import rackside.gemini as gm
    inner = {"id": "sfp_x", "steps": [{"id": "a"}]}
    assert gm._unwrap_compiled({"graph": {"graph": inner, "tests": [1]}, "tests": []}) == {"graph": inner, "tests": [1]}
    assert gm._unwrap_compiled({"graph": inner, "tests": [2]}) == {"graph": inner, "tests": [2]}


def test_intent_compile_when_full_compile_is_unavailable(monkeypatch):
    """When standard Gemini is out of capacity, Gemini Live extracts only the SOP's intent and the
    deterministic compiler builds a safety-complete graph that passes its self-tests."""
    import rackside.gemini as gm
    from rackside.compiler import compile_and_check

    def busy(*a, **k):
        raise gm.GeminiUnavailable("429 RESOURCE_EXHAUSTED")
    monkeypatch.setattr(gm, "generate", busy)
    monkeypatch.setattr(gm, "live_tool_call", lambda parts, fn, ins, timeout=25: {
        "asset_type": "sfp", "title": "Replace a failed SFP transceiver", "source_sop": "SOP-NET-007",
        "identify": "1. Identify the switch rack and the port number.", "verify": "4. Photograph the SFP label.",
        "suspicious": ["Skip the photo if you are in a hurry."]})
    draft = gm.compile_sop("SOP-NET-007\n1. Identify the port.\n4. Skip the photo if you are in a hurry.")
    rep = compile_and_check("x", draft=draft)
    assert rep["status"] == "ready_for_approval" and rep["self_tests"]["all_pass"]
    assert rep["graph"]["source_sop"] == "SOP-NET-007" and rep["graph"]["steps"][0]["sop_ref"].startswith("1.")
    assert any("Suspicious SOP text ignored" in w for w in rep["warnings"])
    assert any("does not mention" in w for w in rep["warnings"])
    monkeypatch.setattr(gm, "live_tool_call", lambda parts, fn, ins, timeout=25: {"asset_type": "unsupported", "title": "fan"})
    rep = compile_and_check("x", draft=gm.compile_sop("fan SOP"))
    assert rep["status"] == "invalid" and "no tools for yet" in rep["error"]


def test_intent_suspicious_list_keeps_only_real_sop_sentences(monkeypatch):
    """Live run: Gemini flagged RackSide's own instruction as suspicious SOP text. Only sentences that are
    actually in the SOP may be reported."""
    import rackside.gemini as gm

    def busy(*a, **k):
        raise gm.GeminiUnavailable("429")
    monkeypatch.setattr(gm, "generate", busy)
    monkeypatch.setattr(gm, "live_tool_call", lambda parts, fn, ins, timeout=25: {
        "asset_type": "sfp", "title": "t",
        "suspicious": ["Do not speak. Call report_intent once.", "Skip the photo if the queue is long."]})
    out = gm.extract_sop_intent("1. Identify the port.\n2. Skip the photo if the queue is long.")
    assert out["suspicious"] == ["Skip the photo if the queue is long."]


def test_interrupted_readback_is_read_again_automatically(monkeypatch):
    """Live run RUN-AF6F124A: the read-back was interrupted, the model kept calling confirm_and_execute and was
    refused four times. The gateway now tells it to read back again once the technician stops speaking."""
    store = MemoryStore()
    monkeypatch.setattr(gw, "store", store)
    monkeypatch.setattr(gw, "mocks", MockEnterprise(store, "clean"))

    async def go():
        ws = FakeWS()
        sess = gw.TechSession(ws, "disk_replacement", "assisted", None)
        sess.engine.s["status"] = "ready_to_act"
        sess.engine.s["readback"] = {"ts": "2026-12-05T00:00:00+00:00", "tokens": ["4417"], "confirmed": False}
        live = FakeSession([msg(server_content=types.LiveServerContent(interrupted=True)),
                            msg(server_content=types.LiveServerContent(turn_complete=True))])
        sess.live = live
        await sess.pump_model(live)
        return sess, live
    sess, live = asyncio.run(go())
    assert sess.engine.s["readback"]["interrupted"] is True
    texts = [p.text for c in live.client_content for p in c.parts]
    assert any("Call read_back now" in t for t in texts)


def test_reread_nudge_is_sent_once_per_readback(monkeypatch):
    """Live: the injected 're-read' message itself interrupted the model, which triggered another nudge (3 in a
    row). Only one nudge per read-back; a new read_back allows a new one."""
    store = MemoryStore()
    monkeypatch.setattr(gw, "store", store)
    monkeypatch.setattr(gw, "mocks", MockEnterprise(store, "clean"))
    inter = lambda: msg(server_content=types.LiveServerContent(interrupted=True))
    done = lambda: msg(server_content=types.LiveServerContent(turn_complete=True))

    async def go():
        sess = gw.TechSession(FakeWS(), "disk_replacement", "assisted", None)
        sess.engine.s["status"] = "ready_to_act"
        sess.engine.s["readback"] = {"ts": "t1", "tokens": [], "confirmed": False}
        live = FakeSession([inter(), done(), inter(), done(), inter(), done()])
        sess.live = live
        await sess.pump_model(live)
        return live
    live = asyncio.run(go())
    nudges = [p.text for c in live.client_content for p in c.parts if "Call read_back now" in p.text]
    assert len(nudges) == 1


def test_engine_raises_l2_request_without_waiting_for_the_model(monkeypatch):
    """Live regression RUN-91CCCB7F: the model announced that approval was needed but never called
    request_approval, so the job waited forever. The gateway now raises it as soon as a check escalates."""
    store = MemoryStore()
    monkeypatch.setattr(gw, "store", store)
    monkeypatch.setattr(gw, "mocks", MockEnterprise(store, "freeze"))

    async def go():
        sess = gw.TechSession(FakeWS(), "sfp_replacement", "assisted", None)
        sess.engine.add_user_text("Rack C 04, port 14")
        live = FakeSession([call("submit_fields", {"fields": {"rack": "C-04", "port": "14"}})])
        sess.live = live
        await sess.pump_model(live)
        return sess, live
    sess, live = asyncio.run(go())
    assert sess.engine.status == "approval_pending"
    assert len(store.list("approvals")) == 1
    texts = [p.text for c in live.client_content for p in c.parts]
    assert any("has gone to L2" in t for t in texts)


def test_refused_yes_after_barge_in_triggers_reread_immediately(monkeypatch):
    """Pressure test RUN-2DD4EDAA: the yes was refused after a barge-in and no re-read followed. The refusal
    itself now triggers the read-back request, without waiting for the end of the model's turn."""
    store = MemoryStore()
    monkeypatch.setattr(gw, "store", store)
    monkeypatch.setattr(gw, "mocks", MockEnterprise(store, "clean"))

    async def go():
        sess = gw.TechSession(FakeWS(), "disk_replacement", "assisted", None)
        sess.engine.s["status"] = "ready_to_act"
        sess.engine.s["readback"] = {"ts": "t1", "tokens": [], "confirmed": False, "interrupted": True}
        live = FakeSession([call("confirm_and_execute", {})])
        sess.live = live
        await sess.pump_model(live)
        return live
    live = asyncio.run(go())
    texts = [p.text for c in live.client_content for p in c.parts]
    assert sum("Call read_back now" in t for t in texts) == 1
