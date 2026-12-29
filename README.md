![SyncDispatch: the same 3D city split in two, a clear evening on the left and a storm on the right, with riders on their routes](docs/images/banner.jpg)

# SyncDispatch

**Smarter decisions for quick-commerce delivery.** For every grocery order, SyncDispatch decides which store packs it, how the picker walks, which orders share a trip, which rider goes and what arrival time to promise.

Place an order in the demo and watch it go through two systems at once: a **Traditional** rule-based one and **SyncDispatch**.

**Contents:** [Results](#results) · [The problem](#the-problem) · [How it works](#how-it-works) · [Take the tour](#take-the-tour) · [When things go wrong](#when-things-go-wrong) · [Plan tomorrow](#plan-tomorrow) · [Run it](#run-it) · [For companies](#for-companies) · [Built with](#built-with)

## Results

| 100 orders in an evening peak, 40 riders | Traditional | SyncDispatch |
|---|---|---|
| Average delivery | 20.0 min | **16.5 min** |
| Delivered within 20 min | 57% | **76%** |
| Delivery cost per order | ₹102 | **₹86** |
| Error in the promised arrival time | 6.8 min | **1.4 min** |

These are simulated results on real Bengaluru roads with synthetic orders, averaged over 5 runs. They do not prove real-world performance. [Full results and method](compare/README.md#measured-results-osrm-roads-100-orders-in-60-min-5-seeds-each)

## The problem

In an evening rush, simple delivery rules fail together. The nearest store gets every order and its pickers fall behind. Its riders are all out while riders at another store stand idle. Popular items run out. The customer was still promised the usual time.

SyncDispatch makes these decisions together, and replans riders and shared trips every 15 seconds.

## How it works

| Stage | Traditional | SyncDispatch |
|---|---|---|
| 1. Placed | Reorders an item after it runs out | Forecasts demand and restocks early |
| 2. Store | Nearest store with every item | Compares stock, queue, riders and road time |
| 3. Picking | Walks in list order | Shortest walk through the aisles |
| 4. Packed | One order per trip | Up to 3 nearby orders per trip |
| 5. Rider | First free rider of that store | Matches all orders and riders together, across stores |
| 6. On the way | Straight to the customer | Best stop order on real roads |
| 7. Delivered | Fixed formula for arrival time | Machine-learning estimate from 17 live signals |

```mermaid
flowchart LR
  O["Orders, stock,<br/>riders, weather"] --> T["Traditional<br/>simple rules"]
  O --> S["SyncDispatch<br/>replans every 15 s"]
  subgraph D["What SyncDispatch decides together"]
    direction TB
    F["Restock early<br/>demand forecast"] ~~~ ST["Store choice"] ~~~ P["Shortest picking walk"] ~~~ B["Batches and riders<br/>Hungarian algorithm"] ~~~ E["Arrival time<br/>LightGBM"]
  end
  S --> D
  R["Road times<br/>OSRM + OpenStreetMap"] --> T
  R --> S
  T --> C["Same evening,<br/>measured side by side"]
  D --> C
```

Both systems get the same orders, stock, riders and roads. Traditional is a simple baseline, not a copy of any real company's system. [Where its rules come from](compare/README.md#is-the-comparison-fair)

### Architecture

![Architecture: the customer interface calls the FastAPI backend, which generates one scenario and runs it through the Traditional and SyncDispatch simulations; the results are compared, stored and sent to the operations dashboard](docs/images/architecture.png)

*"HyperSpeed" in the diagram is SyncDispatch's earlier name. The demo app in `compare/` stores its runs in SQLite; the original platform in `backend/` uses PostgreSQL. The Blinkit and Zepto logos stand for the kind of service being modelled: Traditional is our own simple baseline, not their systems.*

## Take the tour

The screenshots below were taken without the road data installed, so travel is a straight-line estimate and their numbers differ from the results table.

![SyncDispatch home page: a 3D street with a store and a rider under a sunny sky](docs/images/home.png)

### The Lab: beat the picker

Tap six products in the order you would collect them, then race the algorithm around a 3D store. It uses the same floor plan and walking rules as the simulator. Orange walks the list as written, blue takes the shortest walk, violet is you.

![The Lab: six products are tapped in a 3D store, then three pickers race and their walks are compared in metres](docs/images/lab.gif)

The second game matches riders to orders. Drag any scooter or bag and both matchings update as you move it. It counts riding distance only; the real engine also weighs lateness, fairness and shared trips.

![The Lab: scooters and waiting orders on a 3D board, with arcs for one-by-one matching in orange and joint matching in blue](docs/images/lab-riders.png)

### The live 3D city

Watch 50, 100 or 200 orders move through a 3D city. Make it rain, send riders home or empty the shelves partway through, and both systems replan from that minute.

| Clear evening | Storm at rush hour |
|---|---|
| ![3D city on a dry evening with riders on their routes](docs/images/city.png) | ![The same city in heavy rain with dark clouds and late orders in red](docs/images/city-rain.png) |

### Follow one order

Step through the 7 stages of your own order. At each one you see what both systems decided, and why. Here SyncDispatch borrows a rider from another store.

![Order tracking at stage 5, rider: a map of all riders for each system, and the reason for each choice](docs/images/track.png)

### The dashboard

Both systems run side by side on 3D maps of Bengaluru. Store towers grow with their queues, and an "Orders tonight" timeline draws each order as two bars.

![Dashboard with both systems side by side: live numbers, status bars, decisions and two 3D maps](docs/images/dashboard.png)

### And the rest

| | |
|---|---|
| ![Shop in the dark theme](docs/images/shop.png) **Shop:** 48 products; order one basket or simulate 100 orders | ![Stress page showing a burst of orders near one store](docs/images/stress.png) **Stress:** rush, rain, rider shortage and stock-out, explained rule by rule |
| ![Results page with key numbers and charts](docs/images/result.png) **Results:** every metric for a run, with CSV export | ![Integrate page showing where the decision API sits](docs/images/integrate.png) **Integrate:** where the API fits, with a live request to try |
| ![Home page at night](docs/images/home-dark.png) **Dark theme:** click the sun and it sets | ![Home page in the rain](docs/images/home-rain.png) **Rain:** the home page's sky has weather too |

Every page also works on a phone, and you can follow an order there while the big screen shows the city.

<p>
  <img src="docs/images/phone-home.png" width="260" alt="Home page on a phone">
  <img src="docs/images/phone.png" width="260" alt="Following an order on a phone">
</p>

## When things go wrong

You can switch on three disruptions at checkout. Both systems face the same ones.

| Disruption | What SyncDispatch does | Average delivery |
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

**You need** Python 3.12+ and Node.js 22.12+.

**macOS or Linux**, from the repository root:

```bash
python3 -m venv .venv                                                      # first time only
.venv/bin/pip install -r compare/backend/requirements.txt websockets       # first time only
cd compare && ./dev.sh
```

**Windows** (PowerShell), from the repository root:

```powershell
py -m venv .venv                                                           # first time only
.venv\Scripts\pip install -r compare\backend\requirements.txt websockets  # first time only
cd compare\backend
..\..\.venv\Scripts\python -m uvicorn hs.api:app --port 8100
```

Then, in a second window from the repository root:

```powershell
cd compare\frontend
npm install                                                                # first time only
npx vite --port 5180
```

Open **http://localhost:5180**, click **Watch the race**, then **Place order**. Press **→** to move through the 7 stages. `websockets` lets several screens stay in step; everything else works without it.

Single orders vary, and Traditional sometimes wins: over 30 random pins SyncDispatch was faster for 27 and slower for 3, with a median gain of 13.6 min.

### Real road times (optional)

A fresh clone has no road data because the files are too large for GitHub, so the app uses straight-line travel estimates and its numbers will differ from the tables above. To use real roads, start Docker, then run this from the repository root:

```bash
python3 scripts/dev.py setup
python3 scripts/map.py fetch     # downloads about 535 MB
python3 scripts/map.py clip
python3 scripts/map.py build
```

Start the app again. The home page then shows **Live road network**. The pinned routing image is for ARM computers such as Apple Silicon Macs.

### AI assistant (MCP server)

Claude and other AI assistants can read and run dispatch on the full platform through the MCP server in [`mcp_server/`](mcp_server/README.md). They can list orders and riders, recommend and assign riders, optimise routes, and predict ETAs. Assignments always need a human to confirm them. The [quick setup](mcp_server/README.md#quick-setup-new-laptop-macos) covers installing it on a new laptop, connecting Claude Code, and running a demo.

## For companies

SyncDispatch sits beside a company's current system. Their order system sends each order to one API call and gets back the decisions; their own checkout, picker and rider apps carry them out.

A company sets itself up on the **Set up** page (`/setup`) in five steps: stores, catalogue, store layout, connect, go-live plan. Changes save as you go. At the end it has an API key, and the decision API runs on its own stores, products and shelves.

![Setup, step 1: the company's dark stores as pins on a map of Bengaluru, inside the dashed road-data area](docs/images/setup-stores.png)

Stores go on the map by clicking or from a pasted spreadsheet, with pickers and riders for each. For each store format the company enters aisles, bays, spacing and where the packing desk is. Popular items are placed nearest the packing desk automatically, or the company imports its own planogram. A sample basket shows SyncDispatch's walk next to the walk in list order: 52 m against 90 m for the basket below.

![Setup, step 3: a store format with 4 aisles of 10 bays coloured by category, and the SyncDispatch picking walk drawn next to the list-order walk](docs/images/setup-layout.png)

In the **Connect** step the company gets its key, sends a test order on its own stores, and copies the same call in curl, Node or Python. The last step prints a dated plan: a free 30-day pilot on up to 3 stores (one week in shadow mode, one week of suggestions, two weeks on autopilot), then the other stores at about 5 a week.

![Setup, step 5: the readiness checklist, pilot stores, four dated pilot phases and the price after the pilot](docs/images/setup-plan.png)

Live stock, rider GPS and webhooks are planned, not built: stock is still simulated, and riders and pickers are the numbers entered per store. The proposed price after the pilot is one monthly fee per store that falls as a company adds stores: ₹22,000 up to 50 stores, ₹17,500 at 150 and ₹12,000 from 500, before GST. No customer has tested these prices. [Details](compare/README.md#using-it-in-an-existing-business)

## Built with

- **Frontend:** React, TypeScript, Vite, Tailwind CSS, Three.js with React Three Fiber (3D city, Lab and home page), MapLibre GL (3D map; OpenFreeMap tiles, no key), Leaflet (2D map), Recharts
- **Backend:** Python, FastAPI, SQLite
- **Optimisation and ML:** SciPy (Hungarian algorithm), LightGBM
- **Roads and sync:** OSRM with OpenStreetMap data, Redis

## What's in this repository

| Folder | Contents |
|---|---|
| [`compare/`](compare/README.md) | **The demo app described here**, with full results, methods and limits |
| `backend/`, `frontend/`, `sim/` | The original platform: customer, store, rider and operations screens, and a city simulator ([manual](docs/platform-steps-1-6.md)) |
| [`mcp_server/`](mcp_server/README.md) | MCP server: lets AI assistants (Claude, ChatGPT) read and act on the platform in `backend/` |
| `map/`, `scripts/` | Road data build and project commands |
| `docs/` | Architecture, assumptions, pilot plan and licences |

Map data © [OpenStreetMap](https://www.openstreetmap.org/copyright) contributors (ODbL). 3D map tiles from [OpenFreeMap](https://openfreemap.org).
