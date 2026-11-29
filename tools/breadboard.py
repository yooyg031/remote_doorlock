"""RDL 브레드보드 배선 데이터 (시스템 ICD 4장의 단일 원본) + 배치도 그리기

    python tools/breadboard.py            # docs/img/rdl_breadboard.png / .svg 생성
    python tools/breadboard.py --md       # ICD 문서용 마크다운 표 출력

브레드보드: 830핀 (행 1–63, 열 a–e / f–j, 양쪽 전원 레일). 이 설계는 a–e 쪽과 그 옆 레일(A측 레일)만 쓴다.
  - 열 a: 아두이노에서 오는 점퍼, 레일로 가는 점퍼, 저항 다리 (바깥쪽)
  - 열 e: 부품·모듈 핀 (가운데 홈 쪽)
  - A측 레일: + = 5V, − = GND
"""
from __future__ import annotations

import argparse
from pathlib import Path

# (ID, 기능, 아두이노 핀, config.h 매크로, 방향(아두이노 기준), 행, 부품 쪽 연결, 권장 선 색)
SIGNALS = [
    ("W01", "키패드 행 R1", "D2", "PIN_KEY_R1", "출력(스캔)", 5, "키패드 1번 핀", "주황"),
    ("W02", "키패드 행 R2", "D3", "PIN_KEY_R2", "출력(스캔)", 6, "키패드 2번 핀", "주황"),
    ("W03", "키패드 행 R3", "D4", "PIN_KEY_R3", "출력(스캔)", 7, "키패드 3번 핀", "주황"),
    ("W04", "키패드 행 R4", "D5", "PIN_KEY_R4", "출력(스캔)", 8, "키패드 4번 핀", "주황"),
    ("W05", "키패드 열 C1", "D6", "PIN_KEY_C1", "입력(풀업)", 9, "키패드 5번 핀", "노랑"),
    ("W06", "키패드 열 C2", "D7", "PIN_KEY_C2", "입력(풀업)", 10, "키패드 6번 핀", "노랑"),
    ("W07", "키패드 열 C3", "D8", "PIN_KEY_C3", "입력(풀업)", 11, "키패드 7번 핀", "노랑"),
    ("W08", "키패드 열 C4", "D9", "PIN_KEY_C4", "입력(풀업)", 12, "키패드 8번 핀", "노랑"),
    ("W09", "서보 신호", "D10", "PIN_SERVO", "출력(PWM 50 Hz)", 15, "서보 신호선(주황/노랑)", "흰색"),
    ("W10", "녹색 LED", "A0", "PIN_LED_G", "출력", 20, "녹색 LED 애노드(긴 다리)", "초록"),
    ("W11", "적색 LED", "A1", "PIN_LED_R", "출력", 24, "적색 LED 애노드(긴 다리)", "빨강 외 색*"),
    ("W12", "능동부저", "A2", "PIN_BUZZER", "출력", 28, "부저 + 단자", "보라"),
    ("W13", "초음파 Trig", "A3", "PIN_US_TRIG", "출력(10 µs 펄스)", 34, "초음파 Trig 핀", "파랑"),
    ("W14", "초음파 Echo", "A4", "PIN_US_ECHO", "입력", 35, "초음파 Echo 핀", "초록"),
    ("W15", "리드 스위치", "A5", "PIN_REED", "입력(INPUT_PULLUP)", 40, "리드 모듈 S(신호) 핀", "갈색"),
]

POWER = [
    ("P01", "5V 공급", "5V", "A측 레일 +", "빨강"),
    ("P02", "접지", "GND", "A측 레일 −", "검정"),
]

# 브레드보드 안 연결: (ID, 행/위치, 열, 연결 대상, 부품, 비고)
BOARD = [
    ("B01", 16, "a", "레일 +", "서보 전원(빨강) 행", "점퍼"),
    ("B02", 17, "a", "레일 −", "서보 GND(갈색/검정) 행", "점퍼"),
    ("B03", 21, "a", "레일 −", "녹색 LED 캐소드 행", "220 Ω 저항"),
    ("B04", 25, "a", "레일 −", "적색 LED 캐소드 행", "220 Ω 저항"),
    ("B05", 29, "a", "레일 −", "부저 − 단자 행", "점퍼"),
    ("B06", 33, "a", "레일 +", "초음파 VCC 행", "점퍼"),
    ("B07", 36, "a", "레일 −", "초음파 GND 행", "점퍼"),
    ("B08", 41, "a", "레일 +", "리드 모듈 + 행", "점퍼"),
    ("B09", 42, "a", "레일 −", "리드 모듈 − 행", "점퍼"),
]

# 부품 배치 (열 e): (부품, 시작 행, 끝 행, 핀 설명)
PARTS = [
    ("4×4 키패드", 5, 12, "R1 R2 R3 R4 C1 C2 C3 C4"),
    ("서보", 15, 17, "신호 · + · −"),
    ("녹색 LED", 20, 21, "+ · −"),
    ("적색 LED", 24, 25, "+ · −"),
    ("능동부저", 28, 29, "+ · −"),
    ("초음파 HC-SR04", 33, 36, "VCC · Trig · Echo · GND"),
    ("리드 스위치 모듈", 40, 42, "S · + · −"),
]


def md_tables() -> str:
    out = ["| ID | 신호 | 아두이노 핀 | 방향 (아두이노 기준) | 브레드보드 행 (열 a ← 아두이노, 열 e ← 부품) | 부품 쪽 | 권장 선 색 |",
           "|---|---|---|---|---|---|---|"]
    for s in SIGNALS:
        out.append(f"| {s[0]} | {s[1]} | **{s[2]}** | {s[4]} | **{s[5]}행** | {s[6]} | {s[7]} |")
    out += ["", "| ID | 연결 | 아두이노 핀 | 브레드보드 | 권장 선 색 |", "|---|---|---|---|---|"]
    for p in POWER:
        out.append(f"| {p[0]} | {p[1]} | **{p[2]}** | {p[3]} | {p[4]} |")
    out += ["", "| ID | 행 | 열 | → 연결 | 대상 | 부품 |", "|---|---|---|---|---|---|"]
    for b in BOARD:
        out.append(f"| {b[0]} | {b[1]} | {b[2]} | {b[3]} | {b[4]} | {b[5]} |")
    return "\n".join(out)


def draw(out_dir: Path) -> None:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.font_manager as fm
    import matplotlib.pyplot as plt
    from matplotlib.patches import FancyBboxPatch, Rectangle

    fonts = [p for p in fm.findSystemFonts() if any(k in p for k in ("malgun", "Malgun", "NanumGothic", "NotoSansCJK-Regular"))]
    if fonts:
        fm.fontManager.addfont(fonts[0])
        matplotlib.rcParams["font.family"] = fm.FontProperties(fname=fonts[0]).get_name()

    ROWS = 46
    col_y = {c: i for i, c in enumerate("abcde")}          # a=0 … e=4 (아래 → 위)
    col_y.update({c: 6 + i for i, c in enumerate("fghij")})  # 가운데 홈 다음 f=6 … j=10
    fig, ax = plt.subplots(figsize=(17, 9.6), dpi=160)
    ax.set_xlim(-6, ROWS + 3)
    ax.set_ylim(-12.6, 14)
    ax.set_aspect("equal")
    ax.axis("off")

    # 보드
    ax.add_patch(FancyBboxPatch((0, -3.2), ROWS + 0.6, 17.2, boxstyle="round,pad=0.2", fc="#F4F1EA", ec="#B8B2A6"))
    ax.add_patch(Rectangle((0.3, 4.75), ROWS, 0.5, fc="#E2DDD2", ec="none"))  # 가운데 홈
    # 레일 (A측: 아래)
    ax.plot([0.6, ROWS], [-1.0, -1.0], color="#D33", lw=1.2)
    ax.plot([0.6, ROWS], [-2.4, -2.4], color="#2B5DB8", lw=1.2)
    ax.text(-0.3, -1.0, "+5V", ha="right", va="center", fontsize=9, color="#D33", fontweight="bold")
    ax.text(-0.3, -2.4, "GND", ha="right", va="center", fontsize=9, color="#2B5DB8", fontweight="bold")
    ax.text(-0.3, -3.6, "A측 레일", ha="right", va="center", fontsize=8, color="#666")
    for x in range(1, ROWS + 1):
        for y in (-0.6, -1.4):
            ax.plot(x, y + 0.0 if y > -1 else y, "s", ms=2.2, color="#C9C3B8")
        for y in (-2.0, -2.8):
            ax.plot(x, y, "s", ms=2.2, color="#C9C3B8")
        for c, y in col_y.items():
            ax.plot(x, y, "s", ms=2.6, color="#BDB6AA")
        if x % 5 == 0 or x == 1:
            ax.text(x, -4.6 + 0.9, str(x), ha="center", fontsize=7, color="#555")
            ax.text(x, 11.1, str(x), ha="center", fontsize=7, color="#555")
    for c, y in col_y.items():
        ax.text(0.2, y, c, ha="right", va="center", fontsize=8, color="#555")
    ax.text(ROWS / 2, 12.3, "830핀 브레드보드 — 사용 영역 행 1–46 (열 f–j · 반대쪽 레일은 예비)", ha="center", fontsize=11, fontweight="bold")

    colors = {"주황": "#E8892B", "노랑": "#D6B400", "흰색": "#9AA3AE", "초록": "#2E9E5B", "빨강 외 색*": "#B65FCF",
              "보라": "#7A3EB1", "파랑": "#2B6FD6", "갈색": "#8A5A2B"}

    # 부품 (열 e 위쪽에 블록으로 표시)
    for name, r0, r1, pins in PARTS:
        ax.add_patch(FancyBboxPatch((r0 - 0.35, 4.0 - 0.3), r1 - r0 + 0.7, 0.6, boxstyle="round,pad=0.05", fc="#1B1F24", ec="none"))
        for x in range(r0, r1 + 1):
            ax.plot(x, 4.0, "o", ms=4.2, color="#F2C94C")
        ax.text((r0 + r1) / 2, 6.9, name, ha="center", fontsize=8.5, fontweight="bold")
        ax.text((r0 + r1) / 2, 6.2, pins, ha="center", fontsize=6.8, color="#444")

    # LED 저항 (열 a ↔ GND 레일)
    for row in (21, 25):
        ax.add_patch(Rectangle((row - 0.18, -2.4), 0.36, 2.4, fc="#E6C79C", ec="#8A6A3A", lw=0.8))
        ax.text(row + 0.45, -1.2, "220Ω", fontsize=6.5, rotation=90, va="center")
    # 보드 안 점퍼 (열 a → 레일)
    for _, row, _, to, _, kind in BOARD:
        if "저항" in kind:
            continue
        y_to = -1.0 if "+" in to else -2.4
        ax.plot([row, row], [0, y_to], color="#D33" if "+" in to else "#222", lw=2.2, solid_capstyle="round")
        ax.plot(row, y_to, "o", ms=3.5, color="#D33" if "+" in to else "#222")

    # 아두이노 헤더 (보드 아래)
    ax.add_patch(FancyBboxPatch((0.5, -11.0), ROWS - 1, 3.2, boxstyle="round,pad=0.2", fc="#0E6E8C", ec="none"))
    ax.text(1.2, -10.4, "Arduino UNO (보드 아래쪽에 놓음) — 헤더 핀 → 열 a로 점퍼 1가닥씩", color="white", fontsize=9, fontweight="bold")
    for i, (pid, name, pin, macro, d, row, comp, col) in enumerate(SIGNALS):
        x = row
        ax.add_patch(Rectangle((x - 0.45, -8.9), 0.9, 0.9, fc="#111", ec="white", lw=0.6))
        ax.text(x, -9.45, pin, color="white", ha="center", va="center", fontsize=6.8, fontweight="bold")
        c = colors.get(col, "#666")
        ax.plot([x, x], [-8.0, 0.0], color=c, lw=2.2, solid_capstyle="round")
        ax.plot(x, 0.0, "o", ms=3.5, color=c)
    for x, pin, c in ((2, "5V", "#D33"), (3.2, "GND", "#222")):
        ax.add_patch(Rectangle((x - 0.45, -8.9), 0.9, 0.9, fc="#111", ec="white", lw=0.6))
        ax.text(x, -9.45, pin, color="white", ha="center", va="center", fontsize=6.5, fontweight="bold")
        y_to = -1.0 if pin == "5V" else -2.4
        ax.plot([x, x], [-8.0, y_to], color=c, lw=2.4)
        ax.plot(x, y_to, "o", ms=3.5, color=c)
    ax.text(ROWS + 1.0, -9.6, "USB → 라즈베리파이\n9V → DC 잭(VIN)", fontsize=8, va="center", color="#0E6E8C")
    ax.text(0.5, -11.9, "개략도: 아두이노 헤더 순서는 배선 편의상 행 순서로 펼쳐 그림 — 실제 핀 위치는 보드 인쇄를 따른다.  "
            "점(●)이 꽂는 곳이며, 레일 선 위를 그냥 지나가는 점퍼는 레일과 연결되지 않는다.", fontsize=8, color="#444")
    ax.text(0.5, 13.3, "열 a = 아두이노·레일 점퍼 / 열 e = 부품 핀  ·  같은 행 a–e는 내부에서 연결됨  ·  *적색 LED 선은 빨강을 피해 5V와 헷갈리지 않게",
            fontsize=8, color="#444")

    out_dir.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_dir / "rdl_breadboard.png", bbox_inches="tight")
    fig.savefig(out_dir / "rdl_breadboard.svg", bbox_inches="tight")
    plt.close(fig)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--md", action="store_true")
    ap.add_argument("--out", default="docs/img")
    a = ap.parse_args()
    if a.md:
        print(md_tables())
    else:
        draw(Path(a.out))
        print("docs/img/rdl_breadboard.png, .svg")
