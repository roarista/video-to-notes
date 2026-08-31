#!/usr/bin/env python3
"""
scripts/upload_ideas.py — replace the content of the 💡 ideas project page in
Notion with the curated markdown files from ~/Downloads/Ideas/.

Layout it produces on the ideas page:
  - intro callout (source of truth = ~/Downloads/Ideas/)
  - Ideas_status.md (tablero de decisiones, incl. "🧪 Sin explorar")
  - child page "📊 Ranking por mérito"  <- Ideas_ranking.md
  - child page "📜 Las 44 ideas — texto completo" <- Ideas_numbered.md

Markdown tables are converted to bullets (Notion table blocks are clunky via
REST and these tables read fine as bullets). Bold markers are stripped since
we don't parse inline rich text.
"""

import json
import re
import sys
import time
import urllib.request
import urllib.error
from pathlib import Path

ROOT = Path(__file__).parent.parent
IDEAS_DIR = Path.home() / "Downloads" / "Ideas"
API = "https://api.notion.com/v1"


def load_env():
    env = {}
    for line in (ROOT / ".env").read_text().splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            env[k.strip()] = v.strip()
    return env


def req(method, path, token, body=None):
    data = json.dumps(body).encode() if body is not None else None
    r = urllib.request.Request(
        API + path, data=data, method=method,
        headers={
            "Authorization": f"Bearer {token}",
            "Notion-Version": "2022-06-28",
            "Content-Type": "application/json",
        },
    )
    for attempt in range(4):
        try:
            with urllib.request.urlopen(r, timeout=60) as resp:
                return json.loads(resp.read().decode())
        except urllib.error.HTTPError as e:
            if e.code == 429:
                time.sleep(int(e.headers.get("Retry-After", "2")) + 1)
                continue
            detail = e.read().decode()[:500]
            raise RuntimeError(f"{method} {path} -> {e.code}: {detail}") from None
    raise RuntimeError(f"{method} {path}: rate-limited after retries")


def rt(text):
    return [{"type": "text", "text": {"content": text[i:i + 2000]}}
            for i in range(0, max(len(text), 1), 2000)] if text else []


def clean(s):
    # strip markdown bold/italic markers and inline backticks
    return re.sub(r"\*\*|`", "", s)


def table_row_cells(line):
    return [c.strip() for c in line.strip().strip("|").split("|")]


def md_to_blocks(md_text):
    blocks = []
    lines = md_text.splitlines()
    i = 0
    while i < len(lines):
        s = lines[i].strip()
        i += 1
        if not s or re.fullmatch(r"-{3,}", s):
            continue
        if s.startswith("|"):
            # markdown table -> header-prefixed bullets
            if re.fullmatch(r"[|\s:\-]+", s):
                continue  # separator row
            cells = table_row_cells(s)
            if cells and cells[0] in ("#", "") and len(blocks) >= 0 and \
               i < len(lines) and re.fullmatch(r"[|\s:\-]+", lines[i].strip()):
                continue  # header row (next line is separator)
            text = " — ".join(clean(c) for c in cells if c)
            blocks.append({"object": "block", "type": "bulleted_list_item",
                           "bulleted_list_item": {"rich_text": rt(text[:1900])}})
        elif s.startswith("> "):
            blocks.append({"object": "block", "type": "quote",
                           "quote": {"rich_text": rt(clean(s[2:]))}})
        elif s.startswith("### "):
            blocks.append({"object": "block", "type": "heading_3",
                           "heading_3": {"rich_text": rt(clean(s[4:]))}})
        elif s.startswith("## "):
            blocks.append({"object": "block", "type": "heading_2",
                           "heading_2": {"rich_text": rt(clean(s[3:]))}})
        elif s.startswith("# "):
            blocks.append({"object": "block", "type": "heading_1",
                           "heading_1": {"rich_text": rt(clean(s[2:]))}})
        elif s.startswith(("- ", "* ")):
            blocks.append({"object": "block", "type": "bulleted_list_item",
                           "bulleted_list_item": {"rich_text": rt(clean(s[2:]))}})
        else:
            blocks.append({"object": "block", "type": "paragraph",
                           "paragraph": {"rich_text": rt(clean(s))}})
    return blocks


def append_children(token, block_id, blocks):
    for i in range(0, len(blocks), 90):
        req("PATCH", f"/blocks/{block_id}/children", token,
            {"children": blocks[i:i + 90]})
        time.sleep(0.4)


def clear_page(token, page_id):
    deleted = 0
    while True:
        res = req("GET", f"/blocks/{page_id}/children?page_size=100", token)
        kids = res.get("results", [])
        if not kids:
            break
        for k in kids:
            req("DELETE", f"/blocks/{k['id']}", token)
            deleted += 1
            time.sleep(0.25)
        if not res.get("has_more") and len(kids) < 100:
            # one more loop to confirm empty
            res2 = req("GET", f"/blocks/{page_id}/children?page_size=10", token)
            if not res2.get("results"):
                break
    return deleted


def create_child_page(token, parent_id, emoji, title, md_text):
    page = req("POST", "/pages", token, {
        "parent": {"page_id": parent_id},
        "icon": {"type": "emoji", "emoji": emoji},
        "properties": {"title": {"title": rt(title)}},
    })
    append_children(token, page["id"], md_to_blocks(md_text))
    return page["id"]


def main():
    env = load_env()
    token = os.environ.get("NOTION_TOKEN") or env.get("NOTION_TOKEN", "")
    page_id = os.environ.get("NOTION_PAGE_IDEAS") or env.get("NOTION_PAGE_ideas", "")
    if not token:
        sys.exit("ERROR: NOTION_TOKEN not set in .env or environment")
    if not page_id:
        sys.exit("ERROR: NOTION_PAGE_IDEAS not set in .env or environment")

    status_md = (IDEAS_DIR / "Ideas_status.md").read_text()
    ranking_md = (IDEAS_DIR / "Ideas_ranking.md").read_text()
    numbered_md = (IDEAS_DIR / "Ideas_numbered.md").read_text()

    n = clear_page(token, page_id)
    print(f"cleared {n} blocks")

    intro = [{
        "object": "block", "type": "callout",
        "callout": {
            "icon": {"type": "emoji", "emoji": "📌"},
            "rich_text": rt(
                "Fuente de verdad: ~/Downloads/Ideas/ (Ideas_status.md, "
                "Ideas_ranking.md, Ideas_numbered.md). Los números de idea "
                "nunca cambian. Esta página es el tablero de decisiones; el "
                "ranking y el texto completo viven en las subpáginas de abajo."
            ),
        },
    }]
    append_children(token, page_id, intro + md_to_blocks(status_md))
    print("status board uploaded")

    create_child_page(token, page_id, "📊", "Ranking por mérito", ranking_md)
    print("ranking subpage created")
    create_child_page(token, page_id, "📜", "Las 44 ideas — texto completo", numbered_md)
    print("numbered subpage created")
    print("DONE")


if __name__ == "__main__":
    main()
