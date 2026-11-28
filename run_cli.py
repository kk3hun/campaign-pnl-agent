"""화면 없이 한 번에 실행해 output/ 에 리포트(HTML)·검증 결과(엑셀)를 저장.
    python run_cli.py            # API 키 있으면 Claude, 없으면 오프라인
    python run_cli.py --offline  # 항상 오프라인 규칙 기반
"""
import argparse
from pathlib import Path

from agents import run_pipeline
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
    ap.add_argument("--company", default="롯데백화점", choices=["롯데백화점", "현대백화점", "신세계백화점"])
    a = ap.parse_args()

    data = load_excel(a.excel)
    diag = run_diagnosis(data)
    A = Assumptions(shares=dict(zip(diag.table["상품군"], diag.table["최근월비중"])))
    A, _ = calibration.apply(data.actuals, A)
    out = run_pipeline(diag, A, use_llm=False if a.offline else None, company=a.company)
    od = ROOT / "output"
    od.mkdir(exist_ok=True)
    (od / "캠페인_결과보고.html").write_text(build_html(diag, out, a.team, data, A), encoding="utf-8")
    (od / "캠페인_검증결과.xlsx").write_bytes(to_excel_bytes(diag, out, A, data))
    for r in out["results"]:
        print(f"- {r['target']['대상상품군']}: {r['conclusion']}")
    print("저장:", od)
