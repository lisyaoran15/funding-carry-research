# Funding carry research: long spot + short perpetual on Binance

A pre-registered study of crypto funding carry: buy a coin on spot, short the same amount on the USDT-M perpetual,
and collect the funding paid by longs. Price moves cancel out across the two legs; the return is funding, minus
costs, plus or minus basis changes.

**Result: all three tested trading rules failed their pre-registered criteria** (run of 28 October 2026). Funding
is persistent, but since 2022 it has been too low to clear costs plus a 10%/yr hurdle on capital.

![System design](docs/system_design.png)

## Findings

| Step | What | Period | Result |
| --- | --- | --- | --- |
| 1. Persistence | Does high funding stay high? (no trading rule) | 6 pairs, 2019–2026 | Yes: a 3-day mean > 40%/yr is followed by ~56%/yr over 14 days; episodes last 1–4 weeks. But BTC funding fell from 30.6%/yr (2021) to 2.5%/yr (2026) |
| 2. MVP | Enter at 3-day funding > 20%/yr, exit < 11%/yr, 3x perp | 6 pairs, 2020–2023 | **FAIL**: 6.3%/yr (< 8% bar), 3 liquidations from 1-hour pumps; almost all profit in 2021, capital idle 78% of the time |
| 3. Full system | 20-coin universe, quarterly selection, stress-scaled sizing, funding forecast, OI filters | Walk-forward 2022-01 → 2026-10 | **FAIL**: +0.09%/yr, capital in use 1% of the time, 0 liquidations |

Cutting costs by 60% (fee discounts, maker on both legs) lifts the full system only to about +0.4%/yr, so fees are
not the bottleneck: post-2022 funding is. Details: [docs/research.md](docs/research.md); full system specification:
[docs/system_spec.md](docs/system_spec.md).

## Results of the 28 October 2026 run

[`results/2026-10-28/`](results/2026-10-28/) holds the outputs, computed on data downloaded up to 28 October 2026:

| File | Contents |
| --- | --- |
| `step1_persistence_output.txt` | step 1 printout: funding per year, persistence buckets, autocorrelation, episodes, correlation |
| `step1_daily_funding_annualized.csv`, `step1_persistence.csv` | daily annualised funding of the 6 design pairs; persistence table |
| `step2_mvp_output.txt` | step 2 printout: three scenarios, per pair, per year, pass/fail per criterion |
| `step2_trades.csv`, `step2_equity.csv` | step 2 main-rule trades (110) and daily equity (capital = 6 slots of 1.0) |
| `system_backtest_output.txt` | step 3 printout: walk-forward summary, per pair, quarterly portfolios, stress, criteria |
| `system_trades.csv`, `system_equity.csv`, `system_selections.csv` | step 3 trades (7), daily equity in USDT, quarterly selections with stress figures |
| `universe.csv` | the 20-pair universe snapshot (liquidity, depth, order filters) used by step 3 |

The original analysis was run on 28 October 2026. The code in this repository was re-run on 28 November 2026 on
the same data snapshot and reproduced every number in these files exactly.

## Reproduce

Python 3.10+.

```bash
pip install -r requirements.txt
python carry/download_data.py BTCUSDT ETHUSDT SOLUSDT BNBUSDT XRPUSDT DOGEUSDT   # steps 1 and 2 need these 6
python carry/step1_persistence.py
python carry/step2_mvp.py
```

For step 3, the universe and data for all its pairs:

```bash
python carry/universe.py          # live snapshot -> data/universe.parquet
python carry/download_data.py     # every pair in data/universe.parquet
python carry/system.py backtest   # walk-forward
python carry/system.py select     # portfolio on the latest date (or: select YYYY-MM-DD)
```

To use the exact universe of the published run instead of a fresh snapshot:

```python
import pandas as pd
pd.read_csv("results/2026-10-28/universe.csv", parse_dates=["perp_listed"]).to_parquet("data/universe.parquet")
```

Outputs are written to `output/<step>/`. Data goes to `data/alt/<SYMBOL>/` (about 70 MB for 20 pairs); set
`CARRY_DATA` / `CARRY_OUTPUT` to use other folders.

**Expect differences when re-running today.** The download script fetches data up to the current date, so step 1
and the step 3 walk-forward will include months after 28 October 2026; step 2 ends on 2023-12-31 and should match
exactly. A fresh `universe.py` snapshot will also differ from the published one.

## Method notes

- **Pre-registration.** Rules, costs, margin handling and pass criteria were written down before each run; nothing
  was tuned on results. When a step failed, its thresholds were not re-tuned.
- **Data split.** Design set: BTC, ETH, SOL, BNB, XRP, DOGE up to 2023-12-31. Held out: the same pairs from 2024 and
  ADA, LINK, AVAX, LTC, DOT. The held-out test was never run, because the design-set tests failed.
- **Simulation.** Hourly bars. Perp price ≈ spot × (1 + premium index). Funding is credited to the margin wallet at
  each funding time. Margin is checked hourly with rebalancing and a liquidation check at an estimated mark price.
  Costs per side: spot 0.12%, perp 0.07% (fees + slippage), about 0.38% per round trip.
- **Known limitations.** The universe is today's 20 most liquid pairs (survivorship bias); minimum order sizes and lot
  steps are current exchange values; the perp price is approximated from Binance spot and the premium index rather
  than the real mark price.

## Layout

```
carry/
  paths.py                data and output locations
  download_data.py        funding, spot 1h, premium index 1h, daily OI from Binance public data
  universe.py             20-pair universe (step 3, section 1 of the spec)
  step1_persistence.py    step 1
  step2_mvp.py            step 2
  system.py               step 3: selection, sizing, stress, walk-forward
  draw_system_design.py   renders docs/system_design.png
docs/
  research.md             the study: data split, each step's rules, criteria and results
  system_spec.md          full system specification, fixed before the run
  references.md           papers and data sources
results/2026-10-28/       outputs of the published run
```

This is research code, not investment advice. Licensed under the [MIT License](LICENSE).
