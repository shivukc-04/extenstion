/**
 * Background Service Worker (Manifest V3)
 *
 * Direct API Gateway - caches processed segments locally in chrome.storage.local.
 * On cache misses or stale API entries, fetches the FastAPI backend.
 * On 404, coordinates POST /v1/process to trigger local GPU analysis.
 */

// TODO: Replace with production HTTPS server URL before Chrome Web Store upload
const API_BASE_URL = "http://localhost:8000";
const CACHE_PREFIX = "icm_segments:";

/**
 * Directly fetches genuine ML segments for a video from the FastAPI backend.
 * Never stores or returns cached responses.
 *
 * @param {string} videoId
 * @returns {Promise<any>}
 */
async function fetchDirectSegments(videoId) {
  const cacheKey = `${CACHE_PREFIX}${videoId}`;
  try {
    const cached = await chrome.storage.local.get(cacheKey);
    if (cached[cacheKey]?.segments) {
      console.log(`[Background] Returning locally cached segments for ${videoId}`);
      return cached[cacheKey];
    }
  } catch (e) {
    console.warn("[Background] Could not read local segment cache:", e);
  }

  const targetUrl = `${API_BASE_URL}/v1/segments/${encodeURIComponent(videoId)}`;
  console.log(`[Background] Direct GET request -> ${targetUrl}`);

  const response = await fetch(targetUrl, {
    method: "GET",
    headers: {
      "Accept": "application/json",
      "Cache-Control": "no-cache, no-store, must-revalidate",
      "Pragma": "no-cache",
    },
  });

  if (!response.ok) {
    const errorText = await response.text();
    let detail = `HTTP ${response.status} ${response.statusText}`;
    try {
      const parsed = JSON.parse(errorText);
      if (parsed.detail) detail = parsed.detail;
    } catch (_) {
      if (errorText) detail = errorText;
    }
    const error = new Error(detail);
    error.status = response.status;
    throw error;
  }

  const payload = await response.json();
  try {
    await chrome.storage.local.set({ [cacheKey]: payload });
  } catch (e) {
    console.warn("[Background] Could not write local segment cache:", e);
  }
  console.log(`[Background] Received fresh payload for ${videoId}:`, payload);
  return payload;
}

/**
 * Triggers backend processing on localhost:8000 for an unanalyzed YouTube video.
 *
 * @param {string} videoId
 * @param {string} url
 * @returns {Promise<any>}
 */
async function triggerBackendProcessing(videoId, url) {
  const targetUrl = `${API_BASE_URL}/v1/process`;
  console.log(`[Background] Triggering auto-processing POST -> ${targetUrl} for ${videoId}`);

  const response = await fetch(targetUrl, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      "Accept": "application/json",
    },
    body: JSON.stringify({
      video_id: videoId,
      url: url || `https://www.youtube.com/watch?v=${videoId}`,
    }),
  });

  if (!response.ok) {
    const errorText = await response.text();
    let detail = `HTTP ${response.status} ${response.statusText}`;
    try {
      const parsed = JSON.parse(errorText);
      if (parsed.detail) detail = parsed.detail;
    } catch (_) {
      if (errorText) detail = errorText;
    }
    const error = new Error(detail);
    error.status = response.status;
    throw error;
  }

  const payload = await response.json();
  const cacheKey = `${CACHE_PREFIX}${videoId}`;
  try {
    await chrome.storage.local.set({ [cacheKey]: payload });
  } catch (e) {
    console.warn("[Background] Could not cache processed segments:", e);
  }
  console.log(`[Background] Successfully processed ${videoId}:`, payload);
  return payload;
}

// Listen for messages dispatched by content.js
chrome.runtime.onMessage.addListener((message, sender, sendResponse) => {
  if (!message) return false;

  // 1. Fetch segments (GET /v1/segments/<videoId>)
  if (message.type === "FETCH_SEGMENTS") {
    const videoId = message.videoId;

    fetchDirectSegments(videoId)
      .then((data) => {
        sendResponse({
          success: true,
          source: "api",
          status: 200,
          data,
        });
      })
      .catch((err) => {
        const status = err.status || 500;
        console.log(`[Background] GET /v1/segments/${videoId} returned ${status}: ${err.message}`);
        sendResponse({
          success: false,
          status,
          error: err.message,
        });
      });

    return true; // Keep message channel open for async response
  }

  // 2. Trigger auto-processing (POST /v1/process)
  if (message.type === "PROCESS_VIDEO") {
    const { videoId, url } = message;

    triggerBackendProcessing(videoId, url)
      .then((data) => {
        sendResponse({
          success: true,
          status: 200,
          data,
        });
      })
      .catch((err) => {
        const status = err.status || 500;
        console.error(`[Background] POST /v1/process error for ${videoId} (${status}):`, err.message);
        sendResponse({
          success: false,
          status,
          error: err.message,
        });
      });

    return true; // Keep message channel open for async response
  }
});
