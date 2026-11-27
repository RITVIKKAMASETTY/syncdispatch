# Upstream OSRM profile files

`car.lua` and `lib/*.lua` in this folder are copied unchanged from the pinned OSRM image
`ghcr.io/project-osrm/osrm-backend:v26.11.0-arm64-debian`
(digest `sha256:d0aca1e4183ddb2ec4af56a6b5bfc9a2c47acac2baf30b8a907e4a2e937160ce`, files under `/opt`).

They are part of the Open Source Routing Machine (https://github.com/Project-OSRM/osrm-backend),
© Project OSRM contributors, distributed under the BSD 2-Clause licence. HyperSpeed's two-wheeler profile
(`../hyperspeed/two_wheeler_base.lua`) is generated from `car.lua` by `../make_base.py`.
