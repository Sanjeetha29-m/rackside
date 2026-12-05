"""Compile every SOP with Gemini and score it. Needs Vertex AI credentials.

For each SOP in sops/:
  * compile (the example given to Gemini is a *different* SOP, so no answer leakage)
  * sanitise, validate, safety-lint, run the compiler's own self-tests
  * run the hand-written reference tests against the compiled graph
  * score structure against the hand-written reference graph

    python tools/compile_eval.py                       # the three demo SOPs
    python tools/compile_eval.py --blind sops/blind/x.md   # an SOP nobody on the team wrote
"""
import argparse, json, sys, time
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from rackside.compiler import accuracy, compile_and_check, run_tests
from rackside.graph import load_signed

PAIRS = {"disk_replacement": "sfp_replacement", "sfp_replacement": "disk_replacement",
         "psu_replacement": "disk_replacement"}

def example(gid):
    return load_signed(gid), json.loads((ROOT / "graphs" / f"{gid}.tests.json").read_text())

def evaluate(sop_path, ref_id=None, example_id="disk_replacement"):
    t0 = time.perf_counter()
    rep = compile_and_check(Path(sop_path).read_text(), example=example(example_id))
    row = {"sop": Path(sop_path).name, "status": rep["status"], "seconds": round(time.perf_counter() - t0, 1),
           "warnings": rep.get("warnings"), "violations": rep.get("safety_violations"),
           "self_tests": f"{rep['self_tests']['passed']}/{rep['self_tests']['total']}" if rep.get("self_tests") else "-"}
    if ref_id and rep["status"] not in ("invalid",):
        ref = load_signed(ref_id)
        row["accuracy"] = accuracy(rep["graph"], ref)
        ref_tests = json.loads((ROOT / "graphs" / f"{ref_id}.tests.json").read_text())
        rt = run_tests(rep["graph"], ref_tests)
        row["reference_tests"] = f"{rt['passed']}/{rt['total']}"
    out = ROOT / "graphs" / "compiled"; out.mkdir(exist_ok=True)
    (out / f"{Path(sop_path).stem}.report.json").write_text(json.dumps(rep, indent=2, default=str))
    return row

ap = argparse.ArgumentParser(); ap.add_argument("--blind")
a = ap.parse_args()
rows = []
if a.blind:
    rows.append(evaluate(a.blind))
else:
    for gid, ex in PAIRS.items():
        rows.append(evaluate(ROOT / "sops" / f"{gid}.md", ref_id=gid, example_id=ex))
print("| SOP | status | compile s | self-tests | reference tests | structure match |")
print("|---|---|---|---|---|---|")
for r in rows:
    acc = r.get("accuracy")
    match = f"{acc['score']:.0%} ({acc['matched']}/{acc['total']})" if acc else "-"
    print(f"| {r['sop']} | {r['status']} | {r['seconds']} | {r['self_tests']} | {r.get('reference_tests', '-')} | {match} |")
    if r.get("warnings"): print(f"|  warnings: {r['warnings']} |")
    if r.get("violations"): print(f"|  safety violations: {r['violations']} |")
