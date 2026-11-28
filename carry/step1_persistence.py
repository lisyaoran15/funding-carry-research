"""Step 1: is funding persistent? (measures the phenomenon; no trading rule, nothing to optimise)

    python carry/step1_persistence.py

Design pairs: BTC, ETH, SOL, BNB, XRP, DOGE. Funding is summed per UTC day (8h periods; pairs that moved to 4h
are still summed correctly) and annualised as daily sum x 365.
    1. per year: funding received by holding a short perp all year
    2. persistence: bucket by the trailing 3-day mean -> mean funding actually received over the next 7 / 14 / 30 days
       + daily autocorrelation and AR(1) half-life
    3. high-funding episodes: 3-day mean > 20%/yr, lasting until it falls below 11%/yr (the default rate)
    4. negative episodes: 3-day mean < 0
    5. co-movement: correlation of daily funding, share of days with >= 4/6 pairs above 20%/yr at once
Output: output/step1/
"""
import numpy as np
import pandas as pd

from paths import ALT, OUTPUT

OUT = OUTPUT / "step1"
DESIGN = ["BTCUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT", "XRPUSDT", "DOGEUSDT"]
BINS = [-np.inf, 0, 0.11, 0.20, 0.40, np.inf]
LABELS = ["< 0", "0-11% (default)", "11-20%", "20-40%", "> 40%"]
HIGH, BASE = 0.20, 0.11
FWD = {h: f"next {h}d %" for h in (7, 14, 30)}


def daily_funding(symbol):
    f = pd.read_parquet(ALT / symbol / "funding.parquet").drop_duplicates("funding_time").sort_values("funding_time")
    s = pd.Series(f["funding_rate"].astype(float).values, index=pd.to_datetime(f["funding_time"], unit="ms"))
    d = s.resample("1D").sum()
    return d[d.index >= s.index.min().normalize() + pd.Timedelta(days=1)].iloc[:-1] * 365   # annualised, drop partial day


def episodes(flag):
    """lengths (days) of consecutive runs where flag is True"""
    g = (flag != flag.shift()).cumsum()
    runs = flag.groupby(g).agg(["first", "size"])
    return runs.loc[runs["first"], "size"]


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    pd.set_option("display.width", 220)
    F = pd.DataFrame({s: daily_funding(s) for s in DESIGN})
    F.to_parquet(OUT / "daily_funding_annualized.parquet")

    print("-- 1. funding received by a full-year short perp (% of position value)")
    print((F.groupby(F.index.year).mean() * 100).round(1).to_string())

    print("\n-- 2. persistence: trailing 3-day mean (annualised) -> mean funding received afterwards (annualised, %)")
    rows = []
    for s in DESIGN:
        f = F[s].dropna()
        trail = f.rolling(3).mean()
        fwd = {h: f[::-1].rolling(h).mean()[::-1].shift(-1) for h in FWD}
        bins = pd.cut(trail, BINS, labels=LABELS)
        for lab in LABELS:
            m = bins == lab
            rows.append({"pair": s, "trailing 3d": lab, "days": int(m.sum()),
                         **{FWD[h]: fwd[h][m].mean() * 100 for h in FWD}})
    t = pd.DataFrame(rows)
    t.to_parquet(OUT / "persistence.parquet")
    pooled = t.groupby("trailing 3d", sort=False)[["days", *FWD.values()]].apply(
        lambda g: pd.Series({"days": g["days"].sum(),
                             **{c: np.average(g[c].fillna(0), weights=g["days"]) if g["days"].sum() else np.nan
                                for c in FWD.values()}}))
    print("pooled over 6 pairs:")
    print(pooled.round(1).to_string())
    print("per pair, next 14d %:")
    print(t.pivot(index="trailing 3d", columns="pair", values=FWD[14]).reindex(LABELS)[DESIGN].round(1).to_string())

    print("\n-- daily funding autocorrelation, half-life")
    ar = {}
    for s in DESIGN:
        f = F[s].dropna()
        rho = f.autocorr(1)
        ar[s] = {"autocorr 1d": rho, "7d": f.autocorr(7), "30d": f.autocorr(30),
                 "half-life (days)": np.log(0.5) / np.log(rho) if 0 < rho < 1 else np.nan}
    print(pd.DataFrame(ar).T.round(2).to_string())

    print(f"\n-- 3. high-funding episodes (3-day mean > {HIGH:.0%}/yr) lasting until the 3-day mean < {BASE:.0%}/yr")
    print("-- 4. negative episodes (3-day mean < 0)")
    ep = {}
    for s in DESIGN:
        trail = F[s].dropna().rolling(3).mean().dropna()
        state, start, lens = False, None, []      # high episode: starts above HIGH, ends below BASE (hysteresis)
        for d, v in trail.items():
            if not state and v > HIGH:
                state, start = True, d
            elif state and v < BASE:
                lens.append((d - start).days)
                state = False
        neg = episodes(trail < 0)
        ep[s] = {"high episodes": len(lens), "mean length (d)": np.mean(lens) if lens else np.nan,
                 "median": np.median(lens) if lens else np.nan, "longest": max(lens) if lens else np.nan,
                 "% days high": (trail > HIGH).mean() * 100,
                 "negative episodes": len(neg), "neg mean length": neg.mean() if len(neg) else np.nan,
                 "neg longest": neg.max() if len(neg) else np.nan, "% days negative": (trail < 0).mean() * 100}
    print(pd.DataFrame(ep).T.round(1).to_string())

    print("\n-- 5. co-movement")
    print("correlation of daily funding:")
    print(F.corr().round(2).to_string())
    hi = (F.rolling(3).mean() > HIGH).sum(axis=1)
    both = F.notna().sum(axis=1) == len(DESIGN)
    print(f"% of days (all 6 pairs with data) with >= 4/6 pairs above {HIGH:.0%}/yr: {(hi[both] >= 4).mean():.1%}; "
          f"with >= 1 pair: {(hi[both] >= 1).mean():.1%}")
    print(f"saved to {OUT}")


if __name__ == "__main__":
    main()
