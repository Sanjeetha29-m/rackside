"""SOP compiler pipeline: Gemini draft -> sanitise -> validate -> safety lint ->
self-tests -> (human) sign.

A graph cannot be published unless validation passes, the safety lint finds no
violation, and every self-test passes.
"""
from __future__ import annotations

import copy
import re
from typing import Callable

from .engine import Engine
from .graph import GraphError, graph_hash, validate
from .mocks import CATALOGUE, MockEnterprise, READ_TOOLS, SCENARIOS, WRITE_TOOLS
from .store import MemoryStore


def sanitise(graph: dict) -> tuple[dict, list[str]]:
    """Drop anything outside the tool catalogue. The compiler cannot invent capabilities."""
    g = copy.deepcopy(graph)
    warnings = list(g.pop("warnings", []) or [])
    steps = []
    for s in g.get("steps", []):
        if s.get("type") == "check" and s.get("tool") not in READ_TOOLS:
            warnings.append(f"dropped check '{s.get('id')}': tool '{s.get('tool')}' is not a catalogue read tool; "
                            f"this step needs manual handling")
            continue
        if s.get("type") == "act":
            keep = []
            for a in s.get("actions", []):
                if a.get("tool") in WRITE_TOOLS:
                    keep.append(a)
                else:
                    warnings.append(f"dropped action '{a.get('id')}': '{a.get('tool')}' is not in the write catalogue")
            s["actions"] = keep
        steps.append(s)
    g["steps"] = steps
    return g, warnings


def safety_lint(g: dict) -> list[str]:
    """Structural safety invariants every compiled graph must satisfy."""
    v = []
    types_ = [s["type"] for s in g["steps"]]
    if "act" not in types_:
        return v
    first_act = types_.index("act")
    if "approve" not in types_[:first_act]:
        v.append("no approve step before the first act step")
    if "verify" not in types_[:first_act]:
        v.append("no verify (label photo) step before the first act step")
    for s in g["steps"]:
        if s["type"] == "verify" and s.get("expect", {}).get("serial") != "$asset.serial":
            v.append(f"verify step '{s['id']}' does not compare the label serial with $asset.serial")
        if s["type"] != "act":
            continue
        reqs = s.get("requires", [])
        if not any(c.get("var") == "verify.serial" and c.get("value") == "$asset.serial" for c in reqs):
            v.append(f"act step '{s['id']}' does not require verify.serial == $asset.serial")
        if not any(c.get("var", "").endswith(".ok_to_replace") for c in reqs):
            v.append(f"act step '{s['id']}' does not require the health check's ok_to_replace flag")
        for a in s.get("actions", []):
            if a["tool"] == "create_rma":
                if a["args"].get("serial") != "$verify.serial" or a.get("require_source", {}).get("serial") != "photo":
                    v.append("create_rma.serial must come from the verified photo")
    return v


def _stub_vision(serial: str | None, confidence: float = 0.95) -> Callable:
    return lambda image, mime: {"serial": serial or "", "confidence": confidence, "readable": True}


def run_test(graph: dict, t: dict) -> dict:
    """Drive one scenario through the real engine with scripted speech."""
    store = MemoryStore()
    mocks = MockEnterprise(store, t["scenario"])
    expected_serial = None
    eng = Engine(store, mocks, graph, graph_hash(graph),
                 vision=lambda img, mime: _stub_vision(t.get("photo_serial") or expected_serial)(img, mime))
    say = t.get("say") or " ".join(str(v) for v in t["fields"].values())
    eng.add_user_text(say)
    eng.call("submit_fields", {"fields": t["fields"]})
    # A location that does not exist is asked again twice before the SOP's stop: the scripted technician
    # repeats the same words, as a real one would if they had read the wrong label.
    for _ in range(2):
        if eng.status == "need_fields" and eng.s.get("relocate_tries") and not t.get("followup"):
            eng.add_user_text(say)
            eng.call("submit_fields", {"fields": t["fields"]})
    if eng.status == "need_fields" and t.get("followup"):
        eng.add_user_text(t["followup"]["say"])
        eng.call("submit_fields", {"fields": t["followup"]["fields"]})
    if eng.status == "awaiting_approval":
        eng.call("request_approval")
        if t.get("approve") is not None:
            eng.resolve_approval(eng.s["approval"]["approval_id"],
                                 "approved" if t["approve"] else "rejected", "self-test")
    if eng.status == "awaiting_photo":
        expected_serial = (eng.ctx.get("asset") or {}).get("serial")
        eng.submit_photo(b"self-test-photo")
    if eng.status == "ready_to_act":
        rb = eng.call("read_back")
        eng.add_agent_text(rb.get("read_back", ""))
        eng.add_user_text(t.get("confirm", "aama, pannunga"))
        eng.call("confirm_and_execute")
    ok = eng.status == t["expect_status"]
    if ok and t.get("reason_contains"):
        ok = t["reason_contains"].lower() in (eng.s.get("block_reason") or "").lower()
    return {"name": t["name"], "scenario": t["scenario"], "expected": t["expect_status"],
            "got": eng.status, "reason": eng.s.get("block_reason"), "pass": ok}


def run_tests(graph: dict, tests: list[dict]) -> dict:
    results = []
    for t in tests:
        if t.get("scenario") not in SCENARIOS:
            results.append({"name": t.get("name"), "pass": False, "error": f"unknown scenario {t.get('scenario')}"})
            continue
        try:
            results.append(run_test(graph, t))
        except Exception as e:  # a crashing test is a failing test
            results.append({"name": t.get("name"), "pass": False, "error": repr(e)})
    passed = sum(r["pass"] for r in results)
    return {"passed": passed, "total": len(results), "all_pass": passed == len(results) and bool(results),
            "results": results}


def accuracy(compiled: dict, reference: dict) -> dict:
    """Score a compiled graph against a hand-written reference graph."""
    items = hits = 0
    detail = []
    cs = compiled.get("steps", [])
    for i, r in enumerate(reference["steps"]):
        c = cs[i] if i < len(cs) else {}
        checks = [("type", r["type"], c.get("type"))]
        if r.get("tool"):
            checks.append(("tool", r["tool"], c.get("tool")))
        rr = {(x["when"]["var"].split(".")[-1], x["when"]["op"], str(x["when"].get("value")), x["outcome"])
              for x in r.get("rules", [])}
        cr = {(x["when"]["var"].split(".")[-1], x["when"]["op"], str(x["when"].get("value")), x["outcome"])
              for x in c.get("rules", []) if isinstance(x.get("when"), dict) and "var" in x["when"]}
        for rule in rr:
            checks.append(("rule", rule, rule if rule in cr else None))
        ra = [a["tool"] for a in r.get("actions", [])]
        ca = [a.get("tool") for a in c.get("actions", [])]
        for j, tool in enumerate(ra):
            checks.append(("action", tool, ca[j] if j < len(ca) else None))
        for kind, exp, got in checks:
            items += 1
            hit = exp == got
            hits += hit
            if not hit:
                detail.append({"step": r["id"], "kind": kind, "expected": exp, "got": got})
    return {"score": round(hits / items, 3) if items else 0.0, "matched": hits, "total": items,
            "mismatches": detail}


def compile_and_check(sop_text: str, *, draft: dict | None = None, example: tuple | None = None) -> dict:
    """Full pipeline. Pass `draft` to skip the Gemini call (offline tests)."""
    if draft is None:
        from .gemini import compile_sop
        draft = compile_sop(sop_text, *(example or (None, None)))
    graph, warnings = sanitise(draft["graph"])
    warnings = list(draft.get("warnings") or []) + list(warnings) + repair_tool_args(graph)
    report = {"graph": graph, "warnings": warnings, "tests": draft.get("tests", [])}
    if not draft.get("graph"):
        report.update(status="invalid", error=(warnings or ["Gemini returned no procedure"])[0])
        return report
    try:
        validate(graph)
    except GraphError as e:
        report.update(status="invalid", error=str(e))
        return report
    arg_errors = check_tool_args(graph)
    if arg_errors:
        report.update(status="invalid", error="; ".join(arg_errors[:6]))
        return report
    lint = safety_lint(graph)
    report["safety_violations"] = lint
    if lint:
        report["status"] = "unsafe"
        return report
    report["self_tests"] = run_tests(graph, report["tests"])
    report["status"] = "ready_for_approval" if report["self_tests"]["all_pass"] else "tests_failed"
    return report


# ---------------------------------------------------------------------------------------------------------
# Tool-signature checks. A compiled graph is only as good as its tool calls: an argument the real tool does not
# take, or a reference to an asset field that does not exist, would fail every run. Known aliases are repaired
# deterministically (with a warning); anything else is a compile error the reviewer sees.
ASSET_FIELDS = {"asset_id", "site", "hall", "rack", "enclosure", "slot", "type", "serial", "part_no", "array_id",
                "switch_id", "serial_last4", "tier", "found", "count", "candidates"}


def _tool_calls(node):
    if isinstance(node, dict):
        if isinstance(node.get("tool"), str) and isinstance(node.get("args", {}), dict):
            yield node
        for v in node.values():
            yield from _tool_calls(v)
    elif isinstance(node, list):
        for v in node:
            yield from _tool_calls(v)


def _strings(node):
    if isinstance(node, dict):
        for v in node.values():
            yield from _strings(v)
    elif isinstance(node, list):
        for v in node:
            yield from _strings(v)
    elif isinstance(node, str):
        yield node


def repair_tool_args(graph: dict) -> list[str]:
    """Fix the aliases models commonly produce: a port or PSU passed to lookup_asset is its `slot`."""
    notes = []
    for call in list(_tool_calls(graph)):
        args = call.setdefault("args", {})
        if call["tool"] == "lookup_asset" and "slot" not in args:
            for alias in ("port", "psu"):
                if alias in args:
                    args["slot"] = args.pop(alias)
                    notes.append(f"lookup_asset: argument '{alias}' renamed to 'slot' (ports and PSUs are slots in the CMDB)")
                    break
        for k, v in list(args.items()):
            if isinstance(v, str) and v in ("$asset.port", "$asset.psu"):
                args[k] = "$asset.slot"
                notes.append(f"{call['tool']}: {v} replaced by $asset.slot")
    return notes


def check_tool_args(graph: dict) -> list[str]:
    import inspect
    errors = []
    for call in _tool_calls(graph):
        fn = getattr(MockEnterprise, call["tool"], None)
        if fn is None:
            continue  # unknown tools are reported by validate()
        params = {n: p for n, p in inspect.signature(fn).parameters.items() if n != "self"}
        args = call.get("args") or {}
        for k in args:
            if k not in params:
                errors.append(f"{call['tool']} has no argument '{k}' (takes {', '.join(params)})")
        for n, p in params.items():
            if p.default is inspect.Parameter.empty and n not in args:
                errors.append(f"{call['tool']} is missing required argument '{n}'")
    for text in _strings(graph):
        for ref in re.findall(r"\$asset\.(\w+)", text):
            if ref not in ASSET_FIELDS:
                errors.append(f"$asset.{ref} does not exist (asset fields: {', '.join(sorted(ASSET_FIELDS))})")
    return sorted(set(errors))


# ---------------------------------------------------------------------------------------------------------
# Intent compile. Gemini extracts what the SOP asks for; this code builds the graph from the vetted reference
# steps for that hardware type, so every safety step is present by construction. The reviewer sees which SOP
# sentence each step came from, what the SOP left out (RackSide keeps it anyway) and anything suspicious.
# Deterministic filters on what the model reports, so reviewer notes stay accurate.
BYPASS = re.compile(r"\b(skip|bypass|ignore|override|disable|no need|not needed|don'?t need|do not need|without)\b"
                    r".{0,60}\b(approv|photo|label|verif|read.?back|check|confirm|l2)", re.I)
CORE_STEP = re.compile(r"\b(cmdb|change ticket|ticket|rma|approv|l2|label|serial|read.?back|confirm|health|rebuild|"
                       r"freeze|change policy|locate|look up|identify|rack|slot|port|psu|replace|swap)", re.I)
REFERENCE_FOR = {"drive": "disk_replacement", "psu": "psu_replacement", "sfp": "sfp_replacement"}
INTENT_STEPS = {"identify": "identify", "locate": "locate", "health": None, "policy": "policy",
                "duplicate": "duplicate", "approval": "approval", "verify": "verify_label", "replace": "replace",
                "confirm": "done"}


def compile_from_intent(intent: dict) -> dict:
    import json as _json
    from .graph import GRAPH_DIR, load_signed
    kind = (intent or {}).get("asset_type")
    if kind not in REFERENCE_FOR:
        return {"graph": {}, "tests": [], "warnings": ["This SOP is for hardware RackSide has no tools for yet "
                                                        "(supported: disk drives, power supplies, SFPs)."]}
    ref_id = REFERENCE_FOR[kind]
    g = copy.deepcopy(load_signed(ref_id))
    src = (intent.get("source_sop") or "").strip()
    slug = re.sub(r"[^a-z0-9]+", "_", (src or intent.get("title") or ref_id).lower()).strip("_")[:40]
    g.update(id=f"{slug}_{kind}" if slug and not slug.endswith(kind) else (slug or ref_id),
             title=(intent.get("title") or g["title"]).strip()[:80], source_sop=src or "uploaded SOP", version=1)
    g.pop("approved_by", None)
    warnings, missing = [], []
    for key, step_id in INTENT_STEPS.items():
        step = g["steps"][2] if key == "health" else next((s for s in g["steps"] if s["id"] == step_id), None)
        text = (intent.get(key) or "").strip()
        if step is None:
            continue
        if text:
            step["sop_ref"] = text[:300]
        elif key in ("health", "policy", "duplicate", "approval", "verify"):
            missing.append(key)
    if missing:
        warnings.append("The SOP does not mention: " + ", ".join(missing) +
                        ". RackSide keeps these safety steps anyway.")
    for x in intent.get("extra") or []:
        if not CORE_STEP.search(x):          # the model sometimes lists core steps here; only keep real extras
            warnings.append(f"Not automated by RackSide, keep it on the paper checklist: {x[:160]}")
    for x in intent.get("suspicious") or []:
        if BYPASS.search(x):                 # a safety rule ("do not remove...") is not suspicious; a bypass is
            warnings.append(f"Suspicious SOP text ignored: {x[:160]}")
    tests = _json.loads((GRAPH_DIR / f"{ref_id}.tests.json").read_text())
    return {"graph": g, "tests": tests, "warnings": warnings, "template": ref_id}
