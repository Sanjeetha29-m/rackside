"""Compiled SOP graphs: validation, hashing and signing.

A graph is the *only* source of instructions at run time. The runtime loads a
graph only if its signature matches, so editing an SOP (or tampering with a
compiled graph) forces a recompile and a fresh human approval.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import hmac
import json
import os
from pathlib import Path

from .mocks import CATALOGUE, READ_TOOLS, WRITE_TOOLS, READBACK_TOOLS, COMPENSATIONS

STEP_TYPES = {"ask", "check", "approve", "verify", "act", "confirm"}
OPS = {"==", "!=", ">", "<", ">=", "<=", "in", "truthy", "falsy"}
OUTCOMES = {"block", "escalate", "ask"}

DEV_KEY = "rackside-dev-signing-key-change-me"


class GraphError(ValueError):
    pass


def canonical(graph: dict) -> bytes:
    return json.dumps(graph, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def graph_hash(graph: dict) -> str:
    return hashlib.sha256(canonical(graph)).hexdigest()


def _key() -> bytes:
    return os.environ.get("RACKSIDE_SIGNING_KEY", DEV_KEY).encode()


def sign(graph: dict, approver: str) -> dict:
    validate(graph)
    h = graph_hash(graph)
    signed_at = dt.datetime.now(dt.timezone.utc).isoformat()
    msg = f"{h}|{approver}|{signed_at}".encode()
    return {"graph_id": graph["id"], "version": graph["version"], "graph_hash": h,
            "approver": approver, "signed_at": signed_at,
            "mac": hmac.new(_key(), msg, hashlib.sha256).hexdigest()}


def verify_signature(graph: dict, sig: dict) -> None:
    h = graph_hash(graph)
    if h != sig.get("graph_hash"):
        raise GraphError("graph content does not match its signature (edited after approval)")
    msg = f"{h}|{sig['approver']}|{sig['signed_at']}".encode()
    expect = hmac.new(_key(), msg, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expect, sig.get("mac", "")):
        raise GraphError("signature is not valid for this server's signing key")


def _check_cond(c: dict, where: str):
    if not isinstance(c, dict) or "var" not in c or c.get("op") not in OPS:
        raise GraphError(f"{where}: condition needs 'var' and an op in {sorted(OPS)}")


def validate(graph: dict) -> list[str]:
    """Raise GraphError on structural problems; return warnings."""
    warnings = []
    for k in ("id", "version", "title", "asset_type", "steps"):
        if k not in graph:
            raise GraphError(f"graph missing '{k}'")
    ids = set()
    for s in graph["steps"]:
        sid = s.get("id")
        if not sid or sid in ids:
            raise GraphError(f"step id missing or duplicated: {sid}")
        ids.add(sid)
        t = s.get("type")
        if t not in STEP_TYPES:
            raise GraphError(f"step {sid}: unknown type {t}")
        if t == "check":
            if s.get("tool") not in READ_TOOLS:
                raise GraphError(f"step {sid}: check steps may only call read-only tools, not {s.get('tool')}")
            for dname, conds in s.get("derive", {}).items():
                for c in conds:
                    _check_cond(c, f"step {sid} derive {dname}")
            for r in s.get("rules", []):
                _check_cond(r.get("when"), f"step {sid} rule")
                if r.get("outcome") not in OUTCOMES:
                    raise GraphError(f"step {sid}: rule outcome must be one of {OUTCOMES}")
        if t == "act":
            if not s.get("actions"):
                raise GraphError(f"step {sid}: act step has no actions")
            for a in s["actions"]:
                if a.get("tool") not in WRITE_TOOLS:
                    raise GraphError(f"step {sid}: action tool {a.get('tool')} is not in the write catalogue")
                comp = a.get("compensate")
                if not comp or comp.get("tool") not in COMPENSATIONS:
                    raise GraphError(f"step {sid}/{a.get('id')}: every write needs a compensating action")
                pc = a.get("postcondition")
                if not pc or pc.get("tool") not in READBACK_TOOLS:
                    raise GraphError(f"step {sid}/{a.get('id')}: every write needs a read-back postcondition")
            for c in s.get("requires", []):
                _check_cond(c, f"step {sid} requires")
            if not s.get("readback"):
                raise GraphError(f"step {sid}: act step needs a read-back sentence")
        if t == "verify" and not s.get("expect"):
            raise GraphError(f"step {sid}: verify step needs 'expect'")
    for tool in _all_tools(graph):
        if tool not in CATALOGUE:
            raise GraphError(f"tool {tool} is not in the catalogue")
    return warnings


def _all_tools(graph):
    for s in graph["steps"]:
        if s.get("tool"):
            yield s["tool"]
        for a in s.get("actions", []):
            yield a["tool"]
            yield a["compensate"]["tool"]
            yield a["postcondition"]["tool"]


GRAPH_DIR = Path(os.environ.get("GRAPH_DIR", Path(__file__).resolve().parent.parent / "graphs"))


def load_signed(graph_id: str, graph_dir: Path | None = None) -> dict:
    d = Path(graph_dir or GRAPH_DIR)
    g = json.loads((d / f"{graph_id}.json").read_text())
    sig_path = d / f"{graph_id}.sig.json"
    if not sig_path.exists():
        raise GraphError(f"graph {graph_id} has not been approved (no signature)")
    verify_signature(g, json.loads(sig_path.read_text()))
    validate(g)
    return g


def list_graphs(graph_dir: Path | None = None) -> list[dict]:
    d = Path(graph_dir or GRAPH_DIR)
    out = []
    for p in sorted(d.glob("*.json")):
        if p.name.endswith(".sig.json") or p.name.endswith(".tests.json"):
            continue
        g = json.loads(p.read_text())
        signed = (d / f"{g['id']}.sig.json").exists()
        out.append({"id": g["id"], "title": g["title"], "version": g["version"], "signed": signed})
    return out
