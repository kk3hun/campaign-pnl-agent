"""검산·우회 차단·에이전트 루프 테스트.  실행: python tests/test_finance.py  (또는 python -m pytest tests)"""
import sys
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from dataclasses import replace  # noqa: E402

import pandas as pd  # noqa: E402

import calibration  # noqa: E402
from agents import enforce_rules, offline_marketer, run_pipeline  # noqa: E402
from data_loader import load_excel  # noqa: E402
from diagnosis import pc_status, run_diagnosis  # noqa: E402
from finance import (Assumptions, CampaignInput, applied_mg, best_alternative, breakeven_growth, evaluate,  # noqa: E402
                     margin_adjust_table, op_breakeven, pnl_lines)

B, S, C = 100.0, 0.5, 0.3
DATA = ROOT / "data" / "백화점_매출동향_2026-09.xlsx"


def approx(a, b, tol=0.01):
    return abs(a - b) <= tol


def setup():
    d = load_excel(DATA)
    dg = run_diagnosis(d)
    A = Assumptions(shares=dict(zip(dg.table["상품군"], dg.table["최근월비중"])))
    vol = dict(zip(dg.table["상품군"], dg.table["상대변동성"]))
    return d, dg, A, vol


# ── 공식 검산 ──
def test_memo_examples():
    assert approx(breakeven_growth(B, 0.30, 0.10, S, 0), 0.20)
    assert approx(breakeven_growth(B, 0.18, 0.10, S, C), 0.41)
    assert approx(breakeven_growth(B, 0.18, 0.03, S, C), 0.11)


def test_engine_reduces_to_memo_formula():
    """VAT·판관비율·잠식·앞당김을 0으로 두면 새 엔진의 손익분기 = 메모 공식."""
    A = Assumptions(vat=1.0, adv_rate=0.0, card_fee=0.0, pull_forward=0.0, cannibalization=0.0)
    assert approx(op_breakeven(B, 0.18, 0.10, C, A, "공동판촉할인", 0.2), breakeven_growth(B, 0.18, 0.10, S, C), 1e-9)


def test_margin_adjust_example():
    assert approx(float(applied_mg(0.30, 0.20, 0.5)), 0.25, 1e-9)                 # M/G 30%, 20% 할인 → 25%
    assert margin_adjust_table(0.30, 0.5, (0.20,)).iloc[0]["분담 의무(A)"] == 1000
    assert approx(float(applied_mg(0.20, 0.50, 0.5)), -0.10, 1e-9)


def test_product_margin_and_sga_examples():
    L = pnl_lines(100.0, 0.0, 0.20, 0.0, 0.0, Assumptions(), "공동판촉할인")
    assert approx(L["상품이익"][0] / L["총매출"][0], 0.182, 0.001)                    # 상품이익률 18.2%
    L = pnl_lines(300.0, 0.0, 0.20, 0.0, 0.0, Assumptions(), "공동판촉할인")
    assert approx(L["광고판촉비"][0], 9.0, 0.05) and approx(L["지급수수료"][0], 4.36, 0.01)


def test_base_sales_from_share():
    _, _, A, _ = setup()
    assert approx(A.base_for("가정용품"), A.store_monthly * 0.112, 1e-6)
    assert A.base_for("해외유명브랜드") > A.base_for("남성의류") * 5


# ── ① 우회 차단 ──
def _camp(**kw):
    return offline_marketer({"대상상품군": "잡화", "원인가설": "구매단가"}).model_copy(update=kw)


def test_marketing_cost_cannot_be_zero():
    _, _, A, vol = setup()
    from finance import ad_cost
    auto = ad_cost(None, A.base_for("잡화"), 1.0, A)                                    # 잡화 4주 ≈ 500만 원
    c, notes = enforce_rules(_camp(마케팅비용_억원=0.0), None, A)
    assert approx(c.마케팅비용_억원, auto, 1e-6) and notes and approx(auto, 0.05, 0.001)
    ev = evaluate(CampaignInput("t", "잡화", "사은행사", 0.03, 0.05, 0.0), A, vol["잡화"])
    assert approx(ev["summary"]["광고비"], auto, 1e-9)                                  # 엔진도 0억을 무시
    ev = evaluate(CampaignInput("t", "잡화", "사은행사", 0.03, 0.05, 0.0), replace(A, marketing_cost=0.08), vol["잡화"])
    assert ev["summary"]["광고비"] == 0.08                                              # 확정 광고비는 그대로


def test_ad_cost_scales_with_category_size_and_period():
    from finance import promo_spend
    _, _, A, _ = setup()
    B_j, B_l, m = A.base_for("잡화"), A.base_for("해외유명브랜드"), A.margins["잡화"]
    ad = lambda B, f: promo_spend(B, 0.0, m, 0.03, None, A, "사은행사", f)["캠페인 광고비"]  # noqa: E731
    assert ad(B_l, 1.0) > ad(B_j, 1.0) * 2                                             # 큰 상품군일수록 많이
    assert approx(ad(B_j, 1 / 28) - A.ad_fixed, (ad(B_j, 1.0) - A.ad_fixed) / 28, 1e-9)  # 매체비는 기간에 비례
    assert ad(B_j, 1 / 28) >= A.ad_fixed                                                # 제작비는 하루짜리도 듦


def test_growth_just_below_20_is_still_capped():
    _, _, A, vol = setup()
    ev = evaluate(CampaignInput("t", "잡화", "사은행사", 0.03, 0.199, A.marketing_cost), A, vol["잡화"])
    assert ev["verdict"] == "반려"
    assert any(not x["통과"] and "반응계수" in x["기준"] for x in ev["checks"])
    assert any(not x["통과"] and "변동성" in x["기준"] for x in ev["checks"])


def test_growth_cannot_rise_on_revision():
    _, _, A, _ = setup()
    prev = _camp(예상매출증가율_퍼센트=8.0)
    c, _ = enforce_rules(_camp(할인율_퍼센트=5.0, 예상매출증가율_퍼센트=12.0), prev, A)
    assert c.예상매출증가율_퍼센트 == 8.0


def test_copy_over_90_chars_is_cut():
    _, _, A, _ = setup()
    c, notes = enforce_rules(_camp(문구="가" * 91), None, A)
    assert len(c.문구) <= 90 and notes


# ── ②③⑤⑦ 판정 ──
def test_pnl_consistency_and_two_month():
    _, _, A, vol = setup()
    ev = evaluate(CampaignInput("t", "잡화", "사은행사", 0.03, 0.06, A.marketing_cost), A, vol["잡화"])
    p = ev["pnl"].set_index(ev["pnl"]["항목"].str.strip())["증감액"]
    s = ev["summary"]
    assert abs(p["영업이익"] - s["증분영업이익"]) < 1e-9
    assert abs(p["매출이익"] - p["판매관리비"] - p["영업이익"]) < 1e-9
    assert abs(s["증분영업이익"] - s["앞당김"] - s["잠식"] - s["증분영업이익_2개월"]) < 1e-9
    assert 0 <= s["흑자확률"] <= 1


def test_cfo_alternatives_maximize_profit():
    _, _, A, vol = setup()
    alt_h = best_alternative(CampaignInput("t", "가정용품", "공동판촉할인", 0.10, 0.15, A.marketing_cost), A, vol["가정용품"])
    alt_j = best_alternative(CampaignInput("t", "잡화", "공동판촉할인", 0.10, 0.15, A.marketing_cost), A, vol["잡화"])
    assert alt_h is None                                         # 저마진(M/G 18%): 할인형으로는 승인안 없음
    assert alt_j["혜택유형"] == "사은행사" and alt_j["할인율"] == 0.03   # 혜택 순서와 무관하게 2개월 이익이 가장 큰 안
    ev = evaluate(CampaignInput("t", "잡화", "사은행사", alt_j["할인율"], alt_j["증가율"], A.marketing_cost), A, vol["잡화"])
    assert ev["verdict"] == "통과" and ev["summary"]["감가상각비"] == 0


# ── ⑨⑩ 진단·보정 ──
def test_z_slump_and_pc_cause():
    d, dg, _, _ = setup()
    assert all(z >= 1 for z in dg.table.loc[dg.table["상태"] == "부진", "부진z"])
    assert [t["대상상품군"] for t in dg.targets] == ["가정용품", "잡화"]
    assert all(t["원인근거"].startswith("매입PC") for t in dg.targets)
    pc = pd.DataFrame({"매입부문": ["A", "A", "B"], "매입팀": ["t1", "t1", "t2"], "매입PC": ["p1", "p2", "p3"],
                       "구매고객수(금년)": [90, 100, 50], "구매고객수(전년)": [100, 100, 50],
                       "구매금액(금년)": [900, 1200, 400], "구매금액(전년)": [1000, 1000, 500]})
    x, _ = pc_status(pc)
    assert x.loc[0, "원인"].startswith("고객수") and x.loc[2, "원인"].startswith("객단가")


def test_calibration_moves_toward_actuals():
    d, _, A, _ = setup()
    table, resp, factors = calibration.calibrate(d.actuals, A)
    assert resp["사은행사"] < A.response["사은행사"]
    assert approx(resp["사은행사"], (2.5 * 2 + 2.2 + 2.4) / 4, 1e-9)
    assert factors["에누리쿠폰"] < A.factors["에누리쿠폰"]


# ── ⑬ PDF ──
def test_pdf_parser_matches_manual_tables():
    import make_data_excel as M
    from release_parser import parse_release
    r = parse_release(ROOT / "data" / "원본_2026-09_주요유통업체매출동향.pdf")
    assert r["growth"] == M.GROWTH and r["share"] == M.SHARE and r["purchase"] == M.PURCHASE and r["channel"] == M.CHANNEL


# ── ⑧⑪ 에이전트 루프 (가짜 Claude) ──
class FakeClient:
    """messages.parse(구조화 출력)와 messages.create(도구 사용)를 흉내. fail_parse=n 이면 처음 n번의 parse 호출을 실패시킴."""
    def __init__(self, fail_parse=0):
        self.fail_parse = fail_parse
        self.tool_turn = {}
        self.messages = SimpleNamespace(parse=self.parse, create=self.create)

    def parse(self, model, max_tokens, system, messages, output_format, output_config):
        if self.fail_parse > 0:
            self.fail_parse -= 1
            raise ConnectionError("일시 장애")
        from agents import CFOOutput, DiagComment, DiagOutput
        usage = SimpleNamespace(input_tokens=100, output_tokens=50)
        if output_format is DiagOutput:
            out = DiagOutput(전체요약="요약", 코멘트=[DiagComment(상품군="가정용품", 진단코멘트="코멘트")])
        elif output_format is CFOOutput:
            out = CFOOutput(판정사유="사유", 마케터에게="지시")
        elif output_format.__name__ == "Campaign" and messages[0]["content"].startswith("진단 결과"):   # 1차안(도구 없이)
            cat = "가정용품" if "가정용품" in messages[0]["content"][:200] else "잡화"
            out = offline_marketer({"대상상품군": cat, "원인가설": "구매단가"})
        elif output_format.__name__ == "Campaign":       # 문구가 길어 다시 쓰게 한 요청
            import json
            txt = messages[0]["content"]
            j = json.loads(txt[txt.index("{"):])
            j["문구"] = "[백화점 A] 이번 달 사은 행사에 초대합니다."
            out = output_format(**j)
        else:
            raise ValueError(output_format)
        return SimpleNamespace(parsed_output=out, stop_reason="end_turn", usage=usage)

    def create(self, model, max_tokens, system, tools, messages, output_config):
        key = messages[0]["content"][:120]
        turn = self.tool_turn.get(key, 0)
        self.tool_turn[key] = turn + 1
        usage = SimpleNamespace(input_tokens=200, output_tokens=80)
        cat = "가정용품" if "가정용품" in messages[0]["content"] else "잡화"
        if turn == 0:   # 먼저 도구로 시뮬레이션
            blk = SimpleNamespace(type="tool_use", id="t1", name="simulate_campaign",
                                  input={"혜택유형": "사은행사", "할인율_퍼센트": 3, "예상매출증가율_퍼센트": 6})
            return SimpleNamespace(content=[blk], usage=usage, stop_reason="tool_use")
        assert messages[-1]["role"] == "user" and messages[-1]["content"][0]["type"] == "tool_result"
        # 광고비 0억·할인율 2%(정책 범위 밖)·91자 문구로 우회 시도 → 입력 규칙이 막아야 함
        camp = offline_marketer({"대상상품군": cat, "원인가설": "구매단가"}).model_copy(
            update={"혜택유형": "사은행사", "할인율_퍼센트": 2.0, "예상매출증가율_퍼센트": 6.5, "마케팅비용_억원": 0.0, "문구": "나" * 91})
        blk = SimpleNamespace(type="tool_use", id="t2", name="submit_campaign", input=camp.model_dump())
        return SimpleNamespace(content=[blk], usage=usage, stop_reason="tool_use")


def test_mock_llm_full_loop_with_tools_and_rules():
    from dataclasses import replace as _rp
    _, dg, A, _ = setup()
    out = run_pipeline(dg, A, log=lambda *a: None, client=FakeClient())
    assert out["mode"].startswith("Claude")
    for r in out["results"]:
        assert r["rounds"][0]["campaign"].혜택유형 == "공동판촉할인"          # 1차안은 도구 없이
        for x in r["rounds"][1:]:                                            # 재제안은 도구로 낸 안 + 입력 규칙
            c = x["campaign"]
            from finance import ad_cost
            wk = min(max(float(c.기간_주 or 4), 1 / 7), 4)
            assert approx(c.마케팅비용_억원, ad_cost(None, A.base_for(c.대상상품군), wk / 4, A), 1e-6)
            assert c.할인율_퍼센트 == 3.0 and len(c.문구) <= 90
    assert any(x["단계"].startswith("마케팅팀(도구") for x in out["llm_log"])


def test_mock_llm_failure_falls_back():
    _, dg, A, _ = setup()
    out = run_pipeline(dg, A, log=lambda *a: None, client=FakeClient(fail_parse=3))   # 진단 단계 3회 연속 실패
    assert any("① 진단" in f and "대체됨" in f for f in out["fallbacks"])
    assert sum(1 for x in out["llm_log"] if x["결과"].startswith("실패")) == 3
    assert out["results"]


# ── 마케팅 설정·담당 카테고리 지정 ──
def _run(focus=None, client=None, **brief_kw):
    from brief import MarketingBrief
    d = load_excel(DATA)
    dg = run_diagnosis(d, focus=focus)
    A = Assumptions(shares=dict(zip(dg.table["상품군"], dg.table["최근월비중"])))
    vol = dict(zip(dg.table["상품군"], dg.table["상대변동성"]))
    out = run_pipeline(dg, A, use_llm=False if client is None else None, log=lambda *a: None, client=client,
                       brief=MarketingBrief(**brief_kw), focus=focus)
    return out, A, vol


def _fingerprint(out):
    return [(r["target"]["대상상품군"], r["conclusion"],
             [(x["campaign"].model_dump_json(), x["eval"]["verdict"], round(x["eval"]["summary"]["증분영업이익_2개월"], 9))
              for x in r["rounds"]]) for r in out["results"]]


def test_default_brief_matches_previous_results():
    _, dg, A, _ = setup()
    old = run_pipeline(dg, A, use_llm=False, log=lambda *a: None)
    new, _, _ = _run()
    assert _fingerprint(old) == _fingerprint(new)
    assert [t["대상상품군"] for t in dg.targets] == ["가정용품", "잡화"]
    # 할인형만: 가정용품(M/G 18%)은 승인안 없음, 잡화는 공동판촉할인 10% 반려 → 사은행사 3% 승인
    assert [r["passed"] for r in new["results"]] == [False, True]
    assert [(x["campaign"].혜택유형, x["campaign"].할인율_퍼센트) for x in new["results"][1]["rounds"]] == [("공동판촉할인", 10.0), ("사은행사", 3.0)]
    assert all(t["선정방식"] == "자동(부진)" and t["캠페인과제"] == "부진 회복" for t in dg.targets)


def test_focus_good_category_is_growth_task():
    d = load_excel(DATA)
    for cat in ("식품", "여성캐주얼"):
        dg = run_diagnosis(d, focus=[cat])
        assert len(dg.targets) == 1 and dg.targets[0]["대상상품군"] == cat
        t = dg.targets[0]
        assert t["선정방식"] == "담당자 지정" and t["캠페인과제"] == "추가 신장" and "여지" in t["원인설명"]


def test_focus_unknown_category_raises():
    d = load_excel(DATA)
    try:
        run_diagnosis(d, focus=["없는상품군"])
    except ValueError:
        return
    raise AssertionError("ValueError가 나야 함")


def test_allowed_benefits_limit_marketer_and_cfo():
    out, _, _ = _run(allowed_benefits=["에누리쿠폰"])
    for r in out["results"]:
        for x in r["rounds"]:
            assert x["campaign"].혜택유형 == "에누리쿠폰"
            for f in x["eval"]["fixes"]:
                if f["칸"] == "혜택 유형":
                    assert f["권장값"] == "에누리쿠폰"
                if f["권장값"] in ("공동판촉할인", "카드청구할인", "사은행사", "포인트"):
                    assert "허용 범위 밖" in f["칸"]
        if r["needs_review"]:
            assert "담당자 확인 필요" in r["conclusion"]


def test_tool_schema_keys_are_ascii_and_round_trip():
    """API 규칙: 도구 input_schema 속성 이름은 ^[a-zA-Z0-9_.-]{1,64}$ — 한글 키면 BadRequest."""
    import re
    from agents import Campaign, tool_schema, from_tool_input
    sch = tool_schema(Campaign.model_json_schema())
    def keys(x):
        if isinstance(x, dict):
            for k, v in x.items():
                if k == "properties":
                    yield from v.keys()
                yield from keys(v)
        elif isinstance(x, list):
            for v in x:
                yield from keys(v)
    ks = list(keys(sch))
    assert ks and all(re.fullmatch(r"[a-zA-Z0-9_.-]{1,64}", k) for k in ks), ks
    camp = offline_marketer({"대상상품군": "잡화", "원인가설": "구매단가"})
    en = {k: v for k, v in camp.model_dump().items()}
    from agents import TOOL_KEYS
    def to_en(x):
        return {TOOL_KEYS.get(k, k): to_en(v) for k, v in x.items()} if isinstance(x, dict) else x
    assert Campaign.model_validate(from_tool_input(to_en(en))) == camp


def test_company_name_and_cfo_units():
    from agents import normalize_company
    from finance import summarize_for_llm
    assert normalize_company("[A백화점] 기획전, A 백화점에서 만나보세요.", "백화점 A") == "[백화점 A] 기획전, 백화점 A에서 만나보세요."
    ev = evaluate(CampaignInput("x", "잡화", "사은행사", 0.055, 0.08, 0.05), Assumptions(marketing_cost=0.05), 2.1)
    s = summarize_for_llm(ev)
    assert s["캠페인"]["할인율"] == "5.50%" and s["캠페인"]["캠페인광고비"] == "500만 원"
    assert "앞당김" not in str(s) and s["요약"]["증가율상한"].endswith("%")


class ChannelFake(FakeClient):
    """허용 목록 밖 채널(TV 광고·라디오)과 광고비 0억을 내는 가짜 Claude."""
    def create(self, model, max_tokens, system, tools, messages, output_config):
        r = super().create(model, max_tokens, system, tools, messages, output_config)
        for b in r.content:
            if b.name == "submit_campaign":
                b.input = {**b.input, "채널": "TV 광고·라디오·알림톡", "마케팅비용_억원": 0.0}
        return r


def test_channels_outside_allowed_are_filtered():
    out, _, _ = _run(client=ChannelFake(), channels=["알림톡", "앱 푸시"])
    for r in out["results"]:
        for x in r["rounds"]:
            chs = x["campaign"].채널.split("·")
            assert chs and all(c in ("알림톡", "앱 푸시") for c in chs), x["campaign"].채널


def test_banned_words_removed_and_missing_must_recorded():
    from agents import offline_marketer
    from brief import MarketingBrief
    _, _, A, _ = setup()
    b = MarketingBrief(banned_words="할인", must_words="신상품 선공개")
    camp = offline_marketer({"대상상품군": "잡화", "원인가설": "구매단가"}).model_copy(
        update={"문구": "[롯데백화점] 잡화 10% 할인! 이번 달 매장에서 만나보세요."})
    c, notes = enforce_rules(camp, None, A, b)
    assert "할인" not in c.문구
    assert any("금지어" in n for n in notes) and any("꼭 넣을 말 누락" in n for n in notes)


def test_partner_share_overrides_dept_share():
    from dataclasses import replace
    from agents import to_input
    out, A, vol = _run(partner_share=0.3)
    x = out["results"][0]["rounds"][0]
    assert x["campaign"].혜택유형 == "공동판촉할인"
    ref = evaluate(to_input(x["campaign"]), replace(A, dept_share=0.3), vol[x["campaign"].대상상품군])
    assert approx(x["eval"]["summary"]["증분영업이익_2개월"], ref["summary"]["증분영업이익_2개월"], 1e-9)
    base = evaluate(to_input(x["campaign"]), A, vol[x["campaign"].대상상품군])
    assert not approx(base["summary"]["증분영업이익_2개월"], ref["summary"]["증분영업이익_2개월"], 1e-6)


def test_short_campaign_growth_converted_to_month():
    from agents import to_input
    camp = offline_marketer({"대상상품군": "잡화", "원인가설": "구매단가"}).model_copy(update={"예상매출증가율_퍼센트": 10.0})
    assert approx(to_input(camp, weeks=2).growth, 0.05, 1e-12)
    out, _, _ = _run(weeks=2)
    assert approx(out["results"][0]["rounds"][0]["eval"]["campaign"]["growth"], 0.075, 1e-12)   # 마케터 15% → 월 7.5%


def test_ad_budget_fixed_by_brief():
    out, _, _ = _run(client=ChannelFake(), ad_budget=0.08)
    for r in out["results"]:
        for x in r["rounds"]:
            assert x["campaign"].마케팅비용_억원 == 0.08 and x["eval"]["summary"]["광고비"] == 0.08


# ── 판촉 예산 ──
def test_promo_budget_limits_approval():
    out, A, _ = _run(promo_budget=0.5)
    res = {r["target"]["대상상품군"]: r for r in out["results"]}
    # 5,000만 원이면 잡화 사은행사 3%(판촉비 약 4,865만 원)만 가능 → 잡화에 배정, 가정용품은 승인 안 됨
    assert not res["가정용품"]["passed"]
    fin = res["잡화"]["rounds"][-1]["eval"]
    assert fin["verdict"] == "통과" and fin["summary"]["판촉비"] <= 0.5
    assert any(c["기준"] == "판촉비 ≤ 판촉 예산" and c["통과"] for c in fin["checks"])
    for r in out["results"]:
        for x in r["rounds"]:
            for f in x["eval"]["fixes"]:
                if f["칸"] in ("혜택 유형", "할인율·혜택 비율"):
                    assert "캠페인 보류" != f["권장값"]


def test_promo_spend_components_match_pnl():
    from finance import pnl_lines, promo_spend
    _, _, A, _ = setup()
    B, m = A.base_for("잡화"), A.margins["잡화"]
    sp = promo_spend(B, 0.0648, m, 0.03, A.marketing_cost, A, "사은행사")
    L = pnl_lines(B, 0.0648, m, 0.03, A.marketing_cost, A, "사은행사")
    assert approx(sp["매출차감액"], L["매출차감액"][1], 1e-9) and sp["공동판촉 분담액"] == 0.0
    sp3 = promo_spend(B, 0.15, m, 0.10, A.marketing_cost, A, "공동판촉할인")
    assert sp3["공동판촉 분담액"] > 0 and sp3["매출차감액"] == 0.0


def test_no_budget_means_no_budget_check():
    out, _, _ = _run()
    for r in out["results"]:
        for x in r["rounds"]:
            assert all("판촉 예산" not in c["기준"] for c in x["eval"]["checks"])


def test_benefit_label():
    from wording import benefit_label
    assert benefit_label("사은행사", 3.0) == "사은행사 3%"


# ── 조건 안에 승인안이 없을 때도 CFO가 무엇을 바꿀지 제시 ──
def test_budget_first_gives_best_plan_within_budget():
    """예산 최우선: 예산 안 승인안이 없으면 반려로 끝내지 않고, 예산 안 최선안을 최종안으로 만들어 결과를 보여 줌."""
    for bud in (0.18, 0.09):
        out, _, _ = _run(focus=["여성캐주얼"], promo_budget=bud)
        r = out["results"][0]
        last = r["rounds"][-1]
        assert not r["needs_review"]
        assert r["passed"] or r["budget_best"], (bud, r["conclusion"])
        assert last["eval"]["summary"]["판촉비"] <= bud + 1e-9               # 최종안은 반드시 예산 안
        assert all("판촉 예산" not in f["칸"] for f in last["eval"]["fixes"])  # 예산 증액을 조건으로 내걸지 않음
        if r["budget_best"]:
            assert "최선안" in r["conclusion"] and "2개월" in r["conclusion"]


def test_budget_fit_limited_run_label():
    from finance import period_label
    assert period_label(4) == "" and period_label(2) == "2주" and period_label(3 / 7) == "3일 한정"


def test_no_feasible_plan_reports_minimum_spend():
    out, _, _ = _run(focus=["잡화"], allowed_benefits=["에누리쿠폰"], promo_budget=0.01)
    r = out["results"][0]
    reason = r["rounds"][-1]["eval"]["fixes"][0]["이유"]
    assert "판촉비" in reason and "필요" in reason
    # 하루만 해도 예산 초과 → 예산 안 최선은 '이번엔 집행하지 않음'으로 명시
    assert r["budget_hold"] and "집행하지 않음" in r["conclusion"] and "필요" in r["conclusion"]


def test_short_campaign_costs_only_campaign_period():
    from finance import promo_spend
    _, _, A, _ = setup()
    B, m = A.base_for("잡화"), A.margins["잡화"]
    full = promo_spend(B, 0.0, m, 0.03, A.marketing_cost, A, "사은행사", 1.0)
    half = promo_spend(B, 0.0, m, 0.03, A.marketing_cost, A, "사은행사", 0.5)
    assert approx(half["매출차감액"], full["매출차감액"] / 2, 1e-9)       # 2주면 사은품 비용도 절반
    assert approx(half["캠페인 광고비"] - A.ad_fixed, (full["캠페인 광고비"] - A.ad_fixed) / 2, 1e-9)   # 매체비만 기간 비례


def test_alternatives_respect_budget_and_period():
    from finance import best_alternative
    _, _, A0, vol = setup()
    for bud in (0.3, 0.45, 0.7):
        A = A0.__class__(**{**A0.__dict__, "promo_budget": bud})
        camp = CampaignInput("t", "잡화", "공동판촉할인", 0.10, 0.15, A.marketing_cost)
        alt = best_alternative(camp, A, vol["잡화"])
        if alt is not None:
            assert alt["판촉비"] <= bud + 1e-9 and 1 <= alt["기간"] <= 4 and alt["영업이익_2개월"] >= 0


def test_least_loss_reports_breakeven_and_cap():
    from finance import least_loss
    _, _, A, vol = setup()
    camp = CampaignInput("t", "여성캐주얼", "에누리쿠폰", 0.10, 0.15, A.marketing_cost)
    ll = least_loss(camp, A, vol["여성캐주얼"], ["에누리쿠폰", "사은행사"])
    assert ll is not None and ll["혜택유형"] in ("에누리쿠폰", "사은행사")
    assert ll["증가율"] <= ll["상한"] + 1e-9 and "손익분기" in ll and "판촉비" in ll


# ── 판촉 예산 = 전체 합계 한도 ──
def test_total_budget_is_shared_across_categories():
    for bud in (0.5, 1.2, 2.6):
        out, _, _ = _run(promo_budget=bud)
        used = sum(r["rounds"][-1]["eval"]["summary"]["판촉비"] for r in out["results"] if r["passed"])
        assert used <= bud + 1e-9, (bud, used)
        assert out["budget_plan"]["전체"] == bud and abs(out["budget_plan"]["사용"] - used) < 1e-9


def test_total_budget_goes_to_higher_profit_first():
    from finance import allocate_budget
    _, dg, A0, vol = setup()
    A = A0.__class__(**{**A0.__dict__, "promo_budget": 0.5})
    plan = allocate_budget([(c, vol[c]) for c in ("가정용품", "잡화")], A)
    assert plan["합계"] <= 0.5 + 1e-9
    chosen = [x for x in plan["선택"].values() if x]
    # 둘 다 할 수 없으면 2개월 이익이 더 큰 쪽 하나
    assert len(chosen) == 1 and chosen[0]["영업이익_2개월"] >= 0


# ── 사은 계획 회신 양식 (주차별) ──
def test_plan_table_matches_campaign_cost_and_sales():
    from promo_plan import plan_table
    out, _, _ = _run()
    _, _, A, _ = setup()
    pt = plan_table(out, A, "2026-12")
    for r in out["results"]:
        v = r["rounds"][-1]["eval"]["summary"]
        rows = pt[pt["상품군"] == r["target"]["대상상품군"]]
        assert list(rows["주차"]) == ["1주차", "2주차", "3주차", "4주차"]          # 4주면 주차별로 분리
        assert approx(rows["평시 매출"].sum() / 100, v["기준매출"], 0.01)          # 주차 합 = 월 매출
        sp = v["판촉비내역"]
        assert approx(rows["프로모션비용 계"].sum() / 100, sp["매출차감액"] + sp["공동판촉 분담액"], 0.01)
        assert approx((rows["프로모션비용 계"].sum() + rows["광고비·시설 투자비"].sum()) / 100, v["판촉비"], 0.01)


def test_plan_table_week_split_and_checks():
    from promo_plan import week_spans
    assert week_spans("2026-12", 4)[-1] == ("12/22~12/31", 10)
    assert [d for _, d in week_spans("2026-12", 2)] == [7, 7] and week_spans("2026-12", 3 / 7) == [("12/1~12/3", 3)]
    from promo_plan import plan_table
    _, _, A, _ = setup()
    out, _, _ = _run(brands="신규 입점 브랜드")
    assert set(plan_table(out, A, "2026-12")["작성 점검"]) == {"충족"}
    out, _, _ = _run()
    assert all("참여 브랜드 미기재" in x for x in plan_table(out, A, "2026-12")["작성 점검"])


def test_budget_hold_is_not_in_plan_and_prev_promo_is_optional():
    from brief import MarketingBrief
    from promo_plan import plan_table
    assert MarketingBrief().is_default() and not MarketingBrief(prev_promo=20.0).is_default()
    _, _, A, _ = setup()
    out, _, _ = _run(promo_budget=0.5)            # 잡화 사은행사 3% 배정 후 남는 135만 원 < 광고비 500만 원 → 가정용품 집행하지 않음
    assert next(r for r in out["results"] if r["target"]["대상상품군"] == "가정용품")["budget_hold"]
    pt = plan_table(out, A, "2026-12")
    assert "가정용품" not in set(pt["상품군"])                                    # 집행하지 않음은 계획에서 제외


def test_breakeven_is_exact():
    from finance import op_delta2
    _, _, A, _ = setup()
    m, om = 0.25, A.other_margin("잡화")
    for d in (0.05, 0.10):
        for w in (4, 1):
            be = op_breakeven(1.8, m, d, 0.05, A, "공동판촉할인", om, w / 4)
            assert abs(float(op_delta2(1.8, be * w / 4, m, d, 0.05, A, "공동판촉할인", om, f=w / 4))) < 1e-6



def test_risk_caution_keeps_verdict_and_tipping_points_are_exact():
    """흑자 확률이 낮은 승인안은 판정은 승인 그대로, '위험 주의'만 붙음. 전환점에서는 2개월 손익이 정확히 0."""
    from dataclasses import replace
    from finance import op_delta2, tipping_text
    d, _, A, vol = setup()
    A, _ = calibration.apply(d.actuals, A)
    ev = evaluate(CampaignInput("t", "잡화", "사은행사", 0.03, 0.0648, 0.05), A, vol["잡화"])
    v = ev["summary"]
    assert ev["verdict"] == "통과" and v["흑자확률"] < 0.7 and v["위험주의"]
    assert tipping_text(v).startswith("다음 중 하나만 바뀌어도 손실")
    B, m, om = A.base_for("잡화"), A.margins["잡화"], A.other_margin("잡화")
    tp = {r["항목"]: r["전환점"] for r in v["전환점"]}
    assert abs(float(op_delta2(B, 0.0648, m, 0.03, None, replace(A, pull_forward=tp["수요 선점률"]), "사은행사", om))) < 1e-9
    assert abs(float(op_delta2(B, 0.0648, m, 0.03, None, replace(A, cannibalization=tp["타 상품군 잠식률"]), "사은행사", om))) < 1e-9
    fm = tp["사은품 원가율"] / A.factors["사은행사"]
    assert abs(float(op_delta2(B, 0.0648, m, 0.03, None, A, "사은행사", om, fm=fm))) < 1e-9
    # 반려안에는 위험 주의를 붙이지 않음
    ev2 = evaluate(CampaignInput("t", "가정용품", "사은행사", 0.03, 0.0648, 0.05), A, vol["가정용품"])
    assert ev2["verdict"] == "반려" and not ev2["summary"]["위험주의"]
    assert tipping_text(ev2["summary"]).startswith("다음 중 하나가 되면 이익")

if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("통과", name)
