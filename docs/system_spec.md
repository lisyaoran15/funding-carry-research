# Funding carry system: specification (fixed before the run, 2026-10-28)

Buy spot + short the perpetual for the same number of coins and collect funding. Diagram:
[system_design.png](system_design.png). Earlier steps: [research.md](research.md). Implementation:
[carry/system.py](../carry/system.py).

**Anti-overfitting principles:**
- Every parameter below was fixed **before** the test was run. Each has an economic reason or reflects the
  trader's risk preference; none was chosen from results.
- Anything "estimated from data" (portfolio, leverage, expected funding, ...) uses only data **before** the
  decision date and is then checked by walk-forward. The optimisation lives inside the procedure, and the procedure
  is scored on data it has not seen.

**Where the time risk is:** the two legs offset each other, so a falling price causes no loss. Holding for a long
time carries these risks instead:
1. funding flips negative and has to be paid;
2. basis moves against the position just when it has to be closed;
3. a sharp rally drains the short leg's margin (liquidation, or auto-deleveraging during a crash that leaves a naked
   spot leg);
4. exchange or USDT risk.

The holding-time limit and early-exit rules below target these four risks.

Fixed before the walk-forward run (2026-10-28), after a trial run of the selection step only:
- (a) measure pumps on closing prices instead of candle wicks;
- (b) minimum slot uses 5 instead of 50 lot steps;
- (c) liquidation is checked at an estimated mark price.

All three are mechanical bug fixes, not tuning on returns.

## 0. Accepted risk (trader inputs)

| Symbol | Value | Meaning |
| --- | --- | --- |
| C | 4,000 USDT | starting capital |
| D_max | 10% of C = 400 USDT | largest acceptable loss (mark-to-market drawdown). On hit: close everything, stop the system for review |
| D_warn | 6% of C | on hit: no new trades until the drawdown recovers below 3% |
| Reserve | 20% of C | not invested; covers margin top-ups and fees. Investable capital = 80% of C |
| r_f | 5%/yr | assumed risk-free USDT deposit rate, the opportunity cost |
| h | r_f + 5% = 10%/yr | minimum return on capital that justifies a trade |
| T_max | 21 days | longest hold per entry (time-risk preference) |
| T_min | 7 days | shortest expected hold (each round trip costs 0.38%, so very short holds cannot cover costs) |

## 1. Universe (run once: [universe.py](../carry/universe.py))

- USDT pairs with both spot and a USDT-M perpetual, perp listed before 2023-01-01, stablecoins excluded.
- Ranked by liquidity = min(spot volume, perp volume), 30-day average.
- Depth within ±0.5% on each side ≥ 50,000 USDT on both spot and perp.
- Take 20 pairs. Trade only these 20. Review the list once a year.

The snapshot used for the published run is [results/2026-10-28/universe.csv](../results/2026-10-28/universe.csv).

## 2. Portfolio: coin selection (quarterly, on 1 January / April / July / October)

Estimation window W = 365 days before the selection date. A pair needs 365 days of funding inside W.

**2a. Number of coins n:**
- ρ̄ = mean pairwise correlation of daily funding across the universe (over W).
- Portfolio risk with n equal coins ∝ ρ̄ + (1 − ρ̄)/n. Choose the smallest n for which the diversifiable part
  (1 − ρ̄)/n is ≤ 10% of ρ̄, i.e. **n = ⌈10(1 − ρ̄)/ρ̄⌉**, clamped to [4, 8].
- Capital limit: every coin needs a slot ≥ the minimum slot (section 3), so n ≤ 80% C / largest minimum slot.

**2b. Mandatory:** BTC, ETH.

**2c. Filter for the other coins.** For each coin i, over W:
- **Carry episodes:**
    - start when f3 (3-day mean funding, annualised) > h;
    - end when f3 < r_f, or after T_max days;
    - episode profit = Σ funding in the episode − c_rt (c_rt = 0.38%, entry + exit costs).
- **Y_ep** = annualised return while holding = Σ episode profit / Σ days held × 365.
- **A_i** = one-year carry profit on slot capital = Σ episode profit (over W) × L_i / (L_i + 1). L_i is the leverage
  (section 4); a slot is spot plus margin.
- **Passes** when all 3 hold:
    1. Y_ep × L_i/(L_i+1) ≥ h;
    2. ≥ 2 episodes in W;
    3. share of days with f3 < 0 at most 30%.

**2d. Correlation balance:**
- ρ_i = correlation of coin i's daily funding with the mean of BTC and ETH funding.
- Split the passing coins into a **tied to BTC/ETH** group (ρ_i ≥ median) and a **diversifier** group (ρ_i < median).
- Fill the remaining n − 2 places alternately, diversifiers first, each turn taking the group's coin with the
  highest A_i.
- Skip a coin whose daily price-return correlation with an already chosen coin is > 0.9 (near duplicates).
- If too few coins pass, the portfolio has fewer than n coins. Unused capital stays in reserve.

## 3. Portfolio: capital allocation and per-coin loss limit

**Stress loss of one slot** (fraction of slot capital, from the full history up to the selection date):

  s_i = L_i/(L_i+1) × [ (b_entry − b_q001) + |F7_min| + c_rt ]

  where:
  - b_entry: median premium at entry;
  - b_q001: 0.1% quantile of the 1-hour premium (worst basis at a forced close);
  - F7_min: worst (most negative) 7-day funding sum.

**Weights:**
- w_i ∝ 1/s_i (riskier coins get less capital), capped at 30% of investable capital per coin.
- Slot_i = w_i × 80% C.

**Minimum slot:**
- Each leg ≥ 5 × the exchange's minimum order (so margin rebalances and partial closes can still be placed).
- Each leg ≥ 5 × perp lot step × price (positions adjustable in ≥ 20% steps). Spot has a very fine step, so the spot
  leg buys exactly the rounded perp coin amount and the legs match.
- If a coin cannot reach its minimum slot, drop the coin with the lowest A_i and reallocate.

**Per-coin loss limit:**
- B_i = D_max × w_i.
- If coin i's trade loses (realised + unrealised) ≥ B_i, close it and do not re-enter that coin for the quarter.

**Stress scaling (section 8):**
- k = min(1, D_max / loss of the worst scenario).
- Every slot × k; the difference stays in reserve.
- This is the step that turns "accepted risk" into position size.

## 4. Perp leverage

- **L_i = min(3, 1 / (1.5 × m_i + 0.5%) rounded down to a multiple of 0.5)**
    - m_i: the coin's largest 1-hour close-to-close rise in its history up to the selection date (the mark price is a
      multi-exchange index, so wicks on Binance spot alone do not liquidate);
    - 1.5 is a safety factor, 0.5% is the maintenance margin.
- Meaning: margin can absorb a pump 1.5 times the worst 1-hour pump ever seen, before the hourly margin check runs.
- Examples: DOGE (+37% in one hour in 2021) → L = 1.5. BTC → L = 3.

## 5. Trades: spotting an opportunity (daily at 00:00 UTC)

**Inputs** (only data available at decision time):
- f3: mean realised funding over 3 days, annualised;
- b: mean premium index over the last 24 hours;
- ΔOI_7: log(OI_t / OI_{t−7 days}), OI in coins (free of price moves).

**Funding forecast over T days:** E[f] = μ + (f3 − μ) × (1 − φ^T) / (T(1 − φ)).
- μ: 365-day mean funding;
- φ: 1-day autocorrelation of daily funding over W, clamped to [0, 0.99].
- This is the "persistent, then mean-reverting" funding model seen in step 1.

**Expected hold:** T_i = median episode length of the coin over W, clamped to [T_min, T_max].

**Expected return on capital:**

  Y = [ E[f] × T/365 + (b − b̄) − c_rt ] × L_i/(L_i+1) × 365/T

  - b̄ is the 365-day mean premium. Entering when the premium is above normal adds the basis convergence.

**Enter when all 4 hold:**
1. Y ≥ h: expected profit covers costs and opportunity cost.
2. f3 > h. Funding has been high for at least a few days, so the system **does not enter at the start of a rise**.
3. ΔOI_7 > 0: new longs are still arriving and pushing funding up; **no entry once money is leaving**.
4. b > 0: perp trades above spot, confirming longs are paying.

Also: the portfolio is not in the D_warn state, and the coin is not locked for the quarter after hitting B_i.

**Size:**
- The whole slot_i: spot leg = slot × L/(L+1), perp margin = slot / (L+1).
- No scaling by signal strength, to avoid extra parameters.

**Execution** (simulation assumption):
- Both legs fill at the open of the 00:00 bar.
- Fee + slippage per side: spot 0.12%, perp 0.07%, so c_rt = 0.38% of leg value.

## 6. Trades: managing an open position

**Every hour:**
- Rebalance margin when perp margin leaves [50%, 200%] of target (perp-leg value / L). Split the total back into spot
  L/(L+1) and margin 1/(L+1), same coin amount on both legs.
- Liquidation in the simulation: checked at an estimated mark price at the start and end of each hour
  (spot × (1 + premium)).
- Per-coin loss limit B_i and D_max are checked every hour.

**Daily at 00:00, exit early on any of 3:**
1. Forecast funding over the next 7 days, E[f] with T = 7, < r_f: a USDT deposit pays more.
2. OI flush: z-score of the 1-day ΔOI (versus 90 days) < −2. Longs are being liquidated or leaving en masse and
   funding is about to collapse.
3. The coin leaves the portfolio at the next quarterly selection.

**Otherwise:**
- Hold until the expected date T_i, then close.
- On that date, if all 4 entry conditions hold, **extend** by another T_i days without closing and reopening (no
  costs), counted as a new trade. One continuous hold is still capped at 3 × T_max.

## 7. Evaluation (walk-forward, no "free optimisation" period)

- Period: 2022-01-01 to the latest data, portfolio reselected quarterly. OI for most coins starts in 2021-12.
- Every decision uses only data before it.
- On hitting D_max in the simulation: close everything, pause 30 days (standing in for the trader's review), then
  restart with the equity peak reset. Every hit is recorded.
- Known limitations:
    - The universe is the 20 most liquid pairs **today**, so there is survivorship bias (coins that died along the
      way are missing).
    - Minimum order and lot step use the exchange's current values.
- The 6 design pairs were seen in the MVP (2022–2023), so the walk-forward is not a fully clean holdout test. The
  final word is a **forward (paper) test of ≥ 3 months**.
- **PASS only if all 5 hold:**
    1. return on C after all costs ≥ 8%/yr;
    2. drawdown ≤ D_max;
    3. 0 liquidations;
    4. positive in ≥ 4 of 5 years (2022–2026);
    5. no stress scenario (section 8, excluding the USDT depeg) loses more than D_max after scaling by k.
- **Reported:**
    - return per year and per coin;
    - funding / basis / fee split;
    - % of time capital is in use;
    - holding time;
    - number of margin rebalances;
    - return on invested capital;
    - comparison with a 5%/yr USDT deposit.

## 8. Stress tests

**Historical:** portfolio PnL in the walk-forward over these windows:

| Event | Window |
| --- | --- |
| LUNA | 2022-05-07 → 2022-05-20 |
| FTX | 2022-11-06 → 2022-11-20 |
| August 2024 crash | 2024-08-02 → 2024-08-09 |
| 10 October 2025 crash | 2025-10-09 → 2025-10-16 |

**Hypothetical** (applied to a portfolio with every slot in a trade):

| Scenario | Assumption |
| --- | --- |
| S1 pump and dump | every coin rises 1.5 m_i in one hour, then returns to its old price within 4 hours before the hedge is restored. A liquidated position loses its margin + a 1% liquidation fee, and the naked spot leg takes the dump |
| S2 crash + basis break | price −40% in one hour, premium −3% exactly when everything must be closed (D_max or exchange) |
| S3 negative funding | −0.3% per 8 hours on every position for 3 days (time for the early-exit rule to act) |
| S4 ADL in a crash | every altcoin short leg is auto-closed by the exchange at a −30% low, and the naked spot leg loses another 15% before the hedge is restored. BTC/ETH are not deleveraged |
| S2 + S4 together | as on 10 October 2025 |
| S5 USDT −10% | the carry book is in USDT, so ~10% of all capital is lost. This risk is outside the strategy: reported only, not used for scaling |

k = min(1, D_max / max(S1, S2 + S4, S3)).

## 9. Expected return from accepted risk

  E[R] = k × Σ_i (slot_i / C) × u_i × Y_i

- u_i: share of time coin i is in a trade;
- Y_i: return on capital while held.

The walk-forward gives the realised u_i and Y_i. The formula shows the trade-off: a higher return needs a higher
D_max (larger k) or capital in use for more of the time.
