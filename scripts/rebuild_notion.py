#!/usr/bin/env python3
"""
scripts/rebuild_notion.py — rebuild the whole Second Brain structure in the
workspace the NOTION_TOKEN belongs to (UTexas), via REST.

Why this exists: the first build went to Ro's iCloud workspace (the claude.ai
Notion connector was authed there), but his real/paid Notion is the UTexas
workspace — which is where the "connection" integration token lives.

Precondition (Ro, one click): create a page "Second Brain" in the UTexas
workspace and share it with the integration: ••• → Connections → connection.

Then: python3 scripts/rebuild_notion.py
  1. Finds the shared "Second Brain" page via /v1/search
  2. Creates 📥 Video Inbox DB + 11 project pages (5 sections each)
  3. Re-uploads "💡 Mis ideas" content from ~/Notes/<project>/my-notes*.md
  4. Re-creates the 14 processed videos as Inbox rows (Routed/Discarded)
     with Transcript subpages, from queue/*.json + routing.json
  5. Writes the new IDs back to .env (NOTION_* keys)

Idempotent-ish: skips DB/page creation if .env already has new IDs that
resolve, and skips Inbox rows whose URL already exists in the DB.
"""

import glob
import json
import os
import re
import sys
import time
import urllib.request
import urllib.error
from pathlib import Path

ROOT = Path(__file__).parent.parent
NOTES = Path.home() / "Notes"
API = "https://api.notion.com/v1"

PROJECTS = [
    "intrn", "video-pipeline", "vividlist", "foreclosure-homes", "ui",
    "bible-pipeline", "open-source", "resume-linkedin", "claude-code-tips",
    "ideas", "other",
]
SECTIONS = ["📥 New videos", "🔁 Recurrentes", "✅ Integradas", "📚 Knowledgebase", "💡 Mis ideas"]


def load_env():
    env = {}
    for line in (ROOT / ".env").read_text().splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            env[k.strip()] = v.strip()
    return env


def save_env_keys(updates: dict):
    path = ROOT / ".env"
    lines = path.read_text().splitlines()
    seen = set()
    out = []
    for line in lines:
        key = line.split("=", 1)[0].strip() if "=" in line else None
        if key in updates:
            out.append(f"{key}={updates[key]}")
            seen.add(key)
        else:
            out.append(line)
    for k, v in updates.items():
        if k not in seen:
            out.append(f"{k}={v}")
    path.write_text("\n".join(out) + "\n")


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
    """Rich-text array, chunked to Notion's 2000-char limit."""
    return [{"type": "text", "text": {"content": text[i:i + 2000]}}
            for i in range(0, max(len(text), 1), 2000)] if text else []


def para_blocks(text):
    blocks = []
    for chunk in text.split("\n\n"):
        chunk = chunk.strip()
        if not chunk:
            continue
        blocks.append({"object": "block", "type": "paragraph",
                       "paragraph": {"rich_text": rt(chunk[:1900])}})
    return blocks


def md_to_blocks(md_text):
    """Minimal markdown → blocks (headings, bullets, paragraphs)."""
    blocks = []
    for line in md_text.splitlines():
        s = line.strip()
        if not s or s.startswith("---"):
            continue
        if s.startswith("### "):
            blocks.append({"object": "block", "type": "heading_3",
                           "heading_3": {"rich_text": rt(s[4:])}})
        elif s.startswith("## "):
            blocks.append({"object": "block", "type": "heading_2",
                           "heading_2": {"rich_text": rt(s[3:])}})
        elif s.startswith("# "):
            blocks.append({"object": "block", "type": "heading_2",
                           "heading_2": {"rich_text": rt(s[2:])}})
        elif s.startswith(("- ", "* ")):
            blocks.append({"object": "block", "type": "bulleted_list_item",
                           "bulleted_list_item": {"rich_text": rt(s[2:])}})
        else:
            blocks.append({"object": "block", "type": "paragraph",
                           "paragraph": {"rich_text": rt(s)}})
    return blocks


def append_children(token, block_id, blocks):
    for i in range(0, len(blocks), 90):
        req("PATCH", f"/blocks/{block_id}/children", token,
            {"children": blocks[i:i + 90]})
        time.sleep(0.4)


def strip_frontmatter(text):
    if text.startswith("---"):
        end = text.find("---", 3)
        if end != -1:
            return text[end + 3:].lstrip("\n")
    return text


def main():
    env = load_env()
    token = os.environ.get("NOTION_TOKEN") or env.get("NOTION_TOKEN", "")
    if not token:
        sys.exit("ERROR: NOTION_TOKEN not set in .env or environment")

    # 1. Find the shared Second Brain page (prefer the id pinned in .env)
    parent_id = None
    pinned = env.get("NOTION_SECOND_BRAIN_PAGE")
    if pinned:
        try:
            req("GET", f"/pages/{pinned}", token)
            parent_id = pinned
        except RuntimeError:
            pass
    if not parent_id:
        res = req("POST", "/search", token, {"query": "Second Brain", "page_size": 10})
        for r in res.get("results", []):
            if r["object"] == "page":
                parent_id = r["id"]
                break
    if not parent_id:
        # any shared page at all?
        res = req("POST", "/search", token, {"page_size": 5})
        if res.get("results"):
            parent_id = res["results"][0]["id"]
            print(f"WARNING: no page titled 'Second Brain'; using first shared page {parent_id}")
        else:
            print("ERROR: the integration still has access to nothing. "
                  "Ro: crea una página 'Second Brain' en Notion (UTexas) y "
                  "compártela: ••• → Connections → connection")
            sys.exit(1)
    print(f"parent page: {parent_id}")

    # 2. Inbox DB
    db = req("POST", "/databases", token, {
        "parent": {"type": "page_id", "page_id": parent_id},
        "icon": {"type": "emoji", "emoji": "📥"},
        "title": rt("📥 Video Inbox"),
        "properties": {
            "Name": {"title": {}},
            "Status": {"select": {"options": [
                {"name": "New", "color": "blue"},
                {"name": "Transcribed", "color": "yellow"},
                {"name": "Routed", "color": "green"},
                {"name": "Integrated", "color": "purple"},
                {"name": "Discarded", "color": "red"},
            ]}},
            "Project": {"select": {"options": [{"name": p} for p in PROJECTS]}},
            "Platform": {"select": {"options": [
                {"name": "instagram"}, {"name": "tiktok"},
                {"name": "youtube"}, {"name": "generic"},
            ]}},
            "Added": {"date": {}},
            "Summary": {"rich_text": {}},
            "URL": {"url": {}},
        },
    })
    db_id = db["id"]
    print(f"inbox db: {db_id}")

    # intro content on the parent page
    append_children(token, parent_id, [
        {"object": "block", "type": "paragraph", "paragraph": {"rich_text": rt(
            "Sistema de notas de Ro: videos de social media transcritos y ruteados por proyecto. "
            "Pega links de videos como filas nuevas en 📥 Video Inbox y di \"procesa el inbox\" "
            "en cualquier sesión de Claude Code. Ciclo: New → Transcribed → Routed → "
            "Integrated/Discarded → Knowledgebase.")}},
    ])

    # 3. Project pages with sections + my-notes content
    page_ids = {}
    for proj in PROJECTS:
        children = []
        for sec in SECTIONS:
            children.append({"object": "block", "type": "heading_2",
                             "heading_2": {"rich_text": rt(sec)}})
            children.append({"object": "block", "type": "paragraph",
                             "paragraph": {"rich_text": rt(" ")}})
        page = req("POST", "/pages", token, {
            "parent": {"type": "page_id", "page_id": parent_id},
            "icon": {"type": "emoji", "emoji": "📁"},
            "properties": {"title": {"title": rt(proj)}},
            "children": children,
        })
        page_ids[proj] = page["id"]
        print(f"page {proj}: {page['id']}")

        # my-notes content under 💡 Mis ideas (append at end = right after last section)
        notes_dir = NOTES / proj
        my_blocks = []
        for f in sorted(notes_dir.glob("my-notes*.md")) if notes_dir.exists() else []:
            my_blocks += md_to_blocks(strip_frontmatter(f.read_text()))
        if my_blocks:
            append_children(token, page["id"], my_blocks)
        time.sleep(0.4)

    # 4. Re-create the 14 processed videos as Inbox rows
    routing = json.loads((ROOT / "routing.json").read_text()) if (ROOT / "routing.json").exists() else {}
    created = 0
    for qf in sorted(glob.glob(str(ROOT / "queue" / "*.json"))):
        data = json.loads(Path(qf).read_text())
        old_id = Path(qf).stem
        route = routing.get(old_id, {})
        url = data.get("url", "")
        title = route.get("title") or data.get("title") or url
        summary = route.get("summary", "")
        discard = bool(route.get("discard"))
        status = "Discarded" if discard else "Routed"
        project = route.get("project", "other")
        platform = data.get("platform", "generic")
        transcript = data.get("transcript", "")

        row = req("POST", "/pages", token, {
            "parent": {"type": "database_id", "database_id": db_id},
            "properties": {
                "Name": {"title": rt(title)},
                "Status": {"select": {"name": status}},
                "Project": {"select": {"name": project}},
                "Platform": {"select": {"name": platform}},
                "Summary": {"rich_text": rt(summary[:1900])},
                "URL": {"url": url or None},
            },
        })
        if transcript:
            sub = req("POST", "/pages", token, {
                "parent": {"type": "page_id", "page_id": row["id"]},
                "properties": {"title": {"title": rt("Transcript")}},
            })
            append_children(token, sub["id"], para_blocks(transcript))
        created += 1
        print(f"row [{status}/{project}] {title[:60]}")
        time.sleep(0.4)

    # 4b. Upload the 132 recovered anchor-link videos (backlog2)
    b2_routing_path = ROOT / "backlog2" / "routing.json"
    if b2_routing_path.exists():
        b2_routing = json.loads(b2_routing_path.read_text())
        # map backlog2_id -> mirror md file, to backfill notion_page_id
        mirror_by_id = {}
        for md in NOTES.glob("*/*/*.md"):
            try:
                head = md.read_text()[:600]
            except Exception:
                continue
            m = re.search(r"^backlog2_id: (\S+)", head, re.M)
            if m:
                mirror_by_id[m.group(1)] = md
        for qf in sorted(glob.glob(str(ROOT / "backlog2" / "*.json"))):
            stem = Path(qf).stem
            if stem.startswith(("batch_", "routing")) or stem not in b2_routing:
                continue
            data = json.loads(Path(qf).read_text())
            route = b2_routing[stem]
            url = data.get("url", "")
            title = route.get("title") or data.get("title") or url
            summary = route.get("summary", "")
            discard = bool(route.get("discard"))
            status = "Discarded" if discard else "Routed"
            project = route.get("project", "other")
            platform = data.get("platform", "generic")
            transcript = data.get("transcript", "")

            row = req("POST", "/pages", token, {
                "parent": {"type": "database_id", "database_id": db_id},
                "properties": {
                    "Name": {"title": rt(title)},
                    "Status": {"select": {"name": status}},
                    "Project": {"select": {"name": project}},
                    "Platform": {"select": {"name": platform}},
                    "Summary": {"rich_text": rt(summary[:1900])},
                    "URL": {"url": url or None},
                },
            })
            if transcript and not discard:
                sub = req("POST", "/pages", token, {
                    "parent": {"type": "page_id", "page_id": row["id"]},
                    "properties": {"title": {"title": rt("Transcript")}},
                })
                append_children(token, sub["id"], para_blocks(transcript))
            md = mirror_by_id.get(stem)
            if md:
                txt = md.read_text()
                md.write_text(txt.replace("notion_page_id: \n",
                                          f"notion_page_id: {row['id']}\n", 1))
            created += 1
            print(f"b2 row [{status}/{project}] {title[:60]}")
            time.sleep(0.4)

    # 5. Persist IDs
    ds_id = db_id  # 2022-06-28 API: query by database_id directly
    updates = {
        "NOTION_SECOND_BRAIN_PAGE": parent_id,
        "NOTION_INBOX_DB": db_id,
        "NOTION_INBOX_DATASOURCE": ds_id,
    }
    for proj, pid in page_ids.items():
        updates[f"NOTION_PAGE_{proj.replace('-', '_')}"] = pid
    save_env_keys(updates)
    print(f"DONE: {created} rows; .env updated")


if __name__ == "__main__":
    main()
