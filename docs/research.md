# Funding carry research (long spot + short perpetual)

System diagram: [system_design.png](system_design.png). Reading list: [references.md](references.md).

All three steps were pre-registered and run on 28 October 2026. All three tested trading rules **failed** their
pass criteria. Outputs of that run are in [`results/2026-10-28/`](../results/2026-10-28/).

## Data split (fixed 2026-10-28)

- **Design set:** 6 pairs (BTC, ETH, SOL, BNB, XRP, DOGE), from the start of the data to 2023-12-31.
- **Held out for a final test:**
    - the 6 design pairs from 2024-01-01 to now;
    - 5 pairs (ADA, LINK, AVAX, LTC, DOT), full history.
- The 5 held-out pairs had been used once before, in an unrelated open interest × price study. That study read
  price candles and open interest only; funding, basis and spot were never looked at. Even so, the pairs are not
  fully "clean", so a final conclusion also needs a forward test.

## Step 1: is funding persistent? (2026-10-28, measures the phenomenon only)

[step1_persistence.py](../carry/step1_persistence.py), 6 design pairs, full history. No trading rule at this step.

- **Funding is persistent:**
    - when the 3-day mean is above 40%/yr, funding over the next 14 days averages about 56%/yr, and about 48%/yr
      over the next 30 days;
    - from the 20–40%/yr bucket, funding afterwards averages about 28%/yr.
- High-funding episodes last 1–4 weeks (median).
- Negative funding is common on BNB (42% of days) and SOL (28%).
- BTC, ETH and XRP move almost together (correlation above 0.8), so diversifying across them adds little.
- Funding has been low in recent years: BTC averaged 30.6%/yr in 2021, 5.1% in 2025 and 2.5% in 2026 up to 28 October.

## Step 2: MVP, full simulation on the design data

Registered on 2026-10-28 before the run. One main rule, no threshold search.

**Rule:**
- Every day at 00:00 UTC, compute f3 = mean realised funding over the 3 completed UTC days, annualised (daily sum × 365).
- **Enter:** not in a position and f3 > 20%/yr. **Exit:** in a position and f3 < 11%/yr (11% is roughly the
  default funding rate of 0.01% per 8 hours).
- Entries and exits fill at the open of the 00:00 UTC hourly bar right after the decision.
- Buy q coins spot and short q coins perp at the same time.

**Capital:**
- 6 equal slots, each K = capital / 6. A slot that is not in a trade sits in cash at 0% interest.
- Perp short at 3x isolated: N = 3/4 K goes into spot, margin is N/3, so N + N/3 = K.
- No compounding: each slot's capital stays fixed.

**Perp price:** approximated as P = S × (1 + premium index), with S the Binance spot price and the premium from the
1-hour premium index.
- Price PnL of the two legs = −q × (S₁·p₁ − S₀·p₀), which is exactly the change in basis.
- Error versus the real mark price: Binance spot differs slightly from the multi-exchange index.

**Funding:** each funding period while in a position adds q × S × rate (positive rates pay the short, negative rates
cost it). S is the open of the hourly bar that contains the period. Funding is credited to the margin wallet.

**Costs, on every entry or exit, on each leg's value:**
- spot 0.10% fee + 0.02% slippage;
- perp 0.05% (taker, because the two legs must fill almost together) + 0.02% slippage.
- One round trip costs about 0.38% of N.

**Margin, checked every hour:**
- Margin equity = N/3 + perp-leg PnL since the last rebalance + funding received.
- If it falls below 50% or rises above 200% of target (1/3 of the current perp-leg value), rebalance at that bar's close:
    - split total value (spot + margin) back into 3/4 spot and 1/4 margin;
    - resize both legs to the same q;
    - the extra buying or selling pays the costs above.
- **Liquidation:** checked at the hour's high (spot high × (1 + premium high)). If margin < 0.5% of the perp-leg
  value, the whole margin is lost, both legs are closed and one liquidation is recorded.

**Comparisons (not criteria):**
- "Always hold": enter all 6 pairs on day one and hold to the end.
- Fee sensitivity: perp maker 0.02%, no slippage.

**PASS only if all 5 hold:**
1. Return on capital after all costs ≥ 8%/yr (average over the design period).
2. Positive in ≥ 3 of 4 years (2020–2023).
3. Max drawdown (daily mark-to-market) ≤ 10% of capital.
4. 0 liquidations.
5. Positive net PnL in ≥ 5 of 6 pairs.

**Also reported:**
- PnL split: funding / basis / fees;
- number of trades, mean holding time;
- % of time capital is in use;
- number of margin rebalances;
- worst month;
- per year and per pair.

**Decision by outcome:**
- **Pass:** move to phase 1, run exactly this rule once on the held-out data and start a forward test.
- **Fail:** stop this simple form of carry and record why (funding does not cover costs, basis, or drawdown).

### Step 2 result (2026-10-28): FAIL (6.3%/yr < 8%, 3 liquidations)

[step2_mvp.py](../carry/step2_mvp.py), 110 trades on 6 pairs, 2020–2023.
Full output: [step2_mvp_output.txt](../results/2026-10-28/step2_mvp_output.txt).

| Scenario | Return/yr on capital | Max drawdown | Worst month | Trades | Mean days held | % time capital used | Liquidations |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Main rule | 6.3% | −3.1% | −0.1% | 110 | 18 | 22% | 3 |
| Main rule, perp maker | 6.8% | −3.0% | −0.1% | 110 | 18 | 22% | 3 |
| Always hold (benchmark) | 6.3% | −5.8% | −3.9% | 19 | 434 | 94% | 13 |

**Criteria:**
1. Return ≥ 8%/yr: **fail** (6.3%).
2. Positive in ≥ 3/4 years: pass (2020 +6.5%, 2021 +18.3%, 2022 +0.0%, 2023 +0.5%).
3. Drawdown ≤ 10%: pass (3.1%).
4. 0 liquidations: **fail** (3).
5. Positive in ≥ 5/6 pairs: pass (6/6).

Verdict: **FAIL.**

**Notes:**
- **Almost all profit came from 2021** (a bull market with very high funding). In 2022–2023 the signal rarely
  fired and returns were close to zero. The held-out period (2024 to now) has even lower funding: BTC
  12% → 5% → 2.5%/yr.
- **Capital was in use only 22% of the time.** While in a trade the return is about 28%/yr, but most of the time
  the capital sat idle.
- **Funding is the main source of profit.**
    - Fees cost only about 5–8% of a slot over 4 years.
    - Switching the perp leg to maker barely changes the result (+0.4%/yr), because spot fees are the larger part.
    - Basis is small, except on XRP and DOGE, where pump candles caused liquidations and margin rebalances at bad prices.
- **The liquidations are real, not a simulation artefact:**
    - XRP 2021-01-30 16:00: +35% in one hour;
    - DOGE 2021-01-29: +37% in one hour;
    - DOGE 2021-04-16: a sustained run-up.
    - At 3x leverage, an hourly margin check is not enough for coins that get pumped. Each liquidation cost about
      5–11% of a slot.
- The "always hold" benchmark also made 6.3%/yr but with much more risk: 5.8% drawdown and 13 liquidations. The
  entry/exit rule avoids negative-funding periods; it does not add return.
- As registered: **this simple form of carry is stopped, and its thresholds are not re-tuned on the design data.**
  Carry comes back only with a new hypothesis and a new registration.

## Step 3: full system per system_spec.md, walk-forward 2022-01 → 2026-10 (2026-10-28): FAIL

[system.py](../carry/system.py) `backtest`. Universe of 20 pairs, portfolio reselected every quarter, all parameters
fixed in advance in [system_spec.md](system_spec.md).
Full output: [system_backtest_output.txt](../results/2026-10-28/system_backtest_output.txt).

- Capital 4,000 → 4,018 USDT: **+0.09%/yr**.
- Drawdown 0.06%, 0 liquidations, 7 trades, **capital in use only 1% of the time**.
- Fees ate 57% of the funding received (funding +33, fees −19 USDT).
- Criteria:
    - failed: return ≥ 8%/yr; positive in ≥ 4/5 years;
    - passed: drawdown; 0 liquidations; stress.
- Portfolio: from 2022-10 it is almost only BTC and ETH, because no altcoin passed the filter of ≥ 10%/yr on
  capital after costs.
- The system is very safe but has almost no opportunities: after 2022, funding high enough and persistent enough to
  cover costs and the hurdle only appeared around Q1 2024.

**Fee sensitivity** (reference only, not a new test; these runs changed the cost constants by hand and are not
part of the published scripts):

| Entry + exit cost | Return/yr | Trades | Capital in use |
| --- | --- | --- | --- |
| 0.38% (spot 0.10%, perp taker, 0.02% slippage) | +0.09% | 7 | 1% |
| 0.32% (BNB fee discount, still taker) | +0.21% | 15 | 3% |
| 0.19% (BNB + maker on both legs) | +0.34% | 17 | 3% |
| 0.15% (BNB spot maker + USDC-M perp maker at 0%) | +0.37% | 17 | 3% |

=> **Fees are not the main bottleneck.** Cutting costs by 60% only lifts the return from 0.1% to 0.4%/yr. The
bottleneck is that **funding in 2022–2026 is too low** relative to a 10%/yr hurdle on capital. One plausible
explanation: since 2024, funds and products running exactly this trade at a scale of billions of dollars (for
example Ethena's USDe) have compressed funding.

Binance VIP fee tiers (spot VIP 1 needs roughly ≥ 1 million USD of 30-day volume plus 25 BNB) are out of reach for a
4,000 USDT account.
