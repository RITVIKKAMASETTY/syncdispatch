# Judge demo script (about 8 minutes)

Setup (before the judges arrive): `python3 scripts/demo.py check` → all OK; `python3 scripts/demo.py start`
(D1, seed 1, 60x, paused). Open four browser windows on the live replay web port (default http://localhost:5181):
`/customer`, `/store`, `/rider`, `/ops`. Keep the backup ready (below). **Never present recorded output as live.**

| Minutes | Show | Where |
| --- | --- | --- |
| 0–1 | The problem (10-minute grocery delivery without pushing riders), the one main idea: **safety-first just-in-time batching**, supported by standby advice; the safety rules (speed caps, breaks, shift limits, no countdown, no penalty for declining) | slide / README §1 |
| 1–2.5 | One order across all four screens: customer holds and confirms (ETA shown), store picks and packs, rider accepts and delivers, operations sees it | `/customer` → `/store` → `/rider` → `/ops` |
| 2.5–5 | Press the judge buttons (ops → *Rain, shortage & recovery*): heavy rain, rider shortage, a stopped rider, a stock record error. Show the level changes, the response timeline and **Why?** for each | `/ops` |
| 5–5.5 | One failure drill: `python3 scripts/drill.py run worker-dispatch --times 1 --yes` (dispatch worker killed, restarted, no duplicate) | terminal + `/ops` → *Service health* |
| 5.5–7 | Side-by-side replay (ops → *Side-by-side replay*), labelled **recorded simulation replay**: same tape, baseline vs final method | `/ops` |
| 7–8 | Final results **including misses**, limits, and the pilot plan | docs/final-report.md, docs/pilot-plan.md |

## Backup (if anything fails live)
* A screen recording of a real rehearsal run (`data/demo/rehearsal-*.mp4`), labelled "recorded rehearsal".
* Saved reports: `data/judge/*/judge-report.html`, the final evaluation report.

## Rehearsals
Rehearse 3 times from `python3 scripts/demo.py reset` + `start`; record the real timings and any failure in
`docs/demo-rehearsals.md`.
