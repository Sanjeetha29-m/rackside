const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
let ws, mic, player, micOn = false, view = null, voiceUp = false, voiceState = '';
const VOICE = { connecting: 'Connecting', ready: 'Tap to talk to start', listening: 'Listening', speaking: 'RackSide is speaking', reconnecting: 'Reconnecting', unavailable: 'Voice offline' };
function setVoice(st) { voiceState = st; const d = document.getElementById('vsDot'); if (!d) return; d.className = 'dot s8 v-' + st; document.getElementById('vsText').textContent = VOICE[st] || st; }

// ---------------- home
async function loadHome() {
  const [faults, ov, runs] = await Promise.all([
    fetch('/api/faults').then(r => r.json()), fetch('/api/overview').then(r => r.json()), fetch('/api/runs?limit=30').then(r => r.json())]);
  $('hFaults').textContent = faults.length; $('hWait').textContent = ov.waiting_for_l2; $('hStops').textContent = ov.safety_stops;
  $('jobs').innerHTML = faults.length ? faults.map(f => `
    <div class="wo"><span class="stripe ${f.severity === 'critical' ? 'critical' : 'major'}"></span>
      <div><h3>${esc(f.title)}</h3><div class="where">${esc(f.location)}</div><div class="code">${esc(f.code)}</div></div>
      <button class="small${f.severity === 'critical' ? '' : ' ghost'}" data-start="${esc(f.graph_id)}">Start job</button></div>`).join('')
    : `<div class="wo"><span class="stripe done"></span><div><h3>All faults resolved</h3><div class="code" style="font-family:inherit;font-size:13px;color:var(--muted)">This is a demo site. Restore the three sample faults to run another job; earlier jobs stay in the audit store.</div></div>
       <button class="small" id="demoReset">Reset demo data</button></div>`;
  const rb = $('demoReset');
  if (rb) rb.onclick = async () => { rb.disabled = true; rb.textContent = 'Resetting…'; await fetch('/api/demo/reset', { method: 'POST' }); loadHome(); };
  $('history').innerHTML = runs.length ? runs.map(r => `
    <div class="wo"><span class="stripe ${stripeFor(r.status)}"></span>
      <div><h3>${esc(r.title)}</h3><div class="where">${esc(r.location || '')}</div><div class="code">${esc(r.run_id)}</div></div>
      <div style="display:flex;flex-direction:column;align-items:flex-end;gap:8px"><span class="state">${esc(statusText(r.status))}</span>
      ${['done', 'blocked', 'rolled_back', 'verification_failed'].includes(r.status) ? '' : `<button class="ghost small" data-resume="${esc(r.run_id)}">Resume</button>`}</div></div>`).join('')
    : '<p class="empty pad">No jobs yet today.</p>';
}
const stripeFor = (s) => ({ done: 'done', blocked: 'stopped', verification_failed: 'stopped', rolled_back: 'stopped', approval_pending: 'waiting', awaiting_approval: 'waiting' }[s] || 'current');
const dotFor = (s) => ({ done: 'd-done', blocked: 'd-stopped', verification_failed: 'd-stopped', rolled_back: 'd-stopped', approval_pending: 'd-waiting', awaiting_approval: 'd-waiting' }[s] || 'd-current');
const statusText = (s) => ({ done: 'Done', blocked: 'Stopped', verification_failed: 'Alert raised', rolled_back: 'Undone', approval_pending: 'Waiting for L2', awaiting_approval: 'Waiting for L2', awaiting_photo: 'Label photo', ready_to_act: 'Read-back', need_fields: 'Identify' }[s] || s);
document.querySelectorAll('[data-tab]').forEach(b => b.onclick = () => {
  document.querySelectorAll('[data-tab]').forEach(x => x.setAttribute('aria-selected', x === b));
  $('jobs').hidden = b.dataset.tab !== 'jobs'; $('history').hidden = b.dataset.tab !== 'history';
});
document.addEventListener('click', (e) => {
  const s = e.target.closest('[data-start]'); if (s) openJob({ graph: s.dataset.start });
  const r = e.target.closest('[data-resume]'); if (r) openJob({ run_id: r.dataset.resume });
});

// ---------------- job
function openJob(params) {
  $('home').hidden = true; $('job').hidden = false; $('err').textContent = '';
  const proto = location.protocol === 'https:' ? 'wss' : 'ws';
  const lv = new URLSearchParams(location.search).get('live'); if (lv) params.live = lv;  // diagnostics only
  ws = new WebSocket(`${proto}://${location.host}/ws/tech?${new URLSearchParams(params)}`);
  ws.binaryType = 'arraybuffer';
  player = new Player();
  player.onidle = () => { if (voiceState === 'speaking') setVoice(micOn ? 'listening' : 'ready'); };
  voiceUp = false; setVoice('connecting');
  ws.onmessage = (e) => {
    if (typeof e.data !== 'string') { player.play(e.data); setVoice('speaking'); return; }
    const m = JSON.parse(e.data);
    if (m.type === 'state') render(m.view);
    else if (m.type === 'voice') { voiceUp = m.state === 'ready'; setVoice(m.state === 'ready' ? (micOn ? 'listening' : 'ready') : m.state); if (m.message) $('err').textContent = m.message; else if (voiceUp) $('err').textContent = ''; }
    else if (m.type === 'turn_complete' && !player.sources.length) setVoice(micOn ? 'listening' : 'ready');
    else if (m.type === 'interrupted') player.flush();
    else if (m.type === 'photo_result') photoResult(m.result);
    else if (m.type === 'error') $('err').textContent = m.message;
  };
  ws.onclose = () => { stopMic(); setVoice('unavailable'); if (!$('job').hidden) $('err').textContent = 'Connection closed. Go back and resume the job from History.'; };
}
function render(v) {
  view = v;
  $('jTitle').textContent = v.title; $('jLoc').textContent = (v.asset && (v.asset.array_id || v.asset.switch_id)) || ''; $('jMode').textContent = v.mode;
  const a = v.asset, h = v.heard || {}, unit = v.graph_id === 'sfp_replacement' ? 'port' : v.graph_id === 'psu_replacement' ? 'psu' : 'slot';
  $('tagUnitLabel').textContent = { port: 'Port', psu: 'PSU', slot: 'Slot' }[unit];
  $('tag').classList.toggle('blank', !a);
  $('tagId').textContent = a ? a.asset_id : (h.rack || h[unit] ? 'Heard, not yet found in the CMDB' : 'Asset not identified yet');
  $('tagRack').textContent = (a && a.rack) || h.rack || '–';
  $('tagUnit').textContent = (a && a.slot) || h[unit] || '–';
  $('tagSerial').textContent = (a && a.serial) || '–';
  $('rail').innerHTML = v.steps.map((s, i) => `<li class="step ${s.state}"><span class="num">${String(i + 1).padStart(2, '0')}</span><span class="n">${esc(s.name)}</span><span class="d">${esc(s.detail)}</span></li>`).join('');
  $('prompt').textContent = v.prompt;
  const st = v.status, rb = v.readback;
  $('photoCard').hidden = st !== 'awaiting_photo';
  $('rbCard').hidden = !(st === 'ready_to_act' && rb);
  if (rb) { $('rbRack').textContent = rb.rack; $('rbSlot').textContent = rb.slot; $('rbSerial').textContent = rb.serial_last4; $('rbText').textContent = rb.text;
    $('rbActions').innerHTML = rb.actions.map(a => `<li>${esc(a)}</li>`).join(''); }
  const stopped = ['blocked', 'verification_failed', 'rolled_back'].includes(st);
  $('stopCard').hidden = !stopped;
  if (stopped) { $('stopReason').textContent = v.block_reason || v.prompt;
    $('stopBy').textContent = { technician: 'Stopped by you', human: 'Rejected by L2', verify: 'Stopped by the label check' }[v.block_check] || 'Stopped by a safety check'; }
  $('doneCard').hidden = st !== 'done'; if (st === 'done') $('doneText').textContent = v.prompt;
  $('promptCard').hidden = stopped || st === 'done';
  $('stop').hidden = stopped || st === 'done';
}
function photoResult(r) {
  $('photoResult').innerHTML = r.match ? `<span style="color:var(--grn)">Serial matches the CMDB:</span> <span class="mono">${esc(r.read.serial)}</span> (confidence ${esc(r.confidence)})`
    : r.read ? `<span style="color:#FF8A7E">No match.</span> Read <span class="mono">${esc(r.read.serial || 'nothing')}</span>, expected <span class="mono">${esc(r.expected && r.expected.serial)}</span>.${r.say ? ' ' + esc(r.say) : ''}` : `<span style="color:#FF8A7E">${esc(r.error || r.reason || 'The label could not be checked.')}</span>`;
  $('photo').value = '';
}
$('photo').onchange = async (e) => {
  const file = e.target.files[0]; if (!file) return;
  $('photoResult').textContent = 'Reading the label…';
  const img = await createImageBitmap(file);
  const k = Math.min(1, 1600 / Math.max(img.width, img.height));
  const c = document.createElement('canvas'); c.width = Math.round(img.width * k); c.height = Math.round(img.height * k);
  c.getContext('2d').drawImage(img, 0, 0, c.width, c.height);
  ws.send(JSON.stringify({ type: 'photo', data: c.toDataURL('image/jpeg', 0.9).split(',')[1], mime: 'image/jpeg' }));
  e.target.value = '';
};
async function startMic() {
  try { mic = new MicCapture((b) => { if (ws && ws.readyState === 1) ws.send(b); }); await mic.start(); }
  catch (err) { $('err').textContent = 'Microphone blocked. Allow microphone access in the browser, or type instead.'; return; }
  micOn = true; if (voiceUp && voiceState !== 'speaking') setVoice('listening'); $('mic').classList.add('on'); $('mic').textContent = 'Mute mic'; $('mic').setAttribute('aria-pressed', 'true');
}
function stopMic() { if (mic) mic.stop(); micOn = false; if (voiceState === 'listening') setVoice('ready'); $('mic').classList.remove('on'); $('mic').textContent = 'Tap to talk'; $('mic').setAttribute('aria-pressed', 'false'); }
$('mic').onclick = () => micOn ? stopMic() : startMic();
$('stop').onclick = () => { if (ws && ws.readyState === 1) ws.send(JSON.stringify({ type: 'stop' })); };
$('reread').onclick = () => { if (ws && ws.readyState === 1) ws.send(JSON.stringify({ type: 'reread' })); };
$('typeForm').onsubmit = (e) => { e.preventDefault(); const t = $('typed').value.trim(); if (!t || !ws) return; ws.send(JSON.stringify({ type: 'text', text: t })); $('typed').value = ''; };
$('back').onclick = () => { stopMic(); if (ws) ws.close(); ws = null; $('job').hidden = true; $('home').hidden = false; loadHome(); };
loadHome();
