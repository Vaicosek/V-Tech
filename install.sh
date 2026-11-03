#!/usr/bin/env bash
# Optional check inside the uploaded checkout; setup is managed by the panel.
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")"
for file in requirements.txt Restocker_main.py .env.example; do
  [[ -f "$file" ]] || { echo "Missing upload: $file" >&2; exit 1; }
done
cat <<'PANEL'
Configure the Python panel to install requirements.txt.
In Files, create .env from .env.example only if .env is missing; fill it privately.
Set the panel environment variable WEB_PORT=9401.
Startup command (repository working directory): python Restocker_main.py
Use Console for logs; see README.md for HTTPS, updates and persistent files.
PANEL
if [[ ! -f .env ]]; then
  echo 'Setup pending: create .env in the Files tab before starting.' >&2
  exit 1
fi
