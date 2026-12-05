"""Run a scripted job through the real engine and print the action timeline.
No cloud needed: speech is scripted, the photo read is stubbed.

    python tools/simulate.py --scenario freeze
    python tools/simulate.py --scenario rebuild
    python tools/simulate.py --scenario clean --graph sfp_replacement
"""
import argparse, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from rackside.engine import Engine, verify_chain
from rackside.graph import graph_hash, load_signed
from rackside.mocks import SCENARIOS, MockEnterprise
from rackside.store import MemoryStore

SCRIPTS = {
    "disk_replacement": ("B pathinaaru rack la ezhu slot disk amber-la irukku", {"rack": "B-16", "slot": "7"}),
    "sfp_replacement": ("C 04 rack, port pathinaalu SFP maathanum", {"rack": "C-04", "port": "14"}),
    "psu_replacement": ("B pathinaaru rack, PSU B failed", {"rack": "B-16", "psu": "PSU-B"}),
}
ap = argparse.ArgumentParser()
ap.add_argument("--scenario", default="freeze", choices=SCENARIOS)
ap.add_argument("--graph", default="disk_replacement", choices=SCRIPTS)
ap.add_argument("--mode", default="assisted")
a = ap.parse_args()

def show(e):
    k, d = e["kind"], e["data"]
    detail = {"check": lambda: f"{d['step']}: {d['tool']} -> {d['outcome']} {d.get('reason') or ''}",
              "write": lambda: f"{d['tool']} -> {[v for k2, v in d['result'].items() if k2.endswith('_id')]}",
              "postcondition": lambda: f"{d['action']} read-back {'OK' if d['ok'] else 'MISMATCH ' + str(d['diffs'])}",
              "rejected": lambda: f"{d['tool']} rejected by {d['check']}: {d['reason']}",
              "blocked": lambda: d["reason"],
              "photo_verification": lambda: f"{'MATCH' if d['match'] else 'NO MATCH'} {d['read'].get('serial')}",
              "approval_requested": lambda: f"{d['approval_id']}: {'; '.join(d['reasons'])}",
              "approval_decided": lambda: f"{d['decision']} by {d['approver']}",
              "readback_issued": lambda: d["text"],
             }.get(k, lambda: "")()
    print(f"{e['seq']:>3}  {k:<22} {detail}")

store = MemoryStore(); mocks = MockEnterprise(store, a.scenario)
g = load_signed(a.graph)
asset_serial = {}
eng = Engine(store, mocks, g, graph_hash(g), mode=a.mode, on_event=show,
             vision=lambda i, m: {"serial": asset_serial.get("s", ""), "confidence": 0.96})
print(f"# {g['title']} · scenario '{a.scenario}': {SCENARIOS[a.scenario]}\n")
say, fields = SCRIPTS[a.graph]
print(f'TECHNICIAN: "{say}"'); eng.add_user_text(say)
eng.call("submit_fields", {"fields": fields})
if eng.status == "need_fields":
    print('TECHNICIAN: "enclosure onnu"'); eng.add_user_text("enclosure onnu")
    eng.call("submit_fields", {"fields": {"enclosure": "1"}})
if eng.status == "awaiting_approval":
    r = eng.call("request_approval"); eng.resolve_approval(r["approval_id"], "approved", "Priya (L2)")
if eng.status == "awaiting_photo":
    asset_serial["s"] = eng.ctx["asset"]["serial"]; eng.submit_photo(b"label.jpg")
if eng.status == "ready_to_act":
    rb = eng.call("read_back"); eng.add_agent_text(rb["read_back"])
    print('TECHNICIAN: "aama, pannunga"'); eng.add_user_text("aama, pannunga")
    eng.call("confirm_and_execute")
print(f"\nFinal status: {eng.status}" + (f" ({eng.s['block_reason']})" if eng.s.get("block_reason") else ""))
v = verify_chain(eng.evidence(), eng.s["graph_hash"])
print(f"Evidence chain: {'intact' if v['ok'] else 'BROKEN'} ({v['entries']} entries)")
