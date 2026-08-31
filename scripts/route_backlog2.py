#!/usr/bin/env python3
"""
scripts/route_backlog2.py — merge routing_batch_*.json + backlog2/*.json and
write the local mirror files ~/Notes/<project>/{new,discarded}/<date>-<slug>.md.

Also writes backlog2/routing.json (merged) for the later Notion upload.
notion_page_id is left empty; upload_backlog2 fills it in after creating rows.
Idempotent: skips items whose target file already exists (matched by source_url).
"""

import glob
import json
import re
import unicodedata
from pathlib import Path

ROOT = Path(__file__).parent.parent
NOTES = Path.home() / "Notes"
DATE = "2026-06-10"


def slugify(text, maxlen=60):
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    text = re.sub(r"[^a-zA-Z0-9]+", "-", text).strip("-").lower()
    return text[:maxlen].rstrip("-") or "video"


def existing_urls():
    urls = set()
    for f in NOTES.glob("*/*/*.md"):
        try:
            head = f.read_text()[:500]
        except Exception:
            continue
        m = re.search(r"^source_url:\s*(\S+)", head, re.M)
        if m:
            u = m.group(1).split("?")[0].rstrip("/")
            urls.add(u)
    return urls


def main():
    routing = {}
    for f in sorted(glob.glob(str(ROOT / "backlog2" / "routing_batch_*.json"))):
        routing.update(json.loads(Path(f).read_text()))
    json.dump(routing, open(ROOT / "backlog2" / "routing.json", "w"),
              ensure_ascii=False, indent=1)

    seen = existing_urls()
    written = skipped = 0
    for qf in sorted(glob.glob(str(ROOT / "backlog2" / "*.json"))):
        stem = Path(qf).stem
        if stem.startswith(("batch_", "routing")):
            continue
        if stem not in routing:
            print(f"WARN: no routing for {stem}")
            continue
        data = json.loads(Path(qf).read_text())
        r = routing[stem]
        url = data.get("url", "")
        if url.split("?")[0].rstrip("/") in seen:
            skipped += 1
            continue
        project = r.get("project", "other")
        discard = bool(r.get("discard"))
        title = r.get("title") or data.get("title") or url
        summary = r.get("summary", "")
        status = "discarded" if discard else "new"
        sub = "discarded" if discard else "new"
        out_dir = NOTES / project / sub
        out_dir.mkdir(parents=True, exist_ok=True)
        path = out_dir / f"{DATE}-{slugify(title)}.md"
        i = 2
        while path.exists():
            path = out_dir / f"{DATE}-{slugify(title)}-{i}.md"
            i += 1

        body = [
            "---",
            "notion_page_id: ",
            f"source_url: {url}",
            f"platform: {data.get('platform','generic')}",
            f"status: {status}",
            f'title: "{title.replace(chr(34), chr(39))}"',
            f"backlog2_id: {stem}",
            f"source_notes: {json.dumps(data.get('source_notes', []), ensure_ascii=False)}",
            "---",
            "",
            f"# {title}",
            "",
            "## Resumen",
            summary,
            "",
        ]
        transcript = data.get("transcript", "")
        if transcript and not discard:
            body += ["## Transcript", transcript, ""]
        elif discard:
            body += ["## Motivo de descarte", summary, ""]
        path.write_text("\n".join(body))
        written += 1

    print(f"routing merged: {len(routing)} | files written: {written} | skipped (already present): {skipped}")


if __name__ == "__main__":
    main()
