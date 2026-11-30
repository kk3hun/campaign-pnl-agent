"""① 매출 진단 (계산은 코드, 해석은 AI).

기준 (부록 B 초안):
- 부진: 부진 지수(z) = (전체 3개월 평균 − 상품군 3개월 평균) ÷ 상대변동성(σ) ≥ 1
- 관찰: 평균보다 낮지만 평소 변동 범위 안
- 주의: 부진은 아니지만 최근 3개월 증감률이 계속 낮아짐
- 우선순위 점수 = (전체 평균 − 상품군 평균) × 최근월 매출 비중 → 상위 2개를 ②로
- 원인 가설: 같은 3개월 구매건수 평균과 구매단가 평균 중 더 낮은 쪽
- 식품은 참고로만 표시

추가 지표 (진단 근거 보강):
- 추세 기울기: 최근 12개월 증감률의 선형회귀 기울기(%p/월)
- 상대 변동성: (상품군 − 전체) 증감률 차이의 표준편차 → ③의 '통계적 현실성' 검증에 씀
- 성장 기여도: 매출 비중 × 증감률 → 전체 성장에 몇 %p 기여했는지
- 매출 분해: ln(1+매출) = ln(1+건수) + ln(1+단가) 로 전체 성장 중 건수·단가 몫을 나눔
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from config import CATEGORIES, DIAG, DIVISIONS, EXCLUDE_FROM_DIAGNOSIS
from data_loader import SalesData

# 재형 실무 감각 보완: 상품군 성격 (원인 가설 해석에 참고)
CATEGORY_NATURE = {
    "잡화": "단가형(가방·구두 등 객단가 비중 큼)",
    "여성정장": "건수형(출근복 교체 주기, 방문 빈도 영향)",
    "여성캐주얼": "건수형(시즌 신상품 방문 구매)",
    "남성의류": "단가형(정장·아우터 객단가 영향)",
    "아동스포츠": "건수형(시즌·행사 방문 구매)",
    "가정용품": "단가형(가전·리빙 대형 구매 영향)",
    "해외유명브랜드": "단가형(명품, 가격 인상 영향 큼)",
    "식품": "건수형(명절·장보기 방문)",
}


@dataclass
class Diagnosis:
    table: pd.DataFrame
    total_avg: float
    count_avg: float
    price_avg: float
    cause: str                       # '구매건수' or '구매단가'
    decomposition: dict
    window_months: list[str]
    targets: list[dict] = field(default_factory=list)   # ① → ② 넘길 값
    watch: list[str] = field(default_factory=list)
    context: dict = field(default_factory=dict)          # 업태 비교 (백화점 vs 온라인·전체 유통)


def _slope(series: pd.Series) -> float:
    y = series.dropna().values
    if len(y) < 3:
        return float("nan")
    x = np.arange(len(y))
    return float(np.polyfit(x, y, 1)[0])


TASK = {"부진": "부진 회복", "주의": "하락 방어", "관찰": "추가 신장", "양호": "추가 신장"}


def _status(z: float, declining: bool, gap: float, excluded: bool = False) -> str:
    """부진 = 부진 지수(z) ≥ 1. 평균 미달이어도 z < 1이면 '관찰'."""
    if excluded:
        return "참고(제외)"
    if z >= DIAG["z_slump"]:
        return "부진"
    if declining:
        return "주의"
    return "관찰" if gap > 0 else "양호"


def _build_target(r, cat_pc: dict, cause: str, count_avg: float, price_avg: float, mode: str = "자동(부진)", status: str | None = None) -> dict:
    """①→② 넘길 값. 자동 선정과 담당자 지정이 같이 씀."""
    status = status or r["상태"]
    task = TASK.get(status, "추가 신장")
    pcg = cat_pc.get(r["상품군"])
    if pcg:
        t_cause = "구매건수" if pcg["고객수"] < pcg["객단가"] else "구매단가"
        basis = f"매입PC 구매 현황 합산: 구매고객수 {pcg['고객수']:+.1f}%, 객단가 {pcg['객단가']:+.1f}%"
    else:
        t_cause, basis = cause, f"백화점 전체 구매건수 {count_avg:+.1f}% · 구매단가 {price_avg:+.1f}% (상품군별 자료 없음 → 가설)"
    # 추가 신장 과제면 '부진 원인'이 아니라 '성장 여지'로 표현
    if task == "추가 신장":
        lever = "구매고객수 확대 여지" if t_cause == "구매건수" else "객단가 상승 여지"
    else:
        lever = f"{t_cause} 둔화"
    return {
        "대상상품군": r["상품군"],
        "최근3개월증감률_상품군": r["최근3개월평균"],
        "최근3개월증감률_전체": r["전체평균"],
        "매출비중": r["최근월비중"],
        "원인가설": t_cause,
        "원인근거": basis,
        "원인설명": lever,
        "상품군성격": r["상품군성격"],
        "추세": r["최근3개월"],
        "상대변동성": r["상대변동성"],
        "우선순위점수": r["우선순위점수"],
        "부진z": r["부진z"],
        "선정방식": mode,
        "상태": status,
        "캠페인과제": task,
        "진단코멘트": "",  # 진단 에이전트가 채움
    }


def run_diagnosis(data: SalesData, window: int | None = None, top_n: int | None = None,
                  focus: list[str] | None = None) -> Diagnosis:
    """focus가 없으면 '부진' 상위 top_n개(자동), 있으면 담당자가 고른 상품군을 고른 순서대로(상태 무관)."""
    if focus:
        bad = [c for c in focus if c not in CATEGORIES]
        if bad:
            raise ValueError(f"알 수 없는 상품군: {', '.join(bad)} (가능: {', '.join(CATEGORIES)})")
    window = window or DIAG["window"]
    top_n = top_n or DIAG["top_n"]
    g = data.growth
    recent = g.tail(window)
    months = list(recent.index)
    total_avg = float(recent["전체"].mean())
    latest_share = data.share.iloc[-1]

    p_recent = data.purchase.tail(window)
    count_avg = float(p_recent["구매건수"].mean())
    price_avg = float(p_recent["구매단가"].mean())
    cause = "구매건수" if count_avg < price_avg else "구매단가"

    rows = []
    for cat in CATEGORIES:
        s = g[cat]
        avg = float(recent[cat].mean())
        gap = total_avg - avg
        last3 = recent[cat].values
        declining = bool(len(last3) >= 3 and all(np.diff(last3) < 0))
        share = float(latest_share.get(cat, np.nan))
        excess = (s - g["전체"]).tail(12)
        sigma = float(excess.std(ddof=1))
        z = gap / sigma if sigma > 0 else 0.0
        status = _status(z, declining, gap, cat in EXCLUDE_FROM_DIAGNOSIS)
        rows.append({
            "상품군": cat,
            "최근3개월평균": round(avg, 2),
            "전체평균": round(total_avg, 2),
            "부진폭": round(gap, 2),
            "부진z": round(z, 2),
            "최근월비중": share,
            "우선순위점수": round(gap * share, 1) if status == "부진" else 0.0,
            "상태": status,
            "3개월연속하락": declining,
            "추세기울기": round(_slope(s.tail(12)), 2),
            "상대변동성": round(sigma, 2),
            "성장기여도": round(share / 100 * float(s.iloc[-1]), 2),
            "최근3개월": " → ".join(f"{v:+.1f}" for v in last3),
            "상품군성격": CATEGORY_NATURE.get(cat, ""),
        })
    table = pd.DataFrame(rows).sort_values("우선순위점수", ascending=False).reset_index(drop=True)
    table.insert(0, "순위", [i + 1 if sc > 0 else None for i, sc in enumerate(table["우선순위점수"])])

    # 매출 분해 (로그 분해: 곱을 합으로)
    lc, lp = np.log1p(count_avg / 100), np.log1p(price_avg / 100)
    decomposition = {
        "구매건수_기여%": float(round(100 * lc / (lc + lp), 1)) if (lc + lp) else None,
        "구매단가_기여%": float(round(100 * lp / (lc + lp), 1)) if (lc + lp) else None,
        "추정매출증가율": float(round(100 * ((1 + count_avg / 100) * (1 + price_avg / 100) - 1), 2)),
    }

    context = {}
    if data.channel is not None:
        ch = data.channel.tail(window)
        context = {k: round(float(ch[k].mean()), 2) for k in ("백화점", "온라인", "오프라인", "전체유통") if k in ch.columns}

    cat_pc = category_pc_growth(data.pc) if data.pc is not None and "상품군" in data.pc.columns else {}
    if cat_pc:
        table["원인(PC 데이터)"] = table["상품군"].map(
            lambda c: (f"{'구매건수' if cat_pc[c]['고객수'] < cat_pc[c]['객단가'] else '구매단가'} "
                       f"(고객수 {cat_pc[c]['고객수']:+.1f}%, 객단가 {cat_pc[c]['객단가']:+.1f}%)") if c in cat_pc else "")
    if focus:
        tb = table.set_index("상품군")
        targets = []
        for cat in dict.fromkeys(focus):           # 고른 순서, 중복 제거
            r = tb.loc[cat].copy()
            r["상품군"] = cat
            # 식품 제외 규칙은 자동 모드에만 — 지정 모드에선 실제 상태로 판정
            st_ = _status(r["부진z"], bool(r["3개월연속하락"]), r["부진폭"], False)
            targets.append(_build_target(r, cat_pc, cause, count_avg, price_avg, "담당자 지정", st_))
    else:
        targets = [_build_target(r, cat_pc, cause, count_avg, price_avg)
                   for _, r in table[table["상태"] == "부진"].head(top_n).iterrows()]
    watch = list(table.loc[table["상태"] == "주의", "상품군"])
    return Diagnosis(table, total_avg, count_avg, price_avg, cause, decomposition, months, targets, watch, context)


# ── 구매 현황 표 (매입부문별, 신장률 기준) ───────────────────────
def fmt_growth(v, d=1) -> str:
    """신장률 표기: 부호 표시 (예: +1.3%, -2.4%)."""
    if v is None or (isinstance(v, float) and np.isnan(v)):
        return ""
    return f"{0.0:.{d}f}%" if round(v, d) == 0 else f"{v:+.{d}f}%"


def purchase_status(diag: Diagnosis, data: SalesData) -> pd.DataFrame:
    """매입부문 > 상품군 행으로 당월·전월·최근 3개월 매출 신장률과 전체 대비 격차를 한 표로.
    공개 자료는 상품군별 금액·고객수가 없어 신장률(%)로만 표시하고, 구매건수·구매단가는 전체 행에만 둠."""
    g = data.growth
    last, prev = g.index[-1], g.index[-2]
    t = diag.table.set_index("상품군")
    rows = []
    for div, cats in DIVISIONS.items():
        for cat in cats:
            r = t.loc[cat]
            rows.append({"매입부문": div, "상품군": cat, f"매출 신장률({last})": float(g.loc[last, cat]),
                         f"매출 신장률({prev})": float(g.loc[prev, cat]), "최근 3개월": float(r["최근3개월평균"]),
                         "전체 대비(%p)": float(r["최근3개월평균"] - diag.total_avg), "매출 비중": float(r["최근월비중"]), "상태": r["상태"]})
    p = data.purchase
    rows.append({"매입부문": "백화점 전체", "상품군": f"구매건수 {fmt_growth(diag.count_avg)} · 구매단가 {fmt_growth(diag.price_avg)}",
                 f"매출 신장률({last})": float(g.loc[last, "전체"]), f"매출 신장률({prev})": float(g.loc[prev, "전체"]),
                 "최근 3개월": diag.total_avg, "전체 대비(%p)": 0.0, "매출 비중": 100.0, "상태": ""})
    return pd.DataFrame(rows)


def category_pc_growth(pc: pd.DataFrame) -> dict:
    """PC 데이터를 상품군별로 합산해 구매고객수·구매금액·객단가 신장률(%)."""
    g = pc.groupby("상품군")[["구매고객수(금년)", "구매고객수(전년)", "구매금액(금년)", "구매금액(전년)"]].sum()
    out = {}
    for cat, r in g.iterrows():
        cust = r["구매고객수(금년)"] / r["구매고객수(전년)"] - 1
        amt = r["구매금액(금년)"] / r["구매금액(전년)"] - 1
        out[cat] = {"고객수": cust * 100, "구매금액": amt * 100, "객단가": ((1 + amt) / (1 + cust) - 1) * 100}
    return out


def pc_status(pc: pd.DataFrame) -> tuple[pd.DataFrame, dict]:
    """사내 구매 현황(매입부문·팀·PC별 구매고객수·구매금액 금년/전년)이 있을 때:
    객단가 = 구매금액 ÷ 구매고객수, 신장률 계산 후 PC별 원인(고객수 감소 vs 객단가 하락)을 직접 판정.
    → 공개 자료의 '백화점 전체 기준 원인 가설'을 PC 단위 실제 원인으로 대체."""
    d = pc.copy()
    d["객단가(금년)"] = d["구매금액(금년)"] / d["구매고객수(금년)"]
    d["객단가(전년)"] = d["구매금액(전년)"] / d["구매고객수(전년)"]
    for k in ("구매고객수", "구매금액", "객단가"):
        d[f"{k} 신장률"] = (d[f"{k}(금년)"] / d[f"{k}(전년)"] - 1) * 100
    tot = {k: d[f"{k}(금년)"].sum() / d[f"{k}(전년)"].sum() * 100 - 100 for k in ("구매고객수", "구매금액")}
    d["부진"] = d["구매금액 신장률"] < tot["구매금액"]
    d["원인"] = np.where(d["구매고객수 신장률"] < d["객단가 신장률"], "고객수 부진 → 방문 유도", "객단가 부진 → 객단가 상승")
    d.loc[~d["부진"], "원인"] = ""
    d["우선순위점수"] = np.where(d["부진"], (tot["구매금액"] - d["구매금액 신장률"]) * d["구매금액(금년)"] / d["구매금액(금년)"].sum() * 100, 0.0)
    return d, tot


# ── 지난달 대비 추세 변화 ───────────────────────────────────────
def trend_change(data: SalesData) -> pd.DataFrame | None:
    """같은 표에서 마지막 달을 뺀 '지난달 기준 진단'과 비교 — 새 달 보도자료를 넣으면 무엇이 달라졌는지."""
    if len(data.growth) < 5:
        return None
    prev = SalesData(growth=data.growth.iloc[:-1], purchase=data.purchase.iloc[:-1], share=data.share.iloc[:-1],
                     channel=None if data.channel is None else data.channel.iloc[:-1])
    now_d, prev_d = run_diagnosis(data), run_diagnosis(prev)
    a = prev_d.table.set_index("상품군")
    b = now_d.table.set_index("상품군")
    rows = []
    for cat in CATEGORIES:
        rows.append({"상품군": cat, f"상태({prev_d.window_months[-1]})": a.loc[cat, "상태"], f"상태({now_d.window_months[-1]})": b.loc[cat, "상태"],
                     "3개월 평균 변화(%p)": round(float(b.loc[cat, "최근3개월평균"] - a.loc[cat, "최근3개월평균"]), 2),
                     "부진 z 변화": round(float(b.loc[cat, "부진z"] - a.loc[cat, "부진z"]), 2),
                     "변화": "신규 부진" if b.loc[cat, "상태"] == "부진" and a.loc[cat, "상태"] != "부진" else
                             ("부진 해소" if a.loc[cat, "상태"] == "부진" and b.loc[cat, "상태"] != "부진" else "")})
    return pd.DataFrame(rows)
