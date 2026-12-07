"""
Ingestion & Cleanup Script for ICM (Indian Classical Music) Segments.

Transforms raw model predictions into clean, continuous musical structure
segments adhering to the canonical taxonomy, supporting both macro sections
and overlapping micro-ornaments (Taan, Meend).
"""

from __future__ import annotations

import argparse
import io
import json
import logging
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Union

import pandas as pd
import yaml

logging.basicConfig(level=logging.INFO, format="[%(levelname)s] %(message)s")
logger = logging.getLogger(__name__)

DEFAULT_CONFIG_PATH = Path(__file__).resolve().parent.parent / "config" / "taxonomy.yaml"


def load_taxonomy(config_path: Optional[Union[str, Path]] = None) -> Tuple[Dict[str, str], Dict[str, Dict[str, Any]]]:
    """
    Loads taxonomy YAML configuration and builds reverse lookup mappings.
    """
    path = Path(config_path) if config_path else DEFAULT_CONFIG_PATH
    if not path.is_file():
        raise FileNotFoundError(f"Taxonomy configuration file not found at: {path}")

    with open(path, "r", encoding="utf-8") as f:
        data = yaml.safe_load(f)

    categories = data.get("taxonomy", {})
    raw_to_canonical: Dict[str, str] = {}
    metadata: Dict[str, Dict[str, Any]] = {}

    for canonical_key, item in categories.items():
        canonical_id = canonical_key.lower().strip()
        metadata[canonical_id] = {
            "canonical_id": canonical_id,
            "display_name": item.get("display_name", canonical_id.capitalize()),
            "category_type": item.get("category_type", "macro"),
            "color": item.get("color", "#757575"),
            "description": item.get("description", ""),
        }
        raw_to_canonical[canonical_id] = canonical_id

        for raw in item.get("raw_mappings", []):
            raw_to_canonical[str(raw).lower().strip()] = canonical_id

    return raw_to_canonical, metadata


def clean_segments(
    csv_source: Union[str, Path, io.StringIO, pd.DataFrame],
    min_confidence: float = 0.70,
    micro_gap_duration: float = 3.0,
    config_path: Optional[Union[str, Path]] = None,
) -> List[Dict[str, Any]]:
    """
    Ingests and cleans raw segment intervals from AI model CSV output.
    Supports both macro sections and overlapping micro-ornaments (Taan, Meend).
    """
    raw_to_canonical, metadata = load_taxonomy(config_path)

    # 1. Parse CSV
    if isinstance(csv_source, pd.DataFrame):
        df = csv_source.copy()
    else:
        df = pd.read_csv(csv_source)

    df.columns = [col.strip().lower() for col in df.columns]
    required_cols = {"start_time", "end_time", "label", "confidence"}
    missing = required_cols - set(df.columns)
    if missing:
        raise ValueError(f"Input CSV is missing required columns: {missing}")

    df["start_time"] = pd.to_numeric(df["start_time"], errors="coerce")
    df["end_time"] = pd.to_numeric(df["end_time"], errors="coerce")
    df["confidence"] = pd.to_numeric(df["confidence"], errors="coerce")
    df["label"] = df["label"].astype(str).str.strip().str.lower()

    df = df.dropna(subset=["start_time", "end_time", "label", "confidence"])
    df = df[df["end_time"] > df["start_time"]].copy()

    # 2. Filter by confidence threshold
    initial_count = len(df)
    df = df[df["confidence"] >= min_confidence].copy()
    logger.info(
        f"Filtered by confidence >= {min_confidence:.2f}: "
        f"kept {len(df)}/{initial_count} segments"
    )

    if df.empty:
        return []

    # 3. Map to canonical taxonomy
    df["canonical_label"] = df["label"].map(raw_to_canonical)
    df = df.dropna(subset=["canonical_label"]).copy()

    if df.empty:
        return []

    # 4. Group by label to cleanly merge micro-gaps within the same label
    # This prevents erasing valid overlapping bookmarks of different labels (e.g. Taan inside Bandish)!
    cleaned_output: List[Dict[str, Any]] = []

    for label_key, group in df.groupby("canonical_label"):
        meta = metadata[label_key]
        sorted_group = group.sort_values(by=["start_time", "end_time"]).reset_index(drop=True)

        merged_label_segments: List[Dict[str, Any]] = []

        for _, row in sorted_group.iterrows():
            start = float(row["start_time"])
            end = float(row["end_time"])
            conf = float(row["confidence"])
            dur = end - start
            description = row.get("description", meta.get("description", ""))
            if pd.isna(description):
                description = meta.get("description", "")

            if not merged_label_segments:
                merged_label_segments.append({
                    "start_time": start,
                    "end_time": end,
                    "label": label_key,
                    "display_name": meta["display_name"],
                    "description": description,
                    "category_type": meta["category_type"],
                    "color": meta["color"],
                    "confidence": conf,
                    "_weighted_conf_sum": conf * dur,
                    "_total_duration": dur,
                })
                continue

            prev = merged_label_segments[-1]
            gap = start - prev["end_time"]

            # Merge if gap <= micro_gap_duration (including overlap of same label)
            if gap <= micro_gap_duration:
                prev["end_time"] = max(prev["end_time"], end)
                prev["_weighted_conf_sum"] += conf * dur
                prev["_total_duration"] += dur
                prev["confidence"] = prev["_weighted_conf_sum"] / max(prev["_total_duration"], 1e-6)
            else:
                merged_label_segments.append({
                    "start_time": start,
                    "end_time": end,
                    "label": label_key,
                    "display_name": meta["display_name"],
                    "description": description,
                    "category_type": meta["category_type"],
                    "color": meta["color"],
                    "confidence": conf,
                    "_weighted_conf_sum": conf * dur,
                    "_total_duration": dur,
                })

        for seg in merged_label_segments:
            s_t = round(seg["start_time"], 2)
            e_t = round(seg["end_time"], 2)
            cleaned_output.append({
                "start_time": s_t,
                "end_time": e_t,
                "duration": round(e_t - s_t, 2),
                "label": seg["label"],
                "display_name": seg["display_name"],
                "description": seg.get("description", ""),
                "category_type": seg["category_type"],
                "color": seg["color"],
                "confidence": round(seg["confidence"], 3),
            })

    # Sort final segments chronologically (macro sections first, then micro)
    cleaned_output.sort(key=lambda x: (x["start_time"], 0 if x["category_type"] == "macro" else 1))

    logger.info(f"Cleaned into {len(cleaned_output)} continuous and overlapping segments")
    return cleaned_output


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Ingest and clean raw Indian Classical Music segmentation CSV"
    )
    parser.add_argument("csv_path", type=str, help="Path to raw model predictions CSV")
    parser.add_argument("--min-confidence", type=float, default=0.70)
    parser.add_argument("--micro-gap", type=float, default=3.0)
    parser.add_argument("--config", type=str, default=None)
    parser.add_argument("--output", type=str, default=None)

    args = parser.parse_args()

    cleaned = clean_segments(
        csv_source=args.csv_path,
        min_confidence=args.min_confidence,
        micro_gap_duration=args.micro_gap,
        config_path=args.config,
    )

    json_str = json.dumps(cleaned, indent=2)
    if args.output:
        with open(args.output, "w", encoding="utf-8") as f:
            f.write(json_str)
        logger.info(f"Wrote output to {args.output}")
    else:
        print(json_str)


if __name__ == "__main__":
    main()
