"""정적 차트(PNG) — 최종 리포트(HTML)와 제출용 보고서·PPT에 같은 그림을 씀."""
from __future__ import annotations

import io

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
from wording import benefit_label  # noqa: E402
from matplotlib import font_manager  # noqa: E402

for _f in ("Malgun Gothic", "AppleGothic", "NanumGothic", "Noto Sans CJK KR"):
    if any(_f == f.name for f in font_manager.fontManager.ttflist):
        plt.rcParams["font.family"] = _f
        break
plt.rcParams.update({"axes.unicode_minus": False, "axes.spines.top": False, "axes.spines.right": False,
                     "axes.edgecolor": "#B8C0CA", "axes.labelcolor": "#3A4452", "xtick.color": "#5D6876",
                     "ytick.color": "#5D6876", "axes.titleweight": "bold", "axes.titlesize": 10.5,
                     "axes.titlecolor": "#1F3A5F", "font.size": 9})

NAVY, BLUE, RED, AMBER, GREEN, GREY = "#1F3A5F", "#2B5A9B", "#C8423B", "#D99A20", "#2E8B57", "#A9B1BB"
STATUS = {"부진": RED, "주의": AMBER, "관찰": "#7FA7D9", "양호": BLUE, "참고(제외)": GREY}


def to_png(fig, dpi=200) -> bytes:
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=dpi, bbox_inches="tight", facecolor="white")
    plt.close(fig)
    return buf.getvalue()


def diag_bar(diag, w=7.2, h=3.3):
    t = diag.table.sort_values("최근3개월평균")
    fig, ax = plt.subplots(figsize=(w, h))
    ax.barh(t["상품군"], t["최근3개월평균"], color=[STATUS[s] for s in t["상태"]], height=0.62)
    ax.axvline(diag.total_avg, color=NAVY, ls="--", lw=1)
    ax.text(diag.total_avg + 0.3, -0.95, f"백화점 전체 {diag.total_avg:+.1f}%", fontsize=8.5, color=NAVY)
    ax.set_ylim(-1.3, len(t) - 0.5)
    for y, (v, s, sc) in enumerate(zip(t["최근3개월평균"], t["상태"], t["우선순위점수"])):
        ax.text(v + 0.3, y, f"{v:+.1f}%  {s}" + (f" · 점수 {sc:.0f}" if sc > 0 else ""), va="center", fontsize=8)
    ax.set_xlim(0, max(t["최근3개월평균"].max() * 1.45, diag.total_avg * 1.6))
    ax.set_xlabel(f"최근 3개월({diag.window_months[0]}~{diag.window_months[-1]}) 평균 전년비 증감률(%)")
    ax.grid(axis="x", color="#EEF1F4")
    ax.set_axisbelow(True)
    return fig


def rounds_chart(results, w=7.4, h=2.9):
    fig, axes = plt.subplots(1, len(results), figsize=(w, h), sharey=True, squeeze=False)
    for ax, r in zip(axes[0], results):
        rounds = r["rounds"]
        x = np.arange(len(rounds))
        g = [rr["eval"]["summary"]["기간증가율"] * 100 for rr in rounds]
        be = [rr["eval"]["summary"]["손익분기증가율"] for rr in rounds]
        gs = [min(v, 0.6) * 100 for v in be]
        ax.bar(x - 0.19, g, 0.38, color=BLUE, label="예상 매출증가율")
        ax.bar(x + 0.19, gs, 0.38, color=RED, label="손익분기 매출증가율")
        for xi, a, b, bv in zip(x, g, gs, be):
            ax.text(xi - 0.19, a + 0.8, f"{a:.1f}%", ha="center", fontsize=7.5)
            ax.text(xi + 0.19, b + 0.8, "달성 불가" if bv == float("inf") else f"{bv * 100:.1f}%", ha="center", fontsize=7.5)
        ax.set_xticks(x, [f"{rr['round']}안 · {benefit_label(rr['campaign'].혜택유형, rr['campaign'].할인율_퍼센트).split('(')[0]}\n{'승인' if rr['eval']['verdict'] == '통과' else rr['eval']['verdict']}"
                          for rr in rounds], fontsize=8)
        ax.set_title(r["target"]["대상상품군"])
    axes[0][0].set_ylabel("%")
    axes[0][0].legend(fontsize=7.5, frameon=False, loc="upper right")
    fig.suptitle("예상(파랑)이 손익분기(빨강)보다 높아야 2개월 증분 영업이익 ≥ 0", fontsize=8, color="#71717a", x=0.01, ha="left")
    fig.tight_layout()
    return fig


def waterfall(ev, w=3.7, h=2.8):
    from finance import pnl_bridge
    br = pnl_bridge(ev)
    fig, ax = plt.subplots(figsize=(w, h))
    br = [(k, v * 100) for k, v in br]          # 억 → 백만원
    off = max([abs(v) for _, v in br] + [1e-9]) * 0.03
    run = 0
    for i, (lab, val) in enumerate(br[:-1]):
        ax.bar(i, val, bottom=run if val >= 0 else run + val, color=GREEN if val >= 0 else RED, width=0.62)
        ax.text(i, run + val + (off if val >= 0 else -off), f"{val:+,.0f}", ha="center",
                va="bottom" if val >= 0 else "top", fontsize=7)
        run += val
    n = len(br) - 1
    tot = br[-1][1]
    ax.bar(n, tot, color=NAVY if tot >= 0 else RED, width=0.62)
    ax.text(n, tot + (off if tot >= 0 else -off), f"{tot:+,.0f}", ha="center", va="bottom" if tot >= 0 else "top",
            fontsize=7.5, fontweight="bold")
    ax.axhline(0, color="#888", lw=0.8)
    ax.set_xticks(range(len(br)), [k for k, _ in br], fontsize=6.8)
    ax.set_title("증분 영업이익 브리지(백만원)")
    return fig


