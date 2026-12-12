"""VISION-01 비교 시험 도구 — 라즈베리파이에서 서버를 띄운 상태로 실행한다.

카메라를 다시 열지 않고 서버의 /stream.mjpg 프레임을 받아, 같은 프레임을 모든 후보(HOG, Haar+HOG, YuNet+HOG …)에 똑같이 넣는다.

  # 1) 조건별 시도 기록 (시도마다 Enter, 기본 6 s). 프레임은 저장하지 않는다(--save-frames로만 저장).
  python -m tools.vision_bench run --distance 60 --pose front --reps 10
  python -m tools.vision_bench run --empty --reps 10
  # 2) 표 만들기 (마크다운, DIRECTION_NOTE에 그대로 붙인다)
  python -m tools.vision_bench report
  # 3) 저장한 프레임으로 연속 프레임 수·유지 시간만 바꿔 다시 평가
  python -m tools.vision_bench replay --hog-frames 3 --hold 2.0
  # 4) 실사용 부하: 서버를 RDL_VISION_MODE=... 로 띄우고 60 s 동안 CPU·RAM·FPS·지연·응답 측정
  python -m tools.vision_bench live --seconds 60 --label face+hog

시험 대상 판정 규칙은 server/vision.py와 같다. 개인 식별·얼굴 등록·특징 벡터 보관은 하지 않는다.
--save-frames로 저장한 시험 프레임(data/vision_bench/frames)은 참가자 동의를 받고, 시험이 끝나면 지운다.
"""
from __future__ import annotations

import argparse
import csv
import http.client
import json
import os
import statistics
import sys
import threading
import time
from collections import defaultdict
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from server.vision import VisionAnalyzer  # noqa: E402

OUT = ROOT / "data" / "vision_bench"
FIELDS = ["trial", "condition", "distance", "pose", "present", "method", "frame", "t", "light", "brightness",
          "hit", "person", "detect_ms"]
# 비교 후보: 이름 → VisionAnalyzer 인자
CANDIDATES = {
    "hog": dict(mode="hog"),
    "haar+hog": dict(mode="face+hog", face="haar"),
    "yunet+hog": dict(mode="face+hog", face="yunet"),
    "haar": dict(mode="face", face="haar"),
    "yunet": dict(mode="face", face="yunet"),
}
NEAR = ("30", "60")


# ── MJPEG 수신 ───────────────────────────────────────────────
class Mjpeg:
    """서버 /stream.mjpg를 읽어 가장 최근 JPEG 한 장과 받은 시각을 들고 있는다."""

    def __init__(self, base: str):
        u = urlparse(base)
        self.host, self.port = u.hostname or "127.0.0.1", u.port or 8000
        self.frame: bytes | None = None
        self.frame_at = 0.0
        self.count = 0
        self.stop = threading.Event()
        self.error = ""
        self.cond = threading.Condition()
        self.th = threading.Thread(target=self._run, daemon=True)

    def start(self) -> "Mjpeg":
        self.th.start()
        for _ in range(50):
            if self.frame or self.error:
                break
            time.sleep(0.1)
        if not self.frame:
            raise SystemExit(f"/stream.mjpg에서 프레임을 받지 못했습니다: {self.error or '시간 초과'}")
        return self

    def _run(self) -> None:
        try:
            conn = http.client.HTTPConnection(self.host, self.port, timeout=10)
            conn.request("GET", "/stream.mjpg")
            r = conn.getresponse()
            if r.status != 200:
                self.error = f"HTTP {r.status} {r.read(200)!r}"
                return
            while not self.stop.is_set():
                line = r.readline()
                if not line:
                    self.error = "스트림 종료"
                    return
                if line.lower().startswith(b"content-length:"):
                    n = int(line.split(b":")[1])
                    r.readline()                      # 빈 줄
                    data = r.read(n)
                    with self.cond:
                        self.frame, self.frame_at = data, time.monotonic()
                        self.count += 1
                        self.cond.notify_all()
        except Exception as exc:
            self.error = f"{type(exc).__name__}: {exc}"

    def latest(self) -> tuple[bytes | None, float]:
        with self.cond:
            return self.frame, self.frame_at


def make_candidates(names: list[str], hog_frames: int, hold: float) -> dict[str, VisionAnalyzer]:
    out = {}
    for name in names:
        kw = dict(CANDIDATES[name])
        if kw["mode"] != "hog":
            kw.update(hog_frames=hog_frames, hold_s=hold)
        an = VisionAnalyzer(**kw)
        want = kw.get("face")
        if want and an.face_kind != want:
            print(f"! {name}: {an.status} — 이 후보는 제외합니다")
            continue
        out[name] = an
        print(f"  {name:10s} {an.status}")
    return out


def judge(cands: dict[str, VisionAnalyzer], frames: list[tuple[float, bytes]], meta: dict, writer) -> None:
    for an in cands.values():
        an.reset()
    for i, (t, jpg) in enumerate(frames):
        for name, an in cands.items():
            r = an.analyze(jpg, now=t)
            if r is None:
                continue
            writer.writerow(dict(meta, method=name, frame=i, t=round(t, 3), light=r["light"],
                                 brightness=r["brightness"], hit=r["hit"] or "", person=r["person"],
                                 detect_ms=round(r["detect_s"] * 1000, 2)))


def condition_of(a) -> dict:
    if a.empty:
        return {"condition": "empty", "distance": "", "pose": "empty", "present": 0}
    if not a.distance or not a.pose:
        raise SystemExit("--distance와 --pose를 주거나 --empty를 쓰세요.")
    return {"condition": f"{a.distance}cm-{a.pose}", "distance": str(a.distance), "pose": a.pose, "present": 1}


def open_csv(path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    new = not path.exists()
    f = path.open("a", newline="", encoding="utf-8")
    w = csv.DictWriter(f, fieldnames=FIELDS)
    if new:
        w.writeheader()
    return f, w


def cmd_run(a) -> None:
    cond = condition_of(a)
    print("후보 준비:")
    cands = make_candidates(a.methods, a.hog_frames, a.hold)
    cam = Mjpeg(a.base).start()
    f, w = open_csv(Path(a.csv))
    try:
        for rep in range(a.reps):
            trial = f"{time.strftime('%m%d-%H%M%S')}-{cond['condition']}-{rep + 1}"
            if not a.no_wait:
                input(f"[{rep + 1}/{a.reps}] {cond['condition']} 자세를 잡고 Enter … ")
            frames, last = [], 0.0
            t0 = time.monotonic()
            while time.monotonic() - t0 < a.seconds:
                jpg, at = cam.latest()
                if jpg and at != last and time.monotonic() - at <= 2.0:   # 서버와 같은 2 s 건너뛰기
                    last = at
                    frames.append((at - t0, jpg))
                time.sleep(a.period)
            judge(cands, frames, dict(cond, trial=trial), w)
            f.flush()
            if a.save_frames:
                d = OUT / "frames" / trial
                d.mkdir(parents=True, exist_ok=True)
                (d / "meta.json").write_text(json.dumps(cond, ensure_ascii=False), encoding="utf-8")
                for i, (t, jpg) in enumerate(frames):
                    (d / f"{i:03d}_{t:07.3f}.jpg").write_bytes(jpg)
            print(f"    프레임 {len(frames)}장 기록")
    finally:
        cam.stop.set()
        f.close()
    print(f"→ {a.csv}")


def cmd_replay(a) -> None:
    root = OUT / "frames"
    trials = sorted(p for p in root.iterdir() if p.is_dir()) if root.exists() else []
    if not trials:
        raise SystemExit(f"{root}에 저장한 프레임이 없습니다 (run --save-frames).")
    cands = make_candidates(a.methods, a.hog_frames, a.hold)
    out = Path(a.csv)
    if out.exists():
        out.unlink()
    f, w = open_csv(out)
    for d in trials:
        meta = json.loads((d / "meta.json").read_text(encoding="utf-8"))
        frames = [(float(p.stem.split("_")[1]), p.read_bytes()) for p in sorted(d.glob("*.jpg"))]
        judge(cands, frames, dict(meta, trial=d.name), w)
    f.close()
    print(f"→ {out} (시도 {len(trials)}개)")
    cmd_report(a)


# ── 집계 ────────────────────────────────────────────────────
def pct(n: int, d: int) -> str:
    return "-" if d == 0 else f"{100 * n / d:.0f}%"


def q(xs: list[float], p: float) -> float:
    xs = sorted(xs)
    if not xs:
        return float("nan")
    k = (len(xs) - 1) * p
    lo, hi = int(k), min(int(k) + 1, len(xs) - 1)
    return xs[lo] + (xs[hi] - xs[lo]) * (k - lo)


def summarize(rows: list[dict]) -> dict:
    """시도 단위 판정: 한 번이라도 '있음'이면 검출. 모든 프레임이 null이면 판단 불가."""
    trials = defaultdict(list)
    for r in rows:
        trials[(r["method"], r["trial"])].append(r)
    res = defaultdict(lambda: defaultdict(lambda: {"TP": 0, "FN": 0, "FP": 0, "TN": 0, "UNK": 0,
                                                    "first": [], "det": [], "frames_hit": 0, "frames": 0}))
    for (method, _), rs in trials.items():
        rs.sort(key=lambda r: int(r["frame"]))
        present = rs[0]["present"] == "1"
        cond = rs[0]["condition"]
        persons = [r["person"] for r in rs]
        for key in (cond, "*all"):
            s = res[method][key]
            s["det"] += [float(r["detect_ms"]) for r in rs if r["light"] == "True"]   # 저조도는 검출을 돌리지 않음
            if all(p in ("None", "") for p in persons):
                s["UNK"] += 1
                continue
            hit = [float(r["t"]) for r in rs if r["person"] == "True"]
            s["frames"] += sum(p != "None" for p in persons)
            s["frames_hit"] += len(hit)
            if present:
                s["TP" if hit else "FN"] += 1
                if hit:
                    s["first"].append(hit[0])
            else:
                s["FP" if hit else "TN"] += 1
    return res


def ms(xs: list[float], fmt: str = ".1f") -> str:
    return "-" if not xs else f"{q(xs, .5):{fmt}} / {q(xs, .95):{fmt}}"


def cmd_report(a) -> None:
    path = Path(a.csv)
    if not path.exists():
        raise SystemExit(f"{path}가 없습니다. 먼저 run을 실행하세요.")
    rows = list(csv.DictReader(path.open(encoding="utf-8")))
    res = summarize(rows)
    methods = [m for m in CANDIDATES if m in res]
    conds = sorted({r["condition"] for r in rows}, key=lambda c: (c == "empty", c))
    print("\n### 조건별 시도 결과 (TP/FN/FP/TN/판단 불가)\n")
    print("| 조건 | " + " | ".join(methods) + " |")
    print("|---|" + "---|" * len(methods))
    for c in conds:
        cells = []
        for m in methods:
            s = res[m].get(c)
            cells.append("-" if not s else f"{s['TP']}/{s['FN']}/{s['FP']}/{s['TN']}/{s['UNK']}")
        print(f"| {c} | " + " | ".join(cells) + " |")
    print("\n### 전체 지표\n")
    print("| 방식 | 재현율 | 정밀도 | 근거리(30·60) 재현율 | 빈 화면 오탐률 | 판단 불가율 | 판정 정확도 | 첫 검출 중앙값/95% (s) | 검출 시간 중앙값/95% (ms) |")
    print("|---|---|---|---|---|---|---|---|---|")
    near = {}
    for m in methods:
        s = res[m]["*all"]
        n = {"TP": 0, "FN": 0}
        for c, v in res[m].items():
            if c != "*all" and c.split("cm-")[0] in NEAR:
                n["TP"] += v["TP"]; n["FN"] += v["FN"]
        e = res[m].get("empty", {"FP": 0, "TN": 0})
        near[m] = (n["TP"] / (n["TP"] + n["FN"]) if n["TP"] + n["FN"] else None,
                   e["FP"] / (e["FP"] + e["TN"]) if e["FP"] + e["TN"] else None)
        total = s["TP"] + s["FN"] + s["FP"] + s["TN"]
        print(f"| {m} | {pct(s['TP'], s['TP'] + s['FN'])} | {pct(s['TP'], s['TP'] + s['FP'])} | "
              f"{pct(n['TP'], n['TP'] + n['FN'])} | {pct(e['FP'], e['FP'] + e['TN'])} | "
              f"{pct(s['UNK'], total + s['UNK'])} | {pct(s['TP'] + s['TN'], total)} | "
              f"{ms(s['first'], '.2f')} | {ms(s['det'])} |")
    print("\n### 채택 조건 (근거리 재현율 ↑, 빈 화면 오탐률 ≤ HOG)\n")
    base = near.get("hog")
    for m in methods:
        if m == "hog" or not base:
            continue
        r, fp = near[m]
        if None in (r, fp, base[0], base[1]):
            verdict = "판단 근거 부족 (근거리 또는 빈 화면 시도 없음)"
        elif r > base[0] and fp <= base[1]:
            verdict = "충족 — 부하·응답 측정(live)에서 회귀가 없을 때만 기본값 후보"
        else:
            verdict = "미충족 — 기본값 hog 유지"
        print(f"- {m}: {verdict}")
    print(f"\n시도 수: {len({r['trial'] for r in rows})}, 프레임 행: {len(rows)}  (출처: {path})")


# ── 실사용 부하 ──────────────────────────────────────────────
def proc_cpu(pid: int) -> float:
    f = open(f"/proc/{pid}/stat").read().rsplit(")", 1)[1].split()
    return (int(f[11]) + int(f[12])) / os.sysconf("SC_CLK_TCK")


def proc_rss_mb(pid: int) -> float:
    for line in open(f"/proc/{pid}/status"):
        if line.startswith("VmRSS:"):
            return int(line.split()[1]) / 1024
    return float("nan")


def mem_avail_mb() -> float:
    for line in open("/proc/meminfo"):
        if line.startswith("MemAvailable:"):
            return int(line.split()[1]) / 1024
    return float("nan")


def find_server_pid() -> int | None:
    for d in Path("/proc").iterdir():
        if d.name.isdigit():
            try:
                cmd = (d / "cmdline").read_bytes().replace(b"\0", b" ").decode(errors="ignore")
            except OSError:
                continue
            if ("uvicorn" in cmd or "server" in cmd) and "vision_bench" not in cmd and "python" in cmd:
                if "server.app" in cmd or "-m server" in cmd or "uvicorn" in cmd:
                    return int(d.name)
    return None


def cmd_live(a) -> None:
    pid = a.pid or find_server_pid()
    if not pid:
        raise SystemExit("서버 프로세스를 찾지 못했습니다. --pid로 지정하세요.")
    u = urlparse(a.base)
    host, port = u.hostname or "127.0.0.1", u.port or 8000
    cam = Mjpeg(a.base).start()
    health_ms, ages, lags, dets, ts_seen, ping = [], [], [], [], [], []
    stop = threading.Event()

    def ws_ping():
        try:
            from websockets.sync.client import connect
        except ImportError:
            return
        try:
            with connect(f"ws://{host}:{port}/ws", open_timeout=5) as ws:
                while not stop.is_set():
                    t = time.perf_counter()
                    ws.send(json.dumps({"t": "ping", "ts": time.time()}))
                    while True:
                        m = json.loads(ws.recv(timeout=3))
                        if m.get("t") == "pong":
                            ping.append((time.perf_counter() - t) * 1000)
                            break
                    stop.wait(1.0)
        except Exception as exc:
            print(f"! WebSocket ping 실패: {exc}")

    th = threading.Thread(target=ws_ping, daemon=True)
    th.start()
    cpu0, wall0, frames0 = proc_cpu(pid), time.monotonic(), cam.count
    rss = []
    conn = http.client.HTTPConnection(host, port, timeout=5)
    detector = ""
    end = time.monotonic() + a.seconds
    while time.monotonic() < end:
        t = time.perf_counter()
        conn.request("GET", "/api/health")
        h = json.loads(conn.getresponse().read())
        health_ms.append((time.perf_counter() - t) * 1000)
        camj = h.get("camera") or {}
        detector = camj.get("detector", detector)
        v = camj.get("vision") or {}
        if v.get("ts"):
            ages.append(time.time() - v["ts"])
            if not ts_seen or ts_seen[-1] != v["ts"]:
                ts_seen.append(v["ts"])
                if v.get("lag_ms") is not None:
                    lags.append(v["lag_ms"])
                if v.get("detect_ms") is not None:
                    dets.append(v["detect_ms"])
        rss.append(proc_rss_mb(pid))
        time.sleep(0.25)
    wall = time.monotonic() - wall0
    cpu = (proc_cpu(pid) - cpu0) / wall * 100
    fps = (cam.count - frames0) / wall
    stop.set(); cam.stop.set()
    periods = [b - a_ for a_, b in zip(ts_seen, ts_seen[1:])]
    ui_poll = 2.0     # twin.js HEALTH_MS (pollHealth 주기)
    lag_med = q(lags, .5) / 1000 if lags else float("nan")
    row = {
        "label": a.label or detector, "detector": detector, "seconds": round(wall, 1),
        "cpu_pct_one_core": round(cpu, 1), "rss_mb": round(max(rss), 1), "mem_avail_mb": round(mem_avail_mb()),
        "mjpeg_fps": round(fps, 1),
        "analysis_period_med_s": round(q(periods, .5), 2),
        "detect_ms_med": round(q(dets, .5), 1), "detect_ms_p95": round(q(dets, .95), 1),
        "lag_ms_med": round(q(lags, .5), 1), "lag_ms_p95": round(q(lags, .95), 1),
        "display_est_med_s": round(lag_med + q(ages, .5) + ui_poll / 2, 2) if ages else None,
        "health_ms_med": round(q(health_ms, .5), 1), "health_ms_p95": round(q(health_ms, .95), 1),
        "ws_ping_ms_med": round(q(ping, .5), 1) if ping else None,
        "ws_ping_ms_p95": round(q(ping, .95), 1) if ping else None,
    }
    print(json.dumps(row, ensure_ascii=False, indent=1))
    out = OUT / "live.jsonl"
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("a", encoding="utf-8") as f:
        f.write(json.dumps(dict(row, at=time.strftime("%Y-%m-%d %H:%M:%S")), ensure_ascii=False) + "\n")
    print(f"→ {out}\n키패드 응답은 자동 측정하지 않습니다: 각 방식에서 PIN 입력 → '문 열림' 표시까지를 수동으로 10회 재세요.")


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("run", "replay", "report", "live"):
        p = sub.add_parser(name)
        p.add_argument("--csv", default=str(OUT / ("replay.csv" if name == "replay" else "results.csv")))
        p.add_argument("--base", default="http://127.0.0.1:8000")
        if name in ("run", "replay"):
            p.add_argument("--methods", nargs="+", default=list(CANDIDATES), choices=list(CANDIDATES))
            p.add_argument("--hog-frames", type=int, default=2, help="HOG 단독 검출 연속 프레임 수 (face 계열)")
            p.add_argument("--hold", type=float, default=1.5, help="마지막 검출 뒤 유지 시간 s (face 계열)")
        if name == "run":
            p.add_argument("--distance", choices=["30", "60", "100", "150"])
            p.add_argument("--pose", choices=["front", "side", "upper", "mask", "backlight", "lowlight"])
            p.add_argument("--empty", action="store_true", help="빈 배경 시도")
            p.add_argument("--reps", type=int, default=10)
            p.add_argument("--seconds", type=float, default=6.0)
            p.add_argument("--period", type=float, default=0.75, help="서버 분석 주기와 같게 둔다")
            p.add_argument("--save-frames", action="store_true", help="replay용 프레임 저장 (동의 필요)")
            p.add_argument("--no-wait", action="store_true", help="시도 사이에 Enter를 기다리지 않음")
        if name == "live":
            p.add_argument("--seconds", type=float, default=60)
            p.add_argument("--pid", type=int)
            p.add_argument("--label", default="")
    a = ap.parse_args(argv)
    {"run": cmd_run, "replay": cmd_replay, "report": cmd_report, "live": cmd_live}[a.cmd](a)


if __name__ == "__main__":
    main()
