# RackSide

**Speak the SOP. Prove the work.** A voice-run, safety-gated agent for data centre field work, built on the
Gemini Live API. Team Neophile · Build with Google Gemini · PS 02.

A technician speaks Tamil, English or Tanglish. Gemini Live runs the conversation; a deterministic engine
executes a signed, compiled SOP graph and puts every enterprise write through six checks the model cannot skip:

| # | Check | Where |
|---|---|---|
| 1 | The current step allows this tool (capability manifest) | `Engine._manifest` |
| 2 | Every argument has a recorded source: speech, verified photo or tool result | `Engine._resolve`, `tool_submit_fields` |
| 3 | The SOP's preconditions hold (rules, approval, duplicates) | `Engine._check_preconditions` |
| 4 | A spoken yes, verified in the transcript after a fully spoken read-back | `Engine._check_confirmation` |
| 5 | The record read back after the write matches what was sent | `tool_confirm_and_execute` |
| 6 | Every event is appended to a hash-linked evidence chain | `Engine._event`, `verify_chain` |

## Try it now (no cloud needed)

```bash
pip install -r requirements.txt
python tools/simulate.py --scenario freeze      # full job: approval, photo match, read-back, 4 verified writes
python tools/simulate.py --scenario rebuild     # the pull is refused
pytest -q                                       # 62 proof tests
python tools/proof_report.py                    # writes PROOF.md, incl. mutation testing of every check
```

## Deploy (Cloud Shell)

```bash
gcloud services enable aiplatform.googleapis.com run.googleapis.com firestore.googleapis.com \
  cloudbuild.googleapis.com artifactregistry.googleapis.com
PROJECT_ID=<your-project> ./deploy.sh
```

The script prints three links (technician, console, L2 approver), each carrying an access token. The image
build runs the proof suite, so a failing safety test blocks the deploy.

Redeploys keep the same token, so links stay valid. If Cloud Shell has dropped its account, `deploy.sh`
stops with a clear message; run `gcloud config set account <you@example.com>` and retry.

### Models and resilience

| Job | Model | If it is unavailable |
|---|---|---|
| Voice agent | `gemini-live-2.5-flash-native-audio` (us-central1) | switches to `gemini-3.8-live` (retirement of the first is 13 Dec 2026) |
| Label photo, handover, SOP compile | `gemini-3.8-flash` (global) | other current models and regions; when all are at capacity, Gemini Live reads the label and writes the handover, and the compiler builds from the SOP's intent |

`/api/diag/models` and `/api/diag/live` show which models this project can reach right now.

## Runbook (demo)

Links: technician `/`, approver `/approve`, console `/console`, each with `?token=<token>` (printed by `deploy.sh`).

1. **Start clean.** Console → Settings → **Start a clean demo**. Earlier jobs are archived (kept with their
   evidence), approvals cleared, and the three sample faults restored. Scenario `freeze` routes every job to L2.
2. **Technician phone, with earphones** (the speaker can otherwise feed the agent's voice back into the mic).
   Tap **Start job** on the fault you mean, then **Tap to talk**.

   | Fault | Say | Label photo |
   |---|---|---|
   | Failed disk | *"B pathinaaru rack la ezhu slot"* or *"Rack B 16, slot 7"* | `S/N SN7007X4417` |
   | Power supply failed | *"Rack B 16, power supply B"* | `S/N PS22B9032` |
   | SFP no light | *"Rack C 04, port 14"* | `S/N SFP32G014288` |

3. **Approver:** open the approver link, enter a name, **Approve**.
4. **Technician:** photograph the label, let the read-back finish, say **"aama"** (or "yes"). Four writes follow,
   each read back.
5. **Console → Evidence:** **Verify evidence chain**, **Generate handover outputs**.
6. **Safety moments worth showing:** say a healthy slot (*"slot 5"*) and the job is refused; talk over the
   read-back and your yes does not count until it is read again; Settings → scenario `rebuild` and the drive
   pull is refused.
7. **SOP library:** paste a new SOP (any of `sops/*.md`, or your own), **Compile and test**, then
   **Approve and publish**.

When every fault is resolved, the technician home shows **Reset demo data**.

## Screens

- `/` technician phone: open faults, Start job / Resume, live step rail, label photo, read-back, safety stop, typed fallback.
- `/approve` L2 phone: checks RackSide ran, note for the record, Approve / Reject (works while the technician is offline).
- `/console` operations: Overview (jobs, safety stops, approvals, voice latency), Evidence (timeline, six checks, chain verify, JSON download, handover outputs), SOP library (compile, self-tests, publish), Settings (default mode, photo threshold, spoken read-back, scenario, models).

The app UI is English. The technician speaks to the voice agent in Tamil, English or Tanglish.

## Proof tools

| Tool | What it proves | Needs cloud |
|---|---|---|
| `pytest -q` | 62 tests: attacks on each check, integrity, SOP self-tests, live-message handling, model fallbacks, every bug found in live testing | no |
| `tools/proof_report.py` | Same, plus mutation testing: each check switched off makes tests fail | no |
| `tools/simulate.py` | Any scenario end to end, printed as a timeline | no |
| `tools/noise_bench.py` | Correct / asked again / wrong per noise level, with latency (`bench/RECORDING_SCRIPT.md`) | yes |
| `tools/compile_eval.py` | Compiler output vs reference graphs and reference tests; `--blind` for an unseen SOP | yes |
| `tools/verify_evidence.py --tamper-demo` | A live run's evidence chain, and detection of an edited entry | no / URL |

## Layout

```
rackside/engine.py      step engine and the six checks
rackside/graph.py       graph validation, hashing, HMAC signing
rackside/compiler.py    sanitise -> validate -> safety lint -> self-tests; accuracy scoring
rackside/gemini.py      label reading, SOP compiler and handover summaries; model/region fallback; Live fallback
rackside/gateway.py     FastAPI + WebSocket bridge to Gemini Live; console and approval APIs
rackside/mocks.py       synthetic CMDB, array, switch, PSU, change, ticketing and RMA systems
graphs/                 signed reference graphs and their self-tests
sops/                   the three source SOPs (synthetic)
```

## Notes and limits

- All data is synthetic. No employer systems, names or data are used.
- Graphs are signed with a development key unless `RACKSIDE_SIGNING_KEY` is set. If you set it, re-sign:
  `python tools/sign_graph.py --all --approver "<name>"`.
- The voice loop calls the Gemini Live API directly through `google-genai` for the lowest latency; the engine
  sits behind it as the tool layer.
- Response latency in the UI is measured from the last transcribed user words to the first agent audio chunk;
  it slightly underestimates end-of-speech latency.
- One Cloud Run instance by design: live sessions and pending approvals share in-process state.
