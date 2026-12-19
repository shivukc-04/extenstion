"""
Audio Downloader & YouTube Audio Stream Extractor.
Extracts high-fidelity audio streams for analysis using yt-dlp and FFmpeg.
"""

from __future__ import annotations

import logging
import os
import shutil
import time
from pathlib import Path
from typing import Optional, Tuple

import yt_dlp

logger = logging.getLogger(__name__)

DOWNLOADS_DIR = Path(
    os.getenv(
        "DOWNLOADS_DIR",
        str(Path(__file__).resolve().parent.parent / "downloads"),
    )
).expanduser().resolve()


def get_youtube_url(video_id: str, explicit_url: Optional[str] = None) -> str:
    """Builds a canonical YouTube URL from a video ID or validates an existing URL."""
    if explicit_url and ("youtube.com" in explicit_url or "youtu.be" in explicit_url):
        return explicit_url
    clean_id = video_id.strip()
    return f"https://www.youtube.com/watch?v={clean_id}"


def download_youtube_audio(
    video_id: str,
    url: Optional[str] = None,
    output_dir: Optional[Path | str] = None,
) -> Tuple[Path, str, float]:
    """
    Downloads or extracts the audio stream of a YouTube video as a 16kHz mono WAV file.
    Returns:
        (wav_file_path, video_title, duration_seconds)
    """
    dest_dir = Path(output_dir).resolve() if output_dir else DOWNLOADS_DIR
    dest_dir.mkdir(parents=True, exist_ok=True)

    clean_id = video_id.strip()
    target_wav = dest_dir / f"{clean_id}.wav"
    canonical_url = get_youtube_url(clean_id, url)

    # 1. Check if already downloaded and converted to WAV
    if target_wav.exists() and target_wav.stat().st_size > 10000:
        logger.info(f"Found existing cached WAV audio: {target_wav} ({target_wav.stat().st_size / 1e6:.1f} MB)")
        # Retrieve title and duration quickly via metadata query if needed
        return target_wav, f"YouTube Video ({clean_id})", 0.0

    t_start = time.perf_counter()
    logger.info(f"[{time.strftime('%X')}] Starting YouTube audio download for video_id '{clean_id}' from: {canonical_url}")

    ffmpeg_bin = shutil.which("ffmpeg")
    node_bin = shutil.which("node")

    # yt-dlp extraction configuration
    outtmpl_pattern = str(dest_dir / f"{clean_id}.%(ext)s")
    ydl_opts = {
        "format": "bestaudio/best",
        "outtmpl": outtmpl_pattern,
        "postprocessors": [
            {
                "key": "FFmpegExtractAudio",
                "preferredcodec": "wav",
                "preferredquality": "192",
            }
        ],
        "postprocessor_args": [
            "-ar", "16000",  # Downsample to 16kHz for ML pipeline
            "-ac", "1",      # Convert stereo to mono
        ],
        "quiet": False,
        "no_warnings": True,
        "noplaylist": True,
        "overwrites": True,
    }

    if ffmpeg_bin:
        ydl_opts["ffmpeg_location"] = str(Path(ffmpeg_bin).parent)
    if node_bin:
        ydl_opts["js_runtimes"] = {"node": {"path": node_bin}}

    title = f"YouTube Concert ({clean_id})"
    duration = 0.0

    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        info = ydl.extract_info(canonical_url, download=True)
        if info:
            title = info.get("title") or title
            duration = float(info.get("duration") or 0.0)

    # Verify that target WAV exists
    if not target_wav.exists() or target_wav.stat().st_size == 0:
        # Check if an alternative extension was saved
        for candidate in dest_dir.glob(f"{clean_id}.*"):
            if candidate.suffix.lower() in [".wav", ".mp3", ".m4a", ".webm", ".opus"] and candidate.stat().st_size > 1000:
                logger.info(f"Using audio candidate: {candidate}")
                target_wav = candidate
                break

    if not target_wav.exists():
        raise FileNotFoundError(f"Failed to extract audio file for video ID '{clean_id}' at {target_wav}")

    elapsed = time.perf_counter() - t_start
    size_mb = target_wav.stat().st_size / (1024 * 1024)
    logger.info(
        f"[SUCCESS] Downloaded & converted '{title}' ({duration:.0f}s, {size_mb:.1f}MB) in {elapsed:.2f}s"
    )

    return target_wav, title, duration
