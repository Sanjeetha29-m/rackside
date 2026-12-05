"""Verify a run's hash-chained evidence, from the local store or a deployed URL.

    python tools/verify_evidence.py --run RUN-1A2B3C4D
    python tools/verify_evidence.py --url https://<service>/api/runs/RUN-1A2B3C4D/evidence
    python tools/verify_evidence.py --run RUN-1A2B3C4D --tamper-demo   # edit one entry, show detection
"""
import argparse, copy, json, sys, urllib.request
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from rackside.engine import verify_chain
from rackside.store import default_store

ap = argparse.ArgumentParser()
ap.add_argument("--run"); ap.add_argument("--url"); ap.add_argument("--tamper-demo", action="store_true")
a = ap.parse_args()
if a.url:
    doc = json.load(urllib.request.urlopen(a.url))
    entries, genesis = doc["entries"], doc["run"]["graph_hash"]
else:
    st = default_store(); run = st.get("runs", a.run)
    if not run: sys.exit(f"unknown run {a.run}")
    entries, genesis = st.items("evidence", a.run), run["graph_hash"]
res = verify_chain(entries, genesis)
print(f"{len(entries)} entries, graph {genesis[:16]}…  ->  {'INTACT' if res['ok'] else 'TAMPERED at entry ' + str(res['first_bad_seq'])}")
if a.tamper_demo:
    forged = copy.deepcopy(entries)
    tgt = next((e for e in forged if e["kind"] == "write"), forged[len(forged) // 2])
    tgt["data"]["note"] = "edited after the fact"
    r2 = verify_chain(forged, genesis)
    print(f"after editing entry {tgt['seq']} ({tgt['kind']}): {'INTACT' if r2['ok'] else 'TAMPERED at entry ' + str(r2['first_bad_seq'])}")
sys.exit(0 if res["ok"] else 1)
