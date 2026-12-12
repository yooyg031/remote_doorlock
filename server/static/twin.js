'use strict';
// RDL 디지털 트윈 클라이언트 — WebSocket 하나로 상태 수신과 제어를 처리하고,
// 텔레메트리 사이를 requestAnimationFrame으로 보간해 실물 움직임을 도면에 그린다.
// 서버 계약(app.py): hello / tlm / evt / raw / key / res / link / stats / armed / pong

const $ = (id) => document.getElementById(id);
const FSM = [
  ['LOCKED', '잠금', 'main'], ['UNLOCKING', '여는 중', 'main'], ['UNLOCKED', '열림', 'main'],
  ['LOCKING', '잠그는 중', 'main'], ['LOCKOUT', '입력 차단', 'side'], ['MANUAL', '수동 위치', 'side'],
];
const MOTION = new Set(['UNLOCK', 'LOCK', 'SERVO']);
const REDUCED = window.matchMedia('(prefers-reduced-motion: reduce)').matches;

let ws = null, tlm = null, rtt = null, serialRtt = null, link = false, armed = false, paused = false;
let counters = {}, tlmTimes = [], lastMonTlm = 0, lastTlmWall = null;
let pending = null, cmdN = 0, flowT0 = 0, lastFlowAt = 0;
const flow = [];
let mode = 'overview', simulationAvailable = false, rfidPoll = false, rfidText = '';
let simActive = false, simMuted = false, lastStateKey = '';
// UI-01: 화면의 잠금 상태는 '지금 받고 있는' 텔레메트리일 때만 현재값으로 쓴다.
// 서버가 hello로 넘겨 주는 마지막 값, 연결 복구 직후, Uno 재부팅 직후, 3초 이상 수신이 없을 때는 미확인으로 본다.
let live = false, staleReason = 'wait', lastLiveAt = 0;
// 펌웨어는 변화가 없어도 2 Hz(TLM_IDLE_MS 500)로 보낸다. UI-05: 무응답 2초 기준(TC-04)을 넘기지 않도록
// 3회 연속 미수신(1.5 s)에서 미확인으로 바꾸고 0.1 s마다 검사한다 → 마지막 수신 후 최대 1.6 s.
const TLM_STALE_MS = 1500;
let stateSince = new Date();
function markStale(reason) { live = false; staleReason = reason; renderStatus(); updateButtons(); }
// 벤치 시퀀스(e0a024a): config.h BENCH_REED_WAIT_MS 10 s, BENCH_CLOSED_LED_MS 5 s, BENCH_ALARM 1 s × 5, LOCKOUT_MS 30 s.
// PIN 값은 화면에 쓰지 않는다. 60초 등록 제한과 '*' 단독 복귀는 펌웨어에서 없어졌다.
const simMessages = {
  START: '모의 시험을 준비하고 있어요. 문이 닫히고 서보가 0°에 오면 입력을 받아요.',
  READY: '준비됐어요. 키패드에 시험 PIN을 누르고 #을 누르거나 RFID 태그를 대 주세요. *23#을 누르면 시험 PIN을 새로 정할 수 있어요.',
  ENTER_PIN: '새 시험 PIN을 숫자 1~6자리로 누르고 #을 눌러 주세요.',
  PIN_SAVED: '시험 PIN을 저장했어요. 이제 PIN 뒤 #을 누르거나 RFID 태그를 대 주세요.',
  PIN_LENGTH: 'PIN은 숫자 1~6자리예요. 다시 누르고 #을 눌러 주세요.',
  PIN_CANCELLED: 'PIN 등록을 취소했어요.',
  PIN_WRONG: '시험 PIN이 맞지 않아요.',
  PIN_BLOCKED: '5번 틀려서 30초 동안 PIN 입력을 막았어요.',
  WAIT_REED: '90°로 열었어요. 10초 안에 문을 열었다가 닫아 주세요. 문을 열지 않으면 10초 뒤에 바로 잠가요.',
  OPEN: '문이 열려 있어요. 문을 닫아 주세요.',
  REED_OK: '문이 닫혔어요. 녹색 LED를 5초 켠 뒤 자동으로 잠가요.',
  REED_TIMEOUT: '문이 열린 채 10초가 지났어요. 닫힐 때까지 1초 음을 최대 5번 내요.',
  RETURN: '0° 잠금 위치로 돌아가고 있어요.',
  STOPPING: '모의 시험 종료를 접수했어요. 서보가 0°로 돌아오면 끝나요.',
  STOP: '모의 시험을 끝냈어요.',
  NOT_READY: '아직 입력을 받을 수 없어요. 문이 닫히고 서보가 0°인 준비 상태에서 다시 해 주세요.',
};

// ── 도면 준비 ────────────────────────────────────────────
const SVGNS = 'http://www.w3.org/2000/svg';
const keypad = $('keypad');
const keypadCells = new Map();
let keyFlash;
'123A456B789C*0#D'.split('').forEach((key, i) => {
  const g = document.createElementNS(SVGNS, 'g');
  g.setAttribute('class', 'key');
  g.setAttribute('transform', `translate(${(i % 4) * 36} ${Math.floor(i / 4) * 32})`);
  const r = document.createElementNS(SVGNS, 'rect');
  r.setAttribute('width', 32); r.setAttribute('height', 28); r.setAttribute('rx', 7);
  const t = document.createElementNS(SVGNS, 'text');
  t.setAttribute('x', 16); t.setAttribute('y', 18.5); t.textContent = key;
  g.append(r, t);
  keypad.appendChild(g);
  keypadCells.set(key, g);
});

const fsmBox = $('fsmChips');
FSM.forEach(([code, ko, kind]) => {
  const li = document.createElement('li');
  li.className = kind; li.dataset.n = code;
  const node = document.createElement('div'); node.className = 'node';
  const b = document.createElement('b'); b.textContent = ko;
  const s = document.createElement('span'); s.textContent = code;
  node.append(b, s); li.appendChild(node); fsmBox.appendChild(li);
});

function clock(ts) {
  const d = ts ? new Date(ts * 1000) : new Date();
  const p = (n, w = 2) => String(n).padStart(w, '0');
  return `${p(d.getHours())}:${p(d.getMinutes())}:${p(d.getSeconds())}.${p(d.getMilliseconds(), 3)}`;
}
function setText(id, v) { const el = $(id); if (el.textContent !== v) el.textContent = v; }
function setPart(id, text, tone) { const el = $(id); el.textContent = text; el.className = tone ? 'v-' + tone : ''; }

// ── 모드 ────────────────────────────────────────────────
function setMode(next) {
  if (mode === 'developer' && next !== 'developer' && armed) {
    send({ t: 'arm', on: false });
    armed = false;
    $('arm').checked = false;
  }
  mode = next;
  const dev = next === 'developer';
  for (const element of document.querySelectorAll('[data-developer]')) element.hidden = !dev;
  $('simulationControls').hidden = next !== 'simulation';
  $('overviewMode').setAttribute('aria-pressed', String(next === 'overview'));
  $('developerMode').setAttribute('aria-pressed', String(dev));
  $('simulationMode').setAttribute('aria-pressed', String(next === 'simulation'));
  showRfid();
  updateButtons();
}

function showSimulationStatus(status) {
  if (status === 'START' || status === 'STOP') simActive = status === 'START';
  if (status === 'MUTE_ON' || status === 'MUTE_OFF') {
    simMuted = status === 'MUTE_ON';
  } else {
    $('simStatus').textContent = simMessages[status] || '';
  }
  updateButtons();
}

// ── RFID (Pi SPI0) ──────────────────────────────────────
let rfidSnap = null;
// 일반 운용(제어 03): /api/health의 rfid {enabled, reader, last_result{code,ts}} — 카드 UID는 오지 않는다
let rfidInfo = null;
const RFID_RESULT = { commanded: '열기 지령 전달', rejected: '열기 거부', unregistered: '등록 안 된 카드',
  read_failed: '카드를 못 읽음', offline: '아두이노 연결 없음', busy: '처리 중이라 건너뜀', unknown: '결과 미확인' };
// e0a024a부터는 등록 없이 태그 접촉당 한 번 열기를 요청한다(enabled 항상 true)
function rfidHealth() {
  const r = rfidInfo;
  if (!r) return healthState === 'fail' ? '확인 안 됨' : '확인 중';
  if (!r.enabled) return '등록 카드 없음';
  if (r.reader?.error) return '리더 오류';
  if (!r.reader?.version) return '리더 확인 중';
  if (!r.last_result) return '태그 대기';
  const t = new Date(r.last_result.ts * 1000).toLocaleTimeString('ko-KR', { hour: '2-digit', minute: '2-digit', hour12: false });
  return `${RFID_RESULT[r.last_result.code] || r.last_result.code} (${t})`;
}
// 상태 조회 결과: 'wait'(아직 없음) | 'ok' | 'fail'(네트워크 오류·HTTP 오류·세션 만료·형식 오류)
let healthState = 'wait', healthWhy = '', healthBusy = false;
// VISION-01: 카메라 판정은 0.75 s마다 갱신된다. 화면 반영 지연을 줄이려고 2 s마다 조회한다(이전 5 s, 응답은 수 ms).
const HEALTH_MS = 2000;
async function pollHealth() {
  if (healthBusy) return;                          // 앞 조회(제한 4 s)가 끝나기 전에는 겹쳐 보내지 않는다
  healthBusy = true;
  let h = null;
  try {
    const res = await fetch('/api/health', { cache: 'no-store', signal: AbortSignal.timeout(4000) });
    if (res.status === 401) throw new Error('로그인이 만료됐어요');
    if (!res.ok) throw new Error(`상태 조회 실패 (HTTP ${res.status})`);
    h = await res.json();
    if (!h || typeof h !== 'object') throw new Error('상태 응답 형식 오류');
    healthState = 'ok'; healthWhy = '';
  } catch (e) {
    healthState = 'fail';
    healthWhy = e?.name === 'TimeoutError' ? '상태 조회 시간 초과' : (e?.message && !/fetch/i.test(e.message) ? e.message : '상태 조회 실패');
  } finally {
    healthBusy = false;
  }
  rfidInfo = h?.rfid || null;                      // 시험 모드에서는 /api/hardware-test가 RFID 줄을 더 자주 갱신
  if (!simulationAvailable) showRfid();
  showVision(h ? h.camera : { available: false, vision: { error: healthWhy } });
  showNotifier(h ? h.notifier : undefined);
}

// UI-04 Telegram 진단(EVT-003): notifier {enabled, sent, failed}. sent·failed는 서버가 Telegram API에 보낸 처리 결과이고
// 휴대폰 수신 여부는 아니다(TC-06에서 따로 확인). 필드 누락·조회 실패는 '확인 안 됨'으로 표시한다.
let lastNotifierFailed = null, notifierRiseUntil = 0;
function showNotifier(n) {
  const val = $('notifierVal'), sub = $('notifierSub');
  const valid = n && typeof n.enabled === 'boolean' && Number.isInteger(n.sent) && Number.isInteger(n.failed);
  if (!valid) {
    val.textContent = '확인 안 됨'; val.className = 'row-val v-warn';
    sub.textContent = healthState === 'fail' ? healthWhy : (n === undefined && healthState === 'ok' ? '서버가 알림 상태를 보내지 않았어요' : '상태를 받지 못했어요');
    lastNotifierFailed = null;
    return;
  }
  if (!n.enabled) {
    val.textContent = '꺼짐'; val.className = 'row-val';
    sub.textContent = '봇 토큰이나 채팅 ID가 설정되지 않았어요';
    lastNotifierFailed = n.failed;
    return;
  }
  // 실패가 늘면 안내를 15 s 유지한다(조회 주기 2 s라 한 번만 보이면 놓치기 쉽다)
  if (lastNotifierFailed != null && n.failed > lastNotifierFailed) notifierRiseUntil = Date.now() + 15000;
  const rising = Date.now() < notifierRiseUntil;
  lastNotifierFailed = n.failed;
  val.textContent = `켜짐, 성공 ${n.sent} 실패 ${n.failed}`;
  val.className = 'row-val' + (n.failed > 0 ? ' v-warn' : ' v-open');
  sub.textContent = rising ? '방금 전송 실패가 늘었어요. 서버 로그와 네트워크를 확인해 주세요.'
    : '서버가 Telegram에 보낸 결과예요. 휴대폰 수신은 따로 확인해요.';
}

// 카메라 감지(e0a024a): camera.vision {light, person: true|false|null, brightness, ts, error}
// null은 '미확인'이다. 어두워서 사람을 판단하지 못한 경우를 '사람 없음'으로 쓰지 않는다.
function showVision(cam) {
  const box = $('vision');
  const v = cam?.vision;
  if (!v) { box.hidden = true; return; }           // 이 필드가 없는 서버 버전
  box.hidden = false;
  const set = (id, text, tone) => { const el = $(id); el.textContent = text; el.className = 'row-val' + (tone ? ' v-' + tone : ''); };
  if (healthState === 'fail') {
    set('visLight', '알 수 없음'); set('visPerson', '알 수 없음');
    $('visNote').textContent = healthWhy;
    return;
  }
  if (!cam.available) {
    set('visLight', '알 수 없음'); set('visPerson', '알 수 없음');
    $('visNote').textContent = '카메라가 연결되지 않아 감지할 수 없어요.';
    return;
  }
  set('visLight', v.light === true ? '켜짐' : v.light === false ? '꺼짐' : '알 수 없음');
  // source(VISION-01): 'face' 얼굴 검출, 'hog' 전신 검출, 없음 = 유지 시간 안의 직전 검출
  if (v.person === true) set('visPerson', v.source === 'face' ? '있어요 (얼굴)' : v.source === 'hog' ? '있어요 (전신)' : '있어요', 'warn');
  else if (v.person === false) set('visPerson', '없어요');
  else set('visPerson', v.light === false ? '어두워서 판단 못 함' : '알 수 없음');
  const age = v.ts ? Math.round(Date.now() / 1000 - v.ts) : null;
  $('visNote').textContent = v.error ? v.error
    : age != null ? `${age}초 전 화면 기준${v.brightness != null ? `, 밝기 ${v.brightness}` : ''}` : '';
}
setInterval(pollHealth, HEALTH_MS);
function showRfid() {
  const field = $('rfidStatus');
  if (!simulationAvailable) { field.textContent = rfidHealth(); field.className = ''; return; }
  if (rfidText) { field.textContent = rfidText; field.className = 'v-warn'; return; }
  const s = rfidSnap;
  if (!s) { field.textContent = '연결 확인 중'; field.className = ''; return; }
  if (s.error) { field.textContent = s.error; field.className = 'v-warn'; return; }
  const board = s.version ? (mode === 'developer' ? 'RC522 ' + s.version : '연결됨') : '연결 확인 중';
  const current = s.card ? '태그 감지' : '태그 없음';
  const last = s.last_card ? `, 최근 태그 ${new Date(s.last_card * 1000).toLocaleTimeString()}` : '';
  field.textContent = `${board}, ${current}${last}`;
  field.className = s.card ? 'v-open' : '';
}
async function pollRfid() {
  if (!simulationAvailable || rfidPoll) return;
  rfidPoll = true;
  try {
    const res = await fetch('/api/hardware-test', { cache: 'no-store', signal: AbortSignal.timeout(3000) });
    if (!res.ok) throw new Error('RFID status unavailable');
    rfidSnap = await res.json();
    rfidText = '';
  } catch {
    rfidText = 'RFID 상태를 받지 못했어요';
  } finally {
    rfidPoll = false;
    showRfid();
  }
}
setInterval(pollRfid, 750);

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
  el.textContent = on ? '서버 연결' : '서버 재연결 중';
  el.className = on ? 'link-chip ok' : 'link-chip bad';
  if (!on) {
    pending = null;
    armed = false;
    $('arm').checked = false;
    showKey(null);
  }
  markStale(on ? 'wait' : 'ws');
}
setInterval(() => send({ t: 'ping', ts: performance.now() }), 1000);

function handle(m) {
  switch (m.t) {
    case 'hello': {
      const via = $('via');
      via.textContent = m.via === 'Tailscale' ? 'Tailscale 경유' : `${m.via} 접속`;
      via.className = m.via === 'Tailscale' ? 'link-chip ok' : 'link-chip';
      link = m.link; counters = m.counters || {}; serialRtt = m.serial_rtt_ms;
      setLink();
      live = false; staleReason = 'wait';      // hello.tlm은 서버에 남아 있던 마지막 값 — 새 텔레메트리 전까지 미확인
      if (m.tlm) applyTlm(m.tlm);
      if (!m.camera) camOff();
      $('logoutForm').hidden = !m.login;          // hello.login이 false인 운용에서만 로그아웃을 숨김
      simulationAvailable = !!m.hardware_test;
      $('simulationMode').hidden = !simulationAvailable;
      if (!simulationAvailable && mode === 'simulation') setMode('overview');
      simActive = !!m.simulation?.active;
      simMuted = !!m.simulation?.muted;
      showSimulationStatus(m.simulation?.status);
      showRfid();
      if (simulationAvailable) pollRfid();
      break;
    }
    case 'pong': rtt = Math.round(performance.now() - m.ts); break;
    case 'tlm':
      if (link) { live = true; lastLiveAt = performance.now(); }
      applyTlm(m);
      updateButtons();
      if (performance.now() - lastMonTlm >= 1000) { lastMonTlm = performance.now(); mon('rx', m.raw, tlmNote(m), '', false, m.ts); }
      break;
    case 'evt': {
      if (simulationAvailable && m.src === 'SIM') showSimulationStatus(m.msg);
      if (m.src === 'SYS' && m.msg === 'BOOT') {
        showKey(null);
        simActive = simMuted = false;
        showSimulationStatus(null);
        markStale('boot');                       // 재부팅 뒤 첫 텔레메트리까지 잠금 상태 미확인
      }
      const warn = /실패|차단|장시간|잠금 중|중단/.test(m.msg);
      mon('rx', m.raw, `이벤트 ${m.src} ${m.msg}`, '', warn, m.ts);
      addFlow(`아두이노 이벤트 ${m.src} "${m.msg}"`, warn ? 'warn' : 'rx', !pending);
      if (m.src !== 'SIM') refreshLogsSoon();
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
      markStale(link ? 'wait' : 'link');
      addFlow(`현장장치 연결 ${link ? '복구' : '끊김'}`, link ? 'rx' : 'warn', true);
      break;
    case 'stats': counters = m.counters || counters; serialRtt = m.serial_rtt_ms; break;
    case 'armed': armed = !!m.on; $('arm').checked = armed; updateButtons(); break;
  }
}

function setLink() {
  const c = $('unoChip');
  c.textContent = link ? '아두이노 연결' : '아두이노 끊김';
  c.className = link ? 'link-chip ok' : 'link-chip bad';
}

// ── 키패드 표시 (PIN 숫자는 가림) ─────────────────────────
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

// ── 상태 띠 ─────────────────────────────────────────────
const STATE = {
  LOCKED: ['잠금', 'locked'], UNLOCKED: ['열림', 'unlocked'], UNLOCKING: ['여는 중', 'moving'],
  LOCKING: ['잠그는 중', 'moving'], LOCKOUT: ['입력 차단', 'lockout'], MANUAL: ['수동 위치', 'moving'],
};
function lastObserved() {
  if (!tlm) return ' 아직 받은 상태가 없어요.';
  const st = (STATE[tlm.fsm] || [tlm.fsm])[0];
  return ` 마지막으로 받은 상태는 ${clock(lastTlmWall).slice(0, 8)}의 ${st}, 문 ${tlm.door_open ? '열림' : '닫힘'}이에요.`;
}
function renderStatus() {
  const wsOn = !!ws && ws.readyState === 1;
  let word, state, line = null;
  if (!wsOn) [word, state, line] = ['서버 연결 끊김', 'offline', '라즈베리파이 서버에 다시 연결하고 있어요. 지금은 열거나 잠글 수 없어요.'];
  else if (!link) [word, state, line] = ['아두이노 연결 끊김', 'offline', '라즈베리파이와 아두이노 사이 USB 연결에서 응답이 없어요. 지금은 열거나 잠글 수 없어요.'];
  else if (!live && staleReason === 'boot') [word, state, line] = ['아두이노 재시작', 'unknown', '아두이노가 다시 켜졌어요. 새 상태를 받을 때까지 열거나 잠글 수 없어요.'];
  else if (!live && staleReason === 'timeout') [word, state, line] = ['상태 미확인', 'offline', `아두이노 상태가 ${TLM_STALE_MS / 1000}초 넘게 오지 않아요. 확인될 때까지 열거나 잠글 수 없어요.`];
  else if (!live) [word, state, line] = ['상태 확인 중', 'unknown', '연결됐어요. 아두이노의 새 상태를 기다리고 있어요.'];
  else [word, state] = STATE[tlm.fsm] || [tlm.fsm, 'unknown'];
  const key = word + state;
  if (key !== lastStateKey) {         // 바뀔 때만 갱신 → 화면낭독기는 변화만 읽는다
    lastStateKey = key;
    stateSince = new Date();
    $('stateWord').textContent = word;
    $('statusBand').dataset.state = state;
    $('statusBand').dataset.since = stateSince.toISOString();   // UI-05 표시 시각 기록용
  }
  document.body.classList.toggle('stale', !live);   // 현재값이 아니면 상태 사실·도면·부품표를 흐리게
  if (line) setText('doorCycle', `${line} ${clock(stateSince.getTime() / 1000).slice(0, 8)}부터 이 상태예요.` + lastObserved());
}
setInterval(() => {                    // 수신 지연 감시
  if (live && performance.now() - lastLiveAt > TLM_STALE_MS) markStale('timeout');
}, 100);

// ── 텔레메트리 반영 ─────────────────────────────────────
function applyTlm(m) {
  tlm = m;
  lastTlmWall = m.ts || Date.now() / 1000;
  const now = performance.now();
  tlmTimes.push(now);
  while (tlmTimes.length && now - tlmTimes[0] > 1000) tlmTimes.shift();

  $('dots').textContent = '●'.repeat(Math.min(m.keys, 8)) + '○'.repeat(Math.max(0, 4 - m.keys));
  $('ledG').setAttribute('class', 'led' + (m.led_g ? ' g-on' : ''));
  $('ledR').setAttribute('class', 'led' + (m.led_r ? ' r-on' : ''));
  $('buzz').setAttribute('class', 'buzz' + (m.buzzer ? ' on' : ''));
  $('greenText').textContent = m.led_g ? '켜짐' : '꺼짐';
  $('redText').textContent = m.led_r ? '켜짐' : '꺼짐';
  $('buzzText').textContent = m.buzzer ? '울림' : '꺼짐';
  $('doorText').textContent = m.door_open ? '리드 스위치 문 열림' : '리드 스위치 문 닫힘';
  $('reedBody').setAttribute('class', 'reed ' + (m.door_open ? 'open' : 'closed'));
  fsmBox.querySelectorAll('li').forEach((s) => s.classList.toggle('on', s.dataset.n === m.fsm));

  const boltOut = m.servo < 45;
  $('lockText').textContent = boltOut ? '빗장 지령 잠금' : '빗장 지령 열림';
  $('lockText').style.fill = boltOut ? 'var(--lock)' : 'var(--open)';

  const none = m.dist >= 999, near = !none && m.dist <= 50;
  $('distText').textContent = none ? '측정값 없음' : `${m.dist} cm`;
  $('distText').style.fill = near ? 'var(--caution)' : 'var(--ink)';
  $('sessText').textContent = near ? '누군가 문 앞에 있어요' : '';

  // 상태 띠의 사실들
  $('doorFact').textContent = m.door_open ? '열림' : '닫힘';
  $('doorFact').className = m.door_open ? 'v-warn' : '';
  $('servoFact').textContent = `${m.servo}°`;
  let relock = '—';
  if (m.fsm === 'UNLOCKED' && !simActive) {
    if (m.door_open) relock = '문 닫히면';
    else if (m.relock_wait === 1 || m.relock_wait === 2) relock = `${m.relock_s}초 뒤`;
  } else if (m.fsm === 'MANUAL') relock = '멈춤';
  $('relockFact').textContent = relock;
  const line = describe(m);
  $('doorCycle').textContent = line;
  $('nowText').textContent = line;

  // 부품표 현재값
  setPart('p1', `지령 ${m.servo}°`, '');
  setPart('p2', m.door_open ? '문 열림' : '문 닫힘', m.door_open ? 'warn' : '');
  setPart('p3', none ? '측정값 없음' : `${m.dist} cm`, near ? 'warn' : '');
  setPart('p4', m.keys ? `${m.keys}자리 입력 중` : (m.fails ? `틀린 횟수 ${m.fails}/5` : '대기'), m.fails ? 'warn' : '');
  setPart('p5', m.led_g ? '켜짐' : '꺼짐', m.led_g ? 'open' : '');
  setPart('p6', m.led_r ? '켜짐' : '꺼짐', m.led_r ? 'lock' : '');
  setPart('p7', m.buzzer ? '울림' : '꺼짐', m.buzzer ? 'warn' : '');
  setPart('fsmText', (STATE[m.fsm] || [m.fsm])[0], '');
  setText('tbSeq', `초당 ${tlmTimes.length}번 받는 중`);
  setText('tbTime', `${clock(lastTlmWall).slice(0, 8)}에 마지막으로 받았어요.`);
  renderStatus();
}

function describe(m) {
  let s;
  switch (m.fsm) {
    case 'UNLOCKING': s = `빗장을 여는 중이에요. 서보 지령 ${m.servo}°`; break;
    case 'LOCKING': s = `빗장을 잠그는 중이에요. 서보 지령 ${m.servo}°`; break;
    case 'UNLOCKED':
      if (simActive) s = '모의 시험에서 열린 상태예요.';
      else if (m.door_open) s = '문이 열려 있어요. 닫히면 2초 뒤에 잠가요.';
      else if (m.relock_wait === 1) s = `문을 열지 않으면 ${m.relock_s}초 뒤에 다시 잠가요.`;
      else if (m.relock_wait === 2) s = `문이 닫혔어요. ${m.relock_s}초 뒤에 자동으로 잠가요.`;
      else s = '빗장을 연 상태예요.';
      break;
    case 'MANUAL': s = `개발자 직접 제어로 서보를 ${m.servo}°에 뒀어요. 자동 잠금, LED 자동 전환, 문 열림 경보를 멈춘 상태예요. 일반 열기·잠금이나 키패드 PIN, RFID 태그로 일반 제어에 돌아가요.`; break;
    case 'LOCKOUT': s = '비밀번호가 5번 틀려서 30초 동안 키패드 입력을 막았어요. 원격으로는 열 수 있어요.'; break;
    default: s = m.door_open ? '잠금 지령 상태인데 문이 열려 있어요. 문을 확인해 주세요.' : '문이 닫혀 있고, 빗장을 잠그도록 지령했어요.';
  }
  if (m.keys > 0) s += ` 키패드에 입력하는 중이에요 (${m.keys}자리).`;
  if (m.fails > 0 && m.fsm !== 'LOCKOUT') s += ` 비밀번호를 ${m.fails}번 틀렸어요.`;
  if (m.dist <= 50) s += ' 문 앞에 누군가 있어요.';
  return s;
}

function tlmNote(m) {
  return `텔레메트리 ${m.fsm}, 서보 ${m.servo}°, 문짝 ${m.door_open ? '열림' : '닫힘'}, 거리 ${m.dist >= 999 ? '—' : m.dist + ' cm'}`;
}
function txNote(raw) { const p = raw.slice(1).split('*')[0].split(','); return `명령 ${p.slice(2).join(' ')} (번호 ${p[1]})`; }
function shortRaw(raw) { return raw.split('*')[0]; }

// ── 보간 렌더링 ─────────────────────────────────────────
// 도면 좌표: 경첩 (48,78), 문짝 길이 170, 최대 개방 60° / 초음파 1 cm = 1.6 px, 센서 앞면 x=34
const disp = { servo: 0, door: 0, dist: 200 };
const leaf = $('leaf'), bolt = $('bolt'), horn = $('horn');
const person = $('person'), beam = $('beam'), dimBar = $('dimBar'), dimEnd = $('dimEndTick');
let lastFrame = performance.now();
function approach(v, t, rate) { return v < t ? Math.min(t, v + rate) : v > t ? Math.max(t, v - rate) : v; }
function frame(now) {
  const dt = Math.min(100, now - lastFrame);
  lastFrame = now;
  if (tlm) {
    const k = REDUCED ? Infinity : 1;
    disp.servo = approach(disp.servo, tlm.servo, 0.4 * dt * k);     // 서보 램프(약 300°/s)보다 조금 빠르게
    disp.door = approach(disp.door, tlm.door_open ? 60 : 0, 0.15 * dt * k);
    const d = tlm.dist >= 999 ? 200 : Math.min(tlm.dist, 200);
    disp.dist = approach(disp.dist, d, 0.3 * dt * k);
  }
  leaf.setAttribute('transform', `rotate(${disp.door.toFixed(2)} 48 78)`);
  leaf.classList.toggle('open', disp.servo >= 45);
  const len = 24 * (1 - disp.servo / 90);
  bolt.setAttribute('width', Math.max(0, len).toFixed(1));
  bolt.setAttribute('class', 'bolt' + (disp.servo >= 45 ? ' off' : ''));
  horn.setAttribute('transform', `rotate(${disp.servo.toFixed(1)} 182 91)`);

  const px = 34 + disp.dist * 1.6;
  person.setAttribute('transform', `translate(${px.toFixed(1)} 114)`);
  const none = !tlm || tlm.dist >= 999, near = !none && disp.dist <= 50;
  person.setAttribute('class', 'person' + (none ? ' none' : near ? ' near' : ''));
  beam.setAttribute('width', (px - 34).toFixed(1));
  beam.setAttribute('class', 'beam' + (none ? ' none' : near ? ' near' : ''));
  dimBar.setAttribute('x2', px.toFixed(1));
  dimEnd.setAttribute('x1', px.toFixed(1)); dimEnd.setAttribute('x2', px.toFixed(1));
  $('dimLine').style.opacity = none ? 0 : 1;
  requestAnimationFrame(frame);
}
requestAnimationFrame(frame);

// ── 동작 흐름 ───────────────────────────────────────────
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
const OP_KO = { UNLOCK: '열기', LOCK: '잠금', PING: 'PING', SERVO: '서보 각도', LED: 'LED', BUZZ: '부저', SIM: '모의 시험', MUTE: '음소거' };
// UI-05: 결과마다 표시 시각을 앞에 붙여 실물 시험(TC-04)에서 스톱워치와 대조할 수 있게 한다
function lastCmd(text, tone) { const el = $('lastCmd'); el.textContent = `${clock().slice(0, 8)} ${text}`; el.className = 'last-cmd' + (tone === true ? ' err' : tone ? ' ' + tone : ''); }

function sendCmd(op, extra = {}) {
  if (pending && MOTION.has(op)) return;
  const id = `c${++cmdN}-${Date.now() % 100000}`;
  if (!send({ t: 'cmd', id, op, ...extra })) { lastCmd('서버와 연결되지 않아 보내지 못했어요.', true); return; }
  pending = { id, op, at: performance.now(), armed };
  flow.length = 0; flowT0 = performance.now();
  addFlow(`웹 → WebSocket 명령 ${op}${extra.arg !== undefined ? ' ' + extra.arg : ''}`, 'tx');
  mon('ws', JSON.stringify({ op, ...extra }), '제어 요청 전송', '', false);
  lastCmd(`${OP_KO[op] || op} 지령을 보내고 응답을 기다리고 있어요.`);
  updateButtons();
  setTimeout(() => {
    if (pending && pending.id === id) {
      pending = null; updateButtons();
      lastCmd(`${OP_KO[op] || op}: 6초 동안 서버 응답이 없어요. 실행됐는지 알 수 없으니 위 상태를 확인해 주세요.`, 'warn');
    }
  }, 6000);
}

// 제어 04(68328c3·53529f6) 응답 구분: ① 아두이노가 답함(raw 있음, 유효 시간 초과 포함) ② 서버가 결과를 모름("실행 결과 미확인")
// ③ 서버가 보내지 않음(시리얼 미연결·기존 요청 취소·다른 명령 처리 중·구동 명령 미전송·인터록·인자 오류)
const SIM_RES = { START: '모의 시험을 시작했어요.', STOPPING: '모의 시험 종료를 접수했어요. 서보가 0°로 돌아오면 끝나요.',
  STOP: '모의 시험을 끝냈어요.', ON: '부저 소리를 껐어요.', OFF: '부저 소리를 켰어요.' };
function describeResult(m, viaArm = false) {
  const name = OP_KO[m.op] || m.op;
  const motion = m.op === 'UNLOCK' || m.op === 'LOCK';
  // e0a024a: 실물 구동 허용 중 열기·잠금은 서버가 SERVO 90/0(+확인음)으로 바꿔 보낸다
  if (viaArm && motion && m.ok) return [`${name}: 서보를 ${m.op === 'UNLOCK' ? 90 : 0}°로 직접 지령했어요. 아두이노 응답 "${m.msg}". 자동 잠금은 멈춘 상태예요.`, ''];
  const reason = String(m.msg || '').split(' · ')[0];
  if (m.ok) {
    if (m.op === 'SIM' || m.op === 'MUTE') return [SIM_RES[m.msg] || `${name}: ${m.msg}`, ''];
    // UI-01: res.ok는 지령 결과다. 빗장 위치 센서가 없으므로 실제 체결은 확인했다고 쓰지 않는다.
    if (motion) return [`${name} 지령이 전달됐어요. 아두이노 응답 "${m.msg}". 빗장이 실제로 움직였는지는 센서가 없어 알 수 없어요.`, ''];
    return [`${name} 완료: ${m.msg}`, ''];
  }
  if (/실행 결과 미확인/.test(m.msg)) {
    return [`${name} 지령의 결과를 알 수 없어요 (${reason}). 아두이노가 실행했을 수도 있으니 위 상태를 확인해 주세요.`, 'warn'];
  }
  if (m.raw) {
    // 53529f6: Uno가 구동 허가(1.5초) 만료로 거절 — 실행되지 않았음이 확실하다
    if (/유효 시간 초과/.test(m.msg)) return [`${name} 지령이 유효 시간(1.5초)을 넘겨서 아두이노가 실행하지 않았어요. 다시 눌러 주세요.`, 'warn'];
    if (m.op === 'SIM' && m.msg === 'BUSY') return ['서보를 0°로 잠근 뒤 다시 시작해 주세요.', 'err'];
    const why = m.msg === 'BUSY' ? '다른 동작을 하는 중' : m.msg;
    const hint = /문짝 열림/.test(m.msg) ? ' 문을 닫고 다시 잠가 주세요.' : '';
    return [`${name} 지령이 거부됐어요. 아두이노 응답 "${why}".${hint}`, 'err'];
  }
  return [`${name} 지령을 보내지 못했어요 (${reason}). 서버가 아두이노에 전달하지 않았어요.`, 'err'];
}

function onRes(m) {
  if (m.op !== 'PING') refreshLogsSoon();
  const mine = pending && pending.id === m.id;
  if (m.raw) mon('rx', m.raw, `응답 ${m.op} ${m.ok ? 'OK' : 'ERR'} ${m.msg}`, m.rtt_ms != null ? `${m.rtt_ms} ms` : '', !m.ok, m.ts);
  if (mine || m.raw) addFlow(`응답 ${m.op} ${m.ok ? 'OK' : 'ERR'} "${m.msg}"${m.ms != null ? `, 서버 처리 ${m.ms} ms` : ''}`, m.ok ? 'rx' : 'warn', !mine);
  const [text, tone] = describeResult(m, mine && pending.armed);
  if (mine) {
    // 모의 시험 진행 안내는 EVT SIM이 바꾼다. 펌웨어는 이벤트(START→READY 등)를 먼저 보내고 응답을 나중에 보내므로,
    // 성공 응답으로 덮어쓰면 최신 안내가 지워진다. 실패만 표시한다.
    if ((m.op === 'SIM' || m.op === 'MUTE') && !m.ok) $('simStatus').textContent = text;
    const total = Math.round(performance.now() - pending.at);
    lastCmd(`${text} (${total} ms)`, tone);
    pending = null;
    updateButtons();
  } else if (m.by && m.op !== 'PING') {
    lastCmd(`다른 화면(${m.by})에서 보낸 명령: ${text}`, tone);
  }
}

function updateButtons() {
  const online = !!ws && ws.readyState === 1 && link && live;   // UI-01: 새 텔레메트리를 받는 중일 때만 원격 제어
  const busy = !!pending && MOTION.has(pending.op);
  const canSim = simulationAvailable && mode === 'simulation' && online && !pending;
  $('simStart').disabled = !canSim || simActive;
  $('simStop').disabled = !canSim || !simActive;
  $('simMute').disabled = !canSim;
  $('simMute').checked = simMuted;
  $('simIntro').hidden = simActive;
  for (const [id, op] of [['btnUnlock', 'UNLOCK'], ['btnLock', 'LOCK']]) {
    const b = $(id);
    b.disabled = !online || busy || simActive;
    const mineBusy = busy && pending.op === op;
    b.setAttribute('aria-busy', String(mineBusy));
    b.textContent = mineBusy ? (op === 'UNLOCK' ? '여는 중…' : '잠그는 중…') : (op === 'UNLOCK' ? '열기' : '잠금');
  }
  $('armNote').hidden = !(armed && mode === 'developer');
  $('jog').disabled = !armed || simActive;
  $('btnJog').disabled = !armed || busy || simActive || !online;
  document.querySelectorAll('.dev').forEach((b) => { b.disabled = !armed || simActive || !online; });
  $('btnPing').disabled = !online;
}

$('overviewMode').onclick = () => setMode('overview');
$('developerMode').onclick = () => setMode('developer');
$('simulationMode').onclick = () => setMode('simulation');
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
$('btnPause').onclick = () => {
  paused = !paused;
  $('btnPause').textContent = paused ? '표시 재개' : '일시정지';
  $('btnPause').setAttribute('aria-pressed', String(paused));
};

// ── 카메라 ──────────────────────────────────────────────
function camOff() { $('camOff').hidden = false; $('cam').hidden = true; $('camLive').hidden = true; }
$('cam').onload = () => { $('camLive').hidden = false; };
$('cam').onerror = () => {
  camOff();
  setTimeout(() => { $('cam').hidden = false; $('camOff').hidden = true; $('cam').src = '/stream.mjpg?' + Date.now(); }, 10000);
};

// ── 최근 기록 (SQLite, /api/logs) ─────────────────────────
const LOG_SRC = { KEYPAD: '현장 키패드', REMOTE: '원격', DOOR: '문짝', AUTO: '자동 잠금', ULTRA: '초음파',
  SYS: '아두이노', LINK: '시리얼 연결', AUTH: '계정', SIM: '모의 시험', RFID: 'RFID 카드' };
let logBusy = false;
async function loadLogs() {
  if (logBusy) return;
  logBusy = true;
  const box = $('eventLog');
  try {
    const res = await fetch('/api/logs?limit=30', { cache: 'no-store', signal: AbortSignal.timeout(4000) });
    if (res.status === 401) { location.href = '/'; return; }
    if (!res.ok) throw new Error(String(res.status));
    // 원격 명령은 결과(res) 한 줄만, 정상 로그인은 생략 — 실패·차단은 남긴다
    const rows = (await res.json()).filter((r) => r.kind !== 'cmd' && !(r.src === 'AUTH' && r.msg === '로그인' && r.ok));
    box.textContent = '';
    if (!rows.length) {
      const li = document.createElement('li'); li.className = 'empty';
      li.textContent = '아직 기록이 없어요. 문을 열거나 키패드를 쓰면 여기에 남아요.';
      box.appendChild(li);
    }
    rows.slice(0, 6).forEach((r) => {
      const li = document.createElement('li');
      if (r.ok === 0 || r.ok === false) li.className = 'fail';
      const t = document.createElement('time');
      const d = typeof r.ts === 'number' ? new Date(r.ts * 1000) : new Date(r.ts);   // store.py는 로컬 ISO 문자열
      if (!Number.isNaN(d.getTime())) t.dateTime = r.ts;
      t.textContent = d.toLocaleTimeString('ko-KR', { hour: '2-digit', minute: '2-digit', hour12: false });
      const body = document.createElement('div');
      const m = document.createElement('span'); m.className = 'msg';
      let text = r.msg;
      if (r.src === 'LINK') text = r.msg === 'up' ? '연결 복구' : r.msg === 'down' ? '연결 끊김' : r.msg;
      else if (r.src === 'REMOTE') text = r.msg.replace(/^UNLOCK\b/, '원격 열기').replace(/^LOCK\b/, '원격 잠금').replace(' → ', ': ');
      m.textContent = text;
      if (r.src === 'LINK' && r.msg === 'down') li.className = 'fail';
      const s = document.createElement('span'); s.className = 'src';
      s.textContent = (LOG_SRC[r.src] || r.src) + (r.user ? `, ${r.user}` : '');
      body.append(m, s); li.append(t, body); box.appendChild(li);
    });
  } catch {
    box.textContent = '';
    const li = document.createElement('li'); li.className = 'empty';
    li.textContent = '기록을 불러오지 못했어요. 10초 뒤에 다시 불러올게요.';
    box.appendChild(li);
  } finally {
    logBusy = false;
  }
}
let logSoon;
function refreshLogsSoon() { clearTimeout(logSoon); logSoon = setTimeout(loadLogs, 600); }
setInterval(loadLogs, 10000);
loadLogs();
pollHealth();

// ── 통신 지표 (4 Hz) ────────────────────────────────────
setInterval(() => {
  $('rtt').textContent = rtt == null ? '왕복 — ms' : `왕복 ${rtt} ms`;
  $('tlmRate').textContent = `텔레메트리 ${tlmTimes.length} Hz`;
  $('camClock').textContent = clock();
  if (tlm) setText('tbSeq', live ? `초당 ${tlmTimes.length}번 받는 중` : '지금은 받지 못하고 있어요');
  if (mode !== 'developer') return;
  const t = tlm || {};
  const c = counters || {};
  const rows = [
    ['상태머신', t.fsm || '—', ''],
    ['서보 지령 / 화면', tlm ? `${t.servo}° / ${Math.round(disp.servo)}°` : '—', ''],
    ['초음파 거리', tlm ? (t.dist >= 999 ? '측정 없음' : `${t.dist} cm`) : '—', t.dist <= 50 ? 'warn' : ''],
    ['리드 스위치', tlm ? (t.door_open ? '문짝 열림' : '문짝 닫힘') : '—', t.door_open ? 'warn' : ''],
    ['연속 오입력', tlm ? `${t.fails} / 5` : '—', t.fails ? 'warn' : ''],
    ['웹 ↔ 라즈베리파이', rtt == null ? '—' : `${rtt} ms`, ''],
    ['라즈베리파이 ↔ 아두이노', serialRtt == null ? '—' : `${serialRtt} ms`, ''],
    ['체크섬 오류 / 재전송 / 무응답', `${c.cs_errors ?? 0} / ${c.retries ?? 0} / ${c.timeouts ?? 0}`, (c.cs_errors || c.timeouts) ? 'warn' : ''],
    ['수신 프레임 / 재연결', `${c.rx_frames ?? 0} / ${c.reconnects ?? 0}`, ''],
    ['텔레메트리', `${tlmTimes.length} Hz`, ''],
  ];
  const box = $('stats');
  box.textContent = '';
  rows.forEach(([k, v, cls]) => {
    const d = document.createElement('div');
    const dt = document.createElement('dt'); dt.textContent = k;
    const dd = document.createElement('dd'); dd.textContent = v; if (cls) dd.className = cls;
    d.append(dt, dd); box.appendChild(d);
  });
}, 250);

renderStatus();
updateButtons();
connect();
