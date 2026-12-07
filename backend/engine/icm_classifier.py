"""
ICM Classifier & Semantic Synthesizer.

Transforms 3-stem intervals (vocal, melody, percussion) and acoustic features
into full Indian Classical Music sections and overlapping ornamentation bookmarks
(Alaap, Jod, Jhala, Bandish, Taan, Meend, Tabla Solo).
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional, Tuple, Union

import numpy as np

try:
    import librosa
except ImportError:
    librosa = None

logger = logging.getLogger(__name__)


def intervals_to_timeline(intervals: List[Tuple[float, float]], total_duration: float, dt: float = 0.5) -> np.ndarray:
    """Converts a list of (start, end) intervals into a binary presence vector over time."""
    n_steps = int(np.ceil(total_duration / dt))
    timeline = np.zeros(n_steps, dtype=bool)
    for start, end in intervals:
        i_start = max(0, int(np.floor(start / dt)))
        i_end = min(n_steps, int(np.ceil(end / dt)))
        timeline[i_start:i_end] = True
    return timeline


def timeline_to_intervals(timeline: np.ndarray, dt: float = 0.5, min_dur: float = 2.0) -> List[Tuple[float, float]]:
    """Converts a binary presence vector back into continuous (start, end) intervals."""
    intervals: List[Tuple[float, float]] = []
    in_interval = False
    start_time = 0.0

    for i, active in enumerate(timeline):
        t = i * dt
        if active and not in_interval:
            in_interval = True
            start_time = t
        elif not active and in_interval:
            in_interval = False
            if (t - start_time) >= min_dur:
                intervals.append((round(start_time, 2), round(t, 2)))

    if in_interval:
        end_time = len(timeline) * dt
        if (end_time - start_time) >= min_dur:
            intervals.append((round(start_time, 2), round(end_time, 2)))

    return intervals


BANDISH_GAP_THRESHOLD = 5.0  # Gap-bridging threshold (seconds) for brief vocal pauses during accompaniment


def smooth_bandish_segments(
    intervals: List[Any],
    percussion_timeline: Optional[Union[np.ndarray, List[Tuple[float, float]]]] = None,
    dt: float = 0.5,
    gap_threshold: float = BANDISH_GAP_THRESHOLD,
    min_dur: float = 6.0,
) -> List[Any]:
    """
    Post-processing and smoothing logic for Bandish segments.
    Bridges brief vocal pauses (up to gap_threshold / 3-4 beats of tabla) between charanas
    while percussion accompaniment continues playing.
    Only ends the Bandish section if percussion stops or the vocal remains silent for longer
    than the gap threshold.
    """
    if not intervals:
        return []

    is_dict = isinstance(intervals[0], dict)
    if is_dict:
        raw_tuples = [(float(x["start_time"]), float(x["end_time"])) for x in intervals]
    else:
        raw_tuples = list(intervals)

    sorted_intervals = sorted(raw_tuples, key=lambda x: x[0])
    merged: List[Tuple[float, float]] = []

    curr_start, curr_end = sorted_intervals[0]

    for next_start, next_end in sorted_intervals[1:]:
        gap = next_start - curr_end

        if gap <= 0:
            curr_end = max(curr_end, next_end)
            continue

        if gap <= gap_threshold:
            perc_playing = True
            if percussion_timeline is not None:
                if isinstance(percussion_timeline, np.ndarray) and len(percussion_timeline) > 0:
                    i_start = max(0, int(np.floor(curr_end / dt)))
                    i_end = min(len(percussion_timeline), int(np.ceil(next_start / dt)))
                    if i_end > i_start:
                        perc_slice = percussion_timeline[i_start:i_end]
                        perc_playing = bool(np.mean(perc_slice) >= 0.5)
                elif isinstance(percussion_timeline, list):
                    gap_dur = next_start - curr_end
                    perc_overlap = 0.0
                    for p_s, p_e in percussion_timeline:
                        overlap_s = max(curr_end, p_s)
                        overlap_e = min(next_start, p_e)
                        if overlap_e > overlap_s:
                            perc_overlap += (overlap_e - overlap_s)
                    perc_playing = (perc_overlap / max(gap_dur, 1e-6)) >= 0.5

            if perc_playing:
                # Vocal paused briefly while percussion continues: DO NOT split or cut
                curr_end = max(curr_end, next_end)
                continue

        # End Bandish section if percussion stops or vocal silent > gap_threshold
        if (curr_end - curr_start) >= min_dur:
            merged.append((round(curr_start, 2), round(curr_end, 2)))
        curr_start, curr_end = next_start, next_end

    if (curr_end - curr_start) >= min_dur:
        merged.append((round(curr_start, 2), round(curr_end, 2)))

    if is_dict:
        sample_meta = intervals[0]
        return [
            {
                **sample_meta,
                "start_time": s,
                "end_time": e,
                "duration": round(e - s, 2),
            }
            for s, e in merged
        ]

    return merged


merge_bandish_segments = smooth_bandish_segments


class ICMClassifier:
    """Classifies multi-stem activation curves into canonical ICM structures."""

    def __init__(self, dt: float = 0.5):
        self.dt = dt

    def smooth_bandish_segments(
        self,
        intervals: List[Any],
        percussion_timeline: Optional[Union[np.ndarray, List[Tuple[float, float]]]] = None,
        gap_threshold: float = BANDISH_GAP_THRESHOLD,
        min_dur: float = 6.0,
    ) -> List[Any]:
        """Smooths Bandish segments by bridging short vocal pauses during accompaniment."""
        return smooth_bandish_segments(
            intervals=intervals,
            percussion_timeline=percussion_timeline,
            dt=self.dt,
            gap_threshold=gap_threshold,
            min_dur=min_dur,
        )

    merge_bandish_segments = smooth_bandish_segments

    def classify_macro_sections(
        self,
        vocal_intervals: List[Tuple[float, float]],
        melody_intervals: List[Tuple[float, float]],
        percussion_intervals: List[Tuple[float, float]],
        total_duration: float,
    ) -> List[Dict[str, Any]]:
        """
        Classifies multi-stem presence into strictly 4 canonical categories:
        1. Alap (Vocal/Lead active, Percussion absent)
        2. Bandish (Vocal lyrics/words active WITH Percussion accompaniment)
        3. Solo Percussion (Percussion active, Vocal/Lead absent)
        4. Solo Instrument (Melodic instrument solo active, Vocal & Percussion absent)
        """
        v_line = intervals_to_timeline(vocal_intervals, total_duration, self.dt)
        m_line = intervals_to_timeline(melody_intervals, total_duration, self.dt)
        p_line = intervals_to_timeline(percussion_intervals, total_duration, self.dt)

        lead_active = v_line | m_line
        has_vocals = bool(np.any(v_line))

        # First percussion onset time
        first_perc_time = total_duration
        if percussion_intervals:
            first_perc_time = min(s for s, _ in percussion_intervals)

        time_steps = np.arange(len(v_line)) * self.dt
        before_first_perc = time_steps < first_perc_time

        macro_segments: List[Dict[str, Any]] = []

        # 1. Alap: Vocal/Lead active, Percussion absent
        if has_vocals:
            alap_mask = (v_line & (~p_line)) | (before_first_perc & lead_active & (~p_line))
        else:
            alap_mask = before_first_perc & lead_active & (~p_line)

        all_alap = timeline_to_intervals(alap_mask, dt=self.dt, min_dur=6.0)
        for s, e in all_alap:
            macro_segments.append({
                "start_time": s,
                "end_time": e,
                "label": "alap",
                "confidence": 0.95,
                "type": "macro",
            })

        # 2. Bandish: Vocal lyrics/words active WITH Percussion accompaniment
        if has_vocals:
            bandish_mask = v_line & p_line
        else:
            bandish_mask = m_line & p_line

        raw_bandish = timeline_to_intervals(bandish_mask, dt=self.dt, min_dur=1.0)
        bandish_intervals = self.smooth_bandish_segments(
            raw_bandish,
            percussion_timeline=p_line,
            gap_threshold=BANDISH_GAP_THRESHOLD,
            min_dur=6.0,
        )
        for s, e in bandish_intervals:
            macro_segments.append({
                "start_time": s,
                "end_time": e,
                "label": "bandish",
                "confidence": 0.96,
                "type": "macro",
            })

        # 3. Solo Percussion: Percussion active, Vocal/Lead absent
        solo_perc_mask = p_line & (~lead_active)
        solo_perc_intervals = timeline_to_intervals(solo_perc_mask, dt=self.dt, min_dur=4.0)
        for s, e in solo_perc_intervals:
            macro_segments.append({
                "start_time": s,
                "end_time": e,
                "label": "solo_percussion",
                "confidence": 0.94,
                "type": "macro",
            })

        # 4. Solo Instrument: Melodic instrument solo active, Vocal & Percussion absent
        solo_inst_mask = m_line & (~v_line) & (~p_line) & (~alap_mask)
        solo_inst_intervals = timeline_to_intervals(solo_inst_mask, dt=self.dt, min_dur=4.0)
        for s, e in solo_inst_intervals:
            macro_segments.append({
                "start_time": s,
                "end_time": e,
                "label": "solo_instrument",
                "confidence": 0.92,
                "type": "macro",
            })

        return sorted(macro_segments, key=lambda x: x["start_time"])

    def detect_jod_and_jhala(
        self,
        melody_audio: np.ndarray,
        sr: int,
        search_intervals: List[Tuple[float, float]],
    ) -> List[Dict[str, Any]]:
        """Deprecated: only 4 canonical categories are supported."""
        return []

    def detect_overlapping_taan(
        self,
        lead_audio: np.ndarray,
        sr: int,
        search_intervals: List[Tuple[float, float]],
        note_rate_threshold: float = 5.2,
    ) -> List[Dict[str, Any]]:
        """Deprecated: only 4 canonical categories are supported."""
        return []

    def detect_overlapping_meend(
        self,
        vocal_audio: np.ndarray,
        sr: int,
        search_intervals: List[Tuple[float, float]],
        min_glide_semitones: float = 1.8,
    ) -> List[Dict[str, Any]]:
        """Deprecated: only 4 canonical categories are supported."""
        return []

    def detect_sargam(
        self,
        lead_audio: np.ndarray,
        sr: int,
        vocal_intervals: List[Tuple[float, float]],
    ) -> List[Dict[str, Any]]:
        """Deprecated: only 4 canonical categories are supported."""
        return []

