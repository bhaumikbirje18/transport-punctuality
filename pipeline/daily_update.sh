#!/usr/bin/env bash
# Rebuilds the dashboard from the latest data and publishes it to GitHub Pages.
# Run by cron once a day (see AUTOMATION_SETUP.md). Stops at the first error,
# so a failed analysis never overwrites the live site with a broken page.
set -euo pipefail
cd "$(dirname "$0")"
mkdir -p output site
git -C site pull --ff-only || echo "pull skipped"
docker compose --profile report run --rm --build --user "$(id -u):$(id -g)" report
cd site
if [ -n "$(git status --porcelain)" ]; then
  git add -A
  git commit -m "Update dashboard $(date -u +%F)"
  git push
  echo "$(date -u +%FT%TZ) published"
else
  echo "$(date -u +%FT%TZ) no changes"
fi
