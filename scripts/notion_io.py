#!/usr/bin/env python3
"""
notion_io.py — Notion REST API I/O for NotesPipeline.
Uses stdlib only (urllib). Reads NOTION_TOKEN and NOTION_INBOX_DB from .env.

Subcommands:
  list-new
  write-result --page-id ID --json FILE
  set-status   --page-id ID --status X
  check
"""

import argparse
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Dict, List, Optional, Tuple

# ---------------------------------------------------------------------------
# Config / env loading
# ---------------------------------------------------------------------------

REPO_ROOT = Path(__file__).resolve().parent.parent
ENV_FILE  = REPO_ROOT / ".env"
NOTION_API = "https://api.notion.com/v1"
NOTION_VERSION = "2022-06-28"


def _load_env(path: Path) -> dict:
    env: dict = {}
    if not path.exists():
        return env
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, _, v = line.partition("=")
        env[k.strip()] = v.strip()
    return env


def _get_config() -> Tuple[str, Optional[str]]:
    """Return (token, db_id_or_None).  Exits with error if token missing."""
    env = _load_env(ENV_FILE)
    # Prefer process env over .env file (allows override)
    token  = os.environ.get("NOTION_TOKEN")  or env.get("NOTION_TOKEN")
    db_id  = os.environ.get("NOTION_INBOX_DB") or env.get("NOTION_INBOX_DB")
    if not token:
        print("ERROR: NOTION_TOKEN not set in .env or environment", file=sys.stderr)
        sys.exit(1)
    return token, db_id or None


# ---------------------------------------------------------------------------
# HTTP helpers
# ---------------------------------------------------------------------------

def _request(method: str, path: str, token: str, body: Optional[Dict] = None) -> Dict:
    url = f"{NOTION_API}{path}"
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Authorization", f"Bearer {token}")
    req.add_header("Notion-Version", NOTION_VERSION)
    req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req) as resp:
            return json.loads(resp.read())
    except urllib.error.HTTPError as exc:
        body_bytes = exc.read()
        try:
            err = json.loads(body_bytes)
        except Exception:
            err = {"raw": body_bytes.decode(errors="replace")}
        raise RuntimeError(f"HTTP {exc.code} {exc.reason}: {json.dumps(err)}") from exc


def _get(path: str, token: str) -> Dict:
    return _request("GET", path, token)


def _post(path: str, token: str, body: Dict) -> Dict:
    return _request("POST", path, token, body)


def _patch(path: str, token: str, body: Dict) -> Dict:
    return _request("PATCH", path, token, body)


# ---------------------------------------------------------------------------
# Notion helpers
# ---------------------------------------------------------------------------

def _query_db(db_id: str, token: str, filter_body: Optional[Dict] = None) -> List[Dict]:
    """Paginate through all results from a database query."""
    pages: List[Dict] = []
    body: Dict = {}
    if filter_body:
        body["filter"] = filter_body
    cursor = None
    while True:
        if cursor:
            body["start_cursor"] = cursor
        result = _post(f"/databases/{db_id}/query", token, body)
        pages.extend(result.get("results", []))
        if not result.get("has_more"):
            break
        cursor = result.get("next_cursor")
    return pages


def _extract_url_from_page(page: dict) -> str:
    props = page.get("properties", {})
    # Try URL property first (url type)
    url_prop = props.get("URL", {})
    if url_prop.get("type") == "url" and url_prop.get("url"):
        return url_prop["url"]
    # Fall back to Name (title)
    name_prop = props.get("Name", {})
    if name_prop.get("type") == "title":
        texts = name_prop.get("title", [])
        if texts:
            return texts[0].get("plain_text", "")
    return ""


def _extract_name_from_page(page: dict) -> str:
    props = page.get("properties", {})
    name_prop = props.get("Name", {})
    if name_prop.get("type") == "title":
        texts = name_prop.get("title", [])
        if texts:
            return texts[0].get("plain_text", "")
    return ""


def _looks_like_url(s: str) -> bool:
    return s.startswith("http://") or s.startswith("https://")


# ---------------------------------------------------------------------------
# Subcommand: list-new
# ---------------------------------------------------------------------------

def cmd_list_new(token: str, db_id: str) -> None:  # noqa: E302
    filter_body = {
        "or": [
            {
                "property": "Status",
                "select": {"equals": "New"},
            },
            {
                "property": "Status",
                "select": {"is_empty": True},
            },
        ]
    }
    pages = _query_db(db_id, token, filter_body)

    results = []
    for page in pages:
        page_id = page["id"]
        url     = _extract_url_from_page(page)
        name    = _extract_name_from_page(page)

        # If status is empty, only include rows where Name/URL looks like a link
        props = page.get("properties", {})
        status_prop = props.get("Status", {})
        status_val  = status_prop.get("select") or {}
        status_name = status_val.get("name", "")

        if not status_name:  # empty status — only if name/url looks like link
            if not _looks_like_url(url) and not _looks_like_url(name):
                continue

        results.append({"page_id": page_id, "url": url, "name": name})

    print(json.dumps(results, indent=2))


# ---------------------------------------------------------------------------
# Subcommand: write-result
# ---------------------------------------------------------------------------

def _chunk_text(text: str, max_len: int = 1900) -> List[str]:
    chunks = []
    while text:
        chunks.append(text[:max_len])
        text = text[max_len:]
    return chunks


def _make_paragraph_block(text: str) -> dict:
    return {
        "object": "block",
        "type": "paragraph",
        "paragraph": {
            "rich_text": [{"type": "text", "text": {"content": text}}]
        },
    }


def cmd_write_result(token: str, db_id: str, page_id: str, json_file: str) -> None:
    data = json.loads(Path(json_file).read_text())

    title       = data.get("title", "")
    project     = data.get("project", "")
    summary     = data.get("summary", "")
    transcript  = data.get("transcript", "")
    platform    = data.get("platform", "")
    source_url  = data.get("source_url", "")

    # Build properties update
    props: Dict = {
        "Status": {"select": {"name": "Routed"}},
    }
    if title:
        props["Name"] = {"title": [{"type": "text", "text": {"content": title}}]}
    if project:
        props["Project"] = {"select": {"name": project}}
    if platform:
        props["Platform"] = {"select": {"name": platform}}
    if summary:
        props["Summary"] = {
            "rich_text": [{"type": "text", "text": {"content": summary[:2000]}}]
        }
    if source_url:
        props["URL"] = {"url": source_url}

    _patch(f"/pages/{page_id}", token, {"properties": props})
    print(f"Updated page {page_id}")

    if not transcript:
        print("No transcript; skipping child page creation.")
        return

    # Create child page titled "Transcript"
    child_page = _post("/pages", token, {
        "parent": {"type": "page_id", "page_id": page_id},
        "properties": {
            "title": [{"type": "text", "text": {"content": "Transcript"}}]
        },
        "children": [],
    })
    child_id = child_page["id"]
    print(f"Created child page {child_id}")

    # Chunk transcript and append in batches of ≤90 blocks
    chunks = _chunk_text(transcript, 1900)
    blocks = [_make_paragraph_block(c) for c in chunks]

    BATCH = 90
    batch_num = 0
    for i in range(0, len(blocks), BATCH):
        batch = blocks[i: i + BATCH]
        _patch(f"/blocks/{child_id}/children", token, {"children": batch})
        batch_num += 1
        print(f"  Appended batch {batch_num} ({len(batch)} blocks)")

    print(f"Transcript written: {len(chunks)} chunks across {batch_num} batch(es)")


# ---------------------------------------------------------------------------
# Subcommand: set-status
# ---------------------------------------------------------------------------

def cmd_set_status(token: str, page_id: str, status: str) -> None:
    _patch(f"/pages/{page_id}", token, {
        "properties": {"Status": {"select": {"name": status}}}
    })
    print(f"Set Status={status!r} on page {page_id}")


# ---------------------------------------------------------------------------
# Subcommand: check
# ---------------------------------------------------------------------------

def cmd_check(token: str, db_id: Optional[str]) -> None:
    ok = True

    # 1. Auth check
    try:
        me = _get("/users/me", token)
        print(f"[ok]  Auth — bot name: {me.get('name', '(unnamed)')}")
    except RuntimeError as exc:
        print(f"[FAIL] Auth — {exc}")
        ok = False

    # 2. DB check
    if not db_id:
        print("[FAIL] NOTION_INBOX_DB not set in .env or environment")
        ok = False
    else:
        try:
            db = _get(f"/databases/{db_id}", token)
            title_parts = db.get("title", [])
            title = "".join(p.get("plain_text", "") for p in title_parts)
            print(f"[ok]  Database accessible — title: {title!r}")
        except RuntimeError as exc:
            print(f"[FAIL] Database {db_id} — {exc}")
            ok = False

    sys.exit(0 if ok else 1)


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def main() -> None:
    parser = argparse.ArgumentParser(
        description="Notion I/O helpers for NotesPipeline"
    )
    sub = parser.add_subparsers(dest="cmd", required=True)

    sub.add_parser("list-new", help="List rows with Status=New")

    wr = sub.add_parser("write-result", help="Write ingest result to a Notion page")
    wr.add_argument("--page-id", required=True)
    wr.add_argument("--json", required=True, dest="json_file")

    ss = sub.add_parser("set-status", help="Update Status select on a page")
    ss.add_argument("--page-id", required=True)
    ss.add_argument("--status", required=True)

    sub.add_parser("check", help="Verify token and DB connectivity")

    args = parser.parse_args()
    token, db_id = _get_config()

    if args.cmd == "list-new":
        if not db_id:
            print("ERROR: NOTION_INBOX_DB not set in .env or environment", file=sys.stderr)
            sys.exit(1)
        cmd_list_new(token, db_id)

    elif args.cmd == "write-result":
        if not db_id:
            print("ERROR: NOTION_INBOX_DB not set in .env or environment", file=sys.stderr)
            sys.exit(1)
        cmd_write_result(token, db_id, args.page_id, args.json_file)

    elif args.cmd == "set-status":
        cmd_set_status(token, args.page_id, args.status)

    elif args.cmd == "check":
        cmd_check(token, db_id)


if __name__ == "__main__":
    main()
