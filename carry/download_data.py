"""Download the public Binance data the carry study uses (no API key needed).

    python carry/download_data.py [SYMBOL ...]      default: the symbols in data/universe.parquet, else the 6 design pairs

Per symbol, into data/alt/<SYMBOL>/ (files that already exist are skipped):
    funding.parquet           funding_time (ms), funding_rate: data.binance.vision monthly fundingRate zips
                              + the fapi /fundingRate endpoint for the current month
    spot_kline_1h.parquet     open_time (ms), open, high, low, close: spot 1h klines
    premium_index_1h.parquet  same columns: USDT-M premium index 1h klines, close = (perp - index) / index
    oi_1d.parquet             day, oi (coins), oi_usd: open interest at the end of each UTC day from the daily
                              futures metrics files (BTC from 2020-09, other pairs from 2021-12, as in the original run)
"""
import io
import sys
import zipfile
from concurrent.futures import ThreadPoolExecutor

import pandas as pd
import requests

from paths import ALT, UNIVERSE

BASE = "https://data.binance.vision/data"
UM = f"{BASE}/futures/um"
DESIGN = ["BTCUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT", "XRPUSDT", "DOGEUSDT"]
SOURCES = {"spot_kline_1h": ("spot", "klines"), "premium_index_1h": ("futures/um", "premiumIndexKlines")}
COLS = ["open_time", "open", "high", "low", "close"]
METRICS_START = {"BTCUSDT": "2020-09-01"}
METRICS_START_DEFAULT = "2021-12-01"


def _zip(url):
    r = requests.get(url, timeout=60)
    if r.status_code != 200:
        return None
    with zipfile.ZipFile(io.BytesIO(r.content)) as z:
        return z.read(z.namelist()[0])


def _kline_zip(url):
    raw = _zip(url)
    if raw is None:
        return None
    df = pd.read_csv(io.BytesIO(raw), header=0 if not raw[:1].isdigit() else None)
    df = df.iloc[:, :5]
    df.columns = COLS
    return df


def klines(symbol, name):
    market, kind = SOURCES[name]
    out = ALT / symbol / f"{name}.parquet"
    if out.exists():
        return f"{name}: exists"
    today = pd.Timestamp.now(tz="UTC").tz_localize(None).normalize()
    month_now = today.to_period("M")
    urls = [f"{BASE}/{market}/monthly/{kind}/{symbol}/1h/{symbol}-1h-{m}.zip"
            for m in pd.period_range("2019-09", month_now - 1, freq="M")]
    urls += [f"{BASE}/{market}/daily/{kind}/{symbol}/1h/{symbol}-1h-{d:%Y-%m-%d}.zip"
             for d in pd.date_range(month_now.start_time, today - pd.Timedelta(days=1))]
    with ThreadPoolExecutor(8) as ex:
        parts = [p for p in ex.map(_kline_zip, urls) if p is not None]
    df = pd.concat(parts, ignore_index=True)
    t = df["open_time"].astype("int64")
    df["open_time"] = t.where(t < 10 ** 14, t // 1000)          # spot files from 2025 use microseconds
    df = df.astype({c: float for c in COLS[1:]}).drop_duplicates("open_time").sort_values("open_time")
    out.parent.mkdir(parents=True, exist_ok=True)
    df.to_parquet(out, index=False)
    first, last = (pd.to_datetime(df["open_time"].iloc[k], unit="ms") for k in (0, -1))
    return f"{name}: {len(df):,} hourly bars, {first:%Y-%m-%d} -> {last:%Y-%m-%d}"


def funding(symbol):
    out = ALT / symbol / "funding.parquet"
    if out.exists():
        return "funding: exists"
    month_now = pd.Timestamp.now(tz="UTC").tz_localize(None).to_period("M")
    urls = [f"{UM}/monthly/fundingRate/{symbol}/{symbol}-fundingRate-{m}.zip"
            for m in pd.period_range("2019-09", month_now - 1, freq="M")]
    with ThreadPoolExecutor(8) as ex:
        raws = [r for r in ex.map(_zip, urls) if r is not None]
    parts = []
    for raw in raws:
        d = pd.read_csv(io.BytesIO(raw), header=0 if not raw[:1].isdigit() else None)
        parts.append(pd.DataFrame({"funding_time": d.iloc[:, 0].astype("int64"),
                                   "funding_rate": d.iloc[:, -1].astype(float)}))
    f = pd.concat(parts) if parts else pd.DataFrame(columns=["funding_time", "funding_rate"])
    start = int(month_now.start_time.timestamp() * 1000) - 86_400_000
    while True:                       # current month from the REST API
        api = requests.get("https://fapi.binance.com/fapi/v1/fundingRate",
                           params={"symbol": symbol, "startTime": start, "limit": 1000}, timeout=30).json()
        if not api:
            break
        f = pd.concat([f, pd.DataFrame({"funding_time": [int(x["fundingTime"]) for x in api],
                                        "funding_rate": [float(x["fundingRate"]) for x in api]})])
        if len(api) < 1000:
            break
        start = int(api[-1]["fundingTime"]) + 1
    out.parent.mkdir(parents=True, exist_ok=True)
    f = f.astype({"funding_time": "int64"}).drop_duplicates("funding_time").sort_values("funding_time")
    f.to_parquet(out, index=False)
    return f"funding: {len(f):,} periods"


def _metrics_day(args):
    symbol, day = args
    raw = _zip(f"{UM}/daily/metrics/{symbol}/{symbol}-metrics-{day:%Y-%m-%d}.zip")
    if raw is None:
        return None
    d = pd.read_csv(io.BytesIO(raw))
    return pd.DataFrame({"ts": pd.to_datetime(d["create_time"]), "oi": d["sum_open_interest"].astype(float),
                         "oi_usd": d["sum_open_interest_value"].astype(float)})


def oi_daily(symbol):
    out = ALT / symbol / "oi_1d.parquet"
    if out.exists():
        return "daily OI: exists"
    days = pd.date_range(METRICS_START.get(symbol, METRICS_START_DEFAULT),
                         pd.Timestamp.now().normalize() - pd.Timedelta(days=1))
    with ThreadPoolExecutor(12) as ex:
        m = pd.concat([p for p in ex.map(_metrics_day, [(symbol, d) for d in days]) if p is not None])
    m = m.drop_duplicates("ts").sort_values("ts")
    d = m.set_index("ts").resample("1D").last().dropna()
    d.index.name = "day"
    out.parent.mkdir(parents=True, exist_ok=True)
    d.reset_index().to_parquet(out, index=False)
    return f"daily OI: {len(d):,} days from {d.index[0]:%Y-%m-%d}"


def main():
    symbols = sys.argv[1:] or (pd.read_parquet(UNIVERSE)["symbol"].tolist() if UNIVERSE.exists() else DESIGN)
    for s in symbols:
        print(f"{s}: {funding(s)}", flush=True)
        for name in SOURCES:
            print(f"  {klines(s, name)}", flush=True)
        print(f"  {oi_daily(s)}", flush=True)


if __name__ == "__main__":
    main()
