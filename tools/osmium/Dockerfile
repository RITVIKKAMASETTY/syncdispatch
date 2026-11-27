# Tool-only image for osmium-tool (OpenStreetMap data utility). Not an app image.
# Base pinned by digest; package pinned by exact Debian version. A changed upstream
# package makes the build fail instead of silently using a different version.
FROM debian:trixie-slim@sha256:8aa5a7bf5a1955bddbe7d74fcdd0b91ab30e74362a8b73af672b0481b35b44a0
RUN apt-get update \
 && apt-get install -y --no-install-recommends osmium-tool=1.18.0-1 \
 && rm -rf /var/lib/apt/lists/*
ENTRYPOINT ["osmium"]
