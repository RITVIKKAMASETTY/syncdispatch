"""Seven simulated weeks of real deliveries for the ETA learning page (writes backend/models/eta_learning.json).

Week 0 is normal. From day 8 the real world changes in a way the map and the ETA formula don't
know (hs.eta_learning.CHANGE). The shipped model stays frozen in one arm; in the other it is
retrained weekly from delivered orders and promoted only when it beats the live model on 2
held-back days. One simulated evening hour per day (normal or peak, rain on some days), OSRM roads.

    python scripts/eta_learning.py          # about 2 minutes with OSRM
"""
import json

import numpy as np

import _path  # noqa: F401
from hs import eta_learning as L, eta_model
from hs.routing import RAIN_OSRM_URL, osrm_available
from hs.train_eta import run_rows

if not (osrm_available() and osrm_available(RAIN_OSRM_URL)):
    raise SystemExit("Needs both OSRM servers (dry :5121, rain :5122): start Docker and `docker compose up -d osrm osrm-rain`.")

eta_model.ENABLED = False          # features don't depend on the model; skip predicting during the runs
n_before = L.WEEKS_BEFORE * L.DAYS_PER_WEEK
days = []
for d in range(n_before + L.WEEKS_AFTER * L.DAYS_PER_WEEK):
    changed = d >= n_before
    X, y, zones, _ = run_rows(L.SEED0 + d, L.CHANGE if changed else None, L.day_config(L.SEED0 + d))
    days.append({"X": np.array(X), "y": np.array(y), "zones": zones, "changed": changed})
    print(f"day {d + 1}: {len(y)} orders", flush=True)

report = L.replay(days)
out = eta_model.MODEL_PATH.parent / "eta_learning.json"
out.write_text(json.dumps(report, indent=1))
print(json.dumps({k: report[k] for k in ("summary", "versions", "byZoneLast2Weeks", "alarmDay")}, indent=1))
