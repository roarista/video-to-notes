#!/bin/bash
# Serial transcription of recovered anchor-link videos (export/new_videos.json).
# Idempotent: skips URLs whose output file already exists.
cd "$(dirname "$0")/.."
python3 - <<'PY'
import json, hashlib, os, subprocess, sys, time

items = json.load(open('export/new_videos.json'))
total = len(items)
for i, it in enumerate(items, 1):
    url = it['url']
    h = hashlib.sha1(url.encode()).hexdigest()[:12]
    out = f'backlog2/{h}.json'
    if os.path.exists(out):
        print(f'[{i}/{total}] skip (done) {url}', flush=True)
        continue
    print(f'[{i}/{total}] {url}', flush=True)
    r = subprocess.run(['python3','scripts/ingest.py',url,'--out',out], capture_output=True, text=True)
    if r.returncode != 0:
        # keep error JSON ingest wrote (if any) and annotate source notes anyway
        print(f'    FAILED rc={r.returncode}', flush=True)
    try:
        data = json.load(open(out))
    except Exception:
        data = {'url': url, 'error': 'no output produced'}
    data['source_notes'] = it['notes']
    json.dump(data, open(out,'w'), ensure_ascii=False, indent=2)
    time.sleep(2)
print('BACKLOG2 DONE', flush=True)
PY
