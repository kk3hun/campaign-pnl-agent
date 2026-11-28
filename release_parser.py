"""⑬ 산업통상부 「주요 유통업체 매출동향」 PDF → 엑셀 표 자동 추출.

새 달 보도자료 PDF만 넣으면 백화점 상품군 증감률·비중·구매지표와 업태별 증감률을 뽑아 엑셀을 갱신한다.
    python make_data_excel.py --pdf data/원본_2026-10_주요유통업체매출동향.pdf
표 모양(행 이름·열 개수)이 바뀌면 오류를 내고 멈춤 — 조용히 틀린 값을 쓰지 않게.
"""
from __future__ import annotations

import re

CATS7 = ["잡화", "여성정장", "여성캐주얼", "남성의류", "아동스포츠", "가정용품", "해외유명브랜드"]
CHANNEL_ROWS = [("전체", "전체유통"), ("오프라인", "오프라인"), ("대형마트", "대형마트"), ("백화점", "백화점"),
                ("편의점", "편의점"), ("SSM", "SSM"), ("온라인", "온라인")]
NUM = re.compile(r"^[△▲-]?\d+(\.\d+)?$")
MONTH = re.compile(r"^[’'‘]?(?:(\d{2})\.)?\s*(\d{1,2})월$")


def _tokens(text: str) -> list[str]:
    toks = []
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        m = re.match(r"^([’'‘]\d{2}\.)\s*(\d{1,2}월)$", line)       # "’25. 9월" 한 줄
        if m:
            toks.append(m.group(1) + m.group(2))
            continue
        toks.extend(line.split())
    return toks


def _num(t: str) -> float:
    return -float(t[1:]) if t[0] in "△▲" else float(t)


def _month_rows(toks: list[str], width: int, start_year: int | None = None) -> list[tuple[str, list[float]]]:
    """'N월' 라벨 뒤에 숫자 width개가 오는 행들을 차례로 읽음. ’YY. 표기가 나오면 연도 갱신."""
    rows, year, i = [], start_year, 0
    while i < len(toks):
        m = MONTH.match(toks[i])
        if m:
            vals, j = [], i + 1
            while j < len(toks) and NUM.match(toks[j]) and len(vals) < width:
                vals.append(_num(toks[j]))
                j += 1
            if len(vals) == width:
                if m.group(1):
                    year = 2000 + int(m.group(1))
                rows.append((m.group(2), vals, year))
                i = j
                continue
        i += 1
    out, prev_mo = [], None
    for mo, vals, yr in rows:
        mo = int(mo)
        if yr is None:
            raise ValueError("연도를 알 수 없는 월 행이 있음")
        out.append((f"{yr:04d}-{mo:02d}", vals))
        prev_mo = mo
    return out


def _fix_years(rows):
    """’YY. 표기는 첫 행·연초에만 나오므로, 월이 줄어들면 연도를 올림."""
    fixed, year, last = [], None, None
    for key, vals in rows:
        y, m = int(key[:4]), int(key[5:])
        if year is None or (y != year and last is not None and m < last and y == year):
            year = y
        if last is not None and m < last and y == year:
            year += 1
        year = max(year, y)
        fixed.append((f"{year:04d}-{m:02d}", vals))
        last = m
    return fixed


def _after(text: str, start: str, end: str | None = None) -> str:
    a = text.index(start)
    b = text.index(end, a) if end and end in text[a:] else len(text)
    return text[a:b]


def parse_release(pdf_path) -> dict:
    import pymupdf
    doc = pymupdf.open(pdf_path)
    pages = [p.get_text() for p in doc]
    full = "\n".join(pages)

    dept = _after(full, "□ 백화점", "□ 편의점")
    toks = _tokens(dept)
    # 1) 상품군별 증감률: 월 + 10개(7개 상품군, 비식품 소계, 식품, 합계)
    growth_part = _tokens(_after(dept, "상품군별 매출증감률", "전년동기 대비"))
    growth = _fix_years(_month_rows(growth_part, 10, None))
    if len(growth) < 12:
        raise ValueError(f"상품군 증감률 행이 {len(growth)}개 — 표 모양이 바뀐 듯함")
    last_year = int(growth[-1][0][:4])
    # 2) 상품군별 비중: 월 + 10개(7개 상품군, 소계, 식품, 합계)
    share_part = _tokens(_after(dept, "상품군별 매출 비중", "구매건수"))
    share = [(f"{last_year:04d}-{k[5:]}", v) for k, v in _month_rows(share_part, 10, last_year)]
    # 3) 구매건수·구매단가·점포당 매출: 이름 + 12개
    purch_part = _tokens(_after(dept, "구매건수ㆍ구매단가", "점포 수"))
    purchase = {}
    for name in ("구매건수", "구매단가", "점포당"):
        # 표 제목에도 같은 단어가 있으므로, 바로 뒤(또는 '매출' 다음)에 숫자가 오는 행 이름만 인정
        cand = [i for i, t in enumerate(purch_part) if t == name and (
            (i + 1 < len(purch_part) and NUM.match(purch_part[i + 1])) or
            (i + 2 < len(purch_part) and purch_part[i + 1].startswith("매출") and NUM.match(purch_part[i + 2])))]
        if not cand:
            raise ValueError(f"'{name}' 행을 찾지 못함")
        i = cand[0]
        vals = [_num(t) for t in purch_part[i + 1:] if NUM.match(t)][:12]
        if len(vals) != 12:
            raise ValueError(f"{name} 값이 12개가 아님")
        purchase[name] = vals
    months12 = [k for k, _ in growth[-12:]]
    # 4) 업태별 증감률(1쪽): 이름 + 12개
    ch_text = _after(full, "유통업태별", "대형마트는")
    ch_toks = _tokens(ch_text.replace("S S M", "SSM"))
    channel = {}
    for label, col in CHANNEL_ROWS:
        i = ch_toks.index(label)
        vals = []
        for t in ch_toks[i + 1:]:
            if NUM.match(t):
                vals.append(_num(t))
                if len(vals) == 12:
                    break
            elif vals:
                break
        if len(vals) != 12:
            raise ValueError(f"업태 '{label}' 값이 12개가 아님")
        channel[col] = vals

    growth_tbl = {k: v[:7] + [v[8], v[9]] for k, v in growth}                 # 7개 + 식품 + 전체
    share_tbl = {k: v[:7] + [v[8]] for k, v in share}                         # 7개 + 식품
    purchase_tbl = {m: [purchase["구매건수"][i], purchase["구매단가"][i], purchase["점포당"][i]] for i, m in enumerate(months12)}
    channel_tbl = {m: [channel[c][i] for _, c in CHANNEL_ROWS] for i, m in enumerate(months12)}
    return {"growth": growth_tbl, "share": share_tbl, "purchase": purchase_tbl, "channel": channel_tbl,
            "latest": growth[-1][0], "pages": len(pages)}
