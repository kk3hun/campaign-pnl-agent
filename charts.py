"""Plotly 대화형 차트 (Streamlit 화면용)."""
from __future__ import annotations

from wording import term
import plotly.graph_objects as go
from plotly.subplots import make_subplots

from config import CATEGORIES

BLUE, RED, GREY, GREEN, AMBER = "#23395d", "#a33a3a", "#a1a1aa", "#2f6b4f", "#b08d57"
INK = "#18181b"
STATUS_COLOR = {"부진": RED, "주의": "#d9c9a6", "관찰": "#c9c9cf", "양호": "#dcdce0", "참고(제외)": "#ececef"}


def _layout(fig, title, h=380):
    title = term(title)
    fig.update_layout(title=dict(text=title, font=dict(size=14.5, color=INK), x=0, xanchor="left"),
                      height=h, margin=dict(l=8, r=8, t=46, b=8), template="plotly_white",
                      font=dict(family="Pretendard Variable, Pretendard, Malgun Gothic, sans-serif", size=12, color="#5c5c64"),
                      paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)",
                      legend=dict(orientation="h", yanchor="bottom", y=1.0, xanchor="right", x=1, font=dict(size=11)),
                      hoverlabel=dict(font_family="Pretendard Variable, Malgun Gothic", bgcolor="#ffffff", bordercolor="#e7e7ea", font_color=INK))
    fig.update_xaxes(gridcolor="#f1f1f3", zerolinecolor="#c9c9cf", linecolor="#e7e7ea")
    fig.update_yaxes(gridcolor="#f1f1f3", zerolinecolor="#c9c9cf", linecolor="#e7e7ea")
    fig.update_traces(selector=dict(type="scatter"), line_width=2, marker_size=5)
    return fig


def channel_lines(data):
    ch = data.channel
    fig = go.Figure()
    for col, color, w in [("백화점", BLUE, 3), ("온라인", AMBER, 2), ("전체유통", GREY, 2), ("대형마트", "#7c93b5", 1.5)]:
        if col in ch.columns:
            fig.add_trace(go.Scatter(x=ch.index, y=ch[col], name=col, mode="lines+markers", line=dict(color=color, width=w)))
    return _layout(fig, "유통 업태별 전년 동월 대비 증감률(%)", 320)


def gap_bar(diag):
    t = diag.table.sort_values("최근3개월평균")
    fig = go.Figure(go.Bar(x=t["최근3개월평균"], y=t["상품군"], orientation="h",
                           marker_color=[STATUS_COLOR[s] for s in t["상태"]],
                           text=[f"{v:+.1f}% · {s}" for v, s in zip(t["최근3개월평균"], t["상태"])],
                           textposition="outside", cliponaxis=False))
    fig.add_vline(x=diag.total_avg, line_dash="dash", line_color=INK,
                  annotation_text=f"백화점 전체 {diag.total_avg:+.1f}%", annotation_position="bottom right")
    fig.update_xaxes(range=[0, float(t["최근3개월평균"].max()) * 1.4], ticksuffix="%")
    return _layout(fig, "최근 3개월 평균 증감률 (강조: 부진)", 330)


def growth_heatmap(data, highlight: str | None = None):
    g = data.growth[CATEGORIES + ["전체"]].T
    fig = go.Figure(go.Heatmap(z=g.values, x=list(g.columns), y=list(g.index), colorscale="RdBu", zmid=0,
                               text=g.values, texttemplate="%{text:.1f}", colorbar=dict(title="%")))
    if highlight in g.index:     # 내 상품군 행만 강조
        i = list(g.index).index(highlight)
        fig.add_shape(type="rect", xref="paper", x0=0, x1=1, yref="y", y0=i - 0.5, y1=i + 0.5,
                      line=dict(color=BLUE, width=3), fillcolor="rgba(0,0,0,0)")
    title = "상품군별 전년 동월 대비 증감률(%)" + (f" — {highlight} 위치" if highlight else "")
    return _layout(fig, title, 420)


def focus_lines(data, cat: str):
    """최근 12개월 상품군 vs 백화점 전체 증감률 — 상품군만 강조색."""
    g = data.growth.tail(12)
    fig = go.Figure()
    fig.add_trace(go.Scatter(x=g.index, y=g["전체"], name="백화점 전체", mode="lines+markers", line=dict(color=GREY)))
    fig.add_trace(go.Scatter(x=g.index, y=g[cat], name=cat, mode="lines+markers", line=dict(color=BLUE)))
    fig.update_yaxes(ticksuffix="%")
    return _layout(fig, f"{cat} vs 백화점 전체 — 전년 동월 대비 증감률(최근 12개월)", 330)


def share_bars(data, cat: str):
    s = data.share[cat].tail(12)
    fig = go.Figure(go.Bar(x=list(s.index), y=s.values, marker_color=BLUE, text=[f"{v:.1f}%" for v in s.values], textposition="outside"))
    fig.update_yaxes(ticksuffix="%", range=[0, float(s.max()) * 1.3])
    return _layout(fig, f"{cat} 매출 비중 추이", 280)


def purchase_lines(data):
    p = data.purchase
    fig = go.Figure()
    for col, color in [("구매건수", BLUE), ("구매단가", RED)]:
        fig.add_trace(go.Scatter(x=p.index, y=p[col], name=col, mode="lines+markers", line=dict(color=color)))
    return _layout(fig, "백화점 전체 구매건수·구매단가 증감률(%)", 320)


def profit_waterfall(ev):
    from finance import pnl_bridge
    br = pnl_bridge(ev)
    labels = [k.replace(chr(10), " ") for k, _ in br]
    vals = [v * 100 for _, v in br]          # 억 → 백만원
    fig = go.Figure(go.Waterfall(
        x=labels, measure=["relative"] * (len(br) - 1) + ["total"], y=vals,
        text=[f"{x:+,.0f}" for x in vals], textposition="outside",
        increasing=dict(marker_color=GREEN), decreasing=dict(marker_color=RED), totals=dict(marker_color=BLUE),
        connector=dict(line=dict(color="#c9c9cf"))))
    return _layout(fig, "증분 영업이익 브리지 (백만원)", 330)


def round_compare(rounds):
    """안별 예상 매출증가율 vs 손익분기 매출증가율. 예상이 손익분기보다 높아야 2개월 증분 영업이익 ≥ 0."""
    from wording import benefit_label
    names, g, be, be_txt = [], [], [], []
    for r in rounds:
        c, s = r["campaign"], r["eval"]["summary"]
        ok = r["eval"]["verdict"] != "반려"
        names.append(f"{r['round']}안 · {benefit_label(c.혜택유형, c.할인율_퍼센트).split('(')[0]}<br>"
                     f"<b style='color:{GREEN if ok else RED}'>{'승인' if ok else '반려'}</b>")
        g.append(s["기간증가율"] * 100)
        b_ = s["손익분기증가율"]
        be.append(min(b_, 1.0) * 100)
        be_txt.append("달성 불가" if b_ == float("inf") else (f"{b_ * 100:.1f}%" if b_ <= 1.0 else f"{b_ * 100:.0f}%"))
    fig = go.Figure()
    fig.add_trace(go.Bar(x=names, y=g, name="예상 매출증가율", marker_color=BLUE,
                         text=[f"{v:.1f}%" if v < 10 else f"{v:.0f}%" for v in g], textposition="outside", cliponaxis=False))
    fig.add_trace(go.Bar(x=names, y=be, name="손익분기 매출증가율", marker_color=RED,
                         text=be_txt, textposition="outside", cliponaxis=False))
    fig.update_traces(textfont=dict(size=12, color=INK))
    fig.update_yaxes(title="%", rangemode="tozero")
    fig.add_annotation(text="예상(파랑)이 손익분기(빨강)보다 높아야 2개월 증분 영업이익 ≥ 0", xref="paper", yref="paper",
                       x=0, y=1.0, xanchor="left", yanchor="bottom", showarrow=False, font=dict(size=11.5, color="#71717a"))
    fig = _layout(fig, "반려 전·후: 예상 매출증가율 vs 손익분기 매출증가율", 340)
    fig.update_layout(margin=dict(l=8, r=8, t=74, b=8), legend=dict(y=1.08))
    return fig


def tornado(df):
    """가정을 ±20% 움직였을 때 2개월 증분 영업이익(백만원)."""
    df = df.assign(**{k: df[k] * 100 for k in ("-20%", "+20%", "기준")})
    base = float(df["기준"].iloc[0]) if len(df) else 0.0
    fig = go.Figure()
    fig.add_trace(go.Bar(y=df["가정"].map(term), x=df["-20%"] - base, base=base, orientation="h", name="−20%", marker_color=RED))
    fig.add_trace(go.Bar(y=df["가정"].map(term), x=df["+20%"] - base, base=base, orientation="h", name="+20%", marker_color=BLUE))
    fig.update_layout(barmode="overlay")
    fig.add_vline(x=base, line_color=INK)
    fig.add_vline(x=0, line_color=RED, line_dash="dot")
    return _layout(fig, "민감도: 어떤 가정이 2개월 영업이익을 가장 크게 흔드나 (백만원)", 360)


def sim_hist(sim):
    p = [x * 100 for x in sim["samples"]]      # 억 → 백만원
    fig = go.Figure(go.Histogram(x=p, nbinsx=40, marker_color=BLUE))
    fig.add_vline(x=0, line_color=RED, line_dash="dash", annotation_text=f"흑자 확률 {sim['흑자확률']:.0%}")
    fig.update_xaxes(title="2개월 증분 영업이익(백만원)")
    return _layout(fig, f"증가율·M/G·사용률을 흔들어 {sim['실행횟수']:,}회 계산", 360)
