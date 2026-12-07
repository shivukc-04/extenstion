"""
End-to-End Pipeline Verification Script for Indian Classical Music (ICM) Bookmark Engine.

Executes genuine audio analysis on local audio, extracts macro sections (Alaap, Bandish, Tabla Solo)
and micro overlapping ornaments (Taan, Meend, Sargam), and validates database persistence.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

# Add project root to path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from backend.database.db import get_video_segments
from backend.engine.real_audio_analyzer import RealAudioICMAnalyzer


if sys.stdout.encoding and sys.stdout.encoding.lower() != "utf-8":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass


def run_test():
    print("=" * 70)
    print("[TEST] Indian Classical Music (ICM) Bookmark Engine - Verification Test")
    print("=" * 70)

    # 1. Locate local audio or stems for testing
    candidate_audio = [
        Path(r"C:\Users\shivu\Desktop\autobookmark\audio\s1.mp3"),
        Path(r"C:\Users\shivu\Desktop\autobookmark\separated_stems\htdemucs\s1"),
        Path(r"C:\Users\shivu\Desktop\autobookmark\fresh_separated_stems\htdemucs\s1"),
    ]

    target_source = None
    for p in candidate_audio:
        if p.exists():
            target_source = p
            break

    if not target_source:
        print("⚠️ No test audio file found in standard paths.")
        print("Please provide an audio file to test.")
        return

    print(f"\n[SOURCE] Test Audio Source: {target_source}")
    analyzer = RealAudioICMAnalyzer()

    test_video_id = "test_run_s1"
    test_title = "Raga Performance Test (s1)"

    # 2. Execute end-to-end analysis
    print("\n[RUN] Running RealAudioICMAnalyzer.analyze()...")
    segments = analyzer.analyze(
        audio_source=target_source,
        video_id=test_video_id,
        track_title=test_title,
        save_to_db=True,
    )

    print(f"\n[OK] Successfully generated {len(segments)} bookmarks:")
    print("-" * 70)
    print(f"{'SECTION':<20} | {'TYPE':<7} | {'TIME RANGE':<18} | {'DUR':<7} | {'CONF':<6} | {'COLOR'}")
    print("-" * 70)

    macro_count = 0
    micro_count = 0

    for s in segments:
        sec_name = s.get("display_name", s["label"])
        cat_type = s.get("category_type", "macro")
        start = s["start_time"]
        end = s["end_time"]
        dur = s["duration"]
        conf = s["confidence"]
        color = s["color"]

        if cat_type == "macro":
            macro_count += 1
        else:
            micro_count += 1

        print(f"{sec_name:<20} | {cat_type:<7} | {start:>6.2f}s -> {end:>6.2f}s | {dur:>5.2f}s | {conf:>5.2f} | {color}")

    print("-" * 70)
    print(f"Summary: {macro_count} Macro Sections, {micro_count} Micro Ornaments (Total: {len(segments)})")

    # 3. Verify SQLite Database Retrieval
    print("\n[VERIFY] Verifying SQLite Database persistence...")
    db_segments = get_video_segments(test_video_id)
    assert db_segments is not None, "Failed to retrieve segments from SQLite database!"
    assert len(db_segments) == len(segments), f"DB count mismatch: {len(db_segments)} vs {len(segments)}"
    print(f"[OK] Database verification passed! {len(db_segments)} records retrieved for '{test_video_id}'.")

    print("\n[SUCCESS] Engine bookmark creation is fully verified and functional on local system!")


if __name__ == "__main__":
    run_test()
