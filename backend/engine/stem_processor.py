"""
Stem Processor - Ingests and processes audio stems using the winning algorithms
discovered in autobookmark (Demucs HTDemucs + Librosa Physical Onsets).
"""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
import time
from pathlib import Path
from typing import Dict, List, Optional, Tuple, Union

import numpy as np

# Lazy import librosa and soundfile to avoid heavy load if only importing types
try:
    import librosa
except ImportError:
    librosa = None

try:
    import soundfile as sf
except ImportError:
    sf = None

logger = logging.getLogger(__name__)

# Winning parameters determined from experimental validation (F1: 0.9510)
VOCAL_THRESHOLD_DB = 35.0      # Exact threshold from source_sep_basicplus.ipynb
MELODY_THRESHOLD_DB = 35.0     # Tuned threshold for instrumental/other stem
PERCUSSION_STRICT_HPSS = 2.0   # Strict HPSS margin from seperate_p.ipynb
PERCUSSION_MERGE_GAP = 0.75    # Merge gap threshold for discrete hits (seconds)
PERCUSSION_MIN_BLOCK = 0.5     # Junk block filter cutoff (seconds)


def merge_intervals(intervals: List[Tuple[float, float]], gap_threshold: float) -> List[Tuple[float, float]]:
    """Merges discrete onset blocks within gap_threshold into continuous intervals."""
    if not intervals:
        return []
    sorted_int = sorted(intervals, key=lambda x: x[0])
    merged: List[Tuple[float, float]] = []
    current_start, current_end = sorted_int[0]

    for next_start, next_end in sorted_int[1:]:
        if next_start - current_end <= gap_threshold:
            current_end = max(current_end, next_end)
        else:
            merged.append((round(current_start, 2), round(current_end, 2)))
            current_start, current_end = next_start, next_end
    merged.append((round(current_start, 2), round(current_end, 2)))
    return merged


class StemProcessor:
    """Processes audio and separated stems into baseline presence intervals."""

    def __init__(self, sample_rate: int = 16000):
        self.sr = sample_rate

    def separate_audio_stems(
        self,
        audio_path: str | Path,
        output_dir: Optional[str | Path] = None,
        force: bool = False,
    ) -> Dict[str, Path]:
        """
        Takes a given audio file (e.g. .mp3, .wav) or directory of stems.
        Separates into 4 stems (vocals.wav, drums.wav, other.wav, bass.wav) using Demucs
        with GPU acceleration, caching results for instant reuse.
        Falls back to tuned HPSS signal separation if Demucs is not installed.
        """
        p = Path(audio_path).resolve()

        # If already a directory with vocals.wav and drums.wav
        if p.is_dir():
            vocal_path = p / "vocals.wav"
            drum_path = p / "drums.wav"
            other_path = p / "other.wav"
            bass_path = p / "bass.wav"
            if vocal_path.exists() and drum_path.exists():
                logger.info(f"Using existing stem directory: {p}")
                return {
                    "vocals": vocal_path,
                    "drums": drum_path,
                    "other": other_path if other_path.exists() else vocal_path,
                    "bass": bass_path if bass_path.exists() else drum_path,
                }
            raise FileNotFoundError(f"Directory {p} does not contain vocals.wav and drums.wav")

        if not p.is_file():
            raise FileNotFoundError(f"Audio file not found: {p}")

        track_stem = p.stem

        # Default destination folder in workspace backend/stems
        default_workspace_stems = Path(__file__).resolve().parent.parent / "stems"
        target_dir = Path(output_dir).resolve() if output_dir else default_workspace_stems

        # Check existing cached stems in various standard locations
        candidate_dirs = [
            target_dir / "htdemucs" / track_stem,
            target_dir / track_stem,
            default_workspace_stems / "htdemucs" / track_stem,
            default_workspace_stems / track_stem,
            Path(r"C:\Users\shivu\Desktop\autobookmark\fresh_separated_stems\htdemucs") / track_stem,
            Path(r"C:\Users\shivu\Desktop\autobookmark\separated_stems\htdemucs") / track_stem,
        ]

        if not force:
            for c_dir in candidate_dirs:
                v_f = c_dir / "vocals.wav"
                d_f = c_dir / "drums.wav"
                if v_f.exists() and d_f.exists():
                    o_f = c_dir / "other.wav"
                    b_f = c_dir / "bass.wav"
                    logger.info(f"Found cached separated stems for '{track_stem}' at: {c_dir}")
                    return {
                        "vocals": v_f,
                        "drums": d_f,
                        "other": o_f if o_f.exists() else v_f,
                        "bass": b_f if b_f.exists() else d_f,
                    }

        # Stems do not exist yet; invoke Demucs on the given audio
        target_stem_dir = target_dir / "htdemucs" / track_stem
        target_stem_dir.mkdir(parents=True, exist_ok=True)

        t_sep_start = time.perf_counter()

        # Check for demucs executable
        demucs_bin = shutil.which("demucs")
        if not demucs_bin:
            known_demucs_path = Path(r"C:\Users\shivu\Desktop\autobookmark\audio_env\Scripts\demucs.exe")
            if known_demucs_path.exists():
                demucs_bin = str(known_demucs_path)

        # Detect CUDA capability and GPU device name
        device = "cpu"
        device_label = "CPU"
        try:
            import torch
            if torch.cuda.is_available():
                device = "cuda"
                gpu_name = torch.cuda.get_device_name(0)
                device_label = f"CUDA (GPU: {gpu_name})"
        except Exception:
            pass

        logger.info(
            f"[{time.strftime('%X')}] Starting stem separation for '{p.name}' using {device_label}..."
        )

        separated_ok = False

        def _execute_demucs(dev: str) -> bool:
            # 1. Try running via demucs Python module
            try:
                import torch
                import demucs.separate
                logger.info(f"Running Demucs on {dev.upper()} via demucs.separate.main...")
                demucs.separate.main(["-n", "htdemucs", "-d", dev, str(p), "-o", str(target_dir)])
                return True
            except (torch.cuda.OutOfMemoryError, RuntimeError) as oom_err:
                err_text = str(oom_err).lower()
                if isinstance(oom_err, torch.cuda.OutOfMemoryError) or "out of memory" in err_text:
                    try:
                        import torch
                        torch.cuda.empty_cache()
                    except Exception:
                        pass
                    raise torch.cuda.OutOfMemoryError(f"CUDA OutOfMemory: {oom_err}") from oom_err
                raise
            except Exception as direct_err:
                # 2. If Python runtime invocation hit general error, try demucs CLI executable
                if demucs_bin:
                    logger.info(f"Running Demucs CLI on {dev.upper()}: {demucs_bin}...")
                    cmd = [demucs_bin, "-n", "htdemucs", "-d", dev, str(p), "-o", str(target_dir)]
                    res = subprocess.run(cmd, capture_output=True, text=True)
                    if res.returncode == 0:
                        return True
                    stderr_lower = res.stderr.lower() if res.stderr else ""
                    if "out of memory" in stderr_lower or "outofmemoryerror" in stderr_lower:
                        raise torch.cuda.OutOfMemoryError(f"Demucs CLI CUDA OOM: {res.stderr}")
                    logger.warning(f"Demucs CLI failed: {res.stderr}")
                else:
                    logger.warning(f"Demucs module failed: {direct_err}")
                return False

        if device == "cuda":
            try:
                separated_ok = _execute_demucs("cuda")
            except (torch.cuda.OutOfMemoryError, RuntimeError) as oom:
                logger.warning(
                    f"[CUDA OOM] VRAM exceeded on {device_label}! Error: {oom}. "
                    f"Falling back gracefully to CPU Demucs separation..."
                )
                try:
                    separated_ok = _execute_demucs("cpu")
                except Exception as cpu_err:
                    logger.error(f"CPU Demucs separation also failed: {cpu_err}")
            except Exception as general_err:
                logger.warning(f"Demucs CUDA run encountered error: {general_err}. Attempting CPU fallback...")
                try:
                    separated_ok = _execute_demucs("cpu")
                except Exception as cpu_err:
                    logger.error(f"CPU Demucs separation failed: {cpu_err}")
        else:
            try:
                separated_ok = _execute_demucs("cpu")
            except Exception as cpu_err:
                logger.warning(f"Demucs CPU separation failed: {cpu_err}")

        # If Demucs succeeded, verify and return
        v_out = target_stem_dir / "vocals.wav"
        d_out = target_stem_dir / "drums.wav"
        o_out = target_stem_dir / "other.wav"
        b_out = target_stem_dir / "bass.wav"

        if (separated_ok or (v_out.exists() and d_out.exists())) and v_out.exists() and d_out.exists():
            sep_duration = time.perf_counter() - t_sep_start
            logger.info(f"[SUCCESS] Stem separation finished in {sep_duration:.2f}s for '{p.name}'")
            return {
                "vocals": v_out,
                "drums": d_out,
                "other": o_out if o_out.exists() else v_out,
                "bass": b_out if b_out.exists() else d_out,
            }

        # Fallback: Harmonic-Percussive Source Separation via Librosa
        logger.info("Extracting physical stems using harmonic & percussive separation...")
        y, sr = librosa.load(str(p), sr=self.sr, mono=True)
        y_harm, y_perc = librosa.effects.hpss(y, margin=(3.0, 2.0))

        # Save separated waveforms
        if sf is not None:
            sf.write(str(v_out), y_harm, sr)
            sf.write(str(d_out), y_perc, sr)
            sf.write(str(o_out), y_harm, sr)
            sf.write(str(b_out), y_perc, sr)
        else:
            from scipy.io import wavfile
            wavfile.write(str(v_out), sr, (y_harm * 32767).astype(np.int16))
            wavfile.write(str(d_out), sr, (y_perc * 32767).astype(np.int16))
            wavfile.write(str(o_out), sr, (y_harm * 32767).astype(np.int16))
            wavfile.write(str(b_out), sr, (y_perc * 32767).astype(np.int16))

        logger.info(f"Fallback physical stems written to: {target_stem_dir}")
        return {
            "vocals": v_out,
            "drums": d_out,
            "other": o_out,
            "bass": b_out,
        }

    def extract_vocal_intervals(self, audio_path: str | Path) -> List[Tuple[float, float]]:
        """Extracts vocal activity intervals using librosa sample splitting."""
        if not os.path.exists(audio_path):
            return []
        y, sr = librosa.load(str(audio_path), sr=self.sr, mono=True)
        intervals_samples = librosa.effects.split(y, top_db=VOCAL_THRESHOLD_DB)
        return [(round(s / float(sr), 3), round(e / float(sr), 3)) for s, e in intervals_samples]

    def extract_melody_intervals(self, audio_path: str | Path) -> List[Tuple[float, float]]:
        """Extracts melody/instrument activity intervals with harmonic margin filtering."""
        if not os.path.exists(audio_path):
            return []
        y, sr = librosa.load(str(audio_path), sr=self.sr, mono=True)
        # Apply harmonic isolation to eliminate percussion bleed (matching winning benchmark)
        y_harm = librosa.effects.harmonic(y, margin=3.0)
        intervals_samples = librosa.effects.split(y_harm, top_db=MELODY_THRESHOLD_DB)
        return [(round(s / float(sr), 3), round(e / float(sr), 3)) for s, e in intervals_samples]

    def extract_percussion_intervals(self, audio_path: str | Path) -> List[Tuple[float, float]]:
        """
        Extracts physical percussion intervals using strict HPSS and onset detection
        to prevent vocal consonants from triggering false beats.
        """
        if not os.path.exists(audio_path):
            return []
        y, sr = librosa.load(str(audio_path), sr=self.sr, mono=True)

        # 1. HPSS Physical Separation on drum track
        _, y_perc = librosa.effects.hpss(y, margin=PERCUSSION_STRICT_HPSS)

        # 2. Onset Detection
        onset_times = librosa.onset.onset_detect(y=y_perc, sr=sr, units="time", backtrack=False)

        # 3. Convert spikes into small 0.1-second blocks
        raw_intervals = [(float(t), float(t + 0.1)) for t in onset_times]

        # 4. Merge rapid hits together
        merged = merge_intervals(raw_intervals, gap_threshold=PERCUSSION_MERGE_GAP)

        # 5. Filter out junk blocks under cutoff
        clean_perc = [(s, e) for s, e in merged if (e - s) >= PERCUSSION_MIN_BLOCK]
        return clean_perc

    def process_stems_dir(self, stem_dir: str | Path) -> Dict[str, List[Tuple[float, float]]]:
        """Processes a directory containing Demucs stems (vocals.wav, drums.wav, other.wav)."""
        stem_path = Path(stem_dir)
        vocal_wav = stem_path / "vocals.wav"
        drum_wav = stem_path / "drums.wav"
        other_wav = stem_path / "other.wav"

        return {
            "vocal": self.extract_vocal_intervals(vocal_wav) if vocal_wav.exists() else [],
            "melody": self.extract_melody_intervals(other_wav) if other_wav.exists() else [],
            "percussion": self.extract_percussion_intervals(drum_wav) if drum_wav.exists() else [],
        }
