"""엑셀 업로드 읽기·검증. 보도자료 표를 손으로 옮기다 생기는 실수(△ 표기, 월 형식, 빠진 열)를 잡고,
데이터 품질 점검표(quality)를 만들어 화면·리포트에 보여 줌."""
from __future__ import annotations

import re
from dataclasses import dataclass, field

import pandas as pd

from config import CATEGORIES

REQUIRED = {
    "상품군_증감률": CATEGORIES + ["전체"],
    "구매지표": ["구매건수", "구매단가"],
    "상품군_비중": list(CATEGORIES),
}
OPTIONAL = {"업태별_증감률": ["백화점", "온라인", "전체유통"]}
PC_COLS = ["매입부문", "매입팀", "매입PC", "구매고객수(금년)", "구매고객수(전년)", "구매금액(금년)", "구매금액(전년)"]


@dataclass
class SalesData:
    growth: pd.DataFrame      # index=월, columns=상품군+전체 (%)
    purchase: pd.DataFrame    # index=월, columns=구매건수, 구매단가, (점포당매출) (%)
    share: pd.DataFrame       # index=월, columns=상품군 (%)
    channel: pd.DataFrame | None = None   # 업태별 증감률 (선택)
    pc: pd.DataFrame | None = None        # 사내 매입PC별 구매 현황 (선택, 시트 '구매현황')
    actuals: pd.DataFrame | None = None   # 지난 캠페인 실적 (선택, 시트 '실적입력')
    meta: dict = field(default_factory=dict)
    quality: list[dict] = field(default_factory=list)   # 품질 점검 결과
    warnings: list[str] = field(default_factory=list)

    @property
    def period(self) -> str:
        return f"{self.growth.index[0]} ~ {self.growth.index[-1]}"


def _to_number(v):
    """'△1.5' → -1.5, ' 4.6 ' → 4.6, '-' → NaN"""
    if pd.isna(v):
        return float("nan")
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).strip().replace("△", "-").replace("▲", "-").replace(",", "").replace("%", "")
    try:
        return float(s)
    except ValueError:
        return float("nan")


def _norm_month(v) -> str:
    """2025-10, 2025.10, '25.10월, 2025-10-01 → 2025-10"""
    if isinstance(v, pd.Timestamp):
        return v.strftime("%Y-%m")
    s = str(v).strip()
    m = re.search(r"(\d{2,4})\D+(\d{1,2})", s)
    if not m:
        raise ValueError(f"월 형식을 읽을 수 없음: {v!r} (예: 2025-10)")
    y, mo = m.groups()
    y = int(y) + (2000 if len(y) == 2 else 0)
    return f"{y:04d}-{int(mo):02d}"


def _clean(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    df.columns = [str(c).strip().replace(" ", "") for c in df.columns]
    first = df.columns[0]
    df[first] = df[first].map(_norm_month)
    df = df.set_index(first)
    df.index.name = "월"
    df = df.apply(lambda col: col.map(_to_number))
    return df.sort_index()


def _q(check, ok, detail):
    return {"점검 항목": check, "결과": "정상" if ok else "확인 필요", "내용": detail}


def load_excel(file) -> SalesData:
    xls = pd.read_excel(file, sheet_name=None)
    missing_sheets = [s for s in REQUIRED if s not in xls]
    if missing_sheets:
        raise ValueError(f"시트가 없음: {missing_sheets}. 필요한 시트: {list(REQUIRED)}")
    frames, warnings, quality = {}, [], []
    for sheet, cols in REQUIRED.items():
        df = _clean(xls[sheet])
        miss = [c for c in cols if c not in df.columns]
        if miss:
            raise ValueError(f"[{sheet}] 열이 없음: {miss} (보도자료 상품군 이름 그대로 써야 함)")
        n_bad = int(df[cols].isna().sum().sum())
        quality.append(_q(f"{sheet}: 숫자 변환", n_bad == 0, f"{len(df)}개월 × {len(cols)}열, 읽지 못한 칸 {n_bad}개"))
        if n_bad:
            warnings.append(f"[{sheet}] 숫자로 못 읽은 칸 {n_bad}개 → 빈칸으로 처리")
        frames[sheet] = df

    g, p, s = frames["상품군_증감률"], frames["구매지표"], frames["상품군_비중"]
    if len(g) < 4:
        raise ValueError("상품군_증감률은 최소 4개월이 필요함 (최근 3개월 평균 + 추세 비교)")

    off = (s[CATEGORIES].sum(axis=1) - 100).abs()
    quality.append(_q("상품군_비중: 합계 100%", bool((off <= 0.5).all()), f"최대 오차 {off.max():.2f}%p"))
    if (off > 0.5).any():
        warnings.append(f"[상품군_비중] 합계가 100%가 아닌 달: {list(off[off > 0.5].index)}")

    months = pd.period_range(g.index[0], g.index[-1], freq="M").strftime("%Y-%m")
    gaps = sorted(set(months) - set(g.index))
    quality.append(_q("상품군_증감률: 월 연속성", not gaps, "빠진 달 없음" if not gaps else f"빠진 달 {gaps}"))
    overlap = g.index.intersection(p.index)
    quality.append(_q("구매지표: 기간 일치", len(overlap) >= 3, f"상품군 표와 겹치는 달 {len(overlap)}개"))

    # 매출 = 건수 × 단가 항등식 점검: (1+건수)(1+단가)−1 이 백화점 전체 증감률과 맞는지
    if len(overlap):
        implied = ((1 + p.loc[overlap, "구매건수"] / 100) * (1 + p.loc[overlap, "구매단가"] / 100) - 1) * 100
        err = (implied - g.loc[overlap, "전체"]).abs()
        quality.append(_q("구매지표: 매출 = 건수 × 단가", bool(err.max() <= 1.0),
                          f"전체 증감률과의 오차 최대 {err.max():.2f}%p, 평균 {err.mean():.2f}%p"))

    channel, meta = None, {}
    if "업태별_증감률" in xls:
        channel = _clean(xls["업태별_증감률"])
        common = channel.index.intersection(g.index)
        if "백화점" in channel.columns and len(common):
            diff = (channel.loc[common, "백화점"] - g.loc[common, "전체"]).abs().max()
            quality.append(_q("업태 표 ↔ 상품군 표: 백화점 값 일치", diff < 0.05, f"최대 차이 {diff:.2f}%p ({len(common)}개월)"))
    if "출처" in xls:
        mdf = xls["출처"]
        meta = dict(zip(mdf.iloc[:, 0].astype(str), mdf.iloc[:, 1].astype(str)))

    pc = None
    if "구매현황" in xls and len(xls["구매현황"].dropna(how="all")):
        raw = xls["구매현황"].copy()
        raw.columns = [str(c).strip().replace(" ", "") for c in raw.columns]
        miss = [c for c in PC_COLS if c not in raw.columns]
        if miss:
            warnings.append(f"[구매현황] 열이 없어 PC별 진단을 건너뜀: {miss}")
        else:
            raw[["매입부문", "매입팀"]] = raw[["매입부문", "매입팀"]].ffill()   # 병합 셀 대응
            for c in PC_COLS[3:]:
                raw[c] = raw[c].map(_to_number)
            pc = raw.dropna(subset=["매입PC"] + PC_COLS[3:]).reset_index(drop=True)
            quality.append(_q("구매현황: 숫자 변환", len(pc) == len(raw.dropna(subset=["매입PC"])), f"PC {len(pc)}개"))

    actuals = None
    if "실적입력" in xls and len(xls["실적입력"].dropna(how="all")):
        ac = xls["실적입력"].copy()
        need = ["캠페인명", "상품군", "혜택유형", "혜택률(%)", "예상증가율(%)", "실제증가율(%)"]
        miss = [c for c in need if c not in ac.columns]
        if miss:
            warnings.append(f"[실적입력] 열이 없어 보정을 건너뜀: {miss}")
        else:
            for c in need[3:] + (["실제사용률(%)"] if "실제사용률(%)" in ac.columns else []):
                ac[c] = ac[c].map(_to_number)
            actuals = ac.dropna(subset=need).reset_index(drop=True)
            quality.append(_q("실적입력: 숫자 변환", True, f"캠페인 {len(actuals)}건"))

    return SalesData(growth=g, purchase=p, share=s, channel=channel, pc=pc, actuals=actuals, meta=meta, quality=quality, warnings=warnings)
