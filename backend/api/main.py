"""
FastAPI Server for ICM (Indian Classical Music) Segments API.

Serves real machine-learning analyzed segmentation intervals from SQLite database,
supporting both macro concert sections and overlapping ornamentation (Taan, Meend).
"""

import logging
import threading
import time
from typing import List, Optional
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

from backend.database.db import ANALYSIS_VERSION, get_video_record, get_video_segments, list_all_analyzed_videos

logger = logging.getLogger("uvicorn.error")

app = FastAPI(
    title="ICM Concert Structure API",
    description="Serves cleaned segmentation intervals for Indian Classical Music videos.",
    version="2.2.0",
)

# Enable CORS for Chrome Extension requests originating from YouTube and local environments
app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "https://www.youtube.com",
        "https://youtube.com",
        "http://localhost",
        "http://127.0.0.1",
        "http://localhost:8000",
        "http://127.0.0.1:8000",
    ],
    allow_origin_regex=r"chrome-extension://.*",
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


class Segment(BaseModel):
    start_time: float = Field(..., description="Start offset in seconds")
    end_time: float = Field(..., description="End offset in seconds")
    duration: float = Field(..., description="Segment length in seconds")
    label: str = Field(..., description="Canonical taxonomy identifier")
    display_name: str = Field(..., description="Human-readable section title")
    description: Optional[str] = Field(None, description="Description of the musical section")
    category_type: str = Field(default="macro", description="macro section or micro ornament")
    color: str = Field(..., description="Hex color code for UI visualization")
    confidence: float = Field(..., description="Model confidence score (0.0 to 1.0)")


class SegmentsResponse(BaseModel):
    videoId: str = Field(..., description="YouTube Video ID")
    track_title: Optional[str] = Field(None, description="Concert or track title")
    total_duration: Optional[float] = Field(None, description="Total audio duration in seconds")
    segment_count: int = Field(..., description="Total number of cleaned segments")
    segments: List[Segment] = Field(..., description="Chronological list of segments")


class ProcessRequest(BaseModel):
    video_id: str = Field(..., description="YouTube Video ID")
    url: Optional[str] = Field(None, description="Full YouTube URL")


class AnalyzeRequest(BaseModel):
    audio_path: str = Field(..., description="Local path to audio file (.mp3, .wav) or stems directory")
    video_id: Optional[str] = Field(None, description="YouTube Video ID or unique track identifier")
    track_title: Optional[str] = Field(None, description="Concert or track title")
    force_separation: Optional[bool] = Field(False, description="Force re-running Demucs separation even if stems are cached")


# Canonical 4-category structure catalog
ICM_SEGMENTS_CATALOG: List[dict] = [
    {
        "start_time": 0.0,
        "end_time": 180.0,
        "duration": 180.0,
        "label": "alap",
        "display_name": "Alap",
        "description": "Vocal/Lead active, Percussion absent",
        "category_type": "macro",
        "color": "#D4AF37",
        "confidence": 0.95,
    },
    {
        "start_time": 180.0,
        "end_time": 300.0,
        "duration": 120.0,
        "label": "solo_instrument",
        "display_name": "Solo Instrument",
        "description": "Melodic instrument solo active, Vocal & Percussion absent",
        "category_type": "macro",
        "color": "#E65100",
        "confidence": 0.92,
    },
    {
        "start_time": 300.0,
        "end_time": 720.0,
        "duration": 420.0,
        "label": "bandish",
        "display_name": "Bandish",
        "description": "Vocal lyrics/words active WITH Percussion accompaniment",
        "category_type": "macro",
        "color": "#4682B4",
        "confidence": 0.96,
    },
    {
        "start_time": 720.0,
        "end_time": 900.0,
        "duration": 180.0,
        "label": "solo_percussion",
        "display_name": "Solo Percussion",
        "description": "Percussion active, Vocal/Lead absent",
        "category_type": "macro",
        "color": "#00897B",
        "confidence": 0.94,
    },
]


@app.get("/health")
def health_check():
    return {"status": "ok", "service": "icm-segments-api", "version": "2.2.0"}


@app.get("/v1/videos")
def get_analyzed_videos():
    """Lists all videos that have genuine ML-analyzed segments in SQLite."""
    return {"videos": list_all_analyzed_videos()}


@app.post("/v1/analyze", response_model=SegmentsResponse)
def analyze_audio_endpoint(req: AnalyzeRequest):
    """
    Analyzes an audio file or stems directory on the local system, extracts all canonical ICM
    bookmarks (Alaap, Jod, Jhala, Bandish, Tabla Solo, Taan, Meend, Sargam), persists to SQLite,
    and returns the resulting segments.
    """
    t_start = time.perf_counter()
    logger.info(f"[/v1/analyze] Received analysis request for: {req.audio_path} [video_id: {req.video_id}]")
    try:
        from pathlib import Path
        from backend.engine.real_audio_analyzer import RealAudioICMAnalyzer

        analyzer = RealAudioICMAnalyzer()
        segments = analyzer.analyze(
            audio_source=req.audio_path,
            video_id=req.video_id,
            track_title=req.track_title,
            force_separation=req.force_separation or False,
            save_to_db=True,
        )

        elapsed = time.perf_counter() - t_start
        v_id = req.video_id or Path(req.audio_path).stem
        logger.info(f"[/v1/analyze] Successfully analyzed '{v_id}' in {elapsed:.2f}s with {len(segments)} segments.")

        return SegmentsResponse(
            videoId=v_id,
            track_title=req.track_title or f"ICM Performance ({v_id})",
            segment_count=len(segments),
            segments=segments,
        )
    except Exception as err:
        logger.error(f"[/v1/analyze] Error during audio analysis: {err}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(err))


@app.get("/v1/segments/{videoId}", response_model=SegmentsResponse)
def get_segments(videoId: str):
    """
    Returns concert structure segments for the specified YouTube video ID.
    Strictly queries SQLite database ONLY for an exact video_id match.
    Returns clean HTTP 404 if the video has not been processed.
    """
    clean_id = videoId.strip() if videoId else ""
    if not clean_id:
        raise HTTPException(status_code=400, detail="Invalid videoId")

    # 1. Exact match lookup in SQLite
    record = get_video_record(clean_id)
    if (
        record
        and record.get("segments")
        and record.get("analysis_version", 1) >= ANALYSIS_VERSION
    ):
        return SegmentsResponse(
            videoId=clean_id,
            track_title=record.get("track_title") or f"Concert ({clean_id})",
            total_duration=record.get("total_duration"),
            segment_count=record.get("segment_count", len(record["segments"])),
            segments=record["segments"],
        )

    # 2. No mock fallback! Return clean 404 for unanalyzed videos
    logger.info(
        f"[/v1/segments] No current database entry for video_id: '{clean_id}' - returning 404"
    )
    raise HTTPException(
        status_code=404,
        detail=f"No processed segments found for video_id '{clean_id}' in database.",
    )


_processing_locks: dict[str, threading.Lock] = {}
_global_lock = threading.Lock()


def _get_video_lock(vid: str) -> threading.Lock:
    with _global_lock:
        if vid not in _processing_locks:
            _processing_locks[vid] = threading.Lock()
        return _processing_locks[vid]


@app.post("/v1/process", response_model=SegmentsResponse)
def process_video_endpoint(req: ProcessRequest):
    """
    Auto-processes a YouTube video on the local system:
    1. Downloads & extracts audio stream via yt-dlp + FFmpeg.
    2. Runs Demucs stem separation on CUDA RTX 3050 (with OOM CPU fallback).
    3. Runs acoustic DSP feature extraction (Librosa / pYIN).
    4. Generates canonical bookmarks (Alaap, Jod, Jhala, Bandish, Tabla Solo, Taan, Meend, Sargam).
    5. Persists directly into SQLite database (segments.db).
    6. Returns 200 OK with the generated segments.
    """
    clean_id = req.video_id.strip() if req.video_id else ""
    if not clean_id:
        raise HTTPException(status_code=400, detail="video_id cannot be empty")

    vid_lock = _get_video_lock(clean_id)
    with vid_lock:
        # Check if another concurrent request already processed this video
        record = get_video_record(clean_id)
        if (
            record
            and record.get("segments")
            and len(record["segments"]) > 0
            and record.get("analysis_version", 1) >= ANALYSIS_VERSION
        ):
            logger.info(f"[/v1/process] video_id '{clean_id}' already processed. Returning existing records.")
            return SegmentsResponse(
                videoId=clean_id,
                track_title=record.get("track_title") or f"Concert ({clean_id})",
                total_duration=record.get("total_duration"),
                segment_count=record.get("segment_count", len(record["segments"])),
                segments=record["segments"],
            )

        t_start = time.perf_counter()
        logger.info(f"[/v1/process] Beginning automatic processing pipeline for '{clean_id}' [URL: {req.url}]...")

        try:
            from backend.engine.audio_downloader import download_youtube_audio
            from backend.engine.real_audio_analyzer import RealAudioICMAnalyzer

            # 1. Download & Extract YouTube Audio Stream
            logger.info(f"[/v1/process] Step 1/3: Extracting audio stream with yt-dlp...")
            wav_path, extracted_title, est_duration = download_youtube_audio(
                video_id=clean_id,
                url=req.url,
            )

            # 2. Run GPU Demucs + DSP Feature Extraction + Classification
            logger.info(f"[/v1/process] Step 2/3: Analyzing audio on RTX 3050 GPU...")
            analyzer = RealAudioICMAnalyzer()
            segments = analyzer.analyze(
                audio_source=wav_path,
                video_id=clean_id,
                track_title=extracted_title,
                force_separation=False,
                save_to_db=True,
            )

            total_elapsed = time.perf_counter() - t_start
            logger.info(
                f"[/v1/process] Step 3/3: Auto-processing successfully completed for '{clean_id}' "
                f"in {total_elapsed:.2f}s ({len(segments)} segments saved to database)"
            )

            return SegmentsResponse(
                videoId=clean_id,
                track_title=extracted_title,
                total_duration=est_duration if est_duration > 0 else (segments[-1]["end_time"] if segments else 0.0),
                segment_count=len(segments),
                segments=segments,
            )
        except Exception as err:
            logger.error(f"[/v1/process] Processing error for video '{clean_id}': {err}", exc_info=True)
            raise HTTPException(status_code=500, detail=f"Auto-processing failed: {str(err)}")
