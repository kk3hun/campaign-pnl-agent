"""마케팅 설정(담당자 입력). 기본값이면 기존 동작과 완전히 같음.
마케팅팀 에이전트(②)는 이 범위 안에서만 제안하고, 재무팀 대안 탐색(③)도 허용 혜택 안에서만 찾음."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field

from config import BENEFITS, CORE_BENEFITS, FIN, GROWTH_GOAL, LOSS_LIMIT_DEFAULT, MKT_DEFAULTS, MKT_GOAL_CAUSE


FIELD_NAMES = {"goal": "캠페인 목표", "target_growth": "목표 매출 신장률(%)", "ages": "타깃 연령대", "grades": "타깃 고객 등급",
               "gender": "성별", "start_month": "캠페인 시작 월", "season": "연계 시즌·이슈", "weeks": "캠페인 기간(주)",
               "channels": "사용할 수 있는 채널", "allowed_benefits": "쓸 수 있는 혜택 유형", "partner_share": "협력사 협의 분담률",
               "promo_budget": "판촉 예산 · 전체 합계(억원)", "brands": "참여 브랜드·연계 MD", "must_words": "꼭 넣을 말", "banned_words": "쓰지 말 말", "ad_budget": "확정 광고비(억원)",
               "prev_promo": "전년 동월 사은·에누리 실적(억원)",
               "loss_limit": "허용 손실(억원, 외형 확대)", "cut_scope": "마진 인하 적용 범위"}


def _words(s: str) -> list[str]:
    return [w.strip() for w in str(s or "").replace("，", ",").split(",") if w.strip()]


@dataclass
class MarketingBrief:
    goal: str = "AI에게 맡김"
    target_growth: float = 0.0          # 목표 매출 신장률(%), 0이면 미설정
    ages: list[str] = field(default_factory=list)
    grades: list[str] = field(default_factory=list)
    gender: str = "전체"
    start_month: str = ""               # 비우면 '데이터 다음 달'(기본)
    season: str = "없음"
    weeks: int = 4
    channels: list[str] = field(default_factory=lambda: list(MKT_DEFAULTS["channels"]))
    allowed_benefits: list[str] = field(default_factory=lambda: list(CORE_BENEFITS))
    partner_share: float | None = None  # 협력사와 협의된 분담률(있을 때만)
    promo_budget: float | None = None   # 판촉 예산 한도(억원) — 분석 대상 상품군 전체 합계. 없으면 제한 없음
    brands: str = ""
    must_words: str = ""
    banned_words: str = ""
    ad_budget: float = FIN["marketing_cost"]
    loss_limit: float = LOSS_LIMIT_DEFAULT  # 외형 확대 목표: 상품군별 허용 손실(억원, 2개월)
    cut_scope: str = "초과분"           # 마진 인하 적용 범위: 초과분 | 전체
    prev_promo: float | None = None     # 전년 동월 사은·에누리 비용 실적(억원, 당사 부담) — 있으면 전년 대비 증감 표시

    def __post_init__(self):
        self.allowed_benefits = [b for b in BENEFITS if b in (self.allowed_benefits or CORE_BENEFITS)] or list(CORE_BENEFITS)
        self.weeks = int(min(max(self.weeks or 4, 1), 4))

    # ── 상태 ──
    def changed(self) -> dict:
        """기본값과 다른 항목만 (화면 칩·보고서 요약용). start_month는 기본 다음 달이라 비교에서 뺌."""
        base = MarketingBrief()
        out = {}
        for k, v in asdict(self).items():
            if k == "start_month":
                continue
            if k == "allowed_benefits" and set(v) == set(CORE_BENEFITS):
                continue
            if k in ("loss_limit", "cut_scope") and self.goal != GROWTH_GOAL:
                continue
            if v != getattr(base, k):
                out[k] = v
        return out

    def is_default(self) -> bool:
        return not self.changed()

    @property
    def must(self) -> list[str]:
        return _words(self.must_words)

    @property
    def banned(self) -> list[str]:
        return _words(self.banned_words)

    @property
    def growth_mode(self) -> bool:
        """외형 확대(총매출 순위) 목표인지."""
        return self.goal == GROWTH_GOAL

    @property
    def goal_cause(self) -> str | None:
        return MKT_GOAL_CAUSE.get(self.goal)

    @property
    def growth_factor(self) -> float:
        """마케터의 기대 증가율(행사 기간 기준)을 월 기준으로 바꾸는 배수. 4주면 1."""
        return self.weeks / 4

    def to_prompt(self) -> dict:
        """Claude에 넘길 설정 — 미설정 항목은 뺌."""
        p = {}
        if self.goal != "AI에게 맡김":
            p["캠페인 목표"] = self.goal
        if self.target_growth:
            p["목표 매출 신장률(%)"] = self.target_growth
        if self.ages:
            p["타깃 연령대"] = self.ages
        if self.grades:
            p["타깃 고객 등급"] = self.grades
        if self.gender != "전체":
            p["성별"] = self.gender
        if self.start_month:
            p["캠페인 시작 월"] = self.start_month
        if self.season not in ("없음", ""):
            p["연계 시즌·이슈"] = self.season
        p["캠페인 기간"] = f"{self.weeks}주 (예상 증가율은 캠페인 월 전체 기준으로 낼 것)"
        p["사용할 수 있는 채널"] = self.channels
        p["쓸 수 있는 혜택 유형"] = self.allowed_benefits
        if self.brands:
            p["참여 브랜드·연계 MD"] = self.brands
        if self.must:
            p["꼭 넣을 말"] = self.must
        if self.banned:
            p["쓰지 말 말"] = self.banned
        p["확정 광고비(억원)"] = self.ad_budget
        if self.promo_budget is not None:
            p["판촉 예산 한도(억원)"] = (f"전체 {self.promo_budget:g} — 상품군별 배정은 시스템이 정함. 이 상품군의 배정액 안에서 "
                                   "판촉비(매출차감액 + 공동판촉 분담액 + 광고비 + 체험행사 투자비)가 들어오는 안만 제출")
        if self.growth_mode:
            p["판정 기준(외형 확대)"] = (f"2개월 증분 영업이익 ≥ −{self.loss_limit:g}억(허용 손실) 안에서 점포 순증 총매출 최대. "
                                   f"'마진인하' 혜택 사용 가능 — 할인율 칸 = 수수료 인하폭(%p, 1~5), 가격 할인 없음, "
                                   f"적용 범위 {self.cut_scope}")
        return p

    def labels(self) -> list[str]:
        """화면 칩용 짧은 라벨."""
        c, out = self.changed(), []
        names = {"goal": "목표", "target_growth": "목표 신장", "ages": "연령", "grades": "등급", "gender": "성별", "season": "시즌",
                 "weeks": "기간", "channels": "채널", "allowed_benefits": "혜택", "partner_share": "협력사 분담", "brands": "브랜드",
                 "must_words": "꼭 넣을 말", "banned_words": "금지어", "ad_budget": "광고비", "promo_budget": "판촉 예산", "prev_promo": "전년 사은·에누리",
                 "loss_limit": "허용 손실", "cut_scope": "마진 인하 범위"}
        for k, v in c.items():
            if k == "target_growth":
                v = f"{v:g}%"
            elif k == "weeks":
                v = f"{v}주"
            elif k == "partner_share":
                v = f"{v:.0%}"
            elif k in ("ad_budget", "promo_budget", "prev_promo", "loss_limit"):
                v = f"{v:g}억"
            elif isinstance(v, list):
                v = "·".join(v)
            out.append(f"{names.get(k, k)} {v}")
        return out
