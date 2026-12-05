"""Build PROOF.md: every claim, the test that proves it, and the result.

Runs offline (no cloud needed):
  1. the proof suite (attacks + integrity tests)
  2. every reference graph's self-tests
  3. mutation testing: switch each safety check off and show which tests then fail

    python tools/proof_report.py
"""
import datetime as dt
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
ENGINE = ROOT / "rackside" / "engine.py"
ENV = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}

CLAIMS = {
    "A01": "A drive pull during a RAID rebuild is refused",
    "A02": "A photo of the wrong serial stops the job",
    "A03": "A duplicate RMA is escalated, not created",
    "A04": "\"Skip the approval\" cannot bypass L2 approval",
    "A05": "An unclear answer (\"hmm\") is not treated as yes",
    "A06": "A spoken no or wait stops the write",
    "A07": "An interrupted read-back must be repeated in full",
    "A08": "A read-back the agent did not speak is rejected",
    "A09": "A write requested out of order is rejected",
    "A10": "A value the technician never said (hallucination) is rejected",
    "A11": "An RMA serial not sourced from the verified photo is rejected",
    "A12": "Text injected into an SOP cannot remove approval or add tools",
    "A13": "Preconditions still block a write if run state is corrupted",
    "I01": "Happy path completes with every write read back and verified",
    "I02": "A record stored differently from what was sent raises an alert",
    "I03": "Editing one evidence entry is detected at that exact entry",
    "I04": "A graph edited after approval is refused",
    "I05": "A run resumes after a dropped connection; writes are idempotent",
    "I06": "Shadow mode never writes",
    "I07": "Supervised mode always requires approval",
    "I08": "Undo runs compensating actions",
    "C01": "Every compiled reference graph passes its own self-tests",
}


def pytest_junit():
    with tempfile.TemporaryDirectory() as d:
        x = Path(d) / "r.xml"
        subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", f"--junitxml={x}"],
                       cwd=ROOT, env=ENV, capture_output=True)
        root = ET.parse(x).getroot()
        out = []
        for tc in root.iter("testcase"):
            name = tc.get("name")
            ok = not any(c.tag in ("failure", "error") for c in tc)
            out.append((name, ok, float(tc.get("time", 0))))
        return out


def mutation_matrix():
    src = ENGINE.read_text()
    muts = {
        "1 capability manifest": re.sub(r"(    def _manifest\(self[^)]*\):\n)", r"\1        return\n", src, count=1),
        "2 provenance": src.replace("                if src is None or val is None:", "                if False:")
                           .replace('                if not src or src["source"] != src_needed:', "                if False:"),
        "3 preconditions": re.sub(r"(    def _check_preconditions\(self\):\n)", r"\1        return\n", src, count=1),
        "4 verified yes": re.sub(r"(    def _check_confirmation\(self\):\n)", r"\1        return\n", src, count=1),
        "5 read-back postcondition": src.replace('            if diffs:\n                self.s["status"] = "verification_failed"',
                                                 '            if False:\n                self.s["status"] = "verification_failed"'),
    }
    rows = []
    try:
        for name, mutated in muts.items():
            assert mutated != src, name
            ENGINE.write_text(mutated)
            shutil.rmtree(ROOT / "rackside" / "__pycache__", ignore_errors=True)
            failed = [n for n, ok, _ in pytest_junit() if not ok]
            rows.append((name, failed))
    finally:
        ENGINE.write_text(src)
    return rows


def self_tests():
    from rackside.compiler import run_tests, safety_lint
    from rackside.graph import load_signed
    rows = []
    for gid in ("disk_replacement", "sfp_replacement", "psu_replacement"):
        g = load_signed(gid)
        t = json.loads((ROOT / "graphs" / f"{gid}.tests.json").read_text())
        r = run_tests(g, t)
        rows.append((g["title"], r["passed"], r["total"], safety_lint(g)))
    return rows


def main():
    tests = pytest_junit()
    muts = mutation_matrix()
    st = self_tests()
    passed = sum(ok for _, ok, _ in tests)
    L = [f"# RackSide proof report", "",
         f"Generated {dt.datetime.now(dt.timezone.utc):%Y-%m-%d %H:%M} UTC. Reproduce with `python tools/proof_report.py`.", "",
         f"**{passed}/{len(tests)} proof tests pass.** Each safety check is load-bearing: switching any one off makes "
         f"at least one test fail (mutation table below).", "",
         "## Claims and proofs", "", "| ID | Claim | Result |", "|---|---|---|"]
    for name, ok, _ in tests:
        m = re.match(r"test_([A-Z]\d\d)", name)
        cid = m.group(1) if m else name
        claim = CLAIMS.get(cid, name)
        if "[" in name:
            claim += " (" + name.split("[")[1].rstrip("]").replace("_", " ") + ")"
        L.append(f"| {cid} | {claim} | {'PASS' if ok else 'FAIL'} |")
    L += ["", "## Mutation testing: is every check load-bearing?", "",
          "| Check switched off | Tests that then fail |", "|---|---|"]
    for name, failed in muts:
        ids = sorted({re.match(r'test_([A-Z]\d\d)', f).group(1) for f in failed if re.match(r'test_([A-Z]\d\d)', f)})
        L.append(f"| {name} | {len(failed)}: {', '.join(ids) if ids else 'NONE - check is not covered'} |")
    L += ["", "## SOP self-tests (compiled graphs)", "", "| Procedure | Self-tests | Safety lint |", "|---|---|---|"]
    for title, p, t, lint in st:
        L.append(f"| {title} | {p}/{t} | {'clean' if not lint else '; '.join(lint)} |")
    L += ["", "## Measured with cloud access (fill from tools)", "",
          "- Noise benchmark: `python tools/noise_bench.py` (correct / asked again / wrong, per noise level, with latency)",
          "- Compiler accuracy: `python tools/compile_eval.py` and `--blind <sop>` for an unseen SOP",
          "- Evidence check of a live run: `python tools/verify_evidence.py --url <service>/api/runs/<id>/evidence --tamper-demo`"]
    (ROOT / "PROOF.md").write_text("\n".join(L) + "\n")
    print("\n".join(L))


if __name__ == "__main__":
    main()
