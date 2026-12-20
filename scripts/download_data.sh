#!/usr/bin/env bash
# Скачивает карту Польши (OpenStreetMap) с Geofabrik.
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p valhalla_data
wget -c -O valhalla_data/poland-latest.osm.pbf \
  https://download.geofabrik.de/europe/poland-latest.osm.pbf
echo "Готово: valhalla_data/poland-latest.osm.pbf"
