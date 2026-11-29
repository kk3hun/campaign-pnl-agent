"""Plotly 대화형 차트 (Streamlit 화면용)."""
from __future__ import annotations

from wording import plain
import plotly.graph_objects as go
from plotly.subplots import make_subplots

from config import CATEGORIES

BLUE, RED, GREY, GREEN, AMBER = "#7c83f7", "#f27a86", "#62666d", "#4cb782", "#f2c94c"
STATUS_COLOR = {"부진": RED, "주의": AMBER, "관찰": "#a6a8ad", "양호": BLUE, "참고(제외)": GREY}


def _layout(fig, title, h=380):
    title = plain(title)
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
    return _layout(fig, "최근 3개월 평균 증감률 (빨강 부진 · 노랑 주의)", 330)


def growth_heatmap(data):
    g = data.growth[CATEGORIES + ["전체"]].T
    fig = go.Figure(go.Heatmap(z=g.values, x=list(g.columns), y=list(g.index), colorscale="RdBu", zmid=0,
                               text=g.values, texttemplate="%{text:.1f}", colorbar=dict(title="%")))
    return _layout(fig, "상품군별 전년 동월 대비 증감률(%)", 420)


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
    vals = [v for _, v in br]
    fig = go.Figure(go.Waterfall(
        x=labels, measure=["relative"] * (len(br) - 1) + ["total"], y=vals,
        text=[f"{x:+.2f}억" for x in vals], textposition="outside",
        increasing=dict(marker_color=GREEN), decreasing=dict(marker_color=RED), totals=dict(marker_color="#f7f8f8"),
        connector=dict(line=dict(color="#2a2b2f"))))
    return _layout(fig, "증분 영업이익 브리지 (억원)", 330)


def round_compare(rounds):
    names = [f"{r['round']}안" for r in rounds]
    fig = go.Figure()
    fig.add_trace(go.Bar(x=names, y=[r["eval"]["campaign"]["growth"] * 100 for r in rounds], name="기대 판매 증가", marker_color=BLUE))
    fig.add_trace(go.Bar(x=names, y=[min(r["eval"]["summary"]["손익분기증가율"], 1.0) * 100 for r in rounds], name="본전에 필요한 판매 증가",
                         marker_color=RED))
    fig.update_yaxes(title="%")
    return _layout(fig, "반려 전·후: 예상 증가율 vs 본전에 필요한 증가율", 320)


def tornado(df):
    """가정을 ±20% 움직였을 때 2개월 증분 영업이익(억원)."""
    base = float(df["기준"].iloc[0]) if len(df) else 0.0
    fig = go.Figure()
    fig.add_trace(go.Bar(y=df["가정"].map(plain), x=df["-20%"] - base, base=base, orientation="h", name="−20%", marker_color=RED))
    fig.add_trace(go.Bar(y=df["가정"].map(plain), x=df["+20%"] - base, base=base, orientation="h", name="+20%", marker_color=BLUE))
    fig.update_layout(barmode="overlay")
    fig.add_vline(x=base, line_color="#f7f8f8")
    fig.add_vline(x=0, line_color="#f27a86", line_dash="dot")
    return _layout(fig, "민감도: 어떤 가정이 2개월 영업이익을 가장 크게 흔드나 (억원)", 360)


def sim_hist(sim):
    p = sim["samples"]
    fig = go.Figure(go.Histogram(x=p, nbinsx=40, marker_color=BLUE))
    fig.add_vline(x=0, line_color=RED, line_dash="dash", annotation_text=f"이익 날 확률 {sim['흑자확률']:.0%}")
    fig.update_xaxes(title="2개월 이익 변화(억원)")
    return _layout(fig, f"증가율·M/G·사용률을 흔들어 {sim['실행횟수']:,}회 계산", 360)
