# SyncDispatch Compare

**SyncDispatch is decision software for quick-commerce delivery.** For every order it decides which store packs it, how the picker walks, which orders share a trip, which rider goes and what arrival time to promise.

This app shows what those decisions are worth. You place a grocery order, then watch the same order go through two systems side by side: a **Traditional** rule-based one and **SyncDispatch**.

| 100 orders in an evening peak, 40 riders | Traditional | SyncDispatch |
|---|---|---|
| Average delivery | 20.0 min | **16.5 min** |
| Delivered within 20 min | 57% | **76%** |
| Delivery cost per order | ₹102 | **₹86** |
| Error in the promised arrival time | 6.8 min | **1.4 min** |

These are simulated results: real Bengaluru roads, synthetic orders, average of 5 seeds. [All results](#measured-results-osrm-roads-100-orders-in-60-min-5-seeds-each) · [Limits](#assumptions-and-limits)

**Contents:** [The problem](#the-problem) · [How it works](#how-it-works) · [Is the comparison fair?](#is-the-comparison-fair) · [What each step adds](#what-each-step-adds) · [Using it in an existing business](#using-it-in-an-existing-business) · [Run](#run) · [Screens](#screens) · [Presenting](#presenting) · [Methods in detail](#where-the-optimisation-and-ml-sit-backendhsenginepy) · [Disruptions](#disruptions) · [Plan tomorrow](#plan-tomorrow)

## The problem

In an evening rush, simple rules fail together. The nearest store gets every order, so its pickers fall behind. Its riders are all out while riders at another store stand idle. Popular items run out. The customer was still promised the usual time, so the order is late as well as slow.

Each rule looks sensible alone. The trouble is that none of them sees what the others are doing.

## How it works

Every order goes through 7 stages. Both systems do the same stages and decide differently:

| Stage | Traditional | SyncDispatch |
|---|---|---|
| 1. Placed | Reorders an item after it runs out (40 min) | Forecasts demand and moves stock before the shelf is empty (15 min) |
| 2. Store | Nearest store that has every item | Compares stock, picking queue, riders and road time across all stores |
| 3. Picking | Walks in the order the items were listed | Shortest walk through the aisles |
| 4. Packed | One order per trip | Up to 3 nearby orders per trip, if nobody is delayed much |
| 5. Rider | First free rider of that store | Matches all waiting orders and free riders together, across stores |
| 6. On the way | Straight to the customer | Stop order with the least total waiting |
| 7. Delivered | Promised 15 min + 2 min per km | Promised time from a model using 17 live signals, updated as the order moves |

SyncDispatch replans riders and batches every 15 seconds, so it adapts when it rains, riders log off or stock runs out.

**Words used here**

- **Dark store:** a small warehouse that only serves online orders.
- **ETA:** estimated time of arrival, the delivery time promised to the customer. *ETA error* (MAE) is how many minutes off it was on average.
- **On time:** delivered within the 20-minute promise.
- **Batch:** orders that share one rider trip.

## Is the comparison fair?

- **Same inputs.** Both systems get the same orders, stock, riders, roads, travel variation and random seed. Each runs on its own copy of the city, so neither affects the other.
- **Nothing is scripted.** The simulator computes every delivery result on screen, including runs where Traditional wins.
- **The same disruptions** hit both at the same minute.

**Where Traditional comes from.** It is a baseline made of simple rules. It is *not* a copy of Blinkit, Zepto or Instamart, whose systems are private and more advanced.

| Rule | Basis |
|---|---|
| Nearest store with every item | [Shopify's default order routing](https://help.shopify.com/en/manual/fulfillment/setup/order-routing/understanding-order-routing) |
| Simple rider assignment | Similar to [Tookan's nearest available agent](https://help.jungleworks.com/knowledge-base/auto-allocation/) and [Mixfood's earlier nearest-courier method](https://dev.to/mixfood/how-we-distribute-orders-among-couriers-at-mixfood-3ha1) |
| Riders tied to one store, longest-waiting rider first, one bag per trip, list-order picking, 40-min restock, ETA formula | Our own simplifications |

Some real apps already [suggest the shortest picking path](https://news24online.com/business/how-do-zepto-blinkit-instamart-and-other-apps-deliver-items-at-your-home-in-just-10-minutes-read-whole-mechanism-here/695870/). Giving Traditional that too barely changes the result: 19.8 min, against SyncDispatch's 16.5.

SyncDispatch's rider matching follows published work: [FoodMatch](https://arxiv.org/pdf/2008.12905), co-written with Swiggy, also combines batching with minimum-cost matching.

## What each step adds

One SyncDispatch step switched off at a time (clustered peak, 40 riders, 5 seeds; `python scripts/ablation.py`):

| Switched off | Avg delivery | On time | Cost / order | Other effect |
|---|---|---|---|---|
| Nothing (full SyncDispatch) | 16.5 min | 76% | ₹86 | |
| Forecast restocking | 17.4 | 70% | ₹95 | |
| Cross-store riders | 17.0 | 72% | ₹91 | |
| Shortest picking walk | 16.7 | 76% | ₹88 | Walk 60 → 69 m |
| Batching | 16.6 | 76% | ₹87 | |
| Smart store choice | 16.6 | 73% | ₹87 | Complete orders 99.8 → 90.6% |
| ETA model | 16.5 | 76% | ₹86 | ETA error 1.4 → 1.8 min |

No single step explains the gain. Restocking and cross-store riders matter most; batching and picking add little alone.

## Using it in an existing business

SyncDispatch is meant to sit beside a company's current system. A company sets itself up at `/setup` and gets an API key; from then on `POST /api/v1/decide` decides each order on that company's own stores, catalogue and shelf layout. **Live stock, rider GPS and webhooks are planned, not built:** stock is still simulated, and riders and pickers are the numbers entered per store.

```mermaid
flowchart LR
  A["Company's system<br/>orders, stock, rider locations"] --> B["SyncDispatch<br/>decides"]
  B --> C["Company's system<br/>store, picking, batch, rider, ETA"]
  B -. "no answer in time" .-> D["Company's own rules"]
```

- **What stays:** the company's app, payments, inventory and rider app.
- **Who it is for:** grocery chains, supermarkets and pharmacies without their own optimisation team.
- **How it would roll out:** a 30-day pilot on up to 3 stores: week 1 shadow (SyncDispatch decides, the company's rules still run), week 2 advisory (staff see the suggestions), weeks 3–4 autopilot (picking walk and ETA first, then store choice and riders). Then the other stores, about 5 a week. `/setup` prints this plan with dates.
- **Proposed price** (`/bill`): the pilot is free. After it, one price per store per month, lower for every store as the company grows: ₹22,000 up to 50 stores, ₹17,500 at 150, ₹12,000 from 500 (a straight line in between), plus 18% GST. At 2,140 orders a day (DAM Capital estimate for Zepto, Jan–Mar 2026), our cost per store is ₹17,422, ₹13,991 and ₹9,591 at those sizes, which leaves about 20% of revenue as profit. Each store saves about ₹2.0–4.0 lakh a month in rider cost (simulator estimate). No customer has tested these prices.

### Setting up a company (`/setup`)

Five steps, saved as you go:

1. **Stores:** click the map or paste a spreadsheet; pickers, riders and store format for each. Stores outside the road-data area are flagged.
2. **Catalogue:** the demo catalogue, or a CSV of SKU, name, category, price and popularity.
3. **Store layout:** aisles, bays, spacing and the packing desk per store format. Popular items go nearest packing automatically, or import a planogram. A floor plan shows the SyncDispatch walk next to the list-order walk for a sample basket.
4. **Connect:** the API key, a test order on the company's own stores, and curl, Node and Python versions of the same call.
5. **Go-live plan:** a readiness checklist, pilot stores, dates and the price after the pilot.

The key is kept in the browser; the server stores only its SHA-256 hash. `node frontend/e2e/setup_flow.mjs` runs the whole flow in a browser.

## Run

**You need** Python 3.12+, Node.js 22.12+ and, for real road times, Docker.

First time only, from this folder:

```bash
python3 -m venv ../.venv
../.venv/bin/pip install -r backend/requirements.txt websockets
```

Then:

```bash
./dev.sh
```

On Windows, use the PowerShell steps in the [main README](../README.md#run-it) instead of `dev.sh`.

Open http://localhost:5180 and click **Watch the race**. The script installs the frontend packages on first use and starts everything:

| Part | Port |
|---|---|
| Web app (React, Vite, Tailwind, MapLibre GL, Leaflet) | 5180 |
| API (FastAPI, SQLite) | 8100 |
| OSRM road routing, dry / rain (Docker) | 5121 / 5122 |
| Redis, for screen sync (Docker) | 6391 |

- Without Docker or road data the app still runs. Travel falls back to a straight-line estimate and screen sync uses memory.
- `GET /api/health` reports which mode is active.
- OSRM reads `../data/osrm/dry` and `../data/osrm/rain`, the two-wheeler profiles built by the map step of the main project in the parent folder. The rain network is used inside rain windows; without it, rain legs use dry times × 1.4.
- If OSRM is busy, the app retries instead of silently switching a run to straight-line distances.

**Checks**

| What | Command | Time |
|---|---|---|
| Unit tests (30; pass with OSRM and with `HS_OSRM_URL=""`) | `cd backend && ../../.venv/bin/python -m pytest -q` | 20 s |
| Browser smoke test (app running; main pages, guided stages, sync, disruptions; fails on any console error) | `cd frontend && node e2e/smoke.mjs` | 1 min |
| Fleet results table | `python scripts/grid.py` (or `grid.py 30`) | 5 min |
| What each step adds | `python scripts/ablation.py` | 1 min |
| Riders needed per order volume, dry and rain (writes `backend/models/staffing.json`; needs both OSRM servers) | `python scripts/calibrate_staffing.py` | 20 min |
| Disruption table | `python scripts/disruptions.py rain,riders,stockout` | 3 min |
| Your single order, 30 random pins | `python scripts/single_order.py [rain,riders,stockout]` | 3 min |
| Retrain the ETA model | `cd backend && python -m hs.train_eta` | 4 min |
| ETA learning replay, 49 days (writes `backend/models/eta_learning.json`; needs both OSRM servers) | `python scripts/eta_learning.py` | 2 min |

Run the measurement scripts at most 2–3 at a time: one local OSRM serves them all.

## Screens

| Route | What it shows |
|---|---|
| `/shop`, `/shop/checkout` | Catalogue, search, cart, map pin (moved to the nearest road), **Place order**, **Simulate 100 orders** |
| `/track/:runId` | **Your order**: two 7-stage progress rows, live ETA, "Where your order's time went" (per-step minutes for both systems), "The city around your order", and per-stage visuals with a "Why" line. Includes store choice on road routes, the picking floor plan, the batch trip, the whole fleet at the moment of rider assignment (usable, other-store or busy), and the live road route. Guided: stays on each stage until **Next**, then animates to the next one (see "Your single order"). |
| `/ops/:runId` | **All orders**: two 3D city maps (store towers grow with the orders inside; **Your order** flies down to street level, where OpenStreetMap buildings stand in 3D) with riders moving along real roads, live KPIs, stage mix, decision feed, orders table. A **2D map** switch uses the flat map, and it is the default where the browser has no WebGL |
| `/results/:runId` | KPI comparison, charts, all metrics, targets, CSV export, replay |
| `/plan` | **Plan tomorrow**: orders per store and hour with a likely range, forecast accuracy, riders and pickers per hour, and a simulator check of the busiest hour |
| `/learn` | **ETA learning**: 7 simulated weeks where the city changes and the ETA model is retrained weekly from deliveries, with versions, a drift alarm and error by day |
| `/plan/stock` | **Stock for tomorrow**: units of each item per store for 7–10 pm in the same shelf space, what each neighbourhood buys more of, items to move between stores, and a simulator check |
| `/bill` | Pricing for companies: price per store by company size, our full monthly costs, an estimate of fee and saving, and a sample invoice (proposed prices) |
| `/setup` | Company setup: stores, catalogue, store layout, API key with a test order, and a dated go-live plan |
| `/city` | **Live 3D city**: every order, rider and store in 3D, with rain, rider shortage and empty shelves switched on mid-run |
| `/lab` | **The Lab**: race the shortest picking walk in a 3D store, and drag riders and orders to compare one-by-one with joint matching. Runs in the browser (`frontend/src/lib/lab.ts`), using the store floor and walking rules of `world.py` and `picking.py`; the matching game counts distance only |
| `/conditions`, `/story/:kase` | **Stress**: rush hour, rain, rider shortage and stock-out, each explained as a short story with both systems' rules |
| `/integrate` | Where the decision API sits, a three-step rollout and a live request |
| `/m/:runId` | Follow one order on a phone |
| `/ops` | Past runs (SQLite) |

**Sync screens:** this button on any playback bar puts every screen open on that run on one shared clock. For example, the judge's tracking page and a projected dashboard stay in step. It runs over a WebSocket at `/api/ws/runs/{id}`, with session state and pub/sub in Redis.

## Presenting

1. Start Docker (OSRM, OSRM rain, Redis) and `./dev.sh`. The landing header should read **Live road network + rain roads · sync: redis**. An amber pill there means straight-line travel; start Docker first.
2. **Watch the race** on the landing page fills a 4-item basket and a pin inside the evening rush near Ulsoor, then opens checkout. Press **Place order**.
   - This pin was picked by testing 6 candidates over 12 random seeds each. SyncDispatch was faster in 12 of 12, with a median gain of 18.1 min. Single orders still vary; a given seed can show a smaller gain.
3. On **Your order**, step through the 7 stages with → / Space / Enter or a presentation clicker (Page Down / Page Up). Pressing again while the map is moving skips the animation. ← goes back, R replays the stage, Home starts over. After stage 7 a verdict card links to **Watch all N orders**, **Full results** and **Pricing for companies**.
4. On the dashboard, Space plays and pauses; ← / → move 1 minute.
5. Anywhere: **P** turns on presenter mode (larger text, remembered), **F** goes full screen, **?** lists every key.

## Where the optimisation and ML sit (`backend/hs/engine.py`)

| Stage | SyncDispatch method |
|---|---|
| 1 Placed | Stock check at every store. Zone demand trend and smoothed forecast. Stock-out risk triggers a proactive 15-min transfer sized to 45 min of forecast demand (25–60 units). A shelf an order finds empty is refilled too, even if nobody could buy from it. Traditional reorders 25 units only when a shelf hits zero (40 min). |
| 2 Store | Score = expected arrival (road time; orders ahead counted as rider trips at the live batch size) + 25 min per undeliverable item + 2 min per substitution (only from a fixed list of real substitutes, e.g. one bread for another; never milk → butter). Leaves the nearest store only for a gain of at least 3 min. |
| 3 Picking | Exact shortest walk over the aisle graph (nearest-neighbour + 2-opt for long lists) |
| 4 Packed | Batches of up to 3 orders and 16 units within 2 km. A batch may never make an order late, or add more than 2 min to one already late. |
| 5 Rider | Hungarian assignment over idle and repositioning riders. Cost = road time to the store, minus an age priority, plus fairness and fatigue tie-breakers. Cross-store dispatch. |
| 6 Route | OSRM road times; stop order minimises total customer wait |
| 7 ETA | LightGBM on 17 features, including a fleet-queue estimate of when a rider frees up (riders about to log off count as unavailable), rain forecast for the next hour and riders offline. Trained on runs with and without disruptions. Seeds 100–219 train, 220–249 validation, 250–279 test. |

ETA model test error (`models/eta_report.json`), by fleet load at checkout:

| Load | MAE |
|---|---|
| Light | 1.1 min |
| Busy | 2.5 min |
| Overloaded | 9.4 min |
| All | 4.4 min (formula: 6.0) |
| No disruption | 2.3 min (formula: 2.7) |
| Disrupted | 6.1 min (formula: 8.7) |

The test set spans 20–40 riders, all demand levels and random disruptions, so it is harsher than the app's defaults (in the app's own scenarios the error is 0.9–2.0 min with 40 riders; see below).

When riders are overloaded, waiting time can't be predicted well at checkout. The ETA shown to the customer is updated as the order moves.

## Measured results (OSRM roads, 100 orders in 60 min, 5 seeds each)

**40 riders (default)**

| Customers | Demand | Avg delivery (Trad → HS) | On-time | Cost / order | ETA MAE | Complete orders |
|---|---|---|---|---|---|---|
| Clustered | normal | 16.5 → 13.8 min (−16%) | 74 → 93% | ₹103 → ₹90 | 5.8 → 0.9 | 98.8 → 99.8% |
| Clustered | peak | 20.0 → 16.5 (−18%) | 57 → 76% | ₹102 → ₹86 | 6.8 → 1.4 | 98.4 → 99.8% |
| Clustered | surge | 19.9 → 16.9 (−15%) | 58 → 75% | ₹104 → ₹88 | 6.7 → 1.7 | 98.8 → 99.6% |
| Balanced | normal | 18.3 → 14.9 (−19%) | 67 → 88% | ₹112 → ₹94 | 6.3 → 1.1 | 98.6 → 99.6% |
| Balanced | peak | 22.2 → 18.2 (−18%) | 52 → 67% | ₹112 → ₹91 | 8.0 → 1.6 | 98.4 → 99.6% |
| Balanced | surge | 23.0 → 20.0 (−13%) | 48 → 58% | ₹113 → ₹97 | 8.0 → 2.0 | 98.6 → 99.2% |

"Complete orders" counts orders that kept every item. When no store the system checks has an item, it is removed at checkout, so the customer knows before paying. Neither system ever sends a bag with an item silently missing.

Dispatch rules:
- **SLA triage:** orders that can still make their promise go first. Orders packed for more than 6 min get a starvation bonus.
- **Store reserve:** a store lends riders only beyond its reserve plus the bags already on its counter.
- **Committed riders:** a rider matched while still riding to a store is committed at once. Without this, an old bag could be skipped again and again by newer orders, because the plan is redone every 15 s.
- **Repositioning:** a freed rider weighs one waiting order against 60 s of empty riding, so riders serve nearby stores instead of crossing the city.

**30 riders (stress test: riders short in both systems)**

| Customers | Demand | Avg delivery | On-time | Cost / order | ETA MAE | Complete orders |
|---|---|---|---|---|---|---|
| Clustered | normal | 21.0 → 16.2 (−23%) | 53 → 81% | ₹96 → ₹82 | 7.2 → 1.6 | 98.8 → 99.8% |
| Clustered | peak | 26.5 → 21.4 (−19%) | 38 → 49% | ₹99 → ₹86 | 10.4 → 2.9 | 98.4 → 99.4% |
| Clustered | surge | 25.8 → 21.3 (−17%) | 44 → 55% | ₹98 → ₹87 | 10.5 → 3.0 | 98.8 → 99.8% |
| Balanced | normal | 24.7 → 18.5 (−25%) | 47 → 63% | ₹106 → ₹84 | 9.3 → 1.6 | 98.6 → 99.6% |
| Balanced | peak | 29.9 → 24.1 (−19%) | 38 → 43% | ₹109 → ₹87 | 13.2 → 2.8 | 98.4 → 99.8% |
| Balanced | surge | 29.9 → 25.1 (−16%) | 37 → 42% | ₹108 → ₹90 | 13.5 → 3.5 | 98.6 → 99.4% |

SyncDispatch was faster and cheaper in every combination tested. The large gains come when demand piles up near one store. With 40 riders the ETA target (2 min or less) is met in all 6 scenarios, and the 15% delivery-time target in 5 of 6. Balanced surge reaches 13%: of its 20 min, about 10–11 min is the ride itself, fixed by road distance, and SyncDispatch already removes most of the rider wait; tuning batch size, batch radius and priorities did not move it further. SyncDispatch keeps more orders complete in every combination. With 30 riders SyncDispatch is still faster and cheaper everywhere, but on-time stays below 60% in peak and surge for both systems: better dispatch cannot create rider capacity. Traditional is slowest in the balanced layout, because a stock-out at the nearest store sends the whole order to a farther store, with a longer ride and riders based there.

### Your single order

A lone order says nothing about dispatch, so a judge's run always has other customers (at least 60).

Checkout offers four scenarios:

| Scenario | Other orders | Share near your pin |
|---|---|---|
| **Rush near you** (default) | 100 | half, within about 0.5 km |
| Busy city | 100 | none (rush around Ulsoor / Shivajinagar) |
| Heavy rush near you | 150 | half |
| Quiet evening | 60 | none |

Your order arrives 36 min into the hour. Each order uses a fresh random seed of 1000 or more, so it never reuses an ETA training or test seed. The seed is saved with the run, so it replays exactly.

Measured over 30 random pins with "Rush near you" (3 items, 40 riders): With a random seed per pin, as checkout does: **SyncDispatch was faster for 27 of 30 and slower for 3 (by at most 2.1 min). Median 13.6 min sooner.**

At a pin about the same distance from all three stores (12.9765, 77.5912), the gain was small (0–4 min in most seeds, measured before Traditional's stock check was added). Checkout warns about such pins: when the two nearest stores are less than 0.5 km apart in distance, it says the gap will be smaller and suggests a spot nearer one store or inside the pink evening-rush circles on the map.

When nothing is congested ("Quiet evening"), both systems look alike and Traditional can be a little quicker, because its own riders stand idle at every store. When an item is out of stock nearby, Traditional sends the whole order to the next store that has everything. SyncDispatch weighs that trip against picking queues, free riders and close substitutes.

**Track page:** guided by default. It stays on a stage until you press **Next**. The clock then runs smoothly to the moment both systems have reached the next stage, and the faster one visibly gets there first ("already at …" / "still at …"). Each stage has a plain-language card with both systems' numbers and the time gap. Below the stage panels:
- "Where your order's time went": minutes per step.
- "The city around your order": the live backlog in each system, plus the average for orders placed within 10 min of yours.

"Free play" switches back to a normal clock.

**Dashboards:** every chart and KPI has a "How to read" line and a sentence computed from the run.

## Plan tomorrow

`/plan` forecasts tomorrow's orders per store and hour, then suggests the riders and pickers to cover them (`backend/hs/forecast.py`).

**Forecast.** 12 weeks of order history per store and hour, 6:00 to midnight. The history is **synthetic**: we built in morning and evening peaks, busier weekends, about 50% more orders in rain, slow growth and day-to-day noise. The model isn't told these rules and has to learn them from the numbers.

- **Model:** LightGBM. It uses the hour, weekday, store, tomorrow's rain forecast, and orders at that hour yesterday, a week ago and over the last 4 same weekdays. Two more models give the likely range (10th to 90th percentile).
- **Test:** the last 2 weeks are held back and predicted:

| Average error, city orders per hour | |
|---|---|
| Our model | 11.9 |
| Average of the last 4 same weekdays | 13.0 |
| Same as last week | 17.6 |

The likely range held the real number 78% of the time; it should be about 80%.

**Riders.** `scripts/calibrate_staffing.py` runs the simulator at 40 to 190 orders an hour, on dry roads and in rain. For each volume it finds the fewest riders at which SyncDispatch delivers 85% of orders within 20 minutes (3 seeds; pickers sized so picking never limits the result).

| Orders per hour | 40 | 70 | 100 | 130 | 160 | 190 |
|---|---|---|---|---|---|---|
| Riders, dry roads | 13 | 23 | 31 | 39 | 47 | 54 |
| Riders, rain | 26 | 47 | 71 | 86 | 92 | 110 |

The plan staffs each hour for the **high end** of the likely range, splits riders between stores by their forecast orders, and adds pickers at 2.97 minutes per order, kept 75% busy.

**Check in simulator** runs tomorrow's busiest hour at the high end of the forecast, with the plan and with the same riders split evenly across stores:

| Busiest hour (9 pm), Wednesday | Riders | SyncDispatch on time | Traditional on time |
|---|---|---|---|
| Dry, plan (178 orders) | 52 | 87.6% | 60.1% |
| Dry, same riders split evenly | 52 | 86.0% | 51.7% |
| Rain 5–10 pm, plan (245 orders) | 143 | 82.9% | 68.6% |

How riders are split barely matters for SyncDispatch, which shares riders across stores. It matters for Traditional, whose riders serve only their own store.

**Limits**

- **Rain:** on wet roads, 85% within 20 minutes is at the limit. At 70, 130, 160 and 190 orders an hour, the simulator reached only 82–84% however many riders it had, so the page says so for rain hours. In heavy rain a business would promise a longer time or cap orders.
- **Above the sweep:** above 190 orders an hour the rider number is extended in a straight line, and the page flags it.
- **Even arrivals:** the sweep spreads orders evenly over the hour, and a sharper peak within the hour needs more riders. This is why the main demo uses 40 riders for 100 orders arriving in a peak, while the plan needs 31 for 100 orders spread evenly.
- **Synthetic history:** the history is synthetic and regenerated each day, so the dates are always current. A real deployment would read the company's own order history.

## Stock for tomorrow

The **Stock** tab of `/plan` (`/plan/stock`, `backend/hs/stock.py`) suggests how many units of each item every store should hold for tomorrow's 7–10 pm rush. Each store keeps exactly the shelf space it has today.

**Why it matters.** Neighbourhoods buy differently. In our data, Sadashivanagar buys more fresh food and household goods, Ulsoor more snacks and drinks, and Basavanagudi more dairy. These tastes are **synthetic**: we built them in (`TASTES` in `scenario.py`). The forecast isn't told them and learns them from each store's last 4 weeks of item sales.

- **Without us ("same mix"):** every store gets the city-wide mix of items, scaled to its own shelf space. This is what a chain does without local data.
- **Plan:** forecast each item's sales per store (each store's own mix × tomorrow's forecast orders from the Demand tab). Then give each unit of shelf space, one at a time, to the item most likely to sell it (a Poisson model). Every item keeps at least 2 units.
- **Move today:** items that would run short in one store and are spare in another, as a short list of transfers.

| Average error, units of one item at one store, 7–10 pm (last 14 days held back) | |
|---|---|
| Each store's own mix (ours) | 3.13 |
| One list for every store | 4.44 |
| Same as last week | 5.58 |

Expected units customers want but can't get, all stores, 7–10 pm (Wednesday): **116 with the same mix, 55 with the plan**, in the same shelf space. With rain 5–10 pm it falls from 480 to 408 only, because Ulsoor expects about 1,220 units and holds 834. No mix fits that, so the page tells the store to plan an evening restock.

**Check in simulator** runs tomorrow's 7–10 pm on the road network. Customers buy according to their nearest store's tastes. The run starts once with each stock and uses the same orders, riders and pickers:

| 7–10 pm, Wednesday | Traditional, same mix | Traditional, plan | SyncDispatch, same mix | SyncDispatch, plan |
|---|---|---|---|---|
| **Dry** (359 orders, 46 riders): average delivery | 28.6 min | **19.6 min** | 12.7 min | 12.7 min |
| On time | 69.9% | **75.8%** | 96.9% | 96.9% |
| Orders sent to a farther store | 15.3% | **11.1%** | 3.1% | 3.1% |
| Orders with every item | 99.7% | 100% | 100% | 100% |
| **Rain 5–10 pm** (536 orders, 127 riders): average delivery | 27.7 min | **22.4 min** | 15.1 min | 15.1 min |
| On time | 60.1% | 62.3% | 87.9% | 87.9% |
| Orders with every item | 95.1% | 92.7% | 100% | 100% |

What this shows:

- **The plan helps a company's current system most.** When the nearest store lacks an item, Traditional sends the whole order to a store that has everything, so poor stock shows up as slower delivery. A better plan means fewer of those trips.
- **In rain the result is mixed.** Ulsoor runs out whichever stock it starts with. With the plan, deliveries are faster but slightly fewer orders are complete. Placement can't replace a mid-evening restock.
- **SyncDispatch barely changes,** because it restocks stores during the evening before items run out. The plan matters more to stores without that.
- One simulated evening per case; another day would differ somewhat.

## ETA learning

`/learn` (`backend/hs/eta_learning.py`, `scripts/eta_learning.py`) shows the ETA model staying accurate as real deliveries come in.

**The problem.** The ETA model was trained on simulated history before going live. Cities change: road works, new apartment towers, a new traffic pattern. The map and the ETA formula don't know about it, so a fixed model starts promising times it can't meet.

**The loop.** Every delivered order gives one row: the 17 numbers the ETA used at checkout, and the time the order really took. Every 7 days:

1. **Train a challenger.** Start from the live model and add trees fitted to what it got wrong over the last 4 weeks of deliveries (LightGBM boosting from the live model's predictions). A week-old delivery counts half as much as today's. This way it keeps what it knew and learns what changed.
2. **Test it fairly.** Hold back the last 2 days, which neither model trained on. The challenger goes live only if its error there is at least 3% lower.
3. **Watch for drift.** If ETAs are too early by more than 1.5 minutes on average over 3 days, raise an alarm.

**The demo.** 49 simulated days on OSRM roads, one evening hour per day (normal or peak load, rain on some days), 6,302 orders. On day 8, the city changes in a way only the riders feel:
- trips take 20% longer than the map says (road works);
- reaching the door in zone Z6 around Ulsoor takes 3 more minutes (new gated towers).

The same days are scored twice: once with the shipped model never retrained, once with the learning loop. This is fair, because the ETA only changes what the customer is shown and dispatch never reads it, so the deliveries are identical either way.

| | Before the change | Last 2 weeks, never retrained | Last 2 weeks, learning |
|---|---|---|---|
| Average ETA error | 1.35 min | 3.32 min | **2.56 min** |
| Orders 5+ min later than shown | | 18.4% | **8.5%** |
| ETA too early, on average | about 0 | 2.61 min | **0.67 min** |
| Error in zone Z6 (door change) | | 4.59 min | **2.97 min** |

- The alarm fired on day 9, one day after the change.
- 3 of 6 challengers went live (v2 on day 15, v4 on day 29, v6 on day 43); the others weren't better on the held-back days.

**Limits**

- The deliveries and the change are simulated, and we chose the change.
- The error doesn't return to its old level. Slower roads also make the fleet busier, and a busier fleet is harder to predict.
- The page shows a precomputed replay. A real deployment would run the same loop nightly on the company's delivery log and keep every model version, so rolling back is one switch.
- The main demo keeps the shipped model (v1).

## Disruptions

Checkout and **Simulate 100 orders** each have a disruption picker. Every disruption has a time window in minutes into the hour, and both systems face exactly the same one.

| Disruption | What happens (both systems) | How SyncDispatch responds |
|---|---|---|
| **Rain** (default min 15–50) | Roads switch to a rain OSRM network (second OSRM on :5122, two-wheeler capped at 20 km/h, about 39% slower; without it, dry times × 1.4). Demand rises 50% inside the window. Legs ridden in rain are marked, and maps show rain. | The ETA uses rain road times and the live queue, so promises stay honest. Batching and dispatch use the slower times. |
| **Rider shortage** (default min 20–55) | Half the riders of one store (your nearest) go offline. A rider busy with a delivery finishes it, then goes offline. They come back when the window ends. | Cross-store dispatch and repositioning move riders from other stores. Traditional's store just queues. |
| **Stock-out** (default min 10–60) | The 4 most popular items, plus yours, run out at one store, and its supplier is late until the window ends. | A transfer from the store with the most stock (up to 25 units, 15 min) instead of waiting for the supplier. Store choice and substitutes route around it. Traditional sends the order to the next store that has everything, or removes the item at checkout. |

**Measured** (clustered peak, 40 riders, 5 seeds, all orders; in-window numbers are similar):

| Disruption | Avg delivery (Trad → HS) | On-time | ETA error | Complete orders | Cost / order |
|---|---|---|---|---|---|
| None | 20.0 → 16.5 min | 57 → 76% | 6.8 → 1.4 | 98.4 → 99.8% | ₹102 → ₹86 |
| Rain | 33.6 → 27.2 | 25 → 31% | 15.3 → 3.6 | 97.5 → 98.6% | ₹105 → ₹88 |
| Rider shortage | 24.8 → 19.2 | 48 → 59% | 11.7 → 2.4 | 98.4 → 99.6% | ₹115 → ₹96 |
| Stock-out | 23.4 → 17.1 | 49 → 72% | 8.4 → 1.5 | 96.0 → 99.6% | ₹121 → ₹90 |
| All three | 41.0 → 31.7 | 20 → 23% | 21.5 → 4.1 | 94.7 → 98.6% | ₹122 → ₹95 |

**Your single order under disruption** (30 random pins, random seeds, "Rush near you", window covering your order):

| Disruption | HS faster | Slower | Median gain | Worst case for HS |
|---|---|---|---|---|
| Rain | 28 | 2 | 21.8 min | 6.3 min slower |
| Rider shortage | 26 | 4 | 20.8 min | 7.3 min slower |
| Stock-out | 30 | 0 | 23.1 min | 3.9 min faster |
| All three | 30 | 0 | 30.2 min | 1.9 min faster |

Limits: in rain, on-time stays low for both systems, because better dispatch can't make roads faster and 50% more orders arrive. The ETA error in rain (3.6 min) is mostly the rider queue under overload, which no checkout estimate predicts precisely; the ETA shown is updated as the order moves. A few single orders are still slower with SyncDispatch under rain or a rider shortage. In those runs a stock-out sent Traditional to another store that happened to have idle riders: in the cases inspected this was chance, not a missed rule.

## Project layout

| Path | Contents |
|---|---|
| `backend/hs/engine.py` | The simulation and both systems' decisions |
| `backend/hs/picking.py`, `routing.py`, `eta_model.py` | Picking walk, road times, ETA model |
| `backend/hs/scenario.py`, `world.py` | Orders, riders, disruptions; stores, products and fixed assumptions |
| `backend/hs/metrics.py` | How every KPI is calculated |
| `backend/hs/forecast.py`, `stock.py` | Tomorrow's orders, staff and stock |
| `backend/hs/train_eta.py`, `eta_learning.py` | Training the ETA model, and retraining it from deliveries |
| `backend/hs/api.py`, `live.py` | REST API and screen sync |
| `backend/hs/workspace.py`, `workspace_api.py` | Company setups: checks, automatic shelf placement, API keys, `/api/v1/workspaces` |
| `frontend/src/pages/` | One file per screen |
| `scripts/` | Scripts that reproduce the tables in this file |

## Assumptions and limits

- **Map:** central Bengaluru road network from OpenStreetMap (ODbL). The 3D map's tiles and buildings come from OpenFreeMap over the internet; without a connection, use the 2D map. Stores and 2,050 customer points are road-snapped points from the main project's map step. Customers, baskets and stock are synthetic.
- **Travel:** OSRM two-wheeler free-flow time × 1.3 evening traffic, with seeded per-customer variation that is identical in both systems. Hard cap of 28 km/h.
- **Cost:** riders ₹110/h and pickers ₹90/h for the whole run, plus ₹3.5/km.
- **On-time:** the denominator is all orders, so cancellations count as not on time.
- **Disruptions** are modelled simply: fixed slowdowns, a fixed set of riders offline, a supplier delay. They do not model real weather or labour data.
- **Company setups** must sit inside the same road-data area. The decision for one order is simulated on the company's stores, either inside a busy hour or on its own, so its stock and other orders are synthetic.
- Simulated gains do not by themselves prove real-world performance.
