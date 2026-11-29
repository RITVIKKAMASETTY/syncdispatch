# Assumptions

Everything below is an **assumed project setting**, not measured data, a weather standard, labour law or a proven safe
limit. The settings live in versioned files: `sim/config.json` (city, demand, stock, riders, costs),
`sim/smart-dispatch.json` (Step 4 method), `sim/ml-config*.json` (models), `sim/rules-v2.json` (Step 6 rules).

| Area | Assumption | File |
| --- | --- | --- |
| City | one 10 x 10 km zone in central Bengaluru (OpenStreetMap), 3 stores, 2,000 snapped delivery points | map/zone.json |
| Demand | 2,500 synthetic order attempts per day with an hourly profile; area weights and SKU popularity seeded; dinner surge x1.8 19:00–20:30 | sim/config.json |
| Baskets | 1–6 lines, 1–3 units; missing-item choices 30 % substitute / 35 % send rest / 10 % cancel / 25 % ask me | sim/config.json |
| Stock | initial 43 % of expected daily units + 3; restocks 11:00 and 18:30; phantom stock and last-item SKUs only in S13/S14/D1 | sim/config.json, tape_v2.py |
| Picking | base + per-line + per-extra-unit seconds, log-normal variation; pickers per store by time window | sim/config.json |
| Travel | OSRM two-wheeler profiles (dry cap 30 km/h, rain cap 20 km/h); time-of-day factors 1.3 / 1.4; light x1.2, heavy rain data x1.2 + 1 min handover; hidden log-normal variation | map/profiles, domain/travel.py |
| Rain | readings in mm/h on the tape; levels 0 / 7.5 / 30 mm/h; forecasts mostly right with seeded errors | rules-v2.json, tape_v2.py |
| Riders | roster 300 in four shift templates; staggered planned breaks; 4 h continuous work, 30 min break, 9 h shift; 15 min planning reserve | sim/config.json |
| Rider behaviour | accept every eligible offer; rain pauses and stops come from the tape; standby acceptance 80 % | tape_v2.py, ml-config.json |
| Customers | confirm holds at once (3 % abandon in S13/S14); 15–40 % do not reply to choices; reply delay 15–100 s; later-slot take-up 50 % | tape_v2.py |
| Costs (INR) | rider 110 / h, picker 90 / h, travel 3.5 / km, extra rider 150 / h, reserve call-out 400, rain pay 40 / h, shelter 110 / h, transfer handling 150 + 12 / km | sim/config.json, rules-v2.json |
| Service window | 15 minutes from order attempt to delivery | sim/frozen-baseline.json |

All data are synthetic; no private company data or paid services are used.
