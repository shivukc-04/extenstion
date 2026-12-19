"""
SQLite Database Layer for Storing and Serving Real ICM Segments.
"""

import json
import os
import sqlite3
from pathlib import Path
from typing import Any, Dict, List, Optional

_default_db_path = Path(__file__).resolve().parent / "segments.db"
DB_PATH = Path(os.getenv("DB_PATH", str(_default_db_path))).expanduser().resolve()
ANALYSIS_VERSION = 2


def get_db_connection() -> sqlite3.Connection:
    conn = sqlite3.connect(str(DB_PATH))
    conn.row_factory = sqlite3.Row
    return conn


def init_db() -> None:
    """Initializes the database schema."""
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    with get_db_connection() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS video_segments (
                video_id TEXT PRIMARY KEY,
                track_title TEXT,
                total_duration REAL,
                segment_count INTEGER,
                segments_json TEXT NOT NULL,
                analysis_version INTEGER NOT NULL DEFAULT 1,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        columns = {
            row["name"]
            for row in conn.execute("PRAGMA table_info(video_segments)").fetchall()
        }
        if "analysis_version" not in columns:
            conn.execute(
                "ALTER TABLE video_segments ADD COLUMN analysis_version INTEGER NOT NULL DEFAULT 1"
            )
        conn.commit()


def save_video_segments(
    video_id: str,
    segments: List[Dict[str, Any]],
    track_title: str = "",
    total_duration: float = 0.0,
) -> None:
    """Stores or updates real analyzed segments for a video ID."""
    init_db()
    with get_db_connection() as conn:
        conn.execute(
            """
            INSERT INTO video_segments (
                video_id, track_title, total_duration, segment_count, segments_json, analysis_version
            )
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(video_id) DO UPDATE SET
                track_title = excluded.track_title,
                total_duration = excluded.total_duration,
                segment_count = excluded.segment_count,
                segments_json = excluded.segments_json,
                analysis_version = excluded.analysis_version,
                created_at = CURRENT_TIMESTAMP
            """,
            (video_id, track_title, total_duration, len(segments), json.dumps(segments), ANALYSIS_VERSION),
        )
        conn.commit()


def get_video_segments(video_id: str) -> Optional[List[Dict[str, Any]]]:
    """Retrieves real analyzed segments for a video ID."""
    init_db()
    with get_db_connection() as conn:
        cursor = conn.execute(
            "SELECT segments_json FROM video_segments WHERE video_id = ?",
            (video_id,),
        )
        row = cursor.fetchone()
        if row:
            return json.loads(row["segments_json"])
    return None


def get_video_record(video_id: str) -> Optional[Dict[str, Any]]:
    """Retrieves full database record (metadata + segments) for a specific video ID."""
    init_db()
    with get_db_connection() as conn:
        cursor = conn.execute(
            "SELECT video_id, track_title, total_duration, segment_count, segments_json, analysis_version, created_at FROM video_segments WHERE video_id = ?",
            (video_id,),
        )
        row = cursor.fetchone()
        if row:
            record = dict(row)
            record["segments"] = json.loads(record["segments_json"])
            return record
    return None


def list_all_analyzed_videos() -> List[Dict[str, Any]]:
    """Returns metadata for all analyzed videos in the database."""
    init_db()
    with get_db_connection() as conn:
        cursor = conn.execute(
            "SELECT video_id, track_title, total_duration, segment_count, created_at FROM video_segments"
        )
        return [dict(row) for row in cursor.fetchall()]
