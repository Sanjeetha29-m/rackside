"""Approve (sign) a compiled graph after human review.

    python tools/sign_graph.py disk_replacement --approver "Sanjeetha (L2)"
    python tools/sign_graph.py --all --approver "Sanjeetha (L2)"
"""
import argparse, json, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from rackside.graph import GRAPH_DIR, sign, validate

ap = argparse.ArgumentParser()
ap.add_argument("graph_id", nargs="?")
ap.add_argument("--all", action="store_true")
ap.add_argument("--approver", required=True)
a = ap.parse_args()
ids = [p.stem for p in GRAPH_DIR.glob("*.json") if not p.name.endswith((".sig.json", ".tests.json"))] if a.all else [a.graph_id]
for gid in ids:
    g = json.loads((GRAPH_DIR / f"{gid}.json").read_text())
    validate(g)
    sig = sign(g, a.approver)
    (GRAPH_DIR / f"{gid}.sig.json").write_text(json.dumps(sig, indent=2))
    print(f"signed {gid} v{g['version']} hash {sig['graph_hash'][:16]}… by {a.approver}")
