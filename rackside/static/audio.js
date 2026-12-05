// Microphone capture at 16 kHz PCM16 and playback of 24 kHz PCM16 from Gemini Live.
const WORKLET = `
class Pcm16 extends AudioWorkletProcessor {
  constructor(){ super(); this.buf = new Int16Array(640); this.n = 0; }   // 40 ms frames
  process(inputs){
    const ch = inputs[0][0];
    if (ch) for (let i = 0; i < ch.length; i++) {
      const s = Math.max(-1, Math.min(1, ch[i]));
      this.buf[this.n++] = s < 0 ? s * 0x8000 : s * 0x7fff;
      if (this.n === this.buf.length) { this.port.postMessage(this.buf.slice().buffer, []); this.n = 0; }
    }
    return true;
  }
}
registerProcessor('pcm16', Pcm16);`;

class MicCapture {
  constructor(onChunk) { this.onChunk = onChunk; this.ctx = null; }
  async start() {
    this.ctx = new AudioContext({ sampleRate: 16000 });
    const url = URL.createObjectURL(new Blob([WORKLET], { type: 'application/javascript' }));
    await this.ctx.audioWorklet.addModule(url);
    this.stream = await navigator.mediaDevices.getUserMedia({
      audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true, autoGainControl: true } });
    const src = this.ctx.createMediaStreamSource(this.stream);
    this.node = new AudioWorkletNode(this.ctx, 'pcm16');
    this.node.port.onmessage = (e) => this.onChunk(e.data);
    src.connect(this.node);
  }
  stop() {
    if (this.stream) this.stream.getTracks().forEach(t => t.stop());
    if (this.ctx) this.ctx.close();
    this.ctx = null;
  }
}

class Player {
  constructor() { this.ctx = new AudioContext({ sampleRate: 24000 }); this.t = 0; this.sources = []; }
  play(arrayBuffer) {
    const pcm = new Int16Array(arrayBuffer);
    const f = new Float32Array(pcm.length);
    for (let i = 0; i < pcm.length; i++) f[i] = pcm[i] / 0x8000;
    const b = this.ctx.createBuffer(1, f.length, 24000);
    b.copyToChannel(f, 0);
    const s = this.ctx.createBufferSource();
    s.buffer = b; s.connect(this.ctx.destination);
    const start = Math.max(this.ctx.currentTime + 0.02, this.t);
    s.start(start); this.t = start + b.duration;
    this.sources.push(s);
    s.onended = () => { this.sources = this.sources.filter(x => x !== s); if (!this.sources.length && this.onidle) this.onidle(); };
  }
  flush() {  // barge-in: stop talking immediately
    this.sources.forEach(s => { try { s.stop(); } catch (_) {} });
    this.sources = []; this.t = 0;
    if (this.onidle) this.onidle();
  }
}
