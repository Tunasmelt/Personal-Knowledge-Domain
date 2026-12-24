"""YouTube: new videos from channel feeds (no API key), transcripts via youtube-transcript-api.
Transcript requests are often blocked from cloud/datacenter IPs, so run this from a home connection.
Too-short transcripts are rejected; with --whisper, missing ones fall back to local Whisper."""
from __future__ import annotations

import subprocess
import tempfile
from datetime import datetime
from pathlib import Path

from ..models import Item
from . import Getter, http_get
from .feeds import parse_feed

FEED = "https://www.youtube.com/feeds/videos.xml?channel_id={}"
MIN_WORDS = 300


def transcript_api(video_id: str) -> str | None:
    from youtube_transcript_api import YouTubeTranscriptApi, YouTubeTranscriptApiException

    try:
        fetched = YouTubeTranscriptApi().fetch(video_id, languages=("en", "en-US", "en-GB"))
    except YouTubeTranscriptApiException:
        return None
    return " ".join(s["text"].replace("\n", " ") for s in fetched.to_raw_data())


def transcript_whisper(video_id: str, model: str = "small") -> str | None:
    """Download audio with yt-dlp and transcribe locally with faster-whisper (both optional)."""
    try:
        from faster_whisper import WhisperModel
    except ImportError:
        return None
    with tempfile.TemporaryDirectory() as d:
        out = Path(d) / "a.%(ext)s"
        r = subprocess.run(["yt-dlp", "-q", "-x", "--audio-format", "m4a", "-o", str(out),
                            f"https://www.youtube.com/watch?v={video_id}"], capture_output=True)
        files = list(Path(d).glob("a.*"))
        if r.returncode != 0 or not files:
            return None
        segments, _ = WhisperModel(model, compute_type="int8").transcribe(str(files[0]))
        return " ".join(s.text.strip() for s in segments)


def fetch(channel_id: str, topic: str, since: datetime, get: Getter = http_get,
          transcribe=transcript_api, fallback=None) -> list[Item]:
    cutoff = since.date().isoformat()
    items = []
    for e in parse_feed(get(FEED.format(channel_id))):
        vid = e["video_id"]
        if not vid or (e["published"] and e["published"] < cutoff):
            continue
        text = transcribe(vid)
        if (not text or len(text.split()) < MIN_WORDS) and fallback:
            text = fallback(vid)
        if not text or len(text.split()) < MIN_WORDS:
            continue
        items.append(Item(source="youtube", source_id=vid, url=f"https://www.youtube.com/watch?v={vid}",
                          title=e["title"], text=text, topic=topic, published=e["published"]))
    return items
