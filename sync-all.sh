#!/bin/bash
# contexts全ツール一括同期
# cron: 0 * * * * /Users/watanabe/contexts/1_ports/15_tools/sync-all.sh >> /Users/watanabe/contexts/1_ports/15_tools/sync.log 2>&1

set -e
TOOLS_DIR="$(cd "$(dirname "$0")" && pwd)"
CONTEXTS_DIR="$(dirname "$(dirname "$TOOLS_DIR")")"

log() {
    echo "[$(date '+%Y-%m-%d %H:%M:%S')] $1"
}

log "=== 同期開始 ==="

# Slack
log "Slack: 開始"
cd "$TOOLS_DIR/slack-exporter"
uv run python export.py
uv run python format_logs.py
log "Slack: 完了"

# Gmail
log "Gmail: 開始"
cd "$TOOLS_DIR/gmail-fetcher"
uv run fetch.py
uv run format.py
log "Gmail: 完了"

# GDrive (rclone + convert)
log "GDrive: 開始"
rclone copy gdrive: "$CONTEXTS_DIR/13_gdrive/raw" \
    --max-size 50M \
    --exclude "*.{mp4,mov,avi,mkv,zip,tar.gz,iso,exe,dmg,pkg,mp3,wav}" \
    --quiet
cd "$TOOLS_DIR/gdrive-converter"
uv run convert.py
log "GDrive: 完了"

log "=== 同期完了 ==="
