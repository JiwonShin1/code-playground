#!/usr/bin/env python3
"""Extract a YouTube transcript and save as Markdown.

Usage:
    python3 extract.py <youtube-url> [--langs ko,en] [--out transcripts/]

Tries youtube-transcript-api first, then falls back to yt-dlp subtitles.
Prints the output path on the final stdout line.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
import urllib.parse
from pathlib import Path


VIDEO_ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")


def extract_video_id(url: str) -> str:
    u = urllib.parse.urlparse(url)
    host = (u.hostname or "").lower()
    if host in {"youtu.be"}:
        vid = u.path.lstrip("/").split("/")[0]
    elif host.endswith("youtube.com") or host.endswith("youtube-nocookie.com"):
        qs = urllib.parse.parse_qs(u.query)
        if "v" in qs:
            vid = qs["v"][0]
        else:
            parts = [p for p in u.path.split("/") if p]
            # /shorts/<id>, /embed/<id>, /live/<id>
            if parts and parts[0] in {"shorts", "embed", "live", "v"} and len(parts) >= 2:
                vid = parts[1]
            else:
                vid = parts[-1] if parts else ""
    else:
        # Bare id?
        vid = url.strip()
    if not VIDEO_ID_RE.match(vid):
        raise SystemExit(f"Could not extract a valid YouTube video id from: {url!r}")
    return vid


def slugify(s: str, maxlen: int = 60) -> str:
    s = re.sub(r"\s+", "-", s.strip())
    s = re.sub(r"[^A-Za-z0-9._\-가-힣]", "", s)
    return s[:maxlen].strip("-._") or "video"


def ensure_pkg(mod: str, pip_name: str | None = None) -> bool:
    try:
        __import__(mod)
        return True
    except ImportError:
        pkg = pip_name or mod
        print(f"[youtube-to-md] installing {pkg}...", file=sys.stderr)
        r = subprocess.run(
            [sys.executable, "-m", "pip", "install", "--quiet", pkg],
            capture_output=True, text=True,
        )
        if r.returncode != 0:
            print(r.stderr, file=sys.stderr)
            return False
        try:
            __import__(mod)
            return True
        except ImportError:
            return False


def try_transcript_api(video_id: str, langs: list[str]):
    if not ensure_pkg("youtube_transcript_api", "youtube-transcript-api"):
        return None, "youtube-transcript-api unavailable"
    from youtube_transcript_api import YouTubeTranscriptApi
    try:
        api = YouTubeTranscriptApi()
        fetched = api.fetch(video_id, languages=langs)
        # Newer API returns FetchedTranscript with .snippets; older returns list[dict]
        snippets = getattr(fetched, "snippets", fetched)
        lines = []
        for sn in snippets:
            text = getattr(sn, "text", None) or (sn.get("text") if isinstance(sn, dict) else "")
            text = (text or "").strip().replace("\n", " ")
            if text:
                lines.append(text)
        lang = getattr(fetched, "language_code", langs[0])
        return {"text": "\n\n".join(lines), "language": lang, "source": "youtube-transcript-api"}, None
    except Exception as e:
        return None, f"transcript-api: {e.__class__.__name__}: {e}"


def vtt_to_text(vtt: str) -> str:
    out: list[str] = []
    seen: set[str] = set()
    for line in vtt.splitlines():
        s = line.strip()
        if not s or s.startswith("WEBVTT") or s.startswith("Kind:") or s.startswith("Language:") or s.startswith("NOTE"):
            continue
        if "-->" in s:
            continue
        if re.match(r"^\d+$", s):
            continue
        s = re.sub(r"<[^>]+>", "", s)
        s = re.sub(r"&nbsp;", " ", s)
        if s and s not in seen:
            out.append(s)
            seen.add(s)
    return "\n\n".join(out)


def try_ytdlp(url: str, video_id: str, langs: list[str]):
    if not ensure_pkg("yt_dlp", "yt-dlp"):
        return None, "yt-dlp unavailable"
    import yt_dlp  # type: ignore

    title = ""
    channel = ""
    duration = 0
    with tempfile.TemporaryDirectory() as td:
        ydl_opts = {
            "skip_download": True,
            "writesubtitles": True,
            "writeautomaticsub": True,
            "subtitleslangs": langs + ["en", "ko"],
            "subtitlesformat": "vtt",
            "outtmpl": str(Path(td) / "%(id)s.%(ext)s"),
            "quiet": True,
            "no_warnings": True,
            "nocheckcertificate": True,
        }
        try:
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                info = ydl.extract_info(url, download=True)
        except Exception as e:
            return None, f"yt-dlp: {e.__class__.__name__}: {e}"
        title = (info or {}).get("title", "") or ""
        channel = (info or {}).get("uploader", "") or ""
        duration = int((info or {}).get("duration", 0) or 0)

        chosen_path = None
        chosen_lang = None
        for lang in langs + ["en", "ko"]:
            cands = list(Path(td).glob(f"{video_id}.{lang}*.vtt"))
            if cands:
                chosen_path = cands[0]
                chosen_lang = lang
                break
        if not chosen_path:
            any_vtt = list(Path(td).glob(f"{video_id}*.vtt"))
            if any_vtt:
                chosen_path = any_vtt[0]
                chosen_lang = "unknown"
        if not chosen_path:
            return None, "yt-dlp: no subtitles found"
        text = vtt_to_text(chosen_path.read_text(encoding="utf-8", errors="ignore"))
        return {
            "text": text,
            "language": chosen_lang or langs[0],
            "title": title,
            "channel": channel,
            "duration": duration,
            "source": "yt-dlp",
        }, None


def fetch_meta_via_oembed(video_id: str):
    """Best-effort title/channel via YouTube oEmbed (no API key)."""
    import urllib.request
    try:
        url = f"https://www.youtube.com/oembed?url=https://www.youtube.com/watch?v={video_id}&format=json"
        with urllib.request.urlopen(url, timeout=10) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            return {"title": data.get("title", ""), "channel": data.get("author_name", "")}
    except Exception:
        return {"title": "", "channel": ""}


def fmt_duration(secs: int) -> str:
    if not secs:
        return ""
    h, r = divmod(secs, 3600)
    m, s = divmod(r, 60)
    return f"{h:d}:{m:02d}:{s:02d}" if h else f"{m:d}:{s:02d}"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("url")
    ap.add_argument("--langs", default="ko,en", help="Comma-separated preferred languages")
    ap.add_argument("--out", default="transcripts", help="Output directory")
    args = ap.parse_args()

    langs = [l.strip() for l in args.langs.split(",") if l.strip()]
    video_id = extract_video_id(args.url)

    result, err1 = try_transcript_api(video_id, langs)
    err2 = None
    if result is None:
        result, err2 = try_ytdlp(args.url, video_id, langs)

    if result is None:
        print("[youtube-to-md] FAILED to fetch transcript", file=sys.stderr)
        if err1: print(f"  - {err1}", file=sys.stderr)
        if err2: print(f"  - {err2}", file=sys.stderr)
        print(
            "Hint: this environment's network policy may block YouTube. "
            "Run from a local Claude Code session, or switch network policy to allow *.youtube.com.",
            file=sys.stderr,
        )
        sys.exit(2)

    title = result.get("title") or ""
    channel = result.get("channel") or ""
    if not title or not channel:
        meta = fetch_meta_via_oembed(video_id)
        title = title or meta["title"]
        channel = channel or meta["channel"]

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    slug = slugify(title or video_id)
    out_path = out_dir / f"{video_id}-{slug}.md"

    body_title = title or f"YouTube {video_id}"
    duration_str = fmt_duration(result.get("duration", 0))

    header = [f"# {body_title}", ""]
    if channel:
        header.append(f"- **Channel**: {channel}")
    header.append(f"- **URL**: https://www.youtube.com/watch?v={video_id}")
    header.append(f"- **Video ID**: `{video_id}`")
    header.append(f"- **Language**: `{result.get('language', '')}`")
    if duration_str:
        header.append(f"- **Duration**: {duration_str}")
    header.append(f"- **Source**: {result.get('source', '')}")
    header += ["", "---", "", "## Transcript", ""]

    out_path.write_text("\n".join(header) + result["text"] + "\n", encoding="utf-8")
    print(str(out_path.resolve()))


if __name__ == "__main__":
    main()
