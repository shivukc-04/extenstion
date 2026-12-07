"""
Standalone 2x Tabla Tempo Jump Detector for Indian Classical Music (ICM).

Detects genuine 2x tempo transitions (e.g., Vilambit/Bada Khyal to Drut/Chota Khyal)
from an isolated percussion stem (drums.wav) guided by active percussion intervals.
Filters out rapid stroke variations ('tirakita', 'takita', tihais) using a rolling median
and enforces the Sustained Laya Rule (continuous elevation for at least 12-15s).
"""

from __future__ import annotations

import csv
import logging
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Union

import numpy as np
import pandas as pd

try:
    import librosa
except ImportError:
    librosa = None

logging.basicConfig(level=logging.INFO, format="[%(levelname)s] %(message)s")
logger = logging.getLogger(__name__)


def load_active_intervals(percussion_csv_path: Union[str, Path]) -> List[Tuple[float, float]]:
    """
    Parses active drum interval timestamps from percussion.csv.
    Supports flexible column naming (e.g. start_time/end_time, start/end).
    Merges overlapping or adjacent active intervals.
    """
    csv_file = Path(percussion_csv_path)
    if not csv_file.exists():
        raise FileNotFoundError(f"Percussion CSV not found: {csv_file}")

    df = pd.read_csv(csv_file)
    if df.empty:
        return []

    # Normalize column names to lowercase and stripped
    col_map = {c: str(c).strip().lower() for c in df.columns}
    df = df.rename(columns=col_map)

    # Detect start and end columns
    start_candidates = ["start_time", "start", "start_s", "start_sec", "s"]
    end_candidates = ["end_time", "end", "end_s", "end_sec", "e"]

    start_col = next((c for c in start_candidates if c in df.columns), None)
    end_col = next((c for c in end_candidates if c in df.columns), None)

    if not start_col or not end_col:
        num_cols = df.select_dtypes(include=[np.number]).columns.tolist()
        if len(num_cols) >= 2:
            start_col, end_col = num_cols[0], num_cols[1]
        else:
            start_col, end_col = df.columns[0], df.columns[1]

    df[start_col] = pd.to_numeric(df[start_col], errors="coerce")
    df[end_col] = pd.to_numeric(df[end_col], errors="coerce")
    valid_df = df.dropna(subset=[start_col, end_col])
    valid_df = valid_df[valid_df[end_col] > valid_df[start_col]].sort_values(by=start_col)

    if valid_df.empty:
        return []

    # Merge overlapping or close active blocks (< 0.5s gap)
    raw_intervals = [(float(r[start_col]), float(r[end_col])) for _, r in valid_df.iterrows()]
    merged: List[Tuple[float, float]] = []
    curr_s, curr_e = raw_intervals[0]

    for next_s, next_e in raw_intervals[1:]:
        if next_s - curr_e <= 0.5:
            curr_e = max(curr_e, next_e)
        else:
            merged.append((round(curr_s, 2), round(curr_e, 2)))
            curr_s, curr_e = next_s, next_e
    merged.append((round(curr_s, 2), round(curr_e, 2)))

    return merged


def load_drums_audio(drums_path: Union[str, Path], sr: int = 22050) -> Tuple[np.ndarray, int]:
    """Loads drums.wav as a mono float32 waveform."""
    wav_path = Path(drums_path)
    if not wav_path.exists():
        raise FileNotFoundError(f"Drums audio file not found: {wav_path}")

    if librosa is not None:
        y, sample_rate = librosa.load(str(wav_path), sr=sr, mono=True)
        return y, sample_rate

    # Fallback loader using scipy / wavfile if librosa is not installed
    from scipy.io import wavfile
    orig_sr, data = wavfile.read(str(wav_path))
    if data.ndim > 1:
        data = np.mean(data, axis=1)
    if np.issubdtype(data.dtype, np.integer):
        max_val = float(np.iinfo(data.dtype).max)
        data = data.astype(np.float32) / max_val
    else:
        data = data.astype(np.float32)
    return data, orig_sr


def _estimate_window_bpm(
    y_win: np.ndarray,
    sr: int,
    hop_length: int = 512,
    min_bpm: float = 30.0,
    max_bpm: float = 300.0,
) -> float:
    """Estimates local BPM from a short audio window."""
    if librosa is not None:
        try:
            o_env = librosa.onset.onset_strength(y=y_win, sr=sr, hop_length=hop_length)
            tempo_fn = getattr(librosa.feature, "tempo", None) or getattr(librosa.beat, "tempo", None)
            if tempo_fn is not None:
                tempo = tempo_fn(
                    onset_envelope=o_env,
                    sr=sr,
                    hop_length=hop_length,
                    start_bpm=60.0,
                    aggregate=np.median,
                )
                bpm = float(tempo[0]) if hasattr(tempo, "__len__") else float(tempo)
                if min_bpm <= bpm <= max_bpm:
                    return bpm
        except Exception:
            pass

    # NumPy / SciPy autocorrelation fallback
    try:
        frame_len = int(sr * 0.04)
        hop = int(sr * 0.02)
        n_frames = max(1, (len(y_win) - frame_len) // hop)
        energies = np.array([
            np.sum(y_win[i * hop : i * hop + frame_len] ** 2)
            for i in range(n_frames)
        ])
        diff = np.maximum(0.0, np.diff(energies))
        if len(diff) < 4 or np.all(diff == 0):
            return 60.0

        norm = diff - np.mean(diff)
        ac = np.correlate(norm, norm, mode="full")[len(diff) - 1 :]
        fps = sr / float(hop)
        min_lag = max(1, int(round(fps * 60.0 / max_bpm)))
        max_lag = min(len(ac) - 1, int(round(fps * 60.0 / min_bpm)))

        if min_lag < max_lag:
            best_lag = min_lag + int(np.argmax(ac[min_lag : max_lag + 1]))
            return float(fps * 60.0 / best_lag)
    except Exception:
        pass

    return 60.0


def compute_tempo_envelope(
    y: np.ndarray,
    sr: int,
    active_intervals: List[Tuple[float, float]],
    window_sec: float = 8.0,
    hop_sec: float = 1.0,
) -> Tuple[np.ndarray, np.ndarray]:
    """
    Computes a sliding-window BPM curve strictly within active percussive sections.
    Returns (timestamps_sec, raw_bpms).
    """
    times: List[float] = []
    bpms: List[float] = []

    for seg_start, seg_end in active_intervals:
        seg_dur = seg_end - seg_start
        if seg_dur < 4.0:
            continue

        # Adjust window for shorter intervals if necessary
        effective_win = min(window_sec, seg_dur)

        t_curr = seg_start
        while t_curr + effective_win <= seg_end + 1e-4:
            i_start = int(round(t_curr * sr))
            i_end = int(round((t_curr + effective_win) * sr))
            y_win = y[i_start:i_end]

            if len(y_win) >= int(sr * 2.0):
                bpm = _estimate_window_bpm(y_win, sr)
                center_t = round(t_curr + (effective_win / 2.0), 2)
                times.append(center_t)
                bpms.append(round(bpm, 2))

            t_curr += hop_sec

    if not times:
        return np.array([]), np.array([])

    return np.array(times), np.array(bpms)


def smooth_tempo_curve(
    bpms: np.ndarray,
    hop_sec: float = 1.0,
    median_filter_sec: float = 17.0,
) -> np.ndarray:
    """
    Applies a 15-20 second rolling median filter to suppress transient stroke
    variations ('tirakita', 'takita', tihais/mukhas).
    """
    if len(bpms) == 0:
        return bpms

    win_size = int(round(median_filter_sec / hop_sec))
    if win_size % 2 == 0:
        win_size += 1
    win_size = max(3, win_size)

    smooth = pd.Series(bpms).rolling(window=win_size, center=True, min_periods=1).median().values
    return smooth


def detect_2x_tempo_jumps(
    drums_path: Union[str, Path],
    percussion_csv_path: Optional[Union[str, Path]],
    output_csv_path: Optional[Union[str, Path]] = None,
    sr: int = 22050,
    window_sec: float = 8.0,
    hop_sec: float = 1.0,
    median_filter_sec: float = 17.0,
    min_sustained_sec: float = 12.0,
    min_ratio: float = 1.8,
    max_ratio: float = 2.2,
    baseline_lookback_sec: float = 30.0,
    active_intervals: Optional[List[Tuple[float, float]]] = None,
) -> pd.DataFrame:
    """
    Main detection function for 2x Tabla tempo transitions.

    Requirements:
    1. Uses supplied active intervals or percussion.csv to process active drum sections.
    2. Computes sliding-window tempo/BPM envelope across active percussive sections.
    3. Applies a 15-20s rolling median filter to eliminate stroke bursts ('tirakita', tihais).
    4. Enforces the Sustained Laya Rule: marks a 2x jump (~1.8x to 2.2x) only if sustained >= 12-15s.
    5. Exports detected jump timestamps (Start, End, Baseline_BPM, New_BPM) to CSV.
    """
    # 1. Parse active percussion intervals
    if active_intervals is None:
        if percussion_csv_path is None:
            raise ValueError("Provide either active_intervals or a percussion CSV path.")
        logger.info(f"Loading active percussion intervals from: {percussion_csv_path}")
        active_intervals = load_active_intervals(percussion_csv_path)
    if not active_intervals:
        logger.warning("No active percussion intervals found.")
        empty_df = pd.DataFrame(columns=["Start", "End", "Baseline_BPM", "New_BPM"])
        if output_csv_path:
            empty_df.to_csv(output_csv_path, index=False)
        return empty_df

    # 2. Load audio and compute sliding-window tempo
    logger.info(f"Loading drums audio stem from: {drums_path}")
    y, sample_rate = load_drums_audio(drums_path, sr=sr)

    logger.info(f"Computing sliding-window BPM envelope (window={window_sec}s, hop={hop_sec}s)...")
    times, raw_bpms = compute_tempo_envelope(
        y, sample_rate, active_intervals, window_sec=window_sec, hop_sec=hop_sec
    )

    if len(times) == 0:
        logger.warning("Insufficient audio data to compute tempo envelope.")
        empty_df = pd.DataFrame(columns=["Start", "End", "Baseline_BPM", "New_BPM"])
        if output_csv_path:
            empty_df.to_csv(output_csv_path, index=False)
        return empty_df

    # 3. Apply 15-20s rolling median filter
    logger.info(f"Applying {median_filter_sec}s rolling median filter to suppress transient strokes...")
    smooth_bpms = smooth_tempo_curve(raw_bpms, hop_sec=hop_sec, median_filter_sec=median_filter_sec)

    # 4. Enforce Sustained Laya Rule to detect 2x tempo transitions
    logger.info(
        f"Evaluating Sustained Laya Rule (ratio={min_ratio}x-{max_ratio}x, "
        f"min_duration={min_sustained_sec}s)..."
    )
    detected_jumps: List[Dict[str, Any]] = []
    n = len(times)
    i = 0

    while i < n:
        t_curr = times[i]
        t_base_start = t_curr - baseline_lookback_sec
        t_base_end = t_curr - 3.0  # Buffer before transition onset

        # Extract pre-jump baseline within current active section
        base_indices = [
            k for k in range(i)
            if t_base_start <= times[k] <= t_base_end
        ]

        # Require at least 5s of pre-jump baseline history
        if len(base_indices) < int(5.0 / hop_sec):
            i += 1
            continue

        baseline_bpm = float(np.median(smooth_bpms[base_indices]))
        if baseline_bpm <= 0:
            i += 1
            continue

        # Check if tempo at index i marks the onset of a 2x jump
        curr_ratio = smooth_bpms[i] / baseline_bpm
        if curr_ratio >= min_ratio:
            # Check how long the higher BPM stays continuously elevated
            j = i
            while j < n:
                if j > i and (times[j] - times[j - 1]) > (2.5 * hop_sec):
                    # Drum section ended or broke
                    break
                if smooth_bpms[j] < (min_ratio * baseline_bpm):
                    # Elevated tempo dropped below threshold
                    break
                j += 1

            sustained_dur = times[j - 1] - times[i]
            elevated_bpms = smooth_bpms[i:j]
            new_bpm = float(np.median(elevated_bpms))
            jump_ratio = new_bpm / baseline_bpm

            if sustained_dur >= min_sustained_sec and min_ratio <= jump_ratio <= max_ratio:
                jump_event = {
                    "Start": round(float(times[i]), 2),
                    "End": round(float(times[j - 1]), 2),
                    "Baseline_BPM": round(baseline_bpm, 1),
                    "New_BPM": round(new_bpm, 1),
                }
                detected_jumps.append(jump_event)
                logger.info(
                    f"[DETECTED 2X JUMP] {jump_event['Start']}s -> {jump_event['End']}s: "
                    f"{jump_event['Baseline_BPM']} BPM -> {jump_event['New_BPM']} BPM "
                    f"(Ratio: {jump_ratio:.2f}x, Duration: {sustained_dur:.1f}s)"
                )
                # Skip forward past this detected sustained movement
                i = j
                continue

        i += 1

    # 5. Format results and export to CSV
    df_jumps = pd.DataFrame(detected_jumps, columns=["Start", "End", "Baseline_BPM", "New_BPM"])

    if output_csv_path:
        out_p = Path(output_csv_path)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        df_jumps.to_csv(out_p, index=False)
        logger.info(f"Exported {len(df_jumps)} 2x tempo jump event(s) to: {out_p}")

    return df_jumps


# Convenience alias
detect_tempo_jumps = detect_2x_tempo_jumps


def main():
    import argparse

    parser = argparse.ArgumentParser(
        description="Detect 2x Tabla tempo jumps (Vilambit to Drut) from isolated drums.wav and percussion.csv"
    )
    parser.add_argument("drums_wav", type=str, help="Path to drums.wav audio stem")
    parser.add_argument("percussion_csv", type=str, help="Path to percussion.csv with active intervals")
    parser.add_argument("--output", "-o", type=str, default="tempo_jumps.csv", help="Output CSV path")
    parser.add_argument("--window", type=float, default=8.0, help="Sliding window duration in seconds")
    parser.add_argument("--hop", type=float, default=1.0, help="Window hop size in seconds")
    parser.add_argument("--filter-sec", type=float, default=17.0, help="Rolling median filter duration in seconds")
    parser.add_argument("--min-sustained", type=float, default=12.0, help="Minimum sustained elevated duration")

    args = parser.parse_args()

    results = detect_2x_tempo_jumps(
        drums_path=args.drums_wav,
        percussion_csv_path=args.percussion_csv,
        output_csv_path=args.output,
        window_sec=args.window,
        hop_sec=args.hop,
        median_filter_sec=args.filter_sec,
        min_sustained_sec=args.min_sustained,
    )

    print("\n=== Detected 2x Tempo Jumps ===")
    if results.empty:
        print("No 2x tempo jumps detected.")
    else:
        print(results.to_string(index=False))


if __name__ == "__main__":
    main()
