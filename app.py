"""Streamlit 화면: 엑셀 업로드 → ① 매출 진단 → ② 캠페인 제안 → ③ 손익 검증(반려 루프) → 최종 리포트.
실행:  streamlit run app.py
"""
from __future__ import annotations

import json
from dataclasses import asdict, replace
from html import escape as E
from pathlib import Path

import pandas as pd
import streamlit as st


def _reload_changed_modules():
    """배포 서버(Streamlit Cloud)는 GitHub 갱신 후 app.py만 다시 읽고, 이미 불러온 프로젝트 모듈은 옛 버전을 쓸 수 있음
    → 파일 수정 시각이 바뀐 모듈만 의존 순서대로 다시 불러와 '새 app + 옛 config' 같은 ImportError를 막음."""
    import importlib
    import os
    import sys
    seen = sys.modules.setdefault("_app_module_mtimes", type(sys)("_app_module_mtimes")).__dict__
    order = ["config", "wording", "brief", "data_loader", "release_parser", "diagnosis", "finance", "calibration",
             "agents", "charts", "report_charts", "promo_plan", "report"]
    changed = False
    for name in order:
        mod = sys.modules.get(name)
        path_ = getattr(mod, "__file__", None)
        if not path_ or not os.path.exists(path_):
            continue
        mt = os.path.getmtime(path_)
        if changed or seen.get(name, mt) != mt:     # 하나가 바뀌면 그 뒤(의존하는) 모듈도 함께
            importlib.reload(mod)
            changed = True
        seen[name] = mt


_reload_changed_modules()

import charts  # noqa: E402
from agents import _get_api_key, run_pipeline
from brief import MarketingBrief
from config import (BENEFITS, CATEGORIES, COMPANIES, DEFAULT_COMPANY, EXCLUDE_FROM_DIAGNOSIS, FIN, FOCUS_MAX, MARGIN, MKT_AGES,
                    MKT_CHANNELS, MKT_GENDERS, MKT_GOALS, MKT_GRADES, MKT_SEASONS, MKT_WEEKS, MODEL, MODELS)
from data_loader import load_excel
from diagnosis import fmt_growth, pc_status, purchase_status, run_diagnosis
from finance import (Assumptions, CampaignInput, assumption_register, evaluate, growth_caps, op_breakeven, op_delta2, period_label,
                     promo_spend, tipping_text, tornado, within_budget)
import calibration
import hashlib
from wording import benefit_label, glossary_df, term, term_df, eok
from config import STORE_COUNT, STORE_MONTHLY, STORE_MONTHLY_GROSS
from diagnosis import trend_change


@st.cache_data(show_spinner=False, max_entries=20)
def cached_pipeline(key, _diag, _A, use_llm, max_rej, company, _brief=None, focus=(), model=MODEL):
    """같은 입력(엑셀·가정·회사·모드·분석 대상·마케팅 설정 = key)이면 다시 계산·Claude 호출하지 않음.
    _diag·_A·_brief는 key에 이미 반영돼 해시에서 제외."""
    lines = []
    out = run_pipeline(_diag, _A, use_llm=use_llm, max_rejections=max_rej, log=lines.append, company=company,
                       brief=_brief, focus=list(focus) or None, model=model)
    out["log_lines"] = lines
    return out
from promo_plan import efficiency, plan_table
from report import build_html, pct, to_excel_bytes, won

SAMPLE = Path(__file__).parent / "data" / "백화점_매출동향_2026-09.xlsx"
st.set_page_config(page_title="캠페인 손익 사전검증 에이전트", layout="wide", initial_sidebar_state="expanded")

st.markdown("""<style>
@import url('https://cdn.jsdelivr.net/gh/orioncactus/pretendard@v1.3.9/dist/web/variable/pretendardvariable-dynamic-subset.min.css');
/* 절제된 흰 바탕 · 먹색 글씨 · 짙은 남색 하나만 강조 · 그림자 없음 */
:root{--bg:#ffffff;--side:#f7f7f8;--line:#e7e7ea;--line2:#f1f1f3;--ink:#18181b;--sub:#5c5c64;--dim:#9b9ba3;
  --acc:#23395d;--acc-soft:#eef1f6;--ok:#2f6b4f;--ok-soft:#edf5f0;--no:#a33a3a;--no-soft:#f8eeee;--warn:#8a6418;--warn-soft:#f7f1e4}
html, body, [class*="css"], .stMarkdown, .stDataFrame, button, input, label, textarea, select, p, li{
  font-family:'Pretendard Variable',Pretendard,'Malgun Gothic',sans-serif !important;letter-spacing:-0.01em}
html, body, .stMarkdown p{font-size:14.5px}
.stApp{background:var(--bg)}
[data-testid="stHeader"]{background:transparent}
.block-container{padding-top:2.8rem;padding-bottom:5rem;max-width:1120px}
#MainMenu, footer, [data-testid="stToolbar"], [data-testid="stDecoration"]{visibility:hidden}
[data-testid="stExpandSidebarButton"]{visibility:visible !important;color:var(--sub) !important;background:var(--bg);border:1px solid var(--line);border-radius:8px}
[data-testid="stExpandSidebarButton"]:hover{color:var(--ink) !important}
h1,h2,h3,h4,h5{color:var(--ink) !important;letter-spacing:-0.02em}
h5{font-size:15px !important;font-weight:600 !important;margin-top:8px}
:focus-visible{outline:2px solid var(--acc) !important;outline-offset:2px}
/* 사이드바 */
[data-testid="stSidebar"]{background:var(--side);border-right:1px solid var(--line)}
[data-testid="stSidebar"] h3{font-size:12.5px !important;font-weight:600;color:var(--dim) !important;margin:18px 0 6px}
[data-testid="stSidebar"] [data-testid="stExpander"] details{background:transparent;border:none !important;border-bottom:1px solid var(--line) !important;border-radius:0}
/* 상단 */
.hero{padding:0 0 4px}
.hero h1{font-size:30px;font-weight:600;margin:0 0 6px;padding:0;letter-spacing:-0.035em;line-height:1.3}
.hero p{margin:0;color:var(--sub);font-size:15px}
.cap{color:var(--dim);font-size:12.5px;margin:14px 0 4px;padding-bottom:18px;border-bottom:1px solid var(--line)}
/* 단계 탭: 진단 → 기획 → 검증 → 보고 순서라 번호를 붙임 */
[role="tablist"]{counter-reset:step;gap:30px !important;border-bottom:1px solid var(--line);box-shadow:none !important}
[data-testid="stTab"]{height:52px;padding:0 2px !important;color:var(--dim);background:transparent !important}
[data-testid="stTab"] p{font-size:15px !important;font-weight:500}
[data-testid="stTab"]::before{counter-increment:step;content:counter(step);display:inline-flex;align-items:center;justify-content:center;
  width:20px;height:20px;border-radius:50%;border:1px solid currentColor;font-size:11px;font-weight:600;margin-right:9px;flex-shrink:0}
[data-testid="stTab"]:hover{color:var(--ink)}
[data-testid="stTab"][aria-selected="true"]{color:var(--ink) !important}
[data-testid="stTab"][aria-selected="true"] p{font-weight:600}
[data-testid="stTab"][aria-selected="true"]::before{background:var(--acc);border-color:var(--acc);color:#fff}
.react-aria-SelectionIndicator{background:var(--ink) !important;height:2px !important}
[role="tabpanel"]{padding-top:28px !important}
/* 탭 안의 상품군 탭은 번호 없이 작게 */
[role="tabpanel"] [role="tablist"]{gap:22px !important}
[role="tabpanel"] [data-testid="stTab"]{height:40px}
[role="tabpanel"] [data-testid="stTab"] p{font-size:14px !important}
[role="tabpanel"] [data-testid="stTab"]::before{content:none}
[role="tabpanel"] [role="tabpanel"]{padding-top:20px !important}
/* 결론 한 줄 */
.lead{font-size:19px;font-weight:500;color:var(--ink);margin:0 0 22px;line-height:1.6;letter-spacing:-0.02em}
.lead .m{color:var(--sub);font-weight:400;font-size:16px}
/* 숫자: 상자 없이 위 선 하나 */
.kpi{padding:14px 2px 6px;height:100%;border-top:1px solid var(--ink)}
.kpi .l{font-size:13px;color:var(--sub);margin-bottom:10px}
.kpi .v{font-size:30px;font-weight:300;color:var(--ink);font-variant-numeric:tabular-nums;letter-spacing:-0.03em;line-height:1.2}
.kpi .s{font-size:12.5px;color:var(--dim);margin-top:8px}
.card,.verdict{background:var(--bg);border:1px solid var(--line);border-radius:10px}
.card{padding:20px 22px;margin-bottom:14px}
.card h4{margin:2px 0 8px;font-size:17px;font-weight:600;line-height:1.45}
.muted{color:var(--sub);font-size:13.5px;line-height:1.8}
.muted b{color:var(--ink);font-weight:600}
.copy{border-top:1px solid var(--line2);padding-top:12px;margin-top:12px;font-size:14px;color:var(--ink);line-height:1.75}
.verdict{padding:16px 20px;margin:6px 0 16px;font-size:14px;line-height:1.75;color:var(--sub);background:var(--side);border:none}
.verdict b{color:var(--ink)}
/* 상태 표시 */
.b{display:inline-block;font-size:12px;font-weight:600;white-space:nowrap;padding:2px 9px;border-radius:999px;line-height:1.6}
.b.ok{color:var(--ok);background:var(--ok-soft)}.b.no{color:var(--no);background:var(--no-soft)}
.b.cond{color:var(--warn);background:var(--warn-soft)}.b.acc{color:var(--acc);background:var(--acc-soft)}
.b.ref{color:var(--sub);background:var(--line2)}
.chips{display:flex;flex-wrap:wrap;gap:6px;margin:0 0 16px}
.chip{font-size:12.5px;color:var(--sub);background:var(--side);border-radius:999px;padding:4px 12px}
.bar{position:relative;height:6px;background:var(--line2);border-radius:999px;margin:12px 0 8px}
.bar span{position:absolute;top:-5px;width:2px;height:16px}
/* 버튼·입력·표·expander */
.stButton>button,.stDownloadButton>button{border-radius:8px;height:42px;font-weight:500;border:1px solid var(--line);background:var(--bg);color:var(--ink)}
.stButton>button:hover,.stDownloadButton>button:hover{border-color:var(--ink);color:var(--ink)}
.stButton>button[kind="primary"]{background:var(--ink);border:1px solid var(--ink);color:#fff}
.stButton>button[kind="primary"]:hover{background:var(--acc);border-color:var(--acc);color:#fff}
[data-testid="stFileUploaderDropzone"]{background:var(--bg);border:1px dashed var(--line);border-radius:8px;padding:6px 14px}
[data-testid="stDataFrame"]{border:1px solid var(--line);border-radius:8px;overflow:hidden}
[data-testid="stMain"] [data-testid="stExpander"] details{background:var(--bg);border:1px solid var(--line) !important;border-radius:10px}
[data-testid="stExpander"] summary{color:var(--sub);font-size:14px}
[data-testid="stExpander"] summary:hover{color:var(--ink)}
[data-testid="stStatus"] details, [data-testid="stStatusWidget"]{background:var(--bg);border:1px solid var(--line) !important;border-radius:10px}
[data-testid="stAlert"]{border-radius:8px}
hr{border-color:var(--line) !important}
iframe{border-radius:8px}
@media (max-width:760px){.hero h1{font-size:24px}[role="tablist"]{gap:14px !important}.kpi .v{font-size:24px}}
@media (prefers-reduced-motion:reduce){*{transition:none !important;animation:none !important}}
</style>""", unsafe_allow_html=True)

BADGE = {"위험 주의": "cond", "통과": "ok", "반려": "no", "정상": "ok", "확인 필요": "no", "조건부": "cond", "예산 내 최선": "cond", "조건 내 최선": "cond", "보류": "cond"}


def mode_badge(t):
    m = t.get("선정방식", "자동(부진)")
    return f'<span class="b {"acc" if m == "담당자 지정" else "ref"}">{E(m)}</span>'


def final_verdict(res):
    """허용 범위 밖 대안만 있는 경우는 '조건부'(담당자 확인 필요), 예산 안 최선안(손실)은 '예산 내 최선'."""
    if res.get("needs_review"):
        return "조건부"
    if res.get("budget_best"):
        return "예산 내 최선" if res.get("배정예산") is not None else "조건 내 최선"
    if res.get("budget_hold"):
        return "보류"
    return res["rounds"][-1]["eval"]["verdict"]


def badge(t):
    return f'<span class="b {BADGE.get(t, "ref")}">{E(term(t))}</span>'


def risk_badge(ev):
    """승인이지만 흑자 확률이 낮은 안 — 판정은 그대로 두고 주의 배지만 덧붙임."""
    return f" {badge('위험 주의')}" if ev["eval"]["summary"].get("위험주의") and ev["eval"]["verdict"] == "통과" else ""


def kpi(col, value, label, sub=""):
    col.markdown(f'<div class="kpi"><div class="l">{E(label)}</div><div class="v">{E(value)}</div>'
                 f'<div class="s">{E(sub)}</div></div>', unsafe_allow_html=True)


def lead(text, more=""):
    st.markdown(f'<div class="lead">{text}{f" <span class=m>{more}</span>" if more else ""}</div>', unsafe_allow_html=True)


RED_TXT, GREEN_TXT, ROW_BG = "color:#a33a3a", "color:#2f6b4f", "background-color:#f4f4f6"

# ── 사이드바 (분석 설정 · 마케팅 설정 · 손익 가정 · 실행 옵션 · 데이터) ─────────────
with st.sidebar:
    st.markdown("### 분석 설정")
    company = st.selectbox("대상 백화점", list(COMPANIES), index=list(COMPANIES).index(DEFAULT_COMPANY),
                           help="진단 데이터는 3사 합계로 동일. 멤버십 포인트 등 회사별 설정과 캠페인 문구·보고서가 선택한 백화점 기준으로 작성됨")
    pick_mode = st.radio("분석 대상", ["AI 자동 선정(부진 상품군)", "담당 상품군 지정"],
                         help="지정하면 상태(부진·주의·관찰·양호)와 상관없이 그 상품군을 기준으로 진단·제안·검증·보고")
    focus = []
    if pick_mode == "담당 상품군 지정":
        focus = st.multiselect(f"담당 상품군 (최대 {FOCUS_MAX}개)", CATEGORIES, max_selections=FOCUS_MAX,
                               placeholder="상품군 선택", label_visibility="collapsed")
        if any(c in EXCLUDE_FROM_DIAGNOSIS for c in focus):
            st.caption("⚠ 식품은 명절 시기 차이로 증감률 변동이 커서 진단 신뢰도가 낮음")
    st.markdown("### 세부 설정")
    mkt_box = st.container()        # 마케팅 설정 — 데이터 기간(시작 월 선택지)을 알아야 해서 데이터를 읽은 뒤 채움
    with st.expander("손익 가정", expanded=False):
        st.caption("매출 · M/G · 분담률 · 판관비")
        store = st.number_input("분석 점포 월 총매출 (억원)", 10.0, 5000.0, float(STORE_MONTHLY), 10.0,
                                help="분석 단위 = 1개 점포. 상품군 기준 월 총매출 = 점포 월 총매출 × 상품군 매출 비중. "
                                     "기본값은 3사 평균 점포: 2025 상반기 17조 6,215억(언론 집계) ÷ 6개월 ÷ 57개 점포 ≈ 515억. 실제 점포 매출을 넣으면 그 점포 기준")
        s = st.slider("공동판촉 백화점 분담률(s)", 0.0, 1.0, FIN["dept_share"], 0.05,
                      help="할인 차액 중 백화점이 부담하는 비율. 대규모유통업법상 납품업체 부담은 50% 이하")
        adv = st.slider("광고판촉비율 (순매출 대비)", 0.0, 0.08, FIN["adv_rate"], 0.001, format="%.3f",
                        help="광고판촉비 = 순매출 × 비율 + 캠페인 광고비(제작비 150만 원 + 상품군 월 총매출 × 0.07% × 기간 비율, 마케팅팀 에이전트 변경 불가)")
        cfee = st.slider("카드수수료율 (카드결제 비중 80%)", 0.0, 0.04, FIN["card_fee"], 0.001, format="%.3f",
                         help="지급수수료 = 순매출 × 카드결제 비중 80% × 카드수수료율")
        inv_ = st.number_input("캠페인 시설 투자비 (억원, 5년 정액상각)", 0.0, 5.0, FIN["invest"], 0.05, help="감가상각비 = 투자비 ÷ 5년 ÷ 12 (월)")
        margins = {c: st.slider(f"M/G — {c}", 0.05, 0.40, MARGIN[c], 0.01, help="거래조건 M/G(상품이익률). 상품이익 = 순매출 × M/G") for c in CATEGORIES}
        st.caption("승인 기준")
        max_g = st.slider("일괄 상한", 0.05, 0.50, FIN["max_growth"], 0.01,
                          help="승인 = 2개월 증분 영업이익 ≥ 0, 그리고 예상 매출증가율 ≤ 증가율 상한(일괄 상한 · 상대변동성 × k · 반응계수 × 혜택률 중 최솟값)")
        z_k = st.slider("변동성 상한 배수(k)", 0.5, 4.0, FIN["z_k"], 0.5, help="상대변동성(σ) × k를 예상 매출증가율 상한으로 사용")
        st.caption("2개월 보정 · 실적 보정")
        pf = st.slider("수요 선점률", 0.0, 0.5, FIN["pull_forward"], 0.05, help="캠페인 증분 순매출 중 다음 달 수요를 앞당긴 비중. 2개월 손익에서 차감")
        can = st.slider("타 상품군 잠식률", 0.0, 0.5, FIN["cannibalization"], 0.05, help="캠페인 증분 순매출 중 다른 상품군에서 이동한 비중. 2개월 손익에서 차감")
        use_calib = st.toggle("과거 캠페인 실적으로 계수 보정", value=True, help="보정값 = (기본값 × 2 + 실적 합) ÷ (2 + 건수). 반응계수·사용률에 적용")
    with st.expander("실행 옵션", expanded=False):
        has_key = bool(_get_api_key())
        use_llm = st.toggle("LLM 에이전트 사용 (Claude)", value=has_key, disabled=not has_key,
                            help="API 키는 .streamlit/secrets.toml 또는 환경변수 ANTHROPIC_API_KEY")
        model_name = st.radio("Claude 모델", list(MODELS), index=list(MODELS.values()).index(MODEL), disabled=not (has_key and use_llm),
                              help="세 에이전트가 같은 모델을 씀. Sonnet은 Opus보다 빠르고 토큰 단가가 절반")
        model = MODELS[model_name]
        max_rej = st.slider("최대 재제안 횟수", 1, 3, FIN["max_rejections"], help="재무팀 에이전트 반려 후 마케팅팀 에이전트가 다시 제안하는 최대 횟수")
        st.caption(f"모드: {'Claude ' + model if (has_key and use_llm) else '오프라인 규칙 기반 (API 키 없음)' if not has_key else '오프라인 규칙 기반'}")
    data_box = st.expander("데이터 · 가정값 관리", expanded=False)
    with data_box:
        up = st.file_uploader("매출동향 엑셀 업로드", type=["xlsx"],
                              help="산업부 「주요 유통업체 매출동향」 엑셀. 비우면 2026년 9월호 기본 데이터")
    with st.expander("용어 정의", expanded=False):
        st.dataframe(glossary_df(), hide_index=True, width="stretch")
    A_base = dict(store_monthly=store, dept_share=s, margins=margins, max_growth=max_g, z_k=z_k, adv_rate=adv, card_fee=cfee,
                  invest=inv_, pull_forward=pf, cannibalization=can)

# ── 상단 · 데이터 ─────────────────────────────────────────
c_up, c_run = st.columns([5, 1], vertical_alignment="bottom")
hero_box = c_up.empty()
try:
    data = load_excel(up if up else SAMPLE)
except Exception as ex:  # noqa: BLE001
    st.error(f"엑셀을 읽지 못함: {ex}")
    st.stop()
last = pd.Period(str(data.growth.index[-1]), freq="M")
months_opt = [str(last + i) for i in range(1, 13)]
with mkt_box:
    with st.expander("마케팅 설정", expanded=False):
        st.caption("목표 · 타깃 — 비우면 AI 판단")
        goal = st.selectbox("캠페인 목표", MKT_GOALS, help="설정 시 마케팅팀 에이전트가 이 목표 안에서 제안. 진단 원인과 다르면 '진단과의 차이'에 기록")
        tgrow = st.number_input("목표 매출 신장률(%)", 0.0, 30.0, 0.0, 0.5, help="0이면 미설정. 입력 시 증가율 상한·손익분기 매출증가율과 비교 표시")
        ages = st.multiselect("타깃 연령대", MKT_AGES, placeholder="비우면 AI 판단")
        grades = st.multiselect("타깃 고객 등급", MKT_GRADES, placeholder="비우면 AI 판단")
        gender = st.radio("성별", MKT_GENDERS, horizontal=True)
        st.caption("시기 · 채널 · 혜택 · 필수 사항")
        start = st.selectbox("캠페인 시작 월", months_opt, help="기본은 데이터 마지막 달 다음 달")
        season = st.selectbox("연계 시즌·이슈", MKT_SEASONS)
        if season == "직접 입력":
            season = st.text_input("시즌·이슈 직접 입력", "") or "직접 입력"
        weeks = st.select_slider("캠페인 기간", MKT_WEEKS, value=4, format_func=lambda w: f"{w}주",
                                 help="손익은 월 단위로 계산. 4주 미만이면 예상 매출증가율을 월 기준으로 환산(× 주수/4)")
        channels = st.multiselect("사용할 수 있는 채널", MKT_CHANNELS, default=["알림톡", "앱 푸시"])
        benefits = st.multiselect("쓸 수 있는 혜택 유형", list(BENEFITS), default=list(BENEFITS),
                                  help="마케팅팀 에이전트 제안과 재무팀 에이전트 대안 탐색 모두 이 범위 안에서만")
        has_share = st.toggle("협력사 협의 분담률 적용", value=False)
        pshare = st.slider("협의 분담률(s)", 0.0, 0.5, 0.3, 0.05, help="이 캠페인에만 공동판촉 백화점 분담률 대신 사용") if has_share else None
        brands = st.text_input("참여 브랜드·연계 MD", "", placeholder="예: 신규 입점 브랜드, 팝업")
        must = st.text_input("꼭 넣을 말", "", placeholder="쉼표로 구분")
        banned = st.text_input("쓰지 말 말", "", placeholder="쉼표로 구분 — 문구에서 자동 삭제", help="고객용 알림 문구에서 자동 삭제")
        ad_man = st.number_input("확정 광고비(만 원)", 0, 50000, None, 50, placeholder="비우면 자동 계산",
                                 help="비워 두면 상품군·기간마다 자동 계산: 제작비 150만 원 + 상품군 월 총매출 × 0.07% × 기간 비율"
                                      "(예: 잡화 4주 500만 원, 1일 한정 163만 원). 값을 넣으면 모든 상품군에 그 금액을 그대로 적용. 에이전트는 변경 불가")
        has_prev = st.toggle("전년 동월 사은·에누리 실적 입력", value=False,
                             help="입력하면 이번 승인안의 사은·에누리 비용(당사 부담 기준)을 전년 대비로 표시")
        prev_promo = (st.number_input("전년 동월 사은·에누리 실적(억원)", 0.0, 50.0, 0.4, 0.05,
                                      help="분석 대상 상품군의 전년 같은 달 사은·에누리 비용 합계(당사 부담 기준). 광고비·시설 투자비 제외")
                      if has_prev else None)
        has_budget = st.toggle("판촉 예산 한도 적용", value=False,
                               help="사은·쿠폰 등 판촉 예산은 무한하지 않음. 켜면 판촉비가 한도 안인 안만 승인")
        pbudget = (st.number_input("판촉 예산 · 전체 합계(억원)", 0.01, 50.0, 0.5, 0.05,
                                   help="분석하는 상품군 전체의 판촉비 합계 한도. 2개월 이익 합계가 최대가 되도록 상품군별로 자동 배분. "
                                        "판촉비 = 매출차감액 + 공동판촉 분담액 + 캠페인 광고비")
                   if has_budget else None)
brief = MarketingBrief(goal=goal, target_growth=tgrow, ages=ages, grades=grades, gender=gender,
                       start_month="" if start == months_opt[0] else start, season=season, weeks=weeks,
                       channels=channels or ["알림톡", "앱 푸시"], allowed_benefits=benefits or list(BENEFITS),
                       partner_share=pshare, brands=brands, must_words=must, banned_words=banned, ad_budget=(ad_man / 1e4 if ad_man is not None else None),
                       promo_budget=pbudget, prev_promo=prev_promo)
need_focus = pick_mode == "담당 상품군 지정" and not focus
diag = run_diagnosis(data, focus=focus or None)
A = Assumptions(**A_base, shares=dict(zip(diag.table["상품군"], diag.table["최근월비중"])))
calib_table = None
if use_calib and data.actuals is not None:
    A, calib_table = calibration.apply(data.actuals, A)
run = c_run.button("분석 실행", type="primary", width="stretch", disabled=need_focus)
if need_focus:
    c_run.caption("담당 상품군 1개 이상 선택 필요")
q_bad = [q["점검 항목"] for q in data.quality if q["결과"] != "정상"]
st.markdown(f'<div class="cap">{"업로드 데이터" if up else "산업통상부 2026.9"} · {E(data.period)} · '
            f'{E("담당 상품군 " + ", ".join(focus)) if focus else "AI 자동 선정"}'
            f' · 금액은 점포 1개 기준(월 총매출 {eok(store, 0)})'
            f'{" · 마케팅 설정 " + str(len(brief.changed())) + "개" if not brief.is_default() else ""}</div>', unsafe_allow_html=True)
if q_bad:
    st.warning(f"데이터 점검 {len(q_bad)}개 항목 확인 필요: {', '.join(q_bad)} — 사이드바 「데이터 · 가정값 관리 → 데이터 품질 점검」에서 확인")
for w in data.warnings:
    st.warning(w)

# 아래 두 자리는 실행 여부와 상관없이 항상 만들어 둠 — 화면 구성이 바뀌면 탭 선택이 첫 탭으로 초기화되기 때문
run_box, info_box = st.container(), st.container()
if run:
    with run_box, st.spinner("분석 실행 중 — 진단 → 캠페인 기획 → 손익 검증"):
        try:
            key = (hashlib.md5(up.getvalue() if up else SAMPLE.read_bytes()).hexdigest(),
                   json.dumps(A_base, sort_keys=True, default=str), use_calib, company, use_llm, model, max_rej,
                   tuple(focus), json.dumps(asdict(brief), sort_keys=True, default=str))
            out = cached_pipeline(key, diag, A, use_llm, max_rej, company, brief, tuple(focus), model)
            st.session_state.update(out=out, diag=diag, data=data, A=A, brief=brief)
            st.toast("분석 완료", icon="✅")
        except Exception as ex:  # noqa: BLE001
            run_box.error(f"실행 오류: {ex}")

out = st.session_state.get("out")
if out and out.get("company") != company:
    info_box.info("대상 백화점 변경됨 — ‘분석 실행’ 시 문구·보고서가 새 회사 기준으로 갱신")
diag_run = st.session_state.get("diag", diag)
A_run = st.session_state.get("A", A)
brief_run = st.session_state.get("brief", brief)

hero_box.markdown(f"""<div class="hero"><h1>상품군 캠페인 손익 사전검증</h1>
<p>매출 진단부터 캠페인 기획, 2개월 증분 영업이익 검증까지 세 부서의 검토를 한 화면에서</p></div>""", unsafe_allow_html=True)

tabs = st.tabs(["매출 진단", "캠페인 기획", "손익 검증", "결과 보고"])

# ① 진단 — 결론 1줄 + KPI 3개 + 차트 1개
def benefit_preview(cat: str, vol: float, A_: Assumptions, br: MarketingBrief) -> pd.DataFrame:
    """허용 혜택 × 혜택률 3·5·7·10%: 증가율 상한에서의 2개월 증분 영업이익과 승인 여부 (분석 실행 전에도 계산)."""
    A2 = replace(A_, marketing_cost=br.ad_budget, promo_budget=br.promo_budget,
                 **({"dept_share": br.partner_share} if br.partner_share is not None else {}))
    B, m, om = A2.base_for(cat), A2.margins.get(cat, 0.2), A2.other_margin(cat)
    rows = []
    for bt in br.allowed_benefits:
        row = {"혜택 유형": bt}
        for d0 in (0.03, 0.05, 0.07, 0.10):
            dd = d0
            g = min(growth_caps(bt, dd, vol, A2, B).values())       # 캠페인 기간 증가율 상한
            fr = br.weeks / 4                                         # 마케팅 설정의 캠페인 기간 반영
            net2 = float(op_delta2(B, g * fr, m, dd, A2.marketing_cost, A2, bt, om, f=fr))
            spend = promo_spend(B, g * fr, m, dd, A2.marketing_cost, A2, bt, fr)["합계"]
            ok_ = net2 >= 0 and within_budget(spend, A2)
            row[f"{d0:.0%}" if dd else "3%"] = (f"{'● ' if ok_ else '○ '}{eok(net2, 1, True)} (상한 {g:.1%}"
                                              + (f" · 판촉비 {eok(spend, 1)}{' 초과' if not within_budget(spend, A2) else ''}" if A2.promo_budget is not None else "") + ")")
        rows.append(row)
    return pd.DataFrame(rows)


def my_category(cat: str):
    t = next(x for x in diag.targets if x["대상상품군"] == cat)
    row = diag.table.set_index("상품군").loc[cat]
    gap = t["최근3개월증감률_상품군"] - t["최근3개월증감률_전체"]
    lead(f"{E(cat)} 최근 3개월 평균 {t['최근3개월증감률_상품군']:+.1f}% · 전체({t['최근3개월증감률_전체']:+.1f}%) 대비 {gap:+.1f}%p",
         f"· 상태 {E(t['상태'])} · 과제 {E(t['캠페인과제'])}")
    sh = data.share[cat]
    k = st.columns(3)
    kpi(k[0], f"{t['최근3개월증감률_상품군']:+.1f}%", "최근 3개월 평균 증감률", f"전체 대비 {gap:+.1f}%p")
    kpi(k[1], f"{sh.iloc[-1]:.1f}%", "매출 비중", f"전월 대비 {sh.iloc[-1] - sh.iloc[-2]:+.1f}%p" if len(sh) > 1 else "")
    z = float(t["부진z"])
    kpi(k[2], f"{z:.2f}", "부진 지수(z)", f"z ≥ 1이면 부진 · σ {t['상대변동성']:.1f}%p")
    st.plotly_chart(charts.focus_lines(data, cat), width="stretch", key=f"fl{cat}")
    with st.expander("상세 — 원인 · 매입PC 분해 · 비중 추이 · 지난 캠페인"):
        st.markdown(f'<div class="card muted"><b>{"성장 여지" if t["캠페인과제"] == "추가 신장" else "부진 원인"}</b> '
                    f'{E(t["원인설명"])} — {E(t["원인근거"])}</div>', unsafe_allow_html=True)
        if data.pc is not None and "상품군" in data.pc.columns and (data.pc["상품군"] == cat).any():
            pcd, _ = pc_status(data.pc)
            p = pcd[pcd["상품군"] == cat].sort_values("구매금액 신장률")
            worst = p.head(2)
            st.markdown("##### 원인 분해 — 매입PC별 구매고객수·객단가",
                        help="구매현황 시트(가상 예시) 기준. 금년 대 전년")
            st.caption(("가장 많이 빠진 PC: " if worst["구매금액 신장률"].min() < 0 else "가장 덜 늘어난 PC: ") + " · ".join(
                f"{r['매입PC']} 구매금액 {fmt_growth(r['구매금액 신장률'])}(구매고객수 {fmt_growth(r['구매고객수 신장률'])}, "
                f"객단가 {fmt_growth(r['객단가 신장률'])})" for _, r in worst.iterrows()))
            st.dataframe(pd.DataFrame({"매입PC": p["매입PC"], "구매고객수(금년)": p["구매고객수(금년)"].map("{:,.0f}".format),
                                       "구매고객수 신장률": p["구매고객수 신장률"].map(fmt_growth),
                                       "객단가(금년)": p["객단가(금년)"].map("{:,.0f}".format),
                                       "객단가 신장률": p["객단가 신장률"].map(fmt_growth),
                                       "구매금액 신장률": p["구매금액 신장률"].map(fmt_growth)})
                         .style.map(lambda v: RED_TXT if isinstance(v, str) and v.startswith("-") else ""),
                         hide_index=True, width="stretch")
        st.plotly_chart(charts.share_bars(data, cat), width="stretch", key=f"sb{cat}")
        st.plotly_chart(charts.growth_heatmap(data, highlight=cat), width="stretch", key=f"hm{cat}")
        st.markdown("##### 지난 캠페인 실적")
        if data.actuals is not None and (data.actuals["상품군"] == cat).any():
            cmp = calibration.compare(data.actuals)
            cmp = term_df(cmp[cmp["상품군"] == cat])
            st.dataframe(cmp.style.format({c_: "{:.1f}" for c_ in cmp.select_dtypes("number").columns}, na_rep=""),
                         hide_index=True, width="stretch")
        else:
            st.caption("기록 없음")
        st.markdown("##### 혜택 유형별 손익 미리보기",
                    help="각 칸 = 해당 혜택률에서 예상 매출증가율을 증가율 상한으로 둘 때의 2개월 증분 영업이익. ● 흑자 / ○ 적자. 분석 실행 전에도 계산")
        prev_df = benefit_preview(cat, float(t["상대변동성"]), A, brief)
        st.dataframe(prev_df.style.map(lambda v: GREEN_TXT if isinstance(v, str) and v.startswith("●") else
                                       (RED_TXT if isinstance(v, str) and v.startswith("○") else "")),
                     hide_index=True, width="stretch")
        if brief.target_growth:
            A2 = replace(A, marketing_cost=brief.ad_budget)
            vol = float(t["상대변동성"])
            caps = [min(growth_caps(bt, d, vol, A2, A2.base_for(cat)).values()) for bt in brief.allowed_benefits
                    for d in (0.03, 0.05, 0.07, 0.10)]
            bes = [op_breakeven(A2.base_for(cat), A2.margins.get(cat, .2), d,
                                A2.marketing_cost, A2, bt, A2.other_margin(cat)) for bt in brief.allowed_benefits
                   for d in (0.03, 0.05, 0.07, 0.10)]
            cap, be = max(caps) * 100, min(bes) * 100
            tg_, top = brief.target_growth, max(brief.target_growth, cap, be if be < 1e6 else 0, 1) * 1.15
            st.markdown("##### 목표 신장률 대비")
            st.markdown(f"""<div class="muted">목표 <b>{tg_:g}%</b> / 증가율 상한 <b>{cap:.1f}%</b> / 손익분기 매출증가율 <b>{be:.1f}%</b>"""
                        f"""<div class="bar"><span style="left:{min(be, top) / top * 100:.1f}%;background:#a33a3a"></span>"""
                        f"""<span style="left:{cap / top * 100:.1f}%;background:#9b9ba3"></span>"""
                        f"""<span style="left:{tg_ / top * 100:.1f}%;background:#23395d"></span></div>
<span style="color:#a33a3a">| 손익분기</span> &nbsp; <span style="color:#9b9ba3">| 상한</span> &nbsp; <span style="color:#23395d">| 목표</span></div>""",
                        unsafe_allow_html=True)
            if tg_ > cap + 1e-9:
                st.warning("목표가 증가율 상한 초과 → 승인 불가. 목표 하향 또는 기간·채널 보완 필요")
        if out:
            ct = next((r_["target"] for r_ in out["results"] if r_["target"]["대상상품군"] == cat), None)
            if ct and ct.get("진단코멘트"):
                st.markdown(f'<div class="card"><h4>영업전략팀 에이전트 코멘트</h4><div class="muted">{E(term(ct["진단코멘트"]))}</div></div>',
                            unsafe_allow_html=True)


with tabs[0]:
  if focus:
    if len(focus) == 1:
        my_category(focus[0])
    else:
        for sub, cat in zip(st.tabs(focus), focus):
            with sub:
                my_category(cat)
  else:
      tg = diag.targets
      pc_based = bool(tg) and str(tg[0].get("원인근거", "")).startswith("매입PC")
      causes = sorted({"객단가 ↓" if "단가" in t["원인가설"] or "객단가" in t["원인가설"] else "구매고객수 ↓" for t in tg}) if tg else []
      names_ = " · ".join(t["대상상품군"] for t in tg) if tg else "없음"
      n_weak = int((diag.table["상태"] == "부진").sum())
      lead((f"부진 상품군 {n_weak}개 중 우선 검토 {len(tg)}개: {E(names_)}" if n_weak > len(tg) else f"부진 상품군: {E(names_)}")
           + " — 전체 대비 부진 지수 z ≥ 1",
           f"주요 원인: {E(' · '.join(c.replace(' ↓', ' 감소') for c in causes))}" if causes else "")
      k = st.columns(3)
      kpi(k[0], f"{diag.total_avg:+.1f}%", "백화점 전체 · 최근 3개월", f"{diag.window_months[0]} ~ {diag.window_months[-1]}")
      if tg:
          top = max(tg, key=lambda t: t["최근3개월증감률_전체"] - t["최근3개월증감률_상품군"])
          kpi(k[1], f"{top['최근3개월증감률_상품군'] - top['최근3개월증감률_전체']:+.1f}%p", "최대 부진폭",
              f"{top['대상상품군']} · z {top['부진z']:.2f}")
      else:
          kpi(k[1], "없음", "부진 상품군", "z ≥ 1 해당 없음")
      kpi(k[2], f"{diag.count_avg:+.1f}% / {diag.price_avg:+.1f}%", "구매건수 / 구매단가", "백화점 전체 · 최근 3개월")
      st.plotly_chart(charts.gap_bar(diag), width="stretch")

      with st.expander("상세 — 에이전트 코멘트 · 업태 추이 · 매입부문·매입PC 표"):
          if out:
              st.markdown(f'<div class="card"><h4>영업전략팀 에이전트 코멘트</h4><div class="muted">{E(term(out["diag_summary"]))}'
                          + "".join(f'<br><br><b>{E(t["대상상품군"])}</b> · 우선순위 점수 {t["우선순위점수"]:.1f} — {E(term(t["진단코멘트"]))}'
                                    for t in (r_["target"] for r_ in out["results"])) + "</div></div>", unsafe_allow_html=True)
          k2 = st.columns(3)
          if diag.context:
              kpi(k2[0], f"{diag.context['온라인']:+.1f}%", "온라인 · 같은 기간", f"전체 유통 {diag.context['전체유통']:+.1f}%")
          kpi(k2[1], f"{diag.count_avg:+.1f}% / {diag.price_avg:+.1f}%", "구매건수 / 구매단가",
              f"기여 {diag.decomposition['구매건수_기여%']}% / {diag.decomposition['구매단가_기여%']}%")
          st.plotly_chart(charts.channel_lines(data) if data.channel is not None else charts.purchase_lines(data), width="stretch")
          st.markdown("##### 매입부문별 매출 현황 (단위: %, 차이 %p)",
                      help="공개 자료(3사 합계)는 상품군별 구매고객수·금액이 없어 신장률로 표시")
          ps = purchase_status(diag, data)
          num_cols = [c for c in ps.columns if c.startswith("매출 신장률") or c == "최근 3개월"]
          view = ps.copy()
          for col in num_cols:
              view[col] = ps[col].map(fmt_growth)
          view["전체 대비(%p)"] = ps["전체 대비(%p)"].map(lambda v: "" if v == 0 else ("0.0" if abs(v) < 0.05 else (f"{v:.1f}" if v < 0 else f"+{v:.1f}")))
          view["매출 비중"] = ps["매출 비중"].map(lambda v: f"{v:.1f}%")
          view["매입부문"] = view["매입부문"].where(view["매입부문"] != view["매입부문"].shift(), "")
          st.dataframe(view.style.map(lambda v: RED_TXT if isinstance(v, str) and v.startswith("-") else "")
                       .apply(lambda r: [f"font-weight:700; {ROW_BG}" if r["매입부문"] == "백화점 전체" else "" for _ in r], axis=1),
                       hide_index=True, width="stretch", height=36 * (len(view) + 1) + 4)
          st.markdown("##### 상품군 진단 상세",
                      help="부진 지수(z) = 부진폭 ÷ 상대변동성(σ). 1 이상이면 부진. 우선순위 점수 = 부진폭 × 매출 비중")
          st.dataframe(term_df(diag.table.drop(columns=["상품군성격"]).assign(순위=lambda t: t["순위"].map(lambda v: "" if pd.isna(v) else str(int(v))))
                       .rename(columns={"부진z": "부진 지수(z)", "부진폭": "부진폭(%p)", "상대변동성": "상대변동성(σ)"})),
                       hide_index=True, width="stretch")
          if data.pc is not None and len(data.pc):
              pcd, tot = pc_status(data.pc)
              is_sample = "가상" in str(data.meta.get("구매현황 시트", ""))
              st.markdown(f"##### 매입PC별 구매 현황 ({'가상 예시' if is_sample else '사내 데이터'} · 명, 천원)",
                          help=(f"전체 구매금액 {fmt_growth(tot['구매금액'])}, 구매고객수 {fmt_growth(tot['구매고객수'])}. "
                                + ("시연용 가상 데이터. 상품군 금액은 보도자료 9월 신장률·비중에 맞췄고, 고객수·객단가 분해는 가정임. 실제 사내 수치 아님" if is_sample else "")))
              v2 = pd.DataFrame({"매입부문": pcd["매입부문"], "매입팀": pcd["매입팀"], "매입PC": pcd["매입PC"],
                                 "상품군": pcd["상품군"] if "상품군" in pcd.columns else "",
                                 "구매고객수(금년)": pcd["구매고객수(금년)"].map("{:,.0f}".format), "구매고객수(전년)": pcd["구매고객수(전년)"].map("{:,.0f}".format),
                                 "구매고객수 신장률": pcd["구매고객수 신장률"].map(fmt_growth),
                                 "구매금액(금년)": pcd["구매금액(금년)"].map("{:,.0f}".format), "구매금액(전년)": pcd["구매금액(전년)"].map("{:,.0f}".format),
                                 "구매금액 신장률": pcd["구매금액 신장률"].map(fmt_growth),
                                 "객단가(금년)": pcd["객단가(금년)"].map("{:,.0f}".format), "객단가(전년)": pcd["객단가(전년)"].map("{:,.0f}".format),
                                 "객단가 신장률": pcd["객단가 신장률"].map(fmt_growth), "부진 원인": pcd["원인"].map(term)})
              for col in ("매입부문", "매입팀"):
                  v2[col] = v2[col].where(v2[col] != v2[col].shift(), "")
              st.dataframe(v2.style.map(lambda v: RED_TXT if isinstance(v, str) and v.startswith("-") else ""),
                           hide_index=True, width="stretch")
          st.markdown("##### 월별 증감률 · 구매건수/단가 추이")
          st.plotly_chart(charts.growth_heatmap(data), width="stretch")
          st.plotly_chart(charts.purchase_lines(data), width="stretch")

# ② 캠페인 — 상품군별 최종안 카드
with tabs[1]:
    if not out:
        st.info("‘분석 실행’ 시 마케팅팀 에이전트의 캠페인안과 반려·수정 이력이 나옴")
    else:
        n_ok = sum(final_verdict(r) == "통과" for r in out["results"])
        n_rev = sum(final_verdict(r) == "조건부" for r in out["results"])
        n_bb = sum(final_verdict(r) in ("예산 내 최선", "조건 내 최선") for r in out["results"])
        n_risk = sum(final_verdict(r) == "통과" and r["rounds"][-1]["eval"]["summary"].get("위험주의") for r in out["results"])
        lead(f"최종안 {len(out['results'])}개 중 {n_ok}개 승인" + (f"(위험 주의 {n_risk}개)" if n_risk else "") + (f", {n_rev}개 조건부 승인(담당자 확인 필요)" if n_rev else "")
             + (f", {n_bb}개 {'예산' if out.get('budget_plan') else '조건'} 내 최선안(손실 예상)" if n_bb else ""),
             "1차안이 반려되면 재무팀 에이전트가 수정 항목과 권장값을 제시하고, 마케팅팀 에이전트가 재제안함")
        if not brief_run.is_default():
            st.markdown('<div class="chips">' + "".join(f'<span class="chip">{E(x)}</span>' for x in brief_run.labels()) + "</div>",
                        unsafe_allow_html=True)
        bp = out.get("budget_plan")
        if bp:
            st.markdown(f'<div class="muted" style="margin:-6px 0 14px">판촉 예산 배분 — 전체 {eok(bp["전체"], None)} 중 승인안 사용 '
                        f'<b>{eok(bp["사용"], 1)}</b> · ' + " · ".join(f"{E(k)} {eok(v, 1)}" for k, v in bp["배정"].items()) + "</div>",
                        unsafe_allow_html=True)
        pp = (out.get("brief") or {}).get("prev_promo")
        if pp:
            used_ = sum(r["rounds"][-1]["eval"]["summary"]["판촉비내역"]["매출차감액"] + r["rounds"][-1]["eval"]["summary"]["판촉비내역"]["공동판촉 분담액"]
                        for r in out["results"] if r["passed"])
            st.markdown(f'<div class="muted" style="margin:-6px 0 14px">승인안 사은·에누리 비용(당사 부담) <b>{eok(used_, 1)}</b> · 전년 동월 {eok(pp, None)} 대비 '
                        f'<b>{(used_ / pp - 1) * 100:+.1f}%</b> ({eok(used_ - pp, 1, True)})</div>', unsafe_allow_html=True)
        cols = st.columns(len(out["results"]))
        for col, res in zip(cols, out["results"]):
            x = res["rounds"][-1]
            c, ev = x["campaign"], x["eval"]
            ben = benefit_label(c.혜택유형, c.할인율_퍼센트) + (f" · {period_label(c.기간_주)}" if period_label(c.기간_주 or 4) else "")
            tgap = (f" · 목표 대비 {ev['campaign']['growth'] * 100 - brief_run.target_growth:+.1f}%p"
                    if brief_run.target_growth else "")
            if res.get("budget_hold"):      # 하루짜리 행사도 예산 초과 → 예산 안 최선 = 집행하지 않음 (반려된 안을 최종안처럼 보이지 않게)
                col.markdown(f"""<div class="card"><div class="muted">{E(res['target']['대상상품군'])} · {mode_badge(res['target'])}</div>
<h4 style="margin-top:4px">{E(res['target']['대상상품군'])} — 이번 예산으로는 집행하지 않음</h4>
<div class="muted">판촉비 0 · 2개월 추가 손익 0 · {badge(final_verdict(res))}</div>
<div class="muted" style="margin-top:6px;color:#8a6418">{E(res["conclusion"])}</div>
<div class="muted" style="margin-top:6px">검토한 안은 아래 '반려·수정 과정 보기'에 있음</div></div>""", unsafe_allow_html=True)
                continue
            col.markdown(f"""<div class="card"><div class="muted">{E(res['target']['대상상품군'])} · {len(res['rounds'])}안째 · {mode_badge(res['target'])}</div>
<h4 style="margin-top:4px">{E(c.캠페인명)}</h4>
<div class="muted">{E(ben)} · 2개월 {won(ev['summary']['증분영업이익_2개월'])}{tgap} · {badge(final_verdict(res))}{risk_badge(x)}</div>
{f'<div class="muted" style="margin-top:6px;color:#8a6418">흑자 확률 {ev["summary"]["흑자확률"]:.0%} — 평균은 이익이나 손실 가능성이 큼. 실행 중 실적 점검 필요</div>' if risk_badge(x) else ''}
{f'<div class="muted" style="margin-top:6px">진단과의 차이 · {E(c.진단과의차이)}</div>' if c.진단과의차이 else ''}
{f'<div class="muted" style="margin-top:6px;color:{"#8a6418" if (res.get("needs_review") or res.get("budget_best") or res.get("budget_hold")) else "#a33a3a"}">{E(res["conclusion"])}</div>' if not res.get("passed") else ''}
{f'<div class="muted" style="margin-top:6px">혜택 내용 · {E(c.혜택내용)}</div>' if c.혜택내용 else ''}
<div class="copy">{E(c.문구)}</div>
{f'<div class="muted" style="margin-top:6px">근거 · {E(term(c.근거))}</div>' if c.근거 else ''}</div>""", unsafe_allow_html=True)
        for res in out["results"]:
            t = res["target"]
            with st.expander(f"반려·수정 과정 보기 — {t['대상상품군']}"):
                rc = st.columns(len(res["rounds"]))
                for col, x in zip(rc, res["rounds"]):
                    c, ev = x["campaign"], x["eval"]
                    col.markdown(f"""<div class="card"><h4>{x['round']}안 · {E(c.캠페인명)} {badge(ev['verdict'])}</h4>
<div class="muted"><b>{E(benefit_label(c.혜택유형, c.할인율_퍼센트))}</b> · 예상 매출증가율 +{c.예상매출증가율_퍼센트:g}% · 손익분기 매출증가율 {pct(ev['summary']['손익분기증가율'])} · 2개월 증분 영업이익 {won(ev['summary']['증분영업이익_2개월'])}</div>
{f'<div class="muted" style="margin-top:4px">혜택 내용 · {E(c.혜택내용)}</div>' if c.혜택내용 else ''}
<div class="copy">{E(c.문구)}</div>
{f'<div class="muted" style="margin-top:6px">근거 · {E(term(c.근거))}</div>' if c.근거 else ''}
{f'<div class="muted" style="margin-top:6px">수정: {E(term(c.수정내역))}</div>' if c.수정내역 else ''}
<div class="muted" style="margin-top:8px"><b>재무팀 에이전트</b> {E(term(x['cfo'].마케터에게))}</div></div>""", unsafe_allow_html=True)
                c = res["rounds"][-1]["campaign"]
                p = c.가설페르소나
                a, b = st.columns(2)
                a.markdown(f"""<div class="card"><h4>STP</h4><div class="muted">세분화 · {E(c.stp.세분화)}<br>타깃 · {E(c.stp.타깃)}<br>{f"타깃 선정 이유 · {E(c.stp.타깃이유)}<br>" if c.stp.타깃이유 else ""}
포지셔닝 · {E(c.stp.포지셔닝)}<br>캠페인 방향 · {E(term(c.캠페인방향))}</div></div>""", unsafe_allow_html=True)
                b.markdown(f"""<div class="card"><h4>가설 페르소나 · {E(p.이름)} ({p.나이}세, {E(p.직업)})</h4><div class="muted">
쇼핑 습관 · {E(p.쇼핑습관)}<br>비구매 이유 · {E(p.안사는이유)}<br>반응 혜택 · {E(p.반응할혜택)}</div></div>""", unsafe_allow_html=True)
                st.plotly_chart(charts.round_compare(res["rounds"]), width="stretch", key=f"rc{t['대상상품군']}")


# ③ 손익 검증
def pnl_view(ev, key):
    """MD 전후 손익 비교표 + 2개월 보정 + 결론 + 승인 조건표."""
    fp = lambda v: "" if v is None or pd.isna(v) else f"{v:.1%}"  # noqa: E731
    p = ev["pnl"]
    mw = lambda v, sg="": f"{v * 100:{sg},.0f}"  # noqa: E731  (억 → 백만원)
    view = term_df(pd.DataFrame({"항목": p["항목"], "작성 기준": p["작성 기준"], "캠페인 전": p["캠페인 전"].map(mw),
                         "구성비(전)": p["구성비(전)"].map(fp), "캠페인 후": p["캠페인 후"].map(mw),
                         "구성비(후)": p["구성비(후)"].map(fp), "증감액": p["증감액"].map(lambda v: mw(v, "+")),
                         "증감율": p["증감율"].map(fp), "비고": p["비고"]}))
    st.dataframe(view.style.apply(lambda row: [f"font-weight:700; {ROW_BG}" if row["항목"] in ("순매출", "매출이익", "영업이익")
                                               else "" for _ in row], axis=1),
                 hide_index=True, width="stretch", height=388, key=key,
                 column_config={"비고": st.column_config.TextColumn(width="large")})
    v = ev["summary"]
    st.markdown(f"""<div class="card muted">
<b>2개월 보정</b> 캠페인 월 증분 영업이익 {eok(v['증분영업이익'], 1, True)} − 수요 선점 {eok(v['앞당김'], 1)} − 타 상품군 잠식 {eok(v['잠식'], 1)}
= <b>2개월 증분 영업이익 {eok(v['증분영업이익_2개월'], 1, True)}</b></div>""", unsafe_allow_html=True)
    ok = v["증분영업이익_2개월"] >= 0
    st.markdown(f'<div class="verdict">{badge("통과" if ok else "반려")}&nbsp; {E(term(v["결론"]))}</div>', unsafe_allow_html=True)
    st.dataframe(pd.DataFrame([{"승인 조건": term(c_["기준"]), "실제값": term(c_["실제값"]), "결과": "충족" if c_["통과"] else "미달"} for c_ in ev["checks"]])
                 .style.map(lambda t: f"{RED_TXT};font-weight:700" if t == "미달" else ""), hide_index=True, width="stretch")


with tabs[2]:
    if not out:
        st.info("‘분석 실행’ 시 캠페인 전후 손익 비교 결과가 나옴")
    else:
        cats = [r["target"]["대상상품군"] for r in out["results"]]
        rc1, rc2 = st.columns([1, 2])
        pick = rc1.radio("상품군", cats, horizontal=True, label_visibility="collapsed")
        res = out["results"][cats.index(pick)]
        rnd_labels = [f"{x['round']}안 ({benefit_label(x['campaign'].혜택유형, x['campaign'].할인율_퍼센트)} · {term(x['eval']['verdict'])})" for x in res["rounds"]]
        ri = rc2.radio("검토 안", range(len(rnd_labels)), index=len(rnd_labels) - 1, horizontal=True,
                       format_func=lambda i: rnd_labels[i], label_visibility="collapsed")
        x = res["rounds"][ri]
        ev, c, v = x["eval"], x["campaign"], x["eval"]["summary"]
        vd = final_verdict(res) if ri == len(res["rounds"]) - 1 else ev["verdict"]
        st.markdown(f'<div class="lead">{badge(vd)}{risk_badge(x) if vd == "통과" else ""}&nbsp; 흑자 확률 {v["흑자확률"]:.0%}'
                    f' <span class="m">— {E(pick)} {x["round"]}안, {E(benefit_label(c.혜택유형, c.할인율_퍼센트))} · {mode_badge(res["target"])}</span></div>',
                    unsafe_allow_html=True)
        if vd in ("조건부", "예산 내 최선", "조건 내 최선", "보류"):
            st.warning(res["conclusion"])
        elif vd == "통과" and v.get("위험주의"):
            st.warning(f"위험 주의 — 승인 기준은 충족하나 흑자 확률이 {v['흑자확률']:.0%}로 손실 가능성이 큼. {tipping_text(v)}")
        if brief_run.weeks < 4:
            st.info(f"{brief_run.weeks}주 캠페인 — 예상 매출증가율을 월 기준으로 환산(× {brief_run.weeks}/4)해 입력됨: "
                    f"마케팅팀 {c.예상매출증가율_퍼센트:g}% → 손익 계산 {ev['campaign']['growth']:.2%}")
        k = st.columns(3)
        kpi(k[0], won(v["증분영업이익_2개월"]), "2개월 증분 영업이익", f"캠페인 월 {eok(v['증분영업이익'], 1, True)}")
        kpi(k[1], pct(v["손익분기증가율"]), "손익분기 매출증가율", f"예상 {c.예상매출증가율_퍼센트:g}%")
        kpi(k[2], pct(v["증가율상한"]), "증가율 상한", "3개 상한 중 최솟값")
        if tipping_text(v) and not (vd == "통과" and v.get("위험주의")):
            st.caption("판정 전환점 · " + tipping_text(v))
        st.write("")
        with st.expander("상세 — 재무팀 의견 · MD 손익표 · 승인 조건"):
            st.markdown(f'<div class="card muted"><b>재무팀 에이전트</b> {E(term(x["cfo"].판정사유))}<br>{E(term(x["cfo"].마케터에게))}</div>',
                        unsafe_allow_html=True)
            k3 = st.columns(3)
            kpi(k3[0], f"{v['상품이익률_전']:.1%} → {v['상품이익률_후']:.1%}", "상품이익률 (총매출 대비)",
                f"적용 M/G {v['적용MG']:.1%}" if v["처리"] == "M/G조정" else "매출차감형 · M/G 유지")
            kpi(k3[1], f"{eok(v['기준매출'], 1)}", "기준 월 총매출", pick)
            sp_ = v["판촉비내역"]
            kpi(k3[2], f"{eok(v['판촉비'], 1)}", "판촉비",
                (f"배정 예산 {eok(v['판촉예산'], 1)} {'이내' if v['판촉비'] <= v['판촉예산'] + 1e-9 else '초과'}"
                 + (f" · 전체 {eok(out['budget_plan']['전체'], None)}" if out.get("budget_plan") else "")
                 if v["판촉예산"] is not None else "예산 한도 없음"))
            st.caption("판촉비 = " + " + ".join(f"{k} {eok(val, 1)}" for k, val in sp_.items() if k != "합계" and val))
            ef_ = efficiency(v)
            if ef_["매출효율"] is not None:
                st.caption(f"판촉비 효율 — 판촉비 1억당 증분 매출 {eok(ef_['매출효율'], 1)} · 2개월 증분 영업이익 {eok(ef_['이익효율'], 2, True)} "
                           "(고효율 행사 선별 기준)")
            st.caption(" · ".join(f"{term(a)} {b:.1%}" for a, b in v["상한내역"].items()))
            st.markdown(f"##### 캠페인 전후 MD 손익 비교 (백만원, 월) — {E(benefit_label(c.혜택유형, c.할인율_퍼센트))}, 예상 매출증가율 {c.예상매출증가율_퍼센트:g}%")
            pnl_view(ev, f"pnl{pick}{ri}")
            if ev.get("margin_adjust") is not None:
                st.markdown(f"##### 공동판촉 할인 시 적용 M/G 산출",
                            help=f"정상가 1만 원, M/G {ev['campaign']['마진율']:.0%}, 할인 차액의 {A_run.dept_share:.0%}를 백화점이 분담")
                ren = {"정상가 이익(B)": "정상가 상품이익(B)", "할인가 이익(C)": "할인가 상품이익(C)", "M/G 차액(D)": "M/G 차액(D)",
                       "분담 의무(A)": "분담 의무(A)", "추가 분담(A−D)": "백화점 추가 부담(A−D)", "적용 M/G": "적용 M/G"}
                ma = ev["margin_adjust"][["할인율", "할인가", *ren]].rename(columns=ren)
                st.dataframe(ma.style.format({"할인율": "{:.0%}", "적용 M/G": "{:.1%}", **{c_: "{:,.0f}" for c_ in ["할인가", *list(ren.values())[:-1]]}}),
                             hide_index=True, width="stretch")

    # 시뮬레이션 (분석 실행 없이도 사용 가능)
    with st.expander("시뮬레이션 — 조건별 증분 영업이익 계산"):
        c1, c2, c3 = st.columns(3)
        cat = c1.selectbox("상품군", [c for c in CATEGORIES if c != "식품"], index=5)
        bt = c1.selectbox("혜택 유형", list(BENEFITS), format_func=lambda k: f"{k} — {BENEFITS[k]['설명']}")
        d = c2.slider("혜택률(%)", 1.0, 30.0, 10.0, 0.5, help="명목 할인율·혜택 비율") / 100
        g = c2.slider("예상 매출증가율(%)", 0.0, 100.0, 15.0, 0.5, help="캠페인 기간 동안의 증가율") / 100
        sim_w = c3.select_slider("캠페인 기간", MKT_WEEKS, value=brief.weeks, format_func=lambda w: f"{w}주",
                                 help="혜택 비용은 캠페인 기간 매출에만 발생. 손익은 월 단위로 환산")
        cost_man = c3.number_input("캠페인 광고비(만 원)", 0, 50000, (round(brief.ad_budget * 1e4) if brief.ad_budget is not None else None), 50,
                                   placeholder="비우면 자동 계산", help="비워 두면 제작비 150만 원 + 상품군 월 총매출 × 0.07% × 기간 비율")
        cost = cost_man / 1e4 if cost_man is not None else None
        vol = float(diag.table.set_index("상품군").loc[cat, "상대변동성"])
        ci = CampaignInput("시뮬레이션", cat, bt, d, g * sim_w / 4, cost or 0.0, weeks=sim_w)
        sev = evaluate(ci, replace(A, promo_budget=brief.promo_budget, marketing_cost=cost), vol)
        sv = sev["summary"]
        st.markdown(f'<div class="lead">{badge(sev["verdict"])}&nbsp; 흑자 확률 {sv["흑자확률"]:.0%}</div>', unsafe_allow_html=True)
        k = st.columns(3)
        kpi(k[0], won(sv["증분영업이익_2개월"]), "2개월 증분 영업이익", f"기준 월 총매출 {eok(sv['기준매출'], 0)}")
        kpi(k[1], pct(sv["손익분기증가율"]), "손익분기 매출증가율")
        kpi(k[2], pct(sv["증가율상한"]), "증가율 상한", "3개 상한 중 최솟값")
        st.caption(" · ".join(f"{term(a_)} {b_:.1%}" for a_, b_ in sv["상한내역"].items())
                   + f" · 판촉비 {eok(sv['판촉비'], 1)}" + (f" / 예산 {eok(sv['판촉예산'], None)}" if sv["판촉예산"] is not None else ""))
        if sev["fixes"]:
            st.warning("재무팀 에이전트 권장안 — " + " / ".join(
                f"{term(f['칸'])}: {f['현재값'] if isinstance(f['현재값'], str) else pct(f['현재값'])} → "
                f"{f['권장값'] if isinstance(f['권장값'], str) else pct(f['권장값'])}" for f in sev["fixes"]))
        a_, b_ = st.columns(2)
        a_.plotly_chart(charts.tornado(tornado(ci, A)), width="stretch", key="sim_tornado")
        b_.plotly_chart(charts.sim_hist(sev["sim"]), width="stretch", key="sim_hist")
        pnl_view(sev, "simpnl")

# 결과보고
with tabs[3]:
    if not out:
        st.info("‘분석 실행’ 시 검증 보고서 생성")
    else:
        data_run = st.session_state.get("data", data)
        team = st.text_input("작성 부서", "", placeholder="예: ○○점 영업전략팀", help="검증 보고서 작성자 칸에 표시. 비우면 표시하지 않음").strip()
        html_doc = term(build_html(diag_run, out, team, data_run, A_run))
        lead("검증 보고서 생성 완료", "HTML · 엑셀 · JSON 내려받기")
        d1, d2, d3 = st.columns(3)
        d1.download_button("검증 보고서 HTML", html_doc, f"{out['company']}_캠페인_결과보고.html", "text/html", width="stretch")
        d2.download_button("검증 결과 엑셀", to_excel_bytes(diag_run, out, A_run, data_run), f"{out['company']}_캠페인_검증결과.xlsx",
                           "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", width="stretch")
        d3.download_button("원자료 JSON", json.dumps(
            {"focus": out.get("focus", []), "brief": out.get("brief", {}),
             "results": [{"상품군": r["target"]["대상상품군"], "선정방식": r["target"].get("선정방식"), "결론": r["conclusion"],
                          "이력": [x["campaign"].model_dump() | {"판정": x["eval"]["verdict"]} for x in r["rounds"]]}
                         for r in out["results"]]}, ensure_ascii=False, indent=2), "결과.json", "application/json", width="stretch")
        pt_ = plan_table(out, A_run, months_opt[0])
        if not pt_.empty:
            with st.expander("사은 계획 회신 양식 — 주차별 (엑셀 '사은계획(회신양식)' 시트와 같음)"):
                st.caption("부서별 사은 계획 회신 양식 형식으로 최종안을 주차별로 나눔. 금액 단위 백만원 · 이 프로그램의 가정값으로 계산한 추정치")
                miss_ = sorted({m for x in pt_["작성 점검"] if x != "충족" for m in x.split(" · ")})
                if miss_:
                    st.warning("작성 점검 — " + ", ".join(miss_) + ". 필수 항목이 비면 검토 대상에서 제외될 수 있음 (마케팅 설정에서 보완)")
                st.dataframe(pt_.style.format({"당사 분담율": "{:.0%}", "신장률": "{:+.1%}", **{k_: "{:,.1f}" for k_ in
                             ["매출 추정", "사은 비용 추정(당사 부담)", "에누리 추정", "프로모션비용 계", "광고비·시설 투자비", "평시 매출", "증감액"]}},
                             na_rep=""), hide_index=True, width="stretch")
        with st.expander("보고서 미리 보기", expanded=True):
            st.iframe(html_doc, height=1500)   # 보고서 미리 보기 (보고서 HTML은 값마다 이스케이프됨)

# ── 사이드바 '데이터 · 가정값 관리' 내용 (데이터를 읽은 뒤 채움) ─────────────
with data_box:
    if True:   # 업로더 아래에 이어서 표시
        tc = trend_change(data)
        if tc is not None:
            st.markdown("##### 전월 대비 진단 변화", help="최신월을 뺀 전월 기준 진단과 비교")
            st.dataframe(term_df(tc).rename(columns={"부진 z 변화": "부진 지수(z) 변화"}).style.format(precision=2).map(
                lambda t: f"{RED_TXT};font-weight:700" if t == "신규 부진" else (f"{GREEN_TXT};font-weight:700" if t == "부진 해소" else "")),
                hide_index=True, width="stretch")
        if data.actuals is not None:
            st.markdown("##### 과거 캠페인 예측 대비 실적" + (" (가상 예시)" if "가상" in str(data.meta.get("실적입력 시트", "")) else ""))
            cmp = term_df(calibration.compare(data.actuals))
            st.dataframe(cmp.style.format({**{c_: "{:.1f}" for c_ in cmp.select_dtypes("number").columns},
                                           term("예측 반응계수"): "{:.2f}", term("실제 반응계수"): "{:.2f}", "오차(%p)": "{:+.1f}"}, na_rep=""),
                         hide_index=True, width="stretch")
            if calib_table is not None:
                st.markdown("##### 실적 보정 계수", help="보정값 = (기본값 × 2 + 실적 합) ÷ (2 + 건수)")
                st.dataframe(term_df(calib_table).style.format({"기본값": "{:.3f}", "실적 평균": "{:.3f}", "보정값": "{:.3f}"}),
                             hide_index=True, width="stretch")
        if out and out.get("log_lines"):
            st.markdown("##### 실행 로그")
            st.code("\n".join(x.replace("→ 통과", "→ 승인") for x in out["log_lines"]), language=None)
        if out and (out.get("llm_log") or out.get("fallbacks")):
            st.markdown("##### Claude 호출 기록")
            for f_ in out.get("fallbacks", []):
                st.warning(f_)
            st.dataframe(pd.DataFrame(out["llm_log"]), hide_index=True, width="stretch")
        st.markdown("##### 데이터 품질 점검")
        st.markdown("".join(f'<div class="card" style="padding:8px 12px">{badge(q["결과"])} <b>{E(q["점검 항목"])}</b>'
                            f'<div class="muted">{E(q["내용"])}</div></div>' for q in data.quality), unsafe_allow_html=True)
        st.markdown("##### 데이터 출처")
        if data.meta:
            st.dataframe(pd.DataFrame(list(data.meta.items()), columns=["항목", "내용"]), hide_index=True, width="stretch")
        st.markdown("##### 가정값 출처표")
        st.dataframe(term_df(assumption_register(A)), hide_index=True, width="stretch")
        st.markdown("##### 원자료")
        st.dataframe(data.growth, width="stretch")
        st.dataframe(data.purchase, width="stretch")
        st.dataframe(data.share, width="stretch")
        if data.channel is not None:
            st.dataframe(data.channel, width="stretch")
