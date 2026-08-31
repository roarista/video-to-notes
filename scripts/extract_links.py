#!/usr/bin/env python3
"""
scripts/extract_links.py — extract ALL URLs (raw text AND anchor-text/"orange word"
hyperlinks) from every Apple Note, reading the NoteStore SQLite directly.

AppleScript's `body` property strips <a> tags, so linked words lose their URLs.
The real note bodies live as gzipped protobufs in ZICNOTEDATA.ZDATA; link URLs
appear as plain UTF-8 strings inside the decompressed blob, so we regex them out.

Usage: python3 scripts/extract_links.py <path-to-NoteStore.sqlite> [--json OUT]
Output: JSON list of {note_title, folder, urls: [...]}
"""

import json
import re
import sqlite3
import sys
import zlib

URL_RE = re.compile(rb'https?://[^\s\x00-\x1f"\'<>\\]+')

# Junk domains that aren't learning videos (app-internal, share-sheet noise, etc.)
SKIP_SUBSTR = (
    "apple.com", "icloud.com", "schema.org", "w3.org",
)


def main():
    db_path = sys.argv[1]
    out_path = None
    if "--json" in sys.argv:
        out_path = sys.argv[sys.argv.index("--json") + 1]

    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    cur = con.cursor()

    # Note title + folder title + body blob. Z_ENT varies by macOS version, so
    # join on the note-data relationship instead of hardcoding entity ids.
    rows = cur.execute(
        """
        SELECT n.ZTITLE1, f.ZTITLE2, d.ZDATA
        FROM ZICNOTEDATA d
        JOIN ZICCLOUDSYNCINGOBJECT n ON n.ZNOTEDATA = d.Z_PK
        LEFT JOIN ZICCLOUDSYNCINGOBJECT f ON n.ZFOLDER = f.Z_PK
        WHERE d.ZDATA IS NOT NULL
          AND (n.ZMARKEDFORDELETION IS NULL OR n.ZMARKEDFORDELETION = 0)
        """
    ).fetchall()

    results = []
    for title, folder, blob in rows:
        try:
            raw = zlib.decompress(blob, 47)  # gzip wrapper
        except Exception:
            continue
        urls = []
        seen = set()
        for m in URL_RE.finditer(raw):
            try:
                u = m.group(0).decode("utf-8", "ignore").rstrip(").,;]")
            except Exception:
                continue
            if any(s in u for s in SKIP_SUBSTR):
                continue
            if u not in seen:
                seen.add(u)
                urls.append(u)
        if urls:
            results.append({
                "note_title": title or "(untitled)",
                "folder": folder or "(no folder)",
                "urls": urls,
            })

    text = json.dumps(results, ensure_ascii=False, indent=2)
    if out_path:
        with open(out_path, "w") as fh:
            fh.write(text)
        print(f"{sum(len(r['urls']) for r in results)} urls in {len(results)} notes -> {out_path}")
    else:
        print(text)


if __name__ == "__main__":
    main()
