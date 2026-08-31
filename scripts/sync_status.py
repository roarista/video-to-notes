#!/usr/bin/env python3
"""
sync_status.py — Scan ~/Notes for integrated/discarded markdown files and
sync their Status back to Notion using YAML frontmatter notion_page_id.

State is tracked in ~/NotesPipeline/.sync_state.json to avoid redundant API calls.
"""

import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------

REPO_ROOT   = Path(__file__).resolve().parent.parent
ENV_FILE    = REPO_ROOT / ".env"
STATE_FILE  = REPO_ROOT / ".sync_state.json"
NOTES_ROOT  = Path.home() / "Notes"

NOTION_API     = "https://api.notion.com/v1"
NOTION_VERSION = "2022-06-28"

# Maps directory name → Notion Status value
DIR_TO_STATUS = {
    "integrated": "Integrated",
    "discarded":  "Discarded",
}


# ---------------------------------------------------------------------------
# Env loading
# ---------------------------------------------------------------------------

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


def _get_token() -> str:
    env = _load_env(ENV_FILE)
    token = os.environ.get("NOTION_TOKEN") or env.get("NOTION_TOKEN")
    if not token:
        print("ERROR: NOTION_TOKEN not set in .env or environment", file=sys.stderr)
        sys.exit(1)
    return token


# ---------------------------------------------------------------------------
# HTTP helper
# ---------------------------------------------------------------------------

def _patch(path: str, token: str, body: dict) -> dict:
    url  = f"{NOTION_API}{path}"
    data = json.dumps(body).encode()
    req  = urllib.request.Request(url, data=data, method="PATCH")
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


# ---------------------------------------------------------------------------
# YAML frontmatter parser (stdlib only, no pyyaml)
# ---------------------------------------------------------------------------

def _parse_frontmatter(text: str) -> dict:
    """
    Extract simple KEY: value pairs from YAML frontmatter (--- delimiters).
    Handles string and quoted-string values only; no lists/dicts.
    Returns empty dict if no frontmatter.
    """
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}
    fm: dict = {}
    for line in lines[1:]:
        if line.strip() == "---":
            break
        if ":" in line:
            k, _, v = line.partition(":")
            k = k.strip()
            v = v.strip().strip('"').strip("'")
            fm[k] = v
    return fm


# ---------------------------------------------------------------------------
# State helpers
# ---------------------------------------------------------------------------

def _load_state() -> dict:
    if STATE_FILE.exists():
        try:
            return json.loads(STATE_FILE.read_text())
        except Exception:
            pass
    return {}


def _save_state(state: dict) -> None:
    STATE_FILE.write_text(json.dumps(state, indent=2))


# ---------------------------------------------------------------------------
# Main scan
# ---------------------------------------------------------------------------

def main() -> None:
    token = _get_token()
    state = _load_state()

    synced   = 0
    skipped  = 0
    errors   = 0

    if not NOTES_ROOT.exists():
        print(f"[sync_status] Notes root not found: {NOTES_ROOT} — nothing to sync")
        return

    for dir_name, notion_status in DIR_TO_STATUS.items():
        # Glob: ~/Notes/*/integrated/**/*.md  and  ~/Notes/*/discarded/**/*.md
        for md_file in NOTES_ROOT.glob(f"*/{dir_name}/**/*.md"):
            try:
                text = md_file.read_text(encoding="utf-8", errors="replace")
            except OSError as exc:
                print(f"[sync_status] Cannot read {md_file}: {exc}", file=sys.stderr)
                errors += 1
                continue

            fm = _parse_frontmatter(text)
            page_id = fm.get("notion_page_id", "").strip()
            if not page_id:
                continue  # no notion_page_id — skip silently

            # Check if already synced to this status
            if state.get(page_id) == notion_status:
                skipped += 1
                continue

            print(f"[sync_status] {notion_status}  page={page_id}  file={md_file.name}")
            try:
                _patch(f"/pages/{page_id}", token, {
                    "properties": {"Status": {"select": {"name": notion_status}}}
                })
                state[page_id] = notion_status
                _save_state(state)
                synced += 1
            except RuntimeError as exc:
                print(f"[sync_status] ERROR setting {notion_status} on {page_id}: {exc}",
                      file=sys.stderr)
                errors += 1

    print(f"[sync_status] Done — synced={synced}  skipped(already done)={skipped}  errors={errors}")


if __name__ == "__main__":
    main()
