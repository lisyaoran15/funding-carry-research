"""Funding carry system per docs/system_spec.md (parameters fixed before the run, no search).

    python carry/system.py select [YYYY-MM-DD]   portfolio + capital + leverage + stress on one date (default: latest)
    python carry/system.py backtest              walk-forward 2022-01-01 -> latest data, reselected each quarter
Output: output/system/
"""
import sys

import numpy as np
import pandas as pd

from paths import ALT, OUTPUT, UNIVERSE

OUT = OUTPUT / "system"

# ---- specification parameters (sections 0-8), not tuned on results
C = 4000.0                       # starting capital, USDT
D_MAX, D_WARN, D_RESUME = 0.10, 0.06, 0.03
RESERVE = 0.20
R_F = 0.05
HURDLE = R_F + 0.05
T_MAX, T_MIN = 21, 7
W_DAYS = 365
N_MIN, N_MAX = 4, 8
DIVERSIFY = 10.0                 # n = ceil(DIVERSIFY (1 - rho) / rho)
CAP_W = 0.30
MANDATORY = ["BTCUSDT", "ETHUSDT"]
DUP_CORR = 0.9
L_CAP, PUMP_SAFETY, MAINT = 3.0, 1.5, 0.005
CS, CP = 0.0012, 0.0007          # fee + slippage per side: spot, perp
C_RT = 2 * (CS + CP)
MARGIN_BAND = (0.5, 2.0)
OI_FLUSH_Z = -2.0
PAUSE_DAYS = 30
WF_START = pd.Timestamp("2022-01-01")
STRESS_HIST = {"LUNA": ("2022-05-07", "2022-05-20"), "FTX": ("2022-11-06", "2022-11-20"),
               "Aug 2024 crash": ("2024-08-02", "2024-08-09"), "10 Oct 2025 crash": ("2025-10-09", "2025-10-16")}


# ---------------- data
def load(symbol):
    f = pd.read_parquet(ALT / symbol / "funding.parquet")
    f = f.drop_duplicates("funding_time").sort_values("funding_time")
    rate = pd.Series(f["funding_rate"].astype(float).values, index=pd.to_datetime(f["funding_time"], unit="ms"))
    s = pd.read_parquet(ALT / symbol / "spot_kline_1h.parquet")
    p = pd.read_parquet(ALT / symbol / "premium_index_1h.parquet")
    h = s.merge(p, on="open_time", suffixes=("_s", "_p"))
    h.index = pd.to_datetime(h["open_time"], unit="ms")
    h = h[h.index >= rate.index.min().ceil("1h")].drop(columns="open_time")
    h["fund"] = rate.groupby(rate.index.floor("1h")).sum().reindex(h.index).fillna(0.0)
    fday = rate.resample("1D").sum()
    fday = fday[fday.index >= rate.index.min().normalize() + pd.Timedelta(days=1)]
    d = pd.DataFrame({"fday": fday * 365})                           # daily funding, annualised
    d["prem"] = h["close_p"].resample("1D").mean()
    d["close"] = h["close_s"].resample("1D").last()
    oi = pd.read_parquet(ALT / symbol / "oi_1d.parquet").set_index("day")["oi"]
    d["oi"] = oi.reindex(d.index)
    # features at 00:00 of day D (data up to the end of day D-1 only)
    d["f3"] = d["fday"].rolling(3).mean().shift(1)
    d["b24"] = d["prem"].shift(1)
    lo = np.log(d["oi"].where(d["oi"] > 0))
    d["doi7"] = (lo - lo.shift(7)).shift(1)
    d1 = lo - lo.shift(1)
    d["zoi1"] = ((d1 - d1.rolling(90).mean().shift(1)) / d1.rolling(90).std().shift(1)).shift(1)
    return {"h": h, "d": d}


def exchange_filters():
    return pd.read_parquet(UNIVERSE).set_index("symbol")


# ---------------- portfolio (sections 2-4, 8)
def episodes(f3, fday):
    """carry episodes: enter when f3 > h, leave when f3 < r_f or after T_MAX days; profit = funding in episode - c_rt"""
    out, i, n = [], 0, len(f3)
    v, fv = f3.values, fday.values
    while i < n:
        if v[i] > HURDLE:
            j = i + 1
            while j < n and j - i < T_MAX and not v[j] < R_F:
                j += 1
            out.append({"start": f3.index[i], "days": j - i, "net": fv[i:j].sum() / 365 - C_RT})
            i = j
        else:
            i += 1
    return pd.DataFrame(out, columns=["start", "days", "net"])


def leverage(h_hist):
    m = h_hist["close_s"].pct_change().max()          # mark price is a multi-exchange index: single-venue wicks do not liquidate
    L = 1 / (PUMP_SAFETY * m + MAINT)
    return float(min(L_CAP, max(1.0, np.floor(L * 2) / 2))), float(m)


def coin_stats(sym, D, t):
    d, h = D[sym]["d"], D[sym]["h"]
    w = d[(d.index >= t - pd.Timedelta(days=W_DAYS)) & (d.index < t)]
    if w["fday"].notna().sum() < W_DAYS - 5 or w["f3"].isna().all():
        return None
    hh = h[h.index < t]
    L, m = leverage(hh)
    ep = episodes(w["f3"].dropna(), w["fday"].reindex(w["f3"].dropna().index))
    lf = L / (L + 1)
    held = ep["days"].sum()
    fd = w["fday"].dropna() / 365
    phi = float(np.clip(fd.autocorr(1), 0, 0.99)) if fd.std() > 0 else 0.0
    entry_b = w.loc[w["f3"] > HURDLE, "b24"].median()
    full = d[d.index < t]
    s = lf * ((entry_b if np.isfinite(entry_b) else w["b24"].median()) - hh["close_p"].quantile(0.001)
              + abs(min(0.0, (full["fday"] / 365).rolling(7).sum().min())) + C_RT)
    return {"symbol": sym, "L": L, "pump_1h": m, "n_ep": len(ep), "T_ep": float(ep["days"].median()) if len(ep) else np.nan,
            "Y_ep": ep["net"].sum() / held * 365 * lf if held else 0.0, "A": ep["net"].sum() * lf,
            "neg_share": float((w["f3"] < 0).mean()), "mu": float(w["fday"].mean()), "phi": phi,
            "b_bar": float(w["prem"].mean()), "stress_s": float(s), "price": float(hh["close_s"].iloc[-1])}


def select(D, t, filt):
    stats = {s: coin_stats(s, D, t) for s in D}
    st = pd.DataFrame([v for v in stats.values() if v]).set_index("symbol")
    w = pd.DataFrame({s: D[s]["d"]["fday"] for s in st.index})
    w = w[(w.index >= t - pd.Timedelta(days=W_DAYS)) & (w.index < t)]
    cm = w.corr().values
    rho = float(cm[np.triu_indices_from(cm, 1)].mean())
    n_div = int(np.clip(np.ceil(DIVERSIFY * (1 - rho) / rho), N_MIN, N_MAX))
    bench = w[[s for s in MANDATORY if s in w]].mean(axis=1)
    st["rho_btceth"] = [w[s].corr(bench) for s in st.index]
    st["ok"] = (st["Y_ep"] >= HURDLE) & (st["n_ep"] >= 2) & (st["neg_share"] <= 0.30)
    # minimum slot (section 3)
    leg_min = np.maximum(5 * filt.loc[st.index, ["spot_min_notional", "perp_min_notional"]].max(axis=1),
                         5 * filt.loc[st.index, "perp_step"] * st["price"])
    st["slot_min"] = leg_min * (st["L"] + 1) / st["L"]
    n = min(n_div, int(C * (1 - RESERVE) // st["slot_min"].max()))
    rets = pd.DataFrame({s: np.log(D[s]["d"]["close"]) for s in st.index}).diff()
    rets = rets[(rets.index >= t - pd.Timedelta(days=W_DAYS)) & (rets.index < t)]
    picks = [s for s in MANDATORY if s in st.index]
    cand = st[st["ok"] & ~st.index.isin(picks)]
    med = cand["rho_btceth"].median()
    groups = [cand[cand["rho_btceth"] < med].sort_values("A", ascending=False).index.tolist(),    # diversifiers
              cand[cand["rho_btceth"] >= med].sort_values("A", ascending=False).index.tolist()]   # tied to BTC/ETH
    g = 0
    while len(picks) < n and (groups[0] or groups[1]):
        if not groups[g]:
            g = 1 - g
        s = groups[g].pop(0)
        if all(rets[s].corr(rets[p]) <= DUP_CORR for p in picks):
            picks.append(s)
            g = 1 - g
    while True:   # allocate capital, drop coins below the minimum slot
        inv = 1 / st.loc[picks, "stress_s"]
        wts = inv / inv.sum()
        for _ in range(20):          # 30% cap, redistribute the excess
            over = wts > CAP_W
            if not over.any():
                break
            extra = (wts[over] - CAP_W).sum()
            wts[over] = CAP_W
            wts[~over] += extra * wts[~over] / wts[~over].sum()
        slot = wts * C * (1 - RESERVE)
        short = slot < st.loc[picks, "slot_min"]
        if not short.any() or len(picks) <= len(MANDATORY):
            break
        drop = st.loc[[p for p in picks if p not in MANDATORY], "A"].idxmin()
        picks.remove(drop)
    port = st.loc[picks].copy()
    port["w"], port["slot"] = wts, slot
    port["T"] = port["T_ep"].fillna(T_MIN).clip(T_MIN, T_MAX)
    k, sc = stress_scale(port)
    port["slot"] *= k
    port["B"] = D_MAX * C * port["w"]
    return port, st, {"rho": rho, "n_div": n_div, "n": n, "k": k, **sc}


def stress_scale(port):
    """section 8, loss (USDT) with every slot in a trade"""
    leg = port["slot"] * port["L"] / (port["L"] + 1)
    margin = port["slot"] / (port["L"] + 1)
    m = PUMP_SAFETY * port["pump_1h"]
    liq = m >= 1 / port["L"] - MAINT
    s1 = np.where(liq, margin + 0.01 * leg * (1 + m), 2 * leg * m * (CS + CP)).sum()
    s2 = (leg * 0.6 * (port["b_bar"].clip(lower=0) + 0.03) + leg * 0.6 * (CS + CP)).sum()
    alt = ~port.index.isin(MANDATORY)
    s4 = (leg[alt] * 0.7 * 0.15).sum()
    s3 = (leg * 0.003 * 9).sum()
    s5 = 0.10 * C
    worst = max(s1, s2 + s4, s3)
    return min(1.0, D_MAX * C / worst) if worst > 0 else 1.0, {"S1 pump-dump": s1, "S2 crash+basis": s2, "S4 ADL": s4,
                                                                "S2+S4": s2 + s4, "S3 negative funding": s3,
                                                                "S5 USDT -10%": s5}


# ---------------- walk-forward (sections 5-7)
def exp_f(f3, mu, phi, T):
    g = (1 - phi ** T) / (T * (1 - phi)) if phi < 1 else 1.0
    return mu + (f3 - mu) * g


def entry_ok(row, c):
    if not (np.isfinite(row["f3"]) and np.isfinite(row["b24"]) and np.isfinite(row["doi7"])):
        return False
    T, lf = c["T"], c["L"] / (c["L"] + 1)
    Y = (exp_f(row["f3"], c["mu"], c["phi"], T) * T / 365 + (row["b24"] - c["b_bar"]) - C_RT) * lf * 365 / T
    return Y >= HURDLE and row["f3"] > HURDLE and row["doi7"] > 0 and row["b24"] > 0


def backtest(D, filt):
    syms = list(D)
    end = min(D[s]["h"].index[-1] for s in syms).floor("1D")
    hours = pd.date_range(WF_START, end - pd.Timedelta(hours=1), freq="1h")
    H = {s: D[s]["h"].reindex(hours) for s in syms}
    A = {s: {c: H[s][c].values for c in ("open_s", "high_s", "close_s", "open_p", "high_p", "close_p", "fund")} for s in syms}
    cash, peak, pos = C, C, {}
    port, locked, warn, pause_until = None, set(), False, None
    trades, eq_rows, sel_log, events = [], [], [], []

    def val(p, S, pr):
        P = S * (1 + pr)
        return p["q"] * S + p["M"] - p["q"] * (P - p["Pref"])

    def close(s, i, S, pr, why, liq=False):
        nonlocal cash
        p = pos.pop(s)
        P = S * (1 + pr)
        if liq:
            fee = p["q"] * S * CS
            v = p["q"] * S - fee
        else:
            fee = p["q"] * S * CS + p["q"] * P * CP
            v = val(p, S, pr) - fee
        p["fees"] += fee
        cash += v
        pnl = v - p["slot"]
        trades.append({"pair": s, "entry": p["t0"], "exit": hours[i],
                       "days_held": (hours[i] - p["t0"]).total_seconds() / 86400, "slot_capital": p["slot"],
                       "pnl": pnl, "funding": p["fund"], "fees": -p["fees"], "basis_other": pnl - p["fund"] + p["fees"],
                       "rebalances": p["reb"], "exit_reason": why, "extensions": p["ext"]})

    for i, t in enumerate(hours):
        day = t.normalize()
        if t.hour == 0:
            if t == WF_START or (t.day == 1 and t.month in (1, 4, 7, 10)):
                port, st, info = select(D, t, filt)
                locked = set()
                sel_log.append({"date": t, "portfolio": ", ".join(s.replace("USDT", "") for s in port.index),
                                "n": len(port), **{k: v for k, v in info.items()}})
                for s in list(pos):
                    if s not in port.index and np.isfinite(A[s]["open_s"][i]):
                        close(s, i, A[s]["open_s"][i], A[s]["open_p"][i], "left portfolio")
            paused = pause_until is not None and t < pause_until
            for s in list(pos):
                c, row = port.loc[s] if s in port.index else None, D[s]["d"].loc[day] if day in D[s]["d"].index else None
                S, pr = A[s]["open_s"][i], A[s]["open_p"][i]
                if row is None or not np.isfinite(S):
                    continue
                p = pos[s]
                if np.isfinite(row["f3"]) and exp_f(row["f3"], p["mu"], p["phi"], 7) < R_F:
                    close(s, i, S, pr, "forecast funding < r_f")
                elif np.isfinite(row["zoi1"]) and row["zoi1"] < OI_FLUSH_Z:
                    close(s, i, S, pr, "OI flush")
                elif t >= p["t_end"]:
                    if c is not None and entry_ok(row, c) and (t - p["t0"]).days + c["T"] <= 3 * T_MAX:
                        p["t_end"] = t + pd.Timedelta(days=int(c["T"]))
                        p["ext"] += 1
                    else:
                        close(s, i, S, pr, "holding period over")
            if not paused and not warn:
                for s, c in port.iterrows():
                    if s in pos or s in locked or day not in D[s]["d"].index:
                        continue
                    S, pr = A[s]["open_s"][i], A[s]["open_p"][i]
                    if not np.isfinite(S) or not entry_ok(D[s]["d"].loc[day], c) or cash < c["slot"]:
                        continue
                    L = c["L"]
                    N = c["slot"] * L / (L + 1)
                    q = N / S
                    fee = q * S * CS + q * S * (1 + pr) * CP
                    cash -= c["slot"]
                    pos[s] = {"q": q, "M": c["slot"] - N - fee, "Pref": S * (1 + pr), "L": L, "slot": c["slot"],
                              "B": c["B"], "t0": t, "t_end": t + pd.Timedelta(days=int(c["T"])), "mu": c["mu"],
                              "phi": c["phi"], "fund": 0.0, "fees": fee, "reb": 0, "ext": 0}
        # every hour: funding, liquidation, margin rebalance, per-coin loss limit
        for s in list(pos):
            a, p = A[s], pos[s]
            S = a["open_s"][i]
            if not np.isfinite(S):
                continue
            if a["fund"][i]:
                x = p["q"] * S * a["fund"][i]
                p["M"] += x
                p["fund"] += x
            Ph = max(S * (1 + a["open_p"][i]), a["close_s"][i] * (1 + a["close_p"][i]))   # mark ~ start / end of hour
            if p["M"] - p["q"] * (Ph - p["Pref"]) < MAINT * p["q"] * Ph:
                events.append({"t": t, "pair": s, "event": "liquidation"})
                close(s, i, a["close_s"][i], a["close_p"][i], "liquidation", liq=True)
                continue
            Sc, prc = a["close_s"][i], a["close_p"][i]
            Pc = Sc * (1 + prc)
            eq_m, target = p["M"] - p["q"] * (Pc - p["Pref"]), p["q"] * Pc / p["L"]
            if not MARGIN_BAND[0] * target <= eq_m <= MARGIN_BAND[1] * target:
                V = p["q"] * Sc + eq_m
                q2 = V * p["L"] / (p["L"] + 1) / Sc
                fee = abs(q2 - p["q"]) * (Sc * CS + Pc * CP)
                p.update(q=q2, M=V - q2 * Sc - fee, Pref=Pc, fees=p["fees"] + fee, reb=p["reb"] + 1)
            if val(p, Sc, prc) - p["slot"] <= -p["B"]:
                locked.add(s)
                close(s, i, Sc, prc, "coin loss limit")
        eq = cash + sum(val(p, A[s]["close_s"][i], A[s]["close_p"][i]) for s, p in pos.items()
                        if np.isfinite(A[s]["close_s"][i])) + sum(p["slot"] for s, p in pos.items()
                                                                   if not np.isfinite(A[s]["close_s"][i]))
        peak = max(peak, eq)
        dd = 1 - eq / peak
        if dd >= D_MAX:
            events.append({"t": t, "pair": "", "event": f"hit D_max ({dd:.1%}), closed all, paused {PAUSE_DAYS} days"})
            for s in list(pos):
                close(s, i, A[s]["close_s"][i], A[s]["close_p"][i], "D_max")
            pause_until, peak = t + pd.Timedelta(days=PAUSE_DAYS), cash
        warn = dd >= D_WARN if not warn else dd >= D_RESUME
        if t.hour == 23:
            eq_rows.append({"day": day, "equity": eq, "in_use": sum(p["slot"] for p in pos.values()) / C})
    i = len(hours) - 1
    for s in list(pos):
        close(s, i, A[s]["close_s"][i], A[s]["close_p"][i], "end of data")
    return pd.DataFrame(trades), pd.DataFrame(eq_rows).set_index("day"), pd.DataFrame(sel_log), pd.DataFrame(events)


# ---------------- report
def report(tr, eq, sel, ev):
    e = eq["equity"]
    years = (e.index[-1] - e.index[0]).days / 365.25
    ann = (e.iloc[-1] / C) ** (1 / years) - 1
    dd = (e / e.cummax() - 1).min()
    yearly = e.groupby(e.index.year).last()
    yearly = pd.concat([pd.Series({yearly.index[0] - 1: C}), yearly]).pct_change().dropna()
    print(f"\n== walk-forward {e.index[0]:%Y-%m-%d} -> {e.index[-1]:%Y-%m-%d} ({years:.1f} years)")
    print(f"capital {C:,.0f} -> {e.iloc[-1]:,.0f} USDT; return/yr {ann:+.2%}; max drawdown {dd:.2%}; "
          f"mean capital in use {eq['in_use'].mean():.0%}")
    print("per year:", ", ".join(f"{y}: {v:+.2%}" for y, v in yearly.items()))
    print(f"trades {len(tr)}, mean days held {tr['days_held'].mean():.1f}, extensions {tr['extensions'].sum()}, "
          f"margin rebalances {tr['rebalances'].sum()}")
    on_cap = tr["pnl"].sum() / (tr["slot_capital"] * tr["days_held"]).sum() * 365 if len(tr) else 0
    print(f"return on capital while invested: {on_cap:+.1%}/yr; USDT deposit benchmark {R_F:.0%}/yr")
    print("PnL split (USDT):", {k: round(tr[k].sum(), 1) for k in ("funding", "basis_other", "fees", "pnl")})
    print("\nper pair:")
    print(tr.groupby("pair").agg(trades=("pnl", "size"), pnl=("pnl", "sum"), funding=("funding", "sum"),
                                 basis=("basis_other", "sum"), fees=("fees", "sum"),
                                 days_held=("days_held", "mean")).round(1).sort_values("pnl").to_string())
    print("\nexit reasons:", tr["exit_reason"].value_counts().to_dict())
    print("\nportfolio per quarter:")
    print(sel[["date", "n", "rho", "k", "portfolio"]].round(2).to_string(index=False))
    print("\nevents:", "none" if ev.empty else "")
    if not ev.empty:
        print(ev.to_string(index=False))
    print("\nhistorical stress (portfolio PnL over the window, % of C):")
    for name, (a, b) in STRESS_HIST.items():
        x = e[(e.index >= a) & (e.index <= b)]
        if len(x):
            prev = e[e.index < a]
            base = prev.iloc[-1] if len(prev) else C
            print(f"  {name}: {(x.iloc[-1] - base) / C:+.2%}, trough in window {(x.min() - base) / C:+.2%}")
    liq = int((ev["event"] == "liquidation").sum()) if not ev.empty else 0
    worst_stress = sel[["S1 pump-dump", "S2+S4", "S3 negative funding"]].max(axis=1) * sel["k"]
    checks = {"return >= 8%/yr": ann >= 0.08, "drawdown <= D_max": dd >= -D_MAX, "0 liquidations": liq == 0,
              "positive in >= 4/5 years": (yearly > 0).sum() >= 4,
              "stress after scaling <= D_max": bool((worst_stress <= D_MAX * C + 1e-6).all())}
    print("\n== criteria")
    for k, v in checks.items():
        print(f"  {k}: {'pass' if v else 'FAIL'}")
    print("=> " + ("PASS" if all(checks.values()) else "FAIL"))
    return checks


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    pd.set_option("display.width", 250)
    pd.set_option("display.max_columns", 40)
    filt = exchange_filters()
    D = {s: load(s) for s in filt.index}
    cmd = sys.argv[1] if len(sys.argv) > 1 else "select"
    if cmd == "select":
        t = pd.Timestamp(sys.argv[2]) if len(sys.argv) > 2 else min(D[s]["d"].index[-1] for s in D)
        port, st, info = select(D, t, filt)
        print(f"== portfolio selection on {t:%Y-%m-%d} (window {W_DAYS} days)")
        print(f"mean funding correlation in the universe rho = {info['rho']:.2f} -> diversification n = {info['n_div']}, "
              f"capital limit -> n = {info['n']}")
        cols = ["L", "pump_1h", "n_ep", "T_ep", "Y_ep", "A", "neg_share", "rho_btceth", "stress_s", "slot_min", "ok"]
        print(st[cols].sort_values("A", ascending=False).round(3).to_string())
        print("\nportfolio:")
        print(port[["L", "T", "Y_ep", "rho_btceth", "stress_s", "w", "slot", "B"]].round(3).to_string())
        print("\nstress (USDT, every slot in a trade, before scaling): " +
              ", ".join(f"{k} {v:,.0f}" for k, v in info.items() if k.startswith("S")))
        print(f"k = {info['k']:.2f}; total capital in slots = {port['slot'].sum():,.0f} / {C:,.0f} USDT")
        port.to_parquet(OUT / f"portfolio_{t:%Y%m%d}.parquet")
        st.to_parquet(OUT / f"coin_stats_{t:%Y%m%d}.parquet")
    else:
        tr, eq, sel, ev = backtest(D, filt)
        tr.to_parquet(OUT / "trades.parquet")
        eq.to_parquet(OUT / "equity.parquet")
        sel.to_parquet(OUT / "selections.parquet")
        report(tr, eq, sel, ev)
    print(f"saved to {OUT}")


if __name__ == "__main__":
    main()
