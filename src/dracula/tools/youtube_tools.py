"""YouTube search, playback and transcript extraction via yt-dlp."""

from __future__ import annotations

import asyncio
import ctypes
import os
import re
import subprocess
import sys
import tempfile
import webbrowser
from typing import Any

from pydantic import Field

from ..core.browser import launch
from ..policy import Tier
from .registry import Args, ToolError, tool


def _search_html(query: str, max_results: int) -> list[dict]:
    """Direct public YouTube search HTML fallback when yt-dlp returns empty."""
    import httpx2

    resp = httpx2.get(
        "https://www.youtube.com/results",
        params={"search_query": query},
        headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120.0.0.0 Safari/537.36"},
        timeout=10.0,
    )
    if resp.status_code != 200:
        return []
    ids = list(dict.fromkeys(re.findall(r'"videoId":"([A-Za-z0-9_-]{11})"', resp.text)))
    return [
        {
            "title": query,
            "url": f"https://www.youtube.com/watch?v={vid}",
            "channel": "",
            "duration": None,
            "view_count": None,
        }
        for vid in ids[:max_results]
    ]


def _search(query: str, max_results: int) -> list[dict]:
    results: list[dict] = []
    try:
        import yt_dlp  # type: ignore[import-untyped]

        opts: Any = {
            "quiet": True, "no_warnings": True, "skip_download": True,
            "extract_flat": True,
        }
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(f"ytsearch{max_results}:{query}", download=False)
        entries = info.get("entries") or [] if info else []
        for e in entries:
            if not isinstance(e, dict):
                continue
            vid = e.get("id") or ""
            duration = e.get("duration")
            if isinstance(duration, (int, float)) and duration > 0:
                mins, secs = divmod(int(duration), 60)
                dur_str = f"{mins}:{secs:02d}"
            else:
                dur_str = None
            url = e.get("url") or (f"https://www.youtube.com/watch?v={vid}" if vid else "")
            if url and not url.startswith("http"):
                url = f"https://www.youtube.com/watch?v={vid or url}"
            if not url:
                continue
            results.append({
                "title": e.get("title") or query,
                "url": url,
                "channel": e.get("channel") or e.get("uploader") or "",
                "duration": dur_str,
                "view_count": e.get("view_count"),
            })
    except ImportError:
        pass
    except Exception:
        results = []

    if not results:
        try:
            results = _search_html(query, max_results)
        except Exception:
            results = []
    return results


class SearchArgs(Args):
    query: str = Field(..., min_length=1, max_length=300, description="Search terms")
    max_results: int = Field(5, ge=1, le=20)


@tool("youtube_search", "Search YouTube and return a list of matching videos.",
      SearchArgs, Tier.T0, summary=lambda a: f"YouTube search: {a.query[:60]}")
async def youtube_search(a: SearchArgs) -> dict:
    results = await asyncio.to_thread(_search, a.query, a.max_results)
    if not results:
        raise ToolError(f"No YouTube results for: {a.query}")
    return {"results": results, "count": len(results)}


class PlayArgs(Args):
    url: str = Field(..., min_length=10, max_length=500, description="YouTube video URL")


@tool("youtube_play", "Open a YouTube video in Google Chrome (falls back to default browser).",
      PlayArgs, Tier.T1, sensitive=True, summary=lambda a: "Play YouTube video")
async def youtube_play(a: PlayArgs) -> dict:
    if not re.match(r"https?://(www\.)?(youtube\.com|youtu\.be)/", a.url):
        raise ToolError("URL must be a YouTube link.")
    await asyncio.to_thread(_open_in_chrome, a.url)
    return {"opened": a.url}


def _get_transcript(url: str) -> str:
    try:
        import yt_dlp  # type: ignore[import-untyped]
    except ImportError as exc:
        raise ToolError("yt-dlp is not installed. Install optional extra 'media' (`uv sync --extra media`).") from exc

    with tempfile.TemporaryDirectory() as tmpdir:
        opts: Any = {
            "quiet": True, "no_warnings": True, "skip_download": True,
            "writesubtitles": True, "writeautomaticsub": True,
            "subtitleslangs": ["en", "en-US", "en-GB"],
            "subtitlesformat": "vtt",
            "outtmpl": os.path.join(tmpdir, "%(id)s"),
        }
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=False)
            if not info:
                raise ToolError("Could not fetch video info.")

            # Check for available subtitles
            subs = info.get("subtitles") or {}
            auto_subs = info.get("automatic_captions") or {}
            has_subs = any(lang.startswith("en") for lang in subs)
            has_auto = any(lang.startswith("en") for lang in auto_subs)

            if not has_subs and not has_auto:
                raise ToolError("No English subtitles or auto-captions available for this video.")

            ydl.download([url])

        # Find the subtitle file
        sub_file = None
        for f in os.listdir(tmpdir):
            if f.endswith(".vtt"):
                sub_file = os.path.join(tmpdir, f)
                break

        if not sub_file or not os.path.isfile(sub_file):
            raise ToolError("Subtitle file was not generated.")

        with open(sub_file, encoding="utf-8") as fh:
            raw = fh.read()

    # Strip VTT headers and timestamps, deduplicate lines
    lines: list[str] = []
    seen: set[str] = set()
    for line in raw.splitlines():
        line = line.strip()
        if not line or line == "WEBVTT" or line.startswith(("Kind:", "Language:")):
            continue
        if re.match(r"^\d{2}:\d{2}", line) or re.match(r"^<\d{2}:\d{2}", line):
            continue
        if line.startswith("NOTE"):
            continue
        clean = re.sub(r"<[^>]+>", "", line).strip()
        if clean and clean not in seen:
            seen.add(clean)
            lines.append(clean)

    transcript = " ".join(lines)
    if not transcript:
        raise ToolError("Subtitles file was empty after parsing.")
    return transcript[:15000]  # cap to avoid huge payloads


class TranscriptArgs(Args):
    url: str = Field(..., min_length=10, max_length=500, description="YouTube video URL")


@tool("youtube_transcript", "Extract the transcript (subtitles/auto-captions) from a YouTube video.",
      TranscriptArgs, Tier.T0, taints=True, summary=lambda a: "Get YouTube transcript")
async def youtube_transcript(a: TranscriptArgs) -> dict:
    text = await asyncio.to_thread(_get_transcript, a.url)
    return {"transcript": text, "length": len(text)}


PLAY_WAIT_S = 4.0  # time for the watch page to load and autoplay


def _open_in_chrome(url: str) -> None:
    executable = launch.chrome_executable()
    if executable:
        subprocess.Popen([executable, url])
    elif not webbrowser.open(url):
        raise ToolError("No browser could be opened.")


def _playback_status(title: str) -> str:
    """'playing', 'paused' or 'unknown', from the Windows media session with this title."""
    try:
        from winrt.windows.media.control import (
            GlobalSystemMediaTransportControlsSessionManager as Manager,
        )
    except ImportError:
        return "unknown"

    async def read() -> str:
        manager = await Manager.request_async()
        for session in manager.get_sessions():
            info = await session.try_get_media_properties_async()
            if info is not None and info.title and info.title.casefold() in title.casefold():
                playing = int(session.get_playback_info().playback_status) == 4
                return "playing" if playing else "paused"
        return "unknown"

    return asyncio.run(read())  # runs in a worker thread


def _press_play() -> None:
    """Send YouTube's own play key, only if a YouTube window is in front."""
    if sys.platform != "win32":
        return
    user32 = ctypes.windll.user32
    buffer = ctypes.create_unicode_buffer(512)
    user32.GetWindowTextW(user32.GetForegroundWindow(), buffer, 512)
    if "youtube" in buffer.value.casefold():
        user32.keybd_event(0x4B, 0, 0, 0)  # K down
        user32.keybd_event(0x4B, 0, 2, 0)  # K up


class PlayQueryArgs(Args):
    query: str = Field(..., min_length=1, max_length=300, description="Song or video to play")


@tool("youtube_play_query",
      "Find a song or video on YouTube and play the first result in Chrome. Use this for any 'play ...' request.",
      PlayQueryArgs, Tier.T1, taints=True, summary=lambda a: f"Play “{a.query[:60]}” on YouTube")
async def youtube_play_query(a: PlayQueryArgs) -> dict:
    results = await asyncio.to_thread(_search, a.query, 1)
    if not results:
        raise ToolError(f"No YouTube results for: {a.query}")
    top = results[0]
    await asyncio.to_thread(_open_in_chrome, top["url"])
    await asyncio.sleep(PLAY_WAIT_S)
    status = await asyncio.to_thread(_playback_status, top["title"])
    if status == "paused":
        await asyncio.to_thread(_press_play)
        await asyncio.sleep(PLAY_WAIT_S / 2)
        status = await asyncio.to_thread(_playback_status, top["title"])
        if status == "paused":
            raise ToolError(f"Opened “{top['title']}” but it is still paused.")
    # None means it could not be checked: the reply must not claim that it is playing.
    return {"title": top["title"], "url": top["url"], "playing": True if status == "playing" else None}
