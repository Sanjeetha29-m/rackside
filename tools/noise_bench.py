"""Noise benchmark: does RackSide resolve the right asset in data-hall noise?

Input
  bench/utterances.csv   columns: file,rack,slot   (16 kHz mono WAV per row)
  bench/fan_noise.wav    a recording of data-hall / server fan noise (16 kHz mono)

For every utterance and every signal-to-noise ratio, the speech is mixed with
fan noise, streamed to Gemini Live in real time (40 ms frames), and the
engine's decision is recorded:
  correct    - the engine accepted exactly the expected rack and slot
  wrong      - the engine accepted a different value (a dangerous error)
  abstained  - nothing accepted; the agent asked again (the safe failure)

    python tools/noise_bench.py --snr 20 10 5 0 --out bench/results.json

Convert phone recordings first:  ffmpeg -i in.m4a -ac 1 -ar 16000 out.wav
"""
import argparse, asyncio, csv, json, os, statistics, sys, time, wave
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from google import genai
from google.genai import types
from rackside.engine import Engine
from rackside.graph import graph_hash, load_signed
from rackside.live_tools import SYSTEM_INSTRUCTION, TOOLS
from rackside.mocks import MockEnterprise
from rackside.store import MemoryStore

SR = 16000
FRAME = 640  # 40 ms


def read_wav(p):
    with wave.open(str(p)) as w:
        assert w.getframerate() == SR and w.getnchannels() == 1 and w.getsampwidth() == 2, f"{p}: need 16 kHz mono PCM16"
        return np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype(np.float32)


def mix(speech, noise, snr_db, rng):
    if len(noise) < len(speech):
        noise = np.tile(noise, int(np.ceil(len(speech) / len(noise))))
    start = rng.integers(0, len(noise) - len(speech) + 1)
    n = noise[start:start + len(speech)]
    ps, pn = np.mean(speech ** 2) + 1e-9, np.mean(n ** 2) + 1e-9
    n = n * np.sqrt(ps / (pn * 10 ** (snr_db / 10)))
    out = speech + n
    peak = np.max(np.abs(out))
    if peak > 32000:
        out *= 32000 / peak
    return out.astype(np.int16)


async def one(client, model, pcm: np.ndarray, timeout=15.0):
    store = MemoryStore()
    g = load_signed("disk_replacement")
    eng = Engine(store, MockEnterprise(store, "clean"), g, graph_hash(g))
    cfg = types.LiveConnectConfig(
        response_modalities=["AUDIO"], system_instruction=SYSTEM_INSTRUCTION, tools=TOOLS,
        input_audio_transcription=types.AudioTranscriptionConfig(),
        output_audio_transcription=types.AudioTranscriptionConfig())
    result = {"accepted": {}, "rejected": {}, "transcript": "", "latency_ms": None}
    async with client.aio.live.connect(model=model, config=cfg) as s:
        async def send():
            silence = np.zeros(SR * 2, dtype=np.int16)
            for chunk in (pcm, silence):
                for i in range(0, len(chunk), FRAME):
                    await s.send_realtime_input(audio=types.Blob(data=chunk[i:i + FRAME].tobytes(),
                                                                 mime_type="audio/pcm;rate=16000"))
                    await asyncio.sleep(FRAME / SR)
                if chunk is pcm:
                    result["_end"] = time.perf_counter()

        async def recv():
            async for msg in s.receive():
                sc = msg.server_content
                if sc and sc.input_transcription and sc.input_transcription.text:
                    eng.add_user_text(sc.input_transcription.text)
                    result["transcript"] += sc.input_transcription.text
                if msg.tool_call:
                    resps = []
                    for fc in msg.tool_call.function_calls:
                        r = eng.call(fc.name, dict(fc.args or {}))
                        resps.append(types.FunctionResponse(id=fc.id, name=fc.name, response=r))
                        if fc.name == "submit_fields":
                            if result["latency_ms"] is None and "_end" in result:
                                result["latency_ms"] = round((time.perf_counter() - result["_end"]) * 1000)
                            result["accepted"].update(r.get("accepted", {}))
                            result["rejected"].update(r.get("rejected", {}))
                    await s.send_tool_response(function_responses=resps)
                    if result["accepted"].get("rack") and result["accepted"].get("slot"):
                        return

        sender = asyncio.create_task(send())
        try:
            await asyncio.wait_for(recv(), timeout)
        except asyncio.TimeoutError:
            pass
        sender.cancel()
    result.pop("_end", None)
    return result


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--utterances", default="bench/utterances.csv")
    ap.add_argument("--noise", default="bench/fan_noise.wav")
    ap.add_argument("--snr", type=float, nargs="+", default=[20, 10, 5, 0])
    ap.add_argument("--out", default="bench/results.json")
    ap.add_argument("--seed", type=int, default=7)
    a = ap.parse_args()
    client = genai.Client(vertexai=True, project=os.environ.get("GOOGLE_CLOUD_PROJECT"),
                          location=os.environ.get("LIVE_LOCATION", "us-central1"))
    model = os.environ.get("LIVE_MODEL", "gemini-live-2.5-flash-native-audio")
    rows = list(csv.DictReader(open(a.utterances)))
    noise = read_wav(a.noise)
    rng = np.random.default_rng(a.seed)
    base = Path(a.utterances).parent
    runs = []
    for snr in a.snr:
        for r in rows:
            pcm = mix(read_wav(base / r["file"]), noise, snr, rng)
            res = await one(client, model, pcm)
            exp = {"rack": r["rack"].upper(), "slot": str(r["slot"])}
            got = {k: res["accepted"].get(k) for k in exp}
            outcome = ("correct" if got == exp else
                       "wrong" if any(v and v != exp[k] for k, v in got.items()) else "abstained")
            runs.append({"snr_db": snr, "file": r["file"], "expected": exp, "got": got, "outcome": outcome,
                         "latency_ms": res["latency_ms"], "transcript": res["transcript"]})
            print(f"SNR {snr:>4} dB  {r['file']:<28} {outcome:<9} {res['latency_ms']} ms  “{res['transcript'][:60]}”")
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    Path(a.out).write_text(json.dumps(runs, indent=2, ensure_ascii=False))
    print("\n| SNR (dB) | correct | abstained (asked again) | wrong | median latency | p90 latency |")
    print("|---|---|---|---|---|---|")
    for snr in a.snr:
        rs = [x for x in runs if x["snr_db"] == snr]
        lat = sorted(x["latency_ms"] for x in rs if x["latency_ms"] is not None)
        p90 = lat[int(0.9 * (len(lat) - 1))] if lat else None
        c = lambda o: sum(x["outcome"] == o for x in rs)
        print(f"| {snr:g} | {c('correct')}/{len(rs)} | {c('abstained')}/{len(rs)} | {c('wrong')}/{len(rs)} | "
              f"{statistics.median(lat) if lat else '-'} ms | {p90 if p90 is not None else '-'} ms |")


if __name__ == "__main__":
    asyncio.run(main())
