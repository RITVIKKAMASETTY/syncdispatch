# Step 4 frozen evaluation plan (APPROVED by the user on 2026-11-28)

Approved before the final-evaluation seeds 1000–1009 were used or inspected. S1–S5 are evaluated in one
run (`--label final`), S6 separately (`--label s6 --scenarios S6`).

## What is frozen before opening the final seeds

`scripts/sim.py freeze-evaluation --approved-by "<name>"` records, in `sim/evaluation-freeze.json`:
the git commit (must have no uncommitted changes to code or inputs), SHA-256 of `sim/config.json` (frozen baseline
`sim-config-4`), `sim/smart-dispatch.json` (policy `smart-1`), `sim/frozen-baseline.json`, this plan, the map
manifest, the matrix manifests, the dependency locks and a hash of all simulator/backend code.
`scripts/sim.py evaluate` refuses to run if any of these changed and never overwrites an earlier result.

## Methods and pairing

* A = frozen baseline (`baseline`), B = full Step 4 method (`smart`), same roster (300), service window (15 min),
  cost rates, Safety Guard (15-min planning reserve), capacity limit, stock and picking rules.
* Runs are paired by (scenario, seed) and must use the identical tape checksum (checked; a mismatch aborts).
* Seeds 1000–1009 (10 seeds).

## Scenarios

* Primary: **S3** (dinner surge with heavy rain).
* Also reported: S1, S2, S4, S5.
* S6 separately for speed and stability: whether EVERY decision is under 2 s, latency percentiles, backlog
  (max active orders, unfinished at hard stop) and fallback counts.

## Reported for every scenario

Every seed; means; paired differences; 95 % paired bootstrap intervals (10,000 resamples, fixed seed); all order
outcomes (delivered, refused capacity / stock, unfinished); mean delivery time over all delivered orders AND over
orders delivered by both methods; cost per delivered order (scheduled rider pay incl. idle time, travel, pickers);
rider utilisation; orders per paid rider hour; workload fairness; stock availability; ETA error (its < 2 min target
is separate and may stay failed until Step 5); packed-bag and rider waiting; batched share; auditor result;
decision latency.

## Targets (primary scenario S3, means across the 10 seeds)

Pass if **delivery time is at least 15 % lower OR on-time success is at least 20 % higher**, with **cost per
delivered order not higher**.

* On-time: both relative % change and percentage-point change are reported. Until the organisers confirm the
  meaning, a result passing only one meaning is labelled **unresolved**.
* A delivery-time pass that comes with fewer completed deliveries is **inconclusive** (it must not rely on refusing,
  cancelling or leaving harder orders unfinished).
* Every safety audit must pass; any failure is reported, never hidden.

## If a target fails

Report it as failed. Any change to the method goes back to development seeds 1–20; a re-tuned version must be
evaluated on a NEW reserved set (e.g. 2000–2009) and the first result is kept. Bug reruns are recorded and both
methods are rerun where affected. Reruns for verification keep the same inputs and are labelled as reruns.

## Addendum (2026-11-29, approved by the user): second evaluation after the safety fixes

The first final result (seeds 1000–1009, policy `smart-1`) is kept as recorded: delivery targets met, safety audit
FAILED in 6/50 runs (README §12.6). Approved fixes (policy `smart-2`): (1) no leg planned or ridden faster than the
condition's speed cap (float tolerance as the auditor; baseline legs already within it); (2) unique trip ids after a
pair is split; plus a fixed bound of 150 waiting orders considered per cycle (oldest first) for S6 speed.
Procedure: ablation on development seeds 1–20 (S3); proceed only if every run is audit-valid; then the same plan as
above on the NEW reserved seeds **2000–2009** (never used before), S1–S5 together (`final2`) and S6 separately.
