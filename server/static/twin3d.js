// RDL 3D 도어 모형 (UI-02)
// - 실시간: twin.js가 보간한 disp(서보·문짝·거리)와 tlm(LED·부저·키 입력)을 매 프레임 읽어 3D 모형을 움직인다.
// - 동작 시연: 설계서 3.3절 상태표와 config.h 시간 상수로 만든 시나리오를 3D 모형에만 재생한다.
//   실물에는 명령을 보내지 않고, 화면 위쪽 상태 카드·부품 목록은 계속 실제 값을 보여 준다.
// 단위: 1 = 1 cm (모형 비율). 문은 XY 평면, 바깥이 +Z, 안쪽이 -Z, 경첩은 x = 0.
import {
  Scene, PerspectiveCamera, WebGLRenderer, HemisphereLight, DirectionalLight, Group, Mesh,
  BoxGeometry, CylinderGeometry, SphereGeometry, CapsuleGeometry, PlaneGeometry,
  MeshStandardMaterial, ShadowMaterial, Vector3, MathUtils, SRGBColorSpace,
} from './vendor/three-rdl.min.js';
import { OrbitControls } from './vendor/three-rdl.min.js';

const $ = (id) => document.getElementById(id);
const REDUCED = window.matchMedia('(prefers-reduced-motion: reduce)').matches;

// ── 펌웨어 상수 (firmware/rdl_door/config.h) ──────────────────
const SERVO_DEG_PER_MS = 3 / 10;     // SERVO_STEP_DEG / SERVO_STEP_MS → 0°→90° 약 300 ms
const NO_ENTRY_RELOCK_MS = 7000;
const CLOSED_RELOCK_MS = 2000;
const LOCKOUT_MS = 30000;            // 시연에서는 5초로 줄여 보여 준다 (문구에 명시)
const DEMO_LOCKOUT_MS = 5000;

// ── 치수 (모형) ──────────────────────────────────────────────
const W = 16, H = 22, T = 1.2;       // 문짝 폭·높이·두께
const BOLT_Y = 11, BOLT_MAX = 2.0;   // 빗장 높이, 최대 돌출 길이
const DIST_SCALE = 0.12;             // 실제 1 cm → 모형 0.12 (200 cm → 24)

const C = {
  wall: 0xDDE1E5, frame: 0xB0B8C1, leaf: 0xF7F8FA, leafOpen: 0xCFE2FF, dark: 0x333D4B,
  white: 0xFFFFFF, red: 0xD22030, green: 0x00804E, amber: 0xE08A1E, grey: 0x8B95A1,
  ledOff: 0xC4CAD0, ledG: 0x1FC47A, ledR: 0xF04452, key: 0xF2F4F6, keyOn: 0x1B64DA, person: 0xB0B8C1,
};
const mat = (color, extra = {}) => new MeshStandardMaterial({ color, roughness: 0.75, metalness: 0, ...extra });
function box(w, h, d, material, x = 0, y = 0, z = 0, parent) {
  const m = new Mesh(new BoxGeometry(w, h, d), material);
  m.position.set(x, y, z); m.castShadow = true; m.receiveShadow = true;
  if (parent) parent.add(m);
  return m;
}

// ── 장면 ────────────────────────────────────────────────────
const stage = $('stage3d');
const tile3d = $('tile3d');
let renderer;
try {
  renderer = new WebGLRenderer({ antialias: true, alpha: true });
} catch {
  renderer = null;
}

let resize = () => {};
let demo = null;
const viewBtn3d = $('view3d'), viewBtn2d = $('view2d');
function showView(kind, remember = true) {
  const is3d = kind === '3d' && !!renderer;
  tile3d.hidden = !is3d;
  $('tile2d').hidden = is3d;
  $('demoPanel').hidden = !is3d;
  viewBtn3d.setAttribute('aria-pressed', String(is3d));
  viewBtn2d.setAttribute('aria-pressed', String(!is3d));
  $('doorViewSub').textContent = is3d ? '끌어서 돌려 볼 수 있어요' : '위에서 본 모습';
  if (remember) { try { localStorage.setItem('rdl.doorView', kind); } catch { /* 저장 불가 환경 */ } }
  if (!is3d) stopDemo();
  if (is3d) resize();
}
viewBtn3d.onclick = () => showView('3d');
viewBtn2d.onclick = () => showView('2d');


function init() {
  renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
  renderer.outputColorSpace = SRGBColorSpace;
  renderer.shadowMap.enabled = true;
  stage.appendChild(renderer.domElement);

  const scene = new Scene();
  const camera = new PerspectiveCamera(32, 1, 0.5, 400);
  const controls = new OrbitControls(camera, renderer.domElement);
  controls.enableDamping = !REDUCED;
  controls.dampingFactor = 0.08;
  controls.minDistance = 30;
  controls.maxDistance = 130;
  controls.maxPolarAngle = Math.PI * 0.49;
  controls.enablePan = false;

  scene.add(new HemisphereLight(0xFFFFFF, 0xD1D6DB, 2.2));
  const sun = new DirectionalLight(0xFFFFFF, 1.6);
  sun.position.set(-18, 40, 26);
  sun.castShadow = true;
  sun.shadow.mapSize.set(1024, 1024);
  Object.assign(sun.shadow.camera, { left: -40, right: 50, top: 40, bottom: -40, near: 1, far: 120 });
  sun.shadow.radius = 4;
  scene.add(sun);
  const fill = new DirectionalLight(0xFFFFFF, 0.9);       // 안쪽 면 보조광
  fill.position.set(10, 30, -40);
  scene.add(fill);

  const floor = new Mesh(new PlaneGeometry(140, 140), new ShadowMaterial({ opacity: 0.12 }));
  floor.rotation.x = -Math.PI / 2; floor.receiveShadow = true;
  scene.add(floor);

  // 벽과 문틀 (바깥 +Z)
  const wallM = mat(C.wall), frameM = mat(C.frame), darkM = mat(C.dark);
  box(9, 27, 2.4, wallM, -0.4 - 4.5, 13.5, 0, scene);              // 경첩 쪽 벽
  box(14, 27, 2.4, wallM, W + 0.4 + 7, 13.5, 0, scene);            // 잠금 쪽 벽 (실외 패널이 붙음)
  box(W + 0.8, 4.6, 2.4, wallM, W / 2, H + 2.7, 0, scene);         // 문 위 상인방
  box(1.2, 2.2, 1.6, darkM, W + 1.0, BOLT_Y, 0, scene);             // 문틀의 빗장 받이(스트라이크)
  const reedM = mat(C.green);
  box(0.8, 2.0, 0.8, reedM, W + 0.8, 19, -1.6, scene);              // 리드 스위치 (문틀 안쪽)

  // 문짝 — 경첩(x = 0)을 축으로 회전
  const leaf = new Group();
  scene.add(leaf);
  const leafM = mat(C.leaf);
  box(W, H, T, leafM, W / 2, H / 2 + 0.1, 0, leaf);
  [4, 18].forEach((y) => {
    const hinge = new Mesh(new CylinderGeometry(0.45, 0.45, 2.4, 16), darkM);
    hinge.position.set(0, y, -0.2); hinge.castShadow = true; leaf.add(hinge);
  });
  box(0.8, 2.0, 0.6, mat(C.grey), W - 0.5, 19, -0.95, leaf);       // 자석
  // 손잡이 (안·밖)
  box(0.6, 3.2, 0.9, darkM, W - 2.2, 10, 1.2, leaf);
  box(0.6, 3.2, 0.9, darkM, W - 2.2, 10, -1.2, leaf);
  // 서보 몸체·혼 (문 안쪽 면)
  const servoBody = box(3.0, 1.8, 1.4, darkM, W - 5.2, BOLT_Y + 3.2, -1.3, leaf);
  const horn = new Group();
  horn.position.set(W - 5.2, BOLT_Y + 3.2, -2.1);
  leaf.add(horn);
  box(0.35, 1.9, 0.25, mat(C.white), 0, -0.75, 0, horn);
  // 빗장
  const boltM = mat(C.red);
  const bolt = box(1, 0.7, 0.6, boltM, 0, BOLT_Y, 0, leaf);

  // 실외 패널 (잠금 쪽 벽 바깥면)
  const px = W + 0.4 + 7, pz = 1.45;
  box(9, 15, 0.5, mat(C.white), px, 12.5, pz, scene);
  const keys = [];
  const keyM = mat(C.key), keyOnM = mat(C.keyOn, { emissive: C.keyOn, emissiveIntensity: 0.4 });
  for (let r = 0; r < 4; r++) {
    for (let c = 0; c < 4; c++) {
      keys.push(box(1.5, 1.2, 0.35, keyM, px - 3.0 + c * 2.0, 10.3 - r * 1.6, pz + 0.4, scene));
    }
  }
  const ledOffM = mat(C.ledOff);
  const ledG = new Mesh(new SphereGeometry(0.42, 20, 12), ledOffM);
  ledG.position.set(px - 2.6, 17.6, pz + 0.35); scene.add(ledG);
  const ledR = new Mesh(new SphereGeometry(0.42, 20, 12), ledOffM);
  ledR.position.set(px - 1.4, 17.6, pz + 0.35); scene.add(ledR);
  const buzz = new Mesh(new CylinderGeometry(0.75, 0.75, 0.5, 24), mat(C.dark));
  buzz.rotation.x = Math.PI / 2; buzz.position.set(px + 2.6, 17.6, pz + 0.35); scene.add(buzz);
  const ledGOn = mat(C.ledG, { emissive: C.ledG, emissiveIntensity: 1.2 });
  const ledROn = mat(C.ledR, { emissive: C.ledR, emissiveIntensity: 1.2 });
  const buzzOn = mat(C.amber, { emissive: C.amber, emissiveIntensity: 0.8 });
  const buzzOff = buzz.material;
  // 초음파 센서 (패널 위, 바깥을 향함)
  box(4.6, 2.0, 0.4, mat(0x1E5FB4), px, 22.2, pz + 0.1, scene);
  [-1.15, 1.15].forEach((dx) => {
    const eye = new Mesh(new CylinderGeometry(0.75, 0.75, 1.0, 24), mat(0xC9CED4, { metalness: 0.3, roughness: 0.4 }));
    eye.rotation.x = Math.PI / 2; eye.position.set(px + dx, 22.2, pz + 0.7); eye.castShadow = true; scene.add(eye);
  });
  const beamM = new MeshStandardMaterial({ color: 0x3182F6, transparent: true, opacity: 0.16, depthWrite: false });
  const beam = new Mesh(new BoxGeometry(1.6, 1.0, 1), beamM);
  beam.position.set(px, 22.2, pz); scene.add(beam);
  // 방문객
  const personM = mat(C.person);
  const person = new Mesh(new CapsuleGeometry(2.4, 13, 6, 16), personM);
  person.castShadow = true; scene.add(person);

  // ── 시점 ────────────────────────────────────────────────
  const target = new Vector3(W / 2 + 4, 11, 0);
  const VIEWS = {
    inside: { pos: new Vector3(-26, 30, -60), tgt: new Vector3(W / 2 + 4, 10, 0) },
    outside: { pos: new Vector3(W + 52, 34, 86), tgt: new Vector3(W / 2 + 8, 9, 12) },
    top: { pos: new Vector3(W / 2 + 6, 92, -14), tgt: new Vector3(W / 2 + 6, 0, 4) },
  };
  let camAnim = null;
  function goView(name, instant = false) {
    const v = VIEWS[name];
    document.querySelectorAll('.cam-views [data-view]').forEach((b) => b.setAttribute('aria-pressed', String(b.dataset.view === name)));
    if (instant || REDUCED) {
      camera.position.copy(v.pos); target.copy(v.tgt); controls.target.copy(target); controls.update();
      camAnim = null; return;
    }
    camAnim = { t0: performance.now(), dur: 600, p0: camera.position.clone(), g0: controls.target.clone(), p1: v.pos, g1: v.tgt };
  }
  document.querySelectorAll('.cam-views [data-view]').forEach((b) => { b.onclick = () => goView(b.dataset.view); });
  goView('inside', true);

  // ── 크기 ────────────────────────────────────────────────
  function resizeImpl() {
    const w = stage.clientWidth, h = stage.clientHeight;
    if (!w || !h) return;
    renderer.setSize(w, h, false);
    camera.aspect = w / h;
    camera.updateProjectionMatrix();
  }
  resize = resizeImpl;
  new ResizeObserver(resizeImpl).observe(stage);

  // ── 화면에 보일 때만 그린다 ─────────────────────────────
  let visible = true;
  new IntersectionObserver((es) => { visible = es[0].isIntersecting; }, { threshold: 0.01 }).observe(stage);

  // ── 상태 반영 ───────────────────────────────────────────
  const view = { servo: 0, door: 0, dist: 200, hasDist: false };
  let lastKeys = 0, keyFlashUntil = 0, keyIdx = -1;
  function applyState(st, dt) {
    // st: { servo, doorOpen, dist, ledG, ledR, buzzer, keys }
    const k = REDUCED ? Infinity : 1;
    view.servo = st.servoDirect ? st.servo : approach(view.servo, st.servo, SERVO_DEG_PER_MS * 1.3 * dt * k);
    view.door = approach(view.door, st.doorOpen ? 62 : 0, 0.11 * dt * k);
    const d = st.dist >= 999 ? 200 : Math.min(st.dist, 200);
    view.hasDist = st.dist < 999;
    view.dist = approach(view.dist, d, 0.3 * dt * k);

    leaf.rotation.y = MathUtils.degToRad(view.door);                // 안쪽(-Z)으로 열림
    horn.rotation.z = MathUtils.degToRad(-view.servo);
    const len = 0.2 + BOLT_MAX * (1 - view.servo / 90);
    bolt.scale.x = len;
    bolt.position.x = W - 0.6 + len / 2;
    const boltOut = view.servo < 45;
    boltM.color.setHex(boltOut ? C.red : C.green);
    leafM.color.setHex(boltOut ? C.leaf : C.leafOpen);
    reedM.color.setHex(st.doorOpen ? C.amber : C.green);

    ledG.material = st.ledG ? ledGOn : ledOffM;
    ledR.material = st.ledR ? ledROn : ledOffM;
    buzz.material = st.buzzer ? buzzOn : buzzOff;

    if (st.keys > lastKeys) { keyIdx = Math.floor(Math.random() * 10); keyFlashUntil = performance.now() + 180; }
    lastKeys = st.keys;
    const digitKeys = [0, 1, 2, 4, 5, 6, 8, 9, 10, 13];             // 1–9, 0 위치
    keys.forEach((m, i) => { m.material = (performance.now() < keyFlashUntil && i === digitKeys[keyIdx]) ? keyOnM : keyM; });

    const pz2 = pz + 1 + view.dist * DIST_SCALE;
    person.position.set(px + 1, 9.1, pz2 + 2.4);
    person.visible = view.hasDist;                      // 측정값이 없으면 방문객을 그리지 않음
    personM.color.setHex(view.hasDist && view.dist <= 50 ? C.amber : C.person);
    beam.visible = view.hasDist;
    const bl = Math.max(0.1, pz2 - pz - 0.8);
    beam.scale.z = bl; beam.position.z = pz + 0.8 + bl / 2;
    beamM.color.setHex(view.dist <= 50 ? C.amber : 0x3182F6);

    setTag('tag3dBolt', `빗장 지령 ${boltOut ? '잠금' : '열림'}`, boltOut ? 'lock' : 'open');
    setTag('tag3dDoor', `문 ${st.doorOpen ? '열림' : '닫힘'}`, st.doorOpen ? 'warn' : '');
    stage.setAttribute('aria-label', `3D 도어 모형: 빗장 지령 ${boltOut ? '잠금' : '열림'}, 서보 ${Math.round(view.servo)}도, 문 ${st.doorOpen ? '열림' : '닫힘'}`);
  }

  function liveState() {
    const tw = window.rdlTwin, t = tw?.tlm;
    if (!t) return { servo: 0, doorOpen: false, dist: 999, ledG: 0, ledR: 0, buzzer: 0, keys: 0 };
    return { servo: tw.disp.servo, servoDirect: true, doorOpen: !!t.door_open, dist: t.dist,
      ledG: t.led_g, ledR: t.led_r, buzzer: t.buzzer, keys: t.keys };
  }

  let last = performance.now();
  function loop(now) {
    const dt = Math.min(100, now - last); last = now;
    if (visible && !tile3d.hidden && !document.hidden) {
      const st = demo ? demoTick(now) : liveState();
      applyState(st, dt);
      if (camAnim) {
        const p = Math.min(1, (now - camAnim.t0) / camAnim.dur), e = 1 - Math.pow(1 - p, 3);
        camera.position.lerpVectors(camAnim.p0, camAnim.p1, e);
        controls.target.lerpVectors(camAnim.g0, camAnim.g1, e);
        if (p >= 1) camAnim = null;
      }
      controls.update();
      renderer.render(scene, camera);
    }
    requestAnimationFrame(loop);
  }
  requestAnimationFrame(loop);

  let saved = '3d';
  try { saved = localStorage.getItem('rdl.doorView') || '3d'; } catch { saved = '3d'; }
  showView(saved === '2d' ? '2d' : '3d', false);
}

function approach(v, t, rate) { return v < t ? Math.min(t, v + rate) : v > t ? Math.max(t, v - rate) : v; }
function setTag(id, text, tone) {
  const el = $(id);
  if (el.textContent !== text) el.textContent = text;
  const cls = 'tag' + (tone ? ' ' + tone : '');
  if (el.className !== cls) el.className = cls;
}

// ── 동작 시연 ───────────────────────────────────────────────
// 각 단계: [시작 ms, 상태 변경, 상태머신, 설명]. 상태는 앞 단계에서 이어진다.
const LOCKED = { servo: 0, doorOpen: false, dist: 999, ledG: 0, ledR: 1, buzzer: 0, keys: 0 };
const UNLOCKED_CLOSED = { servo: 90, doorOpen: false, dist: 999, ledG: 1, ledR: 0, buzzer: 0, keys: 0 };
const SCENARIOS = {
  remote: { start: LOCKED, steps: [
    [0, {}, 'LOCKED', '잠금 상태예요. 빗장이 문틀 받이에 들어가 있고 적색 LED가 켜져 있어요.'],
    [1000, { servo: 90 }, 'UNLOCKING', '원격 열기 지령을 받아 서보가 0°에서 90°로 돌아 빗장을 넣어요. 약 0.3초 걸려요.'],
    [1400, { ledG: 1, ledR: 0 }, 'UNLOCKED', '빗장이 들어갔어요. 녹색 LED가 켜지고 "문 열림"으로 응답해요. 7초 안에 문을 열지 않으면 다시 잠가요.'],
    [2800, { dist: 40 }, 'UNLOCKED', '문 앞 50 cm 안에 사람이 있어요. 초음파는 접근 표시에만 써요.'],
    [3600, { doorOpen: true }, 'UNLOCKED', '리드 스위치가 문 열림을 감지했어요. 재잠금 타이머를 멈춰요.'],
    [5800, { doorOpen: false, dist: 999 }, 'UNLOCKED', '문이 닫혔어요. 닫힘을 감지한 때부터 2초 뒤에 잠가요.'],
    [5800 + CLOSED_RELOCK_MS, { servo: 0 }, 'LOCKING', '서보가 90°에서 0°로 돌아 빗장을 내밀어요.'],
    [5800 + CLOSED_RELOCK_MS + 400, { ledG: 0, ledR: 1 }, 'LOCKED', '다시 잠겼어요. "AUTO 문 닫힘" 이벤트를 보내고 기록에 남아요.'],
  ], end: 5800 + CLOSED_RELOCK_MS + 2000 },
  noentry: { start: LOCKED, steps: [
    [0, {}, 'LOCKED', '잠금 상태예요.'],
    [800, { servo: 90 }, 'UNLOCKING', '원격 열기 지령으로 빗장을 넣어요.'],
    [1200, { ledG: 1, ledR: 0 }, 'UNLOCKED', '열렸어요. 문을 열지 않으면 7초 뒤에 다시 잠가요.'],
    [1200 + NO_ENTRY_RELOCK_MS, { servo: 0 }, 'LOCKING', '7초 동안 문이 열리지 않아서 다시 잠가요.'],
    [1200 + NO_ENTRY_RELOCK_MS + 400, { ledG: 0, ledR: 1 }, 'LOCKED', '잠금 상태로 돌아왔어요.'],
  ], end: 1200 + NO_ENTRY_RELOCK_MS + 2200 },
  refuse: { start: { ...UNLOCKED_CLOSED, doorOpen: true }, steps: [
    [0, {}, 'UNLOCKED', '문이 열려 있고 빗장은 들어가 있어요.'],
    [1200, {}, 'UNLOCKED', '잠금 지령이 왔지만 거부해요("문짝 열림"). 열린 채 빗장을 내밀면 문틀에 부딪히기 때문이에요.'],
    [3600, { doorOpen: false }, 'UNLOCKED', '문이 닫혔어요. 2초 뒤에 스스로 잠가요.'],
    [3600 + CLOSED_RELOCK_MS, { servo: 0 }, 'LOCKING', '빗장을 내밀어요.'],
    [3600 + CLOSED_RELOCK_MS + 400, { ledG: 0, ledR: 1 }, 'LOCKED', '잠겼어요.'],
  ], end: 3600 + CLOSED_RELOCK_MS + 2200 },
  reopen: { start: UNLOCKED_CLOSED, steps: [
    [0, {}, 'UNLOCKED', '문이 닫혀 있고 곧 자동으로 잠가요.'],
    [800, { servo: 0 }, 'LOCKING', '서보가 빗장을 내미는 중이에요.'],
    [950, { doorOpen: true, servo: 90 }, 'UNLOCKING', '잠그는 도중 문이 열렸어요. 빗장을 해제 위치로 되돌려요.'],
    [1500, {}, 'UNLOCKED', '해제 위치예요. 문이 닫히기를 기다려요.'],
    [3500, { doorOpen: false }, 'UNLOCKED', '문이 닫혔어요. 2초 뒤에 잠가요.'],
    [3500 + CLOSED_RELOCK_MS, { servo: 0 }, 'LOCKING', '빗장을 내밀어요.'],
    [3500 + CLOSED_RELOCK_MS + 400, { ledG: 0, ledR: 1 }, 'LOCKED', '잠겼어요.'],
  ], end: 3500 + CLOSED_RELOCK_MS + 2200 },
  lockout: { start: LOCKED, steps: (() => {
    const s = [[0, {}, 'LOCKED', '잠금 상태예요. 현장 키패드로 비밀번호를 입력해요. 숫자는 화면에 가려서 보여요.']];
    let t = 600;
    for (let n = 1; n <= 5; n++) {
      for (let k = 1; k <= 4; k++) { s.push([t, { keys: k }, 'LOCKED', null]); t += 140; }
      s.push([t, { keys: 0 }, 'LOCKED', `#을 눌렀지만 비밀번호가 틀렸어요 (${n}/5).`]); t += 500;
    }
    s.push([t, {}, 'LOCKOUT', `5번 틀려서 키패드 입력을 ${LOCKOUT_MS / 1000}초 동안 막아요. 시연에서는 ${DEMO_LOCKOUT_MS / 1000}초로 줄였어요. 원격 열기는 계속 할 수 있어요.`]);
    s.push([t + DEMO_LOCKOUT_MS, {}, 'LOCKED', '입력 차단이 풀렸어요. 틀린 횟수도 0으로 돌아가요.']);
    return s;
  })(), end: null },
};
SCENARIOS.lockout.end = SCENARIOS.lockout.steps.at(-1)[0] + 2000;

const demoSteps = $('demoSteps');
function startDemo(name) {
  const scn = SCENARIOS[name];
  demo = { name, scn, t0: performance.now(), idx: -1, state: { ...scn.start } };
  document.querySelectorAll('.demo-btn').forEach((b) => b.setAttribute('aria-pressed', String(b.dataset.scn === name)));
  demoSteps.textContent = '';
  scn.steps.filter((s) => s[3]).forEach((s) => {
    const li = document.createElement('li');
    const code = document.createElement('span'); code.className = 'code'; code.textContent = s[2];
    const txt = document.createElement('span'); txt.textContent = s[3];
    li.append(code, txt); li.dataset.at = s[0];
    demoSteps.appendChild(li);
  });
  demoSteps.hidden = false;
  $('demoStop').hidden = false;
  $('demoBadge').hidden = false;
  tile3d.classList.add('demo-on');
}
function stopDemo() {
  demo = null;
  document.querySelectorAll('.demo-btn').forEach((b) => b.setAttribute('aria-pressed', 'false'));
  $('demoStop').hidden = true;
  $('demoBadge').hidden = true;
  demoSteps.hidden = true;
  tile3d.classList.remove('demo-on');
}
function demoTick(now) {
  const el = now - demo.t0;
  const steps = demo.scn.steps;
  while (demo.idx + 1 < steps.length && steps[demo.idx + 1][0] <= el) {
    demo.idx += 1;
    Object.assign(demo.state, steps[demo.idx][1]);
    if (steps[demo.idx][3]) {
      const items = [...demoSteps.children];
      const cur = items.findIndex((li) => Number(li.dataset.at) === steps[demo.idx][0]);
      items.forEach((li, i) => { li.className = i < cur ? 'done' : i === cur ? 'now' : ''; });
    }
  }
  if (el > demo.scn.end) {
    [...demoSteps.children].forEach((li) => { li.className = 'done'; });
    const st = demo.state;
    demo = null;
    $('demoBadge').hidden = true;
    tile3d.classList.remove('demo-on');
    $('demoStop').textContent = '시연 기록 닫기';
    document.querySelectorAll('.demo-btn').forEach((b) => b.setAttribute('aria-pressed', 'false'));
    return st;
  }
  return demo.state;
}
document.querySelectorAll('.demo-btn').forEach((b) => { b.onclick = () => { $('demoStop').textContent = '시연 끝내고 실시간으로 보기'; startDemo(b.dataset.scn); }; });
$('demoStop').onclick = () => { stopDemo(); $('demoStop').textContent = '시연 끝내고 실시간으로 보기'; };

// ── 시작 (모든 선언 뒤에서 실행) ─────────────────────────────
if (!renderer) {
  viewBtn3d.disabled = true;
  showView('2d', false);
  $('doorViewSub').textContent = '이 브라우저는 3D를 그릴 수 없어서 평면도로 보여 드려요';
} else {
  init();
}
