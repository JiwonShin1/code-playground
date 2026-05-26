---
name: youtube-to-md
description: Extract a YouTube video transcript and save it as a Markdown file. Use when the user gives a YouTube URL (youtube.com/watch, youtu.be/...) and asks for a transcript, script, captions, summary source, or markdown export. Accepts the URL as the argument.
---

# youtube-to-md

Given a YouTube URL, fetch the transcript/captions and write a clean Markdown file to `transcripts/`.

## Inputs

- `$ARGUMENTS` — the YouTube URL (required). Examples:
  - `https://www.youtube.com/watch?v=<id>`
  - `https://youtu.be/<id>`
  - `https://www.youtube.com/shorts/<id>`
- Optional 2nd token after the URL: preferred language code (e.g. `ko`, `en`). Defaults to `ko,en`.

If no URL is present in `$ARGUMENTS`, ask the user for one and stop.

## Steps

1. Parse the URL with the helper script. It handles `youtu.be`, `watch?v=`, `shorts/`, and `embed/` forms.
2. Run the extractor:

   ```bash
   python3 .claude/skills/youtube-to-md/scripts/extract.py "<URL>" --langs "ko,en" --out transcripts/
   ```

3. The script will:
   - Try `youtube-transcript-api` first (fastest path, plain captions).
   - Fall back to `yt-dlp` to download auto/manual subtitles as VTT and convert to text.
   - Write `transcripts/<video-id>-<slug>.md` with a header (title, channel, URL, duration, language) and the transcript body.
   - Print the absolute path of the written file on the last line of stdout.

4. Report back to the user with the output path and a one-line summary (length, language).

## Network note

YouTube is reachable only from environments whose network policy allows it. In Claude Code on the web the default policy may block YouTube — in that case the script will print a clear error and the user should either:
- Run this skill from a local Claude Code session, or
- Switch the environment to a network policy that permits `*.youtube.com` and `*.googlevideo.com`.

Do not silently retry or fabricate a transcript when the network call fails. Surface the error verbatim.

## Dependencies

Installed on demand by the script if missing:
- `youtube-transcript-api`
- `yt-dlp`

If `pip install` is itself blocked, tell the user which package is missing and stop.
