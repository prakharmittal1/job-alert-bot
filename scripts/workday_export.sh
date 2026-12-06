#!/bin/bash
# Reads the Workday boards from this Mac and uploads the postings for the
# cloud run. Workday's edge refuses GitHub's runners (2026-12: 5-16 of ~60
# boards got through per run) but answers a home connection normally.
#
# Run by launchd (scripts/install_workday_mac.sh) from its own clone at
# ~/.job-alert-bot, never from the working copy on the Desktop: macOS blocks
# background jobs from reading ~/Desktop, and the export must not touch
# files being edited. Log: ~/Library/Logs/job-alert-workday.log
set -euo pipefail
export PATH="/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin"
cd "$(dirname "$0")/.."

echo "=== $(date '+%Y-%m-%d %H:%M:%S') Workday export"
# Which network this runs on: Workday throttles shared exits (VPNs like
# ProtonVPN, GitHub's runners) almost completely, a home line far less.
curl -s -m 10 https://www.cloudflare.com/cdn-cgi/trace | grep -E "^(ip|colo|loc)=" | tr '\n' ' ' || true
echo
# The latest code, CSV and seen_jobs.json (the cloud commits it every run;
# it decides which boards still need their first-check backfill).
git pull -q --ff-only origin main
.venv/bin/pip install -q -r requirements.txt

# Measured 2026-12-06: even a home line gets only ~2-3 Workday requests
# through before a refusal, and requests sent while refused keep it shut. So
# ~1 request a minute, a 90-150 s silence after any 429 (WORKDAY_PENALTY),
# and a bigger description budget than the cloud's 90 (spent only as fast as
# that pace allows). Turn the VPN off for these runs if you can: shared exits
# are throttled hardest.
WORKDAY_GAP_MIN=60 WORKDAY_DETAIL_BUDGET=400 WORKDAY_DETAILS_PER_BOARD=40 \
  .venv/bin/python job_alert_bot.py --workday-export --seen seen_jobs.json --minutes 150

# A release asset, not a commit: replaced in place, so the repo doesn't grow.
gh release view workday-feed >/dev/null 2>&1 || \
  gh release create workday-feed --prerelease --title "Workday feed" \
    --notes "Workday postings read from the owner's Mac (scripts/workday_export.sh). Replaced every run; the cloud job downloads it."
gh release upload workday-feed workday_feed.json.gz --clobber
echo "=== uploaded $(du -h workday_feed.json.gz | cut -f1)"
