"""주간 개발보고서(.docx) 자동 생성

    python tools/weekly_report.py --week 1
    python tools/weekly_report.py --week 2 --out reports/

입력
  - Git 커밋: 보고 기간(월~일)의 `git log`. 커밋 메시지 머리의 [RDL-XXX-NNN]으로 요구번호와 연결한다.
  - docs/progress.json: 일정(WBS) 실적, 마일스톤, 설계 변경 이력(changes), 주차별 요약·시험·이슈·순연·차주 계획 (직접 갱신)
출력
  - reports/RDL_주간개발보고서_N주차.docx (맑은 고딕, A4)
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
from datetime import date, datetime, timedelta
from pathlib import Path

from docx import Document
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor

FONT = "맑은 고딕"
REQ_RE = re.compile(r"^\[(RDL-[A-Z]{3}-\d{3}(?:[·,]\d{3})*|ETC)\]\s*(.*)$")


# ── 데이터 수집 ─────────────────────────────────────────
def git_commits(repo: Path, start: date, end: date) -> list[dict]:
    fmt = "%h%x1f%ad%x1f%s"
    cmd = ["git", "-C", str(repo), "log", "--date=short", f"--pretty=format:{fmt}",
           f"--since={start.isoformat()} 00:00", f"--until={(end + timedelta(days=1)).isoformat()} 00:00"]
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, check=True).stdout
    except (subprocess.CalledProcessError, FileNotFoundError):
        return []
    rows = []
    for line in reversed(out.splitlines()):
        h, d, s = line.split("\x1f")
        m = REQ_RE.match(s)
        req, text = (m.group(1), m.group(2)) if m else ("—", s)
        rows.append({"hash": h, "date": d, "req": req, "text": text})
    return rows


def planned_pct(start: date, end: date, until: date) -> float:
    if until < start:
        return 0
    total = (end - start).days + 1
    done = min((until - start).days + 1, total)
    return 100 * done / total


def status_of(plan: float, actual: int) -> str:
    if actual >= 100:
        return "완료"
    if plan == 0:
        return "선행" if actual > 0 else "예정"
    if actual + 10 < plan:
        return "지연"
    return "진행"


def expand_req(req: str) -> list[str]:
    """'RDL-CTL-001·002' → ['RDL-CTL-001', 'RDL-CTL-002']"""
    if not req.startswith("RDL-") or len(req) < 11:
        return []
    head = req[:8]
    return [head + n for n in re.split(r"[·,]", req[8:]) if n.isdigit()]


# ── 차트 ───────────────────────────────────────────────
def progress_chart(wbs: list[dict], week_end: date, path: Path) -> Path | None:
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.dates as mdates
        import matplotlib.font_manager as fm
        import matplotlib.pyplot as plt
        from matplotlib.patches import Patch
    except ImportError:
        return None
    fonts = [p for p in fm.findSystemFonts() if any(k in p for k in ("malgun", "Malgun", "NanumGothic", "NotoSansCJK"))]
    if fonts:
        fm.fontManager.addfont(fonts[0])
        matplotlib.rcParams["font.family"] = fm.FontProperties(fname=fonts[0]).get_name()
    fig, ax = plt.subplots(figsize=(8.6, 0.42 * len(wbs) + 1.0), dpi=200)
    for i, w in enumerate(wbs):
        s, e = date.fromisoformat(w["start"]), date.fromisoformat(w["end"])
        x, d = mdates.date2num(s), (e - s).days + 1
        ax.barh(i, d, left=x, color="#D9DEE5", edgecolor="#8A94A0", height=0.6)
        ax.barh(i, d * w.get("actual", 0) / 100, left=x, color="#4F7FC4", height=0.6)
        ax.text(x + d + 0.1, i, f"{w.get('actual', 0)}%", va="center", fontsize=7.5)
    cut = mdates.date2num(week_end + timedelta(days=1))
    ax.axvline(cut, color="#B03A2E", ls="--", lw=1)
    ax.set_yticks(range(len(wbs)))
    ax.set_yticklabels([f"{w['no']}. {w['task']}" for w in wbs], fontsize=7.5)
    ax.invert_yaxis()
    ax.xaxis.set_major_locator(mdates.DayLocator(interval=2))
    ax.xaxis.set_major_formatter(mdates.DateFormatter("%m/%d"))
    plt.setp(ax.get_xticklabels(), fontsize=7.5)
    ax.grid(axis="x", ls=":", alpha=0.6)
    ax.legend(handles=[Patch(color="#D9DEE5", label="계획 기간"), Patch(color="#4F7FC4", label="실적 진척")],
              fontsize=7.5, loc="lower right")
    plt.tight_layout()
    fig.savefig(path)
    plt.close(fig)
    return path


# ── docx 도우미 ─────────────────────────────────────────
def set_font(run, size=10.5, bold=False, color=None):
    run.font.name = FONT
    run._element.rPr.rFonts.set(qn("w:eastAsia"), FONT)
    run.font.size = Pt(size)
    run.bold = bold
    if color:
        run.font.color.rgb = RGBColor.from_string(color)


def para(doc, text, size=10.5, bold=False, color=None, align=None, after=4):
    p = doc.add_paragraph()
    set_font(p.add_run(text), size, bold, color)
    p.paragraph_format.space_after = Pt(after)
    if align:
        p.alignment = align
    return p


def heading(doc, text):
    p = doc.add_paragraph()
    p.paragraph_format.space_before = Pt(12)
    p.paragraph_format.space_after = Pt(6)
    p.paragraph_format.keep_with_next = True
    set_font(p.add_run(text), 13, True)
    pPr = p._p.get_or_add_pPr()
    bdr = OxmlElement("w:pBdr")
    b = OxmlElement("w:bottom")
    for k, v in (("w:val", "single"), ("w:sz", "6"), ("w:color", "1F5FBF"), ("w:space", "2")):
        b.set(qn(k), v)
    bdr.append(b)
    pPr.append(bdr)


def bullet(doc, text):
    p = doc.add_paragraph(style="List Bullet")
    set_font(p.add_run(text))
    p.paragraph_format.space_after = Pt(2)


def shade(cell, fill):
    tcPr = cell._tc.get_or_add_tcPr()
    sh = OxmlElement("w:shd")
    sh.set(qn("w:val"), "clear")
    sh.set(qn("w:color"), "auto")
    sh.set(qn("w:fill"), fill)
    tcPr.append(sh)


def table(doc, header, rows, widths_cm, center=(), color_fn=None):
    t = doc.add_table(rows=1, cols=len(header))
    t.style = "Table Grid"
    t.alignment = WD_TABLE_ALIGNMENT.CENTER
    for i, h in enumerate(header):
        c = t.rows[0].cells[i]
        c.text = ""
        set_font(c.paragraphs[0].add_run(h), 9.5, True)
        c.paragraphs[0].alignment = WD_ALIGN_PARAGRAPH.CENTER
        shade(c, "DCE6F1")
    for r in rows or [["" for _ in header]]:
        cells = t.add_row().cells
        for i, v in enumerate(r):
            cells[i].text = ""
            color = color_fn(r, i) if color_fn else None
            set_font(cells[i].paragraphs[0].add_run(str(v)), 9.5, color=color)
            if i in center:
                cells[i].paragraphs[0].alignment = WD_ALIGN_PARAGRAPH.CENTER
    t.autofit = False
    tblPr = t._tbl.tblPr
    layout = OxmlElement("w:tblLayout")
    layout.set(qn("w:type"), "fixed")
    tblPr.append(layout)
    for i, w in enumerate(widths_cm):
        t.columns[i].width = Cm(w)
    for row in t.rows:
        for i, w in enumerate(widths_cm):
            row.cells[i].width = Cm(w)
    doc.add_paragraph().paragraph_format.space_after = Pt(2)
    return t


# ── 보고서 ─────────────────────────────────────────────
def build(week: int, repo: Path, progress: dict, out_dir: Path) -> Path:
    start0 = date.fromisoformat(progress["project_start"])
    start = start0 + timedelta(days=7 * (week - 1))
    end = start + timedelta(days=6)
    wk = progress.get("weeks", {}).get(str(week), {})
    reqs = progress.get("requirements", {})
    commits = git_commits(repo, start, end)
    out_dir.mkdir(parents=True, exist_ok=True)

    doc = Document()
    sec = doc.sections[0]
    sec.page_width, sec.page_height = Cm(21.0), Cm(29.7)
    for side in ("left_margin", "right_margin", "top_margin", "bottom_margin"):
        setattr(sec, side, Cm(2.0))
    st = doc.styles["Normal"]
    st.font.name = FONT
    st.element.rPr.rFonts.set(qn("w:eastAsia"), FONT)
    st.font.size = Pt(10.5)
    hp = sec.header.paragraphs[0]
    hp.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    set_font(hp.add_run(f"RDL 주간 개발보고서 · {week}주차"), 8, color="8A94A0")

    para(doc, "원격 디지털 도어락 (RDL)", 11, color="5B6470", align=WD_ALIGN_PARAGRAPH.CENTER, after=2)
    para(doc, "주간 개발보고서", 20, True, align=WD_ALIGN_PARAGRAPH.CENTER, after=10)
    table(doc, ["항목", "내용", "항목", "내용"], [
        ["보고 주차", f"{week}주차", "보고 기간", f"{start} ~ {end}"],
        ["문서번호", f"RDL-WR-{week:02d}", "작성일", datetime.now().date().isoformat()],
        ["작성자", progress.get("author", ""), "팀원", progress.get("team", "") or "(해당 없음 — 1인 수행)"],
        ["기준 문서", progress.get("base_doc", ""), "이력 출처", f"Git 커밋 {len(commits)}건"],
    ], [3.0, 5.5, 3.0, 5.5])

    # 일정 진척
    week_actual = wk.get("wbs_actual", {})
    wbs = [dict(w, actual=week_actual.get(w["no"], w.get("actual", 0))) for w in progress.get("wbs", [])]
    rows, plan_sum, act_sum = [], 0, 0
    for w in wbs:
        s, e = date.fromisoformat(w["start"]), date.fromisoformat(w["end"])
        plan = planned_pct(s, e, end)
        act = int(w.get("actual", 0))
        plan_sum += plan
        act_sum += act
        rows.append([w["no"], w["task"], f"{s:%m/%d}–{e:%m/%d}", f"{plan:.1f}%", f"{act}%", status_of(plan, act)])
    n = max(1, len(wbs))

    heading(doc, "1. 금주 요약")
    summary = list(wk.get("summary", []))
    summary.append(f"진척률: 계획 {plan_sum / n:.1f}% / 실적 {act_sum / n:.1f}% (WBS 동일 가중 평균)")
    summary.append(f"금주 커밋 {len(commits)}건, 연결된 요구번호 {len({r for c in commits for r in expand_req(c['req'])})}개")
    for s in summary:
        bullet(doc, s)

    heading(doc, "2. 일정 진척 현황")
    table(doc, ["단계", "작업", "계획 기간", "계획 진척", "실적 진척", "상태"], rows,
          [1.2, 6.6, 2.6, 2.1, 2.1, 2.0], center=(0, 2, 3, 4, 5),
          color_fn=lambda r, i: "B4261F" if i == 5 and r[5] == "지연" else None)
    chart = progress_chart(wbs, end, out_dir / f".progress_w{week}.png") if wbs else None
    if chart:
        doc.add_picture(str(chart), width=Cm(16.5))
        doc.paragraphs[-1].alignment = WD_ALIGN_PARAGRAPH.CENTER
    para(doc, "마일스톤", 10.5, True)
    table(doc, ["ID", "내용", "목표일", "달성일", "상태"],
          [[m["id"], m["name"], m["target"][5:].replace("-", "/"), (m.get("done") or "")[5:].replace("-", "/"),
            "달성" if m.get("done") else ("지남" if date.fromisoformat(m["target"]) <= end else "진행")]
           for m in progress.get("milestones", [])],
          [1.5, 7.6, 2.6, 2.6, 2.3], center=(0, 2, 3, 4))

    heading(doc, "3. 금주 개발 이력 (Git 커밋)")
    table(doc, ["일자", "커밋", "요구번호", "내용"],
          [[c["date"][5:].replace("-", "/"), c["hash"], c["req"], c["text"]] for c in commits],
          [1.8, 2.0, 3.2, 9.6], center=(0, 1))

    heading(doc, "4. 요구사항 구현 현황 (금주 변동분)")
    touched: list[str] = []
    for c in commits:
        for rid in expand_req(c["req"]):
            if rid not in touched:
                touched.append(rid)
    status = {r[0]: r for r in wk.get("req_status", [])}
    req_rows = [[rid, reqs.get(rid, ""), status[rid][2] if rid in status else "진행",
                 status[rid][3] if rid in status else ""] for rid in touched]
    req_rows += [r for r in wk.get("req_status", []) if r[0] not in touched]
    table(doc, ["요구번호", "요구명", "상태", "비고"], req_rows, [3.2, 6.2, 2.2, 5.0], center=(2,))

    heading(doc, "5. 시험 결과")
    table(doc, ["TC", "시험명", "결과", "측정값 · 증빙"], wk.get("tests", []), [1.8, 4.6, 1.8, 8.4], center=(0, 2),
          color_fn=lambda r, i: ("1E7F4F" if r[2] == "Pass" else "B4261F" if r[2] == "Fail" else None) if i == 2 else None)

    heading(doc, "6. 이슈 및 조치 (원격 디버깅 포함)")
    table(doc, ["일자", "현상", "원인", "조치 · 확인 방법"], wk.get("issues", []), [1.8, 4.8, 4.8, 5.2], center=(0,))

    heading(doc, "7. 일정 순연 및 영향 분석")
    table(doc, ["순연 항목", "사유", "영향", "대책"], wk.get("delays", []), [4.1, 4.1, 4.2, 4.2])

    heading(doc, "8. 차주 계획")
    table(doc, ["단계", "작업", "계획 기간", "완료 기준"], wk.get("next", []), [1.2, 7.8, 3.2, 4.4], center=(0, 2))

    heading(doc, "9. 설계 변경 이력 (규격서 대비)")
    chg = [c for c in progress.get("changes", [])
           if date.fromisoformat(c["date"]) <= end and (week == 1 or date.fromisoformat(c["date"]) >= start)]
    para(doc, "개발규격서와 다르게 구현한 사항. 전체 이력과 상세 사유는 docs/설계변경이력.md.", 9, color="5B6470")
    table(doc, ["번호", "항목", "변경 전 → 후", "사유", "영향"],
          [[c["id"], c["item"], f"{c['before']} → {c['after']}", c["reason"], c["impact"]] for c in chg]
          or [["—", "금주 변경 없음", "", "", ""]],
          [1.8, 2.4, 3.6, 5.6, 3.2], center=(0,))

    heading(doc, "10. 첨부")
    for a in wk.get("attach", []) or ["(없음)"]:
        bullet(doc, a)

    out = out_dir / f"RDL_주간개발보고서_{week}주차.docx"
    doc.save(out)
    if chart:
        chart.unlink(missing_ok=True)
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description="RDL 주간 개발보고서 생성")
    ap.add_argument("--week", type=int, required=True)
    ap.add_argument("--repo", default=".")
    ap.add_argument("--progress", default="docs/progress.json")
    ap.add_argument("--out", default="reports")
    a = ap.parse_args()
    progress = json.loads(Path(a.progress).read_text(encoding="utf-8"))
    print(build(a.week, Path(a.repo), progress, Path(a.out)))


if __name__ == "__main__":
    main()
