"""Every console and technician API the screens use, exercised through FastAPI's test client."""
import copy
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import rackside.gateway as gw
from rackside.engine import Engine
from rackside.graph import graph_hash, load_signed
from rackside.mocks import MockEnterprise
from rackside.store import MemoryStore

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture()
def app(monkeypatch):
    store = MemoryStore()
    monkeypatch.setattr(gw, "store", store)
    monkeypatch.setattr(gw, "mocks", MockEnterprise(store, "freeze"))
    monkeypatch.setattr(gw, "DEMO_TOKEN", None)
    gw.sessions.clear()
    return TestClient(gw.app)


def run_job(scenario="freeze", approve=True, photo="SN7007X4417"):
    gw.mocks.reset(scenario)
    g = load_signed("disk_replacement")
    e = Engine(gw.store, gw.mocks, g, graph_hash(g), vision=lambda i, m: {"serial": photo, "confidence": 0.95})
    e.add_user_text("B pathinaaru rack la ezhu slot")
    e.call("submit_fields", {"fields": {"rack": "B-16", "slot": "7"}})
    if e.status == "awaiting_approval":
        e.call("request_approval")
        if approve:
            e.resolve_approval(e.s["approval"]["approval_id"], "approved", "Priya (L2)", "P1 swap")
    if e.status == "awaiting_photo":
        e.submit_photo(b"x")
    if e.status == "ready_to_act":
        rb = e.call("read_back")
        e.add_agent_text(rb["read_back"])
        e.add_user_text("yes")
        e.call("confirm_and_execute")
    return e


def test_faults_lists_the_three_failed_parts(app):
    f = app.get("/api/faults").json()
    assert [x["graph_id"] for x in f] == ["disk_replacement", "sfp_replacement", "psu_replacement"] or \
        {x["graph_id"] for x in f} == {"disk_replacement", "sfp_replacement", "psu_replacement"}
    disk = next(x for x in f if x["graph_id"] == "disk_replacement")
    assert disk["code"] == "DRIVE_MEDIA_ERR_0x3E" and "B-16" in disk["location"]


def test_fault_disappears_after_replacement(app):
    run_job()
    assert all(x["graph_id"] != "disk_replacement" for x in app.get("/api/faults").json())


def test_runs_and_overview_count_real_jobs(app):
    run_job("freeze")                       # done
    run_job("rebuild")                      # safety stop
    run_job("freeze", approve=False)        # waiting for L2
    o = app.get("/api/overview").json()
    assert (o["jobs"], o["done"], o["safety_stops"], o["waiting_for_l2"]) == (3, 1, 1, 1)
    assert "rebuilding" in o["stops"][0]["block_reason"]
    r = app.get("/api/runs").json()
    assert len(r) == 3 and all(x["steps_total"] == 9 for x in r)


def test_run_detail_has_step_view(app):
    e = run_job()
    v = app.get(f"/api/runs/{e.run_id}").json()["view"]
    assert v["status"] == "done" and [s["state"] for s in v["steps"]] == ["done"] * 9


def test_approval_needs_a_name_and_records_the_note(app):
    e = run_job("freeze", approve=False)

    class S:  # a connected session stand-in
        engine = e

        async def engine_event_to_model(self, text): pass

        async def push_state(self): pass
    gw.sessions[e.run_id] = S()
    pending = app.get("/api/approvals").json()
    assert len(pending) == 1 and pending[0]["checks"] and pending[0]["asset"]["serial"] == "SN7007X4417"
    aid = pending[0]["approval_id"]
    assert app.post(f"/api/approvals/{aid}", json={"decision": "approved", "approver": ""}).status_code == 400
    r = app.post(f"/api/approvals/{aid}", json={"decision": "approved", "approver": "Priya (L2)", "note": "P1 swap"}).json()
    assert r["ok"] and e.status == "awaiting_photo"
    assert gw.store.get("approvals", aid)["note"] == "P1 swap"


def test_evidence_download_is_an_attachment_and_verifies(app):
    e = run_job()
    r = app.get(f"/api/runs/{e.run_id}/evidence?download=true")
    assert "attachment" in r.headers["content-disposition"]
    assert r.json()["verification"]["ok"] is True


def test_sop_library_lists_approved_procedures_and_runs_their_tests(app):
    lib = app.get("/api/sops").json()
    assert {p["id"] for p in lib["procedures"]} >= {"disk_replacement", "sfp_replacement", "psu_replacement"}
    assert all(p["approved_by"] for p in lib["procedures"])
    t = app.post("/api/sops/sfp_replacement/test").json()
    assert t["all_pass"] and t["lint"] == []


def test_draft_publish_requires_passing_tests_then_signs_and_loads(app):
    from rackside.compiler import compile_and_check
    g = copy.deepcopy(load_signed("psu_replacement"))
    tests = json.loads((ROOT / "graphs" / "psu_replacement.tests.json").read_text())
    rep = compile_and_check("x" * 50, draft={"graph": g, "tests": tests})
    gw.store.put("drafts", "DRAFT-T1", {**rep, "source": "psu_replacement.md", "created_at": "2026-12-05T00:00:00Z"})
    assert app.post("/api/sops/drafts/DRAFT-T1/publish", json={"approver": ""}).status_code == 400
    r = app.post("/api/sops/drafts/DRAFT-T1/publish", json={"approver": "Sanjeetha (L2)"}).json()
    assert r["ok"] and r["version"] == 2
    assert gw.load_graph("psu_replacement")["version"] == 2
    lib = app.get("/api/sops").json()
    assert next(p for p in lib["procedures"] if p["id"] == "psu_replacement")["approved_by"] == "Sanjeetha (L2)"
    # a broken draft cannot be published
    bad = copy.deepcopy(g)
    bad["steps"] = [s for s in bad["steps"] if s["type"] != "approve"]
    rep2 = compile_and_check("x" * 50, draft={"graph": bad, "tests": []})
    gw.store.put("drafts", "DRAFT-T2", {**rep2, "created_at": "2026-12-05T00:00:00Z"})
    assert app.post("/api/sops/drafts/DRAFT-T2/publish", json={"approver": "x"}).status_code == 409


def test_settings_round_trip_and_validation(app):
    s = app.post("/api/settings", json={"default_mode": "supervised", "photo_confidence": 0.9,
                                        "require_spoken_readback": True, "scenario": "clean"}).json()
    assert s["default_mode"] == "supervised" and s["photo_confidence"] == 0.9 and s["scenario"] == "clean"
    assert app.post("/api/settings", json={"photo_confidence": 0.2}).status_code == 400


def test_technician_stop(app):
    gw.mocks.reset("clean")
    g = load_signed("disk_replacement")
    e = Engine(gw.store, gw.mocks, g, graph_hash(g))
    assert e.stop()["ok"] and e.status == "blocked" and e.s["block_check"] == "technician"
    assert e.view()["steps"][0]["state"] == "stopped"


def test_offline_approval_resumes_from_saved_state(app):
    e = run_job("freeze", approve=False)
    aid = app.get("/api/approvals").json()[0]["approval_id"]
    r = app.post(f"/api/approvals/{aid}", json={"decision": "approved", "approver": "Priya (L2)"}).json()
    assert r["ok"] and r["status"] == "awaiting_photo"
    assert gw.store.get("runs", e.run_id)["status"] == "awaiting_photo"


def test_compile_runs_as_a_background_job(app, monkeypatch):
    """Compiling can take minutes when Gemini is busy, so the API returns a draft id at once and the
    console polls it. A failure must leave a readable error, never an empty one."""
    import time as _t
    import rackside.compiler as comp
    from rackside.graph import load_signed
    monkeypatch.setattr(comp, "compile_and_check", lambda text, example=None: {
        "status": "ready_for_approval", "graph": load_signed("sfp_replacement"), "tests": [],
        "self_tests": {"all_pass": True, "passed": 0, "total": 0, "results": []}})
    r = app.post("/api/sops/compile", json={"sop": "1. Identify the port.\n2. Replace the SFP and update the CMDB."}).json()
    assert r["status"] == "compiling" and r["draft_id"].startswith("DRAFT-")
    for _ in range(50):
        d = app.get(f"/api/sops/drafts/{r['draft_id']}").json()
        if d["status"] != "compiling":
            break
        _t.sleep(0.05)
    assert d["status"] == "ready_for_approval" and "compile_seconds" in d

    def boom(text, example=None):
        raise TimeoutError()
    monkeypatch.setattr(comp, "compile_and_check", boom)
    r = app.post("/api/sops/compile", json={"sop": "1. Identify the port.\n2. Replace the SFP and update the CMDB."}).json()
    for _ in range(50):
        d = app.get(f"/api/sops/drafts/{r['draft_id']}").json()
        if d["status"] != "compiling":
            break
        _t.sleep(0.05)
    assert d["status"] == "failed" and "did not answer in time" in d["error"]


def test_stopped_job_leaves_no_approval_waiting(app):
    """Live: a technician stopped a job waiting for L2 and its request stayed on the approver's list."""
    from rackside.engine import Engine
    from rackside.graph import load_signed, graph_hash
    g = load_signed("psu_replacement")
    e = Engine(gw.store, gw.mocks, g, graph_hash(g))
    e.add_user_text("rack B-16 PSU-B")
    e.call("submit_fields", {"fields": {"rack": "B-16", "psu": "PSU-B"}})
    e.call("request_approval")
    assert len(app.get("/api/approvals").json()) == 1
    e.stop()
    assert app.get("/api/approvals").json() == []
    assert gw.store.get("approvals", e.s["approval"]["approval_id"])["status"] == "withdrawn"


def test_clean_demo_archives_jobs_and_restores_faults(app):
    """Judges must never hit a dead end: a clean demo restores every fault, clears the approver's queue and
    hides earlier jobs from the screens while keeping them (and their evidence) in the store."""
    from rackside.engine import Engine
    from rackside.graph import load_signed, graph_hash
    g = load_signed("psu_replacement")
    e = Engine(gw.store, gw.mocks, g, graph_hash(g))
    e.add_user_text("rack B-16 PSU-B")
    e.call("submit_fields", {"fields": {"rack": "B-16", "psu": "PSU-B"}})
    e.call("request_approval")
    gw.mocks.state["arrays"]["PRD-02"]["psu"]["PSU-B"] = "ok"          # as if the job had fixed it
    assert len(app.get("/api/faults").json()) == 2 and len(app.get("/api/runs").json()) == 1
    r = app.post("/api/demo/reset").json()
    assert r["archived"] == 1 and r["faults"] == 3
    assert app.get("/api/runs").json() == [] and app.get("/api/approvals").json() == []
    assert app.get("/api/overview").json()["jobs"] == 0
    assert gw.store.get("runs", e.run_id)["archived"] is True                     # kept for audit
    assert len(gw.store.items("evidence", e.run_id)) > 0
