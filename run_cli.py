"""화면 없이 한 번에 실행해 output/ 에 리포트(HTML)·검증 결과(엑셀)를 저장.
    python run_cli.py            # API 키 있으면 Claude, 없으면 오프라인
    python run_cli.py --offline  # 항상 오프라인 규칙 기반
    python run_cli.py --offline --focus 여성캐주얼,잡화 --goal "신규 고객 유입" --benefits 에누리쿠폰,사은행사 --channels 알림톡,인스타그램
"""
import argparse
from pathlib import Path

from agents import run_pipeline
from brief import MarketingBrief
from config import BENEFITS, CATEGORIES, COMPANIES, DEFAULT_COMPANY, MKT_CHANNELS, MKT_GOALS
from data_loader import load_excel
from diagnosis import run_diagnosis
from finance import Assumptions
from report import build_html, to_excel_bytes
import calibration

ROOT = Path(__file__).parent

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--excel", default=str(ROOT / "data" / "백화점_매출동향_2026-09.xlsx"))
    ap.add_argument("--offline", action="store_true")
    ap.add_argument("--team", default="(팀명)")
    ap.add_argument("--company", default=DEFAULT_COMPANY, choices=list(COMPANIES), help="백화점 A = 롯데백화점 기준")
    ap.add_argument("--focus", default="", help="담당 상품군(쉼표로 구분, 최대 3개). 비우면 AI가 부진 상품군 자동 선정")
    ap.add_argument("--goal", default="AI에게 맡김", choices=MKT_GOALS)
    ap.add_argument("--benefits", default="", help=f"쓸 수 있는 혜택 유형(쉼표). 가능: {','.join(BENEFITS)}")
    ap.add_argument("--channels", default="", help=f"사용할 채널(쉼표). 가능: {','.join(MKT_CHANNELS)}")
    a = ap.parse_args()
    split = lambda s: [x.strip() for x in s.split(",") if x.strip()]  # noqa: E731
    focus = split(a.focus)[:3] or None
    bad = [x for x in split(a.benefits) if x not in BENEFITS] + [x for x in split(a.channels) if x not in MKT_CHANNELS]
    if bad:
        ap.error(f"알 수 없는 값: {', '.join(bad)}")
    kw = {"goal": a.goal}
    if split(a.benefits):
        kw["allowed_benefits"] = split(a.benefits)
    if split(a.channels):
        kw["channels"] = split(a.channels)
    brief = MarketingBrief(**kw)

    data = load_excel(a.excel)
    diag = run_diagnosis(data, focus=focus)
    A = Assumptions(shares=dict(zip(diag.table["상품군"], diag.table["최근월비중"])))
    A, _ = calibration.apply(data.actuals, A)
    out = run_pipeline(diag, A, use_llm=False if a.offline else None, company=a.company, brief=brief, focus=focus)
    od = ROOT / "output"
    od.mkdir(exist_ok=True)
    (od / "캠페인_결과보고.html").write_text(build_html(diag, out, a.team, data, A), encoding="utf-8")
    (od / "캠페인_검증결과.xlsx").write_bytes(to_excel_bytes(diag, out, A, data))
    for r in out["results"]:
        print(f"- {r['target']['대상상품군']}: {r['conclusion']}")
    print("저장:", od)
