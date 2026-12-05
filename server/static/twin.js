'use strict';
// RDL 디지털 트윈 클라이언트 — WebSocket 하나로 상태 수신과 제어를 처리하고,
// 텔레메트리 사이를 requestAnimationFrame으로 보간해 실물 움직임을 그린다.

const $ = (id) => document.getElementById(id);
const FSM = ['LOCKED', 'UNLOCKING', 'UNLOCKED', 'LOCKING', 'LOCKOUT', 'MANUAL'];
const MOTION = new Set(['UNLOCK', 'LOCK', 'SERVO']);

let ws = null, tlm = null, rtt = null, serialRtt = null, link = false, armed = false, paused = false;
let counters = {}, tlmTimes = [], lastMonTlm = 0;
let pending = null, cmdN = 0, flowT0 = 0, lastFlowAt = 0;
const flow = [];
const keypadOrder = '123A456B789C*0#D';
let mode = 'overview', simulationAvailable = false, rfidPoll = false;
let lastTlmAt = -Infinity;
let simActive = false, simMuted = false;
const simMessages = {
  START: '시험 시작 · 60초 안에 현장 키패드에서 *23#을 입력하면 시험용 PIN을 등록할 수 있습니다.',
  ENTER_PIN: '현장 키패드에서 숫자 1~6자리 입력 후 #을 누르세요.',
  PIN_SAVED: '시험용 PIN 저장 · PIN 뒤 #을 누르거나 RFID 태그를 대세요.',
  PIN_LENGTH: 'PIN은 숫자 1~6자리입니다. 다시 입력한 뒤 #을 누르세요.',
  PIN_CANCELLED: 'PIN 등록 입력이 취소됐습니다.',
  PIN_WRONG: '시험용 PIN이 일치하지 않습니다.',
  PIN_BLOCKED: '입력 오류 5회 · PIN 입력이 30초간 제한됩니다.',
  READY: '시험 대기 · PIN 뒤 #을 누르거나 RFID 태그를 대세요.',
  NO_PIN: '시험용 PIN 미등록 · RFID로 시험하거나 시험을 다시 시작해 PIN을 등록하세요.',
  WAIT_REED: '열림 구동 · 10초 안에 리드 스위치를 붙이세요. 시작부터 붙어 있으면 뗐다가 붙이세요.',
  REED_OK: '리드 감지 · 녹색 LED 5초 점등',
  OPEN: '녹색 LED 종료 · 문이 닫힌 상태에서 *를 한 번 누르면 잠금 복귀',
  REED_TIMEOUT: '리드 감지 시간 초과 · 부저 5회 후 잠금 복귀',
  RETURN: '잠금 위치 복귀 중',
  STAR_LOCK: '잠금 복귀 · 녹색 LED 2초 점멸 후 부저 1회',
  STOPPING: '시험 종료 · 서보를 0°로 복귀 중',
  STOP: '모의 시험 종료',
  NOT_READY: 'PIN 등록을 마친 뒤 RFID 태그를 다시 대세요.',
};
function showSimulationStatus(status) {
  if (status === 'START' || status === 'STOP') simActive = status === 'START';
  if (status === 'MUTE_ON' || status === 'MUTE_OFF') {
    simMuted = status === 'MUTE_ON';
  } else {
    $('simStatus').textContent = simMessages[status] || '';
  }
  updateButtons();
}

function showKey(event) {
  const key = event === 'STAR' ? '*' : event === 'HASH' ? '#' : event;
  const digit = key === 'DIGIT';
  $('lastKey').textContent = digit ? '●' : (keypadCells.has(key) ? key : '—');
  for (const [label, cell] of keypadCells) cell.classList.toggle('pressed', label === key);
  if (digit) {
    keypad.classList.add('hit');
    clearTimeout(keyFlash);
    keyFlash = setTimeout(() => keypad.classList.remove('hit'), 160);
  }
}

function setMode(next) {
  if (mode === 'developer' && next !== 'developer' && armed) {
    send({ t: 'arm', on: false });
    armed = false;
    $('arm').checked = false;
  }
  mode = next;
  const dev = next === 'developer';
  const simulation = next === 'simulation';
  for (const element of document.querySelectorAll('[data-developer]')) element.hidden = !dev;
  $('simulationControls').hidden = !simulation;
  $('developerMode').setAttribute('aria-pressed', String(dev));
  $('simulationMode').setAttribute('aria-pressed', String(simulation));
  updateButtons();
}

async function pollRfid() {
  if (!simulationAvailable || rfidPoll) return;
  rfidPoll = true;
  const field = $('rfidStatus');
  try {
    const res = await fetch('/api/hardware-test', { cache: 'no-store', signal: AbortSignal.timeout(3000) });
    if (!res.ok) throw new Error('RFID status unavailable');
    const s = await res.json();
    const board = s.version ? (mode === 'developer' ? 'RC522 SPI ' + s.version : '연결됨') : '연결 확인 중';
    const last = s.last_card ? ' · 최근 태그 ' + new Date(s.last_card * 1000).toLocaleTimeString() : '';
    const current = s.card ? '태그 감지' : '태그를 가까이 대세요';
    field.textContent = s.error || [board, current].join(' · ') + last;
  } catch {
    field.textContent = 'RFID 상태 갱신 실패';
  } finally {
    rfidPoll = false;
  }
}

setInterval(pollRfid, 750);

const disp = { servo: 0, door: 0, dist: 200 };

// ── 화면 준비 ───────────────────────────────────────────
const keypad = $('keypad');
const keypadCells = new Map();
let keyFlash;
for (const key of keypadOrder) {
  const cell = document.createElement('div');
  cell.textContent = key;
  keypad.appendChild(cell);
  keypadCells.set(key, cell);
}
const fsmBox = $('fsmChips');
FSM.forEach((n) => { const s = document.createElement('span'); s.textContent = n; s.dataset.n = n; fsmBox.appendChild(s); });

function clock(ts) {
  const d = ts ? new Date(ts * 1000) : new Date();
  const p = (n, w = 2) => String(n).padStart(w, '0');
  return `${p(d.getHours())}:${p(d.getMinutes())}:${p(d.getSeconds())}.${p(d.getMilliseconds(), 3)}`;
}

// ── WebSocket ───────────────────────────────────────────
function connect() {
  ws = new WebSocket((location.protocol === 'https:' ? 'wss://' : 'ws://') + location.host + '/ws');
  ws.onopen = () => setWs(true);
  ws.onclose = (e) => {
    setWs(false);
    if (e.code === 4401) { location.href = '/login'; return; }
    setTimeout(connect, 1000);
  };
  ws.onmessage = (e) => { try { handle(JSON.parse(e.data)); } catch (err) { console.error(err); } };
}
function send(obj) { if (ws && ws.readyState === 1) { ws.send(JSON.stringify(obj)); return true; } return false; }
function setWs(on) {
  const el = $('wsState');
  el.textContent = on ? 'WebSocket 연결' : 'WebSocket 재연결 중';
  el.className = on ? 'pill' : 'pill bad';
  if (!on) {
    pending = null;
    armed = false;
    $('arm').checked = false;
    showKey(null);
    updateButtons();
  }
}
setInterval(() => send({ t: 'ping', ts: performance.now() }), 1000);

function handle(m) {
  switch (m.t) {
    case 'hello': {
      const via = $('via');
      via.textContent = m.via === 'Tailscale' ? 'Tailscale 경유' : `접속: ${m.via}`;
      via.className = m.via === 'Tailscale' ? 'chip ok' : 'chip';
      link = m.link; counters = m.counters || {}; serialRtt = m.serial_rtt_ms;
      setLink();
      if (m.tlm) applyTlm(m.tlm);
      if (!m.camera) camOff();
      simulationAvailable = !!m.hardware_test;
      $('simulationMode').hidden = !simulationAvailable;
      $('rfidStatus').textContent = simulationAvailable ? '연결 확인 중' : '미설정';
      if (!simulationAvailable && mode === 'simulation') setMode('overview');
      simActive = !!m.simulation?.active;
      simMuted = !!m.simulation?.muted;
      showSimulationStatus(m.simulation?.status);
      if (simulationAvailable) pollRfid();
      break;
    }
    case 'pong': rtt = Math.round(performance.now() - m.ts); break;
    case 'tlm':
      applyTlm(m);
      if (performance.now() - lastMonTlm >= 1000) { lastMonTlm = performance.now(); mon('rx', m.raw, tlmNote(m), '', false, m.ts); }
      break;
    case 'evt': {
      if (simulationAvailable && m.src === 'SIM') showSimulationStatus(m.msg);
      if (m.src === 'SYS' && m.msg === 'BOOT') {
        showKey(null);
        simActive = simMuted = false;
        showSimulationStatus(null);
      }
      const warn = /실패|차단|장시간|잠금 중|중단/.test(m.msg);
      mon('rx', m.raw, `이벤트 — ${m.src} ${m.msg}`, '', warn, m.ts);
      addFlow(`아두이노 이벤트 — ${m.src} "${m.msg}"`, warn ? 'warn' : 'rx', !pending);
      break;
    }
    case 'raw': {
      const isPing = /,PING\*/.test(m.raw) || /,PING,OK,PONG/.test(m.raw);
      mon(m.dir, m.raw, m.err ? `수신 오류 ${m.err}` : (m.dir === 'tx' ? txNote(m.raw) : '응답'), '', !!m.err, m.ts);
      if (m.dir === 'tx' && pending && !isPing) addFlow(`라즈베리파이 → 아두이노 ${shortRaw(m.raw)}`, 'tx');
      break;
    }
    case 'key': showKey(m.key); break;
    case 'res': onRes(m); break;
    case 'link':
      link = m.uno === 'up'; setLink();
      if (!link) showKey(null);
      updateButtons();
      addFlow(`현장장치 연결 ${link ? '복구' : '끊김'}`, link ? 'rx' : 'warn', true);
      break;
    case 'stats': counters = m.counters || counters; serialRtt = m.serial_rtt_ms; break;
    case 'armed': armed = !!m.on; $('arm').checked = armed; updateButtons(); break;
  }
}

function setLink() {
  const c = $('unoChip');
  c.textContent = link ? '아두이노 연결' : '아두이노 끊김';
  c.className = link ? 'chip ok' : 'chip bad';
}

// ── 텔레메트리 반영 ─────────────────────────────────────
function applyTlm(m) {
  tlm = m;
  const now = lastTlmAt = performance.now();
  tlmTimes.push(now);
  while (tlmTimes.length && now - tlmTimes[0] > 1000) tlmTimes.shift();
  $('dots').textContent = '●'.repeat(Math.min(m.keys, 8)) + '○'.repeat(Math.max(0, 4 - m.keys));
  $('ledG').className = 'led' + (m.led_g ? ' g-on' : '');
  $('ledR').className = 'led' + (m.led_r ? ' r-on' : '');
  $('buzz').className = 'led buzz' + (m.buzzer ? ' on' : '');
  $('greenText').textContent = m.led_g ? 'ON' : 'OFF';
  $('redText').textContent = m.led_r ? 'ON' : 'OFF';
  $('buzzText').textContent = m.buzzer ? 'ON' : 'OFF';
  $('doorText').textContent = m.door_open ? '리드 열림' : '리드 닫힘';
  $('fsmText').textContent = m.fsm;
  fsmBox.querySelectorAll('span').forEach((s) => s.classList.toggle('on', s.dataset.n === m.fsm));
  const lockLabels = { LOCKED: '잠금 위치', UNLOCKED: '해제 위치', LOCKOUT: 'PIN 입력 제한',
    UNLOCKING: '해제 중', LOCKING: '잠금 중', MANUAL: '수동 위치' };
  $('lockText').textContent = lockLabels[m.fsm] || '—';
  $('lockText').style.color = m.fsm === 'UNLOCKED' ? 'var(--green)' : m.locked ? 'var(--red)' : 'var(--ink)';
  $('servoCmd').textContent = m.servo;
  $('distText').textContent = m.dist >= 999 ? '측정값 없음' : `${m.dist} cm`;
  $('distText').style.color = m.dist <= 50 ? 'var(--amber)' : 'var(--ink)';
  $('sessText').textContent = m.dist >= 999 ? '' : (m.dist <= 50 ? '접근 감지' : '');
  $('doorCycle').textContent = describe(m);
  $('nowText').textContent = describe(m);
}

function describe(m) {
  let s;
  switch (m.fsm) {
    case 'UNLOCKING': s = `서보 구동 중 — 빗장 해제 (지령 ${m.servo}°)`; break;
    case 'LOCKING': s = `서보 구동 중 — 빗장 잠금 (지령 ${m.servo}°)`; break;
    case 'UNLOCKED':
      if (simActive) s = '모의 시험 열림 상태';
      else if (m.door_open) s = '문 열림 · 닫힘 감지 대기';
      else if (m.relock_wait === 1) s = `해제 · 문을 열지 않으면 ${m.relock_s}초 후 재잠금`;
      else if (m.relock_wait === 2) s = `문 닫힘 · ${m.relock_s}초 후 자동 잠금`;
      else s = '해제 위치';
      break;
    case 'MANUAL': s = `서보 수동 위치 · ${m.servo}°`; break;
    case 'LOCKOUT': s = '입력 차단 — 키패드 오입력 5회, 원격 제어는 가능'; break;
    default: s = m.door_open ? '잠금 지령 상태에서 문 열림 감지' : '문 닫힘 · 잠금 위치 지령';
  }
  if (m.keys > 0) s += ` · 키 입력 중 (${m.keys}자리)`;
  if (m.fails > 0) s += ` · 연속 오입력 ${m.fails}/5`;
  if (m.dist <= 50) s += ' · 방문객 감지';
  return s;
}

function tlmNote(m) {
  return `텔레메트리 — ${m.fsm}, 서보 ${m.servo}°, 문짝 ${m.door_open ? '열림' : '닫힘'}, 거리 ${m.dist >= 999 ? '—' : m.dist + ' cm'}`;
}
function txNote(raw) { const p = raw.slice(1).split('*')[0].split(','); return `명령 ${p.slice(2).join(' ')} (번호 ${p[1]})`; }
function shortRaw(raw) { return raw.split('*')[0]; }

// ── 보간 렌더링 ─────────────────────────────────────────
let lastFrame = performance.now();
function approach(v, t, rate) { return v < t ? Math.min(t, v + rate) : v > t ? Math.max(t, v - rate) : v; }
function frame(now) {
  const dt = Math.min(100, now - lastFrame);
  lastFrame = now;
  if (tlm) {
    disp.servo = approach(disp.servo, tlm.servo, 0.4 * dt);        // 서보 램프(약 300°/s)보다 조금 빠르게 따라감
    disp.door = approach(disp.door, tlm.door_open ? 72 : 0, 0.15 * dt);
    const d = tlm.dist >= 999 ? 200 : Math.min(tlm.dist, 200);
    disp.dist = approach(disp.dist, d, 0.3 * dt);
  }
  $('needle').style.transform = `rotate(${disp.servo}deg)`;
  $('leaf').style.transform = `rotate(${disp.door}deg)`;
  $('leaf').classList.toggle('open', disp.servo >= 45);
  const bolt = $('bolt');
  bolt.style.width = (4 + 20 * (1 - disp.servo / 90)).toFixed(1) + 'px';
  bolt.style.background = disp.servo < 45 ? 'var(--red)' : 'var(--green)';
  $('servoNow').textContent = Math.round(disp.servo);
  $('person').style.left = Math.round(28 + disp.dist * 0.9) + 'px';
  const beam = $('beam');
  beam.style.width = Math.round(disp.dist * 0.9) + 'px';
  beam.style.background = disp.dist <= 50 ? 'rgba(161,92,0,.28)' : 'rgba(31,95,191,.16)';
  requestAnimationFrame(frame);
}
requestAnimationFrame(frame);

// ── 동작 로직 흐름 ───────────────────────────────────────
function addFlow(text, kind, maybeNew) {
  const now = performance.now();
  if (maybeNew && now - lastFlowAt > 15000) { flow.length = 0; flowT0 = now; }
  if (!flow.length) flowT0 = now;
  lastFlowAt = now;
  flow.push({ text, kind, t: Math.round(now - flowT0) });
  while (flow.length > 12) flow.shift();
  const ol = $('flow');
  ol.textContent = '';
  flow.forEach((f, i) => {
    const li = document.createElement('li');
    const n = document.createElement('span'); n.className = 'n ' + f.kind; n.textContent = i + 1;
    const tx = document.createElement('span'); tx.textContent = f.text;
    const tt = document.createElement('span'); tt.className = 't'; tt.textContent = `+${f.t} ms`;
    li.append(n, tx, tt);
    ol.appendChild(li);
  });
}

// ── 통신 모니터 ─────────────────────────────────────────
function mon(dir, raw, note, lat, warn, ts) {
  if (paused) return;
  const tb = $('mon');
  const tr = document.createElement('tr');
  const label = dir === 'tx' ? '→UNO' : dir === 'ws' ? 'WEB→' : 'UNO→';
  [[clock(ts), ''], [label, dir], [raw || '', ''], [note, 'note' + (warn ? ' err' : '')], [lat || '', 'r']].forEach(([v, c]) => {
    const td = document.createElement('td'); td.textContent = v; if (c) td.className = c; tr.appendChild(td);
  });
  tb.insertBefore(tr, tb.firstChild);
  while (tb.children.length > 200) tb.removeChild(tb.lastChild);
}

// ── 제어 ────────────────────────────────────────────────
function sendCmd(op, extra = {}) {
  if (pending && MOTION.has(op)) return;
  const id = `c${++cmdN}-${Date.now() % 100000}`;
  if (!send({ t: 'cmd', id, op, ...extra })) return;
  pending = { id, op, at: performance.now() };
  flow.length = 0; flowT0 = performance.now();
  addFlow(`웹 → WebSocket 명령 ${op}${extra.arg !== undefined ? ' ' + extra.arg : ''}`, 'tx');
  mon('ws', JSON.stringify({ op, ...extra }), '제어 요청 전송', '', false);
  $('lastCmd').textContent = `${op} 전송 — 응답 대기`;
  updateButtons();
  setTimeout(() => { if (pending && pending.id === id) { pending = null; updateButtons(); $('lastCmd').textContent = `${op} — 응답 없음 (6 s)`; } }, 6000);
}

function onRes(m) {
  const mine = pending && pending.id === m.id;
  if (m.raw) mon('rx', m.raw, `응답 — ${m.op} ${m.ok ? 'OK' : 'ERR'} ${m.msg}`, m.rtt_ms != null ? `${m.rtt_ms} ms` : '', !m.ok, m.ts);
  if (mine || m.raw) addFlow(`응답 ${m.op} ${m.ok ? 'OK' : 'ERR'} "${m.msg}"${m.ms != null ? ` · 서버 처리 ${m.ms} ms` : ''}`, m.ok ? 'rx' : 'warn', !mine);
  if (mine) {
    if ((m.op === 'SIM' || m.op === 'MUTE') && !m.ok) {
      $('simStatus').textContent = (m.op === 'SIM' && m.msg === 'BUSY')
        ? '서보를 0°로 잠근 뒤 다시 시작하세요.'
        : '명령 실패 · ' + m.msg;
    }
    const total = Math.round(performance.now() - pending.at);
    $('lastCmd').textContent = `${m.op} ${m.ok ? '완료' : '실패'} "${m.msg}" · 클릭→응답 ${total} ms` +
      (m.rtt_ms != null ? ` (시리얼 ${m.rtt_ms} ms)` : '') + (m.by ? ` · ${m.by}` : '');
    pending = null;
    updateButtons();
  } else if (m.by && m.op !== 'PING') {
    $('lastCmd').textContent = `${m.by}: ${m.op} ${m.ok ? '완료' : '실패'} "${m.msg}"`;
  }
}

function updateButtons() {
  const busy = !!pending && MOTION.has(pending.op);
  const canSim = simulationAvailable && mode === 'simulation' && link && ws?.readyState === 1 && !pending;
  $('simStart').disabled = !canSim || simActive;
  $('simStop').disabled = !canSim || !simActive;
  $('simMute').disabled = !canSim;
  $('simMute').checked = simMuted;
  $('simIntro').hidden = simActive;
  $('btnUnlock').disabled = busy || simActive; $('btnLock').disabled = busy || simActive;
  $('jog').disabled = !armed || simActive; $('btnJog').disabled = !armed || busy || simActive;
  document.querySelectorAll('.dev').forEach((b) => { b.disabled = !armed || simActive; });
}

$('developerMode').onclick = () => setMode(mode === 'developer' ? 'overview' : 'developer');
$('simulationMode').onclick = () => setMode(mode === 'simulation' ? 'overview' : 'simulation');
$('simStart').onclick = () => sendCmd('SIM', { arg: 'START', confirmed: true });
$('simStop').onclick = () => sendCmd('SIM', { arg: 'STOP' });
$('simMute').onchange = (e) => sendCmd('MUTE', { arg: e.target.checked ? 'ON' : 'OFF' });
$('btnUnlock').onclick = () => sendCmd('UNLOCK');
$('btnLock').onclick = () => sendCmd('LOCK');
$('btnPing').onclick = () => sendCmd('PING');
$('arm').onchange = (e) => { send({ t: 'arm', on: e.target.checked }); };
$('jog').oninput = (e) => { $('jogVal').textContent = e.target.value + '°'; };
$('btnJog').onclick = () => sendCmd('SERVO', { arg: Number($('jog').value) });
document.querySelectorAll('.dev').forEach((b) => {
  b.onclick = () => sendCmd(b.dataset.op, b.dataset.op === 'LED' ? { arg: b.dataset.arg, ms: 1500 } : { ms: 300 });
});
$('btnPause').onclick = () => { paused = !paused; $('btnPause').textContent = paused ? '표시 재개' : '일시정지'; };

// ── 카메라 ──────────────────────────────────────────────
function camOff() { $('camOff').hidden = false; $('cam').hidden = true; }
$('cam').onerror = () => { camOff(); setTimeout(() => { $('cam').hidden = false; $('camOff').hidden = true; $('cam').src = '/stream.mjpg?' + Date.now(); }, 10000); };

// ── 상태값 (4 Hz) ───────────────────────────────────────
setInterval(() => {
  $('rtt').textContent = rtt == null ? '왕복 — ms' : `왕복 ${rtt} ms`;
  const hz = tlmTimes.length;
  $('tlmRate').textContent = `텔레메트리 ${hz} Hz`;
  $('camClock').textContent = clock();
  const t = tlm || {};
  const c = counters || {};
  const rows = [
    ['잠금 상태', tlm ? t.fsm : '—', ''],
    ['아두이노 상태머신', t.fsm || '—', ''],
    ['서보 지령 / 표시', tlm ? `${t.servo}° / ${Math.round(disp.servo)}°` : '—', ''],
    ['초음파 거리', tlm ? (t.dist >= 999 ? '측정 없음' : `${t.dist} cm`) : '—', t.dist <= 50 ? 'warn' : ''],
    ['리드 스위치 (문짝)', tlm ? (t.door_open ? '열림' : '닫힘') : '—', t.door_open ? 'warn' : ''],
    ['연속 오입력', tlm ? `${t.fails} / 5` : '—', t.fails ? 'warn' : ''],
    ['웹 ↔ 라즈베리파이 왕복', rtt == null ? '—' : `${rtt} ms`, ''],
    ['라즈베리파이 ↔ 아두이노 왕복', serialRtt == null ? '—' : `${serialRtt} ms`, ''],
    ['체크섬 오류 / 재전송 / 무응답', `${c.cs_errors ?? 0} / ${c.retries ?? 0} / ${c.timeouts ?? 0}`, (c.cs_errors || c.timeouts) ? 'warn' : ''],
    ['수신 프레임 / 재연결', `${c.rx_frames ?? 0} / ${c.reconnects ?? 0}`, ''],
  ];
  const box = $('stats');
  box.textContent = '';
  rows.forEach(([k, v, cls]) => {
    const d = document.createElement('div');
    const s = document.createElement('span'); s.textContent = k;
    const b = document.createElement('b'); b.textContent = v; if (cls) b.className = cls;
    d.append(s, b); box.appendChild(d);
  });
}, 250);

updateButtons();
connect();
