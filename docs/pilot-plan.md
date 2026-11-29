# HyperSpeed pilot plan (proposal only)

**Status: a proposal.** Nothing here has been agreed, approved or priced with anyone. No live riders, payments or
hardware are involved. Every duration, sample size and limit below is a *starting proposal* to be agreed in writing
with the partner, qualified reviewers and rider representatives **before** a phase starts. All HyperSpeed results so
far come from a simulator with synthetic data on one laptop; they do not show real-world performance or safety.

## Principles that apply in every phase

* **Safety first.** No speed targets for riders, no countdowns, breaks are never shortened, and declining or pausing
  an unsafe task never carries a penalty or affects future offers. Riders can appeal any decision (see "Rider voice").
* **Human override.** A named supervisor can stop HyperSpeed and return to the existing process at any moment
  (kill switch, below). The existing process stays ready during every phase.
* **Agree limits first.** Pass limits, stop rules and the analysis are written down before data are seen; results
  that miss are reported as misses.
* **Minimal data.** Only what a measure needs, pseudonymised, access-controlled, deleted on schedule.

## Phases

| Phase | Work | Proposed duration | Owner (role) | Sample needed | Gate to continue |
| --- | --- | --- | --- | --- | --- |
| 0 Readiness | Partner agreement; anonymised data-sharing agreement; privacy review; labour-law and road-safety review **by qualified people**; rider consultation; data-protection impact assessment | 6-10 weeks | Partner operations lead + project lead | – | Written approvals from each reviewer |
| 1 Offline replay | Replace assumed demand, picking, handover and travel values with anonymised history; rerun the simulator | 4-6 weeks | Data lead | ≥ 8 weeks of history for the pilot stores; ≥ 20 replayed days | Simulator matches history within agreed limits (below) |
| 2 Shadow mode | HyperSpeed suggests store, rider, batch and ETA; **people decide as today**; no live assignment | 4 weeks | Operations lead | ≥ 20 full days, ≥ 2 rainy days if they occur | ETA accuracy, safety checks and reliability pass |
| 3 Limited live | One store, limited hours, dry daytime first, a supervisor watching with override; rain only after a separate go-ahead | 4-6 weeks | Store manager + supervisor | ≥ 15 operating days at the store | No safety breach; rider and customer measures acceptable |
| 4 Controlled comparison | Up to 3 stores; HyperSpeed vs existing process in planned time blocks or similar zones | 6-8 weeks | Project lead + independent analyst | Agreed by a power calculation from phase 2/3 variance | Agreed gain without higher cost or workload |

### Phase 1 limits (to agree)
Per store and hour band: simulated vs real orders within ±10 %; median picking time within ±15 %; median ride time per
km within ±15 % in dry and in rain; delivered share within ±3 percentage points. If not met: recalibrate and repeat,
or stop. Measures: the same KPIs the simulator reports.

### Phase 2 measures (shadow)
ETA error (mean absolute, target set from phase 1), share of suggestions the Safety Guard would have refused, system
uptime and decision time, suggestion agreement with dispatchers. **Shadow mode cannot measure delivery gains**: its
suggestions do not change what really happens, so any "would have saved X minutes" number is a model estimate, not a
result. Stop rules: any suggestion that would have broken a safety rule is investigated before continuing.

### Phase 3 measures (limited live)
Safety incidents and near misses (target zero, any one stops the phase pending review); rider workload, breaks taken,
declines and pauses; rider survey; customer complaints and on-time share; overrides used. Stop rules: a safety breach,
a rider complaint upheld on safety grounds, a data or privacy incident, or the supervisor's judgement.

### Phase 4 comparison design
Planned time blocks (for example alternating days or half-days per store, fixed in advance) or matched zones. Time
blocks and nearby zones affect each other (shared riders, stock, customers who retry). To handle this: blocks long
enough for riders and stock to settle (no switching mid-peak), a wash-out period between blocks, riders assigned to one
arm per block, and the analysis by block (not by order), reporting spillover measures (rider hours, stock-outs at the
other arm's stores). The analyst who computes the result does not tune the system.

## Rollback and kill switch
* One switch per store (operations screen + a documented command) returns dispatch to the existing process within
  minutes; active trips finish under the existing process; no order or stock record is lost (PostgreSQL holds them).
* Rollback is rehearsed before phase 3 and after every software change.
* Automatic stop: the system pauses new HyperSpeed assignments if the Safety Guard, the database or the dispatcher
  lease fails (already built and drilled in Step 7).

## Rider voice, appeals and no penalty
Rider representatives review the plan in phase 0. In every live phase: a feedback channel in the rider app, a weekly
review with rider representatives, an appeal route for any decision with a human reply within an agreed time, and a
written rule that declining, pausing or stopping for safety never affects pay, ranking or future offers.

## Data protection
* **Minimisation:** order times, store, coarse delivery cell (about 500 m), basket size, picking / ride / handover
  times, pseudonymised rider id. No names, phone numbers or exact addresses leave the partner's systems.
* **Access control:** named roles only; access logged; separate accounts for analysis and operations.
* **Retention:** raw pilot data deleted at the end of the pilot plus an agreed period; only aggregate results kept.
* Privacy and labour reviews are done by qualified people in phase 0; this document is not legal advice.

## Failure support and training
On-call contact during live hours; runbooks for the drilled failures (worker, Redis, routing, database, Safety Guard,
models, dispatcher take-over); store and supervisor training (half a day, before phase 3), rider briefing including
how to pause, decline and report a road.

## Running cost (estimate method, no prices invented)
Costs depend on the partner's hosting and staff rates, which are not known. Estimate as:
`servers (application + database with standby + Redis with replica + routing) x hosting rate x months`
`+ supervisor hours x rate + analyst hours x rate + training hours x rate`.
The prototype runs on one laptop; a pilot needs separate machines, a standby database and redundant proxy and routing
(the laptop is a single point of failure). Software uses no paid services or APIs (see docs/licences.md).
