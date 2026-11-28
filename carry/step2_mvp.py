"""Step 2 (MVP): full simulation of long spot + short perp on the 6 design pairs, 2020-2023.

    python carry/step2_mvp.py

Rule, costs, margin handling and pass criteria were registered before the run (docs/research.md, step 2); no
threshold search.
    - 00:00 UTC: f3 = mean funding of the last 3 completed UTC days (annualised). Enter when f3 > 20%, exit when
      f3 < 11%, at the open of the 00:00 hourly bar
    - perp price ~ spot x (1 + premium index); funding is credited to the margin wallet
    - margin checked hourly: outside [50%, 200%] of target (1/3 of the perp leg) -> rebalance; below 0.5% of the perp
      leg at the hour's high -> liquidation
Output: output/step2/
"""
import numpy as np
import pandas as pd

from paths import ALT, OUTPUT

OUT = OUTPUT / "step2"
DESIGN = ["BTCUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT", "XRPUSDT", "DOGEUSDT"]
END = pd.Timestamp("2024-01-01")
ENTER, EXIT = 0.20, 0.11
LEV, MAINT = 3.0, 0.005
K = 1.0                                   # capital per slot; total capital = 6 slots
COSTS = {"main": (0.0012, 0.0007),        # (spot fee + slippage, perp fee + slippage) per side
         "perp maker": (0.0012, 0.0002)}


def load(symbol):
    f = pd.read_parquet(ALT / symbol / "funding.parquet")
    f = f.drop_duplicates("funding_time").sort_values("funding_time")
    ft = pd.to_datetime(f["funding_time"], unit="ms")
    rate = pd.Series(f["funding_rate"].astype(float).values, index=ft)
    s = pd.read_parquet(ALT / symbol / "spot_kline_1h.parquet")
    p = pd.read_parquet(ALT / symbol / "premium_index_1h.parquet")
    h = s.merge(p, on="open_time", suffixes=("_s", "_p"))
    h.index = pd.to_datetime(h["open_time"], unit="ms")
    h = h[(h.index >= rate.index.min().ceil("1D") + pd.Timedelta(days=4)) & (h.index < END)]
    h["fund"] = rate.groupby(rate.index.floor("1h")).sum().reindex(h.index).fillna(0.0)
    daily = rate.resample("1D").sum() * 365
    daily = daily[daily.index >= rate.index.min().normalize() + pd.Timedelta(days=1)]
    f3 = daily.rolling(3).mean().shift(1)            # on day D: mean of days D-3..D-1
    h["f3"] = f3.reindex(h.index.normalize()).values
    return h


def simulate(h, cs, cp, mode="rule"):
    """one capital slot K; returns trades, daily value (cumulative PnL, marked to market), rebalances, liquidations"""
    S_o, S_c, S_h = h["open_s"].values, h["close_s"].values, h["high_s"].values
    p_o, p_c, p_h = h["open_p"].values, h["close_p"].values, h["high_p"].values
    fund, f3, idx = h["fund"].values, h["f3"].values, h.index
    is0 = idx.hour == 0
    realized, pos = 0.0, None
    trades, marks, n_reb, n_liq = [], {}, 0, 0

    def value(pz, S, P):
        return pz["q"] * S + pz["M"] - pz["q"] * (P - pz["Pref"])

    def close(pz, i, S, P, liq=False):
        nonlocal realized
        if liq:   # margin lost, spot sold
            fee = pz["q"] * S * cs
            v = pz["q"] * S - fee
        else:
            fee = pz["q"] * S * cs + pz["q"] * P * cp
            v = value(pz, S, P) - fee
        pz["fees"] += fee
        pnl = v - K
        realized += pnl
        trades.append({"entry": pz["t0"], "exit": idx[i], "days_held": (idx[i] - pz["t0"]).total_seconds() / 86400,
                       "pnl": pnl, "funding": pz["fund"], "fees": -pz["fees"],
                       "basis_other": pnl - pz["fund"] + pz["fees"], "rebalances": pz["reb"], "liquidated": liq})

    for i in range(len(h)):
        if is0[i] and not np.isnan(f3[i]):
            if pos is not None and mode == "rule" and f3[i] < EXIT:
                close(pos, i, S_o[i], S_o[i] * (1 + p_o[i]))
                pos = None
            elif pos is None and (mode == "always" or f3[i] > ENTER):
                S, P = S_o[i], S_o[i] * (1 + p_o[i])
                N = K * LEV / (LEV + 1)
                q = N / S
                fee = q * S * cs + q * P * cp
                pos = {"q": q, "M": N / LEV - fee, "Pref": P, "t0": idx[i], "fund": 0.0, "fees": fee, "reb": 0}
        if pos is not None:
            S, P = S_o[i], S_o[i] * (1 + p_o[i])
            if fund[i]:
                pos["M"] += pos["q"] * S * fund[i]
                pos["fund"] += pos["q"] * S * fund[i]
            Ph = S_h[i] * (1 + p_h[i])
            if pos["M"] - pos["q"] * (Ph - pos["Pref"]) < MAINT * pos["q"] * Ph:
                n_liq += 1
                close(pos, i, S_c[i], S_c[i] * (1 + p_c[i]), liq=True)
                pos = None
            else:
                Sc, Pc = S_c[i], S_c[i] * (1 + p_c[i])
                eq, target = pos["M"] - pos["q"] * (Pc - pos["Pref"]), pos["q"] * Pc / LEV
                if not 0.5 * target <= eq <= 2 * target:
                    V = pos["q"] * Sc + eq
                    q2 = V * LEV / (LEV + 1) / Sc
                    fee = abs(q2 - pos["q"]) * (Sc * cs + Pc * cp)
                    pos.update(q=q2, M=V - q2 * Sc - fee, Pref=Pc, fees=pos["fees"] + fee, reb=pos["reb"] + 1)
                    n_reb += 1
        if idx[i].hour == 23:
            unreal = 0.0 if pos is None else value(pos, S_c[i], S_c[i] * (1 + p_c[i])) - K
            marks[idx[i].normalize()] = realized + unreal
    if pos is not None:
        i = len(h) - 1
        close(pos, i, S_c[i], S_c[i] * (1 + p_c[i]))
        marks[idx[i].normalize()] = realized
    return pd.DataFrame(trades), pd.Series(marks), n_reb, n_liq


def run(data, cs, cp, mode):
    res = {s: simulate(data[s], cs, cp, mode) for s in DESIGN}
    days = pd.date_range(min(r[1].index.min() for r in res.values()), END - pd.Timedelta(days=1))
    pnl = pd.DataFrame({s: r[1].reindex(days).ffill().fillna(0.0) for s, r in res.items()})
    return res, pnl


def summarize(res, pnl, label):
    cap = K * len(DESIGN)
    eq = cap + pnl.sum(axis=1)
    years = (eq.index[-1] - eq.index[0]).days / 365.25
    dd = (eq / eq.cummax() - 1).min()
    yearly = eq.groupby(eq.index.year).last().diff()
    yearly.iloc[0] = eq.groupby(eq.index.year).last().iloc[0] - cap
    yearly = yearly / cap
    monthly = eq.resample("ME").last().diff() / cap
    tr = pd.concat([r[0].assign(pair=s) for s, r in res.items() if len(r[0])], ignore_index=True)
    used = sum(tr["days_held"]) / (len(DESIGN) * years * 365.25) if len(tr) else 0
    out = {"scenario": label, "return / yr on capital": (eq.iloc[-1] - cap) / cap / years, "max drawdown": dd,
           "worst month": monthly.min(), "trades": len(tr), "mean days held": tr["days_held"].mean() if len(tr) else 0,
           "% time capital used": used, "margin rebalances": sum(r[2] for r in res.values()),
           "liquidations": sum(r[3] for r in res.values())}
    coin = pd.DataFrame({s: {"trades": len(r[0]), "net pnl / slot": r[0]["pnl"].sum() if len(r[0]) else 0.0,
                             "funding": r[0]["funding"].sum() if len(r[0]) else 0.0,
                             "basis_other": r[0]["basis_other"].sum() if len(r[0]) else 0.0,
                             "fees": r[0]["fees"].sum() if len(r[0]) else 0.0,
                             "liquidations": r[3]} for s, r in res.items()}).T
    return out, yearly, coin, tr, eq


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    pd.set_option("display.width", 220)
    data = {s: load(s) for s in DESIGN}
    for s, h in data.items():
        print(f"  {s}: {h.index[0]:%Y-%m-%d} -> {h.index[-1]:%Y-%m-%d}, {len(h):,} hours")
    rows, main_res = [], None
    for label, mode, (cs, cp) in (("main rule", "rule", COSTS["main"]),
                                  ("main rule, perp maker", "rule", COSTS["perp maker"]),
                                  ("always hold (benchmark)", "always", COSTS["main"])):
        res, pnl = run(data, cs, cp, mode)
        out, yearly, coin, tr, eq = summarize(res, pnl, label)
        rows.append(out)
        print(f"\n== {label}")
        print("per year (return on capital):", ", ".join(f"{y}: {v:+.1%}" for y, v in yearly.items()))
        print("per pair (units: fraction of one capital slot):")
        print(coin.round(3).to_string())
        if label == "main rule":
            main_res = (out, yearly, coin)
            tr.to_parquet(OUT / "trades.parquet")
            eq.to_frame("equity").to_parquet(OUT / "equity.parquet")
    print("\n== summary")
    print(pd.DataFrame(rows).set_index("scenario").T.to_string())

    out, yearly, coin = main_res
    checks = {"return >= 8% / yr": out["return / yr on capital"] >= 0.08,
              "positive in >= 3/4 years": (yearly > 0).sum() >= 3,
              "drawdown <= 10%": out["max drawdown"] >= -0.10,
              "0 liquidations": out["liquidations"] == 0,
              "positive in >= 5/6 pairs": (coin["net pnl / slot"] > 0).sum() >= 5}
    print("\n== criteria (main rule)")
    for k, v in checks.items():
        print(f"  {k}: {'pass' if v else 'FAIL'}")
    print("=> " + ("PASS" if all(checks.values()) else "FAIL"))
    print(f"saved to {OUT}")


if __name__ == "__main__":
    main()
