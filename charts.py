"""Plotly 대화형 차트 (Streamlit 화면용)."""
from __future__ import annotations

from wording import term
import plotly.graph_objects as go
from plotly.subplots import make_subplots

from config import CATEGORIES

BLUE, RED, GREY, GREEN, AMBER = "#7c83f7", "#f27a86", "#62666d", "#4cb782", "#f2c94c"
STATUS_COLOR = {"부진": RED, "주의": "#8a7b45", "관찰": "#4a4d55", "양호": "#3a3d44", "참고(제외)": "#2a2c31"}


def _layout(fig, title, h=380):
    title = term(title)
    fig.update_layout(title=dict(text=title, font=dict(size=14, color="#f7f8f8"), x=0, xanchor="left"),
                      height=h, margin=dict(l=8, r=8, t=46, b=8), template="plotly_dark",
                      font=dict(family="Inter, Pretendard Variable, Pretendard, Malgun Gothic, sans-serif", size=12, color="#a6a8ad"),
                      paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)",
                      legend=dict(orientation="h", yanchor="bottom", y=1.0, xanchor="right", x=1, font=dict(size=11)),
                      hoverlabel=dict(font_family="Inter, Pretendard Variable, Malgun Gothic", bgcolor="#111214", bordercolor="#1f2023", font_color="#f7f8f8"))
    fig.update_xaxes(gridcolor="#1f2023", zerolinecolor="#2a2b2f", linecolor="#1f2023")
    fig.update_yaxes(gridcolor="#1f2023", zerolinecolor="#2a2b2f", linecolor="#1f2023")
    fig.update_traces(selector=dict(type="scatter"), line_width=2, marker_size=5)
    return fig


def channel_lines(data):
    ch = data.channel
    fig = go.Figure()
    for col, color, w in [("백화점", "#f7f8f8", 3), ("온라인", BLUE, 2), ("전체유통", GREY, 2), ("대형마트", AMBER, 1.5)]:
        if col in ch.columns:
            fig.add_trace(go.Scatter(x=ch.index, y=ch[col], name=col, mode="lines+markers", line=dict(color=color, width=w)))
    return _layout(fig, "유통 업태별 전년 동월 대비 증감률(%)", 320)


def gap_bar(diag):
    t = diag.table.sort_values("최근3개월평균")
    fig = go.Figure(go.Bar(x=t["최근3개월평균"], y=t["상품군"], orientation="h",
                           marker_color=[STATUS_COLOR[s] for s in t["상태"]],
                           text=[f"{v:+.1f}% · {s}" for v, s in zip(t["최근3개월평균"], t["상태"])],
                           textposition="outside", cliponaxis=False))
    fig.add_vline(x=diag.total_avg, line_dash="dash", line_color="#f7f8f8",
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
        increasing=dict(marker_color=GREEN), decreasing=dict(marker_color=RED), totals=dict(marker_color="#f7f8f8"),
        connector=dict(line=dict(color="#2a2b2f"))))
    return _layout(fig, "증분 영업이익 브리지 (백만원)", 330)


def round_compare(rounds):
    names = [f"{r['round']}안" for r in rounds]
    fig = go.Figure()
    fig.add_trace(go.Bar(x=names, y=[r["eval"]["summary"]["기간증가율"] * 100 for r in rounds], name="예상 매출증가율", marker_color=BLUE))
    fig.add_trace(go.Bar(x=names, y=[min(r["eval"]["summary"]["손익분기증가율"], 1.0) * 100 for r in rounds], name="손익분기 매출증가율",
                         marker_color=RED))
    fig.update_yaxes(title="%")
    return _layout(fig, "반려 전·후: 예상 매출증가율 vs 손익분기 매출증가율", 320)


def tornado(df):
    """가정을 ±20% 움직였을 때 2개월 증분 영업이익(백만원)."""
    df = df.assign(**{k: df[k] * 100 for k in ("-20%", "+20%", "기준")})
    base = float(df["기준"].iloc[0]) if len(df) else 0.0
    fig = go.Figure()
    fig.add_trace(go.Bar(y=df["가정"].map(term), x=df["-20%"] - base, base=base, orientation="h", name="−20%", marker_color=RED))
    fig.add_trace(go.Bar(y=df["가정"].map(term), x=df["+20%"] - base, base=base, orientation="h", name="+20%", marker_color=BLUE))
    fig.update_layout(barmode="overlay")
    fig.add_vline(x=base, line_color="#f7f8f8")
    fig.add_vline(x=0, line_color="#f27a86", line_dash="dot")
    return _layout(fig, "민감도: 어떤 가정이 2개월 영업이익을 가장 크게 흔드나 (백만원)", 360)


def sim_hist(sim):
    p = [x * 100 for x in sim["samples"]]      # 억 → 백만원
    fig = go.Figure(go.Histogram(x=p, nbinsx=40, marker_color=BLUE))
    fig.add_vline(x=0, line_color=RED, line_dash="dash", annotation_text=f"흑자 확률 {sim['흑자확률']:.0%}")
    fig.update_xaxes(title="2개월 증분 영업이익(백만원)")
    return _layout(fig, f"증가율·M/G·사용률을 흔들어 {sim['실행횟수']:,}회 계산", 360)
