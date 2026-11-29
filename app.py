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
@import url('https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&display=swap');
@import url('https://cdn.jsdelivr.net/gh/orioncactus/pretendard@v1.3.9/dist/web/variable/pretendardvariable-dynamic-subset.min.css');
:root{--bg:#08090a;--card:#111214;--line:#1f2023;--ink:#f7f8f8;--sub:#a6a8ad;--dim:#62666d;
  --acc:#7c83f7;--ok:#4cb782;--no:#f27a86;--warn:#f2c94c}
html, body, [class*="css"], .stMarkdown, .stDataFrame, button, input, label, textarea, select, p, li{
  font-family:Inter,'Pretendard Variable',Pretendard,'Malgun Gothic',sans-serif !important;letter-spacing:-0.01em}
html, body, .stMarkdown p{font-size:14px}
.stApp{background:var(--bg);
  background-image:radial-gradient(ellipse 70% 38% at 50% -8%, rgba(124,131,247,.20), rgba(124,131,247,0) 70%)}
[data-testid="stHeader"]{background:transparent}
.block-container{padding-top:2.6rem;padding-bottom:4rem;max-width:1180px}
#MainMenu, footer, [data-testid="stToolbar"], [data-testid="stDecoration"]{visibility:hidden}
h1,h2,h3,h4,h5{color:var(--ink) !important;letter-spacing:-0.02em}
/* 사이드바 */
[data-testid="stSidebar"]{background:#0b0c0e;border-right:1px solid var(--line)}
[data-testid="stSidebar"] h3{font-size:11px !important;font-weight:600;color:var(--dim) !important;letter-spacing:.08em;text-transform:uppercase;margin:10px 0 4px}
/* 상단 */
.hero{padding:6px 0 18px}
.hero h1{font-size:34px;font-weight:600;margin:0 0 6px;padding:0;letter-spacing:-0.035em;
  background:linear-gradient(180deg,#ffffff 0%,#b4b6bc 100%);-webkit-background-clip:text;background-clip:text;color:transparent !important}
.hero p{margin:0;color:var(--sub);font-size:15px}
.steps{display:flex;align-items:center;gap:10px;margin:4px 0 6px;font-size:13px;color:var(--dim)}
.steps .s{display:flex;align-items:center;gap:6px}.steps .s.done{color:var(--ink)}
.steps .d{width:7px;height:7px;border-radius:50%;background:#2a2b2f}.steps .s.done .d{background:var(--acc);box-shadow:0 0 8px rgba(124,131,247,.7)}
.steps .ar{color:#35373c}
.cap{color:var(--dim);font-size:12.5px;margin-top:4px}
/* 탭 */
.stTabs [data-baseweb="tab-list"]{gap:2px;border-bottom:1px solid var(--line)}
.stTabs [data-baseweb="tab"]{height:42px;padding:0 14px;font-size:14px;font-weight:500;color:var(--dim);background:transparent}
.stTabs [data-baseweb="tab"]:hover{color:var(--sub)}
.stTabs [aria-selected="true"]{color:var(--ink) !important}
.stTabs [data-baseweb="tab-highlight"]{background:var(--acc) !important;height:2px}
.stTabs [data-baseweb="tab-border"]{display:none}
.stTabs [data-baseweb="tab-panel"]{padding-top:22px}
/* 결론 한 줄 */
.lead{font-size:17px;font-weight:500;color:var(--ink);margin:0 0 16px;line-height:1.55}
.lead .m{color:var(--sub);font-weight:400}
/* 카드 */
.kpi,.card,.verdict{background:var(--card);border:1px solid var(--line);border-radius:12px}
.kpi{padding:16px 18px;height:100%}
.kpi .l{font-size:12.5px;color:var(--sub);margin-bottom:8px}
.kpi .v{font-size:26px;font-weight:600;color:var(--ink);font-variant-numeric:tabular-nums;letter-spacing:-0.03em;line-height:1.2}
.kpi .s{font-size:12px;color:var(--dim);margin-top:6px}
.card{padding:16px 18px;margin-bottom:12px}
.card h4{margin:0 0 6px;font-size:15px;font-weight:600}
.muted{color:var(--sub);font-size:13.5px;line-height:1.7}
.copy{border-top:1px solid var(--line);padding-top:10px;margin-top:10px;font-size:13.5px;color:var(--ink)}
.verdict{padding:14px 18px;margin:4px 0 14px;font-size:14px;line-height:1.65;color:var(--sub)}
.verdict b{color:var(--ink)}
/* 상태: 점 + 글씨색 */
.b{font-size:12.5px;font-weight:600;white-space:nowrap}
.b:before{content:"●";font-size:9px;margin-right:5px;vertical-align:2px}
.b.ok{color:var(--ok)}.b.no{color:var(--no)}.b.cond{color:var(--warn)}.b.ref{color:var(--dim)}
/* 버튼·입력·표·expander */
.stButton>button,.stDownloadButton>button{border-radius:8px;height:40px;font-weight:500;border:1px solid var(--line);background:var(--card);color:var(--ink)}
.stButton>button[kind="primary"]{background:var(--acc);border:1px solid var(--acc);color:#fff}
.stButton>button[kind="primary"]:hover{background:#8f95f9;border-color:#8f95f9}
[data-testid="stFileUploaderDropzone"]{background:var(--card);border:1px dashed #2a2b2f;border-radius:10px;padding:6px 14px}
[data-testid="stDataFrame"]{border:1px solid var(--line);border-radius:10px;overflow:hidden}
[data-testid="stExpander"] details{background:var(--card);border:1px solid var(--line) !important;border-radius:12px}
[data-testid="stExpander"] summary{color:var(--sub);font-size:13.5px}
[data-testid="stExpander"] summary:hover{color:var(--ink)}
[data-testid="stStatus"] details, [data-testid="stStatusWidget"]{background:var(--card);border:1px solid var(--line) !important;border-radius:12px}
[data-testid="stAlert"]{background:var(--card);border:1px solid var(--line);border-radius:12px;color:var(--sub)}
hr{border-color:var(--line) !important}
iframe{border-radius:12px}
</style>""", unsafe_allow_html=True)

BADGE = {"통과": "ok", "반려": "no", "정상": "ok", "확인 필요": "no", "조건부": "cond"}


def badge(t):
    return f'<span class="b {BADGE.get(t, "ref")}">{E(plain(t))}</span>'


def kpi(col, value, label, sub=""):
    col.markdown(f'<div class="kpi"><div class="l">{E(label)}</div><div class="v">{E(value)}</div>'
                 f'<div class="s">{E(sub)}</div></div>', unsafe_allow_html=True)


def lead(text, more=""):
    st.markdown(f'<div class="lead">{text}{f" <span class=m>{more}</span>" if more else ""}</div>', unsafe_allow_html=True)


RED_TXT, GREEN_TXT, ROW_BG = "color:#f27a86", "color:#4cb782", "background-color:#16172a"

# ── 사이드바 ───────────────────────────────────────────────
with st.sidebar:
    st.markdown("### 실행 설정")
    company = st.selectbox("캠페인 제안 백화점", list(COMPANIES), index=list(COMPANIES).index(DEFAULT_COMPANY),
                           help="진단 데이터는 3사 합계로 같고, 캠페인 문구·리포트가 이 회사 기준으로 작성됨")
    team = st.text_input("팀명", "(팀명)")
    has_key = bool(_get_api_key())
    use_llm = st.toggle("Claude 에이전트 사용", value=has_key, disabled=not has_key,
                        help=f"{MODEL}. API 키는 .streamlit/secrets.toml 또는 환경변수 ANTHROPIC_API_KEY")
    max_rej = st.slider("최대 반려 횟수", 1, 3, FIN["max_rejections"])
    st.markdown("### 재무 가정")
    with st.expander("기준 매출·마진율·분담률·운영비", expanded=False):
        store = st.number_input("3사 한 달 판매액 (억원)", 1000.0, 100000.0, float(STORE_MONTHLY_GROSS), 500.0,
                                help="상품군 평소 매출 = 이 값 × 매출 비중")
        s = st.slider("협력사와 함께 할인할 때 백화점 부담 비율", 0.0, 1.0, FIN["dept_share"], 0.05)
        adv = st.slider("광고판촉비율 (순매출 대비)", 0.0, 0.08, FIN["adv_rate"], 0.001, format="%.3f",
                        help=f"행사 광고비 {FIN['marketing_cost']:g}억은 고정 (마케터 AI가 줄일 수 없음)")
        cfee = st.slider("카드수수료율 (카드 결제 80% 가정)", 0.0, 0.04, FIN["card_fee"], 0.001, format="%.3f")
        inv_ = st.number_input("추가 투자비 (억원)", 0.0, 50.0, FIN["invest"], 0.5, help="5년에 나눠 비용 처리")
        margins = {c: st.slider(f"마진율 — {c}", 0.05, 0.40, MARGIN[c], 0.01) for c in CATEGORIES}
    with st.expander("통과 기준", expanded=False):
        max_g = st.slider("기대 판매 증가 일괄 한도", 0.05, 0.50, FIN["max_growth"], 0.01,
                          help="통과 = 2개월 동안 남는 돈이 줄지 않고, 기대 판매 증가가 세 한도(일괄 · 평소 오르내리는 폭 × k · 혜택 크기에 맞는 수준) 안일 것")
        z_k = st.slider("평소 오르내리는 폭의 몇 배까지 허용 (k)", 0.5, 4.0, FIN["z_k"], 0.5)
    with st.expander("2개월 보정·실제 결과 보정", expanded=False):
        pf = st.slider("다음 달에 살 걸 미리 산 비율", 0.0, 0.5, FIN["pull_forward"], 0.05)
        can = st.slider("다른 매장에서 옮겨 온 비율", 0.0, 0.5, FIN["cannibalization"], 0.05)
        use_calib = st.toggle("지난 행사 실제 결과로 고친 값 사용", value=True)
    A_base = dict(store_monthly=store, dept_share=s, margins=margins, max_growth=max_g, z_k=z_k, adv_rate=adv, card_fee=cfee,
                  invest=inv_, pull_forward=pf, cannibalization=can)

# ── 상단 · 데이터 ─────────────────────────────────────────
st.markdown("""<div class="hero"><h1>안 팔리는 상품군, 행사하면 남을까?</h1>
<p>안 팔리는 곳을 찾고, 행사를 기획하고, 2개월 동안 정말 남는지 계산합니다.</p></div>""", unsafe_allow_html=True)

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
c_up.markdown(f'<div class="cap">{"업로드 파일" if up else "기본 데이터 · 산업통상부 2026.9"} · {E(data.period)} · '
              f'품질 점검 {q_ok}/{len(data.quality)}</div>', unsafe_allow_html=True)
for w in data.warnings:
    st.warning(w)

# 아래 두 자리는 실행 여부와 상관없이 항상 만들어 둠 — 화면 구성이 바뀌면 탭 선택이 첫 탭으로 초기화되기 때문
run_box, info_box = st.container(), st.container()
if run:
    with run_box, st.status("에이전트 실행 중", expanded=False) as stt:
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
    info_box.info("백화점 선택이 바뀌었음 — ‘에이전트 실행’을 다시 누르면 문구·리포트가 새 회사 기준으로 바뀜")
diag_run = st.session_state.get("diag", diag)
A_run = st.session_state.get("A", A)

done = [True, bool(out), bool(out), bool(out)]
st.markdown('<div class="steps">' + '<span class="ar">→</span>'.join(
    f'<span class="s {"done" if d else ""}"><span class="d"></span>{n}</span>'
    for n, d in zip(["진단", "제안", "검증", "보고"], done)) + "</div>", unsafe_allow_html=True)

tabs = st.tabs(["진단", "캠페인", "손익 검증", "결과보고"])

# ① 진단 — 결론 1줄 + KPI 3개 + 차트 1개
with tabs[0]:
    tg = diag.targets
    pc_based = bool(tg) and str(tg[0].get("원인근거", "")).startswith("매입PC")
    causes = sorted({"1인당 구매액 ↓" if "단가" in t["원인가설"] or "객단가" in t["원인가설"] else "손님 수 ↓" for t in tg}) if tg else []
    names_ = " · ".join(t["대상상품군"] for t in tg) if tg else "없음"
    lead(f"부진 상품군은 {E(names_)} — 평소보다 크게 뒤처졌습니다.",
         f"원인은 {E(' · '.join(causes))}" if causes else "")
    k = st.columns(3)
    kpi(k[0], f"{diag.total_avg:+.1f}%", "백화점 전체 · 최근 3개월", f"{diag.window_months[0]} ~ {diag.window_months[-1]}")
    kpi(k[1], names_, "부진 상품군", "평소 폭 대비 1배 이상")
    kpi(k[2], " · ".join(causes) if pc_based else plain(f"{diag.cause} 문제"), "안 팔리는 이유",
        "매장 구매 현황 기준" if pc_based else "전체 기준 가설")
    st.plotly_chart(charts.gap_bar(diag), use_container_width=True)

    with st.expander("자세히 보기"):
        if out:
            st.markdown(f'<div class="card"><h4>진단 에이전트 코멘트</h4><div class="muted">{E(plain(out["diag_summary"]))}'
                        + "".join(f'<br><br><b>{E(t["대상상품군"])}</b> · 우선순위 점수 {t["우선순위점수"]:.1f} — {E(plain(t["진단코멘트"]))}'
                                  for t in diag_run.targets) + "</div></div>", unsafe_allow_html=True)
        k2 = st.columns(3)
        if diag.context:
            kpi(k2[0], f"{diag.context['온라인']:+.1f}%", "온라인 · 같은 기간", f"전체 유통 {diag.context['전체유통']:+.1f}%")
        kpi(k2[1], f"{diag.count_avg:+.1f}% / {diag.price_avg:+.1f}%", "구매 건수 / 1인당 구매액",
            f"기여 {diag.decomposition['구매건수_기여%']}% / {diag.decomposition['구매단가_기여%']}%")
        st.plotly_chart(charts.channel_lines(data) if data.channel is not None else charts.purchase_lines(data), use_container_width=True)
        st.markdown("##### 매입부문별 매출 현황 (단위: %, ▲ = 감소)",
                    help="공개 자료(3사 합계)엔 상품군별 손님 수·금액이 없어 증가율로 표시")
        ps = purchase_status(diag, data)
        num_cols = [c for c in ps.columns if c.startswith("매출 신장률") or c == "최근 3개월"]
        view = ps.copy()
        for col in num_cols:
            view[col] = ps[col].map(fmt_growth)
        view["전체 대비(%p)"] = ps["전체 대비(%p)"].map(lambda v: "" if v == 0 else ("0.0" if abs(v) < 0.05 else (f"▲{abs(v):.1f}" if v < 0 else f"+{v:.1f}")))
        view["매출 비중"] = ps["매출 비중"].map(lambda v: f"{v:.1f}%")
        view["매입부문"] = view["매입부문"].where(view["매입부문"] != view["매입부문"].shift(), "")
        st.dataframe(view.style.map(lambda v: RED_TXT if isinstance(v, str) and v.startswith("▲") else "")
                     .apply(lambda r: [f"font-weight:700; {ROW_BG}" if r["매입부문"] == "백화점 전체" else "" for _ in r], axis=1),
                     hide_index=True, use_container_width=True, height=36 * (len(view) + 1) + 4)
        st.markdown("##### 상품군 진단 상세",
                    help="뒤처짐 배수 = (전체 증가율 − 상품군 증가율) ÷ 평소 오르내리는 폭. 1배 이상이면 부진, 우선순위 = 뒤처진 폭 × 매출 비중")
        st.dataframe(plain_df(diag.table.drop(columns=["상품군성격"]).assign(순위=lambda t: t["순위"].map(lambda v: "" if pd.isna(v) else str(int(v))))
                     .rename(columns={"부진z": "뒤처짐 배수", "부진폭": "뒤처진 폭(%p)"})),
                     hide_index=True, use_container_width=True)
        if data.pc is not None and len(data.pc):
            pcd, tot = pc_status(data.pc)
            is_sample = "가상" in str(data.meta.get("구매현황 시트", ""))
            st.markdown(f"##### 매입PC별 구매 현황 ({'가상 예시' if is_sample else '사내 데이터'} · 명, 천원)",
                        help=(f"전체 구매금액 {fmt_growth(tot['구매금액'])}, 구매고객수 {fmt_growth(tot['구매고객수'])}. "
                              + ("시연용 가상 데이터. 상품군 금액은 보도자료 9월 신장률·비중에 맞췄고, 고객수·객단가 분해는 가정임. 실제 사내 수치 아님" if is_sample else "")))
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
            st.dataframe(v2.style.map(lambda v: RED_TXT if isinstance(v, str) and v.startswith("▲") else ""),
                         hide_index=True, use_container_width=True)
        st.markdown("##### 월별 증감률 · 구매건수/단가 추이")
        st.plotly_chart(charts.growth_heatmap(data), use_container_width=True)
        st.plotly_chart(charts.purchase_lines(data), use_container_width=True)

# ② 캠페인 — 상품군별 최종안 카드
with tabs[1]:
    if not out:
        st.info("‘에이전트 실행’을 누르면 마케터 에이전트의 캠페인안과 반려·수정 이력이 나옴")
    else:
        n_ok = sum(r["rounds"][-1]["eval"]["verdict"] == "통과" for r in out["results"])
        lead(f"최종안 {len(out['results'])}개 중 {n_ok}개 통과.", "처음 안이 반려되면 재무 AI가 고칠 점을 주고 다시 씁니다.")
        cols = st.columns(len(out["results"]))
        for col, res in zip(cols, out["results"]):
            x = res["rounds"][-1]
            c, ev = x["campaign"], x["eval"]
            ben = "체험행사" if c.혜택유형 == "체험행사" else f"{c.혜택유형} {c.할인율_퍼센트:g}%"
            col.markdown(f"""<div class="card"><div class="muted">{E(res['target']['대상상품군'])} · {len(res['rounds'])}안째</div>
<h4 style="margin-top:4px">{E(c.캠페인명)}</h4>
<div class="muted">{E(ben)} · 2개월 {won(ev['summary']['증분영업이익_2개월'])} · {badge(ev['verdict'])}</div>
<div class="copy">{E(c.문구)}</div></div>""", unsafe_allow_html=True)
        for res in out["results"]:
            t = res["target"]
            with st.expander(f"반려·수정 과정 보기 — {t['대상상품군']}"):
                rc = st.columns(len(res["rounds"]))
                for col, x in zip(rc, res["rounds"]):
                    c, ev = x["campaign"], x["eval"]
                    col.markdown(f"""<div class="card"><h4>{x['round']}안 · {E(c.캠페인명)} {badge(ev['verdict'])}</h4>
<div class="muted">{E(c.혜택유형)} <b>{c.할인율_퍼센트:g}%</b> · 기대 판매 +{c.예상매출증가율_퍼센트:g}% · 본전에 필요한 증가 {pct(ev['summary']['손익분기증가율'])} · 2개월 이익 변화 {won(ev['summary']['증분영업이익_2개월'])}</div>
<div class="copy">{E(c.문구)}</div>
{f'<div class="muted" style="margin-top:6px">수정: {E(plain(c.수정내역))}</div>' if c.수정내역 else ''}
<div class="muted" style="margin-top:8px"><b>재무 AI</b> {E(plain(x['cfo'].마케터에게))}</div></div>""", unsafe_allow_html=True)
                c = res["rounds"][-1]["campaign"]
                p = c.가설페르소나
                a, b = st.columns(2)
                a.markdown(f"""<div class="card"><h4>누구에게 팔까 (STP)</h4><div class="muted">고객 나누기 · {E(c.stp.세분화)}<br>겨냥할 고객 · {E(c.stp.타깃)}<br>
내세울 점 · {E(c.stp.포지셔닝)}<br>방향 · {E(plain(c.캠페인방향))}</div></div>""", unsafe_allow_html=True)
                b.markdown(f"""<div class="card"><h4>가설 고객상 · {E(p.이름)} ({p.나이}세, {E(p.직업)})</h4><div class="muted">
쇼핑 습관 · {E(p.쇼핑습관)}<br>안 사는 이유 · {E(p.안사는이유)}<br>반응할 혜택 · {E(p.반응할혜택)}</div></div>""", unsafe_allow_html=True)
                st.plotly_chart(charts.round_compare(res["rounds"]), use_container_width=True, key=f"rc{t['대상상품군']}")


# ③ 손익 검증
def pnl_view(ev, key):
    """MD 전후 손익 비교표 + 2개월 보정 + 결론 + 통과 조건표."""
    fp = lambda v: "" if v is None or pd.isna(v) else f"{v:.1%}"  # noqa: E731
    p = ev["pnl"]
    view = plain_df(pd.DataFrame({"항목": p["항목"], "계산": p["작성 기준"], "행사 전": p["캠페인 전"].map(lambda v: f"{v:,.2f}"),
                         "비율(전)": p["구성비(전)"].map(fp), "행사 후": p["캠페인 후"].map(lambda v: f"{v:,.2f}"),
                         "비율(후)": p["구성비(후)"].map(fp), "변화": p["증감액"].map(lambda v: f"{v:+,.2f}"),
                         "변화율": p["증감율"].map(fp), "설명": p["비고"]}))
    st.dataframe(view.style.apply(lambda row: [f"font-weight:700; {ROW_BG}" if row["항목"] in ("순매출", "혜택 뺀 마진", "남는 돈")
                                               else "" for _ in row], axis=1),
                 hide_index=True, use_container_width=True, height=388, key=key,
                 column_config={"설명": st.column_config.TextColumn(width="large")})
    v = ev["summary"]
    st.markdown(f"""<div class="card muted">
<b>2개월로 보면</b> 행사 달 이익 변화 {v['증분영업이익']:+.2f}억 − 다음 달에 살 걸 미리 산 몫 {v['앞당김']:.2f}억 − 다른 매장에서 옮겨 온 몫 {v['잠식']:.2f}억
= <b>2개월 이익 변화 {v['증분영업이익_2개월']:+.2f}억</b></div>""", unsafe_allow_html=True)
    ok = v["증분영업이익_2개월"] >= 0
    st.markdown(f'<div class="verdict">{badge("통과" if ok else "반려")}&nbsp; {E(plain(v["결론"]))}</div>', unsafe_allow_html=True)
    st.dataframe(pd.DataFrame([{"통과 조건": plain(c_["기준"]), "실제값": plain(c_["실제값"]), "결과": "통과" if c_["통과"] else "미달"} for c_ in ev["checks"]])
                 .style.map(lambda t: f"{RED_TXT};font-weight:700" if t == "미달" else ""), hide_index=True, use_container_width=True)


with tabs[2]:
    if not out:
        st.info("‘에이전트 실행’을 누르면 캠페인 전후 손익 비교 결과가 나옴")
    else:
        cats = [r["target"]["대상상품군"] for r in out["results"]]
        rc1, rc2 = st.columns([1, 2])
        pick = rc1.radio("상품군", cats, horizontal=True, label_visibility="collapsed")
        res = out["results"][cats.index(pick)]
        rnd_labels = [f"{x['round']}안 ({x['campaign'].혜택유형} {x['campaign'].할인율_퍼센트:g}% · {x['eval']['verdict']})" for x in res["rounds"]]
        ri = rc2.radio("검토 안", range(len(rnd_labels)), index=len(rnd_labels) - 1, horizontal=True,
                       format_func=lambda i: rnd_labels[i], label_visibility="collapsed")
        x = res["rounds"][ri]
        ev, c, v = x["eval"], x["campaign"], x["eval"]["summary"]
        st.markdown(f'<div class="lead">{badge(ev["verdict"])}&nbsp; 이익 날 확률 {v["흑자확률"]:.0%}'
                    f' <span class="m">— {E(pick)} {x["round"]}안, {E(c.혜택유형)} {c.할인율_퍼센트:g}%</span></div>', unsafe_allow_html=True)
        k = st.columns(3)
        kpi(k[0], won(v["증분영업이익_2개월"]), "2개월 이익 변화", f"행사 달 {v['증분영업이익']:+.2f}억")
        kpi(k[1], pct(v["손익분기증가율"]), "본전에 필요한 판매 증가", f"기대 {c.예상매출증가율_퍼센트:g}%")
        kpi(k[2], pct(v["증가율상한"]), "기대 판매 증가 한도", "셋 중 가장 낮은 값")
        st.write("")
        with st.expander("자세히 보기 — 재무 AI 의견 · 손익표 · 통과 조건"):
            st.markdown(f'<div class="card muted"><b>재무 AI</b> {E(plain(x["cfo"].판정사유))}<br>{E(plain(x["cfo"].마케터에게))}</div>',
                        unsafe_allow_html=True)
            k3 = st.columns(3)
            kpi(k3[0], f"{v['상품이익률_전']:.1%} → {v['상품이익률_후']:.1%}", "마진율 (판매액 대비)",
                f"할인 후 {v['적용MG']:.1%}" if v["처리"] == "M/G조정" else "가격 그대로")
            kpi(k3[1], f"{v['기준매출']:,.0f}억", "평소 한 달 판매액", pick)
            st.caption(" · ".join(f"{plain(a)} {b:.1%}" for a, b in v["상한내역"].items()))
            st.markdown(f"##### 행사 전후 남는 돈 비교 (억원, 한 달) — {E(c.혜택유형)} {c.할인율_퍼센트:g}%, 기대 판매 증가 {c.예상매출증가율_퍼센트:g}%")
            pnl_view(ev, f"pnl{pick}{ri}")
            if ev.get("margin_adjust") is not None:
                st.markdown(f"##### 협력사와 함께 할인하면 마진율이 얼마나 떨어지나",
                            help=f"정상가 1만 원, 마진율 {ev['campaign']['마진율']:.0%}, 할인액의 {A_run.dept_share:.0%}를 백화점이 부담")
                ren = {"정상가 이익(B)": "정상가일 때 백화점 몫", "할인가 이익(C)": "할인가일 때 백화점 몫", "M/G 차액(D)": "줄어든 몫",
                       "분담 의무(A)": "할인액 중 부담할 몫", "추가 분담(A−D)": "추가로 내는 돈", "적용 M/G": "할인 후 마진율"}
                ma = ev["margin_adjust"][["할인율", "할인가", *ren]].rename(columns=ren)
                st.dataframe(ma.style.format({"할인율": "{:.0%}", "할인 후 마진율": "{:.1%}", **{c_: "{:,.0f}" for c_ in ["할인가", *list(ren.values())[:-1]]}}),
                             hide_index=True, use_container_width=True)

    # 직접 계산해 보기 (에이전트 실행 없이도 사용 가능)
    with st.expander("직접 계산해 보기 — 조건을 바꿔 남는 돈 계산"):
        c1, c2, c3 = st.columns(3)
        cat = c1.selectbox("상품군", [c for c in CATEGORIES if c != "식품"], index=5)
        bt = c1.selectbox("혜택 유형", list(BENEFITS), format_func=lambda k: f"{k} — {BENEFITS[k]['설명']}")
        d = c2.slider("할인율·혜택 비율(%)", 1.0, 30.0, 10.0, 0.5) / 100
        g = c2.slider("기대 판매 증가(%)", 0.0, 100.0, 15.0, 0.5) / 100
        cost = c3.number_input("행사 광고비(억원)", 0.0, 50.0, FIN["marketing_cost"], 0.5, help="기준값보다 적으면 기준값 적용")
        vol = float(diag.table.set_index("상품군").loc[cat, "상대변동성"])
        ci = CampaignInput("시뮬레이션", cat, bt, 0.0 if bt == "체험행사" else d, g, cost)
        sev = evaluate(ci, A, vol)
        sv = sev["summary"]
        st.markdown(f'<div class="lead">{badge(sev["verdict"])}&nbsp; 이익 날 확률 {sv["흑자확률"]:.0%}</div>', unsafe_allow_html=True)
        k = st.columns(3)
        kpi(k[0], won(sv["증분영업이익_2개월"]), "2개월 이익 변화", f"평소 판매액 {sv['기준매출']:,.0f}억")
        kpi(k[1], pct(sv["손익분기증가율"]), "본전에 필요한 판매 증가")
        kpi(k[2], pct(sv["증가율상한"]), "기대 판매 증가 한도", "셋 중 가장 낮은 값")
        st.caption(" · ".join(f"{plain(a_)} {b_:.1%}" for a_, b_ in sv["상한내역"].items()))
        if sev["fixes"]:
            st.warning("재무 AI 권장안 — " + " / ".join(
                f"{plain(f['칸'])}: {f['현재값'] if isinstance(f['현재값'], str) else pct(f['현재값'])} → "
                f"{f['권장값'] if isinstance(f['권장값'], str) else pct(f['권장값'])}" for f in sev["fixes"]))
        a_, b_ = st.columns(2)
        a_.plotly_chart(charts.tornado(tornado(ci, A)), use_container_width=True, key="sim_tornado")
        b_.plotly_chart(charts.sim_hist(sev["sim"]), use_container_width=True, key="sim_hist")
        pnl_view(sev, "simpnl")

# 결과보고
with tabs[3]:
    if not out:
        st.info("에이전트를 실행하면 결과보고서가 만들어짐")
    else:
        data_run = st.session_state.get("data", data)
        html_doc = plain(build_html(diag_run, out, team, data_run, A_run))
        lead("결과보고서가 준비됐습니다.", "HTML · 엑셀 · JSON으로 내려받을 수 있습니다.")
        d1, d2, d3 = st.columns(3)
        d1.download_button("결과보고서 HTML", html_doc, f"{out['company']}_캠페인_결과보고.html", "text/html", use_container_width=True)
        d2.download_button("검증 결과 엑셀", to_excel_bytes(diag_run, out, A_run, data_run), f"{out['company']}_캠페인_검증결과.xlsx",
                           "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", use_container_width=True)
        d3.download_button("원자료 JSON", json.dumps(
            [{"상품군": r["target"]["대상상품군"], "결론": r["conclusion"],
              "이력": [x["campaign"].model_dump() | {"판정": x["eval"]["verdict"]} for x in r["rounds"]]}
             for r in out["results"]], ensure_ascii=False, indent=2), "결과.json", "application/json", use_container_width=True)
        with st.expander("보고서 미리 보기", expanded=True):
            components.html(html_doc, height=1500, scrolling=True)

# ── 사이드바 아래: 실행 모드 · 데이터·가정 ─────────────────────
with st.sidebar:
    st.markdown("### 상태")
    st.caption(f"모드: {'Claude ' + MODEL if (has_key and use_llm) else '오프라인 규칙 기반 (API 키 없음)' if not has_key else '오프라인 규칙 기반'}")
    with st.expander("데이터·가정", expanded=False):
        tc = trend_change(data)
        if tc is not None:
            st.markdown("##### 지난달 대비 진단 변화", help="새 달 보도자료를 넣으면 무엇이 바뀌었나")
            st.dataframe(plain_df(tc).rename(columns={"부진 z 변화": "뒤처짐 배수 변화"}).style.format(precision=2).map(
                lambda t: f"{RED_TXT};font-weight:700" if t == "신규 부진" else (f"{GREEN_TXT};font-weight:700" if t == "부진 해소" else "")),
                hide_index=True, use_container_width=True)
        if data.actuals is not None:
            st.markdown("##### 지난 행사 예측 vs 실제 결과" + (" (가상 예시)" if "가상" in str(data.meta.get("실적입력 시트", "")) else ""))
            cmp = plain_df(calibration.compare(data.actuals))
            st.dataframe(cmp.style.format({**{c_: "{:.1f}" for c_ in cmp.select_dtypes("number").columns},
                                           plain("예측 반응계수"): "{:.2f}", plain("실제 반응계수"): "{:.2f}", "오차(%p)": "{:+.1f}"}, na_rep=""),
                         hide_index=True, use_container_width=True)
            if calib_table is not None:
                st.markdown("##### 실제 결과로 고친 가정값", help="보정값 = (기본값 × 2 + 실제값 합) ÷ (2 + 건수) — 쓸수록 정확해짐")
                st.dataframe(plain_df(calib_table).style.format({"기본값": "{:.3f}", "실적 평균": "{:.3f}", "보정값": "{:.3f}"}),
                             hide_index=True, use_container_width=True)
        if out and (out.get("llm_log") or out.get("fallbacks")):
            st.markdown("##### Claude 호출 기록")
            for f_ in out.get("fallbacks", []):
                st.warning(f_)
            st.dataframe(pd.DataFrame(out["llm_log"]), hide_index=True, use_container_width=True)
        st.markdown("##### 데이터 품질 점검")
        st.markdown("".join(f'<div class="card" style="padding:8px 12px">{badge(q["결과"])} <b>{E(q["점검 항목"])}</b>'
                            f'<div class="muted">{E(q["내용"])}</div></div>' for q in data.quality), unsafe_allow_html=True)
        st.markdown("##### 데이터 출처")
        if data.meta:
            st.dataframe(pd.DataFrame(list(data.meta.items()), columns=["항목", "내용"]), hide_index=True, use_container_width=True)
        st.markdown("##### 가정값 출처표")
        st.dataframe(plain_df(assumption_register(A)), hide_index=True, use_container_width=True)
        st.markdown("##### 원자료")
        st.dataframe(data.growth, use_container_width=True)
        st.dataframe(data.purchase, use_container_width=True)
        st.dataframe(data.share, use_container_width=True)
        if data.channel is not None:
            st.dataframe(data.channel, use_container_width=True)
