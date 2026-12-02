"""⑨ 사후 검증 루프 — 실행한 캠페인의 실적으로 예측을 점검하고 가정값(반응계수·사용률)을 보정.

'실적입력' 시트: 캠페인명, 상품군, 혜택유형, 혜택률(%), 예상증가율(%), 실제증가율(%), 실제사용률(%)(선택)
  - 실제 반응계수 = 실제증가율 ÷ 혜택률 (체험행사는 실제증가율 × 상품군 월 총매출 ÷ 참가자 수 = 1인당 증분 총매출)
  - 보정값 = (기본값 × 가중치 2 + 실적 합계) ÷ (2 + 건수)   — 실적이 쌓일수록 실적 쪽으로 이동(쓸수록 정확해짐)
  - 사용률이 비용계수인 혜택(에누리쿠폰·포인트)은 실제사용률로 같은 방식 보정
"""
from __future__ import annotations

import pandas as pd

from config import BENEFITS

PRIOR_WEIGHT = 2.0
USAGE_TYPES = ("에누리쿠폰", "포인트")


def compare(actuals: pd.DataFrame) -> pd.DataFrame:
    d = actuals.copy()
    d["오차(%p)"] = d["실제증가율(%)"] - d["예상증가율(%)"]
    d["예측 반응계수"] = d.apply(lambda r: r["예상증가율(%)"] / r["혜택률(%)"] if r["혜택률(%)"] else None, axis=1)
    d["실제 반응계수"] = d.apply(lambda r: r["실제증가율(%)"] / r["혜택률(%)"] if r["혜택률(%)"] else None, axis=1)
    return d


def calibrate(actuals: pd.DataFrame, A) -> tuple[pd.DataFrame, dict, dict, dict]:
    """반환: 보정표, 새 반응계수, 새 비용계수, 새 체험행사 1인당 증분 총매출(억원)."""
    d = compare(actuals)
    response, factors, per_person = dict(A.response), dict(A.factors), A.exp_per_person
    rows = []
    for bt, sub in d.groupby("혜택유형"):
        if bt not in BENEFITS:
            continue
        n = len(sub)
        if BENEFITS[bt]["처리"] == "투자형":
            prior = A.exp_per_person
            obs_each = [r["실제증가율(%)"] / 100 * A.base_for(r["상품군"]) / A.exp_participants for _, r in sub.iterrows()]
            obs = sum(obs_each) / n
            new = (prior * PRIOR_WEIGHT + sum(obs_each)) / (PRIOR_WEIGHT + n)
            per_person = new
            rows.append({"혜택유형": bt, "실적 건수": n, "항목": "참가자 1인당 증분 총매출(만 원)",
                         "기본값": prior * 1e4, "실적 평균": obs * 1e4, "보정값": new * 1e4})
            continue
        prior = A.response.get(bt, BENEFITS[bt]["반응계수"])
        obs = sub["실제 반응계수"].mean()
        new = (prior * PRIOR_WEIGHT + sub["실제 반응계수"].sum()) / (PRIOR_WEIGHT + n)
        response[bt] = new
        rows.append({"혜택유형": bt, "실적 건수": n, "항목": "반응계수", "기본값": prior, "실적 평균": obs, "보정값": new})
        if bt in USAGE_TYPES and "실제사용률(%)" in sub and sub["실제사용률(%)"].notna().any():
            u = sub["실제사용률(%)"].dropna() / 100
            priorf = A.factors.get(bt, BENEFITS[bt]["계수"])
            newf = (priorf * PRIOR_WEIGHT + u.sum()) / (PRIOR_WEIGHT + len(u))
            factors[bt] = newf
            rows.append({"혜택유형": bt, "실적 건수": len(u), "항목": "사용률", "기본값": priorf, "실적 평균": u.mean(), "보정값": newf})
    return pd.DataFrame(rows), response, factors, per_person


def apply(actuals: pd.DataFrame | None, A):
    """실적이 있으면 보정값을 Assumptions에 반영해 돌려줌."""
    if actuals is None or not len(actuals):
        return A, None
    table, response, factors, per_person = calibrate(actuals, A)
    A.response, A.factors, A.exp_per_person = response, factors, per_person
    return A, table
