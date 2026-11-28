"""Tradable universe for the carry system (pre-registered rule, docs/system_spec.md section 1).

    python carry/universe.py

Rule:
    - USDT pairs with both a spot market (TRADING) and a USDT-M perpetual (TRADING); stablecoins, fiat and leveraged
      tokens excluded
    - perpetual listed before 2023-01-01 (enough history for walk-forward)
    - liquidity = min(spot volume, perp volume), 30-day average in USDT per day
    - order book depth within +-0.5% of mid, each side, on both spot and perp >= 50,000 USDT (snapshot at run time)
    - keep the 20 most liquid pairs that pass the depth filter
Output: data/universe.parquet (+ exchange order filters: minNotional, lot step) and data/universe_candidates.parquet.
The live snapshot changes over time; the one used for the published results is results/2026-10-28/universe.csv.
"""
import time

import pandas as pd
import requests

from paths import DATA, UNIVERSE

SPOT, FUT = "https://api.binance.com/api/v3", "https://fapi.binance.com/fapi/v1"
LISTED_BEFORE = pd.Timestamp("2023-01-01")
DEPTH_BAND, DEPTH_MIN, N_UNIVERSE = 0.005, 50_000, 20
EXCLUDE = {"USDC", "FDUSD", "TUSD", "DAI", "USDP", "BUSD", "EUR", "GBP", "TRY", "BRL", "AEUR", "USDE", "PAXG", "WBTC",
           "WBETH", "BFUSD", "XUSD", "RLUSD", "USD1"}


def get(url, **params):
    for _ in range(3):
        r = requests.get(url, params=params, timeout=30)
        if r.status_code == 200:
            return r.json()
        time.sleep(2)
    r.raise_for_status()


def filters(sym_info, kind):
    f = {x["filterType"]: x for x in sym_info["filters"]}
    lot = f.get("LOT_SIZE", {})
    mn = f.get("NOTIONAL", f.get("MIN_NOTIONAL", {}))
    return {f"{kind}_step": float(lot.get("stepSize", "nan")),
            f"{kind}_min_notional": float(mn.get("minNotional", mn.get("notional", "nan")))}


def vol30(base, sym):
    k = get(f"{base}/klines", symbol=sym, interval="1d", limit=31)[:-1]   # drop the running day
    return sum(float(x[7]) for x in k) / len(k)


def depth(base, sym):
    b = get(f"{base}/depth", symbol=sym, limit=1000 if "fapi" in base else 5000)
    bids = [(float(p), float(q)) for p, q in b["bids"]]
    asks = [(float(p), float(q)) for p, q in b["asks"]]
    mid = (bids[0][0] + asks[0][0]) / 2
    bid = sum(p * q for p, q in bids if p >= mid * (1 - DEPTH_BAND))
    ask = sum(p * q for p, q in asks if p <= mid * (1 + DEPTH_BAND))
    return min(bid, ask), (asks[0][0] - bids[0][0]) / mid


def main():
    DATA.mkdir(parents=True, exist_ok=True)
    spot = {s["symbol"]: s for s in get(f"{SPOT}/exchangeInfo")["symbols"]
            if s["quoteAsset"] == "USDT" and s["status"] == "TRADING"}
    fut = {s["symbol"]: s for s in get(f"{FUT}/exchangeInfo")["symbols"]
           if s["quoteAsset"] == "USDT" and s["contractType"] == "PERPETUAL" and s["status"] == "TRADING"}
    rows = []
    for sym in sorted(set(spot) & set(fut)):
        base = spot[sym]["baseAsset"]
        listed = pd.to_datetime(fut[sym]["onboardDate"], unit="ms")
        if base in EXCLUDE or base.endswith(("UP", "DOWN", "BULL", "BEAR")) or listed >= LISTED_BEFORE:
            continue
        rows.append({"symbol": sym, "perp_listed": listed, **filters(spot[sym], "spot"), **filters(fut[sym], "perp")})
    c = pd.DataFrame(rows)
    print(f"spot + USDT perp, perp listed before {LISTED_BEFORE:%Y-%m-%d}: {len(c)} pairs")
    c["spot_vol30"] = [vol30(SPOT, s) for s in c["symbol"]]
    c["perp_vol30"] = [vol30(FUT, s) for s in c["symbol"]]
    c["liquidity"] = c[["spot_vol30", "perp_vol30"]].min(axis=1)
    c = c.sort_values("liquidity", ascending=False).reset_index(drop=True)
    picked = []
    for _, r in c.iterrows():          # measure depth in liquidity order until 20 pairs pass
        sd, ss = depth(SPOT, r["symbol"])
        pd_, ps = depth(FUT, r["symbol"])
        picked.append({**r.to_dict(), "spot_depth": sd, "perp_depth": pd_, "spot_spread": ss, "perp_spread": ps,
                       "passes_depth": min(sd, pd_) >= DEPTH_MIN})
        if sum(p["passes_depth"] for p in picked) == N_UNIVERSE:
            break
    u = pd.DataFrame(picked)
    u.to_parquet(DATA / "universe_candidates.parquet")
    uni = u[u["passes_depth"]].reset_index(drop=True)
    uni.to_parquet(UNIVERSE)
    pd.set_option("display.width", 250)
    show = u.assign(**{"spot vol30 ($m)": u["spot_vol30"] / 1e6, "perp vol30 ($m)": u["perp_vol30"] / 1e6,
                       "spot depth ($k)": u["spot_depth"] / 1e3, "perp depth ($k)": u["perp_depth"] / 1e3})
    print(show[["symbol", "perp_listed", "spot vol30 ($m)", "perp vol30 ($m)", "spot depth ($k)", "perp depth ($k)",
                "perp_min_notional", "perp_step", "passes_depth"]].round(1).to_string())
    print(f"universe: {len(uni)} pairs -> {UNIVERSE}")


if __name__ == "__main__":
    main()
