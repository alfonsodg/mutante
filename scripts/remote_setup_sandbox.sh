#!/usr/bin/env bash
# Run on the deployment host after copying Dockerfile.sandbox to ~/mutante-sandbox.
set -euo pipefail
mkdir -p "$HOME/mutante-sandbox"
docker build -q -f "$HOME/mutante-sandbox/Dockerfile.sandbox" \
  -t mutante-sandbox:0.2.0 "$HOME/mutante-sandbox"
docker image inspect mutante-sandbox:0.2.0 --format "{{.Id}}"
stat -c "%g" /var/run/docker.sock
sudo -n mkdir -p /work
sudo -n chown 10001:10001 /work
ls -ld /work
