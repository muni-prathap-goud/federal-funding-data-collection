#!/bin/bash
# Copies the latest dashboard_data/ from GitHub's main branch into a folder
# Tableau reads, without touching the branch checked out in this repo.
set -euo pipefail
REPO="$HOME/Projects/federal-funding-data-collection"
DEST="$HOME/fedflow_tableau_data"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

git -C "$REPO" fetch --quiet origin main
git -C "$REPO" archive origin/main dashboard_data | tar -x -C "$TMP"
mkdir -p "$DEST"
cp "$TMP"/dashboard_data/*.csv "$DEST"/
echo "$(date '+%Y-%m-%d %H:%M') synced $(git -C "$REPO" rev-parse --short origin/main)" >> "$DEST/sync.log"
