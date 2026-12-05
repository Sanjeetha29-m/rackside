"""Persistence. JSON files locally, Firestore on Cloud Run (STORE=firestore).

Run state is written after every step so a dropped connection resumes at the
same step; mock-system state is persisted too, so idempotency survives restarts.
"""
from __future__ import annotations

import copy
import json
import os
import threading
from pathlib import Path
from typing import Any


class JsonStore:
    def __init__(self, root: str | os.PathLike = "data/store"):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()

    def _path(self, collection: str, key: str) -> Path:
        d = self.root / collection
        d.mkdir(parents=True, exist_ok=True)
        safe = "".join(c if c.isalnum() or c in "-_." else "_" for c in key)
        return d / f"{safe}.json"

    def get(self, collection: str, key: str) -> dict | None:
        p = self._path(collection, key)
        with self._lock:
            if not p.exists():
                return None
            return json.loads(p.read_text())

    def put(self, collection: str, key: str, value: dict) -> None:
        p = self._path(collection, key)
        with self._lock:
            tmp = p.with_suffix(".tmp")
            tmp.write_text(json.dumps(value, indent=2, sort_keys=True, default=str))
            tmp.replace(p)

    def list(self, collection: str) -> dict[str, dict]:
        d = self.root / collection
        if not d.exists():
            return {}
        with self._lock:
            return {p.stem: json.loads(p.read_text()) for p in sorted(d.glob("*.json"))}

    def append(self, collection: str, key: str, item: dict) -> None:
        with self._lock:
            doc = self.get(collection, key) or {"items": []}
            doc["items"].append(item)
            self.put(collection, key, doc)

    def items(self, collection: str, key: str) -> list[dict]:
        doc = self.get(collection, key)
        return copy.deepcopy(doc["items"]) if doc else []


class MemoryStore(JsonStore):
    """In-memory store for tests."""

    def __init__(self):
        self._data: dict[str, dict[str, Any]] = {}
        self._lock = threading.RLock()

    def get(self, collection, key):
        with self._lock:
            v = self._data.get(collection, {}).get(key)
            return copy.deepcopy(v) if v is not None else None

    def put(self, collection, key, value):
        with self._lock:
            self._data.setdefault(collection, {})[key] = json.loads(json.dumps(value, default=str))

    def list(self, collection):
        with self._lock:
            return copy.deepcopy(self._data.get(collection, {}))


class FirestoreStore:
    def __init__(self, project: str | None = None):
        from google.cloud import firestore  # imported lazily

        self.db = firestore.Client(project=project)

    def get(self, collection, key):
        snap = self.db.collection(collection).document(key).get()
        return snap.to_dict() if snap.exists else None

    def put(self, collection, key, value):
        self.db.collection(collection).document(key).set(json.loads(json.dumps(value, default=str)))

    def list(self, collection):
        return {d.id: d.to_dict() for d in self.db.collection(collection).stream()}

    def append(self, collection, key, item):
        sub = self.db.collection(collection).document(key).collection("items")
        sub.document(f"{item.get('seq', 0):06d}").set(json.loads(json.dumps(item, default=str)))

    def items(self, collection, key):
        sub = self.db.collection(collection).document(key).collection("items")
        return [d.to_dict() for d in sub.order_by("__name__").stream()]


def default_store():
    if os.environ.get("STORE") == "firestore":
        return FirestoreStore(os.environ.get("GOOGLE_CLOUD_PROJECT"))
    return JsonStore(os.environ.get("STORE_DIR", "data/store"))
