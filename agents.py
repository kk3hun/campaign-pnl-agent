"""세 에이전트와 반려 루프.

    ① 영업전략팀 에이전트   : diagnosis.py 계산 결과 → 진단 코멘트(2~3줄)
    ② 마케팅팀 에이전트 : 진단 결과(+반려 피드백) → STP·가설 페르소나·캠페인안·문구
                        Claude 모드에서는 손익 엔진을 '도구'로 직접 돌려 보고(simulate_campaign) 가장 나은 안을 제출(submit_campaign)
    ③ 재무팀 에이전트    : finance.py 캠페인 전후 손익 비교 → 통과/반려 사유 문장
                        (판정은 코드가 다시 계산. AI가 숫자를 바꾸거나 판정을 뒤집을 수 없음)

입력 규칙(마케터가 숫자로 통과를 만들어 내지 못하게 코드에서 강제):
    - 캠페인 광고비는 상품군 규모·기간으로 자동 계산하거나 담당자 확정값 사용(0억으로 비용을 지울 수 없음)
    - 할인율은 정책 범위 3~10%
    - 재제안 시 예상 증가율은 직전 안보다 올릴 수 없음
    - 알림 문구는 90자 이내(넘으면 다시 쓰게 하고, 그래도 넘으면 잘라 냄)

ANTHROPIC_API_KEY가 있으면 Claude로, 없으면 규칙 기반으로 같은 형식을 만듦.
Claude 호출은 지수 백오프로 2회 재시도하고, 그래도 실패하면 그 단계만 규칙 기반으로 대체(로그에 '대체됨').
"""
from __future__ import annotations

import json
import os
import re
import time
from dataclasses import asdict, replace
from typing import Callable, Literal

from pydantic import BaseModel, Field, ValidationError

from brief import MarketingBrief
from wording import benefit_label, eok
from config import BENEFITS, COMPANIES, DEFAULT_COMPANY, EFFORT, FIN, MODEL
from diagnosis import Diagnosis
from config import FIN as _FIN
from finance import (Assumptions, CampaignInput, ad_cost, allocate_budget, evaluate, growth_caps, period_label, summarize_for_llm,
                     tipping_text)

BenefitType = Literal["공동판촉할인", "에누리쿠폰", "카드청구할인", "사은행사", "포인트"]
COPY_MAX = FIN["copy_max_len"]


# ── 에이전트 사이에 주고받는 형식 ─────────────────────────────
class DiagComment(BaseModel):
    상품군: str
    진단코멘트: str = Field(description="2~3문장. 숫자는 입력값만 인용")


class DiagOutput(BaseModel):
    전체요약: str
    코멘트: list[DiagComment]


class Persona(BaseModel):
    이름: str
    나이: int
    직업: str
    쇼핑습관: str
    안사는이유: str
    반응할혜택: str


class STP(BaseModel):
    세분화: str = Field(description="연령대·고객 등급(우수/일반)·방문 목적·구매 빈도 축으로")
    타깃: str = Field(description="세분화 축 중 이 상품군에 맞는 세그먼트 하나")
    포지셔닝: str
    타깃이유: str = Field(default="", description="왜 그 세그먼트를 골랐는지 한 줄")


class Campaign(BaseModel):
    캠페인명: str
    대상상품군: str
    진단원인: Literal["구매건수", "구매단가"]
    캠페인방향: str = Field(description="건수 문제면 방문 유도, 단가 문제면 객단가 상승")
    stp: STP
    가설페르소나: Persona
    혜택유형: BenefitType
    혜택내용: str = Field(default="", description="고객이 실제로 받는 혜택을 한 줄로(예: 50만 원 이상 구매 시 3만 원 상품권)")
    할인율_퍼센트: float = Field(description="명목 할인율·혜택 비율(%), 3~10. 사은품·포인트도 매출 대비 비용률로 환산")
    예상매출증가율_퍼센트: float = Field(description="캠페인을 안 했을 때 대비 판매량 증가율(%)")
    마케팅비용_억원: float = Field(description="캠페인 광고비. 코드가 상품군 규모·기간 기준으로 정함")
    기간: str
    채널: str
    문구: str = Field(description="알림톡·앱 푸시 문구, 90자 이내, 백화점다운 톤")
    근거: str = Field(default="", description="이 안을 고른 이유 1~2문장(진단 원인·simulate_campaign 결과 인용)")
    수정내역: str = Field(default="", description="재제안이면 무엇을 왜 바꿨는지 한 줄")
    진단과의차이: str = Field(default="", description="담당자 목표가 진단 원인과 다를 때 한 문장. 같으면 빈칸")
    기간_주: float = Field(default=0, description="캠페인 기간(주, 1~4, 하루 = 1/7). 0이면 마케팅 설정의 기간. 예산에 맞추려면 줄일 수 있음")


class CFOOutput(BaseModel):
    판정사유: str = Field(description="재무팀 시각으로 3~4문장. 엔진 판정을 그대로 따름")
    마케터에게: str = Field(description="반려면 고칠 칸과 이유, 통과면 실행 시 주의점")


# ── Claude 호출 (재시도·사용량 기록) ──────────────────────────────
def _get_api_key() -> str | None:
    key = os.environ.get("ANTHROPIC_API_KEY")
    if key:
        return key
    try:
        import streamlit as st
        return st.secrets.get("ANTHROPIC_API_KEY")
    except Exception:
        return None


# 도구 input_schema의 속성 이름은 API 규칙상 영문·숫자·_.- 만 허용 → 한글 필드는 영문 키로 보내고 받을 때 되돌림
TOOL_KEYS = {"캠페인명": "campaign_name", "대상상품군": "category", "진단원인": "diagnosed_cause", "캠페인방향": "direction",
             "stp": "stp", "가설페르소나": "persona", "혜택유형": "benefit_type", "할인율_퍼센트": "discount_pct",
             "예상매출증가율_퍼센트": "expected_growth_pct", "마케팅비용_억원": "marketing_cost_eok", "기간": "period",
             "채널": "channel", "문구": "copy", "수정내역": "revision_note", "진단과의차이": "gap_note", "기간_주": "weeks",
             "세분화": "segmentation", "타깃": "target", "포지셔닝": "positioning", "이름": "name", "나이": "age", "직업": "job",
             "쇼핑습관": "shopping_habit", "안사는이유": "reason_not_buying", "반응할혜택": "responsive_benefit",
             "타깃이유": "target_reason", "혜택내용": "benefit_detail", "근거": "rationale"}
_TOOL_KEYS_BACK = {v: k for k, v in TOOL_KEYS.items()}


def tool_schema(schema: dict) -> dict:
    """JSON 스키마의 한글 속성 이름을 영문 키로 바꿈(설명 앞에 한글 항목명을 붙여 의미 유지)."""
    if isinstance(schema, list):
        return [tool_schema(x) for x in schema]
    if not isinstance(schema, dict):
        return schema
    out = {}
    for k, v in schema.items():
        if k == "properties" and isinstance(v, dict):
            props = {}
            for name, sub in v.items():
                en = TOOL_KEYS.get(name, name)
                sub = tool_schema(sub)
                if en != name and isinstance(sub, dict):
                    sub = {**sub, "description": f"{name}" + (f". {sub['description']}" if sub.get("description") else "")}
                    sub.pop("title", None)
                props[en] = sub
            out[k] = props
        elif k == "required" and isinstance(v, list):
            out[k] = [TOOL_KEYS.get(x, x) for x in v]
        else:
            out[k] = tool_schema(v)
    return out


def from_tool_input(x):
    """도구 입력의 영문 키를 한글 필드 이름으로 되돌림(한글 키는 그대로)."""
    if isinstance(x, dict):
        return {_TOOL_KEYS_BACK.get(k, k): from_tool_input(v) for k, v in x.items()}
    if isinstance(x, list):
        return [from_tool_input(v) for v in x]
    return x


class LLM:
    def __init__(self, api_key: str | None = None, model: str = MODEL, client=None, retries: int = 2, backoff: float = 1.0):
        if client is None:
            import anthropic
            client = anthropic.Anthropic(api_key=api_key, max_retries=0)   # 재시도는 아래에서 직접
        self.client, self.model, self.retries, self.backoff = client, model, retries, backoff
        self.calls: list[dict] = []

    def _with_retry(self, stage: str, fn: Callable):
        last = None
        for attempt in range(self.retries + 1):
            t0 = time.time()
            try:
                resp = fn()
                u = getattr(resp, "usage", None)
                self.calls.append({"단계": stage, "시도": attempt + 1, "초": round(time.time() - t0, 2),
                                   "입력토큰": getattr(u, "input_tokens", None), "출력토큰": getattr(u, "output_tokens", None), "결과": "성공"})
                return resp
            except Exception as e:  # noqa: BLE001
                last = e
                self.calls.append({"단계": stage, "시도": attempt + 1, "초": round(time.time() - t0, 2),
                                   "입력토큰": None, "출력토큰": None, "결과": f"실패: {type(e).__name__}"})
                if attempt < self.retries:
                    time.sleep(self.backoff * (2 ** attempt))
        raise last

    def ask(self, stage: str, system: str, user: str, schema: type[BaseModel]) -> BaseModel:
        def call():
            return self.client.messages.parse(model=self.model, max_tokens=8000, system=system,
                                              messages=[{"role": "user", "content": user}],
                                              output_format=schema, output_config={"effort": EFFORT})
        resp = self._with_retry(stage, call)
        if resp.parsed_output is None:
            raise RuntimeError(f"구조화 출력 실패 (stop_reason={resp.stop_reason})")
        return resp.parsed_output

    def propose_with_tools(self, system: str, user: str, simulate: Callable[[dict], dict], max_turns: int = 6,
                           allowed: list[str] | None = None) -> Campaign:
        """⑧ 마케터가 손익 엔진을 도구로 직접 써 보고 가장 나은 안을 제출."""
        tools = [
            {"name": "simulate_campaign",
             "description": "캠페인 조건으로 손익 엔진을 돌려 판정·2개월 증분 영업이익·증가율 상한·손익분기 매출증가율을 받는다. 제출 전에 여러 안을 비교할 때 쓴다.",
             "input_schema": tool_schema({"type": "object", "properties": {
                 "혜택유형": {"type": "string", "enum": list(allowed or BENEFITS)},
                 "할인율_퍼센트": {"type": "number"}, "예상매출증가율_퍼센트": {"type": "number"},
                 "기간_주": {"type": "number", "description": "1~4주(하루 = 1/7), 생략하면 마케팅 설정 기간"}},
                 "required": ["혜택유형", "할인율_퍼센트", "예상매출증가율_퍼센트"]})},
            {"name": "submit_campaign", "description": "최종 캠페인안을 제출한다. 반드시 마지막에 한 번 호출.",
             "input_schema": tool_schema(Campaign.model_json_schema())},
        ]
        messages = [{"role": "user", "content": user}]
        for turn in range(max_turns):
            resp = self._with_retry(f"마케팅팀(도구 {turn + 1})", lambda: self.client.messages.create(
                model=self.model, max_tokens=8000, system=system, tools=tools, messages=messages,
                output_config={"effort": EFFORT}))
            messages.append({"role": "assistant", "content": resp.content})
            results = []
            for block in resp.content:
                if getattr(block, "type", None) != "tool_use":
                    continue
                if block.name == "submit_campaign":
                    try:
                        return Campaign.model_validate(from_tool_input(block.input))
                    except ValidationError as e:
                        results.append({"type": "tool_result", "tool_use_id": block.id, "is_error": True,
                                        "content": f"형식 오류: {e.errors()[:3]}"})
                elif block.name == "simulate_campaign":
                    try:
                        out = simulate(from_tool_input(block.input))
                        results.append({"type": "tool_result", "tool_use_id": block.id, "content": json.dumps(out, ensure_ascii=False)})
                    except Exception as e:  # noqa: BLE001
                        results.append({"type": "tool_result", "tool_use_id": block.id, "is_error": True, "content": str(e)})
            if not results:
                messages.append({"role": "user", "content": "submit_campaign 도구로 최종안을 제출해."})
            else:
                messages.append({"role": "user", "content": results})
        raise RuntimeError("마케팅팀이 최종안을 제출하지 않음")


SYS_DIAG = """너는 {company} 영업전략팀의 매출 진단 담당이다.
코드가 계산한 진단표를 읽고 상품군별 진단 코멘트를 2~3문장으로 쓴다.
- 숫자는 입력에 있는 값만 인용하고 새 숫자를 만들지 않는다.
- 부진은 '전체 대비 격차 ÷ 상대변동성(z) ≥ 1'로 판정됐다. z와 우선순위 점수를 근거로 쓴다.
- 원인근거가 매입PC 구매 현황이면 그 수치로 원인을 단정하고, 백화점 전체 기준이면 '원인 가설'로 표현한다.
- 한국어 개조식(~함)으로 짧게.
- 용어는 다음 표준만 사용: 총매출, 순매출, 상품이익, M/G, 적용 M/G, 매출차감액, 매출이익, 판매관리비, 영업이익, 증분 영업이익, 손익분기 매출증가율, 객단가, 구매고객수. '남는 돈', '마진' 같은 구어 표현 금지(고객용 알림 문구는 예외)."""

SYS_MKT = """너는 {company} 마케팅팀 담당자다. 멤버십 포인트는 {point}. 진단 결과를 받아 STP·가설 페르소나·캠페인안·알림 문구를 만든다.
규칙:
- 세분화 축: 연령대, 고객 등급(우수·일반), 방문 목적(선물·자기소비·생필품), 구매 빈도. 이 중 대상 상품군에 맞는 세그먼트 하나를 타깃으로 고르고, 왜 그 세그먼트인지 '타깃이유'에 한 줄로 쓴다.
- 페르소나 항목: 이름, 나이, 직업, 쇼핑 습관, 이 상품군을 지금 덜 사는 이유, 반응할 만한 혜택. 고객 데이터가 없으므로 STP와 페르소나는 상품군 특성과 업계 상식에 기반한 '가설'이다.
- 캠페인 방향: 원인이 구매건수면 '더 오게 만드는'(방문 유도: 첫 방문 쿠폰, 주말 방문 혜택 등), 구매단가면 '더 사게 만드는'(객단가 상승: 금액대별 사은품, 세트 구매 혜택, 상위 라인 제안 등) 캠페인.
- 혜택: 공동판촉할인(가격할인, 할인 차액 협력사와 50:50 → 적용 M/G 하락)·에누리쿠폰·카드청구할인·사은행사·포인트(매출차감).
- 판촉 예산 한도가 있으면 판촉비(매출차감액 + 공동판촉 분담액 + 광고비)가 예산 안인 안만 제출한다. simulate_campaign 결과의 '판촉비'를 확인한다.
- '혜택내용'에 고객이 받는 혜택을 한 줄로 구체적으로 쓴다. 사은품·포인트도 매출 대비 비용률로 바꿔 할인율(%)에 넣는다.
- 할인율 3~10%. 예상 증가율은 현실적으로 잡고 부풀리지 않는다. 예상 증가율은 세 상한(일괄 20%, 상품군 변동성×2, 혜택 반응계수×혜택률) 이하여야 하며 simulate_campaign 결과의 '증가율상한'을 참고한다.
- 캠페인 광고비는 상품군 규모·기간 기준(또는 담당자 확정값)으로 시스템이 정하므로 바꿀 수 없다. 재제안 시 예상 증가율을 직전보다 올리지 않는다.
- 문구: 알림톡·앱 푸시, 90자 이내, 백화점다운 정중하고 세련된 톤. 과장 표현과 느낌표 남발 금지. 문구는 '[{company}]'로 시작하고, 회사 이름은 본문에서도 '{company}' 그대로 쓴다(순서·띄어쓰기 바꾸지 않음).
- 페르소나 이름은 상품군마다 다르게 짓는다. 입력에 '이미 쓴 페르소나 이름'이 있으면 그 이름은 쓰지 않는다.
- '근거'에 이 안을 고른 이유를 1~2문장으로 쓴다(진단 원인과 simulate_campaign 결과를 인용).
- 제출 전에 simulate_campaign으로 2~3개 안을 비교하고, 2개월 증분 영업이익이 가장 크면서 통과하는 안을 submit_campaign으로 제출한다.
- 재무팀 피드백이 있으면 '고칠 칸'과 '권장값'을 그대로 반영하고, 할인이 줄어든 만큼 다른 매력(사은품 구성, 한정 혜택, 문구)으로 보완한다. 무엇을 왜 바꿨는지 수정내역에 한 줄로 쓴다.
- '마케팅 설정(담당자 입력, 반드시 지킴)'이 있으면 목표·타깃·채널·혜택 범위·시즌을 벗어나지 않는다. 채널과 혜택 유형은 허용 목록 안에서만 고른다.
- 담당자 목표와 진단 원인이 다르면(예: 진단은 구매단가 문제, 목표는 신규 고객 유입) 담당자 목표를 따르고, 수정내역이 아닌 '진단과의차이'에 한 문장으로 적는다.
- 캠페인과제가 '추가 신장'이면 '살리기', '회복' 같은 부진 회복 표현을 쓰지 않는다.
- 꼭 넣을 말은 문구에 넣고, 쓰지 말 말은 쓰지 않는다.
- 예상 증가율은 캠페인 기간과 상관없이 '캠페인이 있는 달 전체' 기준으로 낸다.
- 용어는 다음 표준만 사용: 총매출, 순매출, 상품이익, M/G, 적용 M/G, 매출차감액, 매출이익, 판매관리비, 영업이익, 증분 영업이익, 손익분기 매출증가율, 객단가, 구매고객수. '남는 돈', '마진' 같은 구어 표현 금지(고객용 알림 문구는 예외)."""

SYS_MKT_FIRST = """

[이번 요청: 1차안]
- 이번은 재무팀 검증 전 1차안이다. 손익 계산 도구(simulate_campaign·submit_campaign) 없이, 마케팅 관점의 판단만으로 바로 작성한다. 위 규칙 중 도구 관련 내용은 이번에는 적용하지 않는다.
- 혜택 유형은 {types} 중에서 고른다.
- 예상 매출증가율은 1개월 캠페인 기준 마케팅팀의 기대치로 잡되 20% 이하로 한다.
- '근거'에는 진단 원인과 타깃에 비춰 이 혜택을 고른 이유를 쓴다(손익 계산 결과는 아직 없음)."""

SYS_CFO = """너는 {company} 재무팀 손익 검토 담당이다.
손익 엔진이 MD 손익 기준으로 만든 '캠페인 전후 손익 비교표'와 2개월 보정(수요 선점·타 상품군 잠식), 흑자 확률을 읽고 판정 사유를 쓴다.
- 판정(통과/반려)은 엔진이 이미 정했다(2개월 증분 영업이익 ≥ 0, 예상 증가율 ≤ 세 상한). 뒤집지 않는다.
- 숫자는 입력값만 인용한다. 무엇 때문에 영업이익이 늘거나 줄었는지를 2~3문장으로.
- 반려면 '고칠 칸, 현재값 → 권장값, 이유'를 마케팅팀이 바로 고칠 수 있게 쓴다.
- 요약의 위험주의가 true면(통과했지만 흑자 확률이 낮음) '위험 주의'임을 밝히고, 요약의 전환점을 인용해 실행 중 무엇을 점검할지 쓴다.
- 용어는 다음 표준만 사용: 총매출, 순매출, 상품이익, M/G, 적용 M/G, 매출차감액, 매출이익, 판매관리비, 영업이익, 증분 영업이익, 손익분기 매출증가율, 객단가, 구매고객수, 수요 선점, 타 상품군 잠식. 입력의 앞당김은 '수요 선점'으로 쓴다. '남는 돈', '마진' 같은 구어 표현 금지(고객용 알림 문구는 예외)."""


# ── 입력 규칙 (① 우회 차단) ─────────────────────────────────────
def _split_channels(s: str) -> list[str]:
    return [x.strip() for x in re.split(r"[·,/|+]|\s및\s", str(s or "")) if x.strip()]


def _tidy(text: str) -> str:
    """단어를 지운 뒤 남는 빈칸·문장부호 앞 공백 정리."""
    return re.sub(r"\s+([!.,?])", r"\1", re.sub(r"\s{2,}", " ", text)).strip()


def copy_problems(text: str, brief: MarketingBrief | None) -> tuple[list[str], list[str]]:
    """(문구에 들어간 금지어, 빠진 꼭 넣을 말)."""
    if brief is None:
        return [], []
    return [w for w in brief.banned if w in text], [w for w in brief.must if w not in text]


def enforce_rules(camp: Campaign, prev: Campaign | None, A: Assumptions,
                  brief: MarketingBrief | None = None) -> tuple[Campaign, list[str]]:
    c = camp.model_copy(deep=True)
    notes = []
    if brief is not None:
        if c.혜택유형 not in brief.allowed_benefits:
            notes.append(f"혜택 유형 {c.혜택유형} → 허용 범위 {brief.allowed_benefits[0]}")
            c.혜택유형 = brief.allowed_benefits[0]
        chs = _split_channels(c.채널)
        keep = [x for x in chs if x in brief.channels]
        if keep != chs or not keep:
            keep = keep or brief.channels[:2]
            notes.append(f"채널 {c.채널} → {'·'.join(keep)}(허용 목록만)")
            c.채널 = "·".join(keep)
    wk = min(max(float(c.기간_주 or (brief.weeks if brief is not None else 4)), 1 / 7), 4)
    fixed = round(float(ad_cost(A.marketing_cost, A.base_for(c.대상상품군), wk / 4, A)), 6)
    if abs(c.마케팅비용_억원 - fixed) > 1e-6:
        notes.append(f"광고비 {eok(c.마케팅비용_억원, None)} → 기준 {eok(fixed, None)}"
                     + ("(확정)" if A.marketing_cost is not None else "(상품군 규모·기간 기준)"))
        c.마케팅비용_억원 = fixed
    lo, hi = A.discount_min * 100, A.discount_max * 100
    if not lo <= c.할인율_퍼센트 <= hi:
        clamped = min(max(c.할인율_퍼센트, lo), hi)
        notes.append(f"할인율 {c.할인율_퍼센트:g}% → 정책 범위 {clamped:g}%")
        c.할인율_퍼센트 = clamped
    if prev is not None and c.예상매출증가율_퍼센트 > prev.예상매출증가율_퍼센트 + 1e-9:
        notes.append(f"예상 증가율 {c.예상매출증가율_퍼센트:g}% → 직전 안 {prev.예상매출증가율_퍼센트:g}% 이하로")
        c.예상매출증가율_퍼센트 = prev.예상매출증가율_퍼센트
    if c.예상매출증가율_퍼센트 < 0:
        c.예상매출증가율_퍼센트 = 0.0
    if brief is not None and c.기간_주:
        w = min(max(float(c.기간_주), 1 / 7), brief.weeks)
        if abs(w - c.기간_주) > 1e-9:
            notes.append(f"기간 {c.기간_주:g}주 → {w:g}주(설정 기간 이하)")
        c.기간_주 = w
    banned, missing = copy_problems(c.문구, brief)
    for w in banned:
        c.문구 = _tidy(c.문구.replace(w, ""))
    if banned:
        notes.append(f"금지어 삭제: {', '.join(banned)}")
    if len(c.문구) > COPY_MAX:
        notes.append(f"문구 {len(c.문구)}자 → {COPY_MAX}자로 줄임")
        c.문구 = c.문구[:COPY_MAX - 1] + "…"
    if missing:
        notes.append(f"위반: 꼭 넣을 말 누락({', '.join(missing)})")
    if notes:
        c.수정내역 = "; ".join([x for x in [c.수정내역, "입력 규칙: " + ", ".join(notes)] if x])
    return c, notes


# ── 오프라인(규칙 기반) 에이전트 ───────────────────────────────
PERSONA_LIB = {
    "가정용품": Persona(이름="김지현", 나이=38, 직업="맞벌이 회사원(초등생 자녀)", 쇼핑습관="가전·리빙은 온라인 최저가 비교 후 구매",
                     안사는이유="같은 제품이면 온라인이 더 싸다고 생각함", 반응할혜택="구매 금액대별 사은품·세트 구매 혜택"),
    "아동스포츠": Persona(이름="박서윤", 나이=36, 직업="초등생 학부모·프리랜서", 쇼핑습관="주말 가족 방문 때 아이 옷·운동화 구매",
                      안사는이유="아이가 금방 커서 비싼 옷은 아깝다고 느낌", 반응할혜택="세트 구매 할인·주말 방문 혜택"),
    "잡화": Persona(이름="이수민", 나이=32, 직업="IT 기업 직장인", 쇼핑습관="SNS에서 본 가방·슈즈를 매장에서 확인 후 구매",
                  안사는이유="신상품 소식을 늦게 알거나 구매 동기가 약함", 반응할혜택="신상품 선공개·금액대별 사은품"),
    "여성정장": Persona(이름="최유진", 나이=35, 직업="금융권 직장인", 쇼핑습관="출근복은 주로 온라인에서 구매",
                     안사는이유="매장 방문 시간이 없고 정장 수요가 줄어듦", 반응할혜택="주말 방문 할인·수선 무료"),
    "남성의류": Persona(이름="정민호", 나이=42, 직업="대기업 차장", 쇼핑습관="시즌마다 한 번 몰아서 아우터·정장 구매",
                     안사는이유="필요할 때만 사고 매장 방문이 번거로움", 반응할혜택="구매 금액대별 사은품·포인트 적립"),
    "여성캐주얼": Persona(이름="윤서아", 나이=29, 직업="마케팅 회사 직장인", 쇼핑습관="SNS·온라인 편집숍에서 트렌드를 보고 주말에 매장 방문",
                      안사는이유="비슷한 옷을 온라인에서 더 싸게 살 수 있다고 생각함", 반응할혜택="금액대별 사은품·코디 세트 구매 혜택"),
    "해외유명브랜드": Persona(이름="강현우", 나이=45, 직업="전문직(개원의)", 쇼핑습관="선호 브랜드 매장에 예약 후 방문",
                        안사는이유="해외 출장·면세점에서 구매하는 경우가 많음", 반응할혜택="프라이빗 예약 상담·멤버십 포인트 적립"),
    "식품": Persona(이름="오지은", 나이=41, 직업="맞벌이 회사원(중학생 자녀)", 쇼핑습관="주중엔 온라인 장보기, 주말·명절에 백화점 식품관 방문",
                  안사는이유="일상 장보기는 온라인·대형마트가 더 편하다고 느낌", 반응할혜택="명절 선물 세트 사은품·포인트 적립"),
}
DEFAULT_PERSONA = Persona(이름="한도윤", 나이=40, 직업="회사원", 쇼핑습관="주말 백화점 방문", 안사는이유="필요성을 못 느낌",
                          반응할혜택="금액대별 사은품")
# 상품군별 STP·문구 소재 (오프라인 모드에서도 상품군마다 다른 안이 나오도록)
OFFLINE_STP = {
    "가정용품": ("생애 단계(신혼·자녀 양육·이사) × 구매 계기(혼수·교체·선물) × 가격 민감도",
              "온라인 최저가로는 확인할 수 없는 '써 보고 고르는' 리빙 매장"),
    "잡화": ("연령대(20~30대) × 신상품 관심도(SNS 팔로우·매장 확인) × 구매 목적(자기소비/선물)",
           "SNS에서 본 신상품을 가장 먼저, 내 스타일에 맞춰 보는 곳"),
    "아동스포츠": ("자녀 연령(유아·초등) × 방문 형태(가족 주말 방문) × 활동 관심(운동·놀이)",
              "아이가 직접 뛰어 보고 고르는 가족 주말 쇼핑"),
    "남성의류": ("연령대(30~40대) × 직무 복장(정장/비즈니스 캐주얼) × 구매 주기(시즌 몰아 사기)",
              "한 번 방문으로 체형에 맞게 끝내는 맞춤 쇼핑"),
    "여성정장": ("직업군(전문직·사무직) × 출근 복장 규정 × 구매 채널(온라인 위주/매장 위주)",
              "온라인에서 못 하는 피팅·수선까지 해결하는 출근룩 매장"),
    "여성캐주얼": ("연령대(20~30대) × 스타일 관심(트렌드/베이직) × 방문 빈도",
               "이번 주 트렌드를 바로 입어 보는 코디 매장"),
    "해외유명브랜드": ("고객 등급(VIP/우수) × 구매 이력(브랜드 충성/첫 구매) × 관심 서비스(케어·예약 상담)",
                 "구매 후 관리까지 책임지는 프라이빗 서비스"),
    "식품": ("가구 형태(1~2인/가족) × 구매 목적(일상/선물·명절) × 프리미엄 선호",
           "산지·셰프가 보증하는 프리미엄 식탁"),
}
TAGLINE = {
    "가정용품": "우리 집에 맞는 리빙 제품을 매장에서 직접 비교해 보세요.",
    "잡화": "이번 시즌 신상 슈즈·백을 매장에서 먼저 만나보세요.",
    "아동스포츠": "주말, 아이와 함께 운동화·스포츠웨어를 골라 보세요.",
    "남성의류": "시즌 수트·아우터를 한 번 방문으로 준비하세요.",
    "여성정장": "출근룩을 피팅부터 수선까지 매장에서 해결하세요.",
    "여성캐주얼": "이번 주 데일리룩을 매장에서 바로 입어 보세요.",
    "해외유명브랜드": "예약 고객을 위한 프라이빗 상담과 함께 만나보세요.",
    "식품": "이번 달 프리미엄 식탁을 매장에서 만나보세요.",
}


def offline_diag(diag: Diagnosis) -> DiagOutput:
    out = []
    for t in diag.targets:
        if t.get("상태", "부진") == "부진":
            txt = (f"최근 3개월 평균 {t['최근3개월증감률_상품군']:+.1f}%로 백화점 전체({t['최근3개월증감률_전체']:+.1f}%)보다 "
                   f"{t['최근3개월증감률_전체'] - t['최근3개월증감률_상품군']:.1f}%p 낮고, 부진 지수(z) {t.get('부진z', 0):.2f}로 부진(추세 {t['추세']}). "
                   f"매출 비중 {t['매출비중']:.1f}%로 우선순위 점수 {t['우선순위점수']:.1f}. "
                   f"원인은 {t['원인가설']} 둔화({t.get('원인근거', '백화점 전체 기준')}).")
        else:
            diff = t['최근3개월증감률_상품군'] - t['최근3개월증감률_전체']
            txt = (f"최근 3개월 평균 {t['최근3개월증감률_상품군']:+.1f}%로 백화점 전체({t['최근3개월증감률_전체']:+.1f}%) 대비 {diff:+.1f}%p, "
                   f"상태 {t['상태']}(추세 {t['추세']}) → 과제 '{t['캠페인과제']}'. 매출 비중 {t['매출비중']:.1f}%. "
                   f"{'성장 여지' if t['캠페인과제'] == '추가 신장' else '부진 원인'}: {t.get('원인설명', t['원인가설'])}({t.get('원인근거', '백화점 전체 기준')}).")
        out.append(DiagComment(상품군=t["대상상품군"], 진단코멘트=txt))
    causes = ", ".join(f"{t['대상상품군']} {t.get('원인설명', t['원인가설'])}" for t in diag.targets)
    pc_based = any(str(t.get("원인근거", "")).startswith("매입PC") for t in diag.targets)
    summary = (f"최근 3개월({diag.window_months[0]}~{diag.window_months[-1]}) 백화점 전체 {diag.total_avg:+.1f}% "
               f"(구매건수 {diag.count_avg:+.1f}% · 구매단가 {diag.price_avg:+.1f}%). "
               + (f"부진(z ≥ 1) 원인" if all(t.get("선정방식", "자동(부진)") == "자동(부진)" for t in diag.targets)
                  else "담당자 지정 상품군") +
               f"{'(매입PC 구매 현황 기준)' if pc_based else '(백화점 전체 기준 가설)'}: {causes}. "
               f"주의 상품군: {', '.join(diag.watch) or '없음'}.")
    return DiagOutput(전체요약=summary, 코멘트=out)


def _copy(company, cat, cause, bt, d, brief: MarketingBrief | None = None):
    hook = "30만 원 이상 구매 시" if cause == "구매단가" else "주말 매장 방문 고객"
    if brief is not None and brief.goal in ("신규 고객 유입", "휴면 고객 복귀"):
        hook = "첫 구매 고객" if brief.goal == "신규 고객 유입" else "오랜만에 방문하신 고객"
    tail = TAGLINE.get(cat, "이번 달 매장에서 만나보세요.")
    if bt == "사은행사":
        txt = f"[{company}] {cat} {hook} 구매 금액의 {d:g}% 상당 사은품 증정. {tail}"
    else:
        label = {"공동판촉할인": "할인", "에누리쿠폰": "할인 쿠폰", "카드청구할인": "카드 청구 할인", "포인트": "포인트 추가 적립"}[bt]
        txt = f"[{company}] {cat} {hook} {d:g}% {label}. {tail}"
    if brief is not None:
        for w in brief.must:
            if w not in txt:
                txt = txt.replace("이번 달 매장에서", f"{w} — 이번 달 매장에서", 1) if "이번 달 매장에서" in txt else f"{txt} {w}"
        for w in brief.banned:
            txt = txt.replace(w, "")
        txt = _tidy(txt)
    return txt


def _benefit_detail(cat, cause, bt, d) -> str:
    hook = "30만 원 이상 구매 시" if cause == "구매단가" else "주말 방문 고객"
    return {"사은행사": f"{hook} 구매 금액의 {d:g}% 상당 사은품(금액대별)",
            "공동판촉할인": f"{hook} {d:g}% 할인(할인 차액 협력사와 분담)",
            "에누리쿠폰": f"{hook} {d:g}% 할인 쿠폰",
            "카드청구할인": f"{hook} 제휴 카드 {d:g}% 청구 할인",
            "포인트": f"{hook} 구매 금액의 {d:g}% 포인트 추가 적립"}.get(bt, "")


def _target_reason(cat, aim) -> str:
    josa = "은" if (ord(cat[-1]) - 0xAC00) % 28 else "는"
    return (f"{cat}{josa} {'객단가' if aim == '구매단가' else '구매고객수'} 둔화가 원인이라 "
            f"{'한 번에 여러 품목·상위 라인을 살 여지가 큰' if aim == '구매단가' else '방문 빈도를 늘릴 여지가 큰'} 고객층을 고름")


def normalize_company(txt: str, company: str) -> str:
    """문구의 회사 표기를 '백화점 A' 형식으로 통일 (A백화점·A 백화점·[A백화점] → 백화점 A)."""
    m = re.fullmatch(r"백화점 ([A-Z])", company)
    if not m or not txt:
        return txt
    L = m.group(1)
    txt = re.sub(rf"\[\s*{L}\s*백화점\s*\]", f"[{company}]", txt)
    txt = re.sub(rf"(?<![A-Za-z]){L}\s*백화점", company, txt)
    if not txt.startswith(f"[{company}]") and not txt.startswith("["):
        txt = f"[{company}] {txt}"
    return txt


def offline_marketer(target: dict, prev: Campaign | None = None, fixes: list[dict] | None = None,
                     company: str = DEFAULT_COMPANY, brief: MarketingBrief | None = None) -> Campaign:
    b = brief or MarketingBrief()
    cat, cause = target["대상상품군"], target["원인가설"]
    persona = PERSONA_LIB.get(cat, DEFAULT_PERSONA)
    aim = b.goal_cause or cause                     # 담당자 목표가 있으면 그 방향을 따름
    direction = "객단가 상승(더 사게 만들기)" if aim == "구매단가" else "방문 유도(더 오게 만들기)"
    if b.goal != "AI에게 맡김":
        direction = f"{b.goal} — {direction}"
    gap_note = (f"진단은 {cause} 문제지만 담당자 목표 '{b.goal}'에 맞춰 "
                f"{'방문 유도' if aim == '구매건수' else '객단가 상승'}로 설계" if b.goal_cause and b.goal_cause != cause else "")
    if prev is None:   # 첫 제안: 도구 없이 흔히 내는 '10% 할인, 15% 증가' 안 (허용 혜택 안에서)
        bt = "공동판촉할인" if "공동판촉할인" in b.allowed_benefits else b.allowed_benefits[0]
        d = 10.0
        season = b.season if b.season not in ("없음", "직접 입력", "") else "가을"
        name = f"{cat} {season} {('업그레이드 위크' if aim == '구매단가' else '주말 방문 페스타')}"
        seg, pos = OFFLINE_STP.get(cat, ("연령대(30~40대) × 고객 등급(우수/일반) × 방문 목적(자기소비/선물)",
                                         "온라인보다 '직접 보고 더 좋은 것을 사는' 백화점 경험"))
        tgt = f"{persona.나이 // 10 * 10}대 {persona.직업.split('(')[0]}, 일반 등급 고객"
        if b.ages or b.grades or b.gender != "전체":
            seg = f"연령대({'·'.join(b.ages) or '전체'}) × 고객 등급({'·'.join(b.grades) or '전체'}) × 성별({b.gender})"
            tgt = f"{'·'.join(b.ages) or '전 연령'} {'' if b.gender == '전체' else b.gender + ' '}{'·'.join(b.grades) or '일반'} 등급 고객"
        return Campaign(
            캠페인명=name, 대상상품군=cat, 진단원인=cause, 캠페인방향=direction,
            stp=STP(세분화=seg, 타깃=tgt, 타깃이유=_target_reason(cat, aim), 포지셔닝=pos +
                    (f" · {b.brands}" if b.brands else "")),
            가설페르소나=persona, 혜택유형=bt, 혜택내용=_benefit_detail(cat, aim, bt, d), 할인율_퍼센트=d, 예상매출증가율_퍼센트=15.0,
            마케팅비용_억원=b.ad_budget or 0.0, 기간=("1개월" if b.weeks == 4 else f"{b.weeks}주"), 채널="·".join(b.channels[:2]),
            문구=_copy(company, cat, aim, bt, d, brief), 진단과의차이=gap_note,
            근거=f"진단 원인이 {cause}라 {direction.split(' — ')[-1]} 방향. 손익 계산 없이 흔히 내는 '할인 10%' 안을 1차안으로 냄")
    new = prev.model_copy(deep=True)
    notes = []
    for f in fixes or []:
        if f["칸"] == "혜택 유형" and f["권장값"] in BENEFITS:
            notes.append(f"혜택 유형 {new.혜택유형} → {f['권장값']}")
            new.혜택유형 = f["권장값"]
        elif f["칸"] == "할인율·혜택 비율":
            if abs(new.할인율_퍼센트 - f["권장값"] * 100) > 1e-9:
                notes.append(f"혜택률 {new.할인율_퍼센트:g}% → {f['권장값'] * 100:g}%")
            new.할인율_퍼센트 = round(f["권장값"] * 100, 1)
        elif f["칸"] == "캠페인 기간":
            w = float(f["권장값"])
            old_l, new_l = period_label(new.기간_주 or b.weeks) or "4주", period_label(w) or "4주"
            if old_l != new_l:
                notes.append(f"기간 {old_l} → {new_l}(예산 맞춤)")
            new.기간_주, new.기간 = w, (period_label(w) or "1개월")
        elif f["칸"] == "예상 매출 증가율":
            g = f["권장값"]                              # 캠페인 기간 기준 증가율 (엔진 상한과 같은 기준)
            notes.append(f"예상 증가율 {new.예상매출증가율_퍼센트:g}% → {g * 100:g}%")
            new.예상매출증가율_퍼센트 = round(g * 100, 2)
    new.문구 = _copy(company, cat, b.goal_cause or new.진단원인, new.혜택유형, new.할인율_퍼센트, brief)
    new.혜택내용 = _benefit_detail(cat, b.goal_cause or new.진단원인, new.혜택유형, new.할인율_퍼센트)
    if notes:
        new.근거 = f"재무팀 권장값 반영: {', '.join(notes)}. 혜택률을 낮춘 만큼 금액대 구성과 문구로 매력을 보완"
    new.수정내역 = "; ".join(notes)
    return new


def offline_cfo(ev: dict) -> CFOOutput:
    v, c = ev["summary"], ev["campaign"]
    mg = f", 적용 M/G {v['적용MG']:.1%}" if v["처리"] == "M/G조정" else ""
    base = (f"{c['category']} {benefit_label(c['benefit_type'], c['discount'] * 100)}{mg}, 예상 증가율 {c['growth']:.1%}(상한 {v['증가율상한']:.1%}) 기준 "
            f"{v['결론']} 흑자 확률 {v['흑자확률']:.0%}.")
    if ev["verdict"] == "반려":
        failed = [x["기준"] for x in ev["checks"] if not x["통과"]]
        msg = "; ".join(f"{f['칸']}: {_fmt(f['현재값'])} → {_fmt(f['권장값'])} ({f['이유']})" for f in ev["fixes"])
        return CFOOutput(판정사유=base + f" 미달: {', '.join(failed)}.", 마케터에게=msg)
    if v.get("위험주의"):
        return CFOOutput(판정사유=base + f" 승인 기준은 충족하나 흑자 확률이 {_FIN['risk_warn']:.0%} 미만이라 위험 주의.",
                         마케터에게=f"{tipping_text(v)}. 실행 중 주간 매출증가율을 점검하고, 종료 후 '실적입력' 시트에 실적을 입력해 계수 보정.")
    return CFOOutput(판정사유=base, 마케터에게="계획대로 진행. 종료 후 '실적입력' 시트에 실제 매출증가율·사용률을 입력해 예측 대비 실적 비교·계수 보정.")


def _fmt(v):
    if isinstance(v, float):
        return "∞" if v != v or v == float("inf") else f"{v:.1%}"
    return str(v)


# ── 오케스트레이터 ─────────────────────────────────────────
def _is_review(f: dict) -> bool:
    """담당자가 허용 혜택을 넓혀야 하는 제안인지 (판촉 예산은 최우선이라 늘리라고 하지 않음 — 참고 정보로만)."""
    return "허용 범위 밖" in f.get("칸", "")


def to_input(c: Campaign, weeks: int = 4) -> CampaignInput:
    """마케터 입력 → 엔진 입력. 기간은 캠페인 값(없으면 설정 기간). 4주 미만이면 증가율을 월 기준으로 환산(× 주수/4)하고,
    혜택 비용은 엔진이 캠페인 기간 매출에만 붙임 — 환산은 여기서 한 번만."""
    w = min(max(float(c.기간_주 or weeks), 1 / 7), 4)
    return CampaignInput(name=c.캠페인명, category=c.대상상품군, benefit_type=c.혜택유형,
                         discount=c.할인율_퍼센트 / 100, growth=c.예상매출증가율_퍼센트 / 100 * w / 4,
                         marketing_cost=c.마케팅비용_억원, weeks=w)


def _dedupe_personas(results: list[dict]) -> None:
    """동시 진행으로 두 상품군이 같은 페르소나 이름을 지었으면 뒤 상품군 이름을 기본 페르소나 이름으로 바꿈."""
    seen: set[str] = set()
    for r in results:
        cat = r["target"]["대상상품군"]
        name = r["rounds"][-1]["campaign"].가설페르소나.이름
        if name in seen:
            alt = PERSONA_LIB.get(cat, DEFAULT_PERSONA).이름
            if alt in seen:
                alt = f"{name}({cat})"
            for rd in r["rounds"]:
                c = rd["campaign"]
                if c.가설페르소나.이름 == name:
                    rd["campaign"] = type(c).model_validate_json(c.model_dump_json().replace(name, alt))
            name = alt
        seen.add(name)


def run_pipeline(diag: Diagnosis, A: Assumptions, use_llm: bool | None = None, max_rejections: int | None = None,
                 log=print, company: str = DEFAULT_COMPANY, client=None,
                 brief: MarketingBrief | None = None, focus: list[str] | None = None, model: str = MODEL) -> dict:
    max_rej = FIN["max_rejections"] if max_rejections is None else max_rejections
    brief = brief or MarketingBrief()
    allowed = brief.allowed_benefits
    if brief.ad_budget is not None:                          # 사람이 확정한 광고비만 반영(AI는 못 바꿈). 없으면 자동 계산
        A = replace(A, marketing_cost=brief.ad_budget)
    if brief.partner_share is not None:                      # 협력사와 협의된 분담률이 있으면 이 캠페인에만
        A = replace(A, dept_share=brief.partner_share)
    if brief.promo_budget is not None:                       # 판촉 예산 = 분석 대상 전체 합계 한도
        A = replace(A, promo_budget=brief.promo_budget)
    key = _get_api_key()
    use_llm = (bool(key) if use_llm is None else (use_llm and bool(key))) or client is not None
    llm = LLM(key, model=model, client=client, backoff=0.0 if client is not None else 1.0) if use_llm else None
    mode = f"Claude ({model})" if llm else "오프라인 규칙 기반"
    fmt = {"company": company, "point": COMPANIES.get(company, {}).get("point", "포인트")}
    sys_diag, sys_mkt, sys_cfo = SYS_DIAG.format(**fmt), SYS_MKT.format(**fmt), SYS_CFO.format(**fmt)
    fallbacks: list[str] = []
    log(f"실행 모드: {mode}")

    def try_llm(stage, fn, offline):
        if not llm:
            return offline()
        try:
            return fn()
        except Exception as e:  # noqa: BLE001
            detail = f"{type(e).__name__}: {str(e)[:160]}"
            fallbacks.append(f"{stage}: {detail} → 규칙 기반으로 대체됨")
            log(f"  ⚠ {stage} Claude 호출 실패 → 규칙 기반으로 대체됨 ({detail})")
            return offline()

    # ① 진단 코멘트
    d_out = try_llm("① 진단", lambda: llm.ask("① 진단", sys_diag, "진단표(JSON):\n" + json.dumps({
        "기간": diag.window_months, "전체평균": round(diag.total_avg, 2), "구매건수평균": round(diag.count_avg, 2),
        "구매단가평균": round(diag.price_avg, 2), "주의": diag.watch, "대상": diag.targets}, ensure_ascii=False, default=str), DiagOutput),
        lambda: offline_diag(diag))
    comments = {c.상품군: c.진단코멘트 for c in d_out.코멘트}
    for t in diag.targets:
        t["진단코멘트"] = comments.get(t["대상상품군"], "")
    log("① 진단 완료: " + ", ".join(t["대상상품군"] for t in diag.targets))

    # 전체 판촉 예산을 상품군별로 배분 (2개월 이익 합계 최대, 합계 ≤ 전체 예산)
    A_total, plan = A, None
    remaining = brief.promo_budget
    todo = [(t["대상상품군"], t.get("상대변동성")) for t in diag.targets]
    if brief.promo_budget is not None and diag.targets:
        plan = allocate_budget(todo, A_total, allowed, brief.weeks)
        log("  판촉 예산 배분: " + ", ".join(f"{k} {eok(v, 1)}" for k, v in plan["배정"].items())
            + f" (합계 {eok(plan['합계'], 1)} / 전체 {eok(plan['전체'], None)})")

    results = []
    used_names: set[str] = set()

    def run_target(t: dict, A: Assumptions, budget_t: float | None, log: Callable) -> dict:
        """상품군 하나의 ②마케터 ↔ ③재무팀 반려·수정 과정. 상품군끼리는 서로 기다릴 필요가 없음(예산 배분 제외)."""
        vol = t.get("상대변동성")
        rounds, prev, fixes = [], None, None

        def simulate(inp: dict, _t=t, _vol=vol):
            w = min(max(float(inp.get("기간_주") or brief.weeks), 1 / 7), brief.weeks)
            ci = CampaignInput("시뮬레이션", _t["대상상품군"], inp["혜택유형"], float(inp["할인율_퍼센트"]) / 100,
                               float(inp["예상매출증가율_퍼센트"]) / 100 * w / 4, 0.0, weeks=w)
            ev = evaluate(ci, A, _vol, simulate_runs=300, allowed=allowed)
            s = ev["summary"]
            return {"판정": ev["verdict"], "2개월증분영업이익_억": round(s["증분영업이익_2개월"], 2),
                    "증가율상한_퍼센트": round(s["증가율상한"] * 100, 2), "손익분기매출증가율_퍼센트": round(s["손익분기증가율"] * 100, 2)
                    if s["손익분기증가율"] != float("inf") else None, "흑자확률": round(s["흑자확률"], 2),
                    "판촉비_억": round(s["판촉비"], 1), "판촉예산_억": s["판촉예산"]}

        for rnd in range(max_rej + 1):
            # ② 마케터
            prompt = "진단 결과(JSON):\n" + json.dumps(t, ensure_ascii=False, default=str)
            prompt += ("\n\n마케팅 설정(담당자 입력, 반드시 지킴):\n" + json.dumps(brief.to_prompt(), ensure_ascii=False, default=str) +
                       f"\n선정방식: {t.get('선정방식', '자동(부진)')} · 상태: {t.get('상태', '부진')} · 캠페인과제: {t.get('캠페인과제', '부진 회복')}")
            if prev is not None:
                prompt += ("\n\n직전 캠페인안:\n" + prev.model_dump_json() + "\n\n재무팀 반려 피드백(고칠 칸):\n" +
                           json.dumps(fixes, ensure_ascii=False, default=str) + "\n\n피드백을 반영해 다시 작성해.")
            if used_names:
                prompt += "\n\n이미 쓴 페르소나 이름(다른 이름 사용): " + ", ".join(sorted(used_names))
            if prev is None:   # 1차안: 손익 계산 도구 없이 마케팅 관점으로만 (재무팀 검증 전 초안)
                first_types = list(allowed)
                camp = try_llm(f"② 마케팅팀 {t['대상상품군']} {rnd + 1}안",
                               lambda: llm.ask("② 마케팅팀 1차안", sys_mkt + SYS_MKT_FIRST.format(types="·".join(first_types)),
                                               prompt, Campaign),
                               lambda: offline_marketer(t, prev, fixes, company, brief))
            else:              # 재제안: 손익 계산 도구로 여러 안을 시험한 뒤 제출
                camp = try_llm(f"② 마케팅팀 {t['대상상품군']} {rnd + 1}안",
                               lambda: llm.propose_with_tools(sys_mkt, prompt, simulate, allowed=allowed),
                               lambda: offline_marketer(t, prev, fixes, company, brief))
            camp.대상상품군 = t["대상상품군"]
            camp.문구 = normalize_company(camp.문구, company)
            if llm and len(camp.문구) > COPY_MAX:   # 문구 길이: 한 번 다시 쓰게 함
                try:
                    camp = llm.ask("② 문구 재작성", sys_mkt, f"아래 캠페인의 문구가 {len(camp.문구)}자다. {COPY_MAX}자 이내로 고쳐 같은 형식으로 다시 내.\n"
                                   + camp.model_dump_json(), Campaign)
                    camp.대상상품군 = t["대상상품군"]
                except Exception:  # noqa: BLE001
                    pass
            banned, missing = copy_problems(camp.문구, brief)
            if llm and (banned or missing):    # 금지어·꼭 넣을 말: 한 번 다시 쓰게 함
                try:
                    camp = llm.ask("② 문구 재작성", sys_mkt, f"아래 캠페인 문구를 고쳐 같은 형식으로 다시 내. "
                                   f"꼭 넣을 말: {brief.must} / 쓰지 말 말: {brief.banned} / {COPY_MAX}자 이내.\n"
                                   + camp.model_dump_json(), Campaign)
                    camp.대상상품군 = t["대상상품군"]
                except Exception:  # noqa: BLE001
                    pass
            camp, _ = enforce_rules(camp, prev, A, brief)
            # ③ 엔진 계산(판정은 코드) → CFO 문장
            ev = evaluate(to_input(camp, brief.weeks), A, vol, allowed=allowed)
            cfo = try_llm(f"③ 재무팀 {t['대상상품군']} {rnd + 1}안",
                          lambda: llm.ask("③ 재무팀", sys_cfo, "검증 결과(JSON):\n" + json.dumps(summarize_for_llm(ev), ensure_ascii=False, default=str),
                                          CFOOutput),
                          lambda: offline_cfo(ev))
            rounds.append({"round": rnd + 1, "campaign": camp, "eval": ev, "cfo": cfo})
            used_names.add(camp.가설페르소나.이름)
            log(f"  {t['대상상품군']} {rnd + 1}안: {benefit_label(camp.혜택유형, camp.할인율_퍼센트)} / 증가율 {camp.예상매출증가율_퍼센트:g}% → {'승인' if ev['verdict'] == '통과' else ev['verdict']}")
            if ev["verdict"] != "반려":
                break
            prev, fixes = camp, ev["fixes"]
            if fixes and (fixes[0]["권장값"] == "캠페인 보류" or any(_is_review(f) for f in fixes)):
                break      # 보류이거나, 예산·허용 범위를 바꿔야만 승인 가능 → 마케터가 자동 채택하지 않음(담당자 확인)
        budget_best = budget_hold = False
        budget_txt = f"예산 {eok(A.promo_budget, None)}" if A.promo_budget is not None else "현재 조건"
        bl = next((f.get("예산내최선안") for f in rounds[-1]["eval"]["fixes"] if f.get("예산내최선안")), None)
        if bl is not None and rounds[-1]["eval"]["verdict"] == "반려":
            # 예산 최우선: 반려로 끝내지 않고, 예산 안에서 가장 나은 안을 최종 제안으로 만들어 결과를 보여 줌
            last = rounds[-1]["campaign"]
            bfix = [{"칸": "혜택 유형", "권장값": bl["혜택유형"]}, {"칸": "할인율·혜택 비율", "권장값": bl["할인율"]},
                    {"칸": "캠페인 기간", "권장값": bl["기간"]}, {"칸": "예상 매출 증가율", "권장값": bl["증가율"]}]
            camp = offline_marketer(t, last, bfix, company, brief)
            camp.수정내역 = f"{'예산' if A.promo_budget is not None else '조건'} 내 최선안으로 조정: {camp.수정내역}"
            camp, _ = enforce_rules(camp, last, A, brief)
            ev = evaluate(to_input(camp, brief.weeks), A, vol, allowed=allowed)
            ev["fixes"] = [f for f in ev["fixes"] if f.get("권장값") != "캠페인 보류"]
            p_ = ev["summary"]["증분영업이익_2개월"]
            cfo = CFOOutput(판정사유=offline_cfo(ev).판정사유,
                            마케터에게=(f"{budget_txt} 안 최선안. 실행 시 2개월 {eok(p_, 1, True)} 예상" +
                                    (" — 손실이므로 실행 여부는 담당자 판단(보류 권장)" if p_ < 0 else "")))
            rounds.append({"round": len(rounds) + 1, "campaign": camp, "eval": ev, "cfo": cfo, "budget_best": True})
            budget_best = ev["verdict"] == "반려"
            _pl = period_label(camp.기간_주 or brief.weeks)
            log(f"  {t['대상상품군']} {len(rounds)}안({'예산' if A.promo_budget is not None else '조건'} 내 최선): "
                f"{benefit_label(camp.혜택유형, camp.할인율_퍼센트)}{' ' + _pl if _pl else ''} → 2개월 {eok(p_, 1, True)}")
        final = rounds[-1]
        passed = final["eval"]["verdict"] != "반려"
        review = [f for f in final["eval"]["fixes"] if _is_review(f)]
        out_fix = review[0] if review else None
        if passed:
            concl = f"{'승인' if final['eval']['verdict'] == '통과' else final['eval']['verdict']} ({len(rounds)}안)"
            if final["eval"]["summary"].get("위험주의"):
                concl += f" · 위험 주의(흑자 확률 {final['eval']['summary']['흑자확률']:.0%})"
        elif review:
            opts = []
            for f in review:
                if "허용 범위 밖" in f["칸"] and "판촉 예산" in f["칸"]:
                    opts.append(f"{f['권장값'].replace(' + 예산 ', ' 허용 + 판촉 예산 ')} 이상이면 승인 가능")
                elif "판촉 예산" in f["칸"]:
                    opts.append(f"판촉 예산을 {f['권장값']} 이상으로 늘리면 승인 가능")
                else:
                    opts.append(f"{f['권장값']} 허용 시 승인 가능")
            concl = "조건부 승인(담당자 확인 필요) — 현재 조건 안에서는 승인안 없음. " + " / ".join(opts)
        elif budget_best:
            v_ = final["eval"]["summary"]
            lab = benefit_label(final["campaign"].혜택유형, final["campaign"].할인율_퍼센트)
            pl = period_label(final["campaign"].기간_주 or brief.weeks)
            head = (f"{budget_txt} 안 최선안: {lab}{' ' + pl if pl else ''} → 2개월 {eok(v_['증분영업이익_2개월'], 1, True)} 예상"
                    f"(판촉비 {eok(v_['판촉비'], 1)})")
            if plan is not None and plan["배정"].get(t["대상상품군"], 0.0) <= 0 and plan["합계"] > 0:
                others = ", ".join(k for k, v in plan["배정"].items() if v > 0)
                head = f"전체 판촉 예산 {eok(plan['전체'], None)} 중 {others} 배정 후 남은 " + head[3:]
            concl = head + (" · 손실 예상 — 실행 여부는 담당자 판단(보류 권장)" if v_["증분영업이익_2개월"] < 0 else "")
        elif any(f.get("예산내최선안") for f in final["eval"]["fixes"]) or (
                brief.promo_budget is not None and any(f.get("권장값") == "캠페인 보류" for f in final["eval"]["fixes"])):
            best = next((f.get("예산내최선안") for f in final["eval"]["fixes"] if f.get("예산내최선안")), None)
            if plan is not None and plan["배정"].get(t["대상상품군"], 0.0) <= 0 and plan["합계"] > 0:
                others = ", ".join(k for k, v in plan["배정"].items() if v > 0)
                head = (f"전체 판촉 예산 {eok(plan['전체'], None)}을 2개월 이익이 더 큰 {others}에 먼저 배정 → "
                        f"남은 {eok(budget_t, 1)} 안에 승인안 없음 → 캠페인 보류")
            elif plan is not None:
                head = f"전체 판촉 예산 {eok(plan['전체'], None)} 안에 승인안 없음 → 캠페인 보류"
            else:
                head = "조건 안에 승인안 없음 → 캠페인 보류"
            if best:
                lab = benefit_label(best["혜택유형"], best["할인율"] * 100) + (f" {period_label(best['기간'])}" if period_label(best["기간"]) else "")
                head += f". 예산 안 최선안: {lab}(2개월 {eok(best['영업이익_2개월'], 1, True)}, 판촉비 {eok(best['판촉비'], 1)})"
            elif budget_t is not None or brief.promo_budget is not None:
                # 하루만 해도 예산을 넘음 → 예산 안 최선은 '이번엔 집행하지 않음'(판촉비 0 · 추가 손익 0)
                budget_hold = True
                mn = re.search(r"가장 적게 드는 안\((.+?)\)도 판촉비 ([0-9.,]+(?:억|만 원))", " ".join(f.get("이유", "") for f in final["eval"]["fixes"]))
                head = head.replace(" 안에 승인안 없음 → 캠페인 보류", "으로는 하루짜리 행사도 불가")
                head += (" → 예산 안 최선: 이번엔 집행하지 않음(판촉비 0 · 추가 손익 0)"
                         + (f". 가장 적게 드는 안({mn.group(1)})도 {mn.group(2)} 필요" if mn else ""))
            concl = head
        else:
            concl = "허용한 혜택 유형 모두 손익 미달 → 캠페인 보류"
        return {"target": t, "rounds": rounds, "passed": passed, "needs_review": bool(out_fix and not passed),
                "배정예산": budget_t, "budget_best": budget_best, "budget_hold": budget_hold, "conclusion": concl}

    if llm is not None and plan is None and len(diag.targets) > 1:
        # Claude 사용 + 예산 배분 없음 → 상품군별 과정을 동시에 진행(대기 시간 ≈ 가장 오래 걸리는 상품군 하나)
        from concurrent.futures import ThreadPoolExecutor
        bufs: list[list[str]] = [[] for _ in diag.targets]
        with ThreadPoolExecutor(max_workers=len(diag.targets)) as ex:
            futs = [ex.submit(run_target, t, A, None, bufs[i].append) for i, t in enumerate(diag.targets)]
            results = [f.result() for f in futs]
        for b in bufs:                       # 로그는 상품군 순서대로
            for line in b:
                log(line)
        _dedupe_personas(results)
    else:
        # 판촉 예산이 있으면 앞 상품군이 실제로 쓴 금액을 빼고 다음 상품군에 배정해야 하므로 차례대로
        for t in diag.targets:
            budget_t, A_t = None, A
            if plan is not None:      # 남은 예산을 아직 처리 안 한 상품군들에 다시 배분 → 이 상품군 배정액(없으면 남는 금액) 안에서만
                sub = allocate_budget(todo, replace(A_total, promo_budget=remaining), allowed, brief.weeks)
                given = sub["배정"].get(t["대상상품군"], 0.0)
                budget_t = given if given > 0 else max(remaining - sub["합계"], 0.0)
                plan["배정"][t["대상상품군"]] = given
                A_t = replace(A_total, promo_budget=budget_t)
            todo = [x_ for x_ in todo if x_[0] != t["대상상품군"]]
            r = run_target(t, A_t, budget_t, log)
            if plan is not None:       # 실제로 쓴 만큼만 차감 (덜 쓰면 남은 상품군이 씀)
                used = r["rounds"][-1]["eval"]["summary"]["판촉비"] if r["passed"] else 0.0
                remaining = max(remaining - used, 0.0)
                plan["배정"][t["대상상품군"]] = used
                plan["합계"] = sum(plan["배정"].values())
            results.append(r)
    return {"mode": mode, "company": company, "diag_summary": d_out.전체요약, "results": results,
            "llm_log": llm.calls if llm else [], "fallbacks": fallbacks,
            "brief": asdict(brief), "focus": list(focus or []),
            "budget_plan": ({"전체": plan["전체"], "배정": plan["배정"], "합계": plan["합계"],
                             "사용": sum(r["rounds"][-1]["eval"]["summary"]["판촉비"] for r in results if r["passed"])}
                            if plan is not None else None)}
