"""최종 리포트 — 백화점 행사 결과보고 틀 (요약 → 행사 개요 → 진단·캠페인 근거 → 손익 시뮬레이션 → 인사이트 → 부록).
HTML(차트 내장, A4 인쇄 대응)과 엑셀(검증 결과 표) 두 가지로 내보냄."""
from __future__ import annotations

import base64
import html
import io
import math
from datetime import date

import pandas as pd

import report_charts as rc
import calibration
from diagnosis import fmt_growth, pc_status, purchase_status, trend_change
from config import DEFAULT_COMPANY
from wording import LABELS, benefit_label, eok, glossary_df, term
from finance import Assumptions, assumption_register, tipping_text

E = html.escape
BADGE = {"통과": "ok", "반려": "no", "양호": "ok", "주의": "cond", "미달": "no", "참고": "ref"}


def pct(x, d=1):
    return "∞" if isinstance(x, float) and not math.isfinite(x) else f"{x * 100:.{d}f}%"


def won(x):
    return eok(x, 1)


def _img(fig, width="100%"):
    b64 = base64.b64encode(rc.to_png(fig)).decode()
    return f'<img src="data:image/png;base64,{b64}" style="width:{width}">'


def _tbl(df: pd.DataFrame, num_cols=(), badge_cols=(), cls="t") -> str:
    head = "".join(f"<th>{E(str(c))}</th>" for c in df.columns)
    body = []
    for _, r in df.iterrows():
        tds = []
        for c in df.columns:
            v = r[c]
            if c in badge_cols:
                tds.append(f'<td><span class="b {BADGE.get(str(v), "ref")}">{E(LABELS.get(str(v), str(v)))}</span></td>')
            elif c in num_cols and isinstance(v, (int, float)):
                tds.append(f'<td class="n">{v:,.2f}</td>')
            else:
                txt = '' if v is None or (isinstance(v, float) and math.isnan(v)) else str(v)
                tds.append(f'<td class="neg">{E(txt)}</td>' if txt.startswith("-") and txt[1:2].isdigit() else f"<td>{E(txt)}</td>")
        body.append("<tr>" + "".join(tds) + "</tr>")
    return f'<table class="{cls}"><thead><tr>{head}</tr></thead><tbody>{"".join(body)}</tbody></table>'


CSS = """
:root{--navy:#1F3A5F;--blue:#2B5A9B;--ink:#1D2430;--mute:#5D6876;--line:#DCE2EA;--mist:#F4F6F9;
--ok:#2E8B57;--cond:#B7791F;--no:#C8423B}
*{box-sizing:border-box}body{font-family:'Noto Sans KR','Malgun Gothic',sans-serif;color:var(--ink);background:#fff;
margin:0;line-height:1.6;font-size:14px}.page{max-width:960px;margin:0 auto;padding:40px 36px 60px}
header{border-bottom:3px solid var(--navy);padding-bottom:14px;margin-bottom:22px}
.eyebrow{font-size:12px;letter-spacing:.08em;color:var(--mute);text-transform:uppercase}
h1{font-size:26px;margin:4px 0 8px;color:var(--navy)}h2{font-size:18px;color:var(--navy);margin:34px 0 10px;
padding-bottom:6px;border-bottom:1px solid var(--line)}h3{font-size:15px;margin:22px 0 8px}
.meta{display:flex;flex-wrap:wrap;gap:6px 22px;font-size:12.5px;color:var(--mute)}.meta b{color:var(--ink);font-weight:600}
.summary{background:var(--mist);border-left:4px solid var(--navy);padding:16px 20px;border-radius:6px}
.summary ul{margin:6px 0 0;padding-left:18px}.kpis{display:grid;grid-template-columns:repeat(4,1fr);gap:10px;margin:14px 0}
.kpi{border:1px solid var(--line);border-radius:8px;padding:10px 12px}.kpi .v{font-size:20px;font-weight:700;color:var(--navy)}
.kpi .l{font-size:12px;color:var(--mute)}table.t{border-collapse:collapse;width:100%;font-size:12.5px;margin:8px 0 4px}
table.t th{background:var(--navy);color:#fff;text-align:left;font-weight:600;padding:6px 8px}
table.t td{border-bottom:1px solid var(--line);padding:6px 8px;vertical-align:top}td.n{text-align:right;font-variant-numeric:tabular-nums}td.neg{color:#C8423B}
.b{display:inline-block;padding:1px 9px;border-radius:10px;font-size:11.5px;font-weight:600;color:#fff;white-space:nowrap}
.b.ok{background:var(--ok)}.b.cond{background:var(--cond)}.b.no{background:var(--no)}.b.ref{background:#8A94A3}
.grid2{display:grid;grid-template-columns:1fr 1fr;gap:12px}.card{border:1px solid var(--line);border-radius:8px;padding:12px 14px}
.lens{display:grid;grid-template-columns:repeat(4,1fr);gap:8px;margin:10px 0}.lens .card{padding:9px 11px}
.lens .t{font-weight:700;font-size:13px}.lens .d{font-size:12px;color:var(--mute)}.note{font-size:12px;color:var(--mute)}
.copy{background:#fff;border:1px dashed var(--blue);border-radius:6px;padding:8px 12px;font-style:italic;margin-top:6px}
.campaign{page-break-inside:avoid;margin-bottom:18px}.verdict{padding:8px 12px;border-radius:6px;font-weight:600}.verdict.ok{background:#F1F8F4;color:#2E6B47}.verdict.no{background:#FBEDEC;color:#9B2F29}table.pnl tr:nth-child(2) td,table.pnl tr:nth-child(6) td,table.pnl tr:nth-child(11) td{font-weight:700;background:#F4F6F9}footer{margin-top:40px;font-size:11.5px;color:var(--mute);border-top:1px solid var(--line);padding-top:10px}
@media print{.page{padding:0}h2{page-break-after:avoid}.campaign{page-break-before:always}}
@media (max-width:700px){.kpis,.lens{grid-template-columns:1fr 1fr}.grid2{grid-template-columns:1fr}}
"""


def _pnl_df(ev):
    p = ev["pnl"]
    f2 = lambda v: f"{v * 100:,.0f}"  # noqa: E731  (억 → 백만원)
    fp = lambda v: "" if v is None or pd.isna(v) else f"{v:.1%}"  # noqa: E731
    return pd.DataFrame({"항목": p["항목"].str.strip(), "작성 기준": p["작성 기준"], "캠페인 전": p["캠페인 전"].map(f2),
                         "구성비": p["구성비(전)"].map(fp), "캠페인 후": p["캠페인 후"].map(f2), "구성비 ": p["구성비(후)"].map(fp),
                         "증감액": p["증감액"].map(lambda v: f"{v * 100:+,.0f}"), "증감율": p["증감율"].map(fp), "비고": p["비고"]})


def _division_df(diag, data):
    ps = purchase_status(diag, data)
    v = ps.copy()
    for col in [c for c in ps.columns if c.startswith("매출 신장률") or c == "최근 3개월"]:
        v[col] = ps[col].map(fmt_growth)
    v["전체 대비(%p)"] = ps["전체 대비(%p)"].map(lambda x: "" if x == 0 else ("0.0" if abs(x) < 0.05 else (f"{x:.1f}" if x < 0 else f"+{x:.1f}")))
    v["매출 비중"] = ps["매출 비중"].map(lambda x: f"{x:.1f}%")
    v["매입부문"] = v["매입부문"].where(v["매입부문"] != v["매입부문"].shift(), "")
    return v


def _pc_html(data):
    d, tot = pc_status(data.pc)
    t = pd.DataFrame({"매입부문": d["매입부문"], "매입팀": d["매입팀"], "매입PC": d["매입PC"], "상품군": d.get("상품군", ""),
                      "구매고객수(금년)": d["구매고객수(금년)"].map("{:,.0f}".format), "구매고객수 신장률": d["구매고객수 신장률"].map(fmt_growth),
                      "구매금액(금년)": d["구매금액(금년)"].map("{:,.0f}".format), "구매금액 신장률": d["구매금액 신장률"].map(fmt_growth),
                      "객단가(금년)": d["객단가(금년)"].map("{:,.0f}".format), "객단가 신장률": d["객단가 신장률"].map(fmt_growth), "부진 원인": d["원인"].map(term)})
    for col in ("매입부문", "매입팀"):
        t[col] = t[col].where(t[col] != t[col].shift(), "")
    label = "가상 예시 데이터 — 실제 사내 수치 아님" if "가상" in str(data.meta.get("구매현황 시트", "")) else "사내 데이터"
    return (f"<b>매입PC별 구매 현황</b> <span class='note'>{label} · 단위 명·천원 · 전체 구매금액 {fmt_growth(tot['구매금액'])}, "
            f"구매고객수 {fmt_growth(tot['구매고객수'])}</span>" + _tbl(t))


def _margin_adjust_html(ev):
    t = ev.get("margin_adjust")
    if t is None:
        return ""
    d = pd.DataFrame({"할인율": t["할인율"].map(lambda v: f"{v:.0%}"), "할인가": t["할인가"].map(lambda v: f"{v:,.0f}"),
                      "M/G 차액(D)": t["M/G 차액(D)"].map(lambda v: f"{v:,.0f}"), "분담 의무(A)": t["분담 의무(A)"].map(lambda v: f"{v:,.0f}"),
                      "추가 분담(A−D)": t["추가 분담(A−D)"].map(lambda v: f"{v:,.0f}"), "적용 M/G": t["적용 M/G"].map(lambda v: f"{v:.1%}")})
    return (f"<b>공동판촉 할인 시 적용 M/G</b> <span class='note'>정상가 1만 원, M/G {ev['campaign']['마진율']:.0%}, "
            f"할인 차액 50% 분담</span>{_tbl(d)}")


def build_html(diag, out: dict, team: str = "", data=None, A: Assumptions | None = None) -> str:
    A = A or Assumptions()
    company = out.get("company", DEFAULT_COMPANY)
    results = out["results"]
    finals = [r["rounds"][-1] for r in results]
    total_rounds = sum(len(r["rounds"]) for r in results)
    rejected = sum(1 for r in results for x in r["rounds"] if x["eval"]["verdict"] == "반려")
    net_sum = sum(f["eval"]["summary"]["증분영업이익_2개월"] for f in finals if f["eval"]["verdict"] != "반려")

    P = [f"""<!doctype html><html lang="ko"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{E(company)} 상품군 캠페인 손익 검증 보고서</title>
<link href="https://fonts.googleapis.com/css2?family=Noto+Sans+KR:wght@400;600;700&display=swap" rel="stylesheet">
<style>{CSS}</style></head><body><div class="page">
<header><div class="eyebrow">{E(company)} · 캠페인 손익 검토 · 내부 검토용</div>
<h1>{E(company)} 상품군 캠페인 손익 검증 보고서</h1>
<div class="meta">{"<span>작성 <b>" + E(team) + "</b></span>" if team else ""}<span>작성일 <b>{date.today():%Y.%m.%d}</b></span>
<span>데이터 <b>산업통상부 주요 유통업체 매출동향(3사 합계)</b></span><span>분석 기간 <b>{E(diag.window_months[0])}~{E(diag.window_months[-1])}</b></span>
<span>실행 <b>{E(out['mode'])}</b></span></div></header>"""]

    # 분석 대상·마케팅 설정 (기본값이면 생략)
    from brief import MarketingBrief
    bf = MarketingBrief(**out["brief"]) if out.get("brief") else MarketingBrief()
    focus = out.get("focus") or []
    if focus or not bf.is_default():
        mode_txt = ("담당자 지정 — " + ", ".join(focus)) if focus else "AI 자동 선정(부진 상품군)"
        tasks = " · ".join(f"{t['대상상품군']} {t.get('상태', '')}/{t.get('캠페인과제', '')}" for t in diag.targets)
        chips = " · ".join(E(x) for x in bf.labels()) or "기본값"
        bp = out.get("budget_plan")
        bud = (f"<br><b>판촉 예산 배분</b> 전체 {eok(bp['전체'], None)} 중 승인안 사용 {eok(bp['사용'], 1)} · "
               + " · ".join(f"{E(k)} {eok(v, 1)}" for k, v in bp["배정"].items())) if bp else ""
        P.append(f"""<section class="summary"><b>분석 대상·선정방식</b> {E(mode_txt)} <span class="note">({E(tasks)})</span><br>
<b>마케팅 설정</b> {chips}{bud}</section>""")

    # 요약
    items = "".join(
        f"<li><b>{E(r['target']['대상상품군'])}</b> — {E(benefit_label(f['campaign'].혜택유형, f['campaign'].할인율_퍼센트))}, 예상 +{f['campaign'].예상매출증가율_퍼센트:g}% · "
        f"2개월 증분 영업이익 {won(f['eval']['summary']['증분영업이익_2개월'])}(흑자 확률 {f['eval']['summary']['흑자확률']:.0%}) · "
        f"<span class='b {'cond' if r.get('needs_review') or f['eval']['summary'].get('위험주의') else BADGE[f['eval']['verdict']]}'>{E(r['conclusion'])}</span></li>" for r, f in zip(results, finals))
    P.append(f"""<section class="summary"><b>요약</b><ul>{items}</ul>
<p class="note" style="margin:8px 0 0">{E(out['diag_summary'])}</p></section>
<div class="kpis"><div class="kpi"><div class="v">{diag.total_avg:+.1f}%</div><div class="l">백화점 전체 최근 3개월</div></div>
<div class="kpi"><div class="v">{len(results)}개</div><div class="l">우선 대응 상품군</div></div>
<div class="kpi"><div class="v">{rejected}/{total_rounds}</div><div class="l">반려된 안 / 검토한 안</div></div>
<div class="kpi"><div class="v">{won(net_sum)}</div><div class="l">최종안 증분 영업이익 합계</div></div></div>""")

    # 1. 행사 개요
    ov = pd.DataFrame([{"대상 상품군": f["campaign"].대상상품군, "캠페인": f["campaign"].캠페인명, "타깃": f["campaign"].stp.타깃,
                        "혜택": benefit_label(f['campaign'].혜택유형, f['campaign'].할인율_퍼센트), "기간·채널": f"{f['campaign'].기간} · {f['campaign'].채널}",
                        "판정": f["eval"]["verdict"]} for f in finals])
    P.append("<h2>1. 행사 개요</h2>" + _tbl(ov, badge_cols=("판정",)))

    # 2. 진단·캠페인 근거
    ctx = diag.context
    ctx_txt = (f"같은 기간 온라인 {ctx['온라인']:+.1f}%, 전체 유통 {ctx['전체유통']:+.1f}%보다 백화점이 높게 성장한 가운데 상품군 간 격차가 큼. "
               if ctx else "")
    P.append(f"""<h2>2. 진단·캠페인 근거</h2><p>{E(ctx_txt)}구매건수 {diag.count_avg:+.1f}% · 구매단가 {diag.price_avg:+.1f}%로
단가 쪽이 낮아 원인 가설은 <b>{E(diag.cause)}</b>. 매출 증가의 {diag.decomposition['구매건수_기여%']}%는 건수, {diag.decomposition['구매단가_기여%']}%는 단가에서 나옴.</p>
{_img(rc.diag_bar(diag), '78%')}""")
    P.append(f"<b>매입부문별 매출 현황</b> <span class='note'>단위 %, 차이 %p</span>" + _tbl(_division_df(diag, data)))
    if data is not None and data.pc is not None and len(data.pc):
        P.append(_pc_html(data))
    for r in results:
        t, c = r["target"], r["rounds"][-1]["campaign"]
        p = c.가설페르소나
        P.append(f"""<h3>{E(t['대상상품군'])} — 원인 가설 {E(t['원인가설'])}</h3><p>{E(t['진단코멘트'])}</p>
<div class="grid2"><div class="card"><b>STP</b><br>세분화: {E(c.stp.세분화)}<br>타깃: {E(c.stp.타깃)}<br>{f"타깃 선정 이유: {E(c.stp.타깃이유)}<br>" if c.stp.타깃이유 else ""}포지셔닝: {E(c.stp.포지셔닝)}</div>
<div class="card"><b>가설 페르소나</b> <span class="note">(고객 데이터 없이 상품군 특성 기반)</span><br>{E(p.이름)} · {p.나이}세 · {E(p.직업)}<br>
쇼핑 습관: {E(p.쇼핑습관)}<br>안 사는 이유: {E(p.안사는이유)}<br>반응할 혜택: {E(p.반응할혜택)}</div></div>
{f"<p><b>혜택 내용</b> {E(c.혜택내용)}</p>" if c.혜택내용 else ""}<div class="copy">{E(c.채널)} · “{E(c.문구)}”</div>
{f"<p class='note'>근거: {E(c.근거)}</p>" if c.근거 else ""}""")

    # 3. 손익 검증
    P.append("<h2>3. 캠페인 전후 손익 비교</h2><p class='note'>억원·월, 구성비 = 순매출 대비. 총매출 → 순매출(÷1.1) → 상품이익(순매출 × M/G, 공동판촉 시 적용 M/G) "
             "→ 매출차감액(에누리·사은·포인트) → 매출이익 → 판매관리비(광고판촉비·지급수수료·감가상각비) → 영업이익. "
             "승인 = 2개월 증분 영업이익(수요 선점·타 상품군 잠식 차감) ≥ 0, 그리고 예상 증가율 ≤ 일괄 20%·상품군 변동성×2·혜택 반응계수×혜택률.</p>")
    for r in results:
        for x in r["rounds"]:
            ev, c, v = x["eval"], x["campaign"], x["eval"]["summary"]
            ok = v["증분영업이익_2개월"] >= 0
            chk = pd.DataFrame([{"기준": c_["기준"], "실제값": c_["실제값"], "결과": "통과" if c_["통과"] else "미달"} for c_ in ev["checks"]])
            P.append(f"""<div class="campaign"><h3>{E(c.대상상품군)} {x['round']}안 — {E(benefit_label(c.혜택유형, c.할인율_퍼센트))}, 예상 증가율 {c.예상매출증가율_퍼센트:g}%
<span class="b {BADGE[ev['verdict']]}">{E(LABELS.get(ev['verdict'], ev['verdict']))}</span></h3>
{_tbl(_pnl_df(ev), cls='t pnl')}
<p class="note">2개월 보정: 캠페인 월 {eok(v['증분영업이익'], 1, True)} − 다음 달 앞당김 {eok(v['앞당김'], 1)} − 타 상품군 잠식 {eok(v['잠식'], 1)} = <b>{eok(v['증분영업이익_2개월'], 1, True)}</b>
 · 기준 매출 {eok(v['기준매출'], 1)}(점포 월 총매출 × 비중)</p>
<p class="verdict {'ok' if ok else 'no'}">✔ {E(v['결론'])} 흑자 확률 {v['흑자확률']:.0%}{' — 위험 주의(승인 기준은 충족하나 흑자 확률 70% 미만)' if v.get('위험주의') else ''}.</p>
{f'<p class="note">판정 전환점 · {E(tipping_text(v))}</p>' if tipping_text(v) else ''}
{_tbl(chk, badge_cols=('결과',))}
<p class="note">상품이익률 {v['상품이익률_전']:.1%} → {v['상품이익률_후']:.1%} · 손익분기 매출증가율 {pct(v['손익분기증가율'])} · 손익분기 M/G {pct(v['필요MG'])}</p>
{_margin_adjust_html(ev)}
<p><b>재무팀 의견</b> {E(x['cfo'].판정사유)}<br><b>{'수정 요청' if ev['verdict'] == '반려' else '실행 조건'}</b> {E(x['cfo'].마케터에게)}</p></div>""")

    # 4. 인사이트·향후 방향
    hist = pd.DataFrame([{"상품군": x["campaign"].대상상품군, "안": x["round"], "혜택": benefit_label(x['campaign'].혜택유형, x['campaign'].할인율_퍼센트),
                          "예상 매출증가율": f"{x['campaign'].예상매출증가율_퍼센트:g}%", "손익분기 매출증가율": pct(x["eval"]["summary"]["손익분기증가율"]),
                          "2개월 영업이익": won(x["eval"]["summary"]["증분영업이익_2개월"]), "흑자 확률": f"{x['eval']['summary']['흑자확률']:.0%}",
                          "판정": x["eval"]["verdict"],
                          "수정 내역": x["campaign"].수정내역 or "—"} for r in results for x in r["rounds"]])
    P.append("<h2>4. 인사이트·향후 방향</h2><h3>반려 이력</h3>" + _tbl(hist, badge_cols=("판정",)) + _img(rc.rounds_chart(results), "88%") +
             """<ul><li>M/G가 낮은 상품군은 가격할인으로 매출을 늘려도 할인 차액 분담과 매출 연동 판관비 때문에 영업이익이 줄어듦.</li>
<li>협력사가 분담하는 사은행사처럼 매출차감형 혜택이 M/G를 지키면서 영업이익을 남기는 대안이 됨.</li>
<li>다음 단계: 사내 거래조건·판관비 실적과 CRM 세분화를 연결해 가정값을 실제값으로 교체하고, 종료 후 실제 매출로 전후 손익 재정산.</li></ul>""")

    # 부록: 추세 변화·실적 보정
    if data is not None:
        tc = trend_change(data)
        if tc is not None:
            P.append("<h2>부록 0. 지난달 대비 진단 변화</h2>" + _tbl(tc))
        if data.actuals is not None:
            lab = " (가상 예시)" if "가상" in str(data.meta.get("실적입력 시트", "")) else ""
            cmp = calibration.compare(data.actuals)
            for col in ("예측 반응계수", "실제 반응계수"):
                cmp[col] = cmp[col].map(lambda x: "" if x is None or pd.isna(x) else f"{x:.2f}")
            cmp["오차(%p)"] = cmp["오차(%p)"].map(lambda x: f"{x:+.1f}")
            cmp["실제사용률(%)"] = cmp["실제사용률(%)"].map(lambda x: "" if pd.isna(x) else f"{x:g}") if "실제사용률(%)" in cmp else ""
            P.append(f"<h2>부록 0-2. 지난 캠페인 예측 vs 실적{lab}</h2>" + _tbl(cmp))
            ct, *_ = calibration.calibrate(data.actuals, Assumptions())
            ct = ct.copy()
            for col in ("기본값", "실적 평균", "보정값"):
                ct[col] = ct[col].map(lambda x: f"{x:.3f}")
            P.append("<p class='note'>보정값 = (기본값 × 2 + 실적 합) ÷ (2 + 건수) — 실적이 쌓일수록 실적 쪽으로 이동</p>" + _tbl(ct))
    if out.get("fallbacks"):
        P.append("<p class='note'>Claude 호출 대체: " + E("; ".join(out["fallbacks"])) + "</p>")

    # 부록
    P.append("<h2>부록 A. 가정값 출처표</h2>" + _tbl(assumption_register(A)))
    if data is not None:
        P.append("<h2>부록 B. 데이터 품질 점검</h2>" + _tbl(pd.DataFrame(data.quality), badge_cols=()))
        if data.meta:
            P.append("<h2>부록 C. 데이터 출처</h2>" + _tbl(pd.DataFrame(list(data.meta.items()), columns=["항목", "내용"])))
    P.append("<h2>부록 D. 용어 정의</h2>" + _tbl(glossary_df()))
    P.append(f"""<footer>본 보고서의 M/G·기준 매출 등은 공개 자료 기반 가정값이며 {E(company)} 사내 수치가 아님.
진단(증감률) 데이터는 롯데·현대·신세계 3사 합계 기준, 금액은 점포 1개 기준(월 총매출 {eok(A.store_monthly, 0)}, 기본 3사 평균 점포). 가설 페르소나는 실제 도입 시 CRM 세분화로 대체.</footer></div></body></html>""")
    return term(chr(10).join(P))   # 표준 용어로 통일 (판정 배지는 LABELS로 별도)


def to_excel_bytes(diag, out: dict, A: Assumptions | None = None, data=None) -> bytes:
    A = A or Assumptions()
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as xw:
        diag.table.to_excel(xw, sheet_name="①진단", index=False)
        rows = []
        for r in out["results"]:
            for x in r["rounds"]:
                c, ev = x["campaign"], x["eval"]
                rows.append({"상품군": c.대상상품군, "안": x["round"], "캠페인명": c.캠페인명, "혜택유형": c.혜택유형,
                             "할인율%": c.할인율_퍼센트, "예상증가율%": c.예상매출증가율_퍼센트, "마케팅비(억)": c.마케팅비용_억원,
                             "증분영업이익(억)": ev["summary"]["증분영업이익"], "상품이익률(전)": ev["summary"]["상품이익률_전"],
                             "상품이익률(후)": ev["summary"]["상품이익률_후"], "손익분기 매출증가율": ev["summary"]["손익분기증가율"],
                             "판정": ev["verdict"], "결론": ev["summary"]["결론"],
                             "재무팀 피드백": x["cfo"].마케터에게, "문구": c.문구})
        pd.DataFrame(rows).to_excel(xw, sheet_name="②③캠페인·검증이력", index=False)
        for r in out["results"]:
            ev = r["rounds"][-1]["eval"]
            name = r["target"]["대상상품군"][:8]
            ev["pnl"].to_excel(xw, sheet_name=f"{name}_전후손익", index=False)
        from promo_plan import plan_table
        month = str(pd.Period(str(data.growth.index[-1]), freq="M") + 1) if data is not None else None
        pt = plan_table(out, A, month)
        if not pt.empty:   # 실무 회신 양식(주차별 사은·에누리 계획) — 금액 단위 백만원, 추정치
            pt.to_excel(xw, sheet_name="사은계획(회신양식)", index=False)
        assumption_register(A).to_excel(xw, sheet_name="가정값", index=False)
        if data is not None:
            pd.DataFrame(data.quality).to_excel(xw, sheet_name="데이터품질", index=False)
        from brief import FIELD_NAMES, MarketingBrief
        bf = out.get("brief") or MarketingBrief().__dict__
        rows_b = [{"항목": "분석 대상", "값": ("담당자 지정 — " + ", ".join(out.get("focus") or [])) if out.get("focus") else "AI 자동 선정"}]
        rows_b += [{"항목": FIELD_NAMES.get(k, k), "값": ", ".join(map(str, v)) if isinstance(v, list) else ("(재무 가정값 사용)" if v is None else str(v))}
                   for k, v in bf.items()]
        pd.DataFrame(rows_b).to_excel(xw, sheet_name="마케팅설정", index=False)
    return buf.getvalue()
