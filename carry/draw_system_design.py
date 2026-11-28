"""Draw the funding carry system flow -> docs/system_design.png

    python carry/draw_system_design.py
"""
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.patches import FancyArrowPatch, FancyBboxPatch  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "docs/system_design.png"
plt.rcParams["font.family"] = ["Segoe UI", "DejaVu Sans"]

INK, MUTED, LINE = "#1f2933", "#52606d", "#9aa5b1"
FLOW, RISK, LOOP = ("#e8f1fb", "#2f6fb0"), ("#fdecea", "#c0392b"), ("#eef7ee", "#2e7d32")

W, H = 3.95, 1.9                    # box size (axis units)
BOXES = {
    # key: (x, y, title, lines, colours)
    1: (0.3, 7.2, "1. Data", ["current + predicted next funding", "basis (premium index), OI",
                              "spot + perp, order book, funding interval"], FLOW),
    2: (4.55, 7.2, "2. Portfolio selection", ["both spot and perp listed", "liquid, long enough history",
                                              "drop coins with special risks (e.g. BNB)"], FLOW),
    3: (8.8, 7.2, "3. Capital + limits", ["per-coin loss limit", "correlated-group limit (BTC/ETH/XRP)",
                                          "margin reserve"], FLOW),
    4: (13.05, 7.2, "4. Entry decision", ["expected carry over the holding period",
                                          "(funding, basis, OI) > costs + margin", "pre-set thresholds, not optimised"], FLOW),
    5: (13.05, 4.1, "5. Two-leg execution", ["buy spot + short perp, same coin amount",
                                             "near-simultaneous, cap on leg mismatch", "maker / taker, partial fills"], FLOW),
    6: (8.8, 4.1, "6. Position management", ["collect funding each period", "top up short-leg margin as price rises",
                                             "rebalance legs, rotate to better coins"], FLOW),
    7: (4.55, 4.1, "7. Exit", ["expected carry < exit level / negative funding", "basis converged: take the spread",
                               "risk: low margin, volatility, incidents"], FLOW),
    8: (0.3, 0.9, "8. Portfolio risk (always on)", ["daily loss / drawdown limits, kill switch",
                                                    "shocks: price +30% in 1 hour, withdrawals halted, stablecoin depeg",
                                                    "ADL monitoring, single-exchange concentration"], RISK),
    9: (8.8, 0.9, "9. Accounting + reporting", ["PnL by source: funding / basis / fees / slippage",
                                                "live vs simulated, dashboard"], LOOP),
    10: (13.05, 0.9, "10. Validation + governance", ["pre-registered parameters, holdout data",
                                                     "forward test, stop rule when carry fades"], LOOP),
}
WIDE = {8: 8.2}                      # wider box


def box(ax, key):
    x, y, title, lines, (fill, edge) = BOXES[key]
    w = WIDE.get(key, W)
    ax.add_patch(FancyBboxPatch((x, y), w, H, boxstyle="round,pad=0.02,rounding_size=0.18",
                                linewidth=1.6, edgecolor=edge, facecolor=fill))
    ax.text(x + 0.18, y + H - 0.32, title, fontsize=12.5, fontweight="bold", color=edge, va="top")
    for i, s in enumerate(lines):
        ax.text(x + 0.22, y + H - 0.82 - i * 0.38, "• " + s, fontsize=9.3, color=INK, va="top")
    return x, y, w


def arrow(ax, p, q, color=MUTED, style="-|>", ls="-", rad=0.0, lw=1.6):
    ax.add_patch(FancyArrowPatch(p, q, arrowstyle=style, mutation_scale=16, color=color, lw=lw, linestyle=ls,
                                 connectionstyle=f"arc3,rad={rad}", shrinkA=2, shrinkB=2))


def main():
    fig, ax = plt.subplots(figsize=(17.5, 10.5), dpi=150)
    ax.set_xlim(0, 17.7)
    ax.set_ylim(0, 10.2)
    ax.axis("off")
    fig.patch.set_facecolor("white")
    ax.text(0.4, 9.85, "Funding carry system: long spot + short perpetual, collect funding", fontsize=17,
            fontweight="bold", color=INK, va="top")
    ax.text(0.4, 9.35, "Main flow (blue) runs 1 → 7; portfolio risk (red) supervises every step; "
                       "accounting and validation (green) feed results back into thresholds and portfolio.",
            fontsize=10.5, color=MUTED, va="top")
    for k in BOXES:
        box(ax, k)

    mid = lambda k, side: {  # noqa: E731
        "r": (BOXES[k][0] + WIDE.get(k, W), BOXES[k][1] + H / 2), "l": (BOXES[k][0], BOXES[k][1] + H / 2),
        "t": (BOXES[k][0] + WIDE.get(k, W) / 2, BOXES[k][1] + H), "b": (BOXES[k][0] + WIDE.get(k, W) / 2, BOXES[k][1])}[side]
    for a, b in ((1, 2), (2, 3), (3, 4)):
        arrow(ax, mid(a, "r"), mid(b, "l"), color=FLOW[1])
    arrow(ax, mid(4, "b"), mid(5, "t"), color=FLOW[1])
    arrow(ax, mid(5, "l"), mid(6, "r"), color=FLOW[1])
    arrow(ax, mid(6, "l"), mid(7, "r"), color=FLOW[1])
    # exit -> freed capital goes back to allocation
    arrow(ax, (BOXES[7][0] + 0.9, BOXES[7][1] + H), (BOXES[3][0] + 0.6, BOXES[3][1]), color=FLOW[1], ls="--")
    ax.text(5.9, 6.75, "freed capital returns to allocation", fontsize=9, color=FLOW[1], ha="center",
            bbox=dict(facecolor="white", edgecolor="none", pad=1.5))
    # portfolio risk supervises the flow
    for k in (6, 7):
        arrow(ax, (mid(k, "b")[0], BOXES[8][1] + H), mid(k, "b"), color=RISK[1], ls=":", style="-|>")
    arrow(ax, (BOXES[8][0] + 0.6, BOXES[8][1] + H), (BOXES[1][0] + 0.6, BOXES[1][1]), color=RISK[1], ls=":", style="-|>")
    ax.text(1.05, 4.9, "supervision /\nkill switch", fontsize=9, color=RISK[1])
    # 7 -> 9 accounting, 9 -> 10, 10 -> 4 (thresholds)
    arrow(ax, (mid(7, "b")[0] + 1.2, BOXES[7][1]), (mid(9, "t")[0] - 1.2, BOXES[9][1] + H), color=LOOP[1], rad=0.15)
    arrow(ax, mid(9, "r"), mid(10, "l"), color=LOOP[1])
    # 10 -> 4 runs along the right margin, clear of box 5
    xr = BOXES[4][0] + W + 0.35
    y10, y4 = BOXES[10][1] + H / 2, BOXES[4][1] + H / 2
    ax.plot([BOXES[10][0] + W, xr, xr], [y10, y10, y4], color=LOOP[1], lw=1.6)
    arrow(ax, (xr, y4), (BOXES[4][0] + W, y4), color=LOOP[1])
    ax.text(xr + 0.08, 3.45, "adjust\nthresholds,\nportfolio", fontsize=9, color=LOOP[1], ha="left")
    OUT.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(OUT, bbox_inches="tight", facecolor="white")
    print(OUT)


if __name__ == "__main__":
    main()
