#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
npm run build
exec python3 -m http.server 8000 --directory dist --bind 0.0.0.0
