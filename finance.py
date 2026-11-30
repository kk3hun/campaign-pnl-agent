"""③ 손익 검증 엔진 — 숫자는 여기서 계산하고, AI는 결과를 읽고 설명만 함.

MD 손익 관리 기준으로 '캠페인 전(평상시 월) vs 캠페인 후(캠페인 월)' 손익을 비교하고, 다음 달까지 본 2개월 영업이익으로 판정한다.

    총매출          판매가 합계(VAT 포함). 공동판촉 할인 시 할인가 기준
    순매출          총매출 ÷ 1.1
    상품이익        순매출 × M/G (공동판촉 할인 시 적용 M/G)
    (−) 매출차감액  에누리·사은·포인트 중 백화점 부담분
    매출이익        상품이익 − 매출차감액
    판매관리비      광고판촉비(순매출 × 3.3% + 캠페인 광고비) + 지급수수료(순매출 × 80% × 2%) + 감가상각비(투자비 ÷ 5년)
    영업이익        매출이익 − 판매관리비
    2개월 보정      − 다음 달 앞당김(증분 순매출 × 10% × 단위 이익률) − 타 상품군 잠식(증분 순매출 × 10% × 타 상품군 단위 이익률)

기준 매출 = 3사 월 총매출 × 상품군 매출 비중.
통과 = 2개월 증분 영업이익 ≥ 0, 그리고 예상 증가율이 세 상한 이하:
       ① 일괄 20%  ② 상품군 상대변동성 × 2  ③ 혜택 유형 반응계수 × 혜택률(체험행사는 고정 상한)
"""
from __future__ import annotations

import math
from dataclasses import replace, dataclass, field, asdict

import numpy as np
import pandas as pd

from config import BENEFITS, CORE_BENEFITS, FIN, LOSS_LIMIT_DEFAULT, MARGIN, MARGIN_CUT_GRID, SIMULATION, STORE_MONTHLY_GROSS


@dataclass
class Assumptions:
    base_sales: float = FIN["base_sales"]
    store_monthly: float = STORE_MONTHLY_GROSS
    shares: dict = field(default_factory=dict)          # 상품군 → 매출 비중(%)
    vat: float = FIN["vat"]
    dept_share: float = FIN["dept_share"]
    marketing_cost: float = FIN["marketing_cost"]
    adv_rate: float = FIN["adv_rate"]
    card_ratio: float = FIN["card_ratio"]
    card_fee: float = FIN["card_fee"]
    invest: float = FIN["invest"]
    dep_years: int = FIN["dep_years"]
    max_growth: float = FIN["max_growth"]
    z_k: float = FIN["z_k"]
    discount_min: float = FIN["discount_min"]
    discount_max: float = FIN["discount_max"]
    safety_buffer: float = FIN["safety_buffer"]
    pull_forward: float = FIN["pull_forward"]
    cannibalization: float = FIN["cannibalization"]
    margins: dict = field(default_factory=lambda: dict(MARGIN))
    response: dict = field(default_factory=lambda: {k: v["반응계수"] for k, v in BENEFITS.items()})
    factors: dict = field(default_factory=lambda: {k: v["계수"] for k, v in BENEFITS.items()})       # 사용률·원가율(실적 보정 가능)
    exp_caps: dict = field(default_factory=lambda: {k: v.get("기대증가율상한") for k, v in BENEFITS.items()})
    promo_budget: float | None = None      # 캠페인당 판촉 예산 한도(억원). None이면 제한 없음
    objective: str = "이익"                # "이익"(2개월 이익 ≥ 0) | "외형"(허용 손실 안에서 점포 순증 총매출 최대)
    loss_limit: float = LOSS_LIMIT_DEFAULT  # 외형 목표의 허용 손실(억원, 상품군별 2개월)
    cut_scope: str = "초과분"              # 마진 인하 적용 범위: "초과분"(늘어난 매출만) | "전체"(캠페인 기간 매출 전체)

    @property
    def profit_floor(self) -> float:
        """승인 기준 2개월 증분 영업이익 하한: 이익 목표 0, 외형 목표 −허용 손실."""
        return -self.loss_limit if self.objective == "외형" else 0.0

    @property
    def fee_rate(self):
        return self.card_ratio * self.card_fee

    def dep_month(self, benefit=None):
        inv = self.invest + (BENEFITS.get(benefit, {}).get("투자비", 0.0) if benefit else 0.0)
        return inv / (self.dep_years * 12) if self.dep_years else 0.0

    def base_for(self, cat):
        s = self.shares.get(cat)
        return self.store_monthly * s / 100 if s else self.base_sales

    def other_margin(self, cat):
        """잠식된 다른 상품군의 비중 가중 평균 M/G."""
        oth = {k: v for k, v in self.shares.items() if k != cat and v}
        if not oth:
            return 0.20
        return sum(self.margins.get(k, 0.2) * v for k, v in oth.items()) / sum(oth.values())


# ── 기획 메모 원형 공식 (검산용) ──────────────────────────────
def breakeven_growth(B, m, d, s, c):
    denom = m - d * s
    return (d * s + c / B) / denom if denom > 0 else math.inf


def floor_step(x, step=0.005):
    return math.floor(x / step + 1e-9) * step


# ── 공동판촉 마진 조정 ─────────────────────────────────────────
def applied_mg(m, d, s):
    """할인가 기준 적용 M/G. M/G 차액이 분담 의무(할인 차액 × s)보다 작으면 백화점이 차액을 추가 분담."""
    extra = np.maximum(s - m, 0.0) * d
    return (m * (1 - d) - extra) / (1 - d)


def margin_adjust_table(m, s, discounts=(0.05, 0.10, 0.15, 0.20, 0.30), price=10000):
    rows = []
    for d in discounts:
        B_, C_ = price * m, price * (1 - d) * m
        D_, A_ = B_ - C_, price * d * s
        extra = max(A_ - D_, 0.0)
        amg = (C_ - extra) / (price * (1 - d))
        rows.append({"할인율": d, "정상가": price, "할인가": price * (1 - d), "정상가 이익(B)": B_, "할인가 이익(C)": C_,
                     "M/G 차액(D)": D_, "분담 의무(A)": A_, "추가 분담(A−D)": extra, "적용 M/G": amg, "정상 M/G 대비(%p)": (amg - m) * 100})
    return pd.DataFrame(rows)


# ── 캠페인 입력 ──────────────────────────────────────────────
@dataclass
class CampaignInput:
    name: str
    category: str
    benefit_type: str       # config.BENEFITS 키
    discount: float         # 명목 할인율·혜택 비율 (0.10 = 10%), 체험행사는 0
    growth: float           # 예상 증가율: 정상가 환산 판매량 기준 (0.15 = 15%)
    marketing_cost: float   # 캠페인 광고비(억원) — 하한은 FIN 기본값
    weeks: float = 4        # 캠페인 기간(주, 1일 = 1/7주까지). growth는 '월 환산' 증가율, 혜택 비용은 캠페인 기간 매출에만 붙음

    @property
    def frac(self) -> float:
        """한 달 중 캠페인이 진행되는 비율 (4주 = 1)."""
        return min(max(float(self.weeks or 4), 1 / 7), 4) / 4

    @property
    def treatment(self):
        return BENEFITS.get(self.benefit_type, BENEFITS["공동판촉할인"])["처리"]


# ── 손익 계산 (numpy 배열도 받음) ─────────────────────────────────
def pnl_lines(B, g, m, d, c, A: Assumptions, benefit: str, fm=1.0, f=1.0):
    """캠페인 전/후 손익 각 줄(월). g: 월 환산 증가율, f: 한 달 중 캠페인 기간 비율(4주 = 1).
    캠페인 기간 매출 = B × (f + g), 나머지 기간 매출 = B × (1 − f). 할인·혜택 비용은 캠페인 기간 매출에만 붙음.
    fm: 비용계수(사용률·원가율) 배수 — 시뮬레이션용."""
    sp = BENEFITS[benefit]
    ns0 = B / A.vat
    prod0 = ns0 * m
    if sp["처리"] == "M/G조정":
        gross_c, gross_r = B * (f + g) * (1 - d), B * (1 - f)
        gross1 = gross_c + gross_r
        ns1 = gross1 / A.vat
        prod1 = (gross_r / A.vat) * m + (gross_c / A.vat) * applied_mg(m, d, A.dept_share)
        ded1 = 0.0 * ns1
    elif sp["처리"] == "마진인하":      # 가격은 그대로, 백화점 수수료만 d(%p) 인하 — 초과분이면 늘어난 매출에만
        gross1 = B * (1 + g)
        ns1 = gross1 / A.vat
        prod1 = ns1 * m - margin_cut_base(B, g, f, A) * d
        ded1 = 0.0 * ns1
    else:
        gross1 = B * (1 + g)
        ns1 = gross1 / A.vat
        prod1 = ns1 * m
        ded1 = (B * (f + g) / A.vat) * d * A.factors.get(benefit, sp["계수"]) * fm * sp["백화점부담"]
    adv0, adv1 = ns0 * A.adv_rate, ns1 * A.adv_rate + c
    fee0, fee1 = ns0 * A.fee_rate, ns1 * A.fee_rate
    dep1 = A.dep_month(benefit)
    sp0, sp1 = prod0, prod1 - ded1
    sga0, sga1 = adv0 + fee0, adv1 + fee1 + dep1
    return {"총매출": (B, gross1), "순매출": (ns0, ns1), "상품이익": (prod0, prod1), "매출차감액": (0.0, ded1),
            "매출이익": (sp0, sp1), "판매관리비": (sga0, sga1), "광고판촉비": (adv0, adv1), "지급수수료": (fee0, fee1),
            "감가상각비": (0.0, dep1), "영업이익": (sp0 - sga0, sp1 - sga1)}


def margin_cut_base(B, g, f, A: Assumptions):
    """마진 인하가 적용되는 순매출: 초과분이면 늘어난 매출만, 전체면 캠페인 기간 매출 전체."""
    return (B * (f + g) if A.cut_scope == "전체" else np.maximum(B * g, 0.0)) / A.vat


def promo_spend(B, g, m, d, c, A: Assumptions, benefit: str, f=1.0) -> dict:
    """백화점이 실제로 쓰는 판촉비(억원, 캠페인 1회) — 예산 한도와 비교.
    매출차감액(혜택 중 백화점 부담) + 공동판촉 할인 분담액(M/G 하락분) + 캠페인 광고비 + 체험행사 투자비(총액)."""
    L = pnl_lines(B, g, m, d, c, A, benefit, f=f)
    ded = float(L["매출차감액"][1])
    share = (float(B * (f + g) * (1 - d) / A.vat * (m - applied_mg(m, d, A.dept_share)))
             if BENEFITS[benefit]["처리"] == "M/G조정" else 0.0)
    inv = A.invest + BENEFITS[benefit].get("투자비", 0.0)
    out = {"매출차감액": ded, "공동판촉 분담액": share, "캠페인 광고비": float(c), "투자비(총액)": float(inv)}
    if BENEFITS[benefit]["처리"] == "마진인하":
        out["마진 인하분"] = float(margin_cut_base(B, g, f, A) * d)
    out["합계"] = sum(out.values())
    return out


def within_budget(spend: float, A: Assumptions) -> bool:
    return A.promo_budget is None or spend <= A.promo_budget + 1e-9


def carry_over(L, m, other_m, A: Assumptions):
    """다음 달 앞당김·타 상품군 잠식으로 잃는 영업이익(양수 = 손실)."""
    dns = np.maximum(L["순매출"][1] - L["순매출"][0], 0.0)
    unit = A.adv_rate + A.fee_rate
    return A.pull_forward * dns * (m - unit), A.cannibalization * dns * (other_m - unit)


def op_delta2(B, g, m, d, c, A, benefit, other_m, fm=1.0, f=1.0):
    """2개월(캠페인 월 + 다음 달) 증분 영업이익."""
    L = pnl_lines(B, g, m, d, c, A, benefit, fm, f)
    pf, can = carry_over(L, m, other_m, A)
    return (L["영업이익"][1] - L["영업이익"][0]) - pf - can


def growth_caps(benefit, d, rel_vol, A: Assumptions) -> dict:
    caps = {"일괄 상한": A.max_growth}
    if rel_vol and rel_vol > 0:
        caps[f"상품군 변동성 × {A.z_k:g}"] = rel_vol * A.z_k / 100
    sp = BENEFITS[benefit]
    if sp["처리"] == "투자형":
        caps["체험행사 기대 상한"] = A.exp_caps.get(benefit) or sp["기대증가율상한"]
    else:
        caps[f"반응계수 {A.response.get(benefit, sp['반응계수']):g} × 혜택률"] = A.response.get(benefit, sp["반응계수"]) * d
    return caps


def op_breakeven(B, m, d, c, A, benefit, other_m, f=1.0):
    """2개월 증분 영업이익 = 0 이 되는 '캠페인 기간' 판매 증가율 (증가율에 선형)."""
    a0, a1 = op_delta2(B, 0.0, m, d, c, A, benefit, other_m, f=f), op_delta2(B, f, m, d, c, A, benefit, other_m, f=f)
    slope = a1 - a0
    return -a0 / slope if slope > 0 else math.inf


def _bisect(f, lo, hi, n=60):
    if f(lo) * f(hi) > 0:
        return None
    for _ in range(n):
        mid = (lo + hi) / 2
        if f(lo) * f(mid) <= 0:
            hi = mid
        else:
            lo = mid
    return (lo + hi) / 2


def op_required_mg(B, g, d, c, A, benefit, other_m, fr=1.0):
    f = lambda m: op_delta2(B, g, m, d, c, A, benefit, other_m, f=fr)  # noqa: E731
    if f(0.01) >= 0:
        return 0.01
    return _bisect(f, 0.01, 0.95) or math.inf


PNL_ROWS = [("총매출", "총매출", ""), ("순매출", "순매출", "총매출 ÷ 1.1"),
            ("상품이익", "상품이익", "순매출 × M/G"), ("(−) 매출차감액", "매출차감액", "에누리·사은·포인트 백화점 부담분"),
            ("매출이익", "매출이익", "상품이익 − 매출차감액"), ("판매관리비", "판매관리비", ""),
            ("  광고판촉비", "광고판촉비", "순매출 × 3.3% + 캠페인 광고비"), ("  지급수수료", "지급수수료", "순매출 × 80% × 2%(카드수수료)"),
            ("  감가상각비", "감가상각비", "투자비 ÷ 5년"), ("영업이익", "영업이익", "매출이익 − 판매관리비")]


def _comments(L, camp, m, amg):
    inc = lambda k: L[k][1] - L[k][0]  # noqa: E731
    rate = lambda k: inc(k) / L[k][0] if L[k][0] else 0  # noqa: E731
    c = {"총매출": (f"판매량 +{camp.growth:.1%}{'(월 환산)' if camp.frac < 1 else ''}, 할인가 기준 {rate('총매출'):+.1%}" if camp.treatment == "M/G조정"
                  else f"매출 {rate('총매출'):+.1%}")}
    c["상품이익"] = (f"할인 차액 분담으로 M/G {m:.0%} → {amg:.1%}" if camp.treatment == "M/G조정" else
                  f"수수료(M/G) {m:.0%} → {amg:.0%} ({camp.discount * 100:g}%p 인하, 가격 할인 없음)" if camp.treatment == "마진인하"
                  else "M/G 동일, 매출 증가분만큼 증가")
    if L["매출차감액"][1] > 0:
        c["매출차감액"] = f"{camp.benefit_type} 비용 중 백화점 부담분"
    c["판매관리비"] = "매출 증가에 따른 광고판촉비·수수료 증가 + 캠페인 광고비" + (" + 체험존 감가상각" if camp.treatment == "투자형" else "")
    c["영업이익"] = "증가" if inc("영업이익") >= 0 else "감소"
    return c


def _conclusion(L, pf, can):
    inc = lambda k: L[k][1] - L[k][0]  # noqa: E731
    sp, sga, op = inc("매출이익"), inc("판매관리비"), inc("영업이익")
    op2 = op - pf - can
    tail = f" 다음 달 앞당김·잠식({-(pf + can):+.1f}억)까지 보면 2개월 영업이익 {op2:+.1f}억."
    if op >= 0:
        head = f"매출이익 증가({sp:+.1f}억)가 판매관리비 증가({sga:+.1f}억)보다 커 캠페인 월 영업이익은 ‘증가’({op:+.1f}억)."
    elif sp < 0:
        head = f"할인·혜택 부담으로 매출이익부터 줄고({sp:+.1f}억) 판매관리비도 늘어 캠페인 월 영업이익은 ‘감소’({op:+.1f}억)."
    else:
        head = f"매출이익은 늘었으나({sp:+.1f}억) 판매관리비 증가폭({sga:+.1f}억)이 더 커 캠페인 월 영업이익은 ‘감소’({op:+.1f}억)."
    return head + tail


def pnl_table(L: dict, comments: dict) -> pd.DataFrame:
    ns0, ns1 = L["순매출"]
    rows = []
    for label, key, basis in PNL_ROWS:
        a, b = float(L[key][0]), float(L[key][1])
        rows.append({"항목": label, "작성 기준": basis, "캠페인 전": a, "구성비(전)": a / ns0 if key != "총매출" else None,
                     "캠페인 후": b, "구성비(후)": b / ns1 if key != "총매출" else None, "증감액": b - a,
                     "증감율": (b - a) / abs(a) if abs(a) > 1e-9 else None, "비고": comments.get(key, "")})
    return pd.DataFrame(rows)


def evaluate(camp: CampaignInput, A: Assumptions, rel_volatility: float | None = None, simulate_runs: int | None = None,
             allowed: list[str] | None = None) -> dict:
    cat, bt = camp.category, camp.benefit_type
    B = A.base_for(cat)
    c = max(camp.marketing_cost, A.marketing_cost)     # ① 광고비 하한: 0억으로 비용을 지울 수 없음
    m = A.margins.get(cat, 0.2)
    om = A.other_margin(cat)
    g, fr = camp.growth, camp.frac
    gp = g / fr                                        # 캠페인 기간 증가율 (상한·손익분기와 비교하는 값)
    d = 0.0 if camp.treatment == "투자형" else camp.discount
    L = pnl_lines(B, g, m, d, c, A, bt, f=fr)
    amg = (float(applied_mg(m, d, A.dept_share)) if camp.treatment == "M/G조정" else
           m - d if camp.treatment == "마진인하" else m)
    pf, can = (float(x) for x in carry_over(L, m, om, A))
    net = float(L["영업이익"][1] - L["영업이익"][0])
    net2 = net - pf - can
    caps = growth_caps(bt, d, rel_volatility, A)
    sim = simulate(camp, A, rel_volatility, runs=simulate_runs)
    spend = promo_spend(B, g, m, d, c, A, bt, fr)

    summary = {
        "기준매출": B, "증분총매출": float(L["총매출"][1] - L["총매출"][0]), "증분영업이익": net, "앞당김": pf, "잠식": can, "증분영업이익_2개월": net2,
        "증분매출이익": float(L["매출이익"][1] - L["매출이익"][0]), "증분판관비": float(L["판매관리비"][1] - L["판매관리비"][0]),
        "증분상품이익": float(L["상품이익"][1] - L["상품이익"][0]), "매출차감액": float(L["매출차감액"][1]),
        "광고판촉비": float(L["광고판촉비"][1] - L["광고판촉비"][0]), "지급수수료": float(L["지급수수료"][1] - L["지급수수료"][0]),
        "감가상각비": float(L["감가상각비"][1]), "적용MG": amg,
        "상품이익률_전": L["상품이익"][0] / L["총매출"][0], "상품이익률_후": float(L["상품이익"][1] / L["총매출"][1]),
        "영업이익률_전": L["영업이익"][0] / L["순매출"][0], "영업이익률_후": float(L["영업이익"][1] / L["순매출"][1]),
        "손익분기증가율": op_breakeven(B, m, d, c, A, bt, om, fr), "필요MG": op_required_mg(B, g, d, c, A, bt, om, fr),
        "캠페인기간_주": camp.weeks, "기간증가율": gp,
        "증가율상한": min(caps.values()), "상한내역": caps, "처리": camp.treatment, "광고비": c,
        "흑자확률": sim["흑자확률"], "결론": _conclusion(L, pf, can),
        "판촉비": spend["합계"], "판촉비내역": spend, "판촉예산": A.promo_budget,
    }
    summary |= growth_view(summary, A)
    floor = A.profit_floor
    checks = [{"기준": "2개월 증분 영업이익 ≥ 0" if floor == 0 else f"2개월 증분 영업이익 ≥ −{-floor:g}억 (외형 확대 · 허용 손실)",
               "실제값": f"{net2:+.1f}억", "통과": net2 >= floor - 1e-9}]
    for name, cap in caps.items():
        checks.append({"기준": f"예상 증가율 ≤ {name}", "실제값": f"{gp:.1%} / 상한 {cap:.1%}", "통과": gp <= cap + 1e-9})
    if A.promo_budget is not None:
        checks.append({"기준": "판촉비 ≤ 판촉 예산", "실제값": f"{spend['합계']:.1f}억 / 예산 {A.promo_budget:.1f}억",
                       "통과": within_budget(spend["합계"], A)})
    verdict = "통과" if all(x["통과"] for x in checks) else "반려"
    fixes = recommend_fixes(camp, A, rel_volatility, allowed) if verdict == "반려" else []
    return {"campaign": asdict(camp) | {"마진율": m, "적용MG": amg, "처리": camp.treatment, "광고비": c},
            "verdict": verdict, "checks": checks, "fixes": fixes, "pnl": pnl_table(L, _comments(L, camp, m, amg)),
            "lines": L, "summary": summary, "sim": sim,
            "margin_adjust": margin_adjust_table(m, A.dept_share) if camp.treatment == "M/G조정" else None}


def growth_view(v: dict, A: Assumptions) -> dict:
    """외형(총매출) 관점: 점포 순증 총매출 = 증분 총매출 − 다음 달 앞당김 − 타 상품군 잠식(점포 전체로는 0)."""
    inc = float(v["증분총매출"])
    net = inc * (1 - A.pull_forward - A.cannibalization) if inc > 0 else inc
    return {"외형순증": net, "수수료매출변화": float(v["증분상품이익"]),
            "외형1억당이익": (v["증분영업이익_2개월"] / net) if net > 1e-9 else None}


# ── ⑥ 확률·민감도 ───────────────────────────────────────────
def simulate(camp: CampaignInput, A: Assumptions, rel_volatility=None, runs=None) -> dict:
    """증가율·M/G·비용계수(쿠폰 사용률·사은품 원가율)를 분포로 두고 2개월 증분 영업이익을 반복 계산."""
    S = SIMULATION
    n = runs or S["runs"]
    rng = np.random.default_rng(S["seed"])
    cat, bt = camp.category, camp.benefit_type
    B, m0, om = A.base_for(cat), A.margins.get(cat, 0.2), A.other_margin(cat)
    d = 0.0 if camp.treatment == "투자형" else camp.discount
    c = max(camp.marketing_cost, A.marketing_cost)
    g = rng.normal(camp.growth, max(abs(camp.growth) * S["growth_cv"], 0.005), n).clip(-0.05, None)
    m = rng.normal(m0, S["margin_sd"], n).clip(0.01, None)
    fm = rng.uniform(1 - S["factor_spread"], 1 + S["factor_spread"], n)
    p = op_delta2(B, g, m, d, c, A, bt, om, fm, camp.frac)
    return {"실행횟수": n, "흑자확률": float((p >= 0).mean()), "P5": float(np.percentile(p, 5)),
            "P50": float(np.percentile(p, 50)), "P95": float(np.percentile(p, 95)), "samples": p.tolist()}


def tornado(camp: CampaignInput, A: Assumptions) -> pd.DataFrame:
    """가정을 하나씩 ±20% 움직였을 때 2개월 증분 영업이익의 변화폭."""
    cat, bt = camp.category, camp.benefit_type
    B, m, om = A.base_for(cat), A.margins.get(cat, 0.2), A.other_margin(cat)
    d = 0.0 if camp.treatment == "투자형" else camp.discount
    c = max(camp.marketing_cost, A.marketing_cost)
    base = dict(B=B, g=camp.growth, m=m, d=d, c=c, fm=1.0)

    def run(A_=A, **kw):
        k = base | kw
        return float(op_delta2(k["B"], k["g"], k["m"], k["d"], k["c"], A_, bt, om, k["fm"], camp.frac))
    rows = []
    for lab, key in [("예상 증가율", "g"), ("M/G", "m"), ("혜택률", "d"), ("사용률·원가율", "fm"), ("캠페인 광고비", "c")]:
        rows.append({"가정": lab, "-20%": run(**{key: base[key] * 0.8}), "+20%": run(**{key: base[key] * 1.2})})
    for lab, attr in [("광고판촉비율", "adv_rate"), ("카드수수료율", "card_fee"), ("앞당김 비율", "pull_forward"),
                      ("잠식 비율", "cannibalization"), ("공동판촉 분담률", "dept_share")]:
        vals = [run(A_=Assumptions(**{**A.__dict__, attr: getattr(A, attr) * f})) for f in (0.8, 1.2)]
        rows.append({"가정": lab, "-20%": vals[0], "+20%": vals[1]})
    df = pd.DataFrame(rows)
    df["기준"] = run()
    df["변화폭"] = (df["+20%"] - df["-20%"]).abs()
    return df[df["변화폭"] > 1e-9].sort_values("변화폭").reset_index(drop=True)


# ── 반려 시 권장안: 통과하는 대안 탐색 ─────────────────────────────
def _weeks_options(camp: CampaignInput, A: Assumptions) -> list[float]:
    """예산이 있으면 현재 기간부터 1주까지 줄여 가며 탐색(예산 최우선), 없으면 현재 기간만."""
    w0 = min(max(float(camp.weeks or 4), 1 / 7), 4)
    return [w for w in range(int(w0), 0, -1)] if A.promo_budget is not None and w0 >= 1 else [w0]


def period_label(weeks: float) -> str:
    """캠페인 기간 표시: 4주는 생략, 정수 주는 'n주', 그 밖은 'n일 한정'."""
    if weeks is None or abs(weeks - 4) < 1e-9:
        return ""
    if abs(weeks - round(weeks)) < 1e-9:
        return f"{int(round(weeks))}주"
    return f"{max(int(round(weeks * 7)), 1)}일 한정"


def _candidates(camp: CampaignInput, A: Assumptions, rel_volatility, types: list[str], need_profit: bool, need_budget: bool) -> list[dict]:
    cat = camp.category
    B, m, om = A.base_for(cat), A.margins.get(cat, 0.2), A.other_margin(cat)
    c = max(camp.marketing_cost, A.marketing_cost)
    grid = np.round(np.arange(A.discount_min, A.discount_max + 1e-9, 0.005), 4)
    cut_grid = np.round(np.arange(MARGIN_CUT_GRID[0], MARGIN_CUT_GRID[1] + 1e-9, 0.005), 4)
    out = []

    def add(bt, d, w, cap, gp):
        fr = w / 4
        L = pnl_lines(B, gp * fr, m, d, c, A, bt, f=fr)
        pf, can = carry_over(L, m, om, A)
        p = float(L["영업이익"][1] - L["영업이익"][0] - pf - can)
        spend = promo_spend(B, gp * fr, m, d, c, A, bt, fr)["합계"]
        if need_profit and p < A.profit_floor - 1e-9:
            return
        if need_budget and not within_budget(spend, A):
            return
        inc = float(L["총매출"][1] - L["총매출"][0])
        out.append({"혜택유형": bt, "할인율": float(d), "증가율": gp, "상한": cap, "기간": w, "영업이익_2개월": p,
                    "판촉비": spend, "손익분기": op_breakeven(B, m, d, c, A, bt, om, fr),
                    "외형순증": inc * (1 - A.pull_forward - A.cannibalization) if inc > 0 else inc})

    for bt in types:
        tr = BENEFITS[bt]["처리"]
        for d in ([0.0] if tr == "투자형" else cut_grid if tr == "마진인하" else grid):
            cap = min(growth_caps(bt, d, rel_volatility, A).values())
            gp = round(cap * A.safety_buffer, 4)              # 캠페인 기간 증가율(상한 × 90%)
            if gp <= 0:
                continue
            for w in _weeks_options(camp, A):
                add(bt, d, w, cap, gp)
            # 예산이 빠듯하면: 예산에 딱 맞춘 한정 운영(며칠·선착순) — 판촉비는 기간에 정비례 + 고정비(광고비·투자비)
            if A.promo_budget is not None and BENEFITS[bt]["처리"] != "투자형":
                fixed = promo_spend(B, 0.0, m, d, c, A, bt, 0.0)["합계"]
                per = promo_spend(B, gp, m, d, c, A, bt, 1.0)["합계"] - fixed
                if per > 0:
                    w_fit = 4 * (A.promo_budget - fixed) / per
                    w_fit = math.floor(w_fit * 7) / 7                 # 일 단위로 내림
                    w_max = min(_weeks_options(camp, A)) if _weeks_options(camp, A) else 4
                    if 1 / 7 - 1e-9 <= w_fit < w_max - 1e-9:
                        add(bt, d, w_fit, cap, gp)
    return out


def best_alternative(camp: CampaignInput, A: Assumptions, rel_volatility=None, allowed: list[str] | None = None) -> dict | None:
    """같은 혜택 유형 → 다른 할인형 혜택 → 체험행사(비할인형) 순으로, 허용 상한 × 90% 증가율에서 2개월 영업이익이 가장 큰 승인안.
    allowed가 있으면 그 혜택 유형 안에서만, 판촉 예산이 있으면 예산 안에서만(필요하면 캠페인 기간을 줄여서) 찾음."""
    ok = set(allowed) if allowed else set(CORE_BENEFITS)
    tiers = [[camp.benefit_type] if camp.benefit_type in ok else [],
             [k for k, v in BENEFITS.items() if k != camp.benefit_type and v["처리"] != "투자형" and k in ok],
             [k for k, v in BENEFITS.items() if v["처리"] == "투자형" and k != camp.benefit_type and k in ok]]
    if A.promo_budget is not None or A.objective == "외형":   # 예산·외형 목표면 혜택 순서보다 목표 우선
        tiers = [[t for tier in tiers for t in tier]]
    key = ((lambda x: (x["외형순증"], x["영업이익_2개월"])) if A.objective == "외형"     # 외형: 허용 손실 안에서 점포 순증 총매출 최대
           else (lambda x: (x["영업이익_2개월"], x["기간"])))
    for tier in tiers:
        found = _candidates(camp, A, rel_volatility, tier, need_profit=True, need_budget=True) if tier else []
        if found:
            return max(found, key=key)
    return None


def _alt_label(alt: dict) -> str:
    tr = BENEFITS[alt["혜택유형"]]["처리"]
    base = (f"{alt['혜택유형']}(할인 없음)" if tr == "투자형" else f"마진 인하 {alt['할인율'] * 100:g}%p" if tr == "마진인하"
            else f"{alt['혜택유형']} {alt['할인율']:.1%}")
    pl = period_label(alt.get("기간", 4))
    return base + (f" {pl}" if pl else "")


def least_loss(camp: CampaignInput, A: Assumptions, rel_volatility=None, allowed: list[str] | None = None,
               in_budget: bool = True) -> dict | None:
    """승인안이 없을 때: 허용 혜택·증가율 상한(·판촉 예산) 안에서 2개월 결과가 가장 나은(손실이 가장 적은) 안."""
    cands = _candidates(camp, A, rel_volatility, list(allowed or CORE_BENEFITS), need_profit=False, need_budget=in_budget)
    return max(cands, key=lambda x: (x["영업이익_2개월"], x["기간"])) if cands else None


def _need_budget(camp: CampaignInput, A: Assumptions, alt: dict) -> float:
    B_, m_ = A.base_for(camp.category), A.margins.get(camp.category, 0.2)
    fr = alt.get("기간", 4) / 4
    return promo_spend(B_, alt["증가율"] * fr, m_, alt["할인율"], max(camp.marketing_cost, A.marketing_cost), A, alt["혜택유형"], fr)["합계"]


def recommend_fixes(camp: CampaignInput, A: Assumptions, rel_volatility=None, allowed: list[str] | None = None) -> list[dict]:
    caps = growth_caps(camp.benefit_type, camp.discount, rel_volatility, A)
    gp_now = camp.growth / camp.frac
    over = [f"{k} {v:.1%}" for k, v in caps.items() if gp_now > v + 1e-9]
    alt = best_alternative(camp, A, rel_volatility, allowed)
    if alt is None:
        # ① 허용 혜택 밖에 예산 안 승인안이 있으면 → 조건부 승인(담당자가 혜택 허용 여부만 결정)
        pool = list(BENEFITS) if A.objective == "외형" else CORE_BENEFITS
        if allowed and not set(pool) <= set(allowed):
            outside = best_alternative(camp, A, rel_volatility, [k for k in pool if k not in allowed])
            if outside is not None:
                return [{"칸": "혜택 유형(허용 범위 밖)", "현재값": camp.benefit_type, "권장값": outside["혜택유형"],
                         "이유": f"현재 허용한 혜택으로는 승인안 없음. {_alt_label(outside)} 허용 시 승인 가능 "
                                 f"(증가율 {outside['증가율']:.1%}에서 2개월 {outside['영업이익_2개월']:+.1f}억"
                                 + (f", 판촉비 {outside['판촉비']:.1f}억 · 예산 안" if A.promo_budget is not None else "") + ")"}]
        # ② 예산 최우선: 조건 안 승인안이 없으면 '예산 안 최선안'을 제시하고 보류
        ll = least_loss(camp, A, rel_volatility, allowed, in_budget=True)
        bud = f"판촉 예산 {A.promo_budget:g}억" if A.promo_budget is not None else "현재 조건"
        if ll is not None:
            be = "∞" if not math.isfinite(ll["손익분기"]) else f"{ll['손익분기']:.1%}"
            why = (f"{bud} 안에 승인안 없음. 예산 안 최선안: {_alt_label(ll)} — 예상 증가율 {ll['증가율']:.1%}에서 "
                   f"2개월 {ll['영업이익_2개월']:+.1f}억, 판촉비 {ll['판촉비']:.1f}억. 손익분기 매출증가율 {be} · 증가율 상한 {ll['상한']:.1%}.")
            if math.isfinite(ll["손익분기"]) and ll["손익분기"] <= ll["상한"]:
                why += " 반응이 예상보다 조금만 좋으면 흑자 가능 → 이 안으로 소규모 시범 운영 후 실적으로 재판단 권장."
            else:
                why += " 상한까지 팔려도 본전 불가 → 이번 예산으로는 보류하고 시기·대상 변경 또는 다른 상품군 검토 권장."
        else:
            allc = _candidates(camp, A, rel_volatility, list(allowed or CORE_BENEFITS), need_profit=False, need_budget=False)
            B_, m_ = A.base_for(camp.category), A.margins.get(camp.category, 0.2)
            for x in allc:                   # 하루(1/7주)만 해도 드는 판촉비 — 실제 최소 금액
                if BENEFITS[x["혜택유형"]]["처리"] != "투자형":
                    x["판촉비"] = promo_spend(B_, x["증가율"] / 28, m_, x["할인율"], max(camp.marketing_cost, A.marketing_cost),
                                            A, x["혜택유형"], 1 / 28)["합계"]
                    x["기간"] = 1 / 7
            mn = min(allc, key=lambda x: x["판촉비"]) if allc else None
            why = (f"{bud} 안에서는 실행 가능한 안이 없음. 가장 적게 드는 안({_alt_label(mn)})도 판촉비 {mn['판촉비']:.1f}억 필요."
                   if mn else f"{bud} 안에서는 실행 가능한 안이 없음.")
        if A.promo_budget is not None:       # 참고: 예산을 늘리면 되는 경우 (결정은 예산 담당자)
            alt_b = best_alternative(camp, replace(A, promo_budget=None), rel_volatility, allowed)
            if alt_b is not None:
                why += f" (참고: 예산 {math.ceil(_need_budget(camp, A, alt_b)):g}억이면 {_alt_label(alt_b)}로 승인 가능)"
        return [{"칸": "캠페인 유형", "현재값": camp.benefit_type, "권장값": "캠페인 보류", "이유": why, "예산내최선안": ll}]
    B_, m_ = A.base_for(camp.category), A.margins.get(camp.category, 0.2)
    sp_now = promo_spend(B_, camp.growth, m_, 0.0 if camp.treatment == "투자형" else camp.discount,
                         max(camp.marketing_cost, A.marketing_cost), A, camp.benefit_type, camp.frac)["합계"]
    why = (f"예상 증가율이 상한({', '.join(over)})을 넘음. " if over else "2개월 영업이익이 감소. ")
    if not within_budget(sp_now, A):
        why = f"판촉비 {sp_now:.1f}억이 예산 {A.promo_budget:.1f}억 초과. " + why
    why += f"허용 상한의 90% 증가율에서 2개월 영업이익 {alt['영업이익_2개월']:+.1f}억이 되는 안"
    if A.objective == "외형":
        why += f"(외형 확대 기준: 허용 손실 {A.loss_limit:g}억 안에서 점포 순증 총매출 +{alt['외형순증']:,.0f}억으로 최대)"
    if A.promo_budget is not None:
        why += f"(판촉비 {alt['판촉비']:.1f}억 · 예산 안)"
    fixes = []
    if alt["혜택유형"] != camp.benefit_type:
        fixes.append({"칸": "혜택 유형", "현재값": camp.benefit_type, "권장값": alt["혜택유형"],
                      "이유": f"{camp.benefit_type}(으)로는 정책 범위·증가율 상한" + (" · 판촉 예산" if A.promo_budget is not None else "")
                              + f" 안에서 승인 가능한 안이 없음. {alt['혜택유형']}({BENEFITS[alt['혜택유형']]['설명']})로 전환"})
    if abs(alt["할인율"] - camp.discount) > 1e-9:
        fixes.append({"칸": "할인율·혜택 비율", "현재값": camp.discount, "권장값": alt["할인율"], "이유": why})
    if abs(alt.get("기간", camp.weeks) - camp.weeks) > 1e-9:
        fixes.append({"칸": "캠페인 기간", "현재값": f"{camp.weeks:g}주", "권장값": alt["기간"],
                      "이유": f"판촉 예산 안에 맞추려면 기간을 {period_label(alt['기간']) or '4주'}로 단축 (혜택 비용은 캠페인 기간 매출에만 발생)"})
    if abs(alt["증가율"] - gp_now) > 1e-9:
        fixes.append({"칸": "예상 매출 증가율", "현재값": gp_now, "권장값": alt["증가율"],
                      "이유": "반응계수·상품군 변동성으로 정한 상한의 90%로 보수 조정 (캠페인 기간 기준)"})
    return fixes


def allocate_budget(targets: list[tuple[str, float | None]], A: Assumptions, allowed: list[str] | None = None,
                    weeks: int = 4) -> dict:
    """전체 판촉 예산(A.promo_budget)을 상품군들에 배분 — 2개월 증분 영업이익 합계가 최대가 되는 조합.
    각 상품군의 후보 = 예산 안·이익 ≥ 0 승인안(혜택·혜택률·기간), 또는 배정 없음(보류). 후보는 (판촉비, 이익) 파레토만 남김."""
    import itertools
    total = A.promo_budget
    opts = []
    for cat, vol in targets:
        probe = CampaignInput("배분", cat, (allowed or CORE_BENEFITS)[0], 0.0, 0.0, A.marketing_cost, weeks=weeks)
        obj = "외형순증" if A.objective == "외형" else "영업이익_2개월"          # 외형 목표면 점포 순증 총매출 합계 최대
        cands = sorted(_candidates(probe, A, vol, list(allowed or CORE_BENEFITS), need_profit=True, need_budget=True),
                       key=lambda x: (x["판촉비"], -x[obj]))
        front, best = [], -math.inf
        for x in cands:                       # 판촉비가 늘 때 목표값도 늘어나는 후보만
            if x[obj] > best + 1e-9:
                front.append(x)
                best = x[obj]
        opts.append([None] + front[-12:])
    best_combo, best_val = None, (-math.inf, 0.0)
    for combo in itertools.product(*opts):
        spend = sum(x["판촉비"] for x in combo if x)
        if spend > total + 1e-9:
            continue
        val = (sum(x[obj] for x in combo if x), -spend)
        if best_combo is None or val > best_val:
            best_combo, best_val = combo, val
    alloc = {cat: (x["판촉비"] if x else 0.0) for (cat, _), x in zip(targets, best_combo or [None] * len(targets))}
    return {"전체": total, "배정": alloc, "합계": sum(alloc.values()), "선택": {cat: x for (cat, _), x in zip(targets, best_combo or [])}}


def _p(x):
    return "∞" if not math.isfinite(x) else f"{x:.1%}"


def summarize_for_llm(ev: dict) -> dict:
    s = {k: (round(v, 4) if isinstance(v, float) and math.isfinite(v) else v) for k, v in ev["summary"].items() if k != "상한내역"}
    s["상한내역"] = {k: round(v, 4) for k, v in ev["summary"]["상한내역"].items()}
    return {"캠페인": ev["campaign"], "판정": ev["verdict"], "기준": ev["checks"], "권장수정": ev["fixes"], "요약": s,
            "전후손익_억원": [{"항목": r["항목"].strip(), "전": round(r["캠페인 전"], 3), "후": round(r["캠페인 후"], 3),
                          "증감액": round(r["증감액"], 3), "비고": r["비고"]} for r in ev["pnl"].to_dict("records")]}


def pnl_bridge(ev: dict) -> list[tuple[str, float]]:
    v = ev["summary"]
    steps = [("상품이익\n증감", v["증분상품이익"]), ("매출차감액", -v["매출차감액"]), ("광고판촉비", -v["광고판촉비"]),
             ("지급수수료", -v["지급수수료"]), ("감가상각비", -v["감가상각비"]), ("다음 달\n앞당김", -v["앞당김"]), ("타 상품군\n잠식", -v["잠식"])]
    return [(k, float(x)) for k, x in steps if abs(x) > 1e-9] + [("2개월\n영업이익", float(v["증분영업이익_2개월"]))]


def assumption_register(A: Assumptions) -> pd.DataFrame:
    m = A.margins
    rows = [
        ("M/G — 잡화·의류 / 아동스포츠 / 가정용품·식품 / 해외유명", f"{m['잡화']:.0%} / {m['아동스포츠']:.0%} / {m['가정용품']:.0%} / {m['해외유명브랜드']:.0%}",
         "공정위 백화점 실질수수료율(19.1%, 2024) 상품군별 수준", "공개 자료"),
        ("기준 총매출", f"3사 월 {A.store_monthly:,.0f}억 × 상품군 비중", "3사 57개 점포 2025 상반기 매출 17조 6,215억(언론 집계) × 2 ÷ 12", "공개 자료"),
        ("순매출", f"총매출 ÷ {A.vat}", "VAT 제외", "회계 기준"),
        ("공동판촉 분담률", f"{A.dept_share:.0%}", "대규모유통업법: 판촉비 납품업체 부담 50% 이하 → 적용 M/G로 조정", "법규"),
        ("광고판촉비", f"순매출 × {A.adv_rate:.1%} + 캠페인 광고비 {A.marketing_cost:g}억(하한, 마케팅팀 변경 불가)", "점포 광고판촉비 비율", "팀 가정"),
        ("지급수수료", f"순매출 × {A.card_ratio:.0%} × {A.card_fee:.0%}", "카드 결제 비중 × 카드수수료율", "팀 가정"),
        ("앞당김 · 잠식", f"증분 순매출의 {A.pull_forward:.0%} · {A.cannibalization:.0%}", "다음 달 수요 감소 · 타 상품군 매출 이동", "팀 가정"),
        ("증가율 상한", f"일괄 {A.max_growth:.0%}, 상품군 상대변동성 × {A.z_k:g}, 반응계수 × 혜택률", "부풀린 기대치 방지", "팀 가정"),
    ]
    for k, v in BENEFITS.items():
        r = A.response.get(k, v["반응계수"])
        rows.append((f"혜택 — {k}", v["설명"], ("반응계수 " + (f"{r:g}" if r is not None else "—") +
                     (f" (기본 {v['반응계수']:g}, 실적 보정)" if v["반응계수"] is not None and r != v["반응계수"] else "")),
                     "팀 가정"))
    return pd.DataFrame(rows, columns=["가정", "값", "근거", "출처 유형"])
