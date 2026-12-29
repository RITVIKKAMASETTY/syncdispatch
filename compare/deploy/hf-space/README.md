---
title: HyperSpeed API
emoji: 🛵
colorFrom: blue
colorTo: gray
sdk: gradio
sdk_version: 6.34.0
python_version: "3.12"
app_file: app.py
pinned: false
---

Backend for the HyperSpeed demo: FastAPI, the dispatch simulation, the LightGBM ETA model and
OSRM road routing (dry and rain profiles) for a zone of central Bengaluru.

The Space uses the Gradio SDK only to run `app.py`: it serves the FastAPI app on port 7860.
OSRM is unpacked at startup from the official `ghcr.io/project-osrm/osrm-backend` image; if it
cannot start, the API falls back to straight-line travel times and `/api/health` reports it.

API docs: `/api/docs`.
