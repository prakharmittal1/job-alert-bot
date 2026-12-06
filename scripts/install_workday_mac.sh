#!/bin/bash
# One-time setup on the owner's Mac: a clone at ~/.job-alert-bot with its own
# venv, and a launchd agent that runs scripts/workday_export.sh at 04:00,
# 10:00, 16:00 and 22:00 local time (before the cloud's 6-hourly runs; a time
# missed while the Mac slept runs once on wake).
# Needs: git, python3 and an authenticated `gh` (gh auth status).
# Undo: launchctl bootout gui/$(id -u)/com.jobalertbot.workday &&
#       rm ~/Library/LaunchAgents/com.jobalertbot.workday.plist && rm -rf ~/.job-alert-bot
set -euo pipefail
export PATH="/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin"
DIR="$HOME/.job-alert-bot"
REPO="$(cd "$(dirname "$0")/.." && git remote get-url origin)"
LABEL="com.jobalertbot.workday"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"

gh auth status >/dev/null
[ -d "$DIR/.git" ] || git clone -q "$REPO" "$DIR"
git -C "$DIR" pull -q --ff-only origin main
[ -x "$DIR/.venv/bin/python" ] || python3 -m venv "$DIR/.venv"
"$DIR/.venv/bin/pip" install -q -r "$DIR/requirements.txt"

mkdir -p "$HOME/Library/LaunchAgents" "$HOME/Library/Logs"
cat > "$PLIST" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>$LABEL</string>
  <key>ProgramArguments</key>
  <array><string>/bin/bash</string><string>$DIR/scripts/workday_export.sh</string></array>
  <key>StartCalendarInterval</key>
  <array>
    <dict><key>Hour</key><integer>4</integer><key>Minute</key><integer>0</integer></dict>
    <dict><key>Hour</key><integer>10</integer><key>Minute</key><integer>0</integer></dict>
    <dict><key>Hour</key><integer>16</integer><key>Minute</key><integer>0</integer></dict>
    <dict><key>Hour</key><integer>22</integer><key>Minute</key><integer>0</integer></dict>
  </array>
  <key>StandardOutPath</key><string>$HOME/Library/Logs/job-alert-workday.log</string>
  <key>StandardErrorPath</key><string>$HOME/Library/Logs/job-alert-workday.log</string>
  <key>ProcessType</key><string>Background</string>
</dict>
</plist>
EOF
launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || true
launchctl bootstrap "gui/$(id -u)" "$PLIST"
echo "Installed $LABEL (clone: $DIR, log: ~/Library/Logs/job-alert-workday.log)."
echo "Run it now with: launchctl kickstart gui/$(id -u)/$LABEL"
