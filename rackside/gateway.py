"""RackSide gateway: FastAPI app on Cloud Run.

  /              technician page (mic, photo, transcript)
  /console       operations console (action timeline, latency, evidence)
  /approve       L2 approval page
  /ws/tech       technician audio <-> Gemini Live, tool calls -> engine
  /ws/console    live event stream for the console
"""
from __future__ import annotations

import asyncio
import base64
import json
import logging
import os
import time
from pathlib import Path

from fastapi import Body, FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from .engine import Engine, verify_chain
from .graph import GRAPH_DIR, GraphError, graph_hash, list_graphs, load_signed, sign, validate, verify_signature
from .mocks import SCENARIOS, MockEnterprise
from .store import default_store

log = logging.getLogger("rackside")
logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO"))

NO_CACHE = {"Cache-Control": "no-cache"}  # pages always revalidate, so a redeploy is picked up on reload
LIVE_MODEL = os.environ.get("LIVE_MODEL", "gemini-live-2.5-flash-native-audio")
LIVE_LOCATION = os.environ.get("LIVE_LOCATION", os.environ.get("GOOGLE_CLOUD_LOCATION", "us-central1"))
# gemini-live-2.5-flash-native-audio retires 13 Dec 2026; if it stops connecting, move to its successor.
LIVE_CANDIDATES = list(dict.fromkeys([(LIVE_MODEL, LIVE_LOCATION), ("gemini-3.8-live", LIVE_LOCATION),
                                      ("gemini-3.8-live", "global")]))
_live_pick = 0
STATIC = Path(__file__).parent / "static"

app = FastAPI(title="RackSide")
app.mount("/static", StaticFiles(directory=STATIC), name="static")

DEMO_TOKEN = os.environ.get("DEMO_TOKEN")  # set on Cloud Run so the public URL is not open to everyone


@app.middleware("http")
async def require_token(request, call_next):
    if request.url.path.startswith("/static"):
        resp = await call_next(request)
        resp.headers["Cache-Control"] = "no-cache"  # scripts revalidate too, so a redeploy is never half-applied
        return resp
    if not DEMO_TOKEN or request.url.path in ("/healthz", "/favicon.ico", "/favicon.svg"):
        return await call_next(request)
    q = request.query_params.get("token")
    if q == DEMO_TOKEN or request.cookies.get("rs_token") == DEMO_TOKEN:
        resp = await call_next(request)
        if q == DEMO_TOKEN:
            resp.set_cookie("rs_token", DEMO_TOKEN, httponly=True, secure=True, samesite="strict")
        return resp
    return JSONResponse({"error": "add ?token=... to the URL"}, 401)


def ws_allowed(ws: WebSocket) -> bool:
    return not DEMO_TOKEN or ws.query_params.get("token") == DEMO_TOKEN or ws.cookies.get("rs_token") == DEMO_TOKEN
store = default_store()
mocks = MockEnterprise(store, os.environ.get("SCENARIO", "freeze"))
consoles: set[WebSocket] = set()
sessions: dict[str, "TechSession"] = {}


# ------------------------------------------------------------------ procedures (files + published in store)
def load_graph(graph_id: str) -> dict:
    """A procedure published from the console (stored, signed) overrides the shipped file."""
    doc = store.get("procedures", graph_id)
    if doc:
        verify_signature(doc["graph"], doc["sig"])
        validate(doc["graph"])
        return doc["graph"]
    return load_signed(graph_id)


def graph_tests(graph_id: str) -> list:
    doc = store.get("procedures", graph_id)
    if doc:
        return doc.get("tests", [])
    p = GRAPH_DIR / f"{graph_id}.tests.json"
    return json.loads(p.read_text()) if p.exists() else []


def procedures() -> list[dict]:
    out = {}
    for g in list_graphs():
        sig_p = GRAPH_DIR / f"{g['id']}.sig.json"
        sig = json.loads(sig_p.read_text()) if sig_p.exists() else {}
        graph = json.loads((GRAPH_DIR / f"{g['id']}.json").read_text())
        out[g["id"]] = {"id": g["id"], "title": g["title"], "version": g["version"], "source_sop": graph.get("source_sop"),
                        "status": "approved" if g["signed"] else "unsigned", "approved_by": sig.get("approver")}
    for gid, doc in store.list("procedures").items():
        g = doc["graph"]
        out[gid] = {"id": gid, "title": g["title"], "version": g["version"], "source_sop": g.get("source_sop"),
                    "status": "approved", "approved_by": doc["sig"]["approver"]}
    return sorted(out.values(), key=lambda x: x["id"])


DEFAULT_SETTINGS = {"default_mode": "assisted", "photo_confidence": 0.8, "require_spoken_readback": True}


def settings() -> dict:
    return {**DEFAULT_SETTINGS, **(store.get("settings", "app") or {})}


def vision_fn():
    if os.environ.get("VISION_STUB"):  # offline demo: trust a fixed read
        return lambda img, mime: {"serial": os.environ["VISION_STUB"], "confidence": 0.99, "readable": True}
    from .gemini import read_label
    return read_label


async def broadcast(msg: dict):
    dead = []
    for ws in list(consoles):
        try:
            await ws.send_json(msg)
        except Exception:
            dead.append(ws)
    for ws in dead:
        consoles.discard(ws)


# ------------------------------------------------------------------ pages & REST
@app.get("/")
def tech_page():
    return FileResponse(STATIC / "index.html", headers=NO_CACHE)


@app.get("/console")
def console_page():
    return FileResponse(STATIC / "console.html", headers=NO_CACHE)


@app.get("/approve")
def approve_page():
    return FileResponse(STATIC / "approve.html", headers=NO_CACHE)


@app.get("/api/graphs")
def graphs():
    return list_graphs()


@app.get("/api/scenarios")
def scenarios():
    return {"current": mocks.state.get("scenario"), "available": SCENARIOS}


@app.post("/api/scenario")
def set_scenario(body: dict = Body(...)):
    return mocks.reset(body["scenario"])


@app.get("/api/approvals")
def approvals(status: str = "pending"):
    out = []
    for a in store.list("approvals").values():
        if a["status"] != status:
            continue
        run = store.get("runs", a["run_id"]) or {}
        if status == "pending" and run.get("status") not in ("approval_pending", "awaiting_approval"):
            continue  # the job was stopped or finished: nothing left for L2 to decide
        ctx = run.get("ctx", {})
        asset = ctx.get("asset", {})
        log = ctx.get("_check_log", {})
        try:
            order = [st["id"] for st in load_graph(run["graph_id"])["steps"]]
        except Exception:
            order = list(log)
        checks = [{"step": k, **log[k], "detail": log[k].get("reason") or ""} for k in order if k in log]
        out.append({**a, "asset": {k: asset.get(k) for k in ("asset_id", "rack", "enclosure", "slot", "serial", "array_id", "switch_id")},
                    "checks": checks, "connected": a["run_id"] in sessions})
    return sorted(out, key=lambda x: x["requested_at"])


@app.post("/api/approvals/{approval_id}")
async def decide(approval_id: str, body: dict = Body(...)):
    rec = store.get("approvals", approval_id)
    if not rec:
        return JSONResponse({"ok": False, "reason": "unknown approval"}, 404)
    sess = sessions.get(rec["run_id"])
    if body.get("decision") not in ("approved", "rejected"):
        return JSONResponse({"ok": False, "reason": "decision must be approved or rejected"}, 400)
    approver = (body.get("approver") or "").strip()
    if not approver:
        return JSONResponse({"ok": False, "reason": "enter your name before deciding"}, 400)
    if not sess:  # technician offline: decide on the saved run; it resumes from here when they reconnect
        run = store.get("runs", rec["run_id"])
        g = load_graph(run["graph_id"])
        eng = Engine(store, mocks, g, graph_hash(g), run_id=rec["run_id"])
        return eng.resolve_approval(approval_id, body["decision"], approver, body.get("note"))
    res = sess.engine.resolve_approval(approval_id, body["decision"], approver, body.get("note"))
    await sess.engine_event_to_model(
        f"Approval {approval_id} was {body['decision']} by {approver}. "
        f"Engine status: {sess.engine.status}. Next: {sess.engine.next_instruction()}")
    await sess.push_state()
    return res


@app.get("/api/runs/{run_id}/evidence")
def evidence(run_id: str, download: bool = False):
    run = store.get("runs", run_id)
    if not run:
        return JSONResponse({"error": "unknown run"}, 404)
    ev = store.items("evidence", run_id)
    doc = {"run": {k: run.get(k) for k in ("run_id", "graph_id", "graph_version", "graph_hash", "mode", "status",
                                             "block_reason", "created_at")},
           "verification": verify_chain(ev, run["graph_hash"]), "entries": ev}
    if download:
        return JSONResponse(doc, headers={"Content-Disposition": f'attachment; filename="{run_id}-evidence.json"'})
    return doc


@app.post("/api/runs/{run_id}/summary")
def summary(run_id: str):
    from .gemini import summarise_run
    entries = store.items("evidence", run_id)
    if not entries:
        return JSONResponse({"error": "unknown run"}, 404)
    try:
        return summarise_run(entries)
    except Exception as e:
        log.warning("summary failed: %r", e)
        return JSONResponse({"error": f"Could not generate handover outputs: {str(e)[:300]}"}, 502)


def _run_summary(run: dict) -> dict:
    ctx = run.get("ctx", {})
    a = ctx.get("asset", {})
    try:
        title = load_graph(run["graph_id"])["title"]
    except Exception:
        title = run["graph_id"]
    loc = "  ".join(str(x) for x in (a.get("array_id") or a.get("switch_id"), a.get("rack"), a.get("slot")) if x)
    if not loc:
        f = ctx.get("fields", {})
        loc = "  ".join(str(v) for v in f.values())
    try:
        g = load_graph(run["graph_id"])
        total = len(g["steps"])
    except Exception:
        total = 0
    return {"run_id": run["run_id"], "graph_id": run["graph_id"], "title": title, "mode": run["mode"],
            "status": run["status"], "step_index": run["step_index"], "steps_total": total, "location": loc,
            "block_reason": run.get("block_reason"), "block_check": run.get("block_check"),
            "created_at": run["created_at"], "connected": run["run_id"] in sessions}


@app.get("/api/runs")
def runs(limit: int = 50):
    items = [_run_summary(r) for r in store.list("runs").values() if not r.get("archived")]
    return sorted(items, key=lambda x: x["created_at"], reverse=True)[:limit]


@app.get("/api/runs/{run_id}")
def run_detail(run_id: str):
    run = store.get("runs", run_id)
    if not run:
        return JSONResponse({"error": "unknown run"}, 404)
    g = load_graph(run["graph_id"])
    eng = Engine(store, mocks, g, graph_hash(g), run_id=run_id) if run["graph_hash"] == graph_hash(g) else None
    return {**_run_summary(run), "view": eng.view() if eng else None}


@app.get("/api/overview")
def overview():
    import datetime as _dt
    today = _dt.datetime.now(_dt.timezone.utc).date().isoformat()
    items = [_run_summary(r) for r in store.list("runs").values()
             if r["created_at"][:10] == today and not r.get("archived")]
    stops = [x for x in items if x["status"] in ("blocked", "verification_failed") and x["block_check"] not in ("technician", "human")]
    return {"date": today, "jobs": len(items),
            "done": sum(x["status"] == "done" for x in items),
            "safety_stops": len(stops),
            "waiting_for_l2": sum(x["status"] == "approval_pending" for x in items),
            "stops": sorted(stops, key=lambda x: x["created_at"], reverse=True),
            "runs": sorted(items, key=lambda x: x["created_at"], reverse=True)}


FAULT_GRAPH = {"drive": ("disk_replacement", "Failed disk"), "psu": ("psu_replacement", "Power supply failed"),
               "sfp": ("sfp_replacement", "SFP no light")}


@app.get("/api/faults")
def faults():
    st = mocks.state
    out = []
    for a in st["assets"].values():
        code = None
        if a["type"] == "drive":
            code = st["arrays"][a["array_id"]]["failed"].get(a["slot"])
        elif a["type"] == "psu":
            arr = st["arrays"][a["array_id"]]
            code = arr.get("psu_failure") if arr["psu"].get(a["slot"]) == "failed" else None
        elif a["type"] == "sfp":
            p = st["switches"][a["switch_id"]]["ports"].get(a["slot"])
            code = p.get("failure") if p and p.get("state") != "up" else None
        if code and a.get("component_state") != "replaced":
            gid, title = FAULT_GRAPH[a["type"]]
            out.append({"asset_id": a["asset_id"], "title": title, "graph_id": gid, "code": code,
                        "location": "  ".join(str(x) for x in (a.get("array_id") or a.get("switch_id"), a["rack"],
                                                                 ("port " + a["slot"]) if a["type"] == "sfp" else
                                                                 a["slot"] if a["type"] == "psu" else "slot " + a["slot"])),
                        "severity": "critical" if a["type"] == "drive" else "high"})
    return sorted(out, key=lambda x: (x["severity"] != "critical", x["title"]))


# ------------------------------------------------------------------ SOP library
@app.get("/api/sops")
def sops():
    drafts = [{"draft_id": k, "title": (d.get("graph") or {}).get("title"), "status": d["status"],
               "source": d.get("source"), "self_tests": d.get("self_tests", {}), "created_at": d.get("created_at")}
              for k, d in store.list("drafts").items() if d["status"] != "published"]
    return {"procedures": procedures(), "drafts": sorted(drafts, key=lambda x: x["created_at"] or "", reverse=True)}


@app.post("/api/sops/{graph_id}/test")
def sop_test(graph_id: str):
    from .compiler import run_tests, safety_lint
    g = load_graph(graph_id)
    return {"lint": safety_lint(g), **run_tests(g, graph_tests(graph_id))}


@app.post("/api/sops/compile")
async def sop_compile(body: dict = Body(...)):
    """Start a compile job and return its draft id at once; the console polls the draft for the result.
    Compiling can take minutes when Gemini capacity is tight, so it never rides on one HTTP request."""
    import datetime as _dt
    import uuid as _uuid
    text = (body.get("sop") or "").strip()
    if len(text) < 40:
        return JSONResponse({"error": "paste the full SOP text (numbered steps)"}, 400)
    draft_id = f"DRAFT-{_uuid.uuid4().hex[:6].upper()}"
    base = {"source": body.get("name") or "pasted SOP", "created_at": _dt.datetime.now(_dt.timezone.utc).isoformat()}
    store.put("drafts", draft_id, {**base, "status": "compiling"})
    asyncio.get_running_loop().run_in_executor(None, _compile_job, draft_id, text, base)
    return {"draft_id": draft_id, "status": "compiling"}


def _compile_job(draft_id: str, text: str, base: dict):
    from .compiler import compile_and_check
    t0 = time.perf_counter()
    try:
        report = compile_and_check(text, example=(load_graph("disk_replacement"), graph_tests("disk_replacement")))
    except Exception as e:
        log.warning("compile failed: %r", e)
        msg = str(e) or type(e).__name__
        if isinstance(e, (TimeoutError, asyncio.TimeoutError)):
            msg = "Gemini did not answer in time"
        report = {"status": "failed", "error": f"Could not compile: {msg[:400]}"}
    report["compile_seconds"] = round(time.perf_counter() - t0, 1)
    store.put("drafts", draft_id, {**base, **report})


@app.get("/api/sops/drafts/{draft_id}")
def sop_draft(draft_id: str):
    d = store.get("drafts", draft_id)
    return d or JSONResponse({"error": "unknown draft"}, 404)


@app.post("/api/sops/drafts/{draft_id}/test")
def sop_draft_test(draft_id: str):
    from .compiler import run_tests, safety_lint
    d = store.get("drafts", draft_id)
    if not d:
        return JSONResponse({"error": "unknown draft"}, 404)
    d["safety_violations"] = safety_lint(d["graph"])
    d["self_tests"] = run_tests(d["graph"], d.get("tests", []))
    d["status"] = "unsafe" if d["safety_violations"] else ("ready_for_approval" if d["self_tests"]["all_pass"] else "tests_failed")
    store.put("drafts", draft_id, d)
    return d


@app.post("/api/sops/drafts/{draft_id}/publish")
def sop_publish(draft_id: str, body: dict = Body(...)):
    d = store.get("drafts", draft_id)
    if not d:
        return JSONResponse({"error": "unknown draft"}, 404)
    approver = (body.get("approver") or "").strip()
    if not approver:
        return JSONResponse({"error": "enter the approver's name"}, 400)
    if d["status"] != "ready_for_approval":
        return JSONResponse({"error": f"cannot publish a draft that is {d['status']}: every self-test must pass"}, 409)
    g = d["graph"]
    try:
        current = load_graph(g["id"])
        g["version"] = int(current.get("version", 1)) + 1
    except Exception:
        pass
    sig = sign(g, approver)
    store.put("procedures", g["id"], {"graph": g, "sig": sig, "tests": d.get("tests", [])})
    d["status"] = "published"
    store.put("drafts", draft_id, d)
    return {"ok": True, "graph_id": g["id"], "version": g["version"], "graph_hash": sig["graph_hash"]}


@app.get("/api/diag/models")
def diag_models():
    from .gemini import probe
    return probe()


@app.get("/api/diag/live")
async def diag_live():
    """Open each voice model with RackSide's real tools and instructions, send one turn, time the first reply."""
    from google import genai
    from google.genai import types
    from .live_tools import SYSTEM_INSTRUCTION, TOOLS
    out = []
    for i, (model, loc) in enumerate(LIVE_CANDIDATES):
        t0 = time.perf_counter()
        try:
            client = genai.Client(vertexai=True, project=os.environ.get("GOOGLE_CLOUD_PROJECT"), location=loc)
            cfg = types.LiveConnectConfig(response_modalities=["AUDIO"], system_instruction=SYSTEM_INSTRUCTION,
                                          tools=TOOLS, output_audio_transcription=types.AudioTranscriptionConfig())

            async def one():
                async with client.aio.live.connect(model=model, config=cfg) as s:
                    await s.send_client_content(turns=types_text("Say: RackSide ready."), turn_complete=True)
                    said, audio = "", 0
                    async for m in s.receive():
                        sc = m.server_content
                        if sc and sc.output_transcription and sc.output_transcription.text:
                            said += sc.output_transcription.text
                        if m.data:
                            audio += len(m.data)
                        if m.tool_call:
                            said += f"[tool {m.tool_call.function_calls[0].name}]"
                    return said, audio
            said, audio = await asyncio.wait_for(one(), 20)
            out.append({"index": i, "model": model, "location": loc, "ok": audio > 0 or bool(said),
                        "said": said[:80], "audio_bytes": audio, "ms": round((time.perf_counter() - t0) * 1000),
                        "active": i == _live_pick % len(LIVE_CANDIDATES)})
        except Exception as e:
            out.append({"index": i, "model": model, "location": loc, "ok": False, "error": str(e)[:200]})
    return out


@app.post("/api/diag/vision")
async def diag_vision(request: Request):
    """Run the real label reader on an uploaded image (raw bytes body) and return the result or the error."""
    from .gemini import read_label
    body = await request.body()
    try:
        t0 = time.perf_counter()
        read = await asyncio.to_thread(read_label, body, request.headers.get("content-type", "image/jpeg"),
                                       request.query_params.get("via"))
        return {"ok": True, "read": read, "ms": round((time.perf_counter() - t0) * 1000)}
    except Exception as e:
        return JSONResponse({"ok": False, "error": str(e)[:1500]}, 502)


# ------------------------------------------------------------------ settings
@app.get("/api/settings")
def get_settings():
    from .gemini import active_model
    return {**settings(), "scenario": mocks.state.get("scenario"), "scenarios": SCENARIOS,
            "live_model": LIVE_CANDIDATES[_live_pick % len(LIVE_CANDIDATES)][0],
            "live_location": LIVE_CANDIDATES[_live_pick % len(LIVE_CANDIDATES)][1], "text_model": active_model(),
            "store": os.environ.get("STORE", "json")}


@app.post("/api/settings")
def put_settings(body: dict = Body(...)):
    cur = settings()
    if body.get("default_mode") in ("assisted", "supervised", "shadow"):
        cur["default_mode"] = body["default_mode"]
    if "photo_confidence" in body:
        v = float(body["photo_confidence"])
        if not 0.5 <= v <= 0.99:
            return JSONResponse({"error": "photo match threshold must be between 0.5 and 0.99"}, 400)
        cur["photo_confidence"] = v
    if "require_spoken_readback" in body:
        cur["require_spoken_readback"] = bool(body["require_spoken_readback"])
    store.put("settings", "app", cur)
    if body.get("scenario"):
        mocks.reset(body["scenario"])
    if body.get("clean_demo"):
        start_clean_demo()
    return get_settings()


def start_clean_demo() -> dict:
    """Archive every job (hidden from screens, kept in the store with its evidence for audit), withdraw
    pending approvals, end live sessions, and restore all faults."""
    archived = 0
    for run_id, r in store.list("runs").items():
        if not r.get("archived"):
            store.put("runs", run_id, {**r, "archived": True})
            archived += 1
    for apr_id, a in store.list("approvals").items():
        if a.get("status") == "pending":
            store.put("approvals", apr_id, {**a, "status": "withdrawn"})
    for sess in list(sessions.values()):
        sess.closed = True
    sessions.clear()
    mocks.reset(mocks.state.get("scenario") or os.environ.get("SCENARIO", "freeze"))
    return {"archived": archived}


@app.post("/api/demo/reset")
def demo_reset():
    return {"ok": True, **start_clean_demo(), "faults": len(faults())}


RETRY_DELAY = 1.5

FAVICON = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 22 22"><rect x="2" y="2" width="18" height="18" rx="4" '
           'fill="#E0661A"/><line x1="6" y1="8" x2="16" y2="8" stroke="#1A0B05" stroke-width="1.6"/>'
           '<line x1="6" y1="14" x2="16" y2="14" stroke="#1A0B05" stroke-width="1.6"/></svg>')


@app.on_event("startup")
async def _warm_gemini():
    if os.environ.get("GOOGLE_CLOUD_PROJECT") and not os.environ.get("VISION_STUB"):
        async def run():
            from .gemini import warmup
            log.info("gemini warmup: %s", await asyncio.to_thread(warmup))
        asyncio.get_event_loop().create_task(run())


@app.get("/favicon.ico")
@app.get("/favicon.svg")
def favicon():
    return Response(FAVICON, media_type="image/svg+xml", headers={"cache-control": "public, max-age=86400"})


@app.get("/healthz")
def healthz():
    return {"ok": True}


# ------------------------------------------------------------------ console stream
@app.websocket("/ws/console")
async def console_ws(ws: WebSocket):
    if not ws_allowed(ws):
        await ws.close(code=4401)
        return
    await ws.accept()
    consoles.add(ws)
    try:
        while True:
            await ws.receive_text()
    except WebSocketDisconnect:
        consoles.discard(ws)


# ------------------------------------------------------------------ technician session
class TechSession:
    def __init__(self, ws: WebSocket, graph_id: str, mode: str | None, run_id: str | None):
        self.ws = ws
        self.loop = asyncio.get_running_loop()
        if run_id and (saved := store.get("runs", run_id)):
            graph_id = saved["graph_id"]
        g = load_graph(graph_id)
        cfg = settings()
        self.engine = Engine(store, mocks, g, graph_hash(g), run_id=run_id, mode=mode or cfg["default_mode"],
                             vision=vision_fn(), on_event=self._on_event,
                             photo_confidence=float(cfg["photo_confidence"]),
                             require_spoken_readback=bool(cfg["require_spoken_readback"]))
        self.audio_in: asyncio.Queue = asyncio.Queue(maxsize=200)
        self.live = None
        self.resume_handle = None
        self.force_live: int | None = None
        self.reread_pending = False
        self.reread_done_for = None
        self.live_model = ""
        self.greeted = False
        self.t_user = None          # time of last transcribed user words
        self.awaiting_first_audio = False
        self.closed = False

    def _on_event(self, entry: dict):
        msg = {"type": "event", "entry": entry}

        async def both():
            await broadcast(msg)
            await self.push_state()
        try:
            asyncio.get_running_loop()
            asyncio.ensure_future(both())
        except RuntimeError:  # called from a worker thread
            self.loop.call_soon_threadsafe(lambda: asyncio.ensure_future(both()))

    async def push_state(self):
        await self.send_client({"type": "state", "view": self.engine.view()})

    async def send_client(self, msg: dict):
        try:
            await self.ws.send_json(msg)
        except Exception:
            pass

    async def engine_event_to_model(self, text: str):
        if self.live:
            from google.genai import types
            await self.live.send_client_content(
                turns=types.Content(role="user", parts=[types.Part(text=f"[ENGINE EVENT] {text}")]),
                turn_complete=True)
        await self.send_client({"type": "engine", "text": text, "status": self.engine.status})

    # ---- client -> queue
    async def read_client(self):
        try:
            while True:
                msg = await self.ws.receive()
                if msg.get("type") == "websocket.disconnect":
                    break
                if msg.get("bytes") is not None:
                    if not self.audio_in.full():
                        self.audio_in.put_nowait(msg["bytes"])
                elif msg.get("text"):
                    try:
                        await self.handle_client_json(json.loads(msg["text"]))
                    except Exception as e:  # one bad message must never end the job
                        log.exception("client message failed: %r", e)
                        await self.send_client({"type": "error", "message": "That action failed. Try again."})
        except WebSocketDisconnect:
            pass
        finally:
            self.closed = True

    async def handle_client_json(self, m: dict):
        if m.get("type") == "photo":
            img = base64.b64decode(m["data"])
            try:
                res = await asyncio.to_thread(self.engine.submit_photo, img, m.get("mime", "image/jpeg"))
            except Exception as e:  # vision service down: keep the job alive and ask for a retry
                log.warning("label read failed: %r", e)
                await self.send_client({"type": "photo_result", "result": {
                    "ok": False, "error": "The label could not be checked right now. Take the photo again in a moment."}})
                await self.engine_event_to_model("The label photo could not be checked because the vision service "
                                                 "failed. Ask the technician to take the photo again. Call no tools.")
                return
            await self.send_client({"type": "photo_result", "result": res})
            verdict = "MATCH" if res.get("match") else "NO MATCH"
            await self.engine_event_to_model(
                f"Photo verification {verdict}: read serial {res.get('read', {}).get('serial')}, "
                f"expected {res.get('expected', {}).get('serial')}, confidence {res.get('confidence')}. "
                f"Engine status: {self.engine.status}. Next: {self.engine.next_instruction()}")
        elif m.get("type") == "stop":
            self.engine.stop()
            await self.engine_event_to_model("The technician pressed Stop. Confirm in one short sentence that the job "
                                             "is stopped and nothing more will be changed. Call no tools.")
            await self.push_state()
        elif m.get("type") == "reread":
            if self.engine.status == "ready_to_act":
                await self.engine_event_to_model("The technician asked to hear the read-back again. Call read_back "
                                                 "and speak it in full, then ask for a clear yes or no.")
        elif m.get("type") == "text" and self.live:  # typed fallback for demos without a mic
            self.engine.add_user_text(m["text"])
            from google.genai import types
            await self.live.send_client_content(
                turns=types.Content(role="user", parts=[types.Part(text=m["text"])]), turn_complete=True)

    # ---- queue -> Gemini
    async def pump_audio(self, session):
        from google.genai import types
        while not self.closed:
            chunk = await self.audio_in.get()
            await session.send_realtime_input(audio=types.Blob(data=chunk, mime_type="audio/pcm;rate=16000"))

    # ---- Gemini -> client / engine
    async def pump_model(self, session):
        # session.receive() ends after every model turn (SDK behaviour), so keep reading until the
        # connection itself closes. An empty iteration means the socket is gone.
        while True:
            got = False
            async for msg in session.receive():
                got = True
                r = await self._handle_model_msg(session, msg)
                if r:
                    return r
            if not got:
                return "closed"

    async def _handle_model_msg(self, session, msg):
        from google.genai import types
        if True:
            if msg.session_resumption_update and msg.session_resumption_update.new_handle:
                self.resume_handle = msg.session_resumption_update.new_handle
            if msg.go_away:
                log.info("go_away received; reconnecting with resumption handle")
                return "reconnect"
            sc = msg.server_content
            if sc:
                if sc.input_transcription and sc.input_transcription.text:
                    self.engine.add_user_text(sc.input_transcription.text)
                    self.t_user = time.perf_counter()
                    self.awaiting_first_audio = True
                    await self.send_client({"type": "transcript", "role": "user", "text": sc.input_transcription.text})
                if sc.output_transcription and sc.output_transcription.text:
                    self.engine.add_agent_text(sc.output_transcription.text)
                    await self.send_client({"type": "transcript", "role": "agent", "text": sc.output_transcription.text})
                if sc.model_turn:
                    for part in sc.model_turn.parts or []:
                        if part.inline_data and part.inline_data.data:
                            if self.awaiting_first_audio and self.t_user:
                                ms = round((time.perf_counter() - self.t_user) * 1000)
                                self.awaiting_first_audio = False
                                await broadcast({"type": "latency", "run_id": self.engine.run_id,
                                                 "what": "last user words -> first agent audio", "ms": ms})
                                await self.send_client({"type": "latency", "ms": ms})
                            await self.ws.send_bytes(part.inline_data.data)
                if sc.interrupted:
                    rb = self.engine.s.get("readback") or {}
                    self.engine.on_interrupted()
                    if rb and not rb.get("confirmed") and rb.get("ts") != self.reread_done_for:
                        self.reread_pending = True   # re-read once the technician has finished speaking
                    await self.send_client({"type": "interrupted"})
                if sc.turn_complete:
                    await self.send_client({"type": "turn_complete"})
                    rb = self.engine.s.get("readback") or {}
                    if self.reread_pending and self.engine.status == "ready_to_act" and rb.get("interrupted"):
                        self.reread_pending = False
                        self.reread_done_for = rb.get("ts")  # one nudge per read-back: our own message interrupts too
                        await self.engine_event_to_model(
                            "The technician spoke during the read-back, so it does not count. Call read_back now, "
                            "speak it in full, then ask for a clear yes or no.")
            if msg.tool_call:
                responses = []
                for fc in msg.tool_call.function_calls:
                    result = self.engine.call(fc.name, dict(fc.args or {}))
                    if fc.name == "request_photo" and result.get("ok"):
                        await self.send_client({"type": "capture_photo", "prompt": result.get("say")})
                    if fc.name == "request_approval" and result.get("ok"):
                        await broadcast({"type": "approval_requested", "approval_id": result["approval_id"],
                                         "summary": result["summary"], "run_id": self.engine.run_id})
                    await self.send_client({"type": "tool", "name": fc.name, "result": result})
                    responses.append(types.FunctionResponse(id=fc.id, name=fc.name, response=result))
                await session.send_tool_response(function_responses=responses)
                await self.ensure_approval_requested()
                await self.ensure_reread()
        return None

    async def ensure_reread(self):
        """After a yes is refused because the read-back was interrupted, ask for the full read-back at once
        (once per read-back) instead of waiting for the model's turn to end."""
        rb = self.engine.s.get("readback") or {}
        if (self.engine.status == "ready_to_act" and rb.get("interrupted") and not rb.get("confirmed")
                and rb.get("ts") != self.reread_done_for):
            self.reread_done_for = rb.get("ts")
            self.reread_pending = False
            await self.engine_event_to_model(
                "The technician spoke during the read-back, so it does not count. Call read_back now, "
                "speak it in full, then ask for a clear yes or no.")

    async def ensure_approval_requested(self):
        """An L2 request must not depend on the model remembering a tool call: as soon as a check escalates,
        the engine raises the request itself and the model is only asked to tell the technician."""
        if self.engine.status != "awaiting_approval":
            return
        res = self.engine.call("request_approval")
        if not res.get("ok", True) or "approval_id" not in res:
            return
        await broadcast({"type": "approval_requested", "approval_id": res["approval_id"],
                         "summary": res["summary"], "run_id": self.engine.run_id})
        await self.push_state()
        reasons = "; ".join(self.engine.s["approval"].get("reasons", []))
        await self.engine_event_to_model(
            f"The engine has sent approval request {res['approval_id']} to the L2 engineer ({reasons}). Tell the "
            f"technician in one sentence that it has gone to L2 and to wait. Do not call request_approval.")

    def live_config(self):
        from google.genai import types
        from .live_tools import SYSTEM_INSTRUCTION, TOOLS
        return types.LiveConnectConfig(
            response_modalities=["AUDIO"],
            system_instruction=SYSTEM_INSTRUCTION + f"\nCurrent procedure: {self.engine.graph['title']}. "
                                                    f"Run id {self.engine.run_id}, mode {self.engine.s['mode']}.",
            tools=TOOLS,
            input_audio_transcription=types.AudioTranscriptionConfig(),
            output_audio_transcription=types.AudioTranscriptionConfig(),
            context_window_compression=types.ContextWindowCompressionConfig(sliding_window=types.SlidingWindow()),
            session_resumption=types.SessionResumptionConfig(handle=self.resume_handle),
        )

    async def run(self):
        from google import genai
        global _live_pick
        reader = asyncio.create_task(self.read_client())
        await self.send_client({"type": "run", "run_id": self.engine.run_id, "graph": self.engine.graph["title"],
                                "status": self.engine.status, "next": self.engine.next_instruction()})
        await self.push_state()
        failures = 0
        try:
            while not self.closed:
                started = time.monotonic()
                try:
                  pick = self.force_live if self.force_live is not None else _live_pick
                  model_name, loc = LIVE_CANDIDATES[pick % len(LIVE_CANDIDATES)]
                  self.live_model = f"{model_name}@{loc}"
                  client = genai.Client(vertexai=True, project=os.environ.get("GOOGLE_CLOUD_PROJECT"), location=loc)
                  try:
                      cm = client.aio.live.connect(model=model_name, config=self.live_config())
                      session = await cm.__aenter__()
                  except Exception:
                      if self.force_live is None:
                          _live_pick += 1  # this model/location refused the connection: try the next one
                      raise
                  try:
                    self.live = session
                    await self.send_client({"type": "voice", "state": "ready", "model": self.live_model})
                    if not self.greeted:
                        self.greeted = True
                        await session.send_client_content(turns=types_text(
                            "[ENGINE EVENT] Session started. Call get_status, then say in one short English sentence "
                            "what you need first. After that, reply in the language the technician speaks."),
                            turn_complete=True)
                    audio = asyncio.create_task(self.pump_audio(session))
                    model = asyncio.create_task(self.pump_model(session))
                    done, _ = await asyncio.wait({audio, model, reader}, return_when=asyncio.FIRST_COMPLETED)
                    audio.cancel()
                    model.cancel()
                    self.live = None
                    if reader in done:
                        break
                    for t in done:
                        if t is not reader and not t.cancelled() and t.exception():
                            raise t.exception()
                    if time.monotonic() - started < 20:
                        raise RuntimeError("Live session closed right after opening")
                    failures = 0
                  finally:
                    try:
                        await cm.__aexit__(None, None, None)
                    except Exception:
                        pass
                except Exception as e:  # Live connect or stream failure: tell the technician, retry a few times
                    self.live = None
                    log.warning("live session error: %r", e)
                    failures = failures + 1 if time.monotonic() - started < 20 else 1
                    if failures >= 3:
                        await self.send_client({"type": "voice", "state": "unavailable",
                                                "message": "Voice is unavailable right now. Your job is saved; "
                                                           "go back and resume it from History in a minute."})
                        break
                    await self.send_client({"type": "voice", "state": "reconnecting"})
                    await asyncio.sleep(RETRY_DELAY * failures)
        finally:
            reader.cancel()
            sessions.pop(self.engine.run_id, None)


def types_text(text: str):
    from google.genai import types
    return types.Content(role="user", parts=[types.Part(text=text)])


@app.websocket("/ws/tech")
async def tech_ws(ws: WebSocket, graph: str = "disk_replacement", mode: str | None = None, run_id: str | None = None):
    if not ws_allowed(ws):
        await ws.close(code=4401)
        return
    await ws.accept()
    try:
        sess = TechSession(ws, graph, mode, run_id)
    except (GraphError, FileNotFoundError, ValueError) as e:
        await ws.send_json({"type": "error", "message": f"Cannot start this job: {e}"})
        await ws.close()
        return
    if ws.query_params.get("live", "").isdigit():  # diagnostics: run this job on a specific voice model
        sess.force_live = int(ws.query_params["live"])
    sessions[sess.engine.run_id] = sess
    try:
        await sess.run()
    except Exception as e:  # surface errors to the phone instead of a silent drop
        log.exception("session failed")
        await sess.send_client({"type": "error", "message": str(e)})
        try:
            await ws.close()
        except Exception:
            pass
