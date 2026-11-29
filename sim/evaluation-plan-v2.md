# Final evaluation plan (ruleset v2, Step 7)

Approved by the user on 2026-11-30 ("yes run them, finish everything"); written and frozen BEFORE any final seed is
opened. Nothing here may change after the freeze; a change after seeing results keeps the first result, returns to
development seeds and uses the backup set 4000–4009 for the new version (a bug fix reruns both policies wherever
affected).

## Inputs (frozen by `scripts/sim.py freeze-evaluation-v2`)
Commit, `sim/config.json` (roster 300, service window 900 s, costs), `sim/smart-dispatch.json` (smart-2),
`sim/frozen-baseline.json`, `sim/rules-v2.json` (rules-v2.0), `sim/ml-config*.json`, this plan, `map/manifest.json`,
matrix and closure-matrix manifests, model manifests in `data/ml/models-v2`, lock files, and a hash of all code.
`evaluate-v2` refuses changed or uncommitted inputs and never overwrites a saved run.

## Seeds
Final 3000–3009 (never generated or inspected before the freeze). Backup 4000–4009 (unused).

## Comparisons
* **Primary:** frozen baseline vs final method **P6** (Step 4 matching / just-in-time / batching + standby advice +
  customer ETA model + shortage priority + stock transfers), **S3** (dinner surge with heavy rain), ruleset v2, seeds
  3000–3009, identical tapes (pairs refused otherwise).
* **Secondary** (reported separately): S1, S2, S4, S5, S7–S14, S7X, S9X, S10X, S11X. **S6** only for speed and
  stability.
* **What causes the gain (S3):** P6 without store choice, without matching, without just-in-time assignment, without
  batching, without standby; plus the Step 4 method under v2 (P4v2). Transfers on vs off on S5, S13, S14. ETA model
  on vs off on S3: ETA error only, delivery event logs must be identical.
* Run count: 460 runs.

## Formulas
* On-time success = deliveries complete within 900 s of the attempt ÷ **all order attempts**. Approved substitutes on
  time count as success (shown separately); a split order is timed by its last part; partial, cancelled, refused,
  deferred and unfinished orders are unsuccessful.
* Delivery time = delivery − attempt over delivered orders; also over orders delivered by **both** policies.
* Cost per delivered order = (rider + picker + travel + extra rider / reserve + rain pay + shelter + recovery +
  duplicates + transfers) ÷ delivered (v1 cost model plus the Step 6 additions).
* First-ETA error = mean |delivery − first ETA shown| on delivered orders: the customer (model) ETA for P6, the formula
  ETA for the baseline; the formula ETA error of P6 is also shown.
* Paired differences per seed; 95 % paired bootstrap interval of the mean difference (10,000 resamples, fixed seed).

## Pass rules
| Target | Pass rule |
| --- | --- |
| Delivery gain | primary mean ≥ 15 % lower delivery time **or** ≥ 20 % higher on-time success; on-time reported as relative % and percentage points — if only one meaning passes, **unresolved** (the organisers' meaning is not known); a time gain with worse completion is **inconclusive** |
| Cost | cost per delivered order not higher |
| ETA | first-ETA mean absolute error < 120 s on delivered orders in S3; every other scenario shown |
| Speed | S6 benchmark decision latency reported (p95, p99, max); the live 500+ active-order test is reported separately |
| Safety | no planned or simulated rule violation in any kept run (independent auditor) |
| Repeatability | judge reruns of frozen pairs give identical event logs and KPIs |

## Excluded records
None. Invalid runs are kept and reported; a rerun after an approved bug fix is documented with both results.

## Notes
Ten seeds is a small sample; a mean pass whose interval includes no gain is weak evidence and is reported as such.
