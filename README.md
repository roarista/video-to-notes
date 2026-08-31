# Notes Pipeline

Automatically transcribe video links from a Notion inbox, classify them by project, and sync results back to both Notion and a local Markdown mirror.

## Problem

Video links pile up unwatched in your Notion "📥 Video Inbox" database. Transcription, classification, and filing happen manually.

## Solution

This pipeline automates the flow:

1. **Fetch new rows** from your Notion Inbox database
2. **Transcribe** video audio (YouTube uses free captions if available; Instagram/TikTok use ElevenLabs Scribe)
3. **Queue** transcripts for classification (by your choice of LLM/agent; this pipeline itself uses no LLM credits)
4. **Classify** by project category
5. **Dual write**: update Notion Inbox rows + create Markdown files in local `~/Notes/<project>/new/` or `~/Notes/<project>/discarded/`
6. **Status sync**: mark rows as Integrated or Discarded in Notion

## Architecture

- **scripts/ingest.py** — Download video audio and transcribe (yt-dlp + ElevenLabs)
- **scripts/notion_io.py** — Notion REST API (read inbox, write results, update status)
- **scripts/sync_status.py** — Move local files (integrated/discarded) and reflect status in Notion
- **scripts/rebuild_notion.py** — Bootstrap a new Notion workspace structure
- **scripts/upload_ideas.py** — Sync "💡 Ideas" from local Markdown to a Notion page
- **scripts/route_backlog2.py** — Merge routing batches and write Markdown files
- **run.sh** — Main orchestrator (list-new → ingest → queue → mark Transcribed)
- **backlog_run.sh**, **backlog2_run.sh** — Alternative workflows for backlog processing

## Idempotency

- Queue files (`queue/<page_id>.json`) prevent re-ingesting the same video
- `.routed` marker files track classification state
- Local file presence (matched by source URL) prevents duplicate writes

## Setup

1. **Create a Notion integration** at https://www.notion.so/my-integrations
   - Copy its Bearer token

2. **Share your Notion workspace** with the integration
   - In any database or page: ••• → Connections → Add connection → select your integration

3. **Copy and configure .env**
   ```bash
   cp .env.example .env
   # Edit .env with:
   # - NOTION_TOKEN (from step 1)
   # - NOTION_INBOX_DB (database ID from your Inbox URL)
   # - ELEVENLABS_API_KEY (optional, from https://elevenlabs.io)
   # - NOTION_PAGE_<project> IDs (one per category you use)
   ```

4. **Ensure directory structure**
   ```bash
   mkdir -p ~/Notes/{intrn,video-pipeline,vividlist,foreclosure-homes,ui,bible-pipeline,open-source,resume-linkedin,claude-code-tips,ideas,other}/{new,discarded}
   ```

## Usage

### Main flow (transcribe new videos)
```bash
./run.sh
```
Fetches new rows from Notion Inbox, transcribes them, queues transcripts, and marks Notion rows as "Transcribed". Transcripts wait in `queue/` for you to classify them.

### Classification
Edit transcripts in `queue/<page_id>.json` or use your own LLM/agent to assign:
- `project` — category (intrn, ideas, etc.)
- `title` — video title
- `summary` — 2-3 sentence summary
- `discard` — boolean (true if not worth integrating)

### Route backlog
```bash
python3 scripts/route_backlog2.py
```
Merges routing metadata and writes final Markdown files to `~/Notes/<project>/{new,discarded}/`.

### Sync status
```bash
python3 scripts/sync_status.py
```
Moves local files and updates Notion row statuses.

### Rebuild workspace (one-time setup)
```bash
python3 scripts/rebuild_notion.py
```
Creates the full Notion structure (Video Inbox DB + 11 project pages) from scratch. Idempotent if .env already has the new IDs.

## Project Categories

- **intrn** — Internship notes
- **video-pipeline** — Video production and automation
- **vividlist** — List/comparison tool
- **foreclosure-homes** — Real estate
- **ui** — UI/UX design
- **bible-pipeline** — Biblical studies
- **open-source** — Open-source projects
- **resume-linkedin** — Career and networking
- **claude-code-tips** — Claude AI and coding
- **ideas** — Miscellaneous ideas
- **other** — Uncategorized

## Cost & Credits

- **Transcription**: YouTube captions are free; Instagram/TikTok use ElevenLabs Scribe (pay-per-minute, ~$0.01/min)
- **Classification**: Operator's choice (Claude, GPT, Gemini, etc.). The pipeline itself does not call any LLM API — classification is a separate, optional step you integrate yourself.
- **Notion**: Uses official Integration/REST API (read/write database rows)

## License

MIT. See LICENSE file.
