# HyperSpeed

**Smarter decisions for quick-commerce delivery.** For every grocery order, HyperSpeed decides which store packs it, how the picker walks, which orders share a trip, which rider goes and what arrival time to promise.

Place an order in the demo and watch it go through two systems at once: a **Traditional** rule-based one and **HyperSpeed**.

![HyperSpeed home page with a 3D city showing both riders](docs/images/home.png)

## Results

| 100 orders in an evening peak, 40 riders | Traditional | HyperSpeed |
|---|---|---|
| Average delivery | 20.0 min | **16.5 min** |
| Delivered within 20 min | 57% | **76%** |
| Delivery cost per order | ₹102 | **₹86** |
| Error in the promised arrival time | 6.8 min | **1.4 min** |

These are simulated results on real Bengaluru roads with synthetic orders, averaged over 5 runs. They do not prove real-world performance. [Full results and method](compare/README.md#measured-results-osrm-roads-100-orders-in-60-min-5-seeds-each)

## The problem

In an evening rush, simple delivery rules fail together. The nearest store gets every order and its pickers fall behind. Its riders are all out while riders at another store stand idle. Popular items run out. The customer was still promised the usual time.

HyperSpeed makes these decisions together, and replans riders and shared trips every 15 seconds.

## How it works

| Stage | Traditional | HyperSpeed |
|---|---|---|
| 1. Placed | Reorders an item after it runs out | Forecasts demand and restocks early |
| 2. Store | Nearest store with every item | Compares stock, queue, riders and road time |
| 3. Picking | Walks in list order | Shortest walk through the aisles |
| 4. Packed | One order per trip | Up to 3 nearby orders per trip |
| 5. Rider | First free rider of that store | Matches all orders and riders together, across stores |
| 6. On the way | Straight to the customer | Best stop order on real roads |
| 7. Delivered | Fixed formula for arrival time | Machine-learning estimate from 17 live signals |

Both systems get the same orders, stock, riders and roads. Traditional is a simple baseline, not a copy of any real company's system. [Where its rules come from](compare/README.md#is-the-comparison-fair)

![Dashboard with both systems running side by side on 3D maps of Bengaluru: store towers grow with their queues, rider routes are drawn as lines](docs/images/dashboard.png)

Below the maps, an "Orders tonight" timeline draws your order and the orders placed around it as two bars each, orange for Traditional and blue for HyperSpeed, from the moment the order is placed to the moment it reaches the door. The bars grow as the evening plays.

## When things go wrong

You can switch on three disruptions at checkout. Both systems face the same ones.

| Disruption | What HyperSpeed does | Average delivery |
|---|---|---|
| Rain | Uses rain road times and a realistic arrival time | 33.6 → **27.2 min** |
| Rider shortage | Brings in riders from other stores | 24.8 → **19.2 min** |
| Stock-out | Moves stock between stores or offers a close substitute | 23.4 → **17.1 min** |

## Plan tomorrow

The **Plan tomorrow** page forecasts orders per store and hour from 12 weeks of (synthetic) history, with a weather switch. It then suggests riders and pickers for every hour, and checks the busiest hour in the simulator. On 2 held-back weeks, the forecast's error is 11.9 orders an hour, against 13.0 and 17.6 for two simple rules (measured on 22 December; the history is regenerated each day, so the page's numbers shift a little). [How it works and its limits](compare/README.md#plan-tomorrow)

![Plan tomorrow: orders per hour with a likely range, riders and pickers at the busiest hour, and forecast accuracy](docs/images/plan.png)

Its **Stock** tab suggests how many units of each item each store should hold for the evening rush, in the same shelf space, by learning what each neighbourhood buys more of. In one simulated dry evening, this cut expected missing items from 116 to 55. It also cut Traditional's average delivery from 28.6 to 19.6 minutes, because fewer orders had to go to a farther store. The neighbourhood tastes are synthetic. [Details](compare/README.md#stock-for-tomorrow)

![Stock tab: missing items with one list against the local plan, units per item for one store, and what each neighbourhood buys more of](docs/images/stock.png)

## ETA learning

The **ETA learning** page shows the ETA model retraining itself from delivered orders. In 7 simulated weeks, the city changes on day 8: roads get slower and new apartment towers take longer to reach, and neither the map nor the formula knows. A drift alarm fires the next day. A new version is trained every week and goes live only if it beats the live one on 2 held-back days. Over the last 2 weeks, orders arriving 5+ minutes later than promised fall from 18.4% (never retrained) to 8.5%. [How it works and its limits](compare/README.md#eta-learning)

![ETA learning: the city change, ETA error before and after, the alarm day, and daily error for the frozen and the learning model](docs/images/learn.png)

## Run it

**You need** Python 3.12+ and Node.js 22.12+, on macOS or Linux.

First time only, from the repository root:

```bash
python3 -m venv .venv
.venv/bin/pip install -r compare/backend/requirements.txt
```

Then:

```bash
cd compare
./dev.sh
```

Open **http://localhost:5180**, click **Demo order**, then **Place order**. Press **→** to move through the 7 stages.

![Result card comparing both deliveries of the same order](docs/images/result.png)

*One example order (31.5 min sooner, a busy pin). The gain differs from order to order, and Traditional sometimes wins: over 30 random pins HyperSpeed was faster for 27 and slower for 3, with a median gain of 13.6 min.*

### Real road times (optional)

A fresh clone has no road data because the files are too large for GitHub, so the app uses straight-line travel estimates and its numbers will differ from the tables above. To use real roads, start Docker, then run this from the repository root:

```bash
python3 scripts/dev.py setup
python3 scripts/map.py fetch     # downloads about 535 MB
python3 scripts/map.py clip
python3 scripts/map.py build
```

Start the app again with `./dev.sh`. The home page then shows **Live road network**. The pinned routing image is for ARM computers such as Apple Silicon Macs.

## For companies

HyperSpeed is meant to sit beside a company's current system: their app sends orders, stock and rider locations, and HyperSpeed returns the decision. This connection is planned and not built yet. The proposed price is a free 30-day pilot, then ₹15,000 per store per month.

## Built with

- **Frontend:** React, TypeScript, Vite, Tailwind CSS, MapLibre GL (3D map; OpenFreeMap tiles, no key), Leaflet (2D map), Recharts
- **Backend:** Python, FastAPI, SQLite
- **Optimisation and ML:** SciPy (Hungarian algorithm), LightGBM
- **Roads and sync:** OSRM with OpenStreetMap data, Redis

## What's in this repository

| Folder | Contents |
|---|---|
| [`compare/`](compare/README.md) | **The demo app described here**, with full results, methods and limits |
| `backend/`, `frontend/`, `sim/` | The original platform: customer, store, rider and operations screens, and a city simulator ([manual](docs/platform-steps-1-6.md)) |
| `map/`, `scripts/` | Road data build and project commands |
| `docs/` | Architecture, assumptions, pilot plan and licences |

Map data © [OpenStreetMap](https://www.openstreetmap.org/copyright) contributors (ODbL). 3D map tiles from [OpenFreeMap](https://openfreemap.org).
