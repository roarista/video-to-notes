#!/usr/bin/env bash
# run.sh — NotesPipeline orchestrator (no Claude calls)
# Idempotent: skips queue/<page_id>.json that already exist.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
LOG_FILE="$REPO_ROOT/logs/run.log"
QUEUE_DIR="$REPO_ROOT/queue"

# ---------------------------------------------------------------------------
# 1. Source .env (KEY=value lines only)
# ---------------------------------------------------------------------------
ENV_FILE="$REPO_ROOT/.env"
if [[ -f "$ENV_FILE" ]]; then
    while IFS='=' read -r key value; do
        # Skip blanks and comments
        [[ -z "$key" || "$key" == \#* ]] && continue
        # Strip inline comments from value
        value="${value%%\#*}"
        # Strip leading/trailing whitespace
        key="${key#"${key%%[![:space:]]*}"}"
        key="${key%"${key##*[![:space:]]}"}"
        value="${value#"${value%%[![:space:]]*}"}"
        value="${value%"${value##*[![:space:]]}"}"
        export "$key=$value"
    done < "$ENV_FILE"
fi

# ---------------------------------------------------------------------------
# 2. Ensure directories exist
# ---------------------------------------------------------------------------
mkdir -p "$QUEUE_DIR" "$REPO_ROOT/logs"

# ---------------------------------------------------------------------------
# 3. List new rows from Notion
# ---------------------------------------------------------------------------
echo "[run.sh] Fetching new rows from Notion..."
NEW_JSON="$( python3 "$REPO_ROOT/scripts/notion_io.py" list-new 2>&1 )" || {
    echo "[run.sh] ERROR: list-new failed: $NEW_JSON" | tee -a "$LOG_FILE"
    exit 1
}

# Parse page IDs and URLs using python3 (stdlib only, avoids jq dependency)
ROWS="$(python3 - <<'PYEOF'
import json, sys, os

data = os.environ.get("_RUN_SH_NEW_JSON", "")
try:
    rows = json.loads(data)
except Exception as e:
    sys.exit(f"Could not parse list-new output: {e}\nRaw: {data[:500]}")

for row in rows:
    # emit tab-separated page_id<TAB>url
    print(f"{row['page_id']}\t{row.get('url') or row.get('name', '')}")
PYEOF
)" <<< "" 2>/dev/null || true

# Feed the JSON via env var so we don't have shell-quoting problems
export _RUN_SH_NEW_JSON="$NEW_JSON"
ROWS="$(python3 - <<'PYEOF'
import json, sys, os

data = os.environ.get("_RUN_SH_NEW_JSON", "")
try:
    rows = json.loads(data)
except Exception as e:
    print(f"ERROR: Could not parse list-new output: {e}", file=sys.stderr)
    print(f"Raw output: {data[:500]}", file=sys.stderr)
    sys.exit(1)

for row in rows:
    url = row.get("url") or row.get("name", "")
    print(f"{row['page_id']}\t{url}")
PYEOF
)"

if [[ -z "$ROWS" ]]; then
    echo "[run.sh] No new rows found."
    ready_count=$(find "$QUEUE_DIR" -name "*.json" 2>/dev/null | wc -l | tr -d ' ')
    echo "[run.sh] Queue files ready for classification: $ready_count"
    exit 0
fi

# ---------------------------------------------------------------------------
# 4. Process each row in series
# ---------------------------------------------------------------------------
processed=0
skipped=0
failed=0

while IFS=$'\t' read -r page_id url; do
    [[ -z "$page_id" ]] && continue

    out_file="$QUEUE_DIR/${page_id}.json"

    if [[ -f "$out_file" ]]; then
        echo "[run.sh] SKIP  $page_id (queue file already exists)"
        skipped=$((skipped + 1))
        continue
    fi

    echo "[run.sh] INGEST $page_id  url=$url"
    if python3 "$REPO_ROOT/scripts/ingest.py" "$url" --out "$out_file" 2>>"$LOG_FILE"; then
        echo "[run.sh]   → ingest ok, setting status=Transcribed"
        python3 "$REPO_ROOT/scripts/notion_io.py" set-status \
            --page-id "$page_id" --status Transcribed 2>>"$LOG_FILE" || {
            echo "[run.sh] WARNING: set-status failed for $page_id" | tee -a "$LOG_FILE"
        }
        processed=$((processed + 1))
    else
        echo "[run.sh] FAIL  ingest for $page_id (url=$url) — see $LOG_FILE" | tee -a "$LOG_FILE"
        # Remove partial output if it was created
        rm -f "$out_file"
        failed=$((failed + 1))
    fi
done <<< "$ROWS"

# ---------------------------------------------------------------------------
# 5. Summary
# ---------------------------------------------------------------------------
ready_count=$(find "$QUEUE_DIR" -name "*.json" 2>/dev/null | wc -l | tr -d ' ')
echo ""
echo "[run.sh] Done — processed=$processed  skipped=$skipped  failed=$failed"
echo "[run.sh] Queue files ready for classification: $ready_count"
