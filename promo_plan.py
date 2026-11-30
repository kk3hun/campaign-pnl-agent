"""사은·판촉 계획 회신 양식 — 백화점 실무의 '부서별 사은 계획' 표 형식으로 최종안을 정리.

주차별로 나눠 적고(2주 이상이면 주차별 분리), 매출 추정·사은 비용(당사 부담 기준)·당사 분담율·에누리 추정·
프로모션 비용 계·행사 목적·평시 대비 신장률을 기재. 필수 항목(행사 목적·참여 브랜드·분담율)이 비면 '작성 점검'에 표시.
모든 금액은 이 프로그램의 가정값으로 계산한 추정치(백만원).
"""
from __future__ import annotations

import calendar

import pandas as pd

from config import BENEFITS
from finance import Assumptions, period_label
from wording import benefit_label

ENURI = {"에누리쿠폰", "공동판촉할인"}          # 가격을 깎는 혜택 → '에누리 추정' 칸, 나머지 → '사은 비용' 칸


def efficiency(v: dict) -> dict:
    """판촉비 효율: 판촉비 1억당 증분 매출(총매출 기준)과 2개월 증분 영업이익."""
    inc = float(v.get("증분총매출", 0.0))
    sp = float(v.get("판촉비", 0.0))
    return {"증분총매출": inc, "매출효율": inc / sp if sp > 0 else None,
            "이익효율": v["증분영업이익_2개월"] / sp if sp > 0 else None}


def dept_share_of(benefit: str, A: Assumptions) -> float:
    """혜택 비용 중 당사(백화점) 부담 비율."""
    if BENEFITS[benefit]["처리"] == "M/G조정":
        return A.dept_share
    if BENEFITS[benefit]["처리"] == "투자형":
        return 1.0
    return float(BENEFITS[benefit]["백화점부담"])


def week_spans(month: str | None, weeks: float) -> list[tuple[str, int]]:
    """캠페인 기간을 주차로 나눔 → [(기간 표시, 일수)]. 4주(한 달)면 1~3주차 7일씩·4주차는 월말까지, 그 밖은 1일부터 7일 단위."""
    if month:
        y, mo = map(int, month.split("-"))
        md = calendar.monthrange(y, mo)[1]
    else:
        mo, md = None, 30
    full = abs(weeks - 4) < 1e-9
    days = md if full else max(int(round(weeks * 7)), 1)
    out, d0 = [], 1
    while d0 <= days:
        d1 = days if (full and d0 >= 22) else min(d0 + 6, days)
        out.append(((f"{mo}/{d0}~{mo}/{d1}" if mo else f"{d0}~{d1}일"), d1 - d0 + 1))
        d0 = d1 + 1
    return out


def item_checks(c, brief: dict) -> list[str]:
    """본사 가이드의 필수 기재 항목 — 비면 '검토 대상 제외' 위험."""
    miss = []
    if not (brief.get("brands") or "").strip():
        miss.append("참여 브랜드 미기재")
    if brief.get("goal", "AI에게 맡김") == "AI에게 맡김" and not (c.캠페인방향 or "").strip():
        miss.append("행사 목적 미기재")
    if c.혜택유형 == "공동판촉할인" and brief.get("partner_share") is None:
        miss.append("분담율 협의 전(기본값 적용)")
    return miss


def plan_table(out: dict, A: Assumptions, month: str | None = None) -> pd.DataFrame:
    """최종안(집행하지 않음 제외)을 주차별 회신 양식 행으로."""
    brief = out.get("brief") or {}
    month = brief.get("start_month") or month
    rows = []
    for r in out["results"]:
        if r.get("budget_hold"):
            continue
        x = r["rounds"][-1]
        c, ev, v = x["campaign"], x["eval"], x["eval"]["summary"]
        w = float(c.기간_주 or brief.get("weeks", 4) or 4)
        f = min(max(w, 1 / 7), 4) / 4
        spans = week_spans(month, w)
        total_days = sum(dd for _, dd in spans)
        B = v["기준매출"]                                       # 평시 월 총매출(억)
        gp = v.get("기간증가율", ev["campaign"]["growth"] / f)
        sp = v["판촉비내역"]
        benefit_cost = sp["매출차감액"] + sp["공동판촉 분담액"]
        cut_cost = sp.get("마진 인하분", 0.0)                 # 수수료 인하로 덜 받는 금액
        fixed = sp["캠페인 광고비"] + sp["투자비(총액)"]
        share = dept_share_of(c.혜택유형, A)
        md = total_days / f if f > 0 else 30                     # 한 달 일수
        purpose = brief.get("goal") if brief.get("goal", "AI에게 맡김") != "AI에게 맡김" else c.캠페인방향
        content = (f"{c.캠페인명} — {benefit_label(c.혜택유형, c.할인율_퍼센트)}"
                   + (f" {period_label(w)}" if period_label(w) else "")
                   + (f" (당사 {share:.0%})" if BENEFITS[c.혜택유형]["처리"] not in ("투자형", "마진인하") else "")
                   + (f" · 참여: {brief['brands']}" if brief.get("brands") else ""))
        miss = item_checks(c, brief)
        eff = efficiency(v)
        for i, (span, dd) in enumerate(spans):
            k = dd / total_days
            base = B / md * dd * 100                              # 백만원
            sales = base * (1 + gp)
            cost = benefit_cost * k * 100
            enuri = cost if c.혜택유형 in ENURI else 0.0
            sa = 0.0 if c.혜택유형 in ENURI else cost
            fx = fixed * 100 if i == 0 else 0.0
            mc = cut_cost * k * 100
            rows.append({
                "상품군": c.대상상품군, "주차": f"{i + 1}주차", "기간": span,
                "유형": "타겟" if brief.get("grades") else "오픈",
                "타깃 고객": c.stp.타깃, "행사 내용": content,
                "매출 추정": round(sales, 1), "사은 비용 추정(당사 부담)": round(sa, 1), "당사 분담율": share,
                "에누리 추정": round(enuri, 1), "마진 인하분": round(mc, 1), "프로모션비용 계": round(sa + enuri + mc, 1),
                "광고비·투자비": round(fx, 1),
                "행사 목적": purpose, "평시 매출": round(base, 1), "신장률": gp, "증감액": round(sales - base, 1),
                "2개월 증분 영업이익(억)": round(v["증분영업이익_2개월"], 2) if i == 0 else None,
                "판촉비 1억당 증분 매출(억)": round(eff["매출효율"], 2) if i == 0 and eff["매출효율"] else None,
                "판정": ("예산 내 최선안" if r.get("budget_best") else "조건부 승인" if r.get("needs_review")
                         else {"통과": "승인"}.get(ev["verdict"], ev["verdict"])),
                "작성 점검": " · ".join(miss) if miss else "충족",
            })
    return pd.DataFrame(rows)
