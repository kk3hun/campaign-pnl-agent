"""Streamlit 화면: 엑셀 업로드 → ① 매출 진단 → ② 캠페인 제안 → ③ 손익 검증(반려 루프) → 최종 리포트.
실행:  streamlit run app.py
"""
from __future__ import annotations

import json
from html import escape as E
from pathlib import Path

import pandas as pd
import streamlit as st
import streamlit.components.v1 as components

import charts
from agents import _get_api_key, run_pipeline
from config import BENEFITS, CATEGORIES, COMPANIES, DEFAULT_COMPANY, FIN, MARGIN, MODEL
from data_loader import load_excel
from diagnosis import fmt_growth, pc_status, purchase_status, run_diagnosis
from finance import Assumptions, CampaignInput, assumption_register, evaluate, tornado
import calibration
import hashlib
from wording import plain, plain_df
from config import STORE_MONTHLY_GROSS
from diagnosis import trend_change


@st.cache_data(show_spinner=False, max_entries=20)
def cached_pipeline(key, _diag, _A, use_llm, max_rej, company):
    """같은 입력(엑셀·가정·회사·모드 = key)이면 다시 계산·Claude 호출하지 않음. _diag·_A는 key에 이미 반영돼 해시에서 제외."""
    lines = []
    out = run_pipeline(_diag, _A, use_llm=use_llm, max_rejections=max_rej, log=lines.append, company=company)
    out["log_lines"] = lines
    return out
from report import build_html, pct, to_excel_bytes, won

SAMPLE = Path(__file__).parent / "data" / "백화점_매출동향_2026-09.xlsx"
st.set_page_config(page_title="행사하면 남을까? — 캠페인 손익검증", layout="wide", initial_sidebar_state="expanded")

st.markdown("""<style>
@import url('https://cdn.jsdelivr.net/gh/orioncactus/pretendard@v1.3.9/dist/web/variable/pretendardvariable-dynamic-subset.min.css');
:root{--ink:#14202E;--navy:#0F2238;--navy2:#1C3553;--gold:#B08D57;--gold2:#E9DCC4;--mute:#6B7480;--line:#E6E8EC;--paper:#FAF9F6;
  --ok:#2F7A55;--ok-bg:#EAF4EE;--no:#B4433A;--no-bg:#F8EBE9;--warn:#9A6B1F;--warn-bg:#F7F0E2}
html, body, [class*="css"], .stMarkdown, .stDataFrame, button, input, label, textarea, select{
  font-family:'Pretendard Variable',Pretendard,'Malgun Gothic',sans-serif !important; letter-spacing:-0.01em}
.stApp{background:var(--paper)}
.block-container{padding-top:2.2rem;padding-bottom:4rem;max-width:1280px}
#MainMenu, footer, [data-testid="stToolbar"], [data-testid="stDecoration"]{visibility:hidden}
h1,h2,h3,h4,h5{color:var(--ink);letter-spacing:-0.02em}
h5{font-size:15px !important;font-weight:700 !important;margin:22px 0 10px !important;padding-left:10px;border-left:3px solid var(--gold)}
/* 사이드바 */
[data-testid="stSidebar"]{background:#fff;border-right:1px solid var(--line)}
[data-testid="stSidebar"] h3{font-size:12px !important;font-weight:700;color:var(--mute) !important;letter-spacing:.08em;margin-top:6px}
[data-testid="stSidebar"] [data-testid="stExpander"]{border:1px solid var(--line);border-radius:10px;background:var(--paper)}
/* 상단 */
.hero{position:relative;background:linear-gradient(135deg,var(--navy) 0%,var(--navy2) 100%);color:#fff;border-radius:16px;
  padding:30px 34px 28px;margin-bottom:18px;overflow:hidden;box-shadow:0 10px 30px rgba(15,34,56,.18)}
.hero:after{content:"";position:absolute;right:-60px;top:-60px;width:260px;height:260px;border-radius:50%;
  border:1px solid rgba(233,220,196,.18);box-shadow:0 0 0 40px rgba(233,220,196,.04)}
.hero .ey{font-size:12px;font-weight:600;letter-spacing:.16em;color:var(--gold2);text-transform:uppercase}
.hero h1{font-size:30px;font-weight:800;margin:8px 0 8px;color:#fff;padding:0;letter-spacing:-0.03em}
.hero p{margin:0;color:rgba(255,255,255,.72);font-size:14px}
.hero .chips{margin-top:16px;display:flex;gap:8px;flex-wrap:wrap}
.hero .chip{font-size:12px;padding:4px 11px;border-radius:999px;background:rgba(255,255,255,.08);border:1px solid rgba(255,255,255,.14);color:rgba(255,255,255,.85)}
/* 진행 단계 */
.steps{display:flex;align-items:center;gap:0;margin:6px 0 18px;padding:14px 20px;background:#fff;border:1px solid var(--line);border-radius:14px}
.step{display:flex;align-items:center;gap:10px;flex:1;font-size:12.5px;color:var(--mute)}
.step .n{width:26px;height:26px;border-radius:50%;display:flex;align-items:center;justify-content:center;font-weight:700;font-size:12px;
  border:1.5px solid #C9CED6;color:#9AA1AB;background:#fff;flex:none}
.step b{display:block;color:var(--ink);font-size:13.5px;font-weight:700}
.step.done .n{background:var(--navy);border-color:var(--navy);color:var(--gold2)}
.step .bar{flex:1;height:1.5px;background:var(--line);margin:0 14px}.step.done .bar{background:var(--gold)}
/* 탭 */
.stTabs [data-baseweb="tab-list"]{gap:4px;border-bottom:1px solid var(--line)}
.stTabs [data-baseweb="tab"]{height:46px;padding:0 16px;font-size:14.5px;font-weight:600;color:var(--mute)}
.stTabs [aria-selected="true"]{color:var(--navy) !important}
.stTabs [data-baseweb="tab-highlight"]{background:var(--gold) !important;height:2.5px}
.stTabs [data-baseweb="tab-panel"]{padding-top:18px}
/* 숫자 카드 */
.kpi{background:#fff;border:1px solid var(--line);border-radius:14px;padding:16px 18px 14px;height:100%;box-shadow:0 1px 2px rgba(20,32,46,.04)}
.kpi .l{font-size:12px;font-weight:600;color:var(--mute);margin-bottom:6px}
.kpi .v{font-size:26px;font-weight:800;color:var(--navy);font-variant-numeric:tabular-nums;letter-spacing:-0.03em;line-height:1.2}
.kpi .s{font-size:12px;color:#8C949E;margin-top:6px;line-height:1.45}
/* 배지·카드 */
.b{display:inline-block;padding:2px 10px;border-radius:999px;font-size:11.5px;font-weight:700;white-space:nowrap;vertical-align:middle}
.b.ok{background:var(--ok-bg);color:var(--ok)}.b.cond{background:var(--warn-bg);color:var(--warn)}.b.no{background:var(--no-bg);color:var(--no)}
.b.ref{background:#EEF0F3;color:var(--mute)}
.card{border:1px solid var(--line);border-radius:14px;padding:16px 18px;margin-bottom:12px;background:#fff;box-shadow:0 1px 2px rgba(20,32,46,.04)}
.card h4{margin:0 0 8px;font-size:15.5px;font-weight:700;color:var(--ink)}
.muted{color:var(--mute);font-size:13.5px;line-height:1.65}
.copy{border-left:2px solid var(--gold);background:var(--paper);padding:10px 14px;border-radius:0 8px 8px 0;font-size:13.5px;margin-top:10px;color:var(--ink)}
.verdict{border-radius:14px;padding:16px 20px;margin:6px 0 16px;font-size:14px;line-height:1.65;background:#fff;border:1px solid var(--line)}
.verdict.ok{border-left:4px solid var(--ok)}.verdict.cond{border-left:4px solid var(--warn)}.verdict.no{border-left:4px solid var(--no)}
/* 버튼·입력·표 */
.stButton>button[kind="primary"]{background:var(--navy);border:1px solid var(--navy);border-radius:10px;height:46px;font-weight:700;letter-spacing:.02em}
.stButton>button[kind="primary"]:hover{background:var(--navy2);border-color:var(--gold)}
.stDownloadButton>button{border-radius:10px;border:1px solid var(--line);font-weight:600}
[data-testid="stFileUploaderDropzone"]{background:#fff;border:1px dashed #CFD4DB;border-radius:12px;padding:10px 16px}
[data-testid="stDataFrame"]{border:1px solid var(--line);border-radius:12px;overflow:hidden;background:#fff}
[data-testid="stExpander"]{border-radius:12px}
[data-testid="stStatusWidget"], [data-testid="stStatus"]{border-radius:12px}
hr{border-color:var(--line) !important}
</style>""", unsafe_allow_html=True)

BADGE = {"통과": "ok", "반려": "no", "정상": "ok", "확인 필요": "no"}


def badge(t):
    return f'<span class="b {BADGE.get(t, "ref")}">{E(plain(t))}</span>'


def kpi(col, value, label, sub=""):
    col.markdown(f'<div class="kpi"><div class="l">{E(label)}</div><div class="v">{E(value)}</div>'
                 f'<div class="s">{E(sub)}</div></div>', unsafe_allow_html=True)


# ── 사이드바 ───────────────────────────────────────────────
with st.sidebar:
    st.markdown("### 실행 설정")
    company = st.selectbox("캠페인 제안 백화점", list(COMPANIES), index=list(COMPANIES).index(DEFAULT_COMPANY),
                           help="진단 데이터는 3사 합계로 같고, 캠페인 문구·리포트가 이 회사 기준으로 작성됨")
    team = st.text_input("팀명", "(팀명)")
    has_key = bool(_get_api_key())
    use_llm = st.toggle("Claude 에이전트 사용", value=has_key, disabled=not has_key,
                        help=f"{MODEL}. API 키는 .streamlit/secrets.toml 또는 환경변수 ANTHROPIC_API_KEY")
    st.caption(f"모드: {'Claude ' + MODEL if (has_key and use_llm) else '오프라인 규칙 기반 (API 키 없음)' if not has_key else '오프라인 규칙 기반'}")
    max_rej = st.slider("최대 반려 횟수", 1, 3, FIN["max_rejections"])
    st.divider()
    st.markdown("### 재무 가정")
    with st.expander("기준 매출·마진율·분담률·운영비"):
        store = st.number_input("3사 한 달 판매액 (억원) — 상품군 평소 매출 = 이 값 × 매출 비중", 1000.0, 100000.0, float(STORE_MONTHLY_GROSS), 500.0)
        s = st.slider("협력사와 함께 할인할 때 백화점 부담 비율", 0.0, 1.0, FIN["dept_share"], 0.05)
        adv = st.slider("광고판촉비율 (순매출 대비)", 0.0, 0.08, FIN["adv_rate"], 0.001, format="%.3f")
        cfee = st.slider("카드수수료율 (카드 결제 80% 가정)", 0.0, 0.04, FIN["card_fee"], 0.001, format="%.3f")
        inv_ = st.number_input("추가 투자비 (억원, 5년에 나눠 비용 처리)", 0.0, 50.0, FIN["invest"], 0.5)
        st.caption(f"행사 광고비 {FIN['marketing_cost']:g}억은 고정 (마케터 AI가 줄일 수 없음)")
        margins = {c: st.slider(f"마진율 — {c}", 0.05, 0.40, MARGIN[c], 0.01) for c in CATEGORIES}
    with st.expander("통과 기준"):
        st.caption("통과 = 2개월 동안 남는 돈이 줄지 않고, 기대 판매 증가가 세 한도(일괄 · 평소 오르내리는 폭 × k · 혜택 크기에 맞는 수준) 안일 것")
        max_g = st.slider("기대 판매 증가 일괄 한도", 0.05, 0.50, FIN["max_growth"], 0.01)
        z_k = st.slider("평소 오르내리는 폭의 몇 배까지 허용 (k)", 0.5, 4.0, FIN["z_k"], 0.5)
    with st.expander("2개월 보정·실제 결과 보정"):
        pf = st.slider("다음 달에 살 걸 미리 산 비율", 0.0, 0.5, FIN["pull_forward"], 0.05)
        can = st.slider("다른 매장에서 옮겨 온 비율", 0.0, 0.5, FIN["cannibalization"], 0.05)
        use_calib = st.toggle("지난 행사 실제 결과로 고친 값 사용", value=True)
    A_base = dict(store_monthly=store, dept_share=s, margins=margins, max_growth=max_g, z_k=z_k, adv_rate=adv, card_fee=cfee,
                  invest=inv_, pull_forward=pf, cannibalization=can)

# ── 데이터 ────────────────────────────────────────────────
st.markdown(f"""<div class="hero"><div class="ey">{E(company)} · Campaign P&amp;L Review</div>
<h1>안 팔리는 상품군, 행사하면 남을까?</h1>
<p>안 팔리는 곳을 찾고, 행사를 기획하고, 2개월 동안 정말 남는지 계산합니다. 계산은 프로그램이, 설명은 AI가 맡습니다.</p>
<div class="chips"><span class="chip">산업통상부 매출동향 2026.9</span><span class="chip">AI 3명 · 진단 · 마케터 · 재무</span>
<span class="chip">{'Claude ' + E(MODEL) if (has_key and use_llm) else '오프라인 규칙 모드'}</span></div></div>""",
            unsafe_allow_html=True)

c_up, c_run = st.columns([4, 1])
up = c_up.file_uploader("산업부 「주요 유통업체 매출동향」 엑셀 (비우면 2026년 9월호 기본 데이터)", type=["xlsx"],
                        label_visibility="collapsed")
try:
    data = load_excel(up if up else SAMPLE)
except Exception as ex:  # noqa: BLE001
    st.error(f"엑셀을 읽지 못함: {ex}")
    st.stop()
diag = run_diagnosis(data)
A = Assumptions(**A_base, shares=dict(zip(diag.table["상품군"], diag.table["최근월비중"])))
calib_table = None
if use_calib and data.actuals is not None:
    A, calib_table = calibration.apply(data.actuals, A)
run = c_run.button("에이전트 실행", type="primary", use_container_width=True)
q_ok = sum(q["결과"] == "정상" for q in data.quality)
c_up.caption(f"{'업로드 파일' if up else '기본 데이터: 산업통상부 2026년 9월호(2026.10.28 배포)'} · {data.period} · "
             f"데이터 품질 점검 {q_ok}/{len(data.quality)} 정상")
for w in data.warnings:
    st.warning(w)

if run:
    with st.status("에이전트 실행 중", expanded=False) as stt:
        try:
            key = (hashlib.md5(up.getvalue() if up else SAMPLE.read_bytes()).hexdigest(),
                   json.dumps(A_base, sort_keys=True, default=str), use_calib, company, use_llm, max_rej)
            out = cached_pipeline(key, diag, A, use_llm, max_rej, company)
            for line in out.get("log_lines", []):
                stt.write(line)
            st.session_state.update(out=out, diag=diag, data=data, A=A)
            stt.update(label="실행 완료", state="complete")
        except Exception as ex:  # noqa: BLE001
            stt.update(label="실행 오류", state="error")
            st.error(f"실행 오류: {ex}")

out = st.session_state.get("out")
if out and out.get("company") != company:
    st.info("백화점 선택이 바뀌었음 — ‘에이전트 실행’을 다시 누르면 문구·리포트가 새 회사 기준으로 바뀜")
diag_run = st.session_state.get("diag", diag)
A_run = st.session_state.get("A", A)

done = [True, bool(out), bool(out), bool(out)]
names = [("① 매출 진단", "안 팔리는 곳·이유"), ("② 캠페인 제안", "누구에게·어떤 혜택·문구"), ("③ 손익 검증", "행사 전후 남는 돈 비교"), ("결과보고", "HTML · 엑셀")]
st.markdown('<div class="steps">' + "".join(
    f'<div class="step {"done" if d else ""}"><span class="n">{"✓" if d else i + 1}</span><span><b>{n[2:] if n[0] in "①②③" else n}</b>{s_}</span>'
    f'{"<span class=bar></span>" if i < len(names) - 1 else ""}</div>'
    for i, ((n, s_), d) in enumerate(zip(names, done))) + "</div>", unsafe_allow_html=True)

tabs = st.tabs(["① 매출 진단", "② 캠페인 제안", "③ 손익 검증", "결과보고", "직접 계산해 보기", "데이터·가정"])

# ① 진단
with tabs[0]:
    k = st.columns(4)
    kpi(k[0], f"{diag.total_avg:+.1f}%", "백화점 전체 (최근 3개월)", f"{diag.window_months[0]} ~ {diag.window_months[-1]}")
    if diag.context:
        kpi(k[1], f"{diag.context['온라인']:+.1f}%", "온라인 (같은 기간)", f"전체 유통 {diag.context['전체유통']:+.1f}%")
    kpi(k[2], f"{diag.count_avg:+.1f}% / {diag.price_avg:+.1f}%", "구매 건수 / 1인당 구매액", f"매출 기여 {diag.decomposition['구매건수_기여%']}% / {diag.decomposition['구매단가_기여%']}%")
    if diag.targets and str(diag.targets[0].get("원인근거", "")).startswith("매입PC"):
        causes = sorted({"1인당 구매액 ↓" if "단가" in t["원인가설"] or "객단가" in t["원인가설"] else "손님 수 ↓" for t in diag.targets})
        kpi(k[3], " · ".join(causes), "안 팔리는 이유", " · ".join(t["대상상품군"] for t in diag.targets) + " (매장 구매 현황 기준)")
    else:
        kpi(k[3], plain(f"{diag.cause} 문제"), "안 팔리는 이유 (가설)", "건수·1인당 구매액 중 더 나쁜 쪽 (전체 기준)")
    st.write("")
    l, r = st.columns([1.15, 1])
    l.plotly_chart(charts.gap_bar(diag), use_container_width=True)
    r.plotly_chart(charts.channel_lines(data) if data.channel is not None else charts.purchase_lines(data), use_container_width=True)
    st.markdown("##### 매입부문별 매출 현황 (단위: %, ▲ = 감소)")
    ps = purchase_status(diag, data)
    num_cols = [c for c in ps.columns if c.startswith("매출 신장률") or c == "최근 3개월"]
    view = ps.copy()
    for col in num_cols:
        view[col] = ps[col].map(fmt_growth)
    view["전체 대비(%p)"] = ps["전체 대비(%p)"].map(lambda v: "" if v == 0 else ("0.0" if abs(v) < 0.05 else (f"▲{abs(v):.1f}" if v < 0 else f"+{v:.1f}")))
    view["매출 비중"] = ps["매출 비중"].map(lambda v: f"{v:.1f}%")
    view["매입부문"] = view["매입부문"].where(view["매입부문"] != view["매입부문"].shift(), "")
    st.dataframe(view.style.map(lambda v: "color:#C8423B" if isinstance(v, str) and v.startswith("▲") else "")
                 .apply(lambda r: ["font-weight:700; background-color:#F4F6F9" if r["매입부문"] == "백화점 전체" else "" for _ in r], axis=1),
                 hide_index=True, use_container_width=True, height=36 * (len(view) + 1) + 4)
    st.caption("공개 자료(3사 합계)엔 상품군별 손님 수·금액이 없어 증가율로 표시. 매장별 구매 현황(구매현황 시트)이 있으면 아래 표의 손님 수·1인당 구매액으로 안 팔리는 이유를 판정")
    with st.expander("상품군 진단 상세 (우선순위 점수·추세·평소 오르내리는 폭)"):
        st.caption("뒤처짐 배수 = (전체 증가율 − 상품군 증가율) ÷ 평소 오르내리는 폭. 1배 이상이면 부진, 우선순위 = 뒤처진 폭 × 매출 비중")
        st.dataframe(plain_df(diag.table.drop(columns=["상품군성격"]).assign(순위=lambda t: t["순위"].map(lambda v: "" if pd.isna(v) else str(int(v))))
                     .rename(columns={"부진z": "뒤처짐 배수", "부진폭": "뒤처진 폭(%p)"})),
                     hide_index=True, use_container_width=True)
    if data.pc is not None and len(data.pc):
        pcd, tot = pc_status(data.pc)
        is_sample = "가상" in str(data.meta.get("구매현황 시트", ""))
        st.markdown(f"##### 매입PC별 구매 현황 ({'가상 예시 데이터' if is_sample else '사내 데이터'} · 단위: 명, 천원) — "
                    f"전체 구매금액 {fmt_growth(tot['구매금액'])}, 구매고객수 {fmt_growth(tot['구매고객수'])}")
        if is_sample:
            st.caption("시연용 가상 데이터. 상품군 금액은 보도자료 9월 신장률·비중에 맞췄고, 고객수·객단가 분해는 가정임. 실제 사내 수치 아님")
        v2 = pd.DataFrame({"매입부문": pcd["매입부문"], "매입팀": pcd["매입팀"], "매입PC": pcd["매입PC"],
                           "상품군": pcd["상품군"] if "상품군" in pcd.columns else "",
                           "구매고객수(금년)": pcd["구매고객수(금년)"].map("{:,.0f}".format), "구매고객수(전년)": pcd["구매고객수(전년)"].map("{:,.0f}".format),
                           "손님 수 증가율": pcd["구매고객수 신장률"].map(fmt_growth),
                           "구매금액(금년)": pcd["구매금액(금년)"].map("{:,.0f}".format), "구매금액(전년)": pcd["구매금액(전년)"].map("{:,.0f}".format),
                           "금액 증가율": pcd["구매금액 신장률"].map(fmt_growth),
                           "1인당 구매액(금년)": pcd["객단가(금년)"].map("{:,.0f}".format), "1인당 구매액(전년)": pcd["객단가(전년)"].map("{:,.0f}".format),
                           "1인당 구매액 증가율": pcd["객단가 신장률"].map(fmt_growth), "안 팔리는 이유": pcd["원인"].map(plain)})
        for col in ("매입부문", "매입팀"):
            v2[col] = v2[col].where(v2[col] != v2[col].shift(), "")
        st.dataframe(v2.style.map(lambda v: "color:#C8423B" if isinstance(v, str) and v.startswith("▲") else ""),
                     hide_index=True, use_container_width=True)
    with st.expander("월별 증감률 히트맵 · 구매건수/단가 추이"):
        st.plotly_chart(charts.growth_heatmap(data), use_container_width=True)
        st.plotly_chart(charts.purchase_lines(data), use_container_width=True)
    if out:
        st.markdown("##### 진단 에이전트 코멘트")
        st.markdown(f'<div class="card muted">{E(plain(out["diag_summary"]))}</div>', unsafe_allow_html=True)
        for t in diag_run.targets:
            st.markdown(f'<div class="card"><h4>{E(t["대상상품군"])} · 우선순위 점수 {t["우선순위점수"]:.1f}</h4>'
                        f'<div class="muted">{E(plain(t["진단코멘트"]))}</div></div>', unsafe_allow_html=True)

# ② 캠페인 제안
with tabs[1]:
    if not out:
        st.info("‘에이전트 실행’을 누르면 마케터 에이전트의 캠페인안과 반려·수정 이력이 나옴")
    else:
        for res in out["results"]:
            t = res["target"]
            st.markdown(f"#### {E(t['대상상품군'])} &nbsp; {badge(res['rounds'][-1]['eval']['verdict'])}", unsafe_allow_html=True)
            cols = st.columns(len(res["rounds"]))
            for col, x in zip(cols, res["rounds"]):
                c, ev = x["campaign"], x["eval"]
                col.markdown(f"""<div class="card"><h4>{x['round']}안 · {E(c.캠페인명)} {badge(ev['verdict'])}</h4>
<div class="muted">{E(c.혜택유형)} <b>{c.할인율_퍼센트:g}%</b> · 기대 판매 +{c.예상매출증가율_퍼센트:g}% · 본전에 필요한 증가 {pct(ev['summary']['손익분기증가율'])} · 2개월 이익 변화 {won(ev['summary']['증분영업이익_2개월'])}</div>
<div class="copy">{E(c.문구)}</div>
{f'<div class="muted" style="margin-top:6px">수정: {E(plain(c.수정내역))}</div>' if c.수정내역 else ''}
<div style="margin-top:8px;font-size:13px"><b>재무 AI</b> {E(plain(x['cfo'].마케터에게))}</div></div>""", unsafe_allow_html=True)
            c = res["rounds"][-1]["campaign"]
            p = c.가설페르소나
            a, b = st.columns(2)
            a.markdown(f"""<div class="card"><h4>누구에게 팔까 (STP)</h4><div class="muted">고객 나누기 · {E(c.stp.세분화)}<br>겨냥할 고객 · {E(c.stp.타깃)}<br>
내세울 점 · {E(c.stp.포지셔닝)}<br>방향 · {E(plain(c.캠페인방향))}</div></div>""", unsafe_allow_html=True)
            b.markdown(f"""<div class="card"><h4>가설 고객상 · {E(p.이름)} ({p.나이}세, {E(p.직업)})</h4><div class="muted">
쇼핑 습관 · {E(p.쇼핑습관)}<br>안 사는 이유 · {E(p.안사는이유)}<br>반응할 혜택 · {E(p.반응할혜택)}</div></div>""", unsafe_allow_html=True)
            st.plotly_chart(charts.round_compare(res["rounds"]), use_container_width=True, key=f"rc{t['대상상품군']}")
            st.divider()

# ③ 손익 검증
def pnl_view(ev, key):
    """MD 전후 손익 비교표 + 결론 한 줄 (롯데 MD 손익 활용 예시 형식)."""
    fp = lambda v: "" if v is None or pd.isna(v) else f"{v:.1%}"  # noqa: E731
    p = ev["pnl"]
    view = plain_df(pd.DataFrame({"항목": p["항목"], "계산": p["작성 기준"], "행사 전": p["캠페인 전"].map(lambda v: f"{v:,.2f}"),
                         "비율(전)": p["구성비(전)"].map(fp), "행사 후": p["캠페인 후"].map(lambda v: f"{v:,.2f}"),
                         "비율(후)": p["구성비(후)"].map(fp), "변화": p["증감액"].map(lambda v: f"{v:+,.2f}"),
                         "변화율": p["증감율"].map(fp), "설명": p["비고"]}))
    st.dataframe(view.style.apply(lambda row: ["font-weight:700; background-color:#F4F6F9" if row["항목"] in ("순매출", "혜택 뺀 마진", "남는 돈")
                                               else "" for _ in row], axis=1),
                 hide_index=True, use_container_width=True, height=388, key=key,
                 column_config={"설명": st.column_config.TextColumn(width="large")})
    v = ev["summary"]
    st.markdown(f"""<div class="card" style="padding:8px 14px;font-size:13.5px">
<b>2개월로 보면</b> 행사 달 이익 변화 {v['증분영업이익']:+.2f}억 − 다음 달에 살 걸 미리 산 몫 {v['앞당김']:.2f}억 − 다른 매장에서 옮겨 온 몫 {v['잠식']:.2f}억
= <b>2개월 이익 변화 {v['증분영업이익_2개월']:+.2f}억</b></div>""", unsafe_allow_html=True)
    ok = v["증분영업이익_2개월"] >= 0
    st.markdown(f'<div class="verdict {"ok" if ok else "no"}">✔ {E(plain(v["결론"]))}</div>', unsafe_allow_html=True)
    st.dataframe(pd.DataFrame([{"통과 조건": plain(c_["기준"]), "실제값": plain(c_["실제값"]), "결과": "통과" if c_["통과"] else "미달"} for c_ in ev["checks"]])
                 .style.map(lambda t: "color:#C8423B;font-weight:700" if t == "미달" else ""), hide_index=True, use_container_width=True)


with tabs[2]:
    if not out:
        st.info("‘에이전트 실행’을 누르면 캠페인 전후 손익 비교 결과가 나옴")
    else:
        cats = [r["target"]["대상상품군"] for r in out["results"]]
        pick = st.radio("상품군", cats, horizontal=True, label_visibility="collapsed")
        res = out["results"][cats.index(pick)]
        rnd_labels = [f"{x['round']}안 ({x['campaign'].혜택유형} {x['campaign'].할인율_퍼센트:g}% · {x['eval']['verdict']})" for x in res["rounds"]]
        ri = st.radio("검토 안", range(len(rnd_labels)), index=len(rnd_labels) - 1, horizontal=True, format_func=lambda i: rnd_labels[i])
        x = res["rounds"][ri]
        ev, c, v = x["eval"], x["campaign"], x["eval"]["summary"]
        st.markdown(f'<div class="verdict {BADGE[ev["verdict"]]}"><b>{E(ev["verdict"])}</b> · 이익 날 확률 <b>{v["흑자확률"]:.0%}</b> '
                    f'— {E(plain(x["cfo"].판정사유))}<br><span class="muted">{E(plain(x["cfo"].마케터에게))}</span></div>', unsafe_allow_html=True)
        k = st.columns(4)
        kpi(k[0], won(v["증분영업이익_2개월"]), "2개월 이익 변화", f"행사 달 {v['증분영업이익']:+.2f}억 · 평소 한 달 판매액 {v['기준매출']:,.0f}억")
        kpi(k[1], f"{v['상품이익률_전']:.1%} → {v['상품이익률_후']:.1%}", "마진율 (판매액 대비)",
            f"할인 후 마진율 {v['적용MG']:.1%}" if v["처리"] == "M/G조정" else "가격 그대로: 마진율 유지")
        kpi(k[2], pct(v["손익분기증가율"]), "본전에 필요한 판매 증가", f"기대 {c.예상매출증가율_퍼센트:g}%")
        kpi(k[3], pct(v["증가율상한"]), "기대 판매 증가 한도 (셋 중 가장 낮은 값)", " · ".join(f"{plain(a)} {b:.1%}" for a, b in v["상한내역"].items()))
        st.write("")
        st.markdown(f"##### 행사 전후 남는 돈 비교 (억원, 한 달) — {E(c.혜택유형)} {c.할인율_퍼센트:g}%, 기대 판매 증가 {c.예상매출증가율_퍼센트:g}%")
        pnl_view(ev, f"pnl{pick}{ri}")
        if ev.get("margin_adjust") is not None:
            st.markdown(f"##### 협력사와 함께 할인하면 마진율이 얼마나 떨어지나 (정상가 1만 원, 마진율 {ev['campaign']['마진율']:.0%}, 할인액의 {A_run.dept_share:.0%}를 백화점이 부담)")
            ren = {"정상가 이익(B)": "정상가일 때 백화점 몫", "할인가 이익(C)": "할인가일 때 백화점 몫", "M/G 차액(D)": "줄어든 몫",
                   "분담 의무(A)": "할인액 중 부담할 몫", "추가 분담(A−D)": "추가로 내는 돈", "적용 M/G": "할인 후 마진율"}
            ma = ev["margin_adjust"][["할인율", "할인가", *ren]].rename(columns=ren)
            st.dataframe(ma.style.format({"할인율": "{:.0%}", "할인 후 마진율": "{:.1%}", **{c_: "{:,.0f}" for c_ in ["할인가", *list(ren.values())[:-1]]}}),
                         hide_index=True, use_container_width=True)

# 결과보고
with tabs[3]:
    if not out:
        st.info("에이전트를 실행하면 결과보고서가 만들어짐")
    else:
        data_run = st.session_state.get("data", data)
        html_doc = plain(build_html(diag_run, out, team, data_run, A_run))
        d1, d2, d3 = st.columns(3)
        d1.download_button("결과보고서 HTML", html_doc, f"{out['company']}_캠페인_결과보고.html", "text/html", use_container_width=True)
        d2.download_button("검증 결과 엑셀", to_excel_bytes(diag_run, out, A_run, data_run), f"{out['company']}_캠페인_검증결과.xlsx",
                           "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", use_container_width=True)
        d3.download_button("원자료 JSON", json.dumps(
            [{"상품군": r["target"]["대상상품군"], "결론": r["conclusion"],
              "이력": [x["campaign"].model_dump() | {"판정": x["eval"]["verdict"]} for x in r["rounds"]]}
             for r in out["results"]], ensure_ascii=False, indent=2), "결과.json", "application/json", use_container_width=True)
        components.html(html_doc, height=1500, scrolling=True)

# 손익 시뮬레이터
with tabs[4]:
    st.markdown('<div class="muted">행사 조건을 바꿔 보며 남는 돈이 어떻게 달라지는지 직접 계산</div>', unsafe_allow_html=True)
    c1, c2, c3 = st.columns(3)
    cat = c1.selectbox("상품군", [c for c in CATEGORIES if c != "식품"], index=5)
    bt = c1.selectbox("혜택 유형", list(BENEFITS), format_func=lambda k: f"{k} — {BENEFITS[k]['설명']}")
    d = c2.slider("할인율·혜택 비율(%)", 1.0, 30.0, 10.0, 0.5) / 100
    g = c2.slider("기대 판매 증가(%)", 0.0, 100.0, 15.0, 0.5) / 100
    cost = c3.number_input("행사 광고비(억원, 기준값보다 적으면 기준값 적용)", 0.0, 50.0, FIN["marketing_cost"], 0.5)
    vol = float(diag.table.set_index("상품군").loc[cat, "상대변동성"])
    ci = CampaignInput("시뮬레이션", cat, bt, 0.0 if bt == "체험행사" else d, g, cost)
    ev = evaluate(ci, A, vol)
    v = ev["summary"]
    k = st.columns(4)
    kpi(k[0], ev["verdict"], "판정", f"이익 날 확률 {v['흑자확률']:.0%}")
    kpi(k[1], won(v["증분영업이익_2개월"]), "2개월 이익 변화", f"평소 한 달 판매액 {v['기준매출']:,.0f}억")
    kpi(k[2], pct(v["손익분기증가율"]), "본전에 필요한 판매 증가")
    kpi(k[3], pct(v["증가율상한"]), "기대 판매 증가 한도", " · ".join(f"{plain(a_)} {b_:.1%}" for a_, b_ in v["상한내역"].items()))
    if ev["fixes"]:
        st.warning("재무 AI 권장안 — " + " / ".join(
            f"{plain(f['칸'])}: {f['현재값'] if isinstance(f['현재값'], str) else pct(f['현재값'])} → "
            f"{f['권장값'] if isinstance(f['권장값'], str) else pct(f['권장값'])}" for f in ev["fixes"]))
    a_, b_ = st.columns(2)
    a_.plotly_chart(charts.tornado(tornado(ci, A)), use_container_width=True, key="sim_tornado")
    b_.plotly_chart(charts.sim_hist(ev["sim"]), use_container_width=True, key="sim_hist")
    pnl_view(ev, "simpnl")

# 데이터·가정
with tabs[5]:
    tc = trend_change(data)
    if tc is not None:
        st.markdown("##### 지난달 대비 진단 변화 (새 달 보도자료를 넣으면 무엇이 바뀌었나)")
        st.dataframe(plain_df(tc).rename(columns={"부진 z 변화": "뒤처짐 배수 변화"}).style.format(precision=2).map(lambda t: "color:#C8423B;font-weight:700" if t == "신규 부진" else
                                  ("color:#2E8B57;font-weight:700" if t == "부진 해소" else "")), hide_index=True, use_container_width=True)
    if data.actuals is not None:
        st.markdown("##### 지난 행사 예측 vs 실제 결과" + (" (가상 예시)" if "가상" in str(data.meta.get("실적입력 시트", "")) else ""))
        cmp = plain_df(calibration.compare(data.actuals))
        st.dataframe(cmp.style.format({**{c_: "{:.1f}" for c_ in cmp.select_dtypes("number").columns},
                                       plain("예측 반응계수"): "{:.2f}", plain("실제 반응계수"): "{:.2f}", "오차(%p)": "{:+.1f}"}, na_rep=""),
                     hide_index=True, use_container_width=True)
        if calib_table is not None:
            st.markdown("##### 실제 결과로 고친 가정값 (보정값 = (기본값 × 2 + 실제값 합) ÷ (2 + 건수)) — 쓸수록 정확해짐")
            st.dataframe(plain_df(calib_table).style.format({"기본값": "{:.3f}", "실적 평균": "{:.3f}", "보정값": "{:.3f}"}),
                         hide_index=True, use_container_width=True)
    if out and (out.get("llm_log") or out.get("fallbacks")):
        st.markdown("##### Claude 호출 기록")
        for f_ in out.get("fallbacks", []):
            st.warning(f_)
        st.dataframe(pd.DataFrame(out["llm_log"]), hide_index=True, use_container_width=True)
    l, r = st.columns(2)
    l.markdown("##### 데이터 품질 점검")
    l.markdown("".join(f'<div class="card" style="padding:8px 12px">{badge(q["결과"])} <b>{E(q["점검 항목"])}</b>'
                       f'<div class="muted">{E(q["내용"])}</div></div>' for q in data.quality), unsafe_allow_html=True)
    r.markdown("##### 데이터 출처")
    if data.meta:
        r.dataframe(pd.DataFrame(list(data.meta.items()), columns=["항목", "내용"]), hide_index=True, use_container_width=True)
    r.markdown("##### 가정값 출처표")
    r.dataframe(plain_df(assumption_register(A)), hide_index=True, use_container_width=True)
    with st.expander("원자료 보기"):
        st.dataframe(data.growth, use_container_width=True)
        st.dataframe(data.purchase, use_container_width=True)
        st.dataframe(data.share, use_container_width=True)
        if data.channel is not None:
            st.dataframe(data.channel, use_container_width=True)
