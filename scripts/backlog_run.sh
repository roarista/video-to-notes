#!/bin/bash
cd ~/NotesPipeline
while IFS=$'\t' read -r pid url; do
  [ -s "queue/$pid.json" ] && { echo "skip $pid"; continue; }
  echo "[$(date +%H:%M:%S)] ingesting $url"
  python3 scripts/ingest.py "$url" --out "queue/$pid.json" || echo "FAIL $pid $url" >> logs/backlog_fails.log
  sleep 2
done < queue_map.tsv
echo "DONE: $(ls queue/*.json | wc -l) queue files"
