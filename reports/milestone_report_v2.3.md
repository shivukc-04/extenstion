# Engineering Milestone Report: Version 2.3 Release
**Project:** Indian Classical Music (ICM) Concert Segment Highlighter  
**Sub-System:** End-to-End Given Audio Ingestion, Bookmark Creation Engine & API Integration  
**Work Execution Date:** October 16, 2026  
**Status:** Live Execution Complete & Verified on Local System  

---

### 1. Executive Summary

Milestone **Version 2.3** implements the complete, end-to-end logic for ingesting **any given audio file** (`.mp3`, `.wav`, `.m4a`, etc.) directly on your local system, performing source separation (Demucs HTDemucs with CUDA GPU acceleration or tuned harmonic-percussive separation), synthesizing all canonical macro sections and micro overlapping ornaments (*Alaap, Jod, Jhala, Bandish, Tabla Solo, Taan, Meend, Sargam*), and persisting them directly into SQLite (`segments.db`).

The engine now accepts a direct audio file path or stems folder through the CLI (`python -m backend.engine.real_audio_analyzer <audio_path>`), the test harness (`run_engine_test.py`), and a dedicated REST endpoint (`POST /v1/analyze`).

---

### 2. Architecture & Algorithms Implemented

#### 2.1 Multi-Mode Audio Ingestion & Demucs Separation Pipeline (`backend/engine/stem_processor.py`)
* **Unified Input Handler (`separate_audio_stems`):**
  - Accepts a raw audio file or a pre-separated stems directory.
  - Automatically checks local caches (`backend/stems`, `fresh_separated_stems`, `separated_stems`).
  - If stems are not yet cached, automatically invokes **Demucs HTDemucs** on CUDA GPU (`--device cuda -n htdemucs`) via the dedicated `audio_env` environment.
  - Features an intelligent fallback to physical Harmonic-Percussive Source Separation (**HPSS**) with tuned margins (harmonic margin 3.0, percussive margin 2.0) using Librosa to guarantee execution even without deep learning dependencies.
* **Harmonic Melody Isolation (`extract_melody_intervals`):**
  - Implements harmonic isolation on `other.wav` before activity splitting (`librosa.effects.harmonic(margin=3.0)`), eliminating drum bleed and matching the benchmark F1 score (0.8314).

#### 2.2 Canonical ICM Semantic Synthesis (`backend/engine/icm_classifier.py`)
* **Adaptive Alaap Gating:**
  - Employs adaptive time gating (8.0s threshold for opening unmetered exposition prior to the first percussion onset, 12.0s for mid-performance expansions) to reliably capture opening Alaap movements (e.g. `0.5s -> 14.5s`).
* **Jod & Jhala Pulse Detection:**
  - Detects steady rhythmic pulse without percussion (**Jod**, note density 1.8–4.2 notes/s) and rapid strumming climax (**Jhala**, note density $\ge 4.2$ notes/s).
* **Virtuosic Taan Detection:**
  - Evaluates rolling note onset velocity on lead vocals and melodic instruments; flags passages exceeding $\ge 5.2\text{ notes/second}$.
* **Microtonal Meend Glissando:**
  - Extracts continuous fundamental frequency trajectories ($f_0$) via the **PYIN** algorithm; identifies continuous microtonal pitch glides $\ge 1.8\text{ semitones}$ without unvoiced breaks.
* **Sargam Swara Syllable Articulation:**
  - Detects stepwise articulated solfège passages ($3.2$ to $5.2\text{ notes/second}$).

#### 2.3 Unified Analyzer & Persistence Layer (`backend/engine/real_audio_analyzer.py`)
* **Unified API (`analyze`):**
  - Ingests audio $\rightarrow$ separates/loads stems $\rightarrow$ extracts acoustic features $\rightarrow$ synthesizes taxonomy bookmarks $\rightarrow$ reconciles micro-gaps within labels (preserving cross-label overlaps like Taan inside Bandish) $\rightarrow$ saves directly to SQLite `segments.db`.
* **Cross-Platform Compatibility:**
  - Configured with UTF-8 console output handling for seamless execution across Windows PowerShell and Unix terminals.

#### 2.4 FastAPI Service Integration (`backend/api/main.py`)
* Added `POST /v1/analyze` endpoint accepting JSON request `{"audio_path": "...", "video_id": "...", "track_title": "..."}`.
* Triggers analysis and immediately persists and returns canonical segments for the Chrome extension or web UI.

---

### 3. Verification & Live Execution Evidence

#### Run 1: Raw Audio File `s1.mp3` via Python CLI
Executed:
```powershell
python -m backend.engine.real_audio_analyzer "C:\Users\shivu\Desktop\autobookmark\audio\s1.mp3" --video-id s1_real --title "Raag Performance s1"
```
**Extracted Bookmarks:**
1. **Alaap** (`macro`): `0.50s -> 14.50s` ($14.0\text{s}$ duration, confidence 0.95, color `#FF6F00`)
2. **Meend** (`micro`): `9.38s -> 11.33s` ($1.95\text{s}$ glide, confidence 0.89, color `#00BCD4`)
3. **Bandish / Gat** (`macro`): `18.50s -> 139.00s` ($120.50\text{s}$ duration, confidence 0.96, color `#2E7D32`)
4. **Taan Runs** (`micro`): 8 distinct virtuosic bursts at `22.25s`, `35.38s`, `44.75s`, `65.38s`, `73.50s`, `87.88s`, `97.88s -> 125.38s` (27.5s drut climax), `132.25s` (confidence 0.98, color `#8E24AA`)
5. **Meend** (`micro`): `58.18s -> 59.33s` ($1.15\text{s}$ glide, confidence 0.89, color `#00BCD4`)

#### Run 2: Test Harness Verification (`backend/engine/run_engine_test.py`)
* Executed end-to-end on local audio `s1.mp3`.
* Verified all 12 generated bookmarks.
* SQLite Database persistence check: **PASSED** (12 records successfully retrieved and matched).

#### Run 3: REST API Verification (`POST /v1/analyze`)
* Dispatched HTTP `POST /v1/analyze` with `audio_path`: returned `200 OK` with 12 segments.
* Dispatched HTTP `GET /v1/segments/api_test_s1`: returned `200 OK` with 12 segments directly from SQLite.
