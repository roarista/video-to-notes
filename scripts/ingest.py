#!/usr/bin/env python3
"""
scripts/ingest.py — turn a social-media video URL into a transcript.

CLI: python3 scripts/ingest.py <url> [--out FILE] [--force-scribe]
"""

import argparse
import glob
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Optional

# ─── .env loader ─────────────────────────────────────────────────────────────

def load_env(env_path: str) -> dict:
    env = {}
    try:
        with open(env_path) as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                if "=" in line:
                    k, v = line.split("=", 1)
                    env[k.strip()] = v.strip()
    except FileNotFoundError:
        pass
    return env


# ─── platform detection ───────────────────────────────────────────────────────

def detect_platform(url: str) -> str:
    u = url.lower()
    if "youtube.com" in u or "youtu.be" in u:
        return "youtube"
    if "instagram.com" in u:
        return "instagram"
    if "tiktok.com" in u:
        return "tiktok"
    return "generic"


# ─── VTT parser ──────────────────────────────────────────────────────────────

def parse_vtt(vtt_text: str) -> str:
    """Strip VTT timestamps and dedupe consecutive repeated lines (auto-sub artifact)."""
    lines = vtt_text.splitlines()
    text_lines = []
    timestamp_re = re.compile(r"^\d{2}:\d{2}:\d{2}\.\d+ --> ")
    for line in lines:
        # Skip header, blank lines, timestamp lines, NOTE/STYLE/REGION blocks
        if not line.strip():
            continue
        if line.strip() in ("WEBVTT", ""):
            continue
        if timestamp_re.match(line):
            continue
        if line.startswith("NOTE") or line.startswith("STYLE") or line.startswith("REGION"):
            continue
        # Strip inline VTT tags like <00:00:01.000><c>word</c>
        cleaned = re.sub(r"<[^>]+>", "", line).strip()
        if not cleaned:
            continue
        text_lines.append(cleaned)

    # Dedupe consecutive identical lines (auto-sub stutter)
    deduped = []
    prev = None
    for ln in text_lines:
        if ln != prev:
            deduped.append(ln)
        prev = ln

    return " ".join(deduped)


# ─── metadata fetch ───────────────────────────────────────────────────────────

def fetch_metadata(url: str) -> dict:
    try:
        result = subprocess.run(
            ["/opt/homebrew/bin/yt-dlp", "--dump-json", "--skip-download", url],
            capture_output=True, text=True, timeout=30
        )
        if result.returncode == 0 and result.stdout.strip():
            data = json.loads(result.stdout.strip().splitlines()[0])
            return {
                "title": data.get("title", ""),
                "uploader": data.get("uploader", data.get("channel", "")),
                "duration": data.get("duration"),
                "webpage_url": data.get("webpage_url", url),
            }
    except Exception:
        pass
    return {"title": "", "uploader": "", "duration": None, "webpage_url": url}


# ─── subtitle path ────────────────────────────────────────────────────────────

def try_subs(url: str, tmpdir: str) -> Optional[str]:
    """Attempt to download auto/manual subs. Returns transcript text or None."""
    cmd = [
        "/opt/homebrew/bin/yt-dlp",
        "--skip-download",
        "--write-auto-subs",
        "--write-subs",
        "--sub-langs", "en.*,es.*",
        "--sub-format", "vtt",
        "-o", os.path.join(tmpdir, "sub"),
        url,
    ]
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=60)

    # Find any .vtt file produced
    vtt_files = glob.glob(os.path.join(tmpdir, "sub*.vtt"))
    if not vtt_files:
        return None

    # Prefer English subs
    en_files = [f for f in vtt_files if ".en" in os.path.basename(f)]
    chosen = en_files[0] if en_files else vtt_files[0]

    with open(chosen) as f:
        raw = f.read()

    text = parse_vtt(raw)
    return text if text.strip() else None


# ─── scribe (ElevenLabs STT) path ────────────────────────────────────────────

def download_audio(url: str, tmpdir: str, platform: str) -> Optional[str]:
    """Download audio; return path to audio file or None."""
    out_template = os.path.join(tmpdir, "audio.%(ext)s")
    base_cmd = [
        "/opt/homebrew/bin/yt-dlp",
        "-x",
        "--audio-format", "m4a",
        "--audio-quality", "5",
        "-o", out_template,
        url,
    ]
    # IG/TikTok sometimes serve video-only variants despite metadata claiming audio,
    # and which variant you get is flaky per request — so try several selector/cookie
    # combos, validating each attempt before giving up.
    if platform == "tiktok":
        # TikTok metadata claims aac on every format, but only h264 muxed files carry it
        attempts = [
            (["-f", "b[vcodec^=h264]/b[acodec!=none]/b"], True),
            (["-f", "b[vcodec^=h264]/b[acodec!=none]/b"], False),
        ]
    elif platform == "instagram":
        attempts = [
            (["-f", "b[acodec!=none]/ba/b"], True),
            (["-f", "ba/b[acodec!=none]"], True),
            (["-f", "b[acodec!=none]/ba/b"], False),
            ([], True),
        ]
    else:
        attempts = [([], False)]

    result = None
    for fmt_args, use_cookies in attempts:
        cmd = base_cmd[:1] + fmt_args + base_cmd[1:-1]
        if use_cookies:
            cmd += ["--cookies-from-browser", "chrome"]
        cmd.append(url)
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
        audio_files = glob.glob(os.path.join(tmpdir, "audio.*"))
        if result.returncode == 0 and audio_files:
            return audio_files[0]
        for f in audio_files:  # clear partial leftovers before next attempt
            os.unlink(f)
        if os.environ.get("INGEST_DEBUG"):
            sys.stderr.write(
                "attempt failed (%s cookies=%s):\n%s\n"
                % (fmt_args, use_cookies, (result.stderr or "")[-500:])
            )
        time.sleep(3)

    return None


def scribe_transcribe(audio_path: str, api_key: str) -> str:
    """POST audio to ElevenLabs Scribe STT. Returns transcript text."""
    import urllib.request

    url = "https://api.elevenlabs.io/v1/speech-to-text"

    # Build multipart form manually
    boundary = "----NotesPipelineBoundary"
    with open(audio_path, "rb") as f:
        audio_bytes = f.read()

    filename = os.path.basename(audio_path)

    body_parts = []
    # model_id field
    body_parts.append(
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="model_id"\r\n\r\n'
        f"scribe_v1\r\n"
    )
    # file field
    body_parts.append(
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="file"; filename="{filename}"\r\n'
        f"Content-Type: audio/m4a\r\n\r\n"
    )

    body = (
        "".join(body_parts).encode("utf-8")
        + audio_bytes
        + f"\r\n--{boundary}--\r\n".encode("utf-8")
    )

    req = urllib.request.Request(
        url,
        data=body,
        method="POST",
        headers={
            "xi-api-key": api_key,
            "Content-Type": f"multipart/form-data; boundary={boundary}",
        },
    )

    with urllib.request.urlopen(req, timeout=180) as resp:
        data = json.loads(resp.read().decode("utf-8"))

    return data.get("text", "")


# ─── main ─────────────────────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(description="Ingest a social video URL → transcript JSON")
    parser.add_argument("url", help="Video URL")
    parser.add_argument("--out", help="Write JSON to FILE instead of stdout")
    parser.add_argument("--force-scribe", action="store_true", help="Skip subtitle fast path, always use ElevenLabs Scribe")
    args = parser.parse_args()

    # Load .env from repo root (two levels up from scripts/)
    script_dir = Path(__file__).parent
    env_path = script_dir.parent / ".env"
    env = load_env(str(env_path))

    elevenlabs_key = os.environ.get("ELEVENLABS_API_KEY") or env.get("ELEVENLABS_API_KEY", "")

    platform = detect_platform(args.url)
    meta = fetch_metadata(args.url)

    transcript = None
    method = None

    with tempfile.TemporaryDirectory(prefix="notes_ingest_") as tmpdir:
        # Fast path: YouTube subtitles (unless forced to scribe)
        if platform == "youtube" and not args.force_scribe:
            transcript = try_subs(args.url, tmpdir)
            if transcript:
                method = "subs"

        # Fallback / forced: download audio + ElevenLabs Scribe
        if transcript is None:
            if not elevenlabs_key:
                result = {
                    "error": "No ELEVENLABS_API_KEY found in .env or environment",
                    "url": args.url,
                    "platform": platform,
                }
                _output(result, args.out)
                sys.exit(1)

            audio_path = download_audio(args.url, tmpdir, platform)
            if audio_path is None:
                result = {
                    "error": "yt-dlp audio download failed",
                    "url": args.url,
                    "platform": platform,
                }
                _output(result, args.out)
                sys.exit(1)

            try:
                transcript = scribe_transcribe(audio_path, elevenlabs_key)
                method = "scribe"
            except Exception as exc:
                result = {
                    "error": f"ElevenLabs Scribe failed: {exc}",
                    "url": args.url,
                    "platform": platform,
                }
                _output(result, args.out)
                sys.exit(1)
            # audio file cleaned up by tempfile context manager

    result = {
        "url": args.url,
        "platform": platform,
        "title": meta.get("title", ""),
        "uploader": meta.get("uploader", ""),
        "duration": meta.get("duration"),
        "transcript": transcript or "",
        "method": method,
    }
    _output(result, args.out)


def _output(data: dict, out_path: Optional[str]):
    text = json.dumps(data, ensure_ascii=False, indent=2)
    if out_path:
        with open(out_path, "w") as f:
            f.write(text)
    else:
        print(text)


if __name__ == "__main__":
    main()
