/**
 * Content Script - Indian Classical Music (ICM) Auto-Bookmark Extension
 * Version 3.1: Automatic Backend GPU Processing Trigger & Dedicated Bookmark Track
 *
 * - Non-destructive: Never modifies or recolors native YouTube progress bar (.ytp-play-progress)
 * - Dedicated Track: Inserts #icm-bookmark-track directly above the progress bar
 * - Color-coded Cards: Deep Gold (ALAP), Steel Blue (BANDISH), Crimson (TAAN), etc.
 * - Interactive: Tooltip with descriptions, click-to-seek, responsive text truncation
 * - Local Caching: Retrieved bookmarks may be cached in chrome.storage.local
 * - Auto-Trigger: On 404, immediately triggers POST /v1/process with status badge
 */

(() => {
  let activeVideoId = null;
  let videoElement = null;
  let tooltipElement = null;
  let legendDrawerElement = null;
  let resizeObserver = null;
  let isProcessingVideoId = null;

  // =========================================================================
  // Time & String Helpers
  // =========================================================================

  function formatTime(totalSeconds) {
    if (isNaN(totalSeconds) || totalSeconds < 0) return "0:00";
    const hrs = Math.floor(totalSeconds / 3600);
    const mins = Math.floor((totalSeconds % 3600) / 60);
    const secs = Math.floor(totalSeconds % 60);

    const formattedSecs = secs < 10 ? `0${secs}` : `${secs}`;
    if (hrs > 0) {
      const formattedMins = mins < 10 ? `0${mins}` : `${mins}`;
      return `${hrs}:${formattedMins}:${formattedSecs}`;
    }
    return `${mins}:${formattedSecs}`;
  }

  function extractVideoId() {
    try {
      const urlParams = new URLSearchParams(window.location.search);
      const v = urlParams.get("v");
      return v && v.trim().length > 0 ? v.trim() : null;
    } catch (err) {
      console.error("[ICM Extension] Failed to extract video ID:", err);
      return null;
    }
  }

  function waitForElement(selector, parent = document, timeoutMs = 8000) {
    return new Promise((resolve) => {
      const existing = parent.querySelector(selector);
      if (existing) return resolve(existing);

      const observer = new MutationObserver(() => {
        const el = parent.querySelector(selector);
        if (el) {
          observer.disconnect();
          resolve(el);
        }
      });

      observer.observe(parent, { childList: true, subtree: true });

      setTimeout(() => {
        observer.disconnect();
        resolve(parent.querySelector(selector));
      }, timeoutMs);
    });
  }

  function getPageVideoTitle() {
    const ytTitle =
      document.querySelector("h1.ytd-watch-metadata yt-formatted-string") ||
      document.querySelector("h1.title yt-formatted-string") ||
      document.querySelector("#title h1");
    if (ytTitle && ytTitle.textContent.trim().length > 0) {
      return ytTitle.textContent.trim();
    }
    return document.title.replace(/ - YouTube$/, "").trim() || "ICM Raga Performance";
  }

  // =========================================================================
  // Temporary GPU Status Badge (#icm-status-badge)
  // =========================================================================

  function showStatusBadge(message = "⚡ Analyzing audio on RTX 3050 GPU... Please wait") {
    removeStatusBadge();

    const progressBarContainer = document.querySelector(".ytp-progress-bar-container");
    if (!progressBarContainer) return null;

    progressBarContainer.style.overflow = "visible";

    const badge = document.createElement("div");
    badge.id = "icm-status-badge";
    badge.className = "icm-status-badge";
    badge.innerHTML = `
      <span class="icm-status-spinner"></span>
      <span class="icm-status-text">${message}</span>
    `;

    const progressBar = progressBarContainer.querySelector(".ytp-progress-bar");
    if (progressBar) {
      progressBarContainer.insertBefore(badge, progressBar);
    } else {
      progressBarContainer.appendChild(badge);
    }

    return badge;
  }

  function removeStatusBadge() {
    const existing = document.getElementById("icm-status-badge");
    if (existing) {
      existing.remove();
    }
  }

  // =========================================================================
  // Tooltip Management (#icm-tooltip)
  // =========================================================================

  function getOrCreateTooltip(container) {
    if (tooltipElement && document.contains(tooltipElement)) {
      return tooltipElement;
    }

    const existing = document.getElementById("icm-tooltip");
    if (existing) {
      tooltipElement = existing;
      return tooltipElement;
    }

    tooltipElement = document.createElement("div");
    tooltipElement.id = "icm-tooltip";
    tooltipElement.className = "icm-tooltip";
    container.appendChild(tooltipElement);
    return tooltipElement;
  }

  function showTooltip(segment, cardElement, trackContainer) {
    const tooltip = getOrCreateTooltip(trackContainer);
    const startStr = formatTime(segment.start_time);
    const endStr = formatTime(segment.end_time);
    const name = (segment.display_name || segment.label || "Section").toUpperCase();
    const desc = segment.description ? ` (${segment.description})` : "";

    tooltip.innerHTML = `
      <span class="icm-tooltip-highlight">${startStr} – ${endStr}</span> |
      <span>${name}</span>${desc ? `<span class="icm-tooltip-desc">${desc}</span>` : ""}
      <span class="icm-tooltip-action"> - Click to Jump</span>
    `;

    const cardRect = cardElement.getBoundingClientRect();
    const trackRect = trackContainer.getBoundingClientRect();
    const centerOffset = cardRect.left + cardRect.width / 2 - trackRect.left;

    tooltip.style.display = "block";
    const tooltipWidth = tooltip.offsetWidth || 220;
    const clampedLeft = Math.max(
      tooltipWidth / 2 + 8,
      Math.min(trackRect.width - tooltipWidth / 2 - 8, centerOffset)
    );
    tooltip.style.left = `${clampedLeft}px`;
  }

  function hideTooltip() {
    if (tooltipElement) {
      tooltipElement.style.display = "none";
    }
  }

  // =========================================================================
  // Cleanup UI
  // =========================================================================

  function cleanupExistingUI() {
    removeStatusBadge();

    if (resizeObserver) {
      resizeObserver.disconnect();
      resizeObserver = null;
    }

    const existingTrack = document.getElementById("icm-bookmark-track");
    if (existingTrack) existingTrack.remove();

    if (tooltipElement) {
      tooltipElement.remove();
      tooltipElement = null;
    }

    const existingBtn = document.getElementById("icm-legend-toggle-btn");
    if (existingBtn) existingBtn.remove();

    if (legendDrawerElement) {
      legendDrawerElement.remove();
      legendDrawerElement = null;
    }
  }

  // =========================================================================
  // Dedicated Labeled Bookmark Track Rendering
  // =========================================================================

  async function renderDedicatedBookmarkTrack(rawSegments, trackTitle) {
    if (!rawSegments || rawSegments.length === 0) {
      cleanupExistingUI();
      return;
    }

    // Wait for the YouTube progress bar container and HTML5 video element
    const progressBarContainer = await waitForElement(".ytp-progress-bar-container");
    const progressBar = await waitForElement(".ytp-progress-bar", progressBarContainer);
    videoElement = await waitForElement("video.html5-main-video");

    if (!progressBarContainer || !videoElement) {
      console.warn("[ICM Extension] Progress bar container or video element not found.");
      return;
    }

    // Ensure container allows bookmark track and tooltips to be visible above native bar
    progressBarContainer.style.overflow = "visible";

    // Wait for valid duration metadata
    const totalDuration = videoElement.duration;
    if (!totalDuration || isNaN(totalDuration) || totalDuration <= 0) {
      console.log("[ICM Extension] Waiting for video duration metadata...");
      const onMetadata = () => {
        videoElement.removeEventListener("loadedmetadata", onMetadata);
        videoElement.removeEventListener("durationchange", onMetadata);
        renderDedicatedBookmarkTrack(rawSegments, trackTitle);
      };
      videoElement.addEventListener("loadedmetadata", onMetadata, { once: true });
      videoElement.addEventListener("durationchange", onMetadata, { once: true });
      return;
    }

    // Auto-scale demo intervals proportionally if video duration differs from dataset length
    const maxSegmentEnd = Math.max(...rawSegments.map((s) => s.end_time), 1);
    const scaleFactor = totalDuration < maxSegmentEnd ? totalDuration / maxSegmentEnd : 1.0;

    const segments = rawSegments.map((s) => ({
      ...s,
      start_time: s.start_time * scaleFactor,
      end_time: s.end_time * scaleFactor,
    }));

    // Remove any previously rendered bookmark track or status badge
    cleanupExistingUI();

    // 1. Create Dedicated Track Container (#icm-bookmark-track)
    const trackContainer = document.createElement("div");
    trackContainer.id = "icm-bookmark-track";

    // 2. Add Left-Aligned Header Label ("ICM BOOKMARKS: <Title>")
    const displayTitle = trackTitle || getPageVideoTitle();
    const headerLabel = document.createElement("div");
    headerLabel.className = "icm-track-header";
    headerLabel.innerHTML = `
      <span class="icm-track-badge">ICM BOOKMARKS</span>
      <span class="icm-track-title" title="${displayTitle}">${displayTitle}</span>
    `;
    trackContainer.appendChild(headerLabel);

    // 3. Add Timeline Area
    const timelineArea = document.createElement("div");
    timelineArea.className = "icm-timeline-area";

    // Sort: macro sections first, micro ornaments on top
    const sortedSegments = [...segments].sort((a, b) => {
      const typeA = a.category_type === "micro" ? 1 : 0;
      const typeB = b.category_type === "micro" ? 1 : 0;
      return typeA - typeB;
    });

    const cardElements = [];

    sortedSegments.forEach((seg, index) => {
      const start = Math.max(0, seg.start_time);
      const end = Math.min(totalDuration, seg.end_time);
      if (end <= start) return;

      const leftPct = (start / totalDuration) * 100;
      const widthPct = ((end - start) / totalDuration) * 100;

      const card = document.createElement("div");
      const isMicro = seg.category_type === "micro";
      const canonicalLabel = (seg.label || "").toLowerCase().replace(/[^a-z0-9_]/g, "");

      card.className = `icm-segment-card icm-color-${canonicalLabel} ${
        isMicro ? "icm-type-micro" : "icm-type-macro"
      }`;
      card.id = `icm-card-${index}`;
      card.style.left = `${leftPct}%`;
      card.style.width = `${widthPct}%`;

      // Fallback custom color from database if class color gradient isn't matched
      if (seg.color && !card.className.includes("icm-color-")) {
        card.style.backgroundColor = seg.color;
      }

      const shortName = (seg.display_name || seg.label || "").toUpperCase();
      const timeRange = `${formatTime(start)} - ${formatTime(end)}`;

      card.innerHTML = `
        <span class="icm-card-name">${shortName}</span>
        <span class="icm-card-time">${timeRange}</span>
      `;

      // Click to seek directly to timestamp
      card.addEventListener("click", (e) => {
        e.stopPropagation();
        e.preventDefault();
        if (videoElement) {
          videoElement.currentTime = start;
          videoElement.play();
        }
      });

      // Hover Tooltip
      card.addEventListener("mouseenter", () => {
        showTooltip(seg, card, trackContainer);
      });
      card.addEventListener("mousemove", () => {
        showTooltip(seg, card, trackContainer);
      });
      card.addEventListener("mouseleave", () => {
        hideTooltip();
      });

      timelineArea.appendChild(card);
      cardElements.push({ element: card, segment: seg });
    });

    trackContainer.appendChild(timelineArea);

    // Insert directly above YouTube's progress bar inside .ytp-progress-bar-container
    if (progressBar) {
      progressBarContainer.insertBefore(trackContainer, progressBar);
    } else {
      progressBarContainer.appendChild(trackContainer);
    }

    // Responsive text adjustment based on card pixel width
    function adjustCardLabels() {
      cardElements.forEach(({ element }) => {
        const width = element.getBoundingClientRect().width;
        if (width < 50) {
          element.classList.add("icm-tiny");
          element.classList.remove("icm-compact");
        } else if (width < 95) {
          element.classList.add("icm-compact");
          element.classList.remove("icm-tiny");
        } else {
          element.classList.remove("icm-compact", "icm-tiny");
        }
      });
    }

    adjustCardLabels();

    if (window.ResizeObserver) {
      resizeObserver = new ResizeObserver(() => {
        adjustCardLabels();
      });
      resizeObserver.observe(trackContainer);
    }

    console.log(
      `[ICM Extension] Dedicated bookmark track rendered with ${segments.length} segments for: '${displayTitle}'`
    );

    // Track active segment during video playback
    setupActivePlaybackTracker(sortedSegments);

    // Inject drawer toggle button in YouTube player controls
    injectLegendDrawer(segments, displayTitle);
  }

  // =========================================================================
  // Playback Active Highlight
  // =========================================================================

  function setupActivePlaybackTracker(segments) {
    if (!videoElement) return;

    videoElement.addEventListener("timeupdate", () => {
      const current = videoElement.currentTime;
      segments.forEach((seg, index) => {
        const card = document.getElementById(`icm-card-${index}`);
        const legendItem = document.getElementById(`icm-legend-item-${index}`);
        const isActive = current >= seg.start_time && current < seg.end_time;

        if (card) {
          card.classList.toggle("icm-active-playing", isActive);
        }
        if (legendItem) {
          legendItem.classList.toggle("icm-active", isActive);
        }
      });
    });
  }

  // =========================================================================
  // Table of Contents Legend Drawer
  // =========================================================================

  async function injectLegendDrawer(segments, trackTitle) {
    const rightControls = await waitForElement(".ytp-right-controls");
    const playerContainer = await waitForElement(".html5-video-player");

    if (!rightControls || !playerContainer) return;

    // Create Legend Drawer
    legendDrawerElement = document.createElement("div");
    legendDrawerElement.id = "icm-legend-drawer";
    legendDrawerElement.className = "icm-legend-drawer icm-hidden";

    let listHtml = "";
    segments.forEach((seg, i) => {
      const timeStr = `${formatTime(seg.start_time)} – ${formatTime(seg.end_time)}`;
      const isMicro = seg.category_type === "micro";
      listHtml += `
        <li class="icm-legend-item ${isMicro ? "icm-is-micro" : ""}" id="icm-legend-item-${i}" data-start="${seg.start_time}">
          <div class="icm-legend-item-left">
            <span class="icm-tooltip-dot" style="background-color: ${seg.color || "#ffb300"};"></span>
            <span>${isMicro ? "↳ " : ""}${seg.display_name}</span>
          </div>
          <span class="icm-legend-time">${timeStr}</span>
        </li>
      `;
    });

    legendDrawerElement.innerHTML = `
      <div class="icm-legend-title">
        <span>${trackTitle}</span>
        <span style="font-size: 11px; color: #ffb300;">${segments.length} Bookmarks</span>
      </div>
      <ul class="icm-legend-list">${listHtml}</ul>
    `;

    playerContainer.appendChild(legendDrawerElement);

    // Seek on drawer item click
    legendDrawerElement.querySelectorAll(".icm-legend-item").forEach((item) => {
      item.addEventListener("click", () => {
        const targetTime = parseFloat(item.getAttribute("data-start"));
        if (!isNaN(targetTime) && videoElement) {
          videoElement.currentTime = targetTime;
          videoElement.play();
        }
      });
    });

    // Control bar toggle button
    const btn = document.createElement("button");
    btn.id = "icm-legend-toggle-btn";
    btn.className = "ytp-button icm-control-button";
    btn.title = "ICM Concert Sections";
    btn.innerHTML = `<span class="icm-badge-pill">ICM</span>`;

    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      legendDrawerElement.classList.toggle("icm-hidden");
    });

    document.addEventListener("click", (e) => {
      if (
        legendDrawerElement &&
        !legendDrawerElement.contains(e.target) &&
        !btn.contains(e.target)
      ) {
        legendDrawerElement.classList.add("icm-hidden");
      }
    });

    rightControls.prepend(btn);
  }

  // =========================================================================
  // SPA Navigation Lifecycle Handler (Auto-Trigger GPU Processing on 404)
  // =========================================================================

  function handleVideoTransition() {
    const videoId = extractVideoId();

    if (!videoId) {
      activeVideoId = null;
      isProcessingVideoId = null;
      cleanupExistingUI();
      return;
    }

    if (videoId === activeVideoId && !isProcessingVideoId) return;

    activeVideoId = videoId;
    console.log(`[ICM Extension] YouTube navigation detected -> Video ID: ${videoId}`);
    cleanupExistingUI();

    // 1. Direct GET fetch through background worker to localhost:8000
    chrome.runtime.sendMessage(
      {
        type: "FETCH_SEGMENTS",
        videoId: videoId,
      },
      (response) => {
        if (chrome.runtime.lastError) {
          console.warn(
            "[ICM Extension] Could not contact background service worker:",
            chrome.runtime.lastError.message
          );
          return;
        }

        // Case A: Video has already been processed and exists in SQLite
        if (response && response.success && response.data && response.data.segments && response.data.segments.length > 0) {
          removeStatusBadge();
          const currentSegments = response.data.segments || [];
          const trackTitle = response.data.track_title;
          console.log(
            `[ICM Extension] Received ${currentSegments.length} real ML segments for ${videoId} (${response.source})`
          );
          renderDedicatedBookmarkTrack(currentSegments, trackTitle);
          return;
        }

        // Case B: Video missing from database (HTTP 404) -> Trigger Local GPU Processing
        if (response && response.status === 404) {
          console.log(
            `[ICM Extension] Video ID '${videoId}' missing from database (404). Triggering automatic RTX 3050 processing...`
          );

          isProcessingVideoId = videoId;
          showStatusBadge("⚡ Analyzing audio on RTX 3050 GPU... Please wait");

          const currentUrl = window.location.href;
          chrome.runtime.sendMessage(
            {
              type: "PROCESS_VIDEO",
              videoId: videoId,
              url: currentUrl,
            },
            (processResponse) => {
              removeStatusBadge();
              isProcessingVideoId = null;

              // Check if user has navigated to another video in the meantime
              if (extractVideoId() !== videoId) {
                console.log(`[ICM Extension] User navigated away from ${videoId}. Skipping UI update.`);
                return;
              }

              if (processResponse && processResponse.success && processResponse.data && processResponse.data.segments) {
                const newSegments = processResponse.data.segments || [];
                const trackTitle = processResponse.data.track_title;
                console.log(
                  `[ICM Extension] Real-time GPU processing finished for ${videoId}! Rendering ${newSegments.length} segments immediately.`
                );
                renderDedicatedBookmarkTrack(newSegments, trackTitle);
              } else {
                console.error(`[ICM Extension] Audio analysis failed for ${videoId}:`, processResponse?.error);
                const errBadge = showStatusBadge("⚠️ Audio analysis failed. Check server console.");
                if (errBadge) {
                  setTimeout(removeStatusBadge, 5000);
                }
              }
            }
          );
        } else {
          // Other non-404 error
          console.warn(`[ICM Extension] Unexpected response for ${videoId}:`, response?.error);
          cleanupExistingUI();
        }
      }
    );
  }

  // Hook YouTube SPA single page application route changes
  window.addEventListener("yt-navigate-finish", handleVideoTransition);
  document.addEventListener("yt-navigate-finish", handleVideoTransition);

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", handleVideoTransition);
  } else {
    handleVideoTransition();
  }
})();
