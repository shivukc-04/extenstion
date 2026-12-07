"""
Real Audio Analyzer - Ingests actual audio files (.mp3, .wav, etc.) or separated stems,
computes full 7-8 canonical ICM bookmarks (Alaap, Bandish, Tabla Solo),
and saves them directly to the persistent SQLite database.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd

# Ensure backend modules can be imported
sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

try:
    import librosa
except ImportError:
    librosa = None

from backend.database.db import save_video_segments
from backend.engine.icm_classifier import ICMClassifier, intervals_to_timeline, timeline_to_intervals
from backend.engine.stem_processor import StemProcessor
from backend.engine.tempo_jump_detector import detect_2x_tempo_jumps
from backend.scripts.ingest_and_clean import clean_segments

logging.basicConfig(level=logging.INFO, format="[%(levelname)s] %(message)s")
logger = logging.getLogger(__name__)


class RealAudioICMAnalyzer:
    """End-to-end analyzer computing genuine ICM segments from audio files or separated stems."""

    def __init__(self, sample_rate: int = 16000):
        self.sr = sample_rate
        self.processor = StemProcessor(sample_rate=self.sr)
        self.classifier = ICMClassifier(dt=0.5)

    def analyze(
        self,
        audio_source: str | Path,
        video_id: Optional[str] = None,
        track_title: Optional[str] = None,
        output_stems_dir: Optional[str | Path] = None,
        force_separation: bool = False,
        save_to_db: bool = True,
    ) -> List[Dict[str, Any]]:
        """
        Main entry point: Analyzes a given audio file or stems directory.
        1. Ingests or separates audio stems (vocals.wav, drums.wav, other.wav).
        2. Computes baseline physical/energy intervals.
        3. Identifies macro structures (Alaap, Jod, Jhala, Bandish, Tabla Solo).
        4. Detects micro overlapping ornaments (Taan, Meend, Sargam).
        5. Cleans and reconciles segments according to canonical ICM taxonomy.
        6. Persists to SQLite database.
        """
        if librosa is None:
            raise ImportError("librosa is required for RealAudioICMAnalyzer. Please run in an environment with librosa installed.")

        source_path = Path(audio_source).resolve()
        if not source_path.exists():
            raise FileNotFoundError(f"Audio source does not exist: {source_path}")

        t_pipeline_start = time.perf_counter()

        # Derive video_id and track_title if not provided
        derived_id = video_id if video_id and video_id.strip() else source_path.stem
        derived_title = track_title if track_title and track_title.strip() else f"ICM Performance ({source_path.stem})"

        logger.info(f"[{time.strftime('%X')}] Starting ICM Bookmark Analysis for: '{source_path.name}' [ID: {derived_id}]")

        # 1. Acquire separated stems (handles both raw audio and pre-separated stems)
        stem_dict = self.processor.separate_audio_stems(
            audio_path=source_path,
            output_dir=output_stems_dir,
            force=force_separation,
        )

        vocal_path = stem_dict["vocals"]
        drum_path = stem_dict["drums"]
        other_path = stem_dict.get("other", vocal_path)

        logger.info(f"Loading stem waveforms: Vocals: {vocal_path.name}, Drums: {drum_path.name}")
        y_vocal, _ = librosa.load(str(vocal_path), sr=self.sr, mono=True)
        y_drum, _ = librosa.load(str(drum_path), sr=self.sr, mono=True)
        y_other, _ = librosa.load(str(other_path), sr=self.sr, mono=True) if other_path.exists() else (np.zeros_like(y_vocal), self.sr)

        total_duration = float(len(y_vocal) / self.sr)
        logger.info(f"Total track duration: {total_duration:.2f} seconds ({total_duration/60.0:.2f} mins)")

        # 2. Extract baseline presence intervals
        t_feat_start = time.perf_counter()
        logger.info(f"[{time.strftime('%X')}] Extracting physical vocal, melody, and percussion intervals...")
        vocal_intervals = self.processor.extract_vocal_intervals(vocal_path)
        melody_intervals = self.processor.extract_melody_intervals(other_path) if other_path.exists() else []
        percussion_intervals = self.processor.extract_percussion_intervals(drum_path)

        logger.info(
            f"Detected baseline active blocks: "
            f"Vocal: {len(vocal_intervals)}, Melody: {len(melody_intervals)}, Percussion: {len(percussion_intervals)}"
        )

        # -------------------------------------------------------------
        # 3. CLASSIFY 4 CANONICAL SECTIONS
        # (Alap, Bandish, Solo Percussion, Solo Instrument)
        # -------------------------------------------------------------
        logger.info("Classifying 4 canonical sections (Alap, Bandish, Solo Percussion, Solo Instrument)...")
        raw_bookmarks = self.classifier.classify_macro_sections(
            vocal_intervals=vocal_intervals,
            melody_intervals=melody_intervals,
            percussion_intervals=percussion_intervals,
            total_duration=total_duration,
        )

        logger.info("Detecting sustained 2x percussion tempo jumps...")
        tempo_jumps = detect_2x_tempo_jumps(
            drums_path=drum_path,
            percussion_csv_path=None,
            active_intervals=percussion_intervals,
        )
        for _, jump in tempo_jumps.iterrows():
            baseline_bpm = float(jump["Baseline_BPM"])
            new_bpm = float(jump["New_BPM"])
            ratio = new_bpm / baseline_bpm
            raw_bookmarks.append({
                "start_time": float(jump["Start"]),
                "end_time": float(jump["End"]),
                "label": "tempo_jump",
                "confidence": 0.9,
                "description": (
                    f"Sustained percussion tempo increase from {baseline_bpm:.0f} BPM "
                    f"to {new_bpm:.0f} BPM ({ratio:.2f}x)."
                ),
                "type": "micro",
            })

        feat_elapsed = time.perf_counter() - t_feat_start
        logger.info(
            f"[{time.strftime('%X')}] Section classification completed in {feat_elapsed:.2f}s "
            f"({len(raw_bookmarks)} raw intervals detected)"
        )

        # -------------------------------------------------------------
        # 8. CLEAN & RECONCILE INTERVALS
        # -------------------------------------------------------------
        logger.info(f"Total raw candidate intervals extracted: {len(raw_bookmarks)}. Cleaning and reconciling...")
        df_raw = pd.DataFrame(raw_bookmarks)
        cleaned_segments = clean_segments(df_raw, min_confidence=0.70, micro_gap_duration=3.0)

        # -------------------------------------------------------------
        # 9. PERSIST TO DATABASE
        # -------------------------------------------------------------
        if save_to_db:
            save_video_segments(
                video_id=derived_id,
                segments=cleaned_segments,
                track_title=derived_title,
                total_duration=total_duration,
            )
            logger.info(f"[SUCCESS] Saved {len(cleaned_segments)} REAL ML bookmarks for '{derived_id}' to SQLite database!")

        total_elapsed = time.perf_counter() - t_pipeline_start
        logger.info(
            f"[{time.strftime('%X')}] Full ICM pipeline finished for '{derived_id}' in {total_elapsed:.2f}s "
            f"({len(cleaned_segments)} finalized segments)"
        )

        return cleaned_segments

    def analyze_stems_directory(
        self,
        stems_dir: str | Path,
        video_id: str = "sample_video",
        track_title: str = "ICM Performance",
    ) -> List[Dict[str, Any]]:
        """Backwards-compatible alias for pre-separated stems directory."""
        return self.analyze(
            audio_source=stems_dir,
            video_id=video_id,
            track_title=track_title,
            save_to_db=True,
        )


def main():
    parser = argparse.ArgumentParser(
        description="Indian Classical Music Bookmark Engine - Analyzes given audio or stems and generates canonical bookmarks"
    )
    parser.add_argument("audio_source", type=str, help="Path to audio file (.mp3, .wav, etc.) or stems directory")
    parser.add_argument("--video-id", type=str, default=None, help="Identifier / YouTube Video ID to associate")
    parser.add_argument("--title", type=str, default=None, help="Performance track title")
    parser.add_argument("--output-stems", type=str, default=None, help="Directory to cache separated stems")
    parser.add_argument("--force-separation", action="store_true", help="Force re-separation with Demucs")
    parser.add_argument("--no-db", action="store_true", help="Do not save results to SQLite database")
    parser.add_argument("--json-out", type=str, default=None, help="Write bookmarks to JSON file")

    args = parser.parse_args()

    analyzer = RealAudioICMAnalyzer()
    segments = analyzer.analyze(
        audio_source=args.audio_source,
        video_id=args.video_id,
        track_title=args.title,
        output_stems_dir=args.output_stems,
        force_separation=args.force_separation,
        save_to_db=not args.no_db,
    )

    json_str = json.dumps(segments, indent=2)
    if args.json_out:
        with open(args.json_out, "w", encoding="utf-8") as f:
            f.write(json_str)
        logger.info(f"Wrote {len(segments)} segments to: {args.json_out}")
    else:
        print("\n=== Extracted Bookmarks ===")
        print(json_str)


if __name__ == "__main__":
    main()
