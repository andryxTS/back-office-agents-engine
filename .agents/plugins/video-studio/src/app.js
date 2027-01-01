import {
  App,
  applyDocumentTheme,
  applyHostStyleVariables,
  applyHostFonts,
} from "@modelcontextprotocol/ext-apps";

const app = new App({
  name: "Video & Audio Studio",
  version: "1.0.0",
});

// ---------------------------------------------------------------------------
// Dual-Mode Transport (MCP App SDK vs Antigravity Sidecar HTTP)
// ---------------------------------------------------------------------------
const IS_SIDECAR_MODE = Boolean(
  typeof window !== "undefined" && window.__VS_SIDECAR_MODE__
);

function getSidecarBasePath() {
  if (typeof window === "undefined" || !window.location) return "/";
  const pathname = window.location.pathname || "/";
  const gwMatch = pathname.match(/^(\/gateway\/v\d+\/sidecars\/[^/]+(?:\/(?!(?:api|media|health)(?:\/|$))[^/.]+)?)/i);
  if (gwMatch) {
    return gwMatch[1].endsWith("/") ? gwMatch[1] : `${gwMatch[1]}/`;
  }
  const idx = pathname.lastIndexOf("/");
  if (idx >= 0) {
    return pathname.slice(0, idx + 1);
  }
  return "/";
}

function resolveSidecarUrl(url) {
  const raw = String(url || "");
  if (!raw || !IS_SIDECAR_MODE) return raw;
  if (/^(?:https?:|data:|blob:)/i.test(raw)) return raw;
  const base = getSidecarBasePath();
  const cleanRel = raw.replace(/^\.\//, "").replace(/^\/+/, "");
  return `${base}${cleanRel}`;
}

async function callBackendTool(name, args = {}) {
  if (!IS_SIDECAR_MODE) {
    return app.callServerTool({ name, arguments: args });
  }
  const resp = await fetch(resolveSidecarUrl("api/tool"), {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ name, arguments: args }),
  });
  const data = await resp.json().catch(() => null);
  if (!resp.ok && !data) {
    throw new Error(`Errore comunicazione sidecar (HTTP ${resp.status}).`);
  }
  return data;
}

const COLORS = ["#ef4444", "#facc15", "#06b6d4", "#22c55e", "#ec4899", "#ffffff"];

const SVG_ICONS = {
  play: '<polygon points="4.5,3 13,8 4.5,13" fill="currentColor" stroke="none"/>',
  pause: '<rect x="3.5" y="3" width="3" height="10" rx="0.8" fill="currentColor" stroke="none"/><rect x="9.5" y="3" width="3" height="10" rx="0.8" fill="currentColor" stroke="none"/>',
  skipBack: '<path d="M3.5 3.5v9"/><polygon points="12.5,3.5 6,8 12.5,12.5" fill="currentColor" stroke="none"/>',
  skipFwd: '<path d="M12.5 3.5v9"/><polygon points="3.5,3.5 10,8 3.5,12.5" fill="currentColor" stroke="none"/>',
  inMark: '<path d="M6 3H3.5v10H6"/><path d="M8 8h5M10.5 5.5L8 8l2.5 2.5"/>',
  outMark: '<path d="M10 3h2.5v10H10"/><path d="M8 8H3M5.5 5.5L8 8l-2.5 2.5"/>',
  scissors: '<circle cx="4.5" cy="4.5" r="1.8"/><circle cx="4.5" cy="11.5" r="1.8"/><path d="M6 5.6L13 11.5M6 10.4L13 4.5"/>',
  bookmark: '<path d="M4 2.5h8v11l-4-2.8-4 2.8z"/>',
  headphones: '<path d="M2.5 10V8a5.5 5.5 0 0 1 11 0v2"/><rect x="2" y="9.5" width="2.8" height="4" rx="1"/><rect x="11.2" y="9.5" width="2.8" height="4" rx="1"/>',
  splice: '<path d="M2 8h3.5l2-3.5L9.5 11.5l1.8-3.5H14"/>',
  camera: '<path d="M2.5 5.5h2l1.2-1.8h4.6l1.2 1.8h2a1 1 0 0 1 1 1v5.8a1 1 0 0 1-1 1h-11a1 1 0 0 1-1-1V6.5a1 1 0 0 1 1-1z"/><circle cx="8" cy="9.2" r="2.2"/>',
  crosshair: '<circle cx="8" cy="8" r="4.5"/><path d="M8 1.5v2M8 12.5v2M1.5 8h2M12.5 8h2"/>',
  folder: '<path d="M2 4.5a1 1 0 0 1 1-1h3.2l1.3 1.5H13a1 1 0 0 1 1 1v5.8a1 1 0 0 1-1 1H3a1 1 0 0 1-1-1z"/>',
  cursor: '<path d="M3.5 2.5l8.5 5.2-4.2 1.1-1.6 4.2z"/>',
  crop: '<path d="M4.5 2v9.5H14M2 4.5h9.5V14"/>',
  rect: '<rect x="2.5" y="3.5" width="11" height="9" rx="1.2"/>',
  ellipse: '<ellipse cx="8" cy="8" rx="5.5" ry="4"/>',
  line: '<path d="M3 13L13 3"/>',
  arrow: '<path d="M3.5 12.5L12.5 3.5M7 3.5h5.5V9"/>',
  pen: '<path d="M2.5 13.5l2.5-.6 7.5-7.5a1.4 1.4 0 0 0-2-2L3 10.9z"/>',
  plus: '<path d="M8 3v10M3 8h10"/>',
  trash: '<path d="M3 4.5h10M6 4.5V3h4v1.5M4.5 4.5l.6 8.5h5.8l.6-8.5"/>',
  undo: '<path d="M3.5 6.5h6.5a3 3 0 1 1 0 6H7"/><path d="M6 4L3.5 6.5 6 9"/>',
  redo: '<path d="M12.5 6.5H6a3 3 0 1 0 0 6h3"/><path d="M10 4l2.5 2.5L10 9"/>',
  volume: '<path d="M2.5 6.2h2.6l3.2-2.7v9L5.1 9.8H2.5z"/><path d="M10.8 5.6a3.5 3.5 0 0 1 0 4.8"/>',
  zap: '<polygon points="9,1.8 3.5,9 8,9 7,14.2 12.5,7 8,7" fill="currentColor" stroke="none"/>',
  sparkles: '<path d="M8 2l1.4 3.6L13 7l-3.6 1.4L8 12l-1.4-3.6L3 7l3.6-1.4z"/>',
  copy: '<rect x="5" y="5" width="8" height="9" rx="1.2"/><path d="M3 11V3.5A1.5 1.5 0 0 1 4.5 2H11"/>',
  close: '<path d="M4 4l8 8M12 4l-8 8"/>',
  textBox: '<rect x="2" y="2.5" width="12" height="11" rx="1.2" stroke-dasharray="2.2 1.5"/><path d="M5.2 5.8h5.6M8 5.8v4.8"/>',
  rewind: '<polygon points="8,3.5 2.5,8 8,12.5" fill="currentColor" stroke="none"/><polygon points="13.5,3.5 8,8 13.5,12.5" fill="currentColor" stroke="none"/>',
  fastFwd: '<polygon points="2.5,3.5 8,8 2.5,12.5" fill="currentColor" stroke="none"/><polygon points="8,3.5 13.5,8 8,12.5" fill="currentColor" stroke="none"/>',
  refresh: '<path d="M13 8a5 5 0 1 1-1.3-3.4"/><path d="M13 2.8v2.7h-2.7"/>',
  eye: '<path d="M1.8 8s2.4-4 6.2-4 6.2 4 6.2 4-2.4 4-6.2 4-6.2-4-6.2-4z"/><circle cx="8" cy="8" r="1.8"/>',
  skipCut: '<path d="M2.2 10.5c1.6-4.8 9.2-4.8 10.8-.5"/><path d="M10.5 9.8l2.8.8.4-2.9"/><path d="M6.4 13.2l3.2-3.2M9.6 13.2l-3.2-3.2"/>',
  mirror: '<path d="M2 8h12" stroke-dasharray="2.5 2"/><path d="M8 2.5v3M6.2 4.3L8 2.5l1.8 1.8M8 13.5v-3M6.2 11.7L8 13.5l1.8-1.8"/>',
  grip: '<circle cx="5.5" cy="4.5" r="0.9" fill="currentColor" stroke="none"/><circle cx="10.5" cy="4.5" r="0.9" fill="currentColor" stroke="none"/><circle cx="5.5" cy="8" r="0.9" fill="currentColor" stroke="none"/><circle cx="10.5" cy="8" r="0.9" fill="currentColor" stroke="none"/><circle cx="5.5" cy="11.5" r="0.9" fill="currentColor" stroke="none"/><circle cx="10.5" cy="11.5" r="0.9" fill="currentColor" stroke="none"/>',
  magnet: '<path d="M4.5 3v5a3.5 3.5 0 0 0 7 0V3"/><path d="M3.2 3h2.6M10.2 3h2.6M4.5 6h2M9.5 6h2"/>',
  safeZone: '<rect x="2" y="2" width="12" height="12" rx="1.5"/><rect x="4.5" y="4.5" width="7" height="7" stroke-dasharray="2 1.5"/>',
};

function ico(name) {
  const body = SVG_ICONS[name] || "";
  return `<svg class="vs-ico" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.55" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${body}</svg>`;
}
const MARKER_CATEGORIES = [
  "Nota",
  "Fade-In",
  "Fade-Out",
  "Copertina HQ",
  "Istantanea",
];

const state = {
  viewMode: "loading", // "loading" | "picker" | "studio"
  loading: false,
  error: "",
  toast: null,
  saveStatus: "idle", // "idle" | "dirty" | "saving" | "saved" | "error"
  hostCaps: {
    canUpdateContext: false,
    canSendMessage: false,
    canOpenLinks: false,
  },
  receivedInitialResult: false,

  // Picker data
  recent: [],
  files: [],
  currentDir: "",
  pathInput: "",
  dirInput: "",
  pickingPath: false,

  // Active media
  meta: null,
  waveform: null,
  mediaUrl: "",
  viewTrack: "source", // "source" | "preview"
  preview: null, // { previewUrl, previewUpdatedAt, previewVersion, previewDuration, previewHasCustomAudio, previewWaveform, timeMap, alignmentValid, alignmentReason, previewBaseline }
  previewBaselineFallback: null,
  projectManifest: null,
  recipePath: "",
  lastSent: null, // { version, sentAt, edl }
  currentTime: 0,
  isPlaying: false,
  playbackRate: 1,
  skipDeletedPlayback: true,
  audioScrubEnabled: true,
  snapEnabled: true,
  clipboardItem: null,
  zoom: 1,
  timelineScrollLeft: 0,

  // Preview playback state (seam jump, ±2s window, or hold-to-replay)
  previewWindow: null, // { mode: "seam"|"window"|"hold", returnToSec, ... }

  // EDL state
  edl: {
    inSec: 0,
    outSec: 0,
    splits: [],
    deletedSegments: [],
    markers: [],
    annotations: [],
    crop: { enabled: false, preset: "9:16", x: 0.22, y: 0.0, w: 0.56, h: 1.0 },
    mirrorLineY: null,
    notes: "",
  },

  // Video overlay tool state
  overlayTool: "select", // "select" | "crop" | "rect" | "ellipse" | "line" | "arrow" | "freehand"
  drawColor: "#ef4444",
  strokeWidth: 2,
  showAllAnnotations: false,
  showSafeZones: false,
  selectedMarkerId: null,
  selectedAnnotationId: null,
  selectedMarkerIds: [],
  selectedAnnotationIds: [],
  drawingGroupAnnId: null,
  annPopupPosById: {},
  selectedDelimiter: null, // { kind: "in"|"out"|"split", splitIdx? }

  // Inspector & Export
  activeTab: "segments", // "segments" | "markers" | "annotations" | "export"
  exportMode: "accurate",
  exportQuality: "standard",
  exportAudioXfadeMs: 15,
  exportApplyCrop: false,
  exporting: false,
  lastExportResult: null,
  sendingToAgent: false,
  lastAgentResult: null,
};

let saveTimer = null;
let ctxTimer = null;
let toastTimer = null;
let lastContextText = "";
let rafId = null;

// Interactive drag state (non-rendered)
let tlDrag = null; // { kind: "in"|"out"|"split"|"scrub", splitIdx?, moved? }
let ovDrag = null; // { kind: "draw"|"move_ann"|"crop_move"|"crop_edge"|"mirror", ... }
let popDrag = null; // { annId, popupEl, wrapEl, startX, startY, origLeft, origTop, pointerId }
let timelineSeamButtons = []; // [{ segIndex, x0, y0, x1, y1 }]
let timelinePinHitboxes = { annBandBottom: 144, annotations: [], markers: [] };
let activeSnapSec = null;
let mountedMediaUrl = null;
let mountedMediaType = null;
let scrubBlipTimer = null;
let isAudioScrubBlip = false;
let holdPlaySeq = 0;
let playAttemptSeq = 0;
let trackSwitchSeq = 0;
let activeHoldBtn = null;

// EDL Undo/Redo history stack (in-memory, zero storage)
const HISTORY_MAX = 60;
let historyStack = [];
let historyIndex = -1;
let isApplyingHistory = false;
let lastHistoryTypingEl = null;
let lastHistoryTypingAt = 0;

const rootEl = document.getElementById("app");

// ---------------------------------------------------------------------------
// Formatting & Math Helpers
// ---------------------------------------------------------------------------
function esc(v) {
  return String(v ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function fmtTime(sec) {
  const s = Math.max(0, Number(sec) || 0);
  const m = Math.floor(s / 60);
  const rem = s - m * 60;
  return `${String(m).padStart(2, "0")}:${rem.toFixed(3).padStart(6, "0")}`;
}

function parseTimeInput(str, fallback = 0) {
  const s = String(str || "").trim();
  if (!s) return fallback;
  const parts = s.split(":");
  if (parts.length === 1) {
    const v = parseFloat(parts[0]);
    return Number.isFinite(v) ? Math.max(0, v) : fallback;
  }
  if (parts.length === 2) {
    const m = parseInt(parts[0], 10);
    const sec = parseFloat(parts[1]);
    if (Number.isFinite(m) && Number.isFinite(sec)) return Math.max(0, m * 60 + sec);
  }
  return fallback;
}

function clamp(v, lo, hi) {
  return Math.max(lo, Math.min(hi, v));
}

function extractPayload(result) {
  if (!result || typeof result !== "object") return null;
  if (result.structuredContent && typeof result.structuredContent === "object") {
    return result.structuredContent;
  }
  if (Array.isArray(result.content)) {
    for (const p of result.content) {
      if (p && p.type === "text" && typeof p.text === "string") {
        const t = p.text.trim();
        if (t.startsWith("{")) {
          try {
            return JSON.parse(t);
          } catch {
            // ignore
          }
        }
      }
    }
  }
  return null;
}

function showToast(text, tone = "info") {
  state.toast = { text, tone };
  renderToastOnly();
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => {
    state.toast = null;
    renderToastOnly();
  }, 3200);
}

function renderToastOnly() {
  let el = document.getElementById("vs-toast-node");
  if (!state.toast) {
    if (el) el.remove();
    return;
  }
  if (!el) {
    el = document.createElement("div");
    el.id = "vs-toast-node";
    document.body.appendChild(el);
  }
  el.className = `vs-toast ${state.toast.tone || ""}`;
  el.textContent = state.toast.text;
}

function getAnnotationShapes(ann) {
  if (!ann || typeof ann !== "object") return [];
  if (Array.isArray(ann.shapes) && ann.shapes.length > 0) return ann.shapes;
  return [ann];
}

function isTextBoxAnnotation(ann) {
  if (!ann || typeof ann !== "object") return false;
  if (ann.kind === "textbox" || ann.shape === "textbox") return true;
  return getAnnotationShapes(ann).some((s) => s && s.shape === "textbox");
}

function composeTextBoxLabel(ann) {
  if (!ann || typeof ann !== "object") return "";
  const t = String(ann.textToInsert || "").trim();
  const n = String(ann.agentNote || "").trim();
  if (t && n) return `Testo: "${t}" | Nota AI: ${n}`;
  if (t) return `Testo: "${t}"`;
  if (n) return `Nota AI: ${n}`;
  return "";
}

function isOnAnnotationFrame(ann, t = state.currentTime) {
  if (!ann) return false;
  const tol = Math.max(getFrameStep() * 0.6, 0.025);
  return Math.abs(t - getItemViewTime(ann)) <= tol;
}

function isOnMarkerTime(m, t = state.currentTime) {
  if (!m) return false;
  return Math.abs(t - getItemViewTime(m)) <= 0.15;
}

function formatAnnotationShapesSummary(ann) {
  if (isTextBoxAnnotation(ann)) return "Casella di testo";
  const shapes = getAnnotationShapes(ann);
  if (shapes.length <= 1) return shapes[0]?.shape || ann.shape || "rect";
  return `${shapes.length} forme (${shapes.map((s) => s.shape).join(", ")})`;
}

// ---------------------------------------------------------------------------
// Timeline Multi-Selection & EDL History (Undo / Redo) Helpers
// ---------------------------------------------------------------------------
function isAnnotationSelected(id) {
  return Boolean(id && (state.selectedAnnotationIds.includes(id) || state.selectedAnnotationId === id));
}

function isMarkerSelected(id) {
  return Boolean(id && (state.selectedMarkerIds.includes(id) || state.selectedMarkerId === id));
}

function syncPrimarySelectionFromSets() {
  const validAnnIds = new Set((state.edl.annotations || []).map((a) => a.id));
  const validMarkerIds = new Set((state.edl.markers || []).map((m) => m.id));
  state.selectedAnnotationIds = [...new Set(state.selectedAnnotationIds)].filter((id) => validAnnIds.has(id));
  state.selectedMarkerIds = [...new Set(state.selectedMarkerIds)].filter((id) => validMarkerIds.has(id));
  const total = state.selectedAnnotationIds.length + state.selectedMarkerIds.length;
  if (total === 1) {
    if (state.selectedAnnotationIds.length === 1) {
      state.selectedAnnotationId = state.selectedAnnotationIds[0];
      state.selectedMarkerId = null;
    } else {
      state.selectedMarkerId = state.selectedMarkerIds[0];
      state.selectedAnnotationId = null;
      state.drawingGroupAnnId = null;
    }
  } else {
    state.selectedAnnotationId = null;
    state.selectedMarkerId = null;
    if (total > 1) state.drawingGroupAnnId = null;
  }
}

function getMultiSelectionCount() {
  const count = state.selectedAnnotationIds.length + state.selectedMarkerIds.length;
  if (count > 0) return count;
  return (state.selectedAnnotationId ? 1 : 0) + (state.selectedMarkerId ? 1 : 0);
}

function hasMultiSelection() {
  return getMultiSelectionCount() > 1;
}

function hasAnyTimelineSelection() {
  return getMultiSelectionCount() > 0;
}

function getSelectedTimelineItems() {
  if (state.selectedAnnotationIds.length === 0 && state.selectedAnnotationId) {
    state.selectedAnnotationIds = [state.selectedAnnotationId];
  }
  if (state.selectedMarkerIds.length === 0 && state.selectedMarkerId) {
    state.selectedMarkerIds = [state.selectedMarkerId];
  }
  syncPrimarySelectionFromSets();
  const annSet = new Set(state.selectedAnnotationIds);
  const mkSet = new Set(state.selectedMarkerIds);
  const annotations = (state.edl.annotations || [])
    .filter((a) => annSet.has(a.id))
    .sort((a, b) => a.timeSec - b.timeSec);
  const markers = (state.edl.markers || [])
    .filter((m) => mkSet.has(m.id))
    .sort((a, b) => a.timeSec - b.timeSec);
  return { annotations, markers, total: annotations.length + markers.length };
}

function clearTimelineSelection() {
  state.selectedAnnotationId = null;
  state.selectedMarkerId = null;
  state.selectedAnnotationIds = [];
  state.selectedMarkerIds = [];
  state.drawingGroupAnnId = null;
}

function setSingleAnnotationSelection(id) {
  state.selectedAnnotationIds = id ? [id] : [];
  state.selectedMarkerIds = [];
  state.selectedAnnotationId = id || null;
  state.selectedMarkerId = null;
}

function setSingleMarkerSelection(id) {
  state.selectedMarkerIds = id ? [id] : [];
  state.selectedAnnotationIds = [];
  state.selectedMarkerId = id || null;
  state.selectedAnnotationId = null;
  state.drawingGroupAnnId = null;
}

function toggleAnnotationSelection(id) {
  if (!id) return;
  if (state.selectedAnnotationIds.length === 0 && state.selectedAnnotationId) {
    state.selectedAnnotationIds = [state.selectedAnnotationId];
  }
  if (state.selectedMarkerIds.length === 0 && state.selectedMarkerId) {
    state.selectedMarkerIds = [state.selectedMarkerId];
  }
  const idx = state.selectedAnnotationIds.indexOf(id);
  if (idx >= 0) {
    state.selectedAnnotationIds.splice(idx, 1);
  } else {
    state.selectedAnnotationIds.push(id);
  }
  syncPrimarySelectionFromSets();
}

function toggleMarkerSelection(id) {
  if (!id) return;
  if (state.selectedAnnotationIds.length === 0 && state.selectedAnnotationId) {
    state.selectedAnnotationIds = [state.selectedAnnotationId];
  }
  if (state.selectedMarkerIds.length === 0 && state.selectedMarkerId) {
    state.selectedMarkerIds = [state.selectedMarkerId];
  }
  const idx = state.selectedMarkerIds.indexOf(id);
  if (idx >= 0) {
    state.selectedMarkerIds.splice(idx, 1);
  } else {
    state.selectedMarkerIds.push(id);
  }
  syncPrimarySelectionFromSets();
}

function deleteSelectedTimelineItems() {
  const { annotations, markers, total } = getSelectedTimelineItems();
  if (total === 0) return false;
  const annIds = new Set(annotations.map((a) => a.id));
  const mkIds = new Set(markers.map((m) => m.id));
  if (annIds.size > 0) {
    state.edl.annotations = state.edl.annotations.filter((a) => !annIds.has(a.id));
    for (const id of annIds) delete state.annPopupPosById[id];
  }
  if (mkIds.size > 0) {
    state.edl.markers = state.edl.markers.filter((m) => !mkIds.has(m.id));
    for (const id of mkIds) delete state.annPopupPosById[`marker:${id}`];
  }
  clearTimelineSelection();
  markDirtyAndSync();
  render();
  if (total > 1) showToast(`Eliminati ${total} elementi`, "info");
  return true;
}

function canUndoEdl() {
  return historyIndex > 0;
}

function canRedoEdl() {
  return historyIndex >= 0 && historyIndex < historyStack.length - 1;
}

function updateHistoryButtonsUI() {
  const undoBtn = document.getElementById("vs-btn-undo");
  if (undoBtn) undoBtn.disabled = !canUndoEdl();
  const redoBtn = document.getElementById("vs-btn-redo");
  if (redoBtn) redoBtn.disabled = !canRedoEdl();
}

function resetEdlHistory() {
  historyStack = [JSON.stringify(state.edl)];
  historyIndex = 0;
  lastHistoryTypingEl = null;
  lastHistoryTypingAt = 0;
  updateHistoryButtonsUI();
}

function recordEdlSnapshot() {
  if (isApplyingHistory || !state.meta) return;
  const snap = JSON.stringify(state.edl);
  if (historyIndex >= 0 && historyStack[historyIndex] === snap) return;
  if (historyIndex < historyStack.length - 1) {
    historyStack = historyStack.slice(0, historyIndex + 1);
  }
  const activeEl = document.activeElement;
  const isTyping =
    Boolean(activeEl) &&
    (activeEl.tagName === "TEXTAREA" || (activeEl.tagName === "INPUT" && activeEl.type !== "range"));
  const now = Date.now();
  if (isTyping && lastHistoryTypingEl === activeEl && now - lastHistoryTypingAt < 1200 && historyIndex > 0) {
    historyStack[historyIndex] = snap;
    lastHistoryTypingAt = now;
  } else {
    historyStack.push(snap);
    if (historyStack.length > HISTORY_MAX) {
      historyStack.shift();
    }
    historyIndex = historyStack.length - 1;
    lastHistoryTypingEl = isTyping ? activeEl : null;
    lastHistoryTypingAt = isTyping ? now : 0;
  }
  updateHistoryButtonsUI();
}

function undoEdl() {
  if (!canUndoEdl()) return false;
  isApplyingHistory = true;
  historyIndex -= 1;
  state.edl = JSON.parse(historyStack[historyIndex]);
  syncPrimarySelectionFromSets();
  lastHistoryTypingEl = null;
  lastHistoryTypingAt = 0;
  isApplyingHistory = false;
  markDirtyAndSync({ skipHistory: true });
  render();
  showToast("Modifica annullata (Ctrl+Z)", "info");
  return true;
}

function redoEdl() {
  if (!canRedoEdl()) return false;
  isApplyingHistory = true;
  historyIndex += 1;
  state.edl = JSON.parse(historyStack[historyIndex]);
  syncPrimarySelectionFromSets();
  lastHistoryTypingEl = null;
  lastHistoryTypingAt = 0;
  isApplyingHistory = false;
  markDirtyAndSync({ skipHistory: true });
  render();
  showToast("Modifica ripristinata (Ctrl+Y)", "info");
  return true;
}

function getSegments() {
  const dur = state.meta?.duration || 0;
  if (dur <= 0) return [];
  const inSec = clamp(Number(state.edl.inSec || 0), 0, dur);
  const outSec = clamp(Number(state.edl.outSec || dur), inSec + 0.01, dur);
  const splits = [...new Set((state.edl.splits || []).map((x) => Number(x.toFixed(3))))]
    .filter((s) => s > inSec + 0.02 && s < outSec - 0.02)
    .sort((a, b) => a - b);
  const bounds = [inSec, ...splits, outSec];
  const delSet = new Set(state.edl.deletedSegments || []);
  const segs = [];
  for (let i = 0; i < bounds.length - 1; i++) {
    const startSec = Number(bounds[i].toFixed(3));
    const endSec = Number(bounds[i + 1].toFixed(3));
    segs.push({
      index: i,
      startSec,
      endSec,
      durationSec: Number((endSec - startSec).toFixed(3)),
      deleted: delSet.has(i),
    });
  }
  return segs;
}

function getNetDuration() {
  return getSegments()
    .filter((s) => !s.deleted)
    .reduce((acc, s) => acc + s.durationSec, 0);
}

function getMediaEl() {
  return document.getElementById("vs-media-el");
}

function getFrameStep() {
  if (state.meta?.mediaType === "video" && state.meta.fps > 0) {
    return 1 / state.meta.fps;
  }
  return 0.02; // 20ms for audio
}

function getCurrentFrameNumber() {
  if (state.meta?.mediaType !== "video" || !state.meta.fps) return 0;
  return Math.round(state.currentTime * state.meta.fps);
}

// ---------------------------------------------------------------------------
// Server Persistence & Model Context Sync
// ---------------------------------------------------------------------------
function markDirtyAndSync({ skipHistory = false } = {}) {
  if (!skipHistory) recordEdlSnapshot();
  state.saveStatus = "dirty";
  clearTimeout(saveTimer);
  saveTimer = setTimeout(saveProjectNow, 400);

  clearTimeout(ctxTimer);
  ctxTimer = setTimeout(syncModelContextNow, 650);
}

async function saveProjectNow() {
  if (!state.meta?.sourcePath) return;
  state.saveStatus = "saving";
  try {
    const res = await callBackendTool("vs_app_save_project", {
      path: state.meta.sourcePath,
      edl: state.edl,
    });
    const payload = extractPayload(res);
    state.saveStatus = payload?.ok ? "saved" : "error";
    if (payload?.savedAt) state.edlUpdatedAt = payload.savedAt;
  } catch {
    state.saveStatus = "error";
  }
  const statusLbl =
    state.saveStatus === "saved"
      ? "Salvato"
      : state.saveStatus === "saving"
      ? "Salvataggio..."
      : state.saveStatus === "error"
      ? "Errore salvataggio"
      : "Modificato";
  const badge = document.getElementById("vs-save-badge");
  if (badge) badge.textContent = statusLbl;
  const dot = document.getElementById("vs-save-dot");
  if (dot) {
    dot.className = `vs-save-dot ${state.saveStatus}`;
    dot.title = statusLbl;
  }
}

function buildCompactContextSummary() {
  if (!state.meta) return "";
  const segs = getSegments();
  const kept = segs.filter((s) => !s.deleted);
  const deleted = segs.filter((s) => s.deleted);
  const lines = [
    `[Video & Audio Studio] File: ${state.meta.sourcePath} (${state.meta.mediaType}, durata ${fmtTime(state.meta.duration)}, netta ${fmtTime(getNetDuration())})`,
    `In: ${fmtTime(state.edl.inSec)} | Out: ${fmtTime(state.edl.outSec)} | Spezzoni mantenuti: ${kept.length} | Eliminati (X): ${deleted.length}`,
  ];
  if (deleted.length > 0) {
    lines.push("Da eliminare: " + deleted.map((s) => `${fmtTime(s.startSec)}-${fmtTime(s.endSec)}`).join(", "));
  }
  if (state.edl.crop?.enabled && state.meta.width > 0) {
    const W = state.meta.width;
    const H = state.meta.height;
    const cx = Math.round(state.edl.crop.x * W);
    const cy = Math.round(state.edl.crop.y * H);
    const cw = Math.round(state.edl.crop.w * W);
    const ch = Math.round(state.edl.crop.h * H);
    lines.push(`Crop (${state.edl.crop.preset}): x=${cx}, y=${cy}, w=${cw}, h=${ch}`);
  }
  if (state.edl.mirrorLineY != null && state.meta.height > 0) {
    lines.push(`Linea Specchio Y: ${Math.round(state.edl.mirrorLineY * state.meta.height)}px`);
  }
  if (state.edl.markers.length > 0) {
    const pv = isPreviewActive() ? Number(state.preview?.previewVersion || 0) : 0;
    lines.push(
      "Marker: " +
        state.edl.markers
          .map((m) => {
            const pNote =
              pv && Number.isFinite(m.previewTimeSec) && (!m.previewVersion || m.previewVersion === pv) && Math.abs(m.previewTimeSec - m.timeSec) > 0.005
                ? ` (preview ${fmtTime(m.previewTimeSec)})`
                : "";
            return `${m.id} @${fmtTime(m.timeSec)}${pNote} [${m.category}] ${m.text || m.title || ""}`.trim();
          })
          .join(" ; ")
    );
  }
  if (state.edl.annotations.length > 0) {
    const pv = isPreviewActive() ? Number(state.preview?.previewVersion || 0) : 0;
    lines.push(
      "Annotazioni grafiche: " +
        state.edl.annotations
          .map((a) => {
            const pNote =
              pv && Number.isFinite(a.previewTimeSec) && (!a.previewVersion || a.previewVersion === pv) && Math.abs(a.previewTimeSec - a.timeSec) > 0.005
                ? ` (preview ${fmtTime(a.previewTimeSec)})`
                : "";
            if (isTextBoxAnnotation(a)) {
              const parts = [];
              if (a.textToInsert) parts.push(`Testo: "${a.textToInsert}"`);
              if (a.agentNote) parts.push(`Nota AI: ${a.agentNote}`);
              return `${a.id} (Casella di testo, ${a.color}) @${fmtTime(a.startSec)}-${fmtTime(a.endSec)}${pNote}${parts.length ? ` | ${parts.join(" | ")}` : ""}`.trim();
            }
            return `${a.id} (${formatAnnotationShapesSummary(a)}, ${a.color}) @${fmtTime(a.startSec)}-${fmtTime(a.endSec)}${pNote}: ${a.label || ""}`.trim();
          })
          .join(" ; ")
    );
  }
  return lines.join("\n");
}

function syncModelContextNow() {
  if (!state.hostCaps.canUpdateContext || !state.meta) return;
  const text = buildCompactContextSummary();
  if (!text || text === lastContextText) return;
  lastContextText = text;
  try {
    const p = app.updateModelContext({ content: [{ type: "text", text }] });
    if (p && typeof p.catch === "function") p.catch(() => {});
  } catch {
    // silent no-op
  }
}

// ---------------------------------------------------------------------------
// Media Loading & Initialization
// ---------------------------------------------------------------------------
function initEdlForMeta(meta, savedEdl) {
  state.annPopupPosById = {};
  const dur = meta.duration || 0;
  if (savedEdl && typeof savedEdl === "object") {
    state.edl = {
      inSec: clamp(Number(savedEdl.inSec ?? 0), 0, dur),
      outSec: clamp(Number(savedEdl.outSec ?? dur), 0.01, dur) || dur,
      splits: Array.isArray(savedEdl.splits) ? savedEdl.splits : [],
      deletedSegments: Array.isArray(savedEdl.deletedSegments) ? savedEdl.deletedSegments : [],
      markers: Array.isArray(savedEdl.markers) ? savedEdl.markers : [],
      annotations: Array.isArray(savedEdl.annotations) ? savedEdl.annotations : [],
      crop: savedEdl.crop && typeof savedEdl.crop === "object"
        ? { enabled: Boolean(savedEdl.crop.enabled), preset: savedEdl.crop.preset || "9:16", x: savedEdl.crop.x ?? 0.22, y: savedEdl.crop.y ?? 0, w: savedEdl.crop.w ?? 0.56, h: savedEdl.crop.h ?? 1 }
        : { enabled: false, preset: "9:16", x: 0.22, y: 0.0, w: 0.56, h: 1.0 },
      mirrorLineY: savedEdl.mirrorLineY ?? null,
      notes: String(savedEdl.notes || ""),
    };
  } else {
    state.edl = {
      inSec: 0,
      outSec: dur,
      splits: [],
      deletedSegments: [],
      markers: [],
      annotations: [],
      crop: { enabled: false, preset: "9:16", x: 0.22, y: 0.0, w: 0.56, h: 1.0 },
      mirrorLineY: null,
      notes: "",
    };
  }
  resetEdlHistory();
}

async function openMediaPath(filePath, initialMode = "") {
  const p = String(filePath || "").trim().replace(/^["']|["']$/g, "");
  if (!p) {
    showToast("Inserisci un percorso file valido.", "error");
    return;
  }
  state.loading = true;
  state.error = "";
  render();
  try {
    const res = await callBackendTool("vs_app_load_media", { path: p });
    const payload = extractPayload(res);
    if (!payload || !payload.ok) {
      state.loading = false;
      state.error = payload?.error || "Impossibile caricare il file.";
      showToast(state.error, "error");
      render();
      return;
    }
    state.meta = payload.meta;
    state.waveform = payload.waveform;
    state.lastExportResult = null;
    state.lastAgentResult = null;
    state.mediaUrl = resolveSidecarUrl(payload.mediaUrl);
    state.viewTrack = "source";
    state.preview = payload.preview
      ? { ...payload.preview, previewUrl: resolveSidecarUrl(payload.preview.previewUrl) }
      : null;
    state.projectManifest = payload.manifest || null;
    state.recipePath = payload.recipePath || "";
    state.lastSent = payload.lastSent || null;
    state.currentTime = 0;
    state.isPlaying = false;
    state.zoom = 1;
    state.lastExportResult = null;
    clearTimelineSelection();
    initEdlForMeta(payload.meta, payload.edl);
    state.previewBaselineFallback = buildFallbackPreviewBaseline(state.preview, state.lastSent, state.edl);
    state.edlUpdatedAt = payload.edlUpdatedAt || null;
    if (initialMode === "crop") {
      state.overlayTool = "crop";
      state.edl.crop.enabled = true;
    } else if (initialMode === "annotate") {
      state.overlayTool = "rect";
      state.activeTab = "annotations";
    }
    state.viewMode = "studio";
    state.loading = false;
    state.saveStatus = "saved";
    render();
    syncModelContextNow();
  } catch (err) {
    state.loading = false;
    state.error = err?.message || "Errore durante il caricamento.";
    showToast(state.error, "error");
    render();
  }
}

async function refreshFilePicker(dir = "", explicitBrowse = false) {
  const cleanDir = String(dir || "").trim().replace(/^["']|["']$/g, "");
  try {
    const res = await callBackendTool(
      "vs_app_list_recent",
      cleanDir ? { dir: cleanDir } : {}
    );
    const payload = extractPayload(res);
    if (payload?.ok) {
      state.recent = payload.recent || [];
      state.files = payload.files || [];
      state.currentDir = payload.currentDir || cleanDir;
      state.dirInput = state.currentDir;
      state.error = "";
      if (explicitBrowse) {
        showToast(
          state.files.length > 0
            ? `Cartella caricata: ${state.files.length} file media trovati.`
            : "Cartella aperta: nessun file video/audio trovato qui.",
          "info"
        );
      }
    } else if (payload && payload.ok === false) {
      state.recent = payload.recent || state.recent;
      state.files = [];
      state.dirInput = cleanDir;
      showToast(payload.error || "Cartella non trovata.", "error");
    }
  } catch (err) {
    if (explicitBrowse) {
      showToast(err?.message || "Impossibile esplorare la cartella.", "error");
    }
  }
  state.viewMode = "picker";
  state.loading = false;
  render();
}

async function pickNativePath(kind = "file") {
  if (state.pickingPath) return;
  const dirInp = document.getElementById("vs-dir-input");
  const pathInp = document.getElementById("vs-path-input");
  if (dirInp) state.dirInput = dirInp.value;
  if (pathInp) state.pathInput = pathInp.value;

  const initialDir =
    kind === "folder"
      ? (state.dirInput || state.currentDir || "")
      : (state.pathInput || state.currentDir || "");

  state.pickingPath = true;
  render();
  try {
    const res = await callBackendTool("vs_app_pick_path", {
      kind,
      initial_dir: initialDir,
    });
    const payload = extractPayload(res);
    state.pickingPath = false;
    if (!payload || !payload.ok) {
      showToast(payload?.error || "Impossibile aprire la finestra di selezione.", "error");
      render();
      return;
    }
    if (payload.cancelled || !payload.path) {
      render();
      return;
    }
    if (kind === "folder") {
      state.dirInput = payload.path;
      await refreshFilePicker(payload.path, true);
    } else {
      state.pathInput = payload.path;
      await openMediaPath(payload.path);
    }
  } catch (err) {
    state.pickingPath = false;
    showToast(err?.message || "Errore apertura finestra di selezione.", "error");
    render();
  }
}

// ---------------------------------------------------------------------------
// Playback, Seeking, Seam Preview & RAF Loop
// ---------------------------------------------------------------------------
function centerTimelineOnTime(sec = state.currentTime) {
  const scrollWrap = document.getElementById("vs-timeline-scroll");
  const canvas = document.getElementById("vs-timeline-canvas");
  const dur = state.meta?.duration || 0;
  if (!scrollWrap || !canvas || dur <= 0) return;
  const px = (clamp(sec, 0, dur) / dur) * canvas.width;
  const maxScroll = Math.max(0, canvas.width - scrollWrap.clientWidth);
  const targetScroll = clamp(px - scrollWrap.clientWidth / 2, 0, maxScroll);
  scrollWrap.scrollLeft = targetScroll;
  state.timelineScrollLeft = targetScroll;
}

function setZoomCenteredOnCursor(newZoom) {
  state.zoom = clamp(Number(Number(newZoom).toFixed(2)) || 1, 1, 40);
  const zLbl = document.getElementById("vs-zoom-label");
  if (zLbl) zLbl.textContent = `${state.zoom.toFixed(1)}x`;
  const zSlider = document.getElementById("vs-zoom-slider");
  if (zSlider) zSlider.value = String(state.zoom);
  drawTimeline();
  centerTimelineOnTime(state.currentTime);
}

function cancelAudioScrubBlip() {
  const wasBlip = isAudioScrubBlip;
  clearTimeout(scrubBlipTimer);
  scrubBlipTimer = null;
  isAudioScrubBlip = false;
  return wasBlip;
}

function playAudioScrubBlip(targetSec, durationMs = 75) {
  if (!state.audioScrubEnabled) return;
  const el = getMediaEl();
  if (!el || (state.isPlaying && !isAudioScrubBlip)) return;
  clearTimeout(scrubBlipTimer);
  isAudioScrubBlip = true;
  try {
    el.playbackRate = 1;
    el.currentTime = targetSec;
    const p = el.play();
    if (p && typeof p.catch === "function") p.catch(() => {});
  } catch {
    isAudioScrubBlip = false;
    return;
  }
  scrubBlipTimer = setTimeout(() => {
    try {
      el.pause();
      el.currentTime = state.currentTime;
    } catch {
      // ignore
    }
    isAudioScrubBlip = false;
    scrubBlipTimer = null;
  }, durationMs);
}

function stopPreviewAndRestore() {
  const el = getMediaEl();
  const pw = state.previewWindow;
  state.previewWindow = null;
  if (el && !el.paused) {
    try {
      el.pause();
    } catch {
      // ignore
    }
  }
  if (pw && Number.isFinite(pw.returnToSec)) {
    seekTo(pw.returnToSec);
  }
}

function startHoldReplay(targetSec = state.currentTime, preSec = 1.0, returnToSec = state.currentTime, btnEl = null) {
  if (state.previewWindow?.mode === "hold") return;
  const el = getMediaEl();
  const dur = state.meta?.duration || 0;
  if (!el || dur <= 0) return;
  const seq = ++holdPlaySeq;
  const start = clamp(targetSec - preSec, 0, dur);
  state.previewWindow = { mode: "hold", returnToSec };
  if (btnEl) {
    activeHoldBtn = btnEl;
    btnEl.classList.add("vs-btn-active");
  }
  el.playbackRate = state.playbackRate;
  el.currentTime = start;
  state.currentTime = start;
  const p = el.play();
  if (p && typeof p.then === "function") {
    p.then(() => {
      if (seq !== holdPlaySeq && !state.isPlaying) {
        try {
          el.pause();
          el.currentTime = returnToSec;
        } catch {
          // ignore
        }
      }
    }).catch(() => {});
  }
}

function startSmartCue(btnEl = null) {
  const isPreRollContext =
    (state.selectedDelimiter?.kind === "split" ||
      state.selectedDelimiter?.kind === "out" ||
      Boolean(state.selectedMarkerId)) &&
    state.currentTime > state.edl.inSec + 0.05;
  const preSec = isPreRollContext ? Math.min(1.0, state.currentTime - state.edl.inSec) : 0;
  startHoldReplay(state.currentTime, preSec, state.currentTime, btnEl);
}

function stopHoldReplay() {
  holdPlaySeq += 1;
  if (activeHoldBtn) {
    activeHoldBtn.classList.remove("vs-btn-active");
    activeHoldBtn = null;
  }
  if (state.previewWindow?.mode === "hold") {
    stopPreviewAndRestore();
  }
}

function seekTo(sec) {
  const dur = getActiveDuration() || 0;
  const target = clamp(Number(sec) || 0, 0, dur);
  state.currentTime = target;
  const el = getMediaEl();
  if (el && Number.isFinite(target)) {
    try {
      el.currentTime = target;
    } catch {
      // ignore
    }
  }

  // Auto-deselect single annotation/marker when cursor moves away from their timestamp
  // (preserve multi-selection so users can scrub/play and paste at another timestamp)
  let selChanged = false;
  let annChanged = false;
  if (!hasMultiSelection()) {
    if (state.selectedAnnotationId) {
      const ann = state.edl.annotations.find((a) => a.id === state.selectedAnnotationId);
      if (!ann || !isOnAnnotationFrame(ann, target)) {
        state.selectedAnnotationId = null;
        state.selectedAnnotationIds = [];
        selChanged = true;
        annChanged = true;
      }
    }
    if (state.drawingGroupAnnId) {
      const grp = state.edl.annotations.find((a) => a.id === state.drawingGroupAnnId);
      if (!grp || !isOnAnnotationFrame(grp, target)) {
        state.drawingGroupAnnId = null;
        selChanged = true;
        annChanged = true;
      }
    }
    if (state.selectedMarkerId) {
      const mk = state.edl.markers.find((m) => m.id === state.selectedMarkerId);
      if (!mk || !isOnMarkerTime(mk, target)) {
        state.selectedMarkerId = null;
        state.selectedMarkerIds = [];
        selChanged = true;
        annChanged = true;
      }
    }
  }

  updateLiveTimeUI();
  drawTimeline();
  if (state.zoom > 1 && !tlDrag) {
    const scrollWrap = document.getElementById("vs-timeline-scroll");
    const canvas = document.getElementById("vs-timeline-canvas");
    if (scrollWrap && canvas && dur > 0) {
      const px = (target / dur) * canvas.width;
      const left = scrollWrap.scrollLeft;
      const right = left + scrollWrap.clientWidth;
      if (px < left + 24 || px > right - 24) {
        centerTimelineOnTime(target);
      }
    }
  }
  drawVideoOverlay();
  const openPop = document.getElementById("vs-ann-popover");
  const openPopKind = openPop?.dataset?.annPopKind || "annotation";
  const openPopId = openPop?.dataset?.annPopId;
  let stalePopup = false;
  if (openPop) {
    if (openPopKind === "marker") {
      const mk = openPopId ? state.edl.markers.find((m) => m.id === openPopId) : null;
      stalePopup = !mk || !isOnMarkerTime(mk, target) || openPopId !== state.selectedMarkerId;
    } else {
      const openPopAnn = openPopId ? state.edl.annotations.find((a) => a.id === openPopId) : null;
      const activeAnnId = state.selectedAnnotationId || state.drawingGroupAnnId;
      stalePopup = !openPopAnn || !isOnAnnotationFrame(openPopAnn, target) || openPopId !== activeAnnId;
    }
  }
  if (annChanged || stalePopup) {
    syncStageAnnotationComposer();
  }
  if (selChanged) {
    if (!tlDrag) {
      const insEl = document.getElementById("vs-inspector-mount");
      if (insEl) {
        insEl.innerHTML = renderInspector();
        autoSizeAllInspectorFields();
      }
    } else {
      tlDrag.selChanged = true;
    }
  }
}

function findNextKeptTime(sec) {
  const segs = getSegments();
  for (const s of segs) {
    if (s.deleted) continue;
    if (sec <= s.startSec + 0.015) return s.startSec;
    if (sec < s.endSec - 0.015) return sec;
  }
  return null;
}

function syncPlayButtonIcon(playing) {
  state.isPlaying = Boolean(playing);
  const btn = document.querySelector('[data-action="toggle-play"]');
  if (btn) btn.innerHTML = ico(playing ? "pause" : "play");
}

function togglePlay() {
  const el = getMediaEl();
  if (!el) return;
  const wasScrubBlip = cancelAudioScrubBlip();
  holdPlaySeq += 1;
  state.previewWindow = null;
  const shouldPlay = el.paused || wasScrubBlip;
  if (shouldPlay) {
    const seq = ++playAttemptSeq;
    if (isPreviewActive()) {
      const activeDur = getActiveDuration();
      if (activeDur > 0 && state.currentTime >= activeDur - 0.05) {
        el.currentTime = 0;
        state.currentTime = 0;
      }
    } else if (state.skipDeletedPlayback) {
      let startTarget = null;
      if (state.currentTime < state.edl.inSec - 0.015 || state.currentTime >= state.edl.outSec - 0.015) {
        startTarget = findNextKeptTime(state.edl.inSec);
      } else {
        startTarget = findNextKeptTime(state.currentTime);
        if (startTarget === null) {
          startTarget = findNextKeptTime(state.edl.inSec);
        }
      }
      if (startTarget === null) {
        showToast("Nessuno spezzone attivo da riprodurre (tutti eliminati).", "info");
        return;
      }
      if (Math.abs(startTarget - state.currentTime) > 0.015) {
        el.currentTime = startTarget;
        state.currentTime = startTarget;
      }
    }
    const attemptPlay = (allowRetry = true) => {
      if (seq !== playAttemptSeq) return;
      el.playbackRate = state.playbackRate;
      if (el.error || el.networkState === 3) {
        const curSrc = el.currentSrc || el.src || "";
        if (IS_SIDECAR_MODE && curSrc.startsWith("http://127.0.0.1:") && !el.dataset.gwFallback) {
          try {
            const u = new URL(curSrc);
            el.dataset.gwFallback = "1";
            el.src = resolveSidecarUrl(`${u.pathname}${u.search}`);
          } catch {
            // ignore
          }
        }
        const onCanPlay = () => {
          el.removeEventListener("canplay", onCanPlay);
          if (seq === playAttemptSeq) attemptPlay(false);
        };
        el.addEventListener("canplay", onCanPlay, { once: true });
        try {
          el.load();
        } catch {
          // ignore
        }
        return;
      }
      let p;
      try {
        p = el.play();
      } catch (err) {
        syncPlayButtonIcon(false);
        showToast(
          `Impossibile avviare la riproduzione (${err?.name || "Errore"}: ${err?.message || "media non pronto"} · rs=${el.readyState}/ns=${el.networkState}).`,
          "error"
        );
        return;
      }
      if (p && typeof p.catch === "function") {
        p.catch((err) => {
          if (seq !== playAttemptSeq) return;
          if (err?.name === "AbortError" && allowRetry) {
            setTimeout(() => {
              if (seq === playAttemptSeq && el.paused) attemptPlay(false);
            }, 50);
            return;
          }
          syncPlayButtonIcon(false);
          showToast(
            `Impossibile avviare la riproduzione (${err?.name || "Errore"}: ${err?.message || "media non pronto"} · rs=${el.readyState}/ns=${el.networkState}).`,
            "error"
          );
        });
      }
    };
    attemptPlay(true);
  } else {
    playAttemptSeq += 1;
    el.pause();
    syncPlayButtonIcon(false);
  }
}

function previewSeam(segIndex) {
  const segs = getSegments();
  const idx = segs.findIndex((s) => s.index === segIndex);
  const el = getMediaEl();
  if (idx < 0 || !el) return;
  // Merge contiguous deleted segments around idx
  let first = idx;
  let last = idx;
  while (first > 0 && segs[first - 1].deleted) first -= 1;
  while (last < segs.length - 1 && segs[last + 1].deleted) last += 1;
  const gapStart = segs[first].startSec;
  const gapEnd = segs[last].endSec;
  const dur = state.meta?.duration || 0;
  const preStart = Math.max(state.edl.inSec, gapStart - 2.0);
  const postEnd = Math.min(state.edl.outSec || dur, gapEnd + 2.0);
  const returnToSec = state.currentTime;
  state.previewWindow = {
    mode: "seam",
    returnToSec,
    cutStart: gapStart,
    cutEnd: gapEnd,
    postEnd,
    jumped: false,
  };
  el.playbackRate = state.playbackRate;
  el.currentTime = preStart;
  state.currentTime = preStart;
  el.play().catch(() => {});
  showToast(`Anteprima giunzione: salto ${fmtTime(gapStart)} → ${fmtTime(gapEnd)}`, "info");
}

function previewNearestSeam() {
  const deleted = getSegments().filter((s) => s.deleted);
  if (deleted.length === 0) {
    showToast("Nessuno spezzone marcato con ✕: clicca uno spezzone sulla timeline per eliminarlo.", "info");
    return;
  }
  const t = state.currentTime;
  let best = deleted[0];
  let bestDist = Infinity;
  for (const s of deleted) {
    const d = Math.min(Math.abs(t - s.startSec), Math.abs(t - s.endSec));
    if (d < bestDist) {
      bestDist = d;
      best = s;
    }
  }
  previewSeam(best.index);
}

function previewAround(targetSec, preSec = 2.0, postSec = 2.0) {
  const el = getMediaEl();
  const dur = state.meta?.duration || 0;
  if (!el || dur <= 0) return;
  const returnToSec = targetSec;
  const start = clamp(targetSec - preSec, 0, dur);
  const stopAt = clamp(targetSec + postSec, start + 0.1, dur);
  state.previewWindow = { mode: "window", returnToSec, stopAt };
  el.playbackRate = state.playbackRate;
  el.currentTime = start;
  state.currentTime = start;
  el.play().catch(() => {});
  const lbl = postSec > 0 ? `Replay ±${preSec}s attorno a ${fmtTime(targetSec)}` : `Replay ultimi ${preSec}s fino a ${fmtTime(targetSec)}`;
  showToast(lbl, "info");
}

function previewLast2s(endSec) {
  previewAround(endSec, 1.0, 0.0);
}

function startPlaybackLoop() {
  if (rafId) cancelAnimationFrame(rafId);
  const tick = () => {
    const el = getMediaEl();
    if (el && !el.paused && !isAudioScrubBlip) {
      const t = el.currentTime;
      state.currentTime = t;

      const pw = state.previewWindow;
      if (pw && pw.mode === "seam") {
        if (!pw.jumped && t >= pw.cutStart - 0.015) {
          pw.jumped = true;
          el.currentTime = pw.cutEnd;
          state.currentTime = pw.cutEnd;
        } else if (pw.jumped && t >= pw.postEnd) {
          stopPreviewAndRestore();
        }
      } else {
        if (!isPreviewActive()) {
          if (state.skipDeletedPlayback) {
            if (!pw && t < state.edl.inSec - 0.015) {
              const firstKept = findNextKeptTime(state.edl.inSec);
              if (firstKept !== null) {
                el.currentTime = firstKept;
                state.currentTime = firstKept;
              }
            } else {
              const segs = getSegments();
              for (const s of segs) {
                if (s.deleted && t >= s.startSec - 0.015 && t < s.endSec - 0.015) {
                  const nextKept = findNextKeptTime(s.endSec);
                  if (nextKept !== null) {
                    const jumpedDur = Math.max(0, nextKept - t);
                    el.currentTime = nextKept;
                    state.currentTime = nextKept;
                    if (pw && pw.mode === "window") {
                      pw.stopAt = Math.min(state.meta?.duration || pw.stopAt, pw.stopAt + jumpedDur);
                    }
                  } else if (pw) {
                    stopPreviewAndRestore();
                  } else {
                    el.pause();
                    el.currentTime = state.edl.outSec;
                    state.currentTime = state.edl.outSec;
                  }
                  break;
                }
              }
            }
          }
          if (pw && pw.mode === "window" && state.currentTime >= pw.stopAt) {
            stopPreviewAndRestore();
          } else if (state.skipDeletedPlayback && state.edl.outSec > 0 && state.currentTime >= state.edl.outSec) {
            if (pw) {
              stopPreviewAndRestore();
            } else {
              el.pause();
              el.currentTime = state.edl.outSec;
              state.currentTime = state.edl.outSec;
            }
          }
        } else if (pw && pw.mode === "window" && state.currentTime >= pw.stopAt) {
          stopPreviewAndRestore();
        }
      }

      if (!hasMultiSelection() && (state.selectedAnnotationId || state.drawingGroupAnnId || state.selectedMarkerId || document.getElementById("vs-ann-popover"))) {
        const viewCheckTime = state.currentTime;
        let annCleared = false;
        let markerCleared = false;
        if (state.selectedAnnotationId) {
          const ann = state.edl.annotations.find((a) => a.id === state.selectedAnnotationId);
          if (!ann || !isOnAnnotationFrame(ann, viewCheckTime)) {
            state.selectedAnnotationId = null;
            state.selectedAnnotationIds = [];
            annCleared = true;
          }
        }
        if (state.drawingGroupAnnId) {
          const grp = state.edl.annotations.find((a) => a.id === state.drawingGroupAnnId);
          if (!grp || !isOnAnnotationFrame(grp, viewCheckTime)) {
            state.drawingGroupAnnId = null;
            annCleared = true;
          }
        }
        if (state.selectedMarkerId) {
          const mk = state.edl.markers.find((m) => m.id === state.selectedMarkerId);
          if (!mk || !isOnMarkerTime(mk, viewCheckTime)) {
            state.selectedMarkerId = null;
            state.selectedMarkerIds = [];
            markerCleared = true;
          }
        }
        const openPop = document.getElementById("vs-ann-popover");
        if (openPop) {
          const popKind = openPop.dataset?.annPopKind || "annotation";
          const openPopId = openPop.dataset?.annPopId;
          if (popKind === "marker") {
            const mk = openPopId ? state.edl.markers.find((m) => m.id === openPopId) : null;
            if (!mk || !isOnMarkerTime(mk, viewCheckTime)) markerCleared = true;
          } else {
            const openPopAnn = openPopId ? state.edl.annotations.find((a) => a.id === openPopId) : null;
            if (!openPopAnn || !isOnAnnotationFrame(openPopAnn, viewCheckTime)) annCleared = true;
          }
        }
        if (annCleared || markerCleared) {
          syncStageAnnotationComposer();
          if (state.activeTab === "annotations" || state.activeTab === "markers") {
            const insEl = document.getElementById("vs-inspector-mount");
            if (insEl) {
              insEl.innerHTML = renderInspector();
              autoSizeAllInspectorFields();
            }
          }
        }
      }

      updateLiveTimeUI();
      drawTimeline();
      drawVideoOverlay();
    }
    rafId = requestAnimationFrame(tick);
  };
  rafId = requestAnimationFrame(tick);
}

function updateLiveTimeUI() {
  const tc = document.getElementById("vs-live-tc");
  if (tc) {
    const isVideo = state.meta?.mediaType === "video";
    const fNum = isVideo ? getCurrentFrameNumber() : 0;
    tc.innerHTML = `${fmtTime(state.currentTime)}${isVideo ? `<span class="vs-tc-frame vs-hide-narrow"> · #${fNum}</span>` : ""}`;
    tc.title = isVideo ? `Posizione corrente: ${fmtTime(state.currentTime)} (Frame #${fNum})` : `Posizione corrente: ${fmtTime(state.currentTime)}`;
  }
  const audioTc = document.getElementById("vs-audio-big-tc");
  if (audioTc) {
    audioTc.textContent = fmtTime(state.currentTime);
  }
  const audioHud = document.getElementById("vs-audio-hud");
  if (audioHud && state.meta?.mediaType === "audio") {
    const previewMode = isPreviewActive();
    const viewT = state.currentTime;
    const active = [];
    if (!previewMode || isPreviewMappingEditable()) {
      for (const m of state.edl.markers || []) {
        if (previewMode && !isAddedAfterPreview("marker", m)) continue;
        const elapsed = viewT - getItemViewTime(m);
        let alpha = 0;
        if (state.isPlaying && elapsed >= 0 && elapsed <= 2.2) {
          alpha = elapsed <= 0.9 ? 1 : clamp(1 - (elapsed - 0.9) / 1.3, 0, 1);
        } else if (!state.isPlaying && Math.abs(elapsed) <= 0.12) {
          alpha = 0.95;
        }
        if (alpha > 0.03) active.push({ m, alpha });
      }
    }
    audioHud.innerHTML = active
      .map(
        ({ m, alpha }) =>
          `<div class="vs-audio-hud-pill" style="opacity:${alpha.toFixed(2)};"><strong>${esc(m.id)}</strong> <span class="vs-muted">${esc(m.category)}</span>${m.text ? ` — ${esc(m.text.slice(0, 64))}` : ""}</div>`
      )
      .join("");
  }
}

// ---------------------------------------------------------------------------
// EDL Mutations: In/Out, Split, Toggle Delete, Markers, Annotations
// ---------------------------------------------------------------------------
function setInPoint(sec = state.currentTime) {
  const t = clamp(Number(sec.toFixed(3)), 0, Math.max(0, state.edl.outSec - 0.05));
  state.edl.inSec = t;
  state.edl.splits = state.edl.splits.filter((s) => s > t + 0.02 && s < state.edl.outSec - 0.02);
  markDirtyAndSync();
  render();
}

function setOutPoint(sec = state.currentTime) {
  const dur = state.meta?.duration || 0;
  const t = clamp(Number(sec.toFixed(3)), state.edl.inSec + 0.05, dur);
  state.edl.outSec = t;
  state.edl.splits = state.edl.splits.filter((s) => s > state.edl.inSec + 0.02 && s < t - 0.02);
  markDirtyAndSync();
  render();
}

function addSplitAt(sec = state.currentTime) {
  const t = Number(sec.toFixed(3));
  if (t <= state.edl.inSec + 0.03 || t >= state.edl.outSec - 0.03) {
    showToast("Posiziona il cursore tra In e Out per dividere.", "error");
    return;
  }
  if (state.edl.splits.some((s) => Math.abs(s - t) < 0.03)) {
    showToast("Esiste gia un taglio in questo punto.", "info");
    return;
  }
  state.edl.splits.push(t);
  state.edl.splits.sort((a, b) => a - b);
  markDirtyAndSync();
  render();
}

function removeSplitAt(idx) {
  state.edl.splits.splice(idx, 1);
  state.edl.deletedSegments = [];
  markDirtyAndSync();
  render();
}

function toggleSegmentDelete(segIndex) {
  const set = new Set(state.edl.deletedSegments || []);
  if (set.has(segIndex)) set.delete(segIndex);
  else set.add(segIndex);
  state.edl.deletedSegments = [...set].sort((a, b) => a - b);
  markDirtyAndSync();
  render();
}

function addTextMarker(sec) {
  if (isPreviewActive() && !isPreviewMappingEditable()) {
    showToast("Passa a Originale per aggiungere marker su un'anteprima con cambi di ritmo.", "info");
    return;
  }
  const previewMode = isPreviewActive();
  const hasExplicitSec = sec !== undefined && sec !== null && Number.isFinite(Number(sec));
  const srcDur = state.meta?.duration || 0;
  let timeSec;
  let previewAnchor = {};
  if (previewMode) {
    const viewDur = getActiveDuration();
    const rawViewSec = hasExplicitSec ? srcToOut(Number(sec)) : state.currentTime;
    const viewSec = clamp(rawViewSec, 0, viewDur || rawViewSec);
    const mappedSrc = outToSrc(viewSec);
    timeSec = Number(clamp(mappedSrc, 0, srcDur || mappedSrc).toFixed(3));
    previewAnchor = {
      previewTimeSec: Number(viewSec.toFixed(3)),
      previewVersion: Number(state.preview?.previewVersion || 1),
    };
  } else {
    const rawSrcSec = hasExplicitSec ? Number(sec) : state.currentTime;
    timeSec = Number(clamp(rawSrcSec, 0, srcDur || rawSrcSec).toFixed(3));
  }
  const frame = state.meta?.mediaType === "video" && state.meta.fps ? Math.round(timeSec * state.meta.fps) : 0;
  const m = {
    id: getNextMarkerId(),
    timeSec,
    ...previewAnchor,
    frame,
    category: "Nota",
    title: "",
    text: "",
    createdAt: new Date().toISOString(),
  };
  state.edl.markers.push(m);
  state.edl.markers.sort((a, b) => a.timeSec - b.timeSec);
  setSingleMarkerSelection(m.id);
  state.activeTab = "markers";
  markDirtyAndSync();
  render();
  setTimeout(() => {
    const stTa = document.querySelector(`[data-stage-marker-text="${m.id}"]`);
    if (stTa) {
      stTa.focus();
      autoSizeAnnField(stTa, true);
      return;
    }
    const ta = document.querySelector(`[data-marker-text="${m.id}"]`);
    if (ta) ta.focus();
  }, 30);
}

function deleteMarker(id) {
  state.edl.markers = state.edl.markers.filter((m) => m.id !== id);
  state.selectedMarkerIds = state.selectedMarkerIds.filter((mid) => mid !== id);
  if (state.selectedMarkerId === id) state.selectedMarkerId = null;
  syncPrimarySelectionFromSets();
  delete state.annPopupPosById[`marker:${id}`];
  markDirtyAndSync();
  render();
}

function deleteAnnotation(id) {
  state.edl.annotations = state.edl.annotations.filter((a) => a.id !== id);
  state.selectedAnnotationIds = state.selectedAnnotationIds.filter((aid) => aid !== id);
  if (state.selectedAnnotationId === id) state.selectedAnnotationId = null;
  if (state.drawingGroupAnnId === id) state.drawingGroupAnnId = null;
  syncPrimarySelectionFromSets();
  delete state.annPopupPosById[id];
  markDirtyAndSync();
  render();
}

function cloneAnnotationAt(srcAnn, targetSec, previewViewSec = null) {
  const dur = state.meta?.duration || 0;
  const t = Number(clamp(targetSec, 0, dur || targetSec).toFixed(3));
  const span = Math.max(0, (srcAnn.endSec ?? srcAnn.timeSec) - (srcAnn.startSec ?? srcAnn.timeSec));
  const copy = JSON.parse(JSON.stringify(srcAnn));
  copy.id = getNextAnnotationId();
  copy.timeSec = t;
  copy.startSec = t;
  copy.endSec = Number(clamp(t + span, t, dur || t + span).toFixed(3));
  copy.frame = Math.round(t * (state.meta?.fps || 30));
  if (previewViewSec !== null && Number.isFinite(Number(previewViewSec))) {
    copy.previewTimeSec = Number(clamp(Number(previewViewSec), 0, getActiveDuration() || Number(previewViewSec)).toFixed(3));
    copy.previewVersion = Number(state.preview?.previewVersion || 1);
  } else {
    delete copy.previewTimeSec;
    delete copy.previewVersion;
  }
  copy.createdAt = new Date().toISOString();
  return copy;
}

function cloneMarkerAt(srcMarker, targetSec, previewViewSec = null) {
  const dur = state.meta?.duration || 0;
  const t = Number(clamp(targetSec, 0, dur || targetSec).toFixed(3));
  const copy = JSON.parse(JSON.stringify(srcMarker));
  copy.id = getNextMarkerId();
  copy.timeSec = t;
  copy.frame = Math.round(t * (state.meta?.fps || 30));
  if (previewViewSec !== null && Number.isFinite(Number(previewViewSec))) {
    copy.previewTimeSec = Number(clamp(Number(previewViewSec), 0, getActiveDuration() || Number(previewViewSec)).toFixed(3));
    copy.previewVersion = Number(state.preview?.previewVersion || 1);
  } else {
    delete copy.previewTimeSec;
    delete copy.previewVersion;
  }
  copy.createdAt = new Date().toISOString();
  return copy;
}

function copySelectedTimelineItem() {
  const { annotations, markers, total } = getSelectedTimelineItems();
  if (total === 0) return false;
  if (total === 1) {
    if (annotations.length === 1) {
      const ann = annotations[0];
      state.clipboardItem = { kind: "annotation", data: JSON.parse(JSON.stringify(ann)) };
      showToast(`Copiato ${ann.id}`, "info");
      return true;
    }
    if (markers.length === 1) {
      const mk = markers[0];
      state.clipboardItem = { kind: "marker", data: JSON.parse(JSON.stringify(mk)) };
      showToast(`Copiato ${mk.id}`, "info");
      return true;
    }
    return false;
  }
  const allTimes = [...annotations.map((a) => a.timeSec), ...markers.map((m) => m.timeSec)];
  const minSec = Math.min(...allTimes);
  state.clipboardItem = {
    kind: "multi",
    anchorSec: minSec,
    items: [
      ...annotations.map((a) => ({ kind: "annotation", offsetSec: a.timeSec - minSec, data: JSON.parse(JSON.stringify(a)) })),
      ...markers.map((m) => ({ kind: "marker", offsetSec: m.timeSec - minSec, data: JSON.parse(JSON.stringify(m)) })),
    ],
  };
  showToast(`Copiati ${total} elementi`, "info");
  return true;
}

function pasteTimelineItem(targetViewSec = state.currentTime) {
  const clip = state.clipboardItem;
  if (!clip) return false;
  const previewMode = isPreviewActive();
  const activeDur = getActiveDuration() || 0;
  const srcDur = state.meta?.duration || 0;
  const viewToSrc = (vs) => {
    const mapped = previewMode ? outToSrc(vs) : vs;
    return srcDur > 0 ? clamp(mapped, 0, srcDur) : Math.max(0, mapped);
  };
  if (clip.kind === "multi" && Array.isArray(clip.items) && clip.items.length > 0) {
    const maxSpanEnd = Math.max(
      0,
      ...clip.items.map((it) => {
        const span =
          it.kind === "annotation"
            ? Math.max(0, (it.data.endSec ?? it.data.timeSec) - (it.data.startSec ?? it.data.timeSec))
            : 0;
        return (it.offsetSec || 0) + span;
      })
    );
    const baseViewSec = activeDur > 0 ? clamp(targetViewSec, 0, Math.max(0, activeDur - maxSpanEnd)) : Math.max(0, targetViewSec);
    const newAnnIds = [];
    const newMarkerIds = [];
    for (const it of clip.items) {
      const itemViewSec = activeDur > 0 ? clamp(baseViewSec + (it.offsetSec || 0), 0, activeDur) : Math.max(0, baseViewSec + (it.offsetSec || 0));
      const itemSrcSec = viewToSrc(itemViewSec);
      if (it.kind === "annotation") {
        const cloned = cloneAnnotationAt(it.data, itemSrcSec, previewMode ? itemViewSec : null);
        state.edl.annotations.push(cloned);
        newAnnIds.push(cloned.id);
      } else if (it.kind === "marker") {
        const cloned = cloneMarkerAt(it.data, itemSrcSec, previewMode ? itemViewSec : null);
        state.edl.markers.push(cloned);
        newMarkerIds.push(cloned.id);
      }
    }
    state.edl.annotations.sort((a, b) => a.timeSec - b.timeSec);
    state.edl.markers.sort((a, b) => a.timeSec - b.timeSec);
    state.selectedAnnotationIds = newAnnIds;
    state.selectedMarkerIds = newMarkerIds;
    syncPrimarySelectionFromSets();
    if (newAnnIds.length > 0) state.activeTab = "annotations";
    else if (newMarkerIds.length > 0) state.activeTab = "markers";
    seekTo(baseViewSec);
    markDirtyAndSync();
    render();
    showToast(`Incollati ${newAnnIds.length + newMarkerIds.length} elementi @${fmtTime(baseViewSec)}`, "success");
    return true;
  }
  if (!clip.data) return false;
  const viewSec = activeDur > 0 ? clamp(targetViewSec, 0, activeDur) : Math.max(0, targetViewSec);
  const srcSec = viewToSrc(viewSec);
  if (clip.kind === "annotation") {
    const cloned = cloneAnnotationAt(clip.data, srcSec, previewMode ? viewSec : null);
    state.edl.annotations.push(cloned);
    state.edl.annotations.sort((a, b) => a.timeSec - b.timeSec);
    setSingleAnnotationSelection(cloned.id);
    state.drawingGroupAnnId = null;
    state.activeTab = "annotations";
    seekTo(viewSec);
    markDirtyAndSync();
    render();
    showToast(`Incollato ${cloned.id} @${fmtTime(viewSec)}`, "success");
    return true;
  }
  if (clip.kind === "marker") {
    const cloned = cloneMarkerAt(clip.data, srcSec, previewMode ? viewSec : null);
    state.edl.markers.push(cloned);
    state.edl.markers.sort((a, b) => a.timeSec - b.timeSec);
    setSingleMarkerSelection(cloned.id);
    state.activeTab = "markers";
    seekTo(viewSec);
    markDirtyAndSync();
    render();
    showToast(`Incollato ${cloned.id} @${fmtTime(viewSec)}`, "success");
    return true;
  }
  return false;
}

function duplicateSelectedTimelineItem() {
  const previewMode = isPreviewActive();
  const activeDur = getActiveDuration() || 0;
  const srcDur = state.meta?.duration || 0;
  const viewToSrc = (vs) => {
    const mapped = previewMode ? outToSrc(vs) : vs;
    return srcDur > 0 ? clamp(mapped, 0, srcDur) : Math.max(0, mapped);
  };
  const { annotations, markers, total } = getSelectedTimelineItems();
  if (total === 0) return false;
  if (total === 1) {
    if (annotations.length === 1) {
      const src = annotations[0];
      const targetViewSec = activeDur > 0 ? clamp(getItemViewTime(src) + 0.5, 0, activeDur) : getItemViewTime(src) + 0.5;
      const cloned = cloneAnnotationAt(src, viewToSrc(targetViewSec), previewMode ? targetViewSec : null);
      state.edl.annotations.push(cloned);
      state.edl.annotations.sort((a, b) => a.timeSec - b.timeSec);
      setSingleAnnotationSelection(cloned.id);
      state.drawingGroupAnnId = null;
      state.activeTab = "annotations";
      seekTo(targetViewSec);
      markDirtyAndSync();
      render();
      showToast(`Duplicato ${src.id} → ${cloned.id}`, "success");
      return true;
    }
    if (markers.length === 1) {
      const src = markers[0];
      const targetViewSec = activeDur > 0 ? clamp(getItemViewTime(src) + 0.5, 0, activeDur) : getItemViewTime(src) + 0.5;
      const cloned = cloneMarkerAt(src, viewToSrc(targetViewSec), previewMode ? targetViewSec : null);
      state.edl.markers.push(cloned);
      state.edl.markers.sort((a, b) => a.timeSec - b.timeSec);
      setSingleMarkerSelection(cloned.id);
      state.activeTab = "markers";
      seekTo(targetViewSec);
      markDirtyAndSync();
      render();
      showToast(`Duplicato ${src.id} → ${cloned.id}`, "success");
      return true;
    }
    return false;
  }

  const allViewTimes = [...annotations.map((a) => getItemViewTime(a)), ...markers.map((m) => getItemViewTime(m))];
  const minViewSec = Math.min(...allViewTimes);
  const maxViewEndSec = Math.max(
    ...annotations.map((a) => getItemViewTime(a) + Math.max(0, (a.endSec ?? a.timeSec) - (a.startSec ?? a.timeSec))),
    ...markers.map((m) => getItemViewTime(m))
  );
  let shift = 0.5;
  if (activeDur > 0 && maxViewEndSec + shift > activeDur) {
    shift = Math.max(-minViewSec, activeDur - maxViewEndSec);
  }
  const newAnnIds = [];
  const newMarkerIds = [];
  for (const src of annotations) {
    const tv = activeDur > 0 ? clamp(getItemViewTime(src) + shift, 0, activeDur) : Math.max(0, getItemViewTime(src) + shift);
    const cloned = cloneAnnotationAt(src, viewToSrc(tv), previewMode ? tv : null);
    state.edl.annotations.push(cloned);
    newAnnIds.push(cloned.id);
  }
  for (const src of markers) {
    const tv = activeDur > 0 ? clamp(getItemViewTime(src) + shift, 0, activeDur) : Math.max(0, getItemViewTime(src) + shift);
    const cloned = cloneMarkerAt(src, viewToSrc(tv), previewMode ? tv : null);
    state.edl.markers.push(cloned);
    newMarkerIds.push(cloned.id);
  }
  state.edl.annotations.sort((a, b) => a.timeSec - b.timeSec);
  state.edl.markers.sort((a, b) => a.timeSec - b.timeSec);
  state.selectedAnnotationIds = newAnnIds;
  state.selectedMarkerIds = newMarkerIds;
  syncPrimarySelectionFromSets();
  if (newAnnIds.length > 0) state.activeTab = "annotations";
  else if (newMarkerIds.length > 0) state.activeTab = "markers";
  seekTo(activeDur > 0 ? clamp(minViewSec + shift, 0, activeDur) : Math.max(0, minViewSec + shift));
  markDirtyAndSync();
  render();
  showToast(`Duplicati ${total} elementi`, "success");
  return true;
}

function snapTimelineTime(
  rawSec,
  {
    excludeKind = null,
    excludeId = null,
    excludeAnnIds = null,
    excludeMarkerIds = null,
    excludeSplitIdx = -1,
    anchorPlayhead = null,
    bypass = false,
  } = {}
) {
  if (!state.snapEnabled || bypass) {
    return { time: rawSec, snapped: false, snapSec: null };
  }
  const canvas = document.getElementById("vs-timeline-canvas");
  const previewMode = isPreviewActive();
  const dur = getActiveDuration() || 1;
  const w = Math.max(1, canvas?.width || 600);
  const tolSec = (8 / w) * dur;
  const targets = [0, dur];
  if (!previewMode) {
    if (excludeKind !== "in" && Number.isFinite(state.edl.inSec)) targets.push(state.edl.inSec);
    if (excludeKind !== "out" && Number.isFinite(state.edl.outSec)) targets.push(state.edl.outSec);
    (state.edl.splits || []).forEach((sp, idx) => {
      if (excludeKind === "split" && idx === excludeSplitIdx) return;
      targets.push(sp);
    });
  }
  if (Number.isFinite(anchorPlayhead)) targets.push(anchorPlayhead);
  for (const a of state.edl.annotations || []) {
    if (excludeKind === "annotation" && a.id === excludeId) continue;
    if (excludeAnnIds && excludeAnnIds.has(a.id)) continue;
    targets.push(getItemViewTime(a));
  }
  for (const m of state.edl.markers || []) {
    if (excludeKind === "marker" && m.id === excludeId) continue;
    if (excludeMarkerIds && excludeMarkerIds.has(m.id)) continue;
    targets.push(getItemViewTime(m));
  }
  let best = null;
  let bestDist = tolSec;
  for (const cand of targets) {
    const d = Math.abs(rawSec - cand);
    if (d <= bestDist) {
      bestDist = d;
      best = cand;
    }
  }
  if (best !== null) {
    return { time: Number(best.toFixed(3)), snapped: true, snapSec: best };
  }
  return { time: rawSec, snapped: false, snapSec: null };
}

function undoLastAnnotationShape(id) {
  const ann = state.edl.annotations.find((a) => a.id === id);
  if (!ann) return;
  const shapes = getAnnotationShapes(ann);
  if (shapes.length <= 1) {
    deleteAnnotation(id);
    return;
  }
  ann.shapes = shapes.slice(0, -1);
  ann.shape = ann.shapes.length > 1 ? "multi" : ann.shapes[0].shape;
  ann.color = ann.shapes[0].color || ann.color;
  markDirtyAndSync();
  updateStudioRegions();
}

function applyCropPreset(preset) {
  const W = state.meta?.width || 1920;
  const H = state.meta?.height || 1080;
  const ratios = { "9:16": 9 / 16, "4:5": 4 / 5, "1:1": 1, "16:9": 16 / 9 };
  state.edl.crop.enabled = true;
  state.edl.crop.preset = preset;
  if (preset === "free") {
    markDirtyAndSync();
    render();
    return;
  }
  const targetAspect = ratios[preset] || 9 / 16;
  const srcAspect = W / H;
  let wNorm = 1;
  let hNorm = 1;
  if (srcAspect > targetAspect) {
    wNorm = targetAspect / srcAspect;
    hNorm = 1;
  } else {
    wNorm = 1;
    hNorm = srcAspect / targetAspect;
  }
  state.edl.crop.x = Number(((1 - wNorm) / 2).toFixed(4));
  state.edl.crop.y = Number(((1 - hNorm) / 2).toFixed(4));
  state.edl.crop.w = Number(wNorm.toFixed(4));
  state.edl.crop.h = Number(hNorm.toFixed(4));
  markDirtyAndSync();
  render();
}

// ---------------------------------------------------------------------------
// Actions: Snapshot, Direct Export, Send to Agent
// ---------------------------------------------------------------------------
async function handleExtractSnapshot(timeSec = state.currentTime) {
  if (!state.meta || state.meta.mediaType !== "video") return;
  showToast("Estrazione istantanea PNG...", "info");
  const activeAnns = state.edl.annotations.filter(
    (a) => Math.abs(a.timeSec - timeSec) <= 0.35 || (timeSec >= a.startSec && timeSec <= a.endSec)
  );
  try {
    const res = await callBackendTool("vs_app_extract_frame", {
      path: state.meta.sourcePath,
      time_sec: Number(timeSec.toFixed(3)),
      annotations: activeAnns,
    });
    const payload = extractPayload(res);
    if (payload?.ok) {
      showToast(`Istantanea salvata: ${payload.framePath.split(/[\\/]/).pop()}`, "success");
    } else {
      showToast(payload?.error || "Errore estrazione istantanea.", "error");
    }
  } catch (err) {
    showToast(err?.message || "Errore estrazione istantanea.", "error");
  }
}

async function handleDirectExport() {
  if (!state.meta || state.exporting) return;
  state.exporting = true;
  state.lastExportResult = null;
  render();
  try {
    const res = await callBackendTool("vs_app_export_media", {
      path: state.meta.sourcePath,
      edl: state.edl,
      mode: state.exportMode,
      quality: state.exportQuality,
      audio_xfade_ms: state.exportAudioXfadeMs,
      apply_crop: state.exportApplyCrop && state.edl.crop?.enabled,
    });
    const payload = extractPayload(res);
    state.exporting = false;
    if (payload?.ok) {
      state.lastExportResult = payload;
      showToast(`Esportato: ${payload.outputPath.split(/[\\/]/).pop()} (${payload.sizeMb} MB)`, "success");
    } else {
      showToast(payload?.error || "Errore durante l'esportazione.", "error");
    }
    render();
  } catch (err) {
    state.exporting = false;
    showToast(err?.message || "Errore durante l'esportazione.", "error");
    render();
  }
}

// ---------------------------------------------------------------------------
// Preview Track, TimeMap Projection & Incremental EDL Diff Helpers (v2)
// ---------------------------------------------------------------------------
function isPreviewActive() {
  return Boolean(state.viewTrack === "preview" && state.preview?.previewUrl);
}

function isPreviewMappingEditable() {
  return isPreviewActive() && state.preview?.alignmentValid !== false;
}

function getCurrentEdlTime() {
  return isPreviewActive() ? outToSrc(state.currentTime) : state.currentTime;
}

function edlToViewTime(srcSec) {
  return isPreviewActive() ? srcToOut(srcSec) : srcSec;
}

function buildFallbackPreviewBaseline(preview, lastSent, edl) {
  if (!preview?.previewUrl) return null;
  if (preview.previewBaseline && typeof preview.previewBaseline === "object") {
    return null;
  }
  const baseEdl = lastSent?.edl && typeof lastSent.edl === "object" ? lastSent.edl : (edl && typeof edl === "object" ? edl : {});
  const prevMs = preview.previewUpdatedAt ? Date.parse(preview.previewUpdatedAt) : NaN;
  const keepIfNotNewer = (item) => {
    if (!item?.id) return false;
    if (Number.isFinite(prevMs) && item.createdAt) {
      const cMs = Date.parse(item.createdAt);
      if (Number.isFinite(cMs) && cMs > prevMs) return false;
    }
    return true;
  };
  return {
    version: Number(preview.previewVersion || 1),
    capturedAt: preview.previewUpdatedAt || null,
    annotationIds: Array.isArray(baseEdl.annotations) ? baseEdl.annotations.filter(keepIfNotNewer).map((a) => a.id) : [],
    markerIds: Array.isArray(baseEdl.markers) ? baseEdl.markers.filter(keepIfNotNewer).map((m) => m.id) : [],
    mirrorLineY: baseEdl.mirrorLineY ?? null,
  };
}

function getEffectivePreviewBaseline() {
  if (!state.preview?.previewUrl) return null;
  return state.preview?.previewBaseline || state.previewBaselineFallback || null;
}

function isAddedAfterPreview(kind, item) {
  if (!isPreviewActive()) return true;
  const base = getEffectivePreviewBaseline();
  if (!base) return false;
  if (kind === "mirror") {
    if (state.edl.mirrorLineY == null) return false;
    if (base.mirrorLineY == null) return true;
    return Math.abs(Number(state.edl.mirrorLineY) - Number(base.mirrorLineY)) > 0.0005;
  }
  if (!item || !item.id) return false;
  if (base.capturedAt && item.createdAt) {
    const bMs = Date.parse(base.capturedAt);
    const cMs = Date.parse(item.createdAt);
    if (Number.isFinite(bMs) && Number.isFinite(cMs) && cMs > bMs) return true;
  }
  if (kind === "annotation") {
    return !(Array.isArray(base.annotationIds) && base.annotationIds.includes(item.id));
  }
  if (kind === "marker") {
    return !(Array.isArray(base.markerIds) && base.markerIds.includes(item.id));
  }
  return false;
}

function getNextAnnotationId() {
  const numOf = (id) => parseInt(String(id || "").replace(/\D/g, ""), 10) || 0;
  let mx = 0;
  for (const a of state.edl.annotations || []) mx = Math.max(mx, numOf(a?.id));
  const base = getEffectivePreviewBaseline();
  for (const id of base?.annotationIds || []) mx = Math.max(mx, numOf(id));
  for (const a of state.lastSent?.edl?.annotations || []) mx = Math.max(mx, numOf(a?.id));
  return `A${mx + 1}`;
}

function getNextMarkerId() {
  const numOf = (id) => parseInt(String(id || "").replace(/\D/g, ""), 10) || 0;
  let mx = 0;
  for (const m of state.edl.markers || []) mx = Math.max(mx, numOf(m?.id));
  const base = getEffectivePreviewBaseline();
  for (const id of base?.markerIds || []) mx = Math.max(mx, numOf(id));
  for (const m of state.lastSent?.edl?.markers || []) mx = Math.max(mx, numOf(m?.id));
  return `M${mx + 1}`;
}

function getActiveDuration() {
  if (isPreviewActive() && Number(state.preview?.previewDuration) > 0) {
    return Number(state.preview.previewDuration);
  }
  return state.meta?.duration || 1;
}

function getActiveWaveform() {
  if (isPreviewActive() && state.preview?.previewWaveform) {
    return state.preview.previewWaveform;
  }
  return state.waveform;
}

function getActiveMediaUrl() {
  if (isPreviewActive()) return state.preview.previewUrl;
  return state.mediaUrl;
}

function normalizeTimeMap(rawTimeMap) {
  if (!Array.isArray(rawTimeMap)) return [];
  const out = [];
  for (const seg of rawTimeMap) {
    if (!seg || typeof seg !== "object") continue;
    let s0, s1, o0, o1;
    if (Array.isArray(seg.src) && seg.src.length >= 2) {
      s0 = Number(seg.src[0]);
      s1 = Number(seg.src[1]);
    } else if (seg.srcStart !== undefined || seg.srcEnd !== undefined) {
      s0 = Number(seg.srcStart);
      s1 = Number(seg.srcEnd);
    } else {
      s0 = Number(seg.src_start);
      s1 = Number(seg.src_end);
    }
    if (Array.isArray(seg.out) && seg.out.length >= 2) {
      o0 = Number(seg.out[0]);
      o1 = Number(seg.out[1]);
    } else if (Array.isArray(seg.dst) && seg.dst.length >= 2) {
      o0 = Number(seg.dst[0]);
      o1 = Number(seg.dst[1]);
    } else if (seg.dstStart !== undefined || seg.dstEnd !== undefined) {
      o0 = Number(seg.dstStart);
      o1 = Number(seg.dstEnd);
    } else if (seg.outStart !== undefined || seg.outEnd !== undefined) {
      o0 = Number(seg.outStart);
      o1 = Number(seg.outEnd);
    } else if (seg.dst_start !== undefined || seg.dst_end !== undefined) {
      o0 = Number(seg.dst_start);
      o1 = Number(seg.dst_end);
    } else {
      o0 = Number(seg.out_start);
      o1 = Number(seg.out_end);
    }
    if (![s0, s1, o0, o1].every((v) => Number.isFinite(v))) continue;
    if (o1 <= o0 + 1e-6 || s1 < s0) continue;
    out.push({
      src: [Number(s0.toFixed(4)), Number(s1.toFixed(4))],
      out: [Number(o0.toFixed(4)), Number(o1.toFixed(4))],
    });
  }
  out.sort((a, b) => a.out[0] - b.out[0]);
  return out;
}

function srcToOut(srcSec, rawTimeMap = state.preview?.timeMap) {
  const timeMap = normalizeTimeMap(rawTimeMap);
  const s = Math.max(0, Number(srcSec) || 0);
  if (timeMap.length === 0) return s;
  const containing = [];
  for (const seg of timeMap) {
    const [s0, s1] = seg.src;
    if (s >= s0 - 1e-4 && s <= s1 + 1e-4) {
      containing.push(seg);
    }
  }
  if (containing.length > 0) {
    let best = containing[0];
    let bestScore = Infinity;
    let bestSpan = -1;
    for (const seg of containing) {
      const sSpan = Math.max(1e-6, seg.src[1] - seg.src[0]);
      const oSpan = Math.max(0, seg.out[1] - seg.out[0]);
      const speed = oSpan / sSpan;
      const score = Math.abs(speed - 1.0);
      if (score < bestScore - 1e-6 || (Math.abs(score - bestScore) <= 1e-6 && sSpan > bestSpan)) {
        best = seg;
        bestScore = score;
        bestSpan = sSpan;
      }
    }
    const [s0, s1] = best.src;
    const [o0, o1] = best.out;
    if (s1 <= s0 + 1e-6) return o0;
    const u = clamp((s - s0) / (s1 - s0), 0, 1);
    return o0 + u * (o1 - o0);
  }
  let closestSeg = timeMap[0];
  let closestDist = Infinity;
  let closestOut = timeMap[0].out[0];
  for (const seg of timeMap) {
    const [s0, s1] = seg.src;
    const [o0, o1] = seg.out;
    const dist = s < s0 ? s0 - s : s - s1;
    if (dist < closestDist) {
      closestDist = dist;
      closestSeg = seg;
      closestOut = s < s0 ? o0 : o1;
    }
  }
  return closestSeg ? closestOut : s;
}

function outToSrc(outSec, rawTimeMap = state.preview?.timeMap) {
  const timeMap = normalizeTimeMap(rawTimeMap);
  const o = Math.max(0, Number(outSec) || 0);
  if (timeMap.length === 0) return o;
  for (const seg of timeMap) {
    const [s0, s1] = seg.src;
    const [o0, o1] = seg.out;
    if (o >= o0 - 1e-4 && o <= o1 + 1e-4) {
      if (o1 <= o0 + 1e-6) return s0;
      const u = clamp((o - o0) / (o1 - o0), 0, 1);
      return s0 + u * (s1 - s0);
    }
  }
  let closestDist = Infinity;
  let closestSrc = o;
  for (const seg of timeMap) {
    const [s0, s1] = seg.src;
    const [o0, o1] = seg.out;
    const dist = o < o0 ? o0 - o : o - o1;
    if (dist < closestDist) {
      closestDist = dist;
      closestSrc = o < o0 ? s0 : s1;
    }
  }
  return closestSrc;
}

function getItemViewTime(item) {
  if (!item) return 0;
  if (!isPreviewActive()) return Number(item.timeSec) || 0;
  const pv = Number(state.preview?.previewVersion || 0);
  if (Number.isFinite(item.previewTimeSec) && (!item.previewVersion || item.previewVersion === pv)) {
    return Number(item.previewTimeSec);
  }
  return srcToOut(item.timeSec);
}

function switchViewTrack(nextTrack) {
  if (nextTrack === state.viewTrack) return;
  if (nextTrack === "preview" && !state.preview?.previewUrl) return;
  const mediaEl = getMediaEl();
  const swSeq = ++trackSwitchSeq;
  playAttemptSeq += 1;
  cancelAudioScrubBlip();
  const wasPlaying = Boolean(mediaEl && !mediaEl.paused);
  if (mediaEl && !mediaEl.paused) {
    try { mediaEl.pause(); } catch {}
  }
  if (!wasPlaying) {
    syncPlayButtonIcon(false);
  }
  const curT = state.currentTime || 0;
  let mappedTime = curT;
  if (nextTrack === "preview") {
    mappedTime = state.preview?.alignmentValid !== false
      ? srcToOut(curT, state.preview.timeMap)
      : clamp(curT, 0, state.preview?.previewDuration || curT);
  } else {
    mappedTime = state.preview?.alignmentValid !== false
      ? outToSrc(curT, state.preview?.timeMap)
      : clamp(curT, 0, state.meta?.duration || curT);
  }
  state.viewTrack = nextTrack;
  state.currentTime = mappedTime;
  if (nextTrack === "preview" && state.overlayTool === "crop") {
    state.overlayTool = "select";
  }
  const activeUrl = getActiveMediaUrl();
  mountedMediaUrl = activeUrl;
  if (mediaEl) {
    const onMeta = () => {
      mediaEl.removeEventListener("loadedmetadata", onMeta);
      if (swSeq !== trackSwitchSeq) return;
      try {
        mediaEl.currentTime = clamp(mappedTime, 0, mediaEl.duration || mappedTime);
      } catch {}
      if (wasPlaying) {
        mediaEl.play().catch(() => {});
      } else {
        syncPlayButtonIcon(false);
      }
      drawTimeline();
      drawVideoOverlay();
    };
    mediaEl.addEventListener("loadedmetadata", onMeta);
    delete mediaEl.dataset.gwFallback;
    mediaEl.src = activeUrl;
    mediaEl.load();
  }
  updateStudioRegions();
}

function fmtSignedSecIt(delta) {
  const sign = delta >= 0 ? "+" : "-";
  return `${sign}${Math.abs(delta).toFixed(2).replace(".", ",")}s`;
}

function canonicalJson(val) {
  if (val === null || typeof val !== "object") {
    return JSON.stringify(Object.is(val, -0) ? 0 : val);
  }
  if (Array.isArray(val)) {
    return "[" + val.map((item) => canonicalJson(item)).join(",") + "]";
  }
  const keys = Object.keys(val).filter((k) => val[k] !== undefined).sort();
  return "{" + keys.map((k) => `${JSON.stringify(k)}:${canonicalJson(val[k])}`).join(",") + "}";
}

function computeEdlDiff(baselineEdl, currentEdl) {
  if (!baselineEdl || typeof baselineEdl !== "object") {
    return {
      isFirstSend: true,
      totalChanges: 0,
      markersMap: {},
      annotationsMap: {},
      removedMarkers: [],
      removedAnnotations: [],
      globals: [],
      summaryLines: [],
      changedAnnotationIdsForPng: null,
    };
  }
  const markersMap = {};
  const annotationsMap = {};
  const removedMarkers = [];
  const removedAnnotations = [];
  const globals = [];
  const summaryLines = [];
  const changedForPng = [];

  const baseMarkers = new Map((baselineEdl.markers || []).map((m) => [m.id, m]));
  const curMarkers = new Map((currentEdl.markers || []).map((m) => [m.id, m]));
  for (const [id, m] of curMarkers.entries()) {
    const bm = baseMarkers.get(id);
    if (!bm) {
      markersMap[id] = { status: "added", delta: "nuovo marker" };
      summaryLines.push(`${id}: nuovo marker a ${fmtTime(m.timeSec)}`);
    } else {
      const reasons = [];
      const dt = (Number(m.timeSec) || 0) - (Number(bm.timeSec) || 0);
      const pdt =
        Number.isFinite(m.previewTimeSec) && Number.isFinite(bm.previewTimeSec)
          ? Number(m.previewTimeSec) - Number(bm.previewTimeSec)
          : (Number.isFinite(m.previewTimeSec) !== Number.isFinite(bm.previewTimeSec) ? 1 : 0);
      if (Math.abs(dt) > 0.005) reasons.push(dt < 0 ? `anticipato ${fmtSignedSecIt(dt)}` : `posticipato ${fmtSignedSecIt(dt)}`);
      else if (Math.abs(pdt) > 0.005) reasons.push("posizione anteprima modificata");
      if ((m.text || "") !== (bm.text || "") || (m.category || "") !== (bm.category || "")) reasons.push("testo modificato");
      if (reasons.length > 0) {
        markersMap[id] = { status: "modified", delta: reasons.join(", ") };
        summaryLines.push(`${id}: ${reasons.join(", ")}`);
      } else {
        markersMap[id] = { status: "unchanged", delta: "" };
      }
    }
  }
  for (const [id, bm] of baseMarkers.entries()) {
    if (!curMarkers.has(id)) {
      removedMarkers.push(bm);
      summaryLines.push(`${id}: eliminato`);
    }
  }

  const baseAnns = new Map((baselineEdl.annotations || []).map((a) => [a.id, a]));
  const curAnns = new Map((currentEdl.annotations || []).map((a) => [a.id, a]));
  for (const [id, a] of curAnns.entries()) {
    const ba = baseAnns.get(id);
    if (!ba) {
      annotationsMap[id] = { status: "added", delta: "nuova annotazione" };
      summaryLines.push(`${id}: nuova a ${fmtTime(a.timeSec)}`);
      changedForPng.push(id);
    } else {
      const reasons = [];
      let needsPng = false;
      const dt = (Number(a.timeSec) || 0) - (Number(ba.timeSec) || 0);
      const pdt =
        Number.isFinite(a.previewTimeSec) && Number.isFinite(ba.previewTimeSec)
          ? Number(a.previewTimeSec) - Number(ba.previewTimeSec)
          : (Number.isFinite(a.previewTimeSec) !== Number.isFinite(ba.previewTimeSec) ? 1 : 0);
      if (Math.abs(dt) > 0.005) {
        reasons.push(dt < 0 ? `anticipata ${fmtSignedSecIt(dt)}` : `posticipata ${fmtSignedSecIt(dt)}`);
        needsPng = true;
      } else if (Math.abs(pdt) > 0.005) {
        reasons.push("posizione anteprima modificata");
        needsPng = true;
      }
      const durCur = (Number(a.endSec) || 0) - (Number(a.startSec) || 0);
      const durBase = (Number(ba.endSec) || 0) - (Number(ba.startSec) || 0);
      if (Math.abs(durCur - durBase) > 0.01) {
        reasons.push(`durata ${fmtSignedSecIt(durCur - durBase)}`);
      }
      if ((a.textToInsert || "") !== (ba.textToInsert || "") || (a.agentNote || "") !== (ba.agentNote || "") || (a.label || "") !== (ba.label || "")) {
        reasons.push("testo modificato");
      }
      const geomCur = canonicalJson({ shapes: a.shapes, x: a.x, y: a.y, w: a.w, h: a.h, x1: a.x1, y1: a.y1, x2: a.x2, y2: a.y2, color: a.color });
      const geomBase = canonicalJson({ shapes: ba.shapes, x: ba.x, y: ba.y, w: ba.w, h: ba.h, x1: ba.x1, y1: ba.y1, x2: ba.x2, y2: ba.y2, color: ba.color });
      if (geomCur !== geomBase) {
        reasons.push("posizione modificata");
        needsPng = true;
      }
      if (reasons.length > 0) {
        annotationsMap[id] = { status: "modified", delta: reasons.join(", ") };
        summaryLines.push(`${id}: ${reasons.join(", ")}`);
        if (needsPng) changedForPng.push(id);
      } else {
        annotationsMap[id] = { status: "unchanged", delta: "" };
      }
    }
  }
  for (const [id, ba] of baseAnns.entries()) {
    if (!curAnns.has(id)) {
      removedAnnotations.push(ba);
      summaryLines.push(`${id}: eliminata`);
    }
  }

  if (Math.abs((currentEdl.inSec || 0) - (baselineEdl.inSec || 0)) > 0.01 || Math.abs((currentEdl.outSec || 0) - (baselineEdl.outSec || 0)) > 0.01) {
    globals.push("Inizio/Fine modificati");
    summaryLines.push("Taglio Inizio/Fine modificato");
  }
  if (JSON.stringify(currentEdl.splits || []) !== JSON.stringify(baselineEdl.splits || []) || JSON.stringify(currentEdl.deletedSegments || []) !== JSON.stringify(baselineEdl.deletedSegments || [])) {
    globals.push("Spezzoni modificati");
    summaryLines.push("Tagli/spezzoni modificati");
  }
  const curCrop = currentEdl.crop || {};
  const baseCrop = baselineEdl.crop || {};
  const curCropOn = Boolean(curCrop.enabled);
  const baseCropOn = Boolean(baseCrop.enabled);
  const cropChanged =
    curCropOn !== baseCropOn ||
    (curCropOn && (
      (curCrop.preset || "9:16") !== (baseCrop.preset || "9:16") ||
      Math.abs((Number(curCrop.x) || 0) - (Number(baseCrop.x) || 0)) > 0.001 ||
      Math.abs((Number(curCrop.y) || 0) - (Number(baseCrop.y) || 0)) > 0.001 ||
      Math.abs((Number(curCrop.w) || 0) - (Number(baseCrop.w) || 0)) > 0.001 ||
      Math.abs((Number(curCrop.h) || 0) - (Number(baseCrop.h) || 0)) > 0.001
    ));
  if (cropChanged) {
    globals.push("Ritaglio modificato");
    summaryLines.push("Ritaglio video modificato");
  }
  if ((currentEdl.mirrorLineY ?? null) !== (baselineEdl.mirrorLineY ?? null)) {
    globals.push("Linea specchio modificata");
    summaryLines.push("Linea specchio modificata");
  }
  if ((currentEdl.notes || "") !== (baselineEdl.notes || "")) {
    globals.push("Note modificate");
    summaryLines.push("Note progetto modificate");
  }

  return {
    isFirstSend: false,
    totalChanges: summaryLines.length,
    markersMap,
    annotationsMap,
    removedMarkers,
    removedAnnotations,
    globals,
    summaryLines,
    changedAnnotationIdsForPng: changedForPng,
  };
}

async function handleSendToAgent({ forceFull = false } = {}) {
  if (!state.meta || state.sendingToAgent) return;
  const diff = computeEdlDiff(state.lastSent?.edl || null, state.edl);
  const isIncremental = !forceFull && !diff.isFirstSend && diff.totalChanges > 0;
  state.sendingToAgent = true;
  render();
  try {
    const res = await callBackendTool("vs_app_export_edl_for_agent", {
      path: state.meta.sourcePath,
      edl: state.edl,
      ...(isIncremental ? { changed_annotation_ids: diff.changedAnnotationIdsForPng, force_full: false } : { force_full: true }),
    });
    const payload = extractPayload(res);
    state.sendingToAgent = false;
    if (!payload?.ok) {
      showToast(payload?.error || "Impossibile preparare il progetto per l'agente.", "error");
      render();
      return;
    }

    if (payload.lastSent) state.lastSent = payload.lastSent;
    if (payload.recipePath) state.recipePath = payload.recipePath;

    let lines;
    if (isIncremental) {
      const prevVer = state.lastSent?.version ? Math.max(1, state.lastSent.version - 1) : 1;
      lines = [
        `Ho aggiornato il montaggio in Video & Audio Studio per: \`${state.meta.sourcePath}\` (${diff.totalChanges} modifiche rispetto alla v${prevVer}):`,
        ...diff.summaryLines.map((s) => `- ${s}`),
      ];
      if (state.recipePath) {
        lines.push(`- Ricetta Python salvata: \`${state.recipePath}\``);
      }
      lines.push(`- File EDL completo aggiornato: \`${payload.edlPath}\``);
      if (Array.isArray(payload.annotatedFrames) && payload.annotatedFrames.length > 0) {
        lines.push("- Fotogrammi annotati rigenerati (solo elementi modificati):");
        for (const f of payload.annotatedFrames) {
          lines.push(`  - @${f.timecode} (${f.annotationIds.join(", ")}): \`${f.annotatedPath}\``);
        }
      }
      lines.push("Applica SOLO queste modifiche alla ricetta esistente (senza riscrivere da zero) e genera un'anteprima veloce.");
    } else {
      lines = [
        `Ho preparato il piano di montaggio/annotazioni in Video & Audio Studio per: \`${state.meta.sourcePath}\``,
        `- File EDL JSON: \`${payload.edlPath}\``,
        ...(state.recipePath ? [`- Ricetta Python salvata: \`${state.recipePath}\``] : []),
        `- ${payload.summary}`,
      ];
      if (Array.isArray(payload.annotatedFrames) && payload.annotatedFrames.length > 0) {
        lines.push("- Fotogrammi annotati da ispezionare con read_file:");
        for (const f of payload.annotatedFrames) {
          lines.push(`  - @${f.timecode} (${f.annotationIds.join(", ")}): \`${f.annotatedPath}\``);
        }
      }
      lines.push("Leggi il file EDL (o chiama `vs_get_project`) ed esegui le operazioni richieste.");
    }
    const promptText = lines.join("\n");

    if (state.hostCaps.canUpdateContext) {
      lastContextText = "";
      syncModelContextNow();
    }

    if (state.hostCaps.canSendMessage) {
      await app.sendMessage({
        role: "user",
        content: [{ type: "text", text: promptText }],
      });
      state.lastAgentResult = {
        mode: "current_chat",
        ok: true,
        edlPath: payload.edlPath,
        promptText,
      };
      showToast("Progetto inviato all'agente nella chat corrente.", "success");
    } else if (IS_SIDECAR_MODE) {
      let injected = false;
      try {
        const injResp = await fetch(resolveSidecarUrl("api/inject-chat"), {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ text: promptText }),
        });
        const injData = await injResp.json().catch(() => null);
        if (injResp.ok && injData?.ok) {
          injected = true;
          state.lastAgentResult = {
            mode: "injected_chat",
            ok: true,
            edlPath: payload.edlPath,
            promptText,
          };
          showToast("Prompt inserito nella chat attiva — premi Invio per inviare.", "success");
        }
      } catch {
        // fallback below
      }
      if (!injected) {
        const chatRes = await callBackendTool("vs_app_start_agent_chat", {
          title: `Video Studio · ${state.meta.fileName}`,
          prompt: promptText,
          model: "flash",
        });
        const chatPayload = extractPayload(chatRes);
        if (chatPayload?.ok) {
          state.lastAgentResult = {
            mode: "new_chat",
            ok: true,
            conversationId: chatPayload.conversationId || "",
            title: chatPayload.title || `Video Studio · ${state.meta.fileName}`,
            projectName: chatPayload.projectName || "Back-Office",
            edlPath: payload.edlPath,
            promptText,
          };
          showToast(`Nuova chat avviata in "${state.lastAgentResult.projectName}": ${state.lastAgentResult.title}`, "success");
        } else {
          state.lastAgentResult = {
            mode: "fallback_copy",
            ok: false,
            error: chatPayload?.error || "Impossibile inserire automaticamente nella chat attiva.",
            edlPath: payload.edlPath,
            promptText,
          };
          showToast("EDL salvato. Copia il prompt qui sotto per avviare la chat.", "info");
        }
      }
    } else {
      const chatRes = await callBackendTool("vs_app_start_agent_chat", {
        title: `Video Studio · ${state.meta.fileName}`,
        prompt: promptText,
        model: "flash",
      });
      const chatPayload = extractPayload(chatRes);
      if (chatPayload?.ok) {
        state.lastAgentResult = {
          mode: "new_chat",
          ok: true,
          conversationId: chatPayload.conversationId || "",
          title: chatPayload.title || `Video Studio · ${state.meta.fileName}`,
          projectName: chatPayload.projectName || "Back-Office",
          edlPath: payload.edlPath,
          promptText,
        };
        showToast(`Nuova chat avviata in "${state.lastAgentResult.projectName}": ${state.lastAgentResult.title}`, "success");
      } else {
        state.lastAgentResult = {
          mode: "fallback_copy",
          ok: false,
          error: chatPayload?.error || "Impossibile avviare automaticamente la chat.",
          edlPath: payload.edlPath,
          promptText,
        };
        showToast("EDL salvato. Copia il prompt qui sotto per avviare la chat.", "info");
      }
    }
    render();
  } catch (err) {
    state.sendingToAgent = false;
    showToast(err?.message || "Errore invio all'agente.", "error");
    render();
  }
}

// ---------------------------------------------------------------------------
// Video Overlay Canvas (Crop + Graphic Annotations)
// ---------------------------------------------------------------------------
function getVideoContentRect(canvas, video) {
  const cw = canvas.width;
  const ch = canvas.height;
  const vw = video?.videoWidth || state.meta?.width || cw;
  const vh = video?.videoHeight || state.meta?.height || ch;
  if (!vw || !vh) return { x: 0, y: 0, w: cw, h: ch };
  const scale = Math.min(cw / vw, ch / vh);
  const rw = vw * scale;
  const rh = vh * scale;
  return { x: (cw - rw) / 2, y: (ch - rh) / 2, w: rw, h: rh };
}

function drawVideoOverlay() {
  const canvas = document.getElementById("vs-overlay-canvas");
  const video = getMediaEl();
  if (!canvas || !video || state.meta?.mediaType !== "video") return;

  const rect = canvas.getBoundingClientRect();
  if (rect.width < 10 || rect.height < 10) return;
  if (canvas.width !== Math.round(rect.width) || canvas.height !== Math.round(rect.height)) {
    canvas.width = Math.round(rect.width);
    canvas.height = Math.round(rect.height);
  }
  const ctx = canvas.getContext("2d");
  ctx.clearRect(0, 0, canvas.width, canvas.height);

  const vr = getVideoContentRect(canvas, video);

  // 1. Crop overlay (visible only while Crop tool is active)
  if (state.overlayTool === "crop") {
    const c = state.edl.crop;
    const cx = vr.x + c.x * vr.w;
    const cy = vr.y + c.y * vr.h;
    const cw = c.w * vr.w;
    const ch = c.h * vr.h;

    ctx.save();
    ctx.fillStyle = "rgba(0, 0, 0, 0.52)";
    ctx.fillRect(vr.x, vr.y, vr.w, cy - vr.y);
    ctx.fillRect(vr.x, cy + ch, vr.w, vr.y + vr.h - (cy + ch));
    ctx.fillRect(vr.x, cy, cx - vr.x, ch);
    ctx.fillRect(cx + cw, cy, vr.x + vr.w - (cx + cw), ch);

    ctx.strokeStyle = "#38bdf8";
    ctx.lineWidth = 2;
    ctx.strokeRect(cx, cy, cw, ch);

    // Rule of thirds guides
    ctx.strokeStyle = "rgba(56, 189, 248, 0.35)";
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.moveTo(cx + cw / 3, cy); ctx.lineTo(cx + cw / 3, cy + ch);
    ctx.moveTo(cx + (2 * cw) / 3, cy); ctx.lineTo(cx + (2 * cw) / 3, cy + ch);
    ctx.moveTo(cx, cy + ch / 3); ctx.lineTo(cx + cw, cy + ch / 3);
    ctx.moveTo(cx, cy + (2 * ch) / 3); ctx.lineTo(cx + cw, cy + (2 * ch) / 3);
    ctx.stroke();

    // Corner handles
    ctx.fillStyle = "#38bdf8";
    for (const [hx, hy] of [[cx, cy], [cx + cw, cy], [cx, cy + ch], [cx + cw, cy + ch]]) {
      ctx.fillRect(hx - 5, hy - 5, 10, 10);
    }
    ctx.restore();
  }

  // 1b. Social Safe Zones overlay (works on both Source and Preview tracks)
  if (state.showSafeZones && vr.w > 10 && vr.h > 10) {
    const isVert = vr.h > vr.w * 1.15;
    const isHoriz = vr.w > vr.h * 1.15;
    const sz = isVert
      ? {
          label: "SAFE ZONE IG/TikTok 9:16",
          safe: { top: 0.075, bottom: 0.35, left: 0.06, right: 0.19 },
          zones: [
            { x: 0.0, y: 0.0, w: 1.0, h: 0.075 },
            { x: 0.81, y: 0.38, w: 0.19, h: 0.47 },
            { x: 0.0, y: 0.65, w: 1.0, h: 0.35 },
          ],
        }
      : isHoriz
        ? {
            label: "SAFE ZONE YouTube 16:9",
            safe: { top: 0.10, bottom: 0.17, left: 0.05, right: 0.08 },
            zones: [
              { x: 0.0, y: 0.0, w: 1.0, h: 0.10 },
              { x: 0.0, y: 0.83, w: 1.0, h: 0.17 },
              { x: 0.88, y: 0.76, w: 0.12, h: 0.24 },
            ],
          }
        : {
            label: "SAFE ZONE 1:1 / 4:5",
            safe: { top: 0.07, bottom: 0.08, left: 0.06, right: 0.06 },
            zones: [],
          };

    ctx.save();
    for (const uz of sz.zones) {
      const ux = vr.x + uz.x * vr.w;
      const uy = vr.y + uz.y * vr.h;
      const uw = uz.w * vr.w;
      const uh = uz.h * vr.h;
      ctx.fillStyle = "rgba(239, 68, 68, 0.24)";
      ctx.fillRect(ux, uy, uw, uh);
      ctx.strokeStyle = "rgba(239, 68, 68, 0.55)";
      ctx.lineWidth = 1;
      ctx.strokeRect(ux, uy, uw, uh);
    }
    const sx = vr.x + sz.safe.left * vr.w;
    const sy = vr.y + sz.safe.top * vr.h;
    const sw = (1 - sz.safe.left - sz.safe.right) * vr.w;
    const sh = (1 - sz.safe.top - sz.safe.bottom) * vr.h;
    ctx.strokeStyle = "rgba(34, 197, 94, 0.90)";
    ctx.lineWidth = 1.5;
    ctx.setLineDash([6, 4]);
    ctx.strokeRect(sx, sy, sw, sh);
    ctx.setLineDash([]);
    ctx.font = "bold 10px system-ui";
    const tw = ctx.measureText(sz.label).width;
    const bx = sx + 4;
    const by = sy + 4;
    ctx.fillStyle = "rgba(22, 163, 74, 0.88)";
    ctx.fillRect(bx, by, tw + 10, 16);
    ctx.fillStyle = "#ffffff";
    ctx.fillText(sz.label, bx + 5, by + 11.5);
    ctx.restore();
  }

  const previewMode = isPreviewActive();
  const previewEditable = isPreviewMappingEditable();

  // 2. Mirror line Y (in Preview mode: hidden unless Crop tool is active or mirrorLineY changed after preview)
  if (state.edl.mirrorLineY != null && (!previewMode || state.overlayTool === "crop" || isAddedAfterPreview("mirror"))) {
    const my = vr.y + state.edl.mirrorLineY * vr.h;
    ctx.save();
    ctx.strokeStyle = "#facc15";
    ctx.lineWidth = 2;
    ctx.setLineDash([6, 4]);
    ctx.beginPath();
    ctx.moveTo(vr.x, my);
    ctx.lineTo(vr.x + vr.w, my);
    ctx.stroke();
    ctx.setLineDash([]);
    ctx.fillStyle = "#facc15";
    ctx.font = "bold 11px system-ui";
    ctx.fillText(`Specchio Y: ${Math.round(state.edl.mirrorLineY * (state.meta?.height || 0))}px`, vr.x + 8, my - 5);
    ctx.restore();
  }

  // 3. Graphic annotations (in Preview mode: hide items already rendered; show ONLY items added after preview)
  if (previewMode && !previewEditable) {
    return;
  }
  const viewT = state.currentTime;
  const visibleAnns = [];
  for (const a of state.edl.annotations || []) {
    if (previewMode && !isAddedAfterPreview("annotation", a)) continue;
    const itemT = getItemViewTime(a);
    if (state.showAllAnnotations) {
      visibleAnns.push({ ann: a, alpha: 1.0 });
    } else if (state.isPlaying) {
      const elapsed = viewT - itemT;
      if (elapsed >= 0 && elapsed <= 2.2) {
        const alpha = elapsed <= 0.8 ? 1.0 : clamp(1 - (elapsed - 0.8) / 1.4, 0, 1);
        if (alpha > 0.03) visibleAnns.push({ ann: a, alpha });
      }
    } else if (Math.abs(viewT - itemT) <= 0.15) {
      visibleAnns.push({ ann: a, alpha: 1.0 });
    }
  }

  const draft = ovDrag?.kind === "draw" ? { ann: ovDrag.preview, alpha: 1.0 } : null;
  const toDraw = draft ? [...visibleAnns, draft] : visibleAnns;

  for (const { ann, alpha } of toDraw) {
    const isSel = isAnnotationSelected(ann.id);
    const shapes = getAnnotationShapes(ann);
    ctx.save();
    ctx.globalAlpha = alpha;
    ctx.lineCap = "round";
    ctx.lineJoin = "round";

    let ax = null;
    let ay = null;
    const considerAnchor = (cx, cy) => {
      if (ay === null || cy < ay || (cy === ay && (ax === null || cx < ax))) {
        ax = cx;
        ay = cy;
      }
    };

    for (const sh of shapes) {
      const col = sh.color || ann.color || "#ef4444";
      const sw = (sh.strokeWidth || ann.strokeWidth || 2) * (isSel ? 1.25 : 1);
      ctx.strokeStyle = col;
      ctx.fillStyle = col + "28";
      ctx.lineWidth = sw;

      if (sh.shape === "textbox") {
        const rx = vr.x + sh.x * vr.w;
        const ry = vr.y + sh.y * vr.h;
        const rw = sh.w * vr.w;
        const rh = sh.h * vr.h;
        ctx.fillStyle = col + "1f";
        ctx.fillRect(rx, ry, rw, rh);
        ctx.setLineDash([6, 4]);
        ctx.strokeRect(rx, ry, rw, rh);
        ctx.setLineDash([]);
        // Corner markers (non-WYSIWYG layout guide)
        ctx.fillStyle = col;
        for (const [cx, cy] of [[rx, ry], [rx + rw, ry], [rx, ry + rh], [rx + rw, ry + rh]]) {
          ctx.fillRect(cx - 2.5, cy - 2.5, 5, 5);
        }
        // Subtle "T" corner badge inside the box (never render user text on canvas)
        if (Math.abs(rw) >= 24 && Math.abs(rh) >= 20) {
          const tx = Math.min(rx, rx + rw) + 4;
          const ty = Math.min(ry, ry + rh) + 4;
          ctx.fillStyle = "rgba(11, 15, 25, 0.72)";
          ctx.fillRect(tx, ty, 16, 16);
          ctx.fillStyle = col;
          ctx.font = "700 11px system-ui, -apple-system, sans-serif";
          ctx.fillText("T", tx + 4.5, ty + 12);
        }
        considerAnchor(Math.min(rx, rx + rw), Math.min(ry, ry + rh) - 6);
      } else if (sh.shape === "rect") {
        const rx = vr.x + sh.x * vr.w;
        const ry = vr.y + sh.y * vr.h;
        const rw = sh.w * vr.w;
        const rh = sh.h * vr.h;
        ctx.fillRect(rx, ry, rw, rh);
        ctx.strokeRect(rx, ry, rw, rh);
        considerAnchor(Math.min(rx, rx + rw), Math.min(ry, ry + rh) - 6);
      } else if (sh.shape === "ellipse") {
        const cx = vr.x + (sh.x + sh.w / 2) * vr.w;
        const cy = vr.y + (sh.y + sh.h / 2) * vr.h;
        const rx = Math.abs(sh.w * vr.w) / 2;
        const ry = Math.abs(sh.h * vr.h) / 2;
        ctx.beginPath();
        ctx.ellipse(cx, cy, Math.max(2, rx), Math.max(2, ry), 0, 0, Math.PI * 2);
        ctx.fill();
        ctx.stroke();
        considerAnchor(cx - rx, cy - ry - 6);
      } else if (sh.shape === "line") {
        const x1 = vr.x + sh.x1 * vr.w;
        const y1 = vr.y + sh.y1 * vr.h;
        const x2 = vr.x + sh.x2 * vr.w;
        const y2 = vr.y + sh.y2 * vr.h;
        ctx.beginPath();
        ctx.moveTo(x1, y1);
        ctx.lineTo(x2, y2);
        ctx.stroke();
        considerAnchor(Math.min(x1, x2), Math.min(y1, y2) - 8);
      } else if (sh.shape === "arrow") {
        const x1 = vr.x + sh.x1 * vr.w;
        const y1 = vr.y + sh.y1 * vr.h;
        const x2 = vr.x + sh.x2 * vr.w;
        const y2 = vr.y + sh.y2 * vr.h;
        ctx.beginPath();
        ctx.moveTo(x1, y1);
        ctx.lineTo(x2, y2);
        ctx.stroke();
        const angle = Math.atan2(y2 - y1, x2 - x1);
        const head = Math.max(10, (sh.strokeWidth || ann.strokeWidth || 2) * 4.2);
        ctx.fillStyle = col;
        ctx.beginPath();
        ctx.moveTo(x2, y2);
        ctx.lineTo(x2 - head * Math.cos(angle - Math.PI / 6), y2 - head * Math.sin(angle - Math.PI / 6));
        ctx.lineTo(x2 - head * Math.cos(angle + Math.PI / 6), y2 - head * Math.sin(angle + Math.PI / 6));
        ctx.closePath();
        ctx.fill();
        considerAnchor(Math.min(x1, x2), Math.min(y1, y2) - 8);
      } else if (sh.shape === "freehand" && Array.isArray(sh.points) && sh.points.length >= 2) {
        ctx.beginPath();
        ctx.moveTo(vr.x + sh.points[0][0] * vr.w, vr.y + sh.points[0][1] * vr.h);
        let minX = vr.x + sh.points[0][0] * vr.w;
        let minY = vr.y + sh.points[0][1] * vr.h;
        for (let i = 1; i < sh.points.length; i++) {
          const px = vr.x + sh.points[i][0] * vr.w;
          const py = vr.y + sh.points[i][1] * vr.h;
          ctx.lineTo(px, py);
          if (px < minX) minX = px;
          if (py < minY) minY = py;
        }
        ctx.stroke();
        considerAnchor(minX, minY - 8);
      }
    }

    if (ann.id && !isTextBoxAnnotation(ann)) {
      const anchorX = ax === null ? vr.x + 10 : ax;
      const anchorY = ay === null ? vr.y + 18 : ay;
      const noteText = (ann.label || "").trim();
      const excerpt = noteText.length > 52 ? `${noteText.slice(0, 51)}…` : noteText;
      const tag = excerpt ? `${ann.id}  ${excerpt}` : ann.id;
      ctx.font = "600 11px system-ui, -apple-system, sans-serif";
      const tw = ctx.measureText(tag).width + 18;
      const bh = 22;
      const bx = clamp(anchorX, vr.x + 6, vr.x + vr.w - tw - 6);
      const by = clamp(anchorY - bh - 2, vr.y + 6, vr.y + vr.h - bh - 6);
      ctx.fillStyle = "rgba(11, 15, 25, 0.78)";
      ctx.fillRect(bx, by, tw, bh);
      ctx.fillStyle = ann.color || "#ef4444";
      ctx.fillRect(bx, by, 4, bh);
      ctx.fillStyle = "#f1f5f9";
      ctx.fillText(tag, bx + 10, by + 15);
    }
    ctx.restore();
  }

  // 4. Marker semi-transparent HUD badges (top-left of video frame, 2.2s smooth fade-out during playback)
  let hudY = vr.y + 12;
  for (const m of state.edl.markers || []) {
    if (previewMode && !isAddedAfterPreview("marker", m)) continue;
    const elapsed = viewT - getItemViewTime(m);
    let alpha = 0;
    if (state.isPlaying && elapsed >= 0 && elapsed <= 2.2) {
      alpha = elapsed <= 0.9 ? 1.0 : clamp(1 - (elapsed - 0.9) / 1.3, 0, 1);
    } else if (!state.isPlaying && Math.abs(elapsed) <= 0.12) {
      alpha = 0.94;
    }
    if (alpha <= 0.03) continue;

    ctx.save();
    ctx.globalAlpha = alpha;
    const rawTxt = (m.text || "").trim();
    const excerpt = rawTxt.length > 62 ? `${rawTxt.slice(0, 61)}…` : rawTxt;
    const header = `${m.id} · ${m.category || "Marker"}`;
    ctx.font = "700 11px system-ui, -apple-system, sans-serif";
    const hw = ctx.measureText(header).width;
    ctx.font = "500 11.5px system-ui, -apple-system, sans-serif";
    const ew = excerpt ? ctx.measureText(excerpt).width : 0;
    const boxW = Math.min(vr.w - 24, Math.max(hw, ew) + 24);
    const boxH = excerpt ? 40 : 24;
    const boxX = vr.x + 12;

    ctx.fillStyle = "rgba(11, 15, 25, 0.76)";
    ctx.fillRect(boxX, hudY, boxW, boxH);
    ctx.fillStyle = "#a855f7";
    ctx.fillRect(boxX, hudY, 4, boxH);

    ctx.font = "700 11px system-ui, -apple-system, sans-serif";
    ctx.fillStyle = "#d8b4fe";
    ctx.fillText(header, boxX + 11, hudY + 15);
    if (excerpt) {
      ctx.font = "500 11.5px system-ui, -apple-system, sans-serif";
      ctx.fillStyle = "#f8fafc";
      ctx.fillText(excerpt, boxX + 11, hudY + 32);
    }
    ctx.restore();
    hudY += boxH + 6;
  }
}

function attachVideoOverlayEvents() {
  const canvas = document.getElementById("vs-overlay-canvas");
  const video = getMediaEl();
  if (!canvas || !video || canvas.dataset.bound) return;
  canvas.dataset.bound = "1";

  const toNorm = (ev) => {
    const rect = canvas.getBoundingClientRect();
    const vr = getVideoContentRect(canvas, video);
    const px = ev.clientX - rect.left;
    const py = ev.clientY - rect.top;
    return {
      nx: clamp((px - vr.x) / Math.max(1, vr.w), 0, 1),
      ny: clamp((py - vr.y) / Math.max(1, vr.h), 0, 1),
    };
  };

  canvas.addEventListener("pointerdown", (ev) => {
    const { nx, ny } = toNorm(ev);
    canvas.setPointerCapture(ev.pointerId);

    // Check mirror line drag
    if (
      state.edl.mirrorLineY != null &&
      (!isPreviewActive() || state.overlayTool === "crop" || isAddedAfterPreview("mirror")) &&
      Math.abs(ny - state.edl.mirrorLineY) < 0.03
    ) {
      ovDrag = { kind: "mirror" };
      return;
    }

    if (state.overlayTool === "crop") {
      const c = state.edl.crop;
      c.enabled = true;
      const tol = 0.04;
      const nearL = Math.abs(nx - c.x) < tol;
      const nearR = Math.abs(nx - (c.x + c.w)) < tol;
      const nearT = Math.abs(ny - c.y) < tol;
      const nearB = Math.abs(ny - (c.y + c.h)) < tol;
      if (nearL || nearR || nearT || nearB) {
        ovDrag = { kind: "crop_edge", nearL, nearR, nearT, nearB };
      } else if (nx >= c.x && nx <= c.x + c.w && ny >= c.y && ny <= c.y + c.h) {
        ovDrag = { kind: "crop_move", ox: nx - c.x, oy: ny - c.y };
      } else {
        ovDrag = { kind: "crop_new", sx: nx, sy: ny };
      }
      return;
    }

    if (["textbox", "rect", "ellipse", "line", "arrow", "freehand"].includes(state.overlayTool)) {
      if (isPreviewActive() && !isPreviewMappingEditable()) {
        showToast("Passa a Originale per aggiungere annotazioni su un'anteprima con cambi di ritmo.", "info");
        return;
      }
      const base = {
        shape: state.overlayTool,
        color: state.drawColor,
        strokeWidth: state.strokeWidth,
        x: nx,
        y: ny,
        w: 0,
        h: 0,
        x1: nx,
        y1: ny,
        x2: nx,
        y2: ny,
        points: [[nx, ny]],
      };
      ovDrag = { kind: "draw", sx: nx, sy: ny, preview: base };
      drawVideoOverlay();
      return;
    }

    // Select mode: hit-test existing annotations (including composite shapes)
    const distToSeg = (px, py, x1, y1, x2, y2) => {
      const dx = x2 - x1;
      const dy = y2 - y1;
      const len2 = dx * dx + dy * dy;
      if (len2 <= 1e-9) return Math.hypot(px - x1, py - y1);
      const u = clamp(((px - x1) * dx + (py - y1) * dy) / len2, 0, 1);
      return Math.hypot(px - (x1 + u * dx), py - (y1 + u * dy));
    };
    const hitShape = (sh) => {
      if (sh.shape === "rect" || sh.shape === "ellipse" || sh.shape === "textbox") {
        return nx >= sh.x && nx <= sh.x + sh.w && ny >= sh.y && ny <= sh.y + sh.h;
      }
      if (sh.shape === "line" || sh.shape === "arrow") {
        return distToSeg(nx, ny, sh.x1, sh.y1, sh.x2, sh.y2) <= 0.025;
      }
      if (sh.shape === "freehand" && Array.isArray(sh.points)) {
        for (let k = 1; k < sh.points.length; k++) {
          if (distToSeg(nx, ny, sh.points[k - 1][0], sh.points[k - 1][1], sh.points[k][0], sh.points[k][1]) <= 0.025) {
            return true;
          }
        }
      }
      return false;
    };

    const previewMode = isPreviewActive();
    const viewT = state.currentTime;
    for (let i = state.edl.annotations.length - 1; i >= 0; i--) {
      const a = state.edl.annotations[i];
      if (previewMode && (!isPreviewMappingEditable() || !isAddedAfterPreview("annotation", a))) continue;
      if (!state.showAllAnnotations && Math.abs(viewT - getItemViewTime(a)) > 0.15) continue;
      if (getAnnotationShapes(a).some(hitShape)) {
        setSingleAnnotationSelection(a.id);
        ovDrag = { kind: "move_ann", ann: a, prevX: nx, prevY: ny };
        updateStudioRegions();
        return;
      }
    }
    if (hasAnyTimelineSelection() || state.drawingGroupAnnId) {
      clearTimelineSelection();
      updateStudioRegions();
    }
  });

  canvas.addEventListener("pointermove", (ev) => {
    if (!ovDrag) return;
    const { nx, ny } = toNorm(ev);

    if (ovDrag.kind === "mirror") {
      state.edl.mirrorLineY = Number(ny.toFixed(4));
      drawVideoOverlay();
      return;
    }

    if (ovDrag.kind === "crop_move") {
      const c = state.edl.crop;
      c.x = Number(clamp(nx - ovDrag.ox, 0, 1 - c.w).toFixed(4));
      c.y = Number(clamp(ny - ovDrag.oy, 0, 1 - c.h).toFixed(4));
      drawVideoOverlay();
      return;
    }

    if (ovDrag.kind === "crop_edge") {
      const c = state.edl.crop;
      let x0 = c.x, y0 = c.y, x1 = c.x + c.w, y1 = c.y + c.h;
      if (ovDrag.nearL) x0 = clamp(nx, 0, x1 - 0.05);
      if (ovDrag.nearR) x1 = clamp(nx, x0 + 0.05, 1);
      if (ovDrag.nearT) y0 = clamp(ny, 0, y1 - 0.05);
      if (ovDrag.nearB) y1 = clamp(ny, y0 + 0.05, 1);
      c.x = Number(x0.toFixed(4));
      c.y = Number(y0.toFixed(4));
      c.w = Number((x1 - x0).toFixed(4));
      c.h = Number((y1 - y0).toFixed(4));
      c.preset = "free";
      drawVideoOverlay();
      return;
    }

    if (ovDrag.kind === "crop_new") {
      const c = state.edl.crop;
      c.x = Number(Math.min(ovDrag.sx, nx).toFixed(4));
      c.y = Number(Math.min(ovDrag.sy, ny).toFixed(4));
      c.w = Number(Math.max(0.04, Math.abs(nx - ovDrag.sx)).toFixed(4));
      c.h = Number(Math.max(0.04, Math.abs(ny - ovDrag.sy)).toFixed(4));
      c.preset = "free";
      drawVideoOverlay();
      return;
    }

    if (ovDrag.kind === "move_ann") {
      const dx = nx - ovDrag.prevX;
      const dy = ny - ovDrag.prevY;
      ovDrag.prevX = nx;
      ovDrag.prevY = ny;
      for (const sh of getAnnotationShapes(ovDrag.ann)) {
        if (sh.shape === "rect" || sh.shape === "ellipse" || sh.shape === "textbox") {
          sh.x = Number(clamp(sh.x + dx, 0, 1 - sh.w).toFixed(4));
          sh.y = Number(clamp(sh.y + dy, 0, 1 - sh.h).toFixed(4));
        } else if (sh.shape === "line" || sh.shape === "arrow") {
          sh.x1 = Number(clamp(sh.x1 + dx, 0, 1).toFixed(4));
          sh.y1 = Number(clamp(sh.y1 + dy, 0, 1).toFixed(4));
          sh.x2 = Number(clamp(sh.x2 + dx, 0, 1).toFixed(4));
          sh.y2 = Number(clamp(sh.y2 + dy, 0, 1).toFixed(4));
        } else if (sh.shape === "freehand" && Array.isArray(sh.points)) {
          sh.points = sh.points.map(([px, py]) => [
            Number(clamp(px + dx, 0, 1).toFixed(4)),
            Number(clamp(py + dy, 0, 1).toFixed(4)),
          ]);
        }
      }
      drawVideoOverlay();
      return;
    }

    if (ovDrag.kind === "draw") {
      const p = ovDrag.preview;
      if (p.shape === "rect" || p.shape === "ellipse" || p.shape === "textbox") {
        p.x = Math.min(ovDrag.sx, nx);
        p.y = Math.min(ovDrag.sy, ny);
        p.w = Math.abs(nx - ovDrag.sx);
        p.h = Math.abs(ny - ovDrag.sy);
      } else if (p.shape === "line" || p.shape === "arrow") {
        let tx = nx;
        let ty = ny;
        if (ev.shiftKey) {
          const dx = nx - p.x1;
          const dy = ny - p.y1;
          const dist = Math.hypot(dx, dy);
          const snapped = Math.round(Math.atan2(dy, dx) / (Math.PI / 4)) * (Math.PI / 4);
          tx = clamp(p.x1 + dist * Math.cos(snapped), 0, 1);
          ty = clamp(p.y1 + dist * Math.sin(snapped), 0, 1);
        }
        p.x2 = tx;
        p.y2 = ty;
      } else if (p.shape === "freehand") {
        const last = p.points[p.points.length - 1];
        if (Math.hypot(nx - last[0], ny - last[1]) > 0.006) {
          p.points.push([Number(nx.toFixed(4)), Number(ny.toFixed(4))]);
        }
      }
      drawVideoOverlay();
    }
  });

  canvas.addEventListener("pointerup", () => {
    if (!ovDrag) return;
    if (ovDrag.kind === "draw") {
      const p = ovDrag.preview;
      const valid =
        (p.shape === "freehand" && p.points.length >= 3) ||
        ((p.shape === "line" || p.shape === "arrow") && Math.hypot(p.x2 - p.x1, p.y2 - p.y1) > 0.015) ||
        ((p.shape === "rect" || p.shape === "ellipse" || p.shape === "textbox") && p.w > 0.015 && p.h > 0.015);
      if (valid) {
        const shapeItem = {
          shape: p.shape,
          color: p.color,
          strokeWidth: p.strokeWidth,
          ...(p.shape === "rect" || p.shape === "ellipse" || p.shape === "textbox"
            ? {
                x: Number(p.x.toFixed(4)),
                y: Number(p.y.toFixed(4)),
                w: Number(p.w.toFixed(4)),
                h: Number(p.h.toFixed(4)),
              }
            : p.shape === "line" || p.shape === "arrow"
            ? {
                x1: Number(p.x1.toFixed(4)),
                y1: Number(p.y1.toFixed(4)),
                x2: Number(p.x2.toFixed(4)),
                y2: Number(p.y2.toFixed(4)),
              }
            : { points: p.points }),
        };

        const previewMode = isPreviewActive();
        const viewT = Number(clamp(state.currentTime, 0, getActiveDuration() || state.currentTime).toFixed(3));
        const rawEdlT = previewMode ? outToSrc(viewT) : viewT;
        const dur = state.meta?.duration || rawEdlT + 2;
        const t = Number(clamp(rawEdlT, 0, dur).toFixed(3));
        const frame = state.meta?.mediaType === "video" && state.meta.fps ? Math.round(t * state.meta.fps) : 0;
        const activeGroup =
          p.shape !== "textbox" && state.drawingGroupAnnId
            ? state.edl.annotations.find(
                (a) =>
                  a.id === state.drawingGroupAnnId &&
                  !isTextBoxAnnotation(a) &&
                  (!previewMode || isAddedAfterPreview("annotation", a))
              )
            : null;

        let createdTextBoxId = null;
        if (activeGroup && Math.abs(state.currentTime - getItemViewTime(activeGroup)) <= 0.15) {
          const existingShapes = getAnnotationShapes(activeGroup).map((s) =>
            s === activeGroup
              ? {
                  shape: s.shape,
                  color: s.color,
                  strokeWidth: s.strokeWidth,
                  ...(s.x != null ? { x: s.x, y: s.y, w: s.w, h: s.h } : {}),
                  ...(s.x1 != null ? { x1: s.x1, y1: s.y1, x2: s.x2, y2: s.y2 } : {}),
                  ...(s.points ? { points: s.points } : {}),
                }
              : s
          );
          existingShapes.push(shapeItem);
          activeGroup.shapes = existingShapes;
          activeGroup.shape = existingShapes.length > 1 ? "multi" : existingShapes[0].shape;
          setSingleAnnotationSelection(activeGroup.id);
        } else {
          const isTb = p.shape === "textbox";
          const ann = {
            id: getNextAnnotationId(),
            ...(isTb ? { kind: "textbox", textToInsert: "", agentNote: "" } : {}),
            shape: p.shape,
            color: p.color,
            strokeWidth: p.strokeWidth,
            timeSec: t,
            ...(previewMode ? { previewTimeSec: viewT, previewVersion: Number(state.preview?.previewVersion || 1) } : {}),
            startSec: t,
            endSec: Number(Math.min(dur, t + 2.0).toFixed(3)),
            frame,
            label: "",
            shapes: [shapeItem],
            createdAt: new Date().toISOString(),
          };
          state.edl.annotations.push(ann);
          setSingleAnnotationSelection(ann.id);
          state.drawingGroupAnnId = isTb ? null : ann.id;
          if (isTb) createdTextBoxId = ann.id;
        }

        ovDrag = null;
        markDirtyAndSync();
        updateStudioRegions();
        if (createdTextBoxId) {
          setTimeout(() => {
            const inp = document.querySelector(`[data-stage-ann-text="${createdTextBoxId}"]`);
            if (inp) {
              inp.focus();
              autoSizeAnnField(inp, true);
            }
          }, 20);
        }
        return;
      }
    }
    ovDrag = null;
    markDirtyAndSync();
    updateStudioRegions();
  });
}

// ---------------------------------------------------------------------------
// Zoomable Waveform & Multi-Segment Timeline Canvas
// ---------------------------------------------------------------------------
function drawTimeline() {
  const canvas = document.getElementById("vs-timeline-canvas");
  const scrollWrap = document.getElementById("vs-timeline-scroll");
  if (!canvas || !scrollWrap || !state.meta) return;

  const previewMode = isPreviewActive();
  const previewEditable = isPreviewMappingEditable();
  const dur = getActiveDuration();
  const baseW = Math.max(240, scrollWrap.clientWidth - 2);
  const targetW = Math.round(baseW * state.zoom);
  const xOf = (sec) => (clamp(sec, 0, dur) / dur) * targetW;
  const xOfItem = (item) => xOf(getItemViewTime(item));
  const diffInfo = computeEdlDiff(state.lastSent?.edl || null, state.edl);

  // Greedy 50%-overlap vertical staggering for annotations (12px tall -> 6px step) & markers (16px tall -> 8px step)
  const annPlaced = [];
  const annLaneLastX = [];
  const sortedAnns = (previewMode && !previewEditable) ? [] : [...(state.edl.annotations || [])].sort((a, b) => getItemViewTime(a) - getItemViewTime(b));
  for (const a of sortedAnns) {
    const ax = xOfItem(a);
    let lane = 0;
    while (lane < annLaneLastX.length && Math.abs(ax - annLaneLastX[lane]) < 13) lane += 1;
    annLaneLastX[lane] = ax;
    annPlaced.push({ ann: a, ax, lane, cy: 135 + lane * 6 });
  }
  const maxAnnLane = annLaneLastX.length > 0 ? annLaneLastX.length - 1 : 0;
  const annBandH = 18 + maxAnnLane * 6;
  const annBandBottom = 126 + annBandH;

  const hasMarkers = !(previewMode && !previewEditable) && (state.edl.markers || []).length > 0;
  const markerPlaced = [];
  const markerLaneLastX = [];
  if (hasMarkers) {
    const sortedMarkers = [...(state.edl.markers || [])].sort((a, b) => getItemViewTime(a) - getItemViewTime(b));
    for (const m of sortedMarkers) {
      const mx = xOfItem(m);
      let lane = 0;
      while (lane < markerLaneLastX.length && Math.abs(mx - markerLaneLastX[lane]) < 25) lane += 1;
      markerLaneLastX[lane] = mx;
      markerPlaced.push({ marker: m, mx, lane, topY: annBandBottom + 3 + lane * 8 });
    }
  }
  const maxMarkerLane = markerLaneLastX.length > 0 ? markerLaneLastX.length - 1 : 0;
  const markerBandH = hasMarkers ? 22 + maxMarkerLane * 8 : 0;

  const H = annBandBottom + markerBandH;
  if (canvas.width !== targetW || canvas.height !== H) {
    canvas.width = targetW;
    canvas.height = H;
    canvas.style.width = `${targetW}px`;
    canvas.style.height = `${H}px`;
  }

  const ctx = canvas.getContext("2d");
  ctx.clearRect(0, 0, targetW, H);

  // Layout bands:
  // 0..20             : Time ruler
  // 20..52            : Segment strip (click to toggle delete X)
  // 52..126           : Waveform
  // 126..annBandBottom: Annotations diamonds row (50% vertical stagger on overlap)
  // annBandBottom..H  : Markers row (visible only when markers exist, 50% vertical stagger on overlap)

  // Background
  ctx.fillStyle = "#0b1120";
  ctx.fillRect(0, 0, targetW, H);

  // 1. Ruler
  ctx.fillStyle = "#111827";
  ctx.fillRect(0, 0, targetW, 20);
  const pxPerSec = targetW / dur;
  const stepSec = pxPerSec > 180 ? 0.5 : pxPerSec > 60 ? 1 : pxPerSec > 20 ? 5 : 10;
  ctx.strokeStyle = "rgba(148,163,184,0.35)";
  ctx.fillStyle = "#94a3b8";
  ctx.font = "10px ui-monospace, monospace";
  for (let s = 0; s <= dur; s += stepSec) {
    const x = xOf(s);
    ctx.beginPath();
    ctx.moveTo(x, 12);
    ctx.lineTo(x, 20);
    ctx.stroke();
    ctx.fillText(fmtTime(s).slice(0, pxPerSec > 120 ? 8 : 5), x + 3, 12);
  }

  // 2. Waveform
  const activeWf = getActiveWaveform();
  const peaks = activeWf?.peaks || [];
  if (peaks.length > 0) {
    const midY = 89;
    const maxAmp = 34;
    ctx.fillStyle = "#38bdf8";
    const step = targetW / peaks.length;
    for (let i = 0; i < peaks.length; i++) {
      const h = Math.max(1, (peaks[i] / 255) * maxAmp);
      const x = i * step;
      ctx.fillRect(x, midY - h, Math.max(1, step - 0.3), h * 2);
    }
  } else {
    ctx.fillStyle = "#475569";
    ctx.font = "11px system-ui";
    ctx.fillText("Nessuna traccia audio", 12, 92);
  }

  // 3..6. Source trim [In, Out], segments & splits (hidden in Preview mode, where output is already rendered)
  timelineSeamButtons = [];
  if (!previewMode) {
    // 3. Dimmed regions outside [In, Out]
    const inX = xOf(state.edl.inSec);
    const outX = xOf(state.edl.outSec);
    ctx.fillStyle = "rgba(2, 6, 23, 0.72)";
    ctx.fillRect(0, 20, inX, 106);
    ctx.fillRect(outX, 20, targetW - outX, 106);

    // 4. Segment strip (20..52) + Deleted overlay on waveform
    const segs = getSegments();
    for (const seg of segs) {
      const x0 = xOf(seg.startSec);
      const x1 = xOf(seg.endSec);
      const sw = Math.max(2, x1 - x0);

      if (seg.deleted) {
        // Darken & red diagonal hatch across segment + waveform
        ctx.fillStyle = "rgba(15, 23, 42, 0.78)";
        ctx.fillRect(x0, 20, sw, 106);
        ctx.save();
        ctx.beginPath();
        ctx.rect(x0, 20, sw, 106);
        ctx.clip();
        ctx.strokeStyle = "rgba(239, 68, 68, 0.45)";
        ctx.lineWidth = 2;
        for (let d = -120; d < sw + 120; d += 12) {
          ctx.beginPath();
          ctx.moveTo(x0 + d, 20);
          ctx.lineTo(x0 + d + 106, 126);
          ctx.stroke();
        }
        ctx.restore();

        ctx.strokeStyle = "#ef4444";
        ctx.lineWidth = 1.5;
        ctx.strokeRect(x0 + 0.5, 21, sw - 1, 30);

        if (sw >= 56) {
          // Crisp vector X icon
          ctx.strokeStyle = "#ef4444";
          ctx.lineWidth = 2;
          ctx.beginPath();
          ctx.moveTo(x0 + 10, 31); ctx.lineTo(x0 + 20, 41);
          ctx.moveTo(x0 + 20, 31); ctx.lineTo(x0 + 10, 41);
          ctx.stroke();

          // Clickable vector seam preview button on right side of deleted segment
          const bx1 = x1 - 4;
          const bx0 = bx1 - 24;
          const by0 = 25;
          const by1 = 47;
          ctx.fillStyle = "rgba(56, 189, 248, 0.2)";
          ctx.fillRect(bx0, by0, 24, 22);
          ctx.strokeStyle = "#38bdf8";
          ctx.lineWidth = 1;
          ctx.strokeRect(bx0 + 0.5, by0 + 0.5, 23, 21);
          // Minimal vector speaker cone
          ctx.fillStyle = "#e0f2fe";
          ctx.beginPath();
          ctx.moveTo(bx0 + 6, by0 + 9);
          ctx.lineTo(bx0 + 9, by0 + 9);
          ctx.lineTo(bx0 + 13, by0 + 6);
          ctx.lineTo(bx0 + 13, by0 + 16);
          ctx.lineTo(bx0 + 9, by0 + 13);
          ctx.lineTo(bx0 + 6, by0 + 13);
          ctx.closePath();
          ctx.fill();
          ctx.strokeStyle = "#e0f2fe";
          ctx.lineWidth = 1.3;
          ctx.beginPath();
          ctx.arc(bx0 + 14, by0 + 11, 3.2, -0.7, 0.7);
          ctx.stroke();
          timelineSeamButtons.push({ segIndex: seg.index, x0: bx0, y0: by0, x1: bx1, y1: by1 });
        } else if (sw > 22) {
          const cx = x0 + sw / 2;
          ctx.strokeStyle = "#ef4444";
          ctx.lineWidth = 2;
          ctx.beginPath();
          ctx.moveTo(cx - 5, 31); ctx.lineTo(cx + 5, 41);
          ctx.moveTo(cx + 5, 31); ctx.lineTo(cx - 5, 41);
          ctx.stroke();
        }
      } else {
        ctx.fillStyle = "rgba(34, 197, 94, 0.18)";
        ctx.fillRect(x0, 20, sw, 32);
        ctx.strokeStyle = "rgba(34, 197, 94, 0.65)";
        ctx.lineWidth = 1;
        ctx.strokeRect(x0 + 0.5, 20.5, sw - 1, 31);
        if (sw > 36) {
          ctx.fillStyle = "#e2e8f0";
          ctx.font = "bold 11px system-ui";
          ctx.fillText(`Seg ${seg.index + 1}`, x0 + 6, 40);
        }
      }
    }

    // 5. Split handles
    const selDel = state.selectedDelimiter;
    for (let i = 0; i < (state.edl.splits || []).length; i++) {
      const sp = state.edl.splits[i];
      const sx = xOf(sp);
      const isSel = selDel?.kind === "split" && selDel.splitIdx === i;
      if (isSel) {
        ctx.strokeStyle = "rgba(250, 204, 21, 0.35)";
        ctx.lineWidth = 8;
        ctx.beginPath();
        ctx.moveTo(sx, 20);
        ctx.lineTo(sx, 126);
        ctx.stroke();
      }
      ctx.strokeStyle = isSel ? "#fef08a" : "#facc15";
      ctx.lineWidth = isSel ? 3.5 : 2;
      ctx.beginPath();
      ctx.moveTo(sx, 20);
      ctx.lineTo(sx, 126);
      ctx.stroke();
      ctx.fillStyle = isSel ? "#fef08a" : "#facc15";
      ctx.fillRect(sx - (isSel ? 5 : 4), 20, isSel ? 10 : 8, isSel ? 10 : 8);
      if (isSel) {
        const lbl = `SPLIT ${fmtTime(sp)}`;
        ctx.font = "bold 10px ui-monospace, monospace";
        const tw = ctx.measureText(lbl).width + 8;
        const bx = clamp(sx - tw / 2, 2, targetW - tw - 2);
        ctx.fillStyle = "#facc15";
        ctx.fillRect(bx, 2, tw, 16);
        ctx.fillStyle = "#0f172a";
        ctx.fillText(lbl, bx + 4, 13);
      }
    }

    // 6. In / Out brackets
    const isInSel = selDel?.kind === "in";
    if (isInSel) {
      ctx.fillStyle = "rgba(34, 197, 94, 0.35)";
      ctx.fillRect(inX - 7, 20, 14, 106);
    }
    ctx.fillStyle = isInSel ? "#86efac" : "#22c55e";
    ctx.fillRect(inX - (isInSel ? 4 : 3), 20, isInSel ? 8 : 6, 106);
    if (isInSel) {
      const lbl = `IN ${fmtTime(state.edl.inSec)}`;
      ctx.font = "bold 10px ui-monospace, monospace";
      const tw = ctx.measureText(lbl).width + 8;
      const bx = clamp(inX - tw / 2, 2, targetW - tw - 2);
      ctx.fillStyle = "#22c55e";
      ctx.fillRect(bx, 2, tw, 16);
      ctx.fillStyle = "#052e16";
      ctx.fillText(lbl, bx + 4, 13);
    }

    const isOutSel = selDel?.kind === "out";
    if (isOutSel) {
      ctx.fillStyle = "rgba(249, 115, 22, 0.35)";
      ctx.fillRect(outX - 7, 20, 14, 106);
    }
    ctx.fillStyle = isOutSel ? "#fdba74" : "#f97316";
    ctx.fillRect(outX - (isOutSel ? 4 : 3), 20, isOutSel ? 8 : 6, 106);
    if (isOutSel) {
      const lbl = `OUT ${fmtTime(state.edl.outSec)}`;
      ctx.font = "bold 10px ui-monospace, monospace";
      const tw = ctx.measureText(lbl).width + 8;
      const bx = clamp(outX - tw / 2, 2, targetW - tw - 2);
      ctx.fillStyle = "#f97316";
      ctx.fillRect(bx, 2, tw, 16);
      ctx.fillStyle = "#431407";
      ctx.fillText(lbl, bx + 4, 13);
    }
  } else {
    // Clean full-width preview bar (no source In/Out brackets or dimmed tail)
    ctx.fillStyle = "rgba(56, 189, 248, 0.14)";
    ctx.fillRect(0, 20, targetW, 32);
    ctx.strokeStyle = "rgba(56, 189, 248, 0.45)";
    ctx.lineWidth = 1;
    ctx.strokeRect(0.5, 20.5, targetW - 1, 31);
    ctx.fillStyle = "#bae6fd";
    ctx.font = "bold 11px system-ui";
    ctx.fillText(`Anteprima v${state.preview?.previewVersion || 1} (${dur.toFixed(1)}s)`, 8, 40);
  }

  // 7. Pins rows: Annotations diamonds on top (50% stagger), Markers below (only if markers exist, 50% stagger)
  ctx.fillStyle = "#0f172a";
  ctx.fillRect(0, 126, targetW, H - 126);
  ctx.strokeStyle = "rgba(148,163,184,0.2)";
  ctx.beginPath();
  ctx.moveTo(0, 126.5);
  ctx.lineTo(targetW, 126.5);
  ctx.stroke();

  if (hasMarkers) {
    ctx.strokeStyle = "rgba(148,163,184,0.12)";
    ctx.beginPath();
    ctx.moveTo(0, annBandBottom + 0.5);
    ctx.lineTo(targetW, annBandBottom + 0.5);
    ctx.stroke();
  }

  const curT = state.currentTime;
  const isMultiSel = hasMultiSelection();
  const selCount = getMultiSelectionCount();
  let multiFirstX = null;
  timelinePinHitboxes = { annBandBottom, annotations: [], markers: [] };

  // Draw lane 0 first, higher lanes on top
  const annsByLane = [...annPlaced].sort((a, b) => a.lane - b.lane || a.ax - b.ax);
  for (const { ann: a, ax, cy, lane } of annsByLane) {
    const col = a.color || "#ef4444";
    const isSel = isAnnotationSelected(a.id);
    if (isSel && (multiFirstX === null || ax < multiFirstX)) multiFirstX = ax;
    const itemT = getItemViewTime(a);
    const elapsed = curT - itemT;
    const pulse = state.isPlaying && elapsed >= 0 && elapsed <= 0.55 ? 1 - elapsed / 0.55 : 0;

    if (isSel || pulse > 0.02) {
      ctx.save();
      ctx.globalAlpha = isSel ? 1 : pulse;
      ctx.strokeStyle = col + "55";
      ctx.lineWidth = isMultiSel && isSel ? 4 : 7;
      ctx.beginPath();
      ctx.moveTo(ax, 20);
      ctx.lineTo(ax, 126);
      ctx.stroke();

      ctx.strokeStyle = col;
      ctx.lineWidth = isMultiSel && isSel ? 1.5 : 2;
      ctx.beginPath();
      ctx.moveTo(ax, 20);
      ctx.lineTo(ax, 126);
      ctx.stroke();

      if (isSel && !isMultiSel) {
        const lbl = `${a.id} ${fmtTime(itemT)}`;
        ctx.font = "bold 10px ui-monospace, monospace";
        const tw = ctx.measureText(lbl).width + 8;
        const bx = clamp(ax - tw / 2, 2, targetW - tw - 2);
        ctx.fillStyle = col;
        ctx.fillRect(bx, 2, tw, 16);
        ctx.fillStyle = col === "#facc15" || col === "#ffffff" ? "#0f172a" : "#ffffff";
        ctx.fillText(lbl, bx + 4, 13);
      }
      ctx.restore();
    }

    if (pulse > 0.02) {
      ctx.save();
      ctx.globalAlpha = pulse * 0.7;
      ctx.strokeStyle = col;
      ctx.lineWidth = 2;
      ctx.beginPath();
      ctx.arc(ax, cy, 7, 0, Math.PI * 2);
      ctx.stroke();
      ctx.restore();
    }
    if (isSel && isMultiSel) {
      ctx.save();
      ctx.strokeStyle = "#38bdf8";
      ctx.lineWidth = 1.6;
      ctx.beginPath();
      ctx.moveTo(ax, cy - 8.5);
      ctx.lineTo(ax + 8.5, cy);
      ctx.lineTo(ax, cy + 8.5);
      ctx.lineTo(ax - 8.5, cy);
      ctx.closePath();
      ctx.stroke();
      ctx.restore();
    }
    ctx.fillStyle = col;
    ctx.beginPath();
    ctx.moveTo(ax, cy - 6);
    ctx.lineTo(ax + 6, cy);
    ctx.lineTo(ax, cy + 6);
    ctx.lineTo(ax - 6, cy);
    ctx.closePath();
    ctx.fill();
    ctx.strokeStyle = isSel ? "#ffffff" : "#0b1120";
    ctx.lineWidth = isSel ? 1.5 : 1;
    ctx.stroke();
    const annDiffSt = diffInfo.annotationsMap[a.id]?.status;
    if (annDiffSt === "modified" || annDiffSt === "added") {
      ctx.fillStyle = annDiffSt === "added" ? "#22c55e" : "#f59e0b";
      ctx.beginPath();
      ctx.arc(ax + 5, cy - 5, 2.8, 0, Math.PI * 2);
      ctx.fill();
    }
    timelinePinHitboxes.annotations.push({ id: a.id, x: ax, cy, r: 8, lane });
  }

  if (hasMarkers) {
    const markersByLane = [...markerPlaced].sort((a, b) => a.lane - b.lane || a.mx - b.mx);
    for (const { marker: m, mx, topY, lane } of markersByLane) {
      const isSel = isMarkerSelected(m.id);
      if (isSel && (multiFirstX === null || mx < multiFirstX)) multiFirstX = mx;
      const itemT = getItemViewTime(m);
      const elapsed = curT - itemT;
      const pulse = state.isPlaying && elapsed >= 0 && elapsed <= 0.55 ? 1 - elapsed / 0.55 : 0;

      if (isSel || pulse > 0.02) {
        ctx.save();
        ctx.globalAlpha = isSel ? 1 : pulse;
        ctx.strokeStyle = "rgba(168, 85, 247, 0.35)";
        ctx.lineWidth = isMultiSel && isSel ? 4 : 7;
        ctx.beginPath();
        ctx.moveTo(mx, 20);
        ctx.lineTo(mx, annBandBottom);
        ctx.stroke();

        ctx.strokeStyle = "#c084fc";
        ctx.lineWidth = isMultiSel && isSel ? 1.5 : 2;
        ctx.setLineDash(isSel ? [] : [4, 3]);
        ctx.beginPath();
        ctx.moveTo(mx, 20);
        ctx.lineTo(mx, annBandBottom);
        ctx.stroke();
        ctx.setLineDash([]);

        if (isSel && !isMultiSel) {
          const lbl = `${m.id} ${fmtTime(itemT)}`;
          ctx.font = "bold 10px ui-monospace, monospace";
          const tw = ctx.measureText(lbl).width + 8;
          const bx = clamp(mx - tw / 2, 2, targetW - tw - 2);
          ctx.fillStyle = "#a855f7";
          ctx.fillRect(bx, 2, tw, 16);
          ctx.fillStyle = "#ffffff";
          ctx.fillText(lbl, bx + 4, 13);
        }
        ctx.restore();
      }

      if (pulse > 0.02) {
        ctx.save();
        ctx.globalAlpha = pulse * 0.65;
        ctx.fillStyle = "#c084fc";
        ctx.fillRect(mx - 15, topY - 2, 30, 20);
        ctx.restore();
      }
      if (isSel && isMultiSel) {
        ctx.save();
        ctx.strokeStyle = "#38bdf8";
        ctx.lineWidth = 1.6;
        ctx.strokeRect(mx - 14, topY - 2, 28, 20);
        ctx.restore();
      }
      ctx.fillStyle = isSel || pulse > 0.2 ? "#c084fc" : "#a855f7";
      ctx.fillRect(mx - 12, topY, 24, 16);
      ctx.strokeStyle = isSel ? "#ffffff" : "#0b1120";
      ctx.lineWidth = isSel ? 1.2 : 1;
      ctx.strokeRect(mx - 11.5, topY + 0.5, 23, 15);
      ctx.fillStyle = "#ffffff";
      ctx.font = "bold 10px system-ui";
      ctx.fillText(m.id, mx - 9, topY + 11);
      const mkDiffSt = diffInfo.markersMap[m.id]?.status;
      if (mkDiffSt === "modified" || mkDiffSt === "added") {
        ctx.fillStyle = mkDiffSt === "added" ? "#22c55e" : "#f59e0b";
        ctx.beginPath();
        ctx.arc(mx + 11, topY + 2, 3, 0, Math.PI * 2);
        ctx.fill();
      }
      timelinePinHitboxes.markers.push({ id: m.id, x0: mx - 13, y0: topY - 1, x1: mx + 13, y1: topY + 17, lane });
    }
  }

  if (isMultiSel && multiFirstX !== null) {
    ctx.save();
    const lbl = `${selCount} sel.`;
    ctx.font = "bold 10px ui-monospace, monospace";
    const tw = ctx.measureText(lbl).width + 10;
    const bx = clamp(multiFirstX - tw / 2, 2, targetW - tw - 2);
    ctx.fillStyle = "#0284c7";
    ctx.fillRect(bx, 2, tw, 16);
    ctx.strokeStyle = "#38bdf8";
    ctx.lineWidth = 1;
    ctx.strokeRect(bx + 0.5, 2.5, tw - 1, 15);
    ctx.fillStyle = "#ffffff";
    ctx.fillText(lbl, bx + 5, 13);
    ctx.restore();
  }

  // 7b. Active magnetic snap guide line
  if (activeSnapSec !== null && Number.isFinite(activeSnapSec)) {
    const sx = xOf(activeSnapSec);
    ctx.save();
    ctx.strokeStyle = "rgba(56, 189, 248, 0.35)";
    ctx.lineWidth = 5;
    ctx.beginPath();
    ctx.moveTo(sx, 0);
    ctx.lineTo(sx, H);
    ctx.stroke();
    ctx.strokeStyle = "#38bdf8";
    ctx.lineWidth = 1.5;
    ctx.setLineDash([3, 2]);
    ctx.beginPath();
    ctx.moveTo(sx, 0);
    ctx.lineTo(sx, H);
    ctx.stroke();
    ctx.restore();
  }

  // 7c. Marquee selection box
  if (tlDrag?.kind === "marquee" && tlDrag.moved) {
    const rx0 = Math.min(tlDrag.startX, tlDrag.curX);
    const ry0 = Math.min(tlDrag.startY, tlDrag.curY);
    const rw = Math.abs(tlDrag.curX - tlDrag.startX);
    const rh = Math.abs(tlDrag.curY - tlDrag.startY);
    ctx.save();
    ctx.fillStyle = "rgba(56, 189, 248, 0.16)";
    ctx.fillRect(rx0, ry0, rw, rh);
    ctx.strokeStyle = "rgba(56, 189, 248, 0.9)";
    ctx.lineWidth = 1.2;
    ctx.setLineDash([4, 3]);
    ctx.strokeRect(rx0 + 0.5, ry0 + 0.5, Math.max(0, rw - 1), Math.max(0, rh - 1));
    ctx.restore();
  }

  // 8. Playhead
  const px = xOf(state.currentTime);
  ctx.strokeStyle = "#ffffff";
  ctx.lineWidth = 2;
  ctx.beginPath();
  ctx.moveTo(px, 0);
  ctx.lineTo(px, H);
  ctx.stroke();
  ctx.fillStyle = "#ffffff";
  ctx.beginPath();
  ctx.moveTo(px - 6, 0);
  ctx.lineTo(px + 6, 0);
  ctx.lineTo(px, 9);
  ctx.closePath();
  ctx.fill();
}

function attachTimelineEvents() {
  const canvas = document.getElementById("vs-timeline-canvas");
  const scrollWrap = document.getElementById("vs-timeline-scroll");
  if (!canvas || !scrollWrap || canvas.dataset.bound) return;
  canvas.dataset.bound = "1";

  const timeFromEvent = (ev) => {
    const rect = canvas.getBoundingClientRect();
    const x = clamp(ev.clientX - rect.left, 0, canvas.width);
    return (x / Math.max(1, canvas.width)) * getActiveDuration();
  };
  const outToEdlSec = (outSec) => (isPreviewActive() ? outToSrc(outSec) : outSec);
  const edlToPlayheadSec = (srcSec) => (isPreviewMappingEditable() ? srcToOut(srcSec) : srcSec);

  canvas.addEventListener("pointerdown", (ev) => {
    const rect = canvas.getBoundingClientRect();
    const x = ev.clientX - rect.left;
    const y = ev.clientY - rect.top;
    const previewMode = isPreviewActive();
    const previewEditable = isPreviewMappingEditable();
    const activeDur = getActiveDuration();
    const t = timeFromEvent(ev);
    const tSrc = outToEdlSec(t);
    const xOf = (srcSec) => (clamp(edlToPlayheadSec(srcSec), 0, activeDur) / Math.max(0.001, activeDur)) * canvas.width;

    // 1. Check pins rows (staggered hitboxes, topmost lane first)
    if (y >= 126) {
      if (previewMode && !previewEditable) {
        tlDrag = { kind: "scrub" };
        canvas.setPointerCapture(ev.pointerId);
        seekTo(t);
        return;
      }
      const startMultiDrag = (clickedKind, clickedId, anchorOrigTimeSec, anchorOrigViewSec) => {
        const { annotations, markers } = getSelectedTimelineItems();
        const items = [
          ...annotations.map((ann) => ({
            kind: "annotation",
            id: ann.id,
            origId: ann.id,
            origTimeSec: ann.timeSec,
            origViewSec: getItemViewTime(ann),
            origPreviewTimeSec: ann.previewTimeSec,
            origPreviewVersion: ann.previewVersion,
            origStartSec: ann.startSec ?? ann.timeSec,
            origEndSec: ann.endSec ?? ann.timeSec,
            origFrame: ann.frame,
          })),
          ...markers.map((mk) => ({
            kind: "marker",
            id: mk.id,
            origId: mk.id,
            origTimeSec: mk.timeSec,
            origViewSec: getItemViewTime(mk),
            origPreviewTimeSec: mk.previewTimeSec,
            origPreviewVersion: mk.previewVersion,
            origFrame: mk.frame,
          })),
        ];
        tlDrag = {
          kind: "multi",
          items,
          clickedKind,
          clickedId,
          anchorKind: clickedKind,
          anchorId: clickedId,
          anchorOrigTimeSec,
          anchorOrigViewSec,
          startClickSec: tSrc,
          startClickViewSec: t,
          startX: x,
          startPlayhead: state.currentTime,
          dupOnDrag: Boolean(ev.ctrlKey || ev.metaKey),
          dupCreated: false,
          createdAnnIds: [],
          createdMarkerIds: [],
          origSelection: {
            annIds: [...state.selectedAnnotationIds],
            markerIds: [...state.selectedMarkerIds],
          },
          moved: false,
          pointerId: ev.pointerId,
        };
        canvas.setPointerCapture(ev.pointerId);
        canvas.style.cursor = tlDrag.dupOnDrag ? "copy" : "grabbing";
      };

      if (y < timelinePinHitboxes.annBandBottom) {
        for (let i = timelinePinHitboxes.annotations.length - 1; i >= 0; i--) {
          const hb = timelinePinHitboxes.annotations[i];
          if (Math.abs(x - hb.x) <= hb.r && Math.abs(y - hb.cy) <= hb.r) {
            const a = (state.edl.annotations || []).find((item) => item.id === hb.id);
            if (!a) break;
            if (ev.shiftKey) {
              toggleAnnotationSelection(a.id);
              drawTimeline();
              updateStudioRegions();
              return;
            }
            const aViewSec = getItemViewTime(a);
            if (hasMultiSelection() && isAnnotationSelected(a.id)) {
              startMultiDrag("annotation", a.id, a.timeSec, aViewSec);
              return;
            }
            setSingleAnnotationSelection(a.id);
            state.activeTab = "annotations";
            tlDrag = {
              kind: "annotation",
              annId: a.id,
              origId: a.id,
              origTimeSec: a.timeSec,
              origViewSec: aViewSec,
              origPreviewTimeSec: a.previewTimeSec,
              origPreviewVersion: a.previewVersion,
              origStartSec: a.startSec,
              origEndSec: a.endSec,
              origFrame: a.frame,
              startX: x,
              startPlayhead: state.currentTime,
              dupOnDrag: Boolean(ev.ctrlKey || ev.metaKey),
              dupCreated: false,
              moved: false,
              pointerId: ev.pointerId,
            };
            canvas.setPointerCapture(ev.pointerId);
            canvas.style.cursor = tlDrag.dupOnDrag ? "copy" : "grabbing";
            seekTo(aViewSec);
            render();
            return;
          }
        }
      } else {
        for (let i = timelinePinHitboxes.markers.length - 1; i >= 0; i--) {
          const hb = timelinePinHitboxes.markers[i];
          if (x >= hb.x0 && x <= hb.x1 && y >= hb.y0 && y <= hb.y1) {
            const m = (state.edl.markers || []).find((item) => item.id === hb.id);
            if (!m) break;
            if (ev.shiftKey) {
              toggleMarkerSelection(m.id);
              drawTimeline();
              updateStudioRegions();
              return;
            }
            const mViewSec = getItemViewTime(m);
            if (hasMultiSelection() && isMarkerSelected(m.id)) {
              startMultiDrag("marker", m.id, m.timeSec, mViewSec);
              return;
            }
            setSingleMarkerSelection(m.id);
            state.activeTab = "markers";
            tlDrag = {
              kind: "marker",
              markerId: m.id,
              origId: m.id,
              origTimeSec: m.timeSec,
              origViewSec: mViewSec,
              origPreviewTimeSec: m.previewTimeSec,
              origPreviewVersion: m.previewVersion,
              origFrame: m.frame,
              startX: x,
              startPlayhead: state.currentTime,
              dupOnDrag: Boolean(ev.ctrlKey || ev.metaKey),
              dupCreated: false,
              moved: false,
              pointerId: ev.pointerId,
            };
            canvas.setPointerCapture(ev.pointerId);
            canvas.style.cursor = tlDrag.dupOnDrag ? "copy" : "grabbing";
            seekTo(mViewSec);
            render();
            return;
          }
        }
      }
      // Empty space in pins band -> marquee box selection (or click to clear + seek)
      tlDrag = {
        kind: "marquee",
        startX: x,
        startY: y,
        curX: x,
        curY: y,
        additive: Boolean(ev.shiftKey),
        baseAnnIds: [...state.selectedAnnotationIds],
        baseMarkerIds: [...state.selectedMarkerIds],
        moved: false,
        startSec: t,
        pointerId: ev.pointerId,
      };
      canvas.setPointerCapture(ev.pointerId);
      canvas.style.cursor = "crosshair";
      return;
    }

    // 2. Check In / Out / Split handles -> select + snap playhead immediately (Source track only)
    if (!previewMode) {
      if (Math.abs(x - xOf(state.edl.inSec)) <= 8) {
        state.selectedDelimiter = { kind: "in" };
        tlDrag = { kind: "in", origVal: state.edl.inSec, startPlayhead: state.currentTime, moved: false, pointerId: ev.pointerId };
        canvas.setPointerCapture(ev.pointerId);
        seekTo(state.edl.inSec);
        return;
      }
      if (Math.abs(x - xOf(state.edl.outSec)) <= 8) {
        state.selectedDelimiter = { kind: "out" };
        tlDrag = { kind: "out", origVal: state.edl.outSec, startPlayhead: state.currentTime, moved: false, pointerId: ev.pointerId };
        canvas.setPointerCapture(ev.pointerId);
        seekTo(state.edl.outSec);
        return;
      }
      for (let i = 0; i < (state.edl.splits || []).length; i++) {
        if (Math.abs(x - xOf(state.edl.splits[i])) <= 7) {
          state.selectedDelimiter = { kind: "split", splitIdx: i };
          tlDrag = { kind: "split", splitIdx: i, origVal: state.edl.splits[i], startPlayhead: state.currentTime, moved: false, pointerId: ev.pointerId };
          canvas.setPointerCapture(ev.pointerId);
          seekTo(state.edl.splits[i]);
          return;
        }
      }
    }

    state.selectedDelimiter = null;

    // 3. Click on segment strip (20..52): check inline 🔊 seam button first, then toggle delete X (Source track only)
    if (!previewMode && y >= 20 && y <= 52) {
      for (const b of timelineSeamButtons) {
        if (x >= b.x0 && x <= b.x1 && y >= b.y0 && y <= b.y1) {
          previewSeam(b.segIndex);
          return;
        }
      }
      const segs = getSegments();
      const hit = segs.find((s) => tSrc >= s.startSec && tSrc <= s.endSec);
      if (hit) {
        toggleSegmentDelete(hit.index);
        return;
      }
    }

    // 4. Scrub playhead
    tlDrag = { kind: "scrub" };
    canvas.setPointerCapture(ev.pointerId);
    seekTo(t);
  });

  canvas.addEventListener("pointermove", (ev) => {
    const rect = canvas.getBoundingClientRect();
    const x = ev.clientX - rect.left;
    const y = ev.clientY - rect.top;
    const dur = state.meta?.duration || 1;

    if (!tlDrag) {
      if (y >= 126 && y < timelinePinHitboxes.annBandBottom) {
        const hitAnn = timelinePinHitboxes.annotations.some((hb) => Math.abs(x - hb.x) <= hb.r && Math.abs(y - hb.cy) <= hb.r);
        canvas.style.cursor = hitAnn ? (ev.ctrlKey || ev.metaKey ? "copy" : "grab") : "";
      } else if (y >= timelinePinHitboxes.annBandBottom && timelinePinHitboxes.markers.length > 0) {
        const hitMarker = timelinePinHitboxes.markers.some((hb) => x >= hb.x0 && x <= hb.x1 && y >= hb.y0 && y <= hb.y1);
        canvas.style.cursor = hitMarker ? (ev.ctrlKey || ev.metaKey ? "copy" : "grab") : "";
      } else {
        canvas.style.cursor = "";
      }
      return;
    }
    const tOut = timeFromEvent(ev);
    const tSrc = outToEdlSec(tOut);
    const bypassSnap = Boolean(ev.shiftKey);
    if (tlDrag.kind === "scrub") {
      activeSnapSec = null;
      seekTo(tOut);
    } else if (tlDrag.kind === "marquee") {
      tlDrag.curX = clamp(x, 0, canvas.width);
      tlDrag.curY = clamp(y, 0, canvas.height);
      if (!tlDrag.moved && Math.hypot(x - tlDrag.startX, y - tlDrag.startY) < 4) return;
      tlDrag.moved = true;
      const rx0 = Math.min(tlDrag.startX, tlDrag.curX);
      const rx1 = Math.max(tlDrag.startX, tlDrag.curX);
      const ry0 = Math.min(tlDrag.startY, tlDrag.curY);
      const ry1 = Math.max(tlDrag.startY, tlDrag.curY);
      const hitAnnIds = timelinePinHitboxes.annotations
        .filter((hb) => hb.x + 6 >= rx0 && hb.x - 6 <= rx1 && hb.cy + 6 >= ry0 && hb.cy - 6 <= ry1)
        .map((hb) => hb.id);
      const hitMarkerIds = timelinePinHitboxes.markers
        .filter((hb) => hb.x1 >= rx0 && hb.x0 <= rx1 && hb.y1 >= ry0 && hb.y0 <= ry1)
        .map((hb) => hb.id);
      if (tlDrag.additive) {
        state.selectedAnnotationIds = [...new Set([...tlDrag.baseAnnIds, ...hitAnnIds])];
        state.selectedMarkerIds = [...new Set([...tlDrag.baseMarkerIds, ...hitMarkerIds])];
      } else {
        state.selectedAnnotationIds = hitAnnIds;
        state.selectedMarkerIds = hitMarkerIds;
      }
      syncPrimarySelectionFromSets();
      drawTimeline();
    } else if (tlDrag.kind === "multi") {
      if (!tlDrag.moved && Math.abs(x - tlDrag.startX) < 4) return;
      tlDrag.moved = true;
      if (tlDrag.dupOnDrag && !tlDrag.dupCreated) {
        const newAnnIds = [];
        const newMarkerIds = [];
        for (const it of tlDrag.items) {
          if (it.kind === "annotation") {
            const src = (state.edl.annotations || []).find((a) => a.id === it.id);
            if (src) {
              const cloned = cloneAnnotationAt(src, src.timeSec);
              state.edl.annotations.push(cloned);
              it.id = cloned.id;
              newAnnIds.push(cloned.id);
              if (tlDrag.anchorKind === "annotation" && tlDrag.anchorId === it.origId) {
                tlDrag.anchorId = cloned.id;
              }
            }
          } else if (it.kind === "marker") {
            const src = (state.edl.markers || []).find((m) => m.id === it.id);
            if (src) {
              const cloned = cloneMarkerAt(src, src.timeSec);
              state.edl.markers.push(cloned);
              it.id = cloned.id;
              newMarkerIds.push(cloned.id);
              if (tlDrag.anchorKind === "marker" && tlDrag.anchorId === it.origId) {
                tlDrag.anchorId = cloned.id;
              }
            }
          }
        }
        tlDrag.createdAnnIds = newAnnIds;
        tlDrag.createdMarkerIds = newMarkerIds;
        tlDrag.dupCreated = true;
        state.selectedAnnotationIds = [...newAnnIds];
        state.selectedMarkerIds = [...newMarkerIds];
        syncPrimarySelectionFromSets();
        canvas.style.cursor = "copy";
      }
      const excludeAnnIds = new Set(tlDrag.items.filter((it) => it.kind === "annotation").map((it) => it.id));
      const excludeMarkerIds = new Set(tlDrag.items.filter((it) => it.kind === "marker").map((it) => it.id));
      const previewMode = isPreviewActive();
      const pv = Number(state.preview?.previewVersion || 1);
      const viewDur = getActiveDuration() || dur;
      const rawViewDelta = tOut - tlDrag.startClickViewSec;
      const minViewDelta = Math.max(...tlDrag.items.map((it) => -it.origViewSec));
      const maxViewDelta = Math.min(...tlDrag.items.map((it) => viewDur - it.origViewSec));
      const proposedAnchorView = clamp(tlDrag.anchorOrigViewSec + rawViewDelta, 0, viewDur);
      const snapped = snapTimelineTime(proposedAnchorView, {
        excludeAnnIds,
        excludeMarkerIds,
        anchorPlayhead: tlDrag.startPlayhead,
        bypass: bypassSnap,
      });
      activeSnapSec = snapped.snapped ? snapped.snapSec : null;
      const snappedViewDelta = snapped.snapped ? snapped.time - tlDrag.anchorOrigViewSec : rawViewDelta;
      const viewDelta = clamp(snappedViewDelta, minViewDelta, maxViewDelta);
      const fps = state.meta?.fps || 30;
      for (const it of tlDrag.items) {
        const newViewSec = Number(clamp(it.origViewSec + viewDelta, 0, viewDur).toFixed(3));
        const newSrcSec = previewMode ? Number(clamp(outToSrc(newViewSec), 0, dur).toFixed(3)) : newViewSec;
        if (it.kind === "annotation") {
          const a = (state.edl.annotations || []).find((item) => item.id === it.id);
          if (a) {
            const span = Math.max(0, (it.origEndSec ?? it.origTimeSec) - (it.origStartSec ?? it.origTimeSec));
            const sMin = 0;
            const sMax = Math.max(0, dur - span);
            const clampedStart = Number(clamp(newSrcSec, sMin, sMax).toFixed(3));
            a.timeSec = clampedStart;
            a.startSec = clampedStart;
            a.endSec = Number((clampedStart + span).toFixed(3));
            a.frame = Math.round(a.timeSec * fps);
            if (previewMode) {
              a.previewTimeSec = newViewSec;
              a.previewVersion = pv;
            } else {
              delete a.previewTimeSec;
              delete a.previewVersion;
            }
          }
        } else if (it.kind === "marker") {
          const m = (state.edl.markers || []).find((item) => item.id === it.id);
          if (m) {
            m.timeSec = newSrcSec;
            m.frame = Math.round(m.timeSec * fps);
            if (previewMode) {
              m.previewTimeSec = newViewSec;
              m.previewVersion = pv;
            } else {
              delete m.previewTimeSec;
              delete m.previewVersion;
            }
          }
        }
      }
      seekTo(clamp(tlDrag.anchorOrigViewSec + viewDelta, 0, viewDur));
      drawTimeline();
    } else if (tlDrag.kind === "marker") {
      if (!tlDrag.moved && Math.abs(x - tlDrag.startX) < 4) return;
      tlDrag.moved = true;
      if (tlDrag.dupOnDrag && !tlDrag.dupCreated) {
        const src = (state.edl.markers || []).find((item) => item.id === tlDrag.markerId);
        if (src) {
          const cloned = cloneMarkerAt(src, src.timeSec, isPreviewActive() ? getItemViewTime(src) : null);
          state.edl.markers.push(cloned);
          tlDrag.markerId = cloned.id;
          tlDrag.dupCreated = true;
          setSingleMarkerSelection(cloned.id);
          canvas.style.cursor = "copy";
        }
      }
      const m = (state.edl.markers || []).find((item) => item.id === tlDrag.markerId);
      if (m) {
        const previewMode = isPreviewActive();
        const viewDur = getActiveDuration() || dur;
        const snapped = snapTimelineTime(clamp(tOut, 0, viewDur), {
          excludeKind: "marker",
          excludeId: m.id,
          anchorPlayhead: tlDrag.startPlayhead,
          bypass: bypassSnap,
        });
        activeSnapSec = snapped.snapped ? snapped.snapSec : null;
        const newViewSec = Number(clamp(snapped.time, 0, viewDur).toFixed(3));
        const newSrcSec = previewMode ? Number(clamp(outToSrc(newViewSec), 0, dur).toFixed(3)) : newViewSec;
        m.timeSec = newSrcSec;
        m.frame = Math.round(newSrcSec * (state.meta?.fps || 30));
        if (previewMode) {
          m.previewTimeSec = newViewSec;
          m.previewVersion = Number(state.preview?.previewVersion || 1);
        } else {
          delete m.previewTimeSec;
          delete m.previewVersion;
        }
        seekTo(newViewSec);
        drawTimeline();
      }
    } else if (tlDrag.kind === "annotation") {
      if (!tlDrag.moved && Math.abs(x - tlDrag.startX) < 4) return;
      tlDrag.moved = true;
      if (tlDrag.dupOnDrag && !tlDrag.dupCreated) {
        const src = (state.edl.annotations || []).find((item) => item.id === tlDrag.annId);
        if (src) {
          const cloned = cloneAnnotationAt(src, src.timeSec, isPreviewActive() ? getItemViewTime(src) : null);
          state.edl.annotations.push(cloned);
          tlDrag.annId = cloned.id;
          tlDrag.dupCreated = true;
          setSingleAnnotationSelection(cloned.id);
          canvas.style.cursor = "copy";
        }
      }
      const a = (state.edl.annotations || []).find((item) => item.id === tlDrag.annId);
      if (a) {
        const previewMode = isPreviewActive();
        const viewDur = getActiveDuration() || dur;
        const snapped = snapTimelineTime(clamp(tOut, 0, viewDur), {
          excludeKind: "annotation",
          excludeId: a.id,
          anchorPlayhead: tlDrag.startPlayhead,
          bypass: bypassSnap,
        });
        activeSnapSec = snapped.snapped ? snapped.snapSec : null;
        const newViewSec = Number(clamp(snapped.time, 0, viewDur).toFixed(3));
        const newSrcSec = previewMode ? Number(clamp(outToSrc(newViewSec), 0, dur).toFixed(3)) : newViewSec;
        const span = Math.max(0, (tlDrag.origEndSec ?? tlDrag.origTimeSec) - (tlDrag.origStartSec ?? tlDrag.origTimeSec));
        const clampedStart = Number(clamp(newSrcSec, 0, Math.max(0, dur - span)).toFixed(3));
        a.timeSec = clampedStart;
        a.startSec = clampedStart;
        a.endSec = Number((clampedStart + span).toFixed(3));
        a.frame = Math.round(a.timeSec * (state.meta?.fps || 30));
        if (previewMode) {
          a.previewTimeSec = newViewSec;
          a.previewVersion = Number(state.preview?.previewVersion || 1);
        } else {
          delete a.previewTimeSec;
          delete a.previewVersion;
        }
        seekTo(newViewSec);
        drawTimeline();
      }
    } else if (tlDrag.kind === "in") {
      tlDrag.moved = true;
      const snapped = snapTimelineTime(clamp(tSrc, 0, Math.max(0, state.edl.outSec - 0.05)), {
        excludeKind: "in",
        anchorPlayhead: tlDrag.startPlayhead,
        bypass: bypassSnap,
      });
      activeSnapSec = snapped.snapped ? snapped.snapSec : null;
      state.edl.inSec = Number(clamp(snapped.time, 0, Math.max(0, state.edl.outSec - 0.05)).toFixed(3));
      seekTo(state.edl.inSec);
    } else if (tlDrag.kind === "out") {
      tlDrag.moved = true;
      const snapped = snapTimelineTime(clamp(tSrc, state.edl.inSec + 0.05, dur), {
        excludeKind: "out",
        anchorPlayhead: tlDrag.startPlayhead,
        bypass: bypassSnap,
      });
      activeSnapSec = snapped.snapped ? snapped.snapSec : null;
      state.edl.outSec = Number(clamp(snapped.time, state.edl.inSec + 0.05, dur).toFixed(3));
      seekTo(state.edl.outSec);
    } else if (tlDrag.kind === "split") {
      tlDrag.moved = true;
      const snapped = snapTimelineTime(clamp(tSrc, state.edl.inSec + 0.03, state.edl.outSec - 0.03), {
        excludeKind: "split",
        excludeSplitIdx: tlDrag.splitIdx,
        anchorPlayhead: tlDrag.startPlayhead,
        bypass: bypassSnap,
      });
      activeSnapSec = snapped.snapped ? snapped.snapSec : null;
      const v = Number(clamp(snapped.time, state.edl.inSec + 0.03, state.edl.outSec - 0.03).toFixed(3));
      state.edl.splits[tlDrag.splitIdx] = v;
      seekTo(v);
    }
  });

  const finishTimelineDrag = () => {
    if (!tlDrag) return;
    const d = tlDrag;
    const { kind, moved, selChanged } = d;
    tlDrag = null;
    activeSnapSec = null;
    canvas.style.cursor = "";
    if (kind === "marquee") {
      if (!moved) {
        if (!d.additive) clearTimelineSelection();
        seekTo(d.startSec);
      }
      updateStudioRegions();
      return;
    }
    if (kind === "multi") {
      if (moved) {
        state.edl.annotations.sort((a, b) => a.timeSec - b.timeSec);
        state.edl.markers.sort((a, b) => a.timeSec - b.timeSec);
        markDirtyAndSync();
        updateStudioRegions();
        if (d.dupCreated) showToast(`Duplicati ${d.items.length} elementi`, "success");
      } else {
        if (d.clickedKind === "annotation") {
          setSingleAnnotationSelection(d.clickedId);
          state.activeTab = "annotations";
        } else if (d.clickedKind === "marker") {
          setSingleMarkerSelection(d.clickedId);
          state.activeTab = "markers";
        }
        seekTo(d.anchorOrigViewSec ?? d.anchorOrigTimeSec);
        render();
      }
      return;
    }
    if (kind === "marker" && moved) {
      state.edl.markers.sort((a, b) => a.timeSec - b.timeSec);
      markDirtyAndSync();
      updateStudioRegions();
    } else if (kind === "annotation" && moved) {
      state.edl.annotations.sort((a, b) => a.timeSec - b.timeSec);
      markDirtyAndSync();
      updateStudioRegions();
    } else if (kind !== "scrub" && moved) {
      state.edl.splits.sort((a, b) => a - b);
      markDirtyAndSync();
      updateStudioRegions();
    } else {
      drawTimeline();
      if (selChanged) {
        syncStageAnnotationComposer();
        const insEl = document.getElementById("vs-inspector-mount");
        if (insEl) {
          insEl.innerHTML = renderInspector();
          autoSizeAllInspectorFields();
        }
      }
    }
  };

  canvas.addEventListener("pointerup", finishTimelineDrag);
  canvas.addEventListener("pointercancel", finishTimelineDrag);

  scrollWrap.addEventListener("scroll", () => {
    state.timelineScrollLeft = scrollWrap.scrollLeft;
  });

  scrollWrap.addEventListener(
    "wheel",
    (ev) => {
      // Premiere-style horizontal pan: Shift + mouse wheel
      if (ev.shiftKey) {
        ev.preventDefault();
        const delta = Math.abs(ev.deltaY) >= Math.abs(ev.deltaX) ? ev.deltaY : ev.deltaX;
        scrollWrap.scrollLeft += delta * 1.25;
        state.timelineScrollLeft = scrollWrap.scrollLeft;
        return;
      }
      // Native trackpad horizontal swipe -> pan horizontally without zooming
      if (Math.abs(ev.deltaX) > Math.abs(ev.deltaY)) {
        return;
      }
      // Vertical wheel -> zoom centered on cursor
      ev.preventDefault();
      const factor = ev.deltaY < 0 ? 1.25 : 0.8;
      setZoomCenteredOnCursor(state.zoom * factor);
    },
    { passive: false }
  );
}

// ---------------------------------------------------------------------------
// Rendering
// ---------------------------------------------------------------------------
function renderPicker() {
  mountedMediaUrl = null;
  mountedMediaType = null;
  const recentHtml = state.recent.length
    ? state.recent
        .map(
          (r) => `
        <button type="button" class="vs-file-item" data-action="open-path" data-path="${esc(r.path)}">
          <div>
            <div><strong>${esc(r.name)}</strong></div>
            <div class="vs-file-meta">${esc(r.path)}</div>
          </div>
          <span class="vs-badge">${r.splitsCount || 0} tagli · ${r.markersCount || 0} M · ${r.annotationsCount || 0} A</span>
        </button>`
        )
        .join("")
    : `<div class="vs-muted">Nessun progetto recente.</div>`;

  const filesHtml = state.files.length
    ? state.files
        .map(
          (f) => `
        <button type="button" class="vs-file-item" data-action="open-path" data-path="${esc(f.path)}">
          <div>
            <div><strong>${esc(f.name)}</strong></div>
            <div class="vs-file-meta">${esc(f.dir)}</div>
          </div>
          <span class="vs-badge">${f.mediaType === "video" ? "VIDEO" : "AUDIO"} · ${f.sizeMb} MB</span>
        </button>`
        )
        .join("")
    : `<div class="vs-muted">Nessun file video o audio trovato in questa cartella.</div>`;

  rootEl.innerHTML = `
    <div class="vs-header">
      <div class="vs-header-left">
        <span class="vs-title">Video &amp; Audio Studio</span>
        <span class="vs-badge vs-badge-accent">Frame-Accurate · Waveform · Annotazioni</span>
      </div>
      ${state.meta ? `<button type="button" class="vs-btn" data-action="back-to-studio">Torna al progetto</button>` : ""}
    </div>

    ${state.error ? `<div class="vs-card" style="border-color:var(--vs-danger);color:var(--vs-danger);">${esc(state.error)}</div>` : ""}

    <div class="vs-picker">
      <div class="vs-card">
        <h3>Apri file video o audio (percorso diretto)</h3>
        <div class="vs-row">
          <input id="vs-path-input" class="vs-input" style="flex:1;min-width:220px;" placeholder="Es. D:\\Video\\clip.mp4 oppure D:\\Musica\\brano.mp3" value="${esc(state.pathInput)}">
          <button type="button" class="vs-btn" data-action="pick-file" ${state.pickingPath ? "disabled" : ""} title="Apri finestra di esplorazione file di Windows">${ico("folder")} Sfoglia...</button>
          <button type="button" class="vs-btn vs-btn-primary" data-action="open-input-path">Apri nello Studio</button>
        </div>
      </div>

      <div class="vs-card">
        <h3>Progetti recenti</h3>
        <div class="vs-file-list">${recentHtml}</div>
      </div>

      <div class="vs-card">
        <h3>Esplora cartella media</h3>
        <div class="vs-row" style="margin-bottom:8px;">
          <input id="vs-dir-input" class="vs-input" style="flex:1;min-width:200px;" placeholder="Cartella locale..." value="${esc(state.dirInput || state.currentDir)}">
          <button type="button" class="vs-btn" data-action="pick-folder" ${state.pickingPath ? "disabled" : ""} title="Scegli una cartella da Esplora Risorse">${ico("folder")} Sfoglia...</button>
          <button type="button" class="vs-btn" data-action="browse-dir" title="Carica i file media dalla cartella indicata">Apri</button>
        </div>
        <div class="vs-file-list">${filesHtml}</div>
      </div>
    </div>
  `;
}

function renderInspector() {
  const segs = getSegments();
  const isVideo = state.meta?.mediaType === "video";
  const diffInfo = computeEdlDiff(state.lastSent?.edl || null, state.edl);

  let bodyHtml = "";
  if (state.activeTab === "segments") {
    bodyHtml = `
      <div class="vs-item-list">
        ${segs
          .map(
            (s) => `
          <div class="vs-item-card ${s.deleted ? "deleted" : ""}">
            <div class="vs-item-head">
              <div class="vs-item-head-left">
                <strong>Spezzone ${s.index + 1}</strong>
                <span class="vs-mono">${fmtTime(s.startSec)} → ${fmtTime(s.endSec)}</span>
                <span class="vs-muted">(${s.durationSec.toFixed(2)}s)</span>
              </div>
              <div class="vs-tool-group">
                <button type="button" class="vs-btn vs-btn-sm vs-btn-icon" data-action="seek" data-sec="${s.startSec}" title="Vai all'inizio dello spezzone" aria-label="Vai allo spezzone">${ico("crosshair")}</button>
                ${
                  s.deleted
                    ? `<button type="button" class="vs-btn vs-btn-sm vs-btn-icon" data-action="preview-seam" data-seg="${s.index}" title="Ascolta giunzione" aria-label="Ascolta giunzione">${ico("splice")}</button>`
                    : `<button type="button" class="vs-btn vs-btn-sm vs-btn-icon" data-hold-replay="end" data-sec="${s.endSec}" title="Tieni premuto per ascoltare l'ultimo secondo" aria-label="Ascolta ultimo secondo">${ico("headphones")}</button>`
                }
                <button type="button" class="vs-btn vs-btn-sm vs-btn-icon ${s.deleted ? "" : "vs-btn-danger"}" data-action="toggle-seg" data-seg="${s.index}" title="${s.deleted ? "Ripristina spezzone" : "Elimina spezzone"}" aria-label="${s.deleted ? "Ripristina" : "Elimina"}">
                  ${s.deleted ? ico("undo") : ico("close")}
                </button>
              </div>
            </div>
          </div>`
          )
          .join("")}
      </div>
      ${
        state.edl.splits.length > 0
          ? `<div class="vs-row" style="margin-top:4px;">
              <span class="vs-muted">Tagli intermedi:</span>
              ${state.edl.splits
                .map(
                  (sp, idx) =>
                    `<span class="vs-seg-group"><button type="button" class="vs-btn vs-btn-sm" data-hold-replay="point" data-sec="${sp}" title="Tieni premuto per ascoltare 1s prima del taglio">${ico("headphones")} ${fmtTime(sp)}</button><button type="button" class="vs-btn vs-btn-sm vs-btn-icon vs-btn-danger" data-action="remove-split" data-idx="${idx}" title="Rimuovi taglio">${ico("close")}</button></span>`
                )
                .join("")}
            </div>`
          : `<div class="vs-muted">Usa <strong>Taglia</strong> (S) per dividere in spezzoni, poi clicca uno spezzone sulla timeline per escluderlo.</div>`
      }
    `;
  } else if (state.activeTab === "markers") {
    bodyHtml = `
      <div class="vs-row" style="justify-content:space-between;">
        <span class="vs-muted">Marker puntuali con testo/istruzioni per l'agente (non spezzano il video).</span>
        <button type="button" class="vs-btn vs-btn-sm vs-btn-primary" data-action="add-marker" title="Aggiungi marker al cursore (M)">${ico("bookmark")} Nuovo Marker</button>
      </div>
      <div class="vs-item-list">
        ${
          state.edl.markers.length === 0
            ? `<div class="vs-muted">Nessun marker ancora. Premi <strong>M</strong> sul punto desiderato.</div>`
            : state.edl.markers
                .map(
                  (m) => `
              <div class="vs-item-card ${isMarkerSelected(m.id) ? "selected" : ""}">
                <div class="vs-item-head">
                  <div class="vs-tool-group">
                    <span class="vs-badge" style="border-color:var(--vs-purple);color:var(--vs-purple);">${esc(m.id)}</span>
                    ${
                      diffInfo.markersMap[m.id]?.status === "modified"
                        ? `<span class="vs-badge vs-badge-warn" title="${esc(diffInfo.markersMap[m.id].delta)}">Modificato · ${esc(diffInfo.markersMap[m.id].delta)}</span>`
                        : diffInfo.markersMap[m.id]?.status === "added"
                        ? `<span class="vs-badge vs-badge-success">Nuovo</span>`
                        : ""
                    }
                    <span class="vs-mono" title="${isPreviewActive() && Math.abs(getItemViewTime(m) - m.timeSec) > 0.005 ? `Sorgente: ${fmtTime(m.timeSec)}` : ""}">${fmtTime(getItemViewTime(m))}${isVideo ? ` (#${m.frame || 0})` : ""}</span>
                    <select class="vs-select" data-marker-cat="${esc(m.id)}">
                      ${MARKER_CATEGORIES.map((c) => `<option value="${esc(c)}" ${m.category === c ? "selected" : ""}>${esc(c)}</option>`).join("")}
                    </select>
                  </div>
                  <div class="vs-tool-group">
                    <button type="button" class="vs-btn vs-btn-sm vs-btn-icon" data-action="seek-marker" data-id="${esc(m.id)}" data-sec="${getItemViewTime(m)}" title="Vai al marker" aria-label="Vai al marker">${ico("crosshair")}</button>
                    <button type="button" class="vs-btn vs-btn-sm vs-btn-icon" data-hold-replay="point" data-sec="${getItemViewTime(m)}" title="Tieni premuto per ascoltare 1s prima del marker" aria-label="Cue marker">${ico("headphones")}</button>
                    ${isVideo ? `<button type="button" class="vs-btn vs-btn-sm vs-btn-icon" data-action="snap-marker" data-sec="${m.timeSec}" title="Salva istantanea PNG" aria-label="Istantanea PNG">${ico("camera")}</button>` : ""}
                    <button type="button" class="vs-btn vs-btn-sm vs-btn-icon vs-btn-danger" data-action="del-marker" data-id="${esc(m.id)}" title="Elimina marker" aria-label="Elimina marker">${ico("trash")}</button>
                  </div>
                </div>
                <textarea class="vs-textarea" data-marker-text="${esc(m.id)}" placeholder="Scrivi il testo da inserire o le istruzioni per l'agente su questo punto...">${esc(m.text || "")}</textarea>
              </div>`
                )
                .join("")
        }
      </div>
      ${
        diffInfo.removedMarkers.length > 0
          ? `<div class="vs-diff-removed-box"><strong>Eliminati dall'ultimo invio:</strong> ${diffInfo.removedMarkers.map((rm) => esc(rm.id)).join(", ")}</div>`
          : ""
      }
    `;
  } else if (state.activeTab === "annotations" && isVideo) {
    const W = state.meta?.width || 0;
    const H = state.meta?.height || 0;
    bodyHtml = `
      <div class="vs-muted">Disegna sul video una <strong>Casella di testo</strong> (con Testo da inserire + Nota AI) o una forma grafica per dare istruzioni precise all'Agente.</div>
      <div class="vs-item-list">
        ${
          state.edl.annotations.length === 0
            ? `<div class="vs-muted">Nessuna annotazione grafica ancora.</div>`
            : state.edl.annotations
                .map((a) => {
                  const shapes = getAnnotationShapes(a);
                  const first = shapes[0] || a;
                  const isTb = isTextBoxAnnotation(a);
                  const pxInfo =
                    shapes.length > 1
                      ? `${shapes.length} forme: ${shapes.map((s) => s.shape).join(" + ")}`
                      : first.shape === "rect" || first.shape === "ellipse" || first.shape === "textbox"
                      ? `${Math.round(first.x * W)},${Math.round(first.y * H)} ${Math.round(first.w * W)}×${Math.round(first.h * H)}px`
                      : first.shape === "arrow" || first.shape === "line"
                      ? `${Math.round(first.x1 * W)},${Math.round(first.y1 * H)} → ${Math.round(first.x2 * W)},${Math.round(first.y2 * H)}px`
                      : `${(first.points || []).length} punti`;
                  const fieldsHtml = isTb
                    ? `<div class="vs-ann-dual-fields">
                        <div class="vs-ann-field">
                          <label class="vs-ann-field-lbl is-text">Testo da inserire</label>
                          <textarea class="vs-textarea vs-ann-field-input" data-ann-text="${esc(a.id)}" placeholder="Testo esatto da inserire nel video...">${esc(a.textToInsert || "")}</textarea>
                        </div>
                        <div class="vs-ann-field">
                          <label class="vs-ann-field-lbl">Nota per Agente AI</label>
                          <textarea class="vs-textarea vs-ann-field-input" data-ann-note="${esc(a.id)}" placeholder="Istruzioni per l'agente (stile, animazione, font, comportamento)...">${esc(a.agentNote || "")}</textarea>
                        </div>
                      </div>`
                    : `<div class="vs-ann-field">
                        <label class="vs-ann-field-lbl">Nota per Agente AI</label>
                        <textarea class="vs-textarea vs-ann-field-input" data-ann-label="${esc(a.id)}" placeholder="Istruzioni per l'agente su questa annotazione...">${esc(a.label || "")}</textarea>
                      </div>`;
                  return `
                  <div class="vs-item-card ${isAnnotationSelected(a.id) ? "selected" : ""}">
                    <div class="vs-item-head">
                      <div class="vs-item-head-left">
                        <span class="vs-swatch" style="background:${esc(a.color)};cursor:default;"></span>
                        <strong>${esc(a.id)}</strong>
                        ${
                          diffInfo.annotationsMap[a.id]?.status === "modified"
                            ? `<span class="vs-badge vs-badge-warn" title="${esc(diffInfo.annotationsMap[a.id].delta)}">Modificato · ${esc(diffInfo.annotationsMap[a.id].delta)}</span>`
                            : diffInfo.annotationsMap[a.id]?.status === "added"
                            ? `<span class="vs-badge vs-badge-success">Nuovo</span>`
                            : ""
                        }
                        <span class="vs-badge ${isTb ? "vs-badge-accent" : ""}">${isTb ? `${ico("textBox")} Testo` : esc(shapes.length > 1 ? `${shapes.length} forme` : first.shape)}</span>
                        <span class="vs-mono vs-hide-narrow">${esc(pxInfo)}</span>
                      </div>
                      <div class="vs-tool-group">
                        <input class="vs-input vs-mono" style="width:68px;padding:3px 5px;font-size:10.5px;" data-ann-start="${esc(a.id)}" value="${fmtTime(a.startSec)}" title="Inizio visibilità">
                        <span class="vs-muted">→</span>
                        <input class="vs-input vs-mono" style="width:68px;padding:3px 5px;font-size:10.5px;" data-ann-end="${esc(a.id)}" value="${fmtTime(a.endSec)}" title="Fine visibilità">
                        <button type="button" class="vs-btn vs-btn-sm vs-btn-icon" data-action="seek-ann" data-id="${esc(a.id)}" data-sec="${getItemViewTime(a)}" title="Vai all'annotazione" aria-label="Vai all'annotazione">${ico("crosshair")}</button>
                        <button type="button" class="vs-btn vs-btn-sm vs-btn-icon" data-hold-replay="point" data-sec="${getItemViewTime(a)}" title="Tieni premuto per ascoltare 1s prima dell'annotazione" aria-label="Cue annotazione">${ico("headphones")}</button>
                        <button type="button" class="vs-btn vs-btn-sm vs-btn-icon vs-btn-danger" data-action="del-ann" data-id="${esc(a.id)}" title="Elimina annotazione" aria-label="Elimina annotazione">${ico("trash")}</button>
                      </div>
                    </div>
                    ${fieldsHtml}
                  </div>`;
                })
                .join("")
        }
      </div>
      ${
        diffInfo.removedAnnotations.length > 0
          ? `<div class="vs-diff-removed-box"><strong>Eliminate dall'ultimo invio:</strong> ${diffInfo.removedAnnotations.map((ra) => esc(ra.id)).join(", ")}</div>`
          : ""
      }
    `;
  } else {
    // Export & Agent tab
    const c = state.edl.crop;
    const W = state.meta?.width || 0;
    const H = state.meta?.height || 0;
    bodyHtml = `
      <div class="vs-export-grid">
        <div class="vs-field">
          <label>Modalita taglio diretto</label>
          <select id="vs-exp-mode" class="vs-select">
            <option value="accurate" ${state.exportMode === "accurate" ? "selected" : ""}>Preciso al millisecondo (consigliato musica)</option>
            <option value="lossless" ${state.exportMode === "lossless" ? "selected" : ""}>Lossless rapido (solo 1 spezzone, keyframe)</option>
          </select>
        </div>
        ${
          isVideo
            ? `<div class="vs-field">
                <label>Qualita video</label>
                <select id="vs-exp-quality" class="vs-select">
                  <option value="standard" ${state.exportQuality === "standard" ? "selected" : ""}>Standard Social (CRF 17)</option>
                  <option value="master" ${state.exportQuality === "master" ? "selected" : ""}>Master Ri-Editing (CRF 12)</option>
                </select>
              </div>`
            : `<div class="vs-field">
                <label>Crossfade giunzioni audio</label>
                <select id="vs-exp-xfade" class="vs-select">
                  <option value="0" ${state.exportAudioXfadeMs === 0 ? "selected" : ""}>0 ms (secco)</option>
                  <option value="15" ${state.exportAudioXfadeMs === 15 ? "selected" : ""}>15 ms (musicale anti-click)</option>
                  <option value="30" ${state.exportAudioXfadeMs === 30 ? "selected" : ""}>30 ms (morbido)</option>
                </select>
              </div>`
        }
      </div>

      ${
        isVideo
          ? `<div class="vs-row">
              <label style="display:flex;align-items:center;gap:6px;cursor:pointer;">
                <input type="checkbox" id="vs-exp-crop" ${state.exportApplyCrop && c.enabled ? "checked" : ""} ${c.enabled ? "" : "disabled"}>
                <span>Applica Crop nel taglio diretto ${c.enabled ? `(${Math.round(c.x * W)}, ${Math.round(c.y * H)} · ${Math.round(c.w * W)}×${Math.round(c.h * H)}px)` : "(attiva prima Crop sopra il video)"}</span>
              </label>
            </div>`
          : ""
      }

      <div class="vs-field">
        <label>Note generali per l'agente (opzionali)</label>
        <textarea id="vs-project-notes" class="vs-textarea" placeholder="Es. Dopo i tagli applica reframe verticale 9:16 e sostituisci audio...">${esc(state.edl.notes || "")}</textarea>
      </div>

      ${
        !diffInfo.isFirstSend && diffInfo.totalChanges > 0
          ? `<div class="vs-diff-summary">
              <strong>Modifiche pronte per l'Agente (${diffInfo.totalChanges}):</strong>
              <div class="vs-muted">${diffInfo.summaryLines.slice(0, 3).map((l) => `• ${esc(l)}`).join(" &nbsp;·&nbsp; ")}${diffInfo.summaryLines.length > 3 ? ` &nbsp;(+${diffInfo.summaryLines.length - 3} altre)` : ""}</div>
            </div>`
          : ""
      }

      <div class="vs-row">
        <button type="button" class="vs-btn vs-btn-primary" data-action="export-direct" ${state.exporting ? "disabled" : ""}>
          ${ico("zap")} ${state.exporting ? "Esportazione in corso..." : "Esporta taglio diretto"}
        </button>
        ${
          diffInfo.isFirstSend
            ? `<button type="button" class="vs-btn" data-action="send-to-agent" ${state.sendingToAgent ? "disabled" : ""} title="${state.hostCaps.canSendMessage ? "Invia il piano di montaggio nella chat corrente" : "Avvia una nuova chat con il piano di montaggio"}">
                ${ico("sparkles")} ${state.sendingToAgent ? "Preparazione..." : "Invia all'Agente"}
              </button>`
            : `<button type="button" class="vs-btn vs-btn-primary" data-action="send-to-agent" ${state.sendingToAgent || diffInfo.totalChanges === 0 ? "disabled" : ""} title="Invia solo le modifiche rispetto all'ultimo invio">
                ${ico("sparkles")} ${state.sendingToAgent ? "Preparazione..." : diffInfo.totalChanges > 0 ? `Invia ${diffInfo.totalChanges} modifiche all'Agente` : "Nessuna modifica da inviare"}
              </button>
              <button type="button" class="vs-btn vs-btn-sm" data-action="send-to-agent-full" ${state.sendingToAgent ? "disabled" : ""} title="Invia di nuovo l'intero progetto completo">
                Invia tutto
              </button>`
        }
      </div>

      ${
        state.lastExportResult
          ? `<div class="vs-item-card" style="border-color:var(--vs-success);">
              <div><strong>Esportazione completata</strong> (${state.lastExportResult.durationSec}s · ${state.lastExportResult.sizeMb} MB)</div>
              <div class="vs-mono">${esc(state.lastExportResult.outputPath)}</div>
            </div>`
          : ""
      }

      ${
        state.lastAgentResult
          ? state.lastAgentResult.mode === "new_chat"
            ? `<div class="vs-item-card" style="border-color:var(--vs-success);">
                <div class="vs-row" style="justify-content:space-between;">
                  <strong>Nuova chat avviata in ${esc(state.lastAgentResult.projectName)}</strong>
                  <button type="button" class="vs-btn vs-btn-sm" data-action="copy-agent-prompt">${ico("copy")} Copia prompt</button>
                </div>
                <div>${esc(state.lastAgentResult.title)}</div>
                ${state.lastAgentResult.conversationId ? `<div class="vs-mono">ID: ${esc(state.lastAgentResult.conversationId)}</div>` : ""}
                <div class="vs-muted">Apri la nuova chat nella sidebar del progetto Back-Office per seguire l'elaborazione.</div>
              </div>`
            : state.lastAgentResult.mode === "current_chat"
            ? `<div class="vs-item-card" style="border-color:var(--vs-success);">
                <div><strong>Progetto inviato nella chat corrente</strong></div>
                <div class="vs-mono">${esc(state.lastAgentResult.edlPath)}</div>
              </div>`
            : state.lastAgentResult.mode === "injected_chat"
            ? `<div class="vs-item-card" style="border-color:var(--vs-success);">
                <div class="vs-row" style="justify-content:space-between;">
                  <strong>Prompt inserito nella chat attiva</strong>
                  <button type="button" class="vs-btn vs-btn-sm" data-action="copy-agent-prompt">${ico("copy")} Copia prompt</button>
                </div>
                <div class="vs-muted">Prompt inserito nella barra della chat attiva: premi Invio per avviare l'Agente.</div>
                <div class="vs-mono">${esc(state.lastAgentResult.edlPath)}</div>
              </div>`
            : `<div class="vs-item-card" style="border-color:var(--vs-warn);">
                <div class="vs-row" style="justify-content:space-between;">
                  <strong>EDL salvato — copia il prompt per l'Agente</strong>
                  <button type="button" class="vs-btn vs-btn-sm vs-btn-primary" data-action="copy-agent-prompt">${ico("copy")} Copia prompt</button>
                </div>
                <div class="vs-muted">${esc(state.lastAgentResult.error)}</div>
                <div class="vs-mono">${esc(state.lastAgentResult.edlPath)}</div>
                <textarea id="vs-agent-prompt-box" class="vs-textarea" readonly rows="5">${esc(state.lastAgentResult.promptText)}</textarea>
              </div>`
          : ""
      }
    `;
  }

  return `
    <div class="vs-inspector">
      <div class="vs-tabs">
        <button type="button" class="vs-tab ${state.activeTab === "segments" ? "active" : ""}" data-action="tab" data-tab="segments">Spezzoni (${segs.length})</button>
        <button type="button" class="vs-tab ${state.activeTab === "markers" ? "active" : ""}" data-action="tab" data-tab="markers">Marker (${state.edl.markers.length})</button>
        ${
          isVideo
            ? `<button type="button" class="vs-tab ${state.activeTab === "annotations" ? "active" : ""}" data-action="tab" data-tab="annotations">Annotazioni (${state.edl.annotations.length})</button>`
            : ""
        }
        <button type="button" class="vs-tab ${state.activeTab === "export" ? "active" : ""}" data-action="tab" data-tab="export">Esporta${!diffInfo.isFirstSend && diffInfo.totalChanges > 0 ? ` (${diffInfo.totalChanges})` : ""}</button>
      </div>
      ${bodyHtml}
    </div>
  `;
}

function buildHeaderHtml() {
  const m = state.meta;
  const isVideo = m.mediaType === "video";
  const netDur = getNetDuration();
  const techInfo = isVideo ? `VIDEO ${m.width}×${m.height} · ${m.fps}fps` : `AUDIO · ${m.sampleRate || 44100}Hz`;
  const durShort =
    Math.abs((m.duration || 0) - netDur) < 0.05
      ? fmtTime(m.duration).slice(0, 5)
      : `${fmtTime(m.duration).slice(0, 5)}→${fmtTime(netDur).slice(0, 5)}`;
  const saveLbl =
    state.saveStatus === "saved"
      ? "Salvato"
      : state.saveStatus === "saving"
      ? "Salvataggio..."
      : state.saveStatus === "error"
      ? "Errore salvataggio"
      : "Modificato";
  return `
    <div class="vs-header-left">
      <span class="vs-title" title="${esc(m.sourcePath)} — ${esc(techInfo)}">${esc(m.fileName)}</span>
      <span class="vs-badge vs-badge-accent vs-hide-narrow">${esc(techInfo)}</span>
      ${m.isProxy ? `<span class="vs-badge vs-badge-warn" title="Anteprima fluida proxy; export sempre su originale">Proxy</span>` : ""}
      <span class="vs-badge vs-badge-success" title="Durata originale ${fmtTime(m.duration)} → netta ${fmtTime(netDur)}">${durShort}</span>
    </div>
    <div class="vs-header-right">
      ${
        state.preview?.previewUrl
          ? `<div class="vs-track-switch" title="Alterna tra video originale e anteprima (tasto V)">
              <button type="button" class="vs-track-btn ${state.viewTrack === "source" ? "active" : ""}" data-action="switch-track" data-track="source">Originale</button>
              <button type="button" class="vs-track-btn ${state.viewTrack === "preview" ? "active" : ""}" data-action="switch-track" data-track="preview">Anteprima v${state.preview.previewVersion || 1}</button>
            </div>`
          : ""
      }
      <span id="vs-save-dot" class="vs-save-dot ${state.saveStatus}" title="${esc(saveLbl)}"></span>
      <span id="vs-save-badge" class="vs-badge vs-hide-narrow">${esc(saveLbl)}</span>
      <div class="vs-seg-group">
        <button type="button" id="vs-btn-undo" class="vs-btn vs-btn-icon" data-action="undo-edl" ${canUndoEdl() ? "" : "disabled"} title="Annulla ultima modifica (Ctrl+Z)" aria-label="Annulla">${ico("undo")}</button>
        <button type="button" id="vs-btn-redo" class="vs-btn vs-btn-icon" data-action="redo-edl" ${canRedoEdl() ? "" : "disabled"} title="Ripristina modifica (Ctrl+Y / Ctrl+Shift+Z)" aria-label="Ripristina">${ico("redo")}</button>
      </div>
      <button type="button" class="vs-btn vs-btn-icon" data-action="reload-edl" title="Ricarica modifiche dall'Agente" aria-label="Ricarica modifiche">${ico("refresh")}</button>
      <button type="button" class="vs-btn vs-btn-icon" data-action="open-picker" title="Apri un altro file video o audio" aria-label="Apri file">${ico("folder")}</button>
    </div>
  `;
}

function buildOverlayToolbarHtml() {
  return `
    <div class="vs-overlay-toolbar">
      <div class="vs-seg-group">
        ${[
          ["select", "cursor", "Seleziona e sposta annotazioni"],
          ["crop", "crop", "Ritaglio / Crop e Linea Specchio"],
          ["textbox", "textBox", "Casella di testo (area per Testo da inserire + Nota AI)"],
          ["rect", "rect", "Rettangolo"],
          ["ellipse", "ellipse", "Ellisse / Cerchio"],
          ["line", "line", "Linea (tieni Shift per linea dritta)"],
          ["arrow", "arrow", "Freccia (tieni Shift per freccia dritta)"],
          ["freehand", "pen", "Disegno libero"],
        ]
          .map(
            ([id, ic, tip]) =>
              `<button type="button" class="vs-btn vs-btn-icon ${state.overlayTool === id ? "vs-btn-active" : ""}" data-action="ov-tool" data-tool="${id}" title="${esc(tip)}" aria-label="${esc(tip)}">${ico(ic)}</button>`
          )
          .join("")}
      </div>
      <div class="vs-tool-group">
        ${COLORS.map(
          (col) =>
            `<button type="button" class="vs-swatch ${state.drawColor === col ? "active" : ""}" style="background:${col};" data-action="draw-color" data-color="${col}" title="Colore ${col}" aria-label="Colore ${col}"></button>`
        ).join("")}
        <div class="vs-seg-group" title="Spessore tratto">
          ${[
            [1.5, 4, "Tratto sottile"],
            [2, 6, "Tratto medio (default)"],
            [3.5, 8, "Tratto spesso"],
          ]
            .map(
              ([w, dotPx, title]) =>
                `<button type="button" class="vs-btn vs-btn-icon ${state.strokeWidth === w ? "vs-btn-active" : ""}" data-action="stroke-width" data-width="${w}" title="${title}" aria-label="${title}"><span class="vs-stroke-dot" style="width:${dotPx}px;height:${dotPx}px;"></span></button>`
            )
            .join("")}
        </div>
        <button type="button" class="vs-btn vs-btn-icon ${state.showAllAnnotations ? "vs-btn-active" : ""}" data-action="toggle-show-all-ann" aria-pressed="${state.showAllAnnotations}" title="Mostra sempre tutte le annotazioni su tutti i fotogrammi" aria-label="Mostra tutte le annotazioni">${ico("eye")}</button>
        <button type="button" class="vs-btn vs-btn-icon ${state.showSafeZones ? "vs-btn-active" : ""}" data-action="toggle-safe-zones" aria-pressed="${state.showSafeZones}" title="Guide Safe Zone Social (IG/TikTok 9:16 · YouTube 16:9)" aria-label="Guide Safe Zone Social">${ico("safeZone")}</button>
      </div>
    </div>
    ${
      state.overlayTool === "crop"
        ? `<div class="vs-crop-subbar">
            <div class="vs-seg-group">
              ${["free", "9:16", "4:5", "1:1", "16:9"]
                .map(
                  (p) =>
                    `<button type="button" class="vs-btn vs-btn-sm ${state.edl.crop.enabled && state.edl.crop.preset === p ? "vs-btn-active" : ""}" data-action="crop-preset" data-preset="${p}" title="Formato ritaglio ${p === "free" ? "libero" : p}">${p === "free" ? "Libero" : p}</button>`
                )
                .join("")}
            </div>
            <button type="button" class="vs-btn vs-btn-icon ${state.edl.crop.enabled ? "vs-btn-active" : ""}" data-action="toggle-crop" title="${state.edl.crop.enabled ? "Disattiva Crop" : "Attiva Crop"}" aria-label="Attiva/Disattiva Crop">${ico("crop")}</button>
            <button type="button" class="vs-btn vs-btn-icon ${state.edl.mirrorLineY != null ? "vs-btn-active" : ""}" data-action="toggle-mirror" title="${state.edl.mirrorLineY != null ? "Rimuovi Linea Specchio Y" : "Attiva Linea Specchio Y"}" aria-label="Linea Specchio Y">${ico("mirror")}</button>
          </div>`
        : ""
    }
  `;
}

function buildTransportHtml() {
  const isVideo = state.meta?.mediaType === "video";
  const fNum = isVideo ? getCurrentFrameNumber() : 0;
  return `
    <div class="vs-seg-group" data-role="transport-playback">
      <button type="button" class="vs-btn vs-btn-icon" data-action="seek-start" title="Vai all'inizio (punto In)" aria-label="Inizio">${ico("skipBack")}</button>
      <button type="button" class="vs-btn vs-btn-icon" data-action="step-jump" data-dir="-1" title="Salto indietro 1s (Shift+Click: -1 frame · Frecce tastiera: ±1 frame)" aria-label="Salto indietro">${ico("rewind")}</button>
      <button type="button" class="vs-btn vs-btn-primary vs-btn-icon" data-action="toggle-play" title="Play / Pausa (Spazio)" aria-label="Play / Pausa">${state.isPlaying ? ico("pause") : ico("play")}</button>
      <button type="button" class="vs-btn vs-btn-icon" data-action="step-jump" data-dir="1" title="Salto avanti 1s (Shift+Click: +1 frame · Frecce tastiera: ±1 frame)" aria-label="Salto avanti">${ico("fastFwd")}</button>
      <button type="button" class="vs-btn vs-btn-icon" data-action="seek-end" title="Vai alla fine (punto Out)" aria-label="Fine">${ico("skipFwd")}</button>
    </div>

    <span id="vs-live-tc" class="vs-timecode" title="Posizione corrente${isVideo ? ` (Frame #${fNum})` : ""}">${fmtTime(state.currentTime)}${isVideo ? `<span class="vs-tc-frame vs-hide-narrow"> · #${fNum}</span>` : ""}</span>

    <div class="vs-tool-group">
      <button type="button" class="vs-btn vs-rate-btn ${state.playbackRate !== 1 ? "vs-btn-active" : ""}" data-action="cycle-rate" title="Velocità riproduzione: ${state.playbackRate}x (clicca per cambiare: 0.25x / 0.5x / 1x / 1.5x)" aria-label="Velocità riproduzione">${state.playbackRate}x</button>
      <button type="button" class="vs-btn vs-btn-icon ${state.skipDeletedPlayback ? "vs-btn-active" : ""}" data-action="toggle-skip-del" aria-pressed="${state.skipDeletedPlayback}" title="Salta esclusi: salta automaticamente le parti fuori In/Out e gli spezzoni eliminati" aria-label="Salta esclusi">${ico("skipCut")}</button>
      <button type="button" class="vs-btn vs-btn-icon ${state.audioScrubEnabled ? "vs-btn-active" : ""}" data-action="toggle-audio-scrub" aria-pressed="${state.audioScrubEnabled}" title="Audio Scrub: breve anteprima audio quando ti sposti con le frecce" aria-label="Audio Scrub">${ico("volume")}</button>
    </div>
  `;
}

function buildTimelineHeadHtml() {
  const isVideo = state.meta?.mediaType === "video";
  const hasDeletedSegments = getSegments().some((s) => s.deleted);
  const hasSelectedItem = hasAnyTimelineSelection();
  const selCount = getMultiSelectionCount();
  const dupTitle =
    selCount > 1
      ? `Duplica ${selCount} elementi selezionati (Ctrl+D · Ctrl+C/V · Ctrl+Trascina)`
      : "Duplica elemento selezionato (Ctrl+D · Ctrl+C/V · Ctrl+Trascina)";
  return `
    <div class="vs-tool-group">
      <div class="vs-seg-group">
        <button type="button" class="vs-btn vs-btn-icon" data-action="set-in" title="Imposta punto In al cursore (I)" aria-label="Imposta In">${ico("inMark")}</button>
        <button type="button" class="vs-btn vs-btn-icon" data-action="set-out" title="Imposta punto Out al cursore (O)" aria-label="Imposta Out">${ico("outMark")}</button>
        <button type="button" class="vs-btn vs-btn-icon" data-action="add-split" title="Dividi spezzone al cursore (S)" aria-label="Taglia">${ico("scissors")}</button>
        <button type="button" class="vs-btn vs-btn-icon" data-action="add-marker" title="Inserisci marker al cursore (M)" aria-label="Nuovo Marker">${ico("bookmark")}</button>
        <button type="button" class="vs-btn vs-btn-icon" data-action="duplicate-selected" ${hasSelectedItem ? "" : "disabled"} title="${esc(dupTitle)}" aria-label="Duplica selezionato">${ico("copy")}</button>
      </div>
      ${selCount > 1 ? `<span class="vs-badge vs-badge-accent" title="Selezione multipla attiva: trascina per spostare insieme · Ctrl+Trascina/Ctrl+D per duplicare · Ctrl+C/V per copiare · Canc per eliminare · Esc per deselezionare">${selCount} sel.</span>` : ""}
      <div class="vs-seg-group">
        <button type="button" id="vs-btn-replay-hold" class="vs-btn vs-btn-icon" title="Cue — tieni premuto (C): ascolta dal cursore e torna al punto di partenza (su Split/Out/Marker parte 1s prima)" aria-label="Cue">${ico("headphones")}</button>
        <button type="button" class="vs-btn vs-btn-icon" data-action="preview-nearest-seam" ${hasDeletedSegments ? "" : "disabled"} title="Ascolta giunzione sullo spezzone eliminato più vicino (G)" aria-label="Ascolta giunzione">${ico("splice")}</button>
        ${isVideo ? `<button type="button" class="vs-btn vs-btn-icon" data-action="snap-now" title="Salva istantanea PNG del fotogramma corrente" aria-label="Istantanea PNG">${ico("camera")}</button>` : ""}
      </div>
      <button type="button" class="vs-btn vs-btn-icon ${state.snapEnabled ? "vs-btn-active" : ""}" data-action="toggle-snap" aria-pressed="${state.snapEnabled}" title="Snap magnetico (${state.snapEnabled ? "attivo" : "disattivo"} · tieni Shift durante il trascinamento per disattivare temporaneamente)" aria-label="Snap magnetico">${ico("magnet")}</button>
    </div>
    <div class="vs-tool-group" title="Rotella: zoom centrato · Shift+Rotella: scorri orizzontalmente">
      <span class="vs-mono" id="vs-zoom-label">${state.zoom.toFixed(1)}x</span>
      <input id="vs-zoom-slider" class="vs-range vs-zoom-slider" type="range" min="1" max="40" step="0.5" value="${state.zoom}">
      <button type="button" class="vs-btn vs-btn-icon" data-action="center-cursor" title="Centra timeline sul cursore" aria-label="Centra sul cursore">${ico("crosshair")}</button>
    </div>
  `;
}

function buildStageAnnotationBarHtml() {
  if (state.meta?.mediaType !== "video") return "";
  const isDrawingTool = ["textbox", "rect", "ellipse", "line", "arrow", "freehand"].includes(state.overlayTool);
  const targetId = state.selectedAnnotationId || state.drawingGroupAnnId;
  const previewMode = isPreviewActive();
  const viewT = state.currentTime;
  const ann = targetId ? state.edl.annotations.find((a) => a.id === targetId) : null;
  const isOnCurrentFrame = ann && isOnAnnotationFrame(ann, viewT) && (!previewMode || isAddedAfterPreview("annotation", ann));

  if (ann && isOnCurrentFrame) {
    const col = ann.color || "#38bdf8";
    const isTb = isTextBoxAnnotation(ann);
    const shapes = getAnnotationShapes(ann);
    const isCollecting = !isTb && state.drawingGroupAnnId === ann.id;
    const gripHtml = `<span class="vs-ann-pop-grip" title="Trascina per spostare · Doppio clic per riposizionare">${ico("grip")}</span>`;
    const middleBtns = !isTb
      ? `${shapes.length > 1 ? `<button type="button" class="vs-btn vs-ann-pop-btn" data-action="undo-ann-shape" data-id="${esc(ann.id)}" title="Annulla ultimo tratto" aria-label="Annulla ultimo tratto">${ico("undo")}</button>` : ""}${isCollecting ? `<button type="button" class="vs-btn vs-ann-pop-btn" data-action="finish-ann-group" title="Chiudi gruppo" aria-label="Nuova nota">${ico("plus")}</button>` : ""}`
      : "";
    const railHtml = `<div class="vs-ann-pop-rail">
      <button type="button" class="vs-btn vs-ann-pop-btn" data-action="close-ann-popup" title="Chiudi (Esc)" aria-label="Chiudi">${ico("close")}</button>
      ${middleBtns}
      <button type="button" class="vs-btn vs-ann-pop-btn vs-btn-danger" data-action="del-ann" data-id="${esc(ann.id)}" title="Elimina" aria-label="Elimina">${ico("trash")}</button>
    </div>`;

    const fieldsHtml = isTb
      ? `<div class="vs-ann-pop-fields">
           <div class="vs-ann-pop-row is-text">
             <span class="vs-ann-pop-ico" title="Testo da inserire">${ico("textBox")}</span>
             <textarea rows="1" class="vs-ann-pop-ta" data-stage-ann-text="${esc(ann.id)}" placeholder="Testo da inserire..." title="Testo esatto da inserire nel video" aria-label="Testo da inserire">${esc(ann.textToInsert || "")}</textarea>
           </div>
           <div class="vs-ann-pop-row is-note">
             <span class="vs-ann-pop-ico" title="Nota per Agente AI">${ico("sparkles")}</span>
             <textarea rows="1" class="vs-ann-pop-ta" data-stage-ann-note="${esc(ann.id)}" placeholder="Nota per Agente AI..." title="Istruzioni per l'Agente AI (stile, font, animazione, posizione)" aria-label="Nota per Agente AI">${esc(ann.agentNote || "")}</textarea>
           </div>
         </div>`
      : `<div class="vs-ann-pop-fields">
           <div class="vs-ann-pop-row is-note">
             <span class="vs-ann-pop-ico" title="Nota per Agente AI">${ico("sparkles")}</span>
             <textarea rows="1" class="vs-ann-pop-ta" data-stage-ann-label="${esc(ann.id)}" placeholder="Nota per Agente AI..." title="Istruzioni per l'Agente AI su questa annotazione" aria-label="Nota per Agente AI">${esc(ann.label || "")}</textarea>
           </div>
         </div>`;

    return `
      <div id="vs-ann-popover" class="vs-ann-popover" data-ann-pop-kind="annotation" data-ann-pop-id="${esc(ann.id)}" data-ann-pop-drag="${esc(ann.id)}" style="border-left-color:${esc(col)};">
        ${gripHtml}
        ${fieldsHtml}
        ${railHtml}
      </div>
    `;
  }

  const mk = state.selectedMarkerId ? state.edl.markers.find((m) => m.id === state.selectedMarkerId) : null;
  if (mk && isOnMarkerTime(mk, viewT) && (!previewMode || isAddedAfterPreview("marker", mk))) {
    const gripHtml = `<span class="vs-ann-pop-grip" title="Trascina per spostare · Doppio clic per riposizionare">${ico("grip")}</span>`;
    const railHtml = `<div class="vs-ann-pop-rail">
      <button type="button" class="vs-btn vs-ann-pop-btn" data-action="close-ann-popup" title="Chiudi (Esc)" aria-label="Chiudi">${ico("close")}</button>
      <button type="button" class="vs-btn vs-ann-pop-btn vs-btn-danger" data-action="del-marker" data-id="${esc(mk.id)}" title="Elimina marker" aria-label="Elimina marker">${ico("trash")}</button>
    </div>`;
    const catOpts = MARKER_CATEGORIES.map((c) => `<option value="${esc(c)}" ${mk.category === c ? "selected" : ""}>${esc(c)}</option>`).join("");
    const fieldsHtml = `<div class="vs-ann-pop-fields">
      <div class="vs-ann-pop-row is-marker-cat">
        <span class="vs-ann-pop-ico" title="Categoria marker">${ico("bookmark")}</span>
        <select class="vs-ann-pop-select" data-stage-marker-cat="${esc(mk.id)}" title="Categoria marker" aria-label="Categoria marker">${catOpts}</select>
      </div>
      <div class="vs-ann-pop-row is-note">
        <span class="vs-ann-pop-ico" title="Nota marker per Agente AI">${ico("sparkles")}</span>
        <textarea rows="1" class="vs-ann-pop-ta" data-stage-marker-text="${esc(mk.id)}" placeholder="Nota marker per Agente AI..." title="Testo o istruzioni per l'Agente AI su questo marker" aria-label="Nota marker">${esc(mk.text || "")}</textarea>
      </div>
    </div>`;
    return `
      <div id="vs-ann-popover" class="vs-ann-popover" data-ann-pop-kind="marker" data-ann-pop-id="${esc(mk.id)}" data-ann-pop-drag="marker:${esc(mk.id)}" style="border-left-color:#a855f7;">
        ${gripHtml}
        ${fieldsHtml}
        ${railHtml}
      </div>
    `;
  }

  if (isDrawingTool) {
    const hintText =
      state.overlayTool === "textbox"
        ? "Trascina sul frame per l'area testo"
        : "Trascina sul frame per disegnare";
    return `<div class="vs-ann-float-hint">${hintText}</div>`;
  }
  return "";
}

function getAnnotationBoundsPx(ann, vr) {
  let x0 = Infinity;
  let y0 = Infinity;
  let x1 = -Infinity;
  let y1 = -Infinity;
  const includePt = (px, py) => {
    if (px < x0) x0 = px;
    if (py < y0) y0 = py;
    if (px > x1) x1 = px;
    if (py > y1) y1 = py;
  };
  for (const sh of getAnnotationShapes(ann)) {
    if (sh.shape === "rect" || sh.shape === "ellipse" || sh.shape === "textbox") {
      includePt(vr.x + sh.x * vr.w, vr.y + sh.y * vr.h);
      includePt(vr.x + (sh.x + sh.w) * vr.w, vr.y + (sh.y + sh.h) * vr.h);
    } else if (sh.shape === "line" || sh.shape === "arrow") {
      includePt(vr.x + sh.x1 * vr.w, vr.y + sh.y1 * vr.h);
      includePt(vr.x + sh.x2 * vr.w, vr.y + sh.y2 * vr.h);
    } else if (sh.shape === "freehand" && Array.isArray(sh.points)) {
      for (const [px, py] of sh.points) {
        includePt(vr.x + px * vr.w, vr.y + py * vr.h);
      }
    }
  }
  if (!Number.isFinite(x0)) {
    return { x0: vr.x + vr.w * 0.4, y0: vr.y + vr.h * 0.4, x1: vr.x + vr.w * 0.6, y1: vr.y + vr.h * 0.6 };
  }
  return { x0, y0, x1, y1 };
}

function clampStageAnnotationPopupInsideWrap() {
  const popupEl = document.getElementById("vs-ann-popover");
  const wrapEl = document.getElementById("vs-video-wrap");
  if (!popupEl || !wrapEl) return;
  const wrapW = wrapEl.clientWidth;
  const wrapH = wrapEl.clientHeight;
  if (wrapW < 40 || wrapH < 40) return;
  const popW = popupEl.offsetWidth || Math.min(224, Math.max(140, wrapW - 16));
  const popH = popupEl.offsetHeight || 60;
  const curLeft = parseFloat(popupEl.style.left);
  const curTop = parseFloat(popupEl.style.top);
  if (Number.isFinite(curLeft)) {
    const nextLeft = clamp(curLeft, 4, Math.max(4, wrapW - popW - 4));
    if (Math.abs(nextLeft - curLeft) > 0.5) popupEl.style.left = `${Math.round(nextLeft)}px`;
  }
  if (Number.isFinite(curTop)) {
    const nextTop = clamp(curTop, 4, Math.max(4, wrapH - popH - 6));
    if (Math.abs(nextTop - curTop) > 0.5) popupEl.style.top = `${Math.round(nextTop)}px`;
  }
}

function autoSizeAnnField(ta, expanded) {
  if (!ta) return;
  if (expanded) {
    ta.style.height = "auto";
    const targetH = clamp(ta.scrollHeight + 2, 54, 160);
    ta.style.height = `${targetH}px`;
    ta.style.overflowY = ta.scrollHeight > 160 ? "auto" : "hidden";
  } else {
    ta.style.height = "18px";
    ta.style.overflowY = "hidden";
    ta.scrollTop = 0;
  }
  clampStageAnnotationPopupInsideWrap();
}

function autoSizeInspectorField(ta) {
  if (!ta) return;
  ta.style.height = "auto";
  ta.style.height = `${clamp(ta.scrollHeight + 2, 34, 180)}px`;
}

function autoSizeAllInspectorFields() {
  const insEl = document.getElementById("vs-inspector-mount");
  if (!insEl) return;
  insEl.querySelectorAll(".vs-ann-field-input").forEach((ta) => autoSizeInspectorField(ta));
}

function positionStageAnnotationPopup() {
  const popupEl = document.getElementById("vs-ann-popover");
  const wrapEl = document.getElementById("vs-video-wrap");
  const video = getMediaEl();
  if (!popupEl || !wrapEl) return;
  const popKind = popupEl.dataset.annPopKind || "annotation";
  const popId = popupEl.dataset.annPopId;
  const popKey = popupEl.dataset.annPopDrag || popId;
  const ann = popKind === "annotation" ? state.edl.annotations.find((a) => a.id === popId) : null;
  if (popKind === "annotation" && !ann) return;

  const wrapW = wrapEl.clientWidth;
  const wrapH = wrapEl.clientHeight;
  if (wrapW < 40 || wrapH < 40) return;

  const popW = popupEl.offsetWidth || Math.min(224, Math.max(140, wrapW - 16));
  const popH = popupEl.offsetHeight || 60;
  const pad = 8;
  const maxX = Math.max(pad, wrapW - popW - pad);
  const maxY = Math.max(pad, wrapH - popH - pad);

  const customPos = state.annPopupPosById?.[popKey];
  if (customPos && Number.isFinite(customPos.x) && Number.isFinite(customPos.y)) {
    const cx = clamp(customPos.x, 4, Math.max(4, wrapW - popW - 4));
    const cy = clamp(customPos.y, 4, Math.max(4, wrapH - popH - 4));
    popupEl.style.left = `${Math.round(cx)}px`;
    popupEl.style.top = `${Math.round(cy)}px`;
    return;
  }

  const vr = getVideoContentRect({ width: wrapW, height: wrapH }, video);
  const vrRect = { x0: vr.x, y0: vr.y, x1: vr.x + vr.w, y1: vr.y + vr.h };
  const annRect =
    popKind === "marker"
      ? { x0: vr.x, y0: vr.y, x1: vr.x + Math.min(vr.w, 220), y1: vr.y + 56 }
      : getAnnotationBoundsPx(ann, vr);
  const topMargin = popKind === "marker" || isTextBoxAnnotation(ann) ? 10 : 28;
  const annSafe = {
    x0: annRect.x0 - 12,
    y0: annRect.y0 - topMargin,
    x1: annRect.x1 + 12,
    y1: annRect.y1 + 12,
  };
  const annCx = (annRect.x0 + annRect.x1) / 2;
  const annCy = (annRect.y0 + annRect.y1) / 2;

  const overlapArea = (a, b) => {
    const ox = Math.max(0, Math.min(a.x1, b.x1) - Math.max(a.x0, b.x0));
    const oy = Math.max(0, Math.min(a.y1, b.y1) - Math.max(a.y0, b.y0));
    return ox * oy;
  };

  const candidates = [];
  const rightMargin = wrapW - (vr.x + vr.w);
  const leftMargin = vr.x;
  if (rightMargin >= 110) {
    candidates.push({ x: clamp(vr.x + vr.w + 10, pad, maxX), y: clamp(annRect.y0, pad, maxY), bias: 0 });
    candidates.push({ x: maxX, y: maxY, bias: 2 });
  }
  if (leftMargin >= 110) {
    candidates.push({ x: clamp(vr.x - popW - 10, pad, maxX), y: clamp(annRect.y0, pad, maxY), bias: 3 });
  }
  candidates.push(
    { x: maxX, y: maxY, bias: 5 },
    { x: pad, y: maxY, bias: 6 },
    { x: maxX, y: pad, bias: 7 },
    { x: clamp((wrapW - popW) / 2, pad, maxX), y: maxY, bias: 8 },
    { x: clamp((wrapW - popW) / 2, pad, maxX), y: pad, bias: 9 },
    { x: pad, y: pad, bias: 12 }
  );

  let best = candidates[0];
  let bestScore = Infinity;
  for (const c of candidates) {
    const rect = { x0: c.x, y0: c.y, x1: c.x + popW, y1: c.y + popH };
    const cx = c.x + popW / 2;
    const cy = c.y + popH / 2;
    const dist = Math.hypot(cx - annCx, cy - annCy);
    const score = overlapArea(rect, annSafe) * 100 + overlapArea(rect, vrRect) * 1.5 - dist * 0.05 + c.bias * 50;
    if (score < bestScore) {
      bestScore = score;
      best = c;
    }
  }

  popupEl.style.left = `${Math.round(best.x)}px`;
  popupEl.style.top = `${Math.round(best.y)}px`;
}

function syncStageAnnotationComposer() {
  const compEl = document.getElementById("vs-ann-composer-mount");
  if (!compEl) return;
  compEl.innerHTML = buildStageAnnotationBarHtml();
  compEl.querySelectorAll(".vs-ann-pop-ta").forEach((ta) => autoSizeAnnField(ta, false));
  positionStageAnnotationPopup();
}

function updateStudioRegions() {
  const hEl = document.getElementById("vs-header-mount");
  if (hEl) hEl.innerHTML = buildHeaderHtml();
  const bailEl = document.getElementById("vs-bailout-mount");
  if (bailEl) {
    bailEl.innerHTML =
      isPreviewActive() && state.preview?.alignmentValid === false
        ? `<div class="vs-bailout-banner">
            <span>Anteprima con variazioni di ritmo/audio: modifica i punti sulla traccia Originale.</span>
            <button type="button" class="vs-btn vs-btn-sm" data-action="switch-track" data-track="source">Torna a Originale</button>
          </div>`
        : "";
  }
  const ovEl = document.getElementById("vs-overlay-toolbar-mount");
  if (ovEl) ovEl.innerHTML = buildOverlayToolbarHtml();
  const compEl = document.getElementById("vs-ann-composer-mount");
  const ds = document.activeElement?.dataset;
  const activeStageInput = ds?.stageAnnLabel || ds?.stageAnnText || ds?.stageAnnNote || ds?.stageMarkerText || ds?.stageMarkerCat;
  if (compEl && !activeStageInput) syncStageAnnotationComposer();
  const trEl = document.getElementById("vs-transport-mount");
  if (trEl) trEl.innerHTML = buildTransportHtml();
  const thEl = document.getElementById("vs-timeline-head-mount");
  if (thEl) thEl.innerHTML = buildTimelineHeadHtml();
  const insEl = document.getElementById("vs-inspector-mount");
  if (insEl) {
    insEl.innerHTML = renderInspector();
    autoSizeAllInspectorFields();
  }
  drawTimeline();
  drawVideoOverlay();
}

function renderStudio() {
  const m = state.meta;
  const isVideo = m.mediaType === "video";

  // Fast path: persistent media/canvas shell already mounted -> update dynamic regions only (zero flash/jump!)
  const activeUrl = getActiveMediaUrl();
  if (mountedMediaUrl === activeUrl && mountedMediaType === m.mediaType && document.getElementById("vs-media-el")) {
    updateStudioRegions();
    return;
  }

  mountedMediaUrl = activeUrl;
  mountedMediaType = m.mediaType;
  const crossOriginAttr = IS_SIDECAR_MODE ? "" : ' crossorigin="anonymous"';

  const stageHtml = isVideo
    ? `
      <div class="vs-stage-card">
        <div id="vs-bailout-mount"></div>
        <div id="vs-overlay-toolbar-mount"></div>
        <div id="vs-video-wrap" class="vs-video-wrap">
          <div class="vs-video-frame">
            <video id="vs-media-el" class="vs-video-el" src="${esc(activeUrl)}" preload="auto" playsinline${crossOriginAttr}></video>
            <canvas id="vs-overlay-canvas" class="vs-overlay-canvas"></canvas>
          </div>
          <div id="vs-ann-composer-mount" class="vs-ann-popover-layer"></div>
        </div>
      </div>`
    : `
      <div class="vs-stage-card">
        <div id="vs-bailout-mount"></div>
        <div class="vs-audio-stage">
          <div>
            <div class="vs-muted">Solo Audio · Waveform ad alta precisione</div>
            <div id="vs-audio-big-tc" class="vs-audio-time">${fmtTime(state.currentTime)}</div>
          </div>
          <div id="vs-audio-hud" class="vs-audio-hud"></div>
          <audio id="vs-media-el" src="${esc(activeUrl)}" preload="auto"${crossOriginAttr}></audio>
        </div>
      </div>`;

  rootEl.innerHTML = `
    <div id="vs-header-mount" class="vs-header"></div>
    ${stageHtml}
    <div id="vs-transport-mount" class="vs-transport"></div>
    <div class="vs-timeline-card">
      <div id="vs-timeline-head-mount" class="vs-timeline-head"></div>
      <div id="vs-timeline-scroll" class="vs-timeline-scroll">
        <canvas id="vs-timeline-canvas" class="vs-timeline-canvas"></canvas>
      </div>
    </div>
    <div id="vs-inspector-mount"></div>
  `;

  updateStudioRegions();

  const mediaEl = getMediaEl();
  if (mediaEl) {
    mediaEl.playbackRate = state.playbackRate;
    mediaEl.addEventListener("loadedmetadata", () => {
      if (state.currentTime > 0 && Math.abs(mediaEl.currentTime - state.currentTime) > 0.05) {
        mediaEl.currentTime = state.currentTime;
      }
      drawVideoOverlay();
      drawTimeline();
      positionStageAnnotationPopup();
    });
    mediaEl.addEventListener("play", () => {
      if (isAudioScrubBlip) return;
      state.isPlaying = true;
      const btn = document.querySelector('[data-action="toggle-play"]');
      if (btn) btn.innerHTML = ico("pause");
    });
    mediaEl.addEventListener("pause", () => {
      if (isAudioScrubBlip) return;
      state.isPlaying = false;
      const btn = document.querySelector('[data-action="toggle-play"]');
      if (btn) btn.innerHTML = ico("play");
    });
    mediaEl.addEventListener("ended", () => {
      if (isAudioScrubBlip) return;
      state.isPlaying = false;
      const btn = document.querySelector('[data-action="toggle-play"]');
      if (btn) btn.innerHTML = ico("play");
    });
    mediaEl.addEventListener("error", async () => {
      const code = mediaEl.error?.code;
      const curSrc = mediaEl.currentSrc || mediaEl.src || "";
      if (IS_SIDECAR_MODE && curSrc.startsWith("http://127.0.0.1:") && !mediaEl.dataset.gwFallback) {
        mediaEl.dataset.gwFallback = "1";
        try {
          const u = new URL(curSrc);
          const fallbackUrl = resolveSidecarUrl(`${u.pathname}${u.search}`);
          mediaEl.src = fallbackUrl;
          mediaEl.load();
          return;
        } catch {
          // ignore
        }
      }
      let statusHint = "";
      if (curSrc) {
        try {
          const r = await fetch(curSrc, { method: "HEAD" });
          statusHint = ` HTTP ${r.status}`;
        } catch {
          // ignore
        }
      }
      showToast(
        code
          ? `Errore caricamento media (codice ${code}${statusHint}).`
          : `Errore caricamento media${statusHint ? ` (${statusHint.trim()})` : ""}.`,
        "error"
      );
    });
  }

  attachTimelineEvents();
  if (isVideo) attachVideoOverlayEvents();
  requestAnimationFrame(() => {
    drawTimeline();
    drawVideoOverlay();
  });
}

function render() {
  if (state.loading || state.viewMode === "loading") {
    mountedMediaUrl = null;
    mountedMediaType = null;
    rootEl.innerHTML = `<div class="vs-card">Caricamento Video &amp; Audio Studio...</div>`;
    return;
  }
  if (state.viewMode === "picker" || !state.meta) {
    renderPicker();
    return;
  }
  renderStudio();
}

// ---------------------------------------------------------------------------
// Global Delegated Events & Keyboard Shortcuts
// ---------------------------------------------------------------------------
rootEl.addEventListener("click", (ev) => {
  const btn = ev.target.closest("[data-action]");
  if (!btn) return;
  const action = btn.dataset.action;

  if (action === "open-path") return openMediaPath(btn.dataset.path);
  if (action === "pick-file") return pickNativePath("file");
  if (action === "pick-folder") return pickNativePath("folder");
  if (action === "open-input-path") {
    const inp = document.getElementById("vs-path-input");
    state.pathInput = inp ? inp.value : "";
    return openMediaPath(state.pathInput);
  }
  if (action === "browse-dir") {
    const inp = document.getElementById("vs-dir-input");
    state.dirInput = inp ? inp.value : "";
    return refreshFilePicker(state.dirInput, true);
  }
  if (action === "reload-edl") return syncEdlFromDisk({ force: true, silent: false });
  if (action === "open-picker") return refreshFilePicker(state.currentDir);
  if (action === "back-to-studio") {
    state.viewMode = "studio";
    return render();
  }
  if (action === "toggle-play") return togglePlay();
  if (action === "seek") return seekTo(parseFloat(btn.dataset.sec));
  if (action === "seek-start") {
    if (isPreviewActive()) return seekTo(0);
    const target = state.edl.inSec > 0 && Math.abs(state.currentTime - state.edl.inSec) <= 0.05 ? 0 : state.edl.inSec;
    return seekTo(target);
  }
  if (action === "seek-end") {
    if (isPreviewActive()) return seekTo(getActiveDuration());
    const dur = state.meta?.duration || 0;
    const target = state.edl.outSec < dur && Math.abs(state.currentTime - state.edl.outSec) <= 0.05 ? dur : state.edl.outSec;
    return seekTo(target);
  }
  if (action === "step-jump") {
    const dir = parseInt(btn.dataset.dir, 10) || 1;
    const delta = ev.shiftKey ? getFrameStep() : 1.0;
    seekTo(state.currentTime + dir * delta);
    playAudioScrubBlip(state.currentTime);
    return;
  }
  if (action === "step") {
    seekTo(state.currentTime + parseFloat(btn.dataset.delta));
    playAudioScrubBlip(state.currentTime);
    return;
  }
  if (action === "step-frame") {
    seekTo(state.currentTime + parseInt(btn.dataset.dir, 10) * getFrameStep());
    playAudioScrubBlip(state.currentTime);
    return;
  }
  if (action === "cycle-rate") {
    const rates = [0.25, 0.5, 1, 1.5];
    const idx = rates.indexOf(state.playbackRate);
    state.playbackRate = rates[(idx + 1) % rates.length];
    const el = getMediaEl();
    if (el) el.playbackRate = state.playbackRate;
    return updateStudioRegions();
  }
  if (action === "toggle-skip-del") {
    state.skipDeletedPlayback = !state.skipDeletedPlayback;
    return updateStudioRegions();
  }
  if (action === "toggle-audio-scrub") {
    state.audioScrubEnabled = !state.audioScrubEnabled;
    return updateStudioRegions();
  }
  if (action === "toggle-show-all-ann") {
    state.showAllAnnotations = !state.showAllAnnotations;
    return updateStudioRegions();
  }
  if (action === "rate") {
    state.playbackRate = parseFloat(btn.dataset.rate) || 1;
    const el = getMediaEl();
    if (el) el.playbackRate = state.playbackRate;
    return render();
  }
  if (action === "set-in") return setInPoint();
  if (action === "set-out") return setOutPoint();
  if (action === "add-split") return addSplitAt();
  if (action === "remove-split") return removeSplitAt(parseInt(btn.dataset.idx, 10));
  if (action === "toggle-seg") return toggleSegmentDelete(parseInt(btn.dataset.seg, 10));
  if (action === "preview-seam") return previewSeam(parseInt(btn.dataset.seg, 10));
  if (action === "preview-nearest-seam") return previewNearestSeam();
  if (action === "replay-2s") return previewAround(state.currentTime, 2.0, 2.0);
  if (action === "replay-point") return previewAround(parseFloat(btn.dataset.sec), 2.0, 2.0);
  if (action === "preview-end") return previewLast2s(parseFloat(btn.dataset.sec));
  if (action === "center-cursor") return centerTimelineOnTime(state.currentTime);
  if (action === "add-marker") return addTextMarker();
  if (action === "duplicate-selected") return duplicateSelectedTimelineItem();
  if (action === "undo-edl") return undoEdl();
  if (action === "redo-edl") return redoEdl();
  if (action === "toggle-snap") {
    state.snapEnabled = !state.snapEnabled;
    return updateStudioRegions();
  }
  if (action === "del-marker") return deleteMarker(btn.dataset.id);
  if (action === "snap-now") return handleExtractSnapshot(getCurrentEdlTime());
  if (action === "snap-marker") return handleExtractSnapshot(parseFloat(btn.dataset.sec));
  if (action === "del-ann") return deleteAnnotation(btn.dataset.id);
  if (action === "close-ann-popup") {
    clearTimelineSelection();
    return updateStudioRegions();
  }
  if (action === "seek-marker") {
    if (ev.shiftKey) {
      toggleMarkerSelection(btn.dataset.id);
      return updateStudioRegions();
    }
    setSingleMarkerSelection(btn.dataset.id);
    const mk = (state.edl.markers || []).find((m) => m.id === btn.dataset.id);
    seekTo(mk ? getItemViewTime(mk) : parseFloat(btn.dataset.sec));
    return render();
  }
  if (action === "undo-ann-shape") return undoLastAnnotationShape(btn.dataset.id);
  if (action === "finish-ann-group") {
    state.drawingGroupAnnId = null;
    showToast("Gruppo chiuso: il prossimo disegno sul video creera una nuova annotazione.", "info");
    return updateStudioRegions();
  }
  if (action === "seek-ann") {
    if (ev.shiftKey) {
      toggleAnnotationSelection(btn.dataset.id);
      return updateStudioRegions();
    }
    setSingleAnnotationSelection(btn.dataset.id);
    state.drawingGroupAnnId = null;
    const ann = (state.edl.annotations || []).find((a) => a.id === btn.dataset.id);
    seekTo(ann ? getItemViewTime(ann) : parseFloat(btn.dataset.sec));
    return render();
  }
  if (action === "tab") {
    state.activeTab = btn.dataset.tab;
    return render();
  }
  if (action === "ov-tool") {
    state.overlayTool = btn.dataset.tool;
    if (state.overlayTool === "crop") state.edl.crop.enabled = true;
    return render();
  }
  if (action === "draw-color") {
    state.drawColor = btn.dataset.color;
    return render();
  }
  if (action === "stroke-width") {
    state.strokeWidth = parseFloat(btn.dataset.width) || 2;
    return render();
  }
  if (action === "crop-preset") return applyCropPreset(btn.dataset.preset);
  if (action === "toggle-crop") {
    state.edl.crop.enabled = !state.edl.crop.enabled;
    markDirtyAndSync();
    return render();
  }
  if (action === "toggle-mirror") {
    state.edl.mirrorLineY = state.edl.mirrorLineY == null ? 0.62 : null;
    markDirtyAndSync();
    return render();
  }
  if (action === "toggle-safe-zones") {
    state.showSafeZones = !state.showSafeZones;
    drawOverlayCanvas();
    return render();
  }
  if (action === "export-direct") return handleDirectExport();
  if (action === "send-to-agent") return handleSendToAgent({ forceFull: false });
  if (action === "send-to-agent-full") return handleSendToAgent({ forceFull: true });
  if (action === "switch-track") return switchViewTrack(btn.dataset.track === "preview" ? "preview" : "source");
  if (action === "copy-agent-prompt") {
    const txt = state.lastAgentResult?.promptText || "";
    if (!txt) return;
    if (navigator.clipboard?.writeText) {
      navigator.clipboard.writeText(txt).then(
        () => showToast("Prompt copiato negli appunti.", "success"),
        () => {
          const box = document.getElementById("vs-agent-prompt-box");
          if (box) {
            box.select();
            try { document.execCommand("copy"); } catch {}
          }
          showToast("Prompt copiato negli appunti.", "success");
        }
      );
    } else {
      const box = document.getElementById("vs-agent-prompt-box");
      if (box) {
        box.select();
        try { document.execCommand("copy"); } catch {}
      }
      showToast("Prompt copiato negli appunti.", "success");
    }
    return;
  }
});

rootEl.addEventListener("input", (ev) => {
  const t = ev.target;
  if (t.id === "vs-zoom-slider") {
    setZoomCenteredOnCursor(parseFloat(t.value) || 1);
    return;
  }
  if (t.dataset.stageMarkerText || t.dataset.markerText) {
    const mkId = t.dataset.stageMarkerText || t.dataset.markerText;
    const m = state.edl.markers.find((x) => x.id === mkId);
    if (m) {
      m.text = t.value;
      if (t.dataset.stageMarkerText) {
        autoSizeAnnField(t, true);
        const insTa = document.querySelector(`[data-marker-text="${mkId}"]`);
        if (insTa && insTa !== t) insTa.value = t.value;
      } else {
        const stTa = document.querySelector(`[data-stage-marker-text="${mkId}"]`);
        if (stTa && stTa !== t) stTa.value = t.value;
      }
      drawVideoOverlay();
      markDirtyAndSync();
    }
    return;
  }
  if (t.dataset.stageAnnText || t.dataset.annText) {
    const annId = t.dataset.stageAnnText || t.dataset.annText;
    const a = state.edl.annotations.find((x) => x.id === annId);
    if (a) {
      a.textToInsert = t.value;
      a.label = composeTextBoxLabel(a);
      if (t.dataset.stageAnnText) {
        autoSizeAnnField(t, true);
        const insTa = document.querySelector(`[data-ann-text="${annId}"]`);
        if (insTa && insTa !== t) {
          insTa.value = t.value;
          autoSizeInspectorField(insTa);
        }
      } else {
        autoSizeInspectorField(t);
        const stTa = document.querySelector(`[data-stage-ann-text="${annId}"]`);
        if (stTa && stTa !== t) stTa.value = t.value;
      }
      markDirtyAndSync();
    }
    return;
  }
  if (t.dataset.stageAnnNote || t.dataset.annNote) {
    const annId = t.dataset.stageAnnNote || t.dataset.annNote;
    const a = state.edl.annotations.find((x) => x.id === annId);
    if (a) {
      a.agentNote = t.value;
      a.label = composeTextBoxLabel(a);
      if (t.dataset.stageAnnNote) {
        autoSizeAnnField(t, true);
        const insTa = document.querySelector(`[data-ann-note="${annId}"]`);
        if (insTa && insTa !== t) {
          insTa.value = t.value;
          autoSizeInspectorField(insTa);
        }
      } else {
        autoSizeInspectorField(t);
        const stTa = document.querySelector(`[data-stage-ann-note="${annId}"]`);
        if (stTa && stTa !== t) stTa.value = t.value;
      }
      markDirtyAndSync();
    }
    return;
  }
  if (t.dataset.stageAnnLabel || t.dataset.annLabel) {
    const annId = t.dataset.stageAnnLabel || t.dataset.annLabel;
    const a = state.edl.annotations.find((x) => x.id === annId);
    if (a) {
      a.label = t.value;
      if (t.value.trim().length > 0 && state.drawingGroupAnnId === annId) {
        state.drawingGroupAnnId = null;
      }
      if (t.dataset.stageAnnLabel) {
        autoSizeAnnField(t, true);
        const insTa = document.querySelector(`[data-ann-label="${annId}"]`);
        if (insTa && insTa !== t) {
          insTa.value = t.value;
          autoSizeInspectorField(insTa);
        }
      } else {
        autoSizeInspectorField(t);
        const stTa = document.querySelector(`[data-stage-ann-label="${annId}"]`);
        if (stTa && stTa !== t) stTa.value = t.value;
      }
      drawVideoOverlay();
      markDirtyAndSync();
    }
    return;
  }
  if (t.id === "vs-project-notes") {
    state.edl.notes = t.value;
    markDirtyAndSync();
  }
});

rootEl.addEventListener("change", (ev) => {
  const t = ev.target;
  if (t.id === "vs-skip-del") {
    state.skipDeletedPlayback = Boolean(t.checked);
    return;
  }
  if (t.id === "vs-audio-scrub") {
    state.audioScrubEnabled = Boolean(t.checked);
    return;
  }
  if (t.id === "vs-show-all-ann") {
    state.showAllAnnotations = Boolean(t.checked);
    drawVideoOverlay();
    return;
  }
  if (t.id === "vs-exp-mode") {
    state.exportMode = t.value;
    return;
  }
  if (t.id === "vs-exp-quality") {
    state.exportQuality = t.value;
    return;
  }
  if (t.id === "vs-exp-xfade") {
    state.exportAudioXfadeMs = parseInt(t.value, 10) || 0;
    return;
  }
  if (t.id === "vs-exp-crop") {
    state.exportApplyCrop = Boolean(t.checked);
    return;
  }
  if (t.dataset.stageMarkerCat || t.dataset.markerCat) {
    const mkId = t.dataset.stageMarkerCat || t.dataset.markerCat;
    const m = state.edl.markers.find((x) => x.id === mkId);
    if (m) {
      m.category = t.value;
      if (t.dataset.stageMarkerCat) {
        const insSel = document.querySelector(`[data-marker-cat="${mkId}"]`);
        if (insSel && insSel !== t) insSel.value = t.value;
      } else {
        const stSel = document.querySelector(`[data-stage-marker-cat="${mkId}"]`);
        if (stSel && stSel !== t) stSel.value = t.value;
      }
      drawVideoOverlay();
      markDirtyAndSync();
    }
    return;
  }
  if (t.dataset.annStart) {
    const a = state.edl.annotations.find((x) => x.id === t.dataset.annStart);
    if (a) {
      a.startSec = Number(parseTimeInput(t.value, a.startSec).toFixed(3));
      markDirtyAndSync();
      drawVideoOverlay();
    }
    return;
  }
  if (t.dataset.annEnd) {
    const a = state.edl.annotations.find((x) => x.id === t.dataset.annEnd);
    if (a) {
      a.endSec = Number(parseTimeInput(t.value, a.endSec).toFixed(3));
      markDirtyAndSync();
      drawVideoOverlay();
    }
  }
});

rootEl.addEventListener("keydown", (ev) => {
  const t = ev.target;
  if (t && t.id === "vs-path-input" && ev.key === "Enter") {
    ev.preventDefault();
    state.pathInput = t.value;
    openMediaPath(state.pathInput);
    return;
  }
  if (t && t.id === "vs-dir-input" && ev.key === "Enter") {
    ev.preventDefault();
    state.dirInput = t.value;
    refreshFilePicker(state.dirInput, true);
    return;
  }
  if (t && (t.dataset?.stageAnnLabel || t.dataset?.stageAnnText || t.dataset?.stageAnnNote || t.dataset?.stageMarkerText)) {
    if (ev.key === "Escape") {
      ev.preventDefault();
      t.blur();
      updateStudioRegions();
      return;
    }
    if (t.dataset.stageAnnLabel && ev.key === "Enter" && !ev.shiftKey) {
      ev.preventDefault();
      const annId = t.dataset.stageAnnLabel;
      if (state.drawingGroupAnnId === annId) state.drawingGroupAnnId = null;
      t.blur();
      updateStudioRegions();
      return;
    }
    if ((t.dataset.stageAnnText || t.dataset.stageAnnNote || t.dataset.stageMarkerText) && ev.key === "Enter" && ev.ctrlKey) {
      ev.preventDefault();
      t.blur();
      updateStudioRegions();
    }
  }
});

rootEl.addEventListener("focusin", (ev) => {
  const t = ev.target;
  if (t && (t.dataset?.stageAnnText || t.dataset?.stageAnnNote || t.dataset?.stageAnnLabel || t.dataset?.stageMarkerText)) {
    autoSizeAnnField(t, true);
  } else if (t && (t.dataset?.annText || t.dataset?.annNote || t.dataset?.annLabel)) {
    autoSizeInspectorField(t);
  }
});

rootEl.addEventListener("focusout", (ev) => {
  const t = ev.target;
  if (t && (t.dataset?.stageAnnText || t.dataset?.stageAnnNote || t.dataset?.stageAnnLabel || t.dataset?.stageMarkerText)) {
    autoSizeAnnField(t, false);
  }
});

rootEl.addEventListener("dblclick", (ev) => {
  const handle = ev.target.closest("[data-ann-pop-drag]");
  if (!handle || ev.target.closest("button, textarea, input")) return;
  const annId = handle.dataset.annPopDrag;
  if (annId && state.annPopupPosById[annId]) {
    delete state.annPopupPosById[annId];
    positionStageAnnotationPopup();
  }
});

rootEl.addEventListener("pointerdown", (ev) => {
  const dragHandle = ev.target.closest("[data-ann-pop-drag]");
  if (dragHandle && !ev.target.closest("button, textarea, input")) {
    const popupEl = dragHandle.closest("#vs-ann-popover");
    const wrapEl = document.getElementById("vs-video-wrap");
    if (popupEl && wrapEl) {
      ev.preventDefault();
      try {
        dragHandle.setPointerCapture(ev.pointerId);
      } catch {
        // ignore
      }
      const origLeft = parseFloat(popupEl.style.left) || popupEl.offsetLeft || 8;
      const origTop = parseFloat(popupEl.style.top) || popupEl.offsetTop || 8;
      popupEl.classList.add("is-dragging");
      popDrag = {
        annId: dragHandle.dataset.annPopDrag,
        handleEl: dragHandle,
        popupEl,
        wrapEl,
        startX: ev.clientX,
        startY: ev.clientY,
        origLeft,
        origTop,
        pointerId: ev.pointerId,
      };
      return;
    }
  }

  const holdBtn = ev.target.closest("#vs-btn-replay-hold, [data-hold-replay]");
  if (!holdBtn) return;
  ev.preventDefault();
  try {
    holdBtn.setPointerCapture(ev.pointerId);
  } catch {
    // ignore
  }
  if (holdBtn.id === "vs-btn-replay-hold") {
    startSmartCue(holdBtn);
  } else {
    const sec = parseFloat(holdBtn.dataset.sec);
    const target = Number.isFinite(sec) ? sec : state.currentTime;
    const preSec = Math.min(1.0, Math.max(0, target - state.edl.inSec));
    startHoldReplay(target, preSec, state.currentTime, holdBtn);
  }
});

window.addEventListener("pointermove", (ev) => {
  if (!popDrag) return;
  const { annId, popupEl, wrapEl, startX, startY, origLeft, origTop } = popDrag;
  const wrapW = wrapEl.clientWidth;
  const wrapH = wrapEl.clientHeight;
  const popW = popupEl.offsetWidth || 224;
  const nextLeft = clamp(origLeft + (ev.clientX - startX), 4, Math.max(4, wrapW - popW - 4));
  const nextTop = clamp(origTop + (ev.clientY - startY), 4, Math.max(4, wrapH - 24));
  popupEl.style.left = `${Math.round(nextLeft)}px`;
  popupEl.style.top = `${Math.round(nextTop)}px`;
  if (annId) state.annPopupPosById[annId] = { x: nextLeft, y: nextTop };
});

const finishPopDrag = () => {
  if (!popDrag) return;
  popDrag.popupEl.classList.remove("is-dragging");
  try {
    popDrag.handleEl.releasePointerCapture(popDrag.pointerId);
  } catch {
    // ignore
  }
  popDrag = null;
};

window.addEventListener("pointerup", () => {
  finishPopDrag();
  if (state.previewWindow?.mode === "hold") {
    stopHoldReplay();
  }
});

window.addEventListener("pointercancel", () => {
  finishPopDrag();
  if (state.previewWindow?.mode === "hold") {
    stopHoldReplay();
  }
});

window.addEventListener("blur", () => {
  if (state.previewWindow?.mode === "hold") {
    stopHoldReplay();
  }
});

window.addEventListener("keydown", (ev) => {
  if (state.viewMode !== "studio") return;
  if (ev.key === "Escape" && tlDrag && tlDrag.kind !== "scrub") {
    ev.preventDefault();
    ev.stopPropagation();
    const d = tlDrag;
    tlDrag = null;
    activeSnapSec = null;
    const tlCanvas = document.getElementById("vs-timeline-canvas");
    if (tlCanvas) {
      try {
        if (d.pointerId !== undefined) tlCanvas.releasePointerCapture(d.pointerId);
      } catch {}
      tlCanvas.style.cursor = "";
    }
    if (d.kind === "marquee") {
      state.selectedAnnotationIds = [...(d.baseAnnIds || [])];
      state.selectedMarkerIds = [...(d.baseMarkerIds || [])];
      syncPrimarySelectionFromSets();
    } else if (d.kind === "multi") {
      if (d.dupCreated) {
        const createdAnnSet = new Set(d.createdAnnIds || []);
        const createdMkSet = new Set(d.createdMarkerIds || []);
        state.edl.annotations = state.edl.annotations.filter((item) => !createdAnnSet.has(item.id));
        state.edl.markers = state.edl.markers.filter((item) => !createdMkSet.has(item.id));
        state.selectedAnnotationIds = [...(d.origSelection?.annIds || [])];
        state.selectedMarkerIds = [...(d.origSelection?.markerIds || [])];
        syncPrimarySelectionFromSets();
      } else {
        for (const it of d.items || []) {
          if (it.kind === "annotation") {
            const a = (state.edl.annotations || []).find((item) => item.id === it.id);
            if (a) {
              a.timeSec = it.origTimeSec;
              a.startSec = it.origStartSec;
              a.endSec = it.origEndSec;
              a.frame = it.origFrame;
              if (it.origPreviewTimeSec !== undefined) a.previewTimeSec = it.origPreviewTimeSec;
              else delete a.previewTimeSec;
              if (it.origPreviewVersion !== undefined) a.previewVersion = it.origPreviewVersion;
              else delete a.previewVersion;
            }
          } else if (it.kind === "marker") {
            const m = (state.edl.markers || []).find((item) => item.id === it.id);
            if (m) {
              m.timeSec = it.origTimeSec;
              m.frame = it.origFrame;
              if (it.origPreviewTimeSec !== undefined) m.previewTimeSec = it.origPreviewTimeSec;
              else delete m.previewTimeSec;
              if (it.origPreviewVersion !== undefined) m.previewVersion = it.origPreviewVersion;
              else delete m.previewVersion;
            }
          }
        }
      }
      seekTo(d.anchorOrigViewSec ?? d.anchorOrigTimeSec);
    } else if (d.kind === "marker") {
      if (d.dupCreated) {
        state.edl.markers = state.edl.markers.filter((item) => item.id !== d.markerId);
        setSingleMarkerSelection(d.origId || null);
        seekTo(d.origViewSec ?? d.origTimeSec);
      } else {
        const m = (state.edl.markers || []).find((item) => item.id === d.markerId);
        if (m) {
          m.timeSec = d.origTimeSec;
          m.frame = d.origFrame;
          if (d.origPreviewTimeSec !== undefined) m.previewTimeSec = d.origPreviewTimeSec;
          else delete m.previewTimeSec;
          if (d.origPreviewVersion !== undefined) m.previewVersion = d.origPreviewVersion;
          else delete m.previewVersion;
          seekTo(d.origViewSec ?? d.origTimeSec);
        }
      }
    } else if (d.kind === "annotation") {
      if (d.dupCreated) {
        state.edl.annotations = state.edl.annotations.filter((item) => item.id !== d.annId);
        setSingleAnnotationSelection(d.origId || null);
        seekTo(d.origViewSec ?? d.origTimeSec);
      } else {
        const a = (state.edl.annotations || []).find((item) => item.id === d.annId);
        if (a) {
          a.timeSec = d.origTimeSec;
          a.startSec = d.origStartSec;
          a.endSec = d.origEndSec;
          a.frame = d.origFrame;
          if (d.origPreviewTimeSec !== undefined) a.previewTimeSec = d.origPreviewTimeSec;
          else delete a.previewTimeSec;
          if (d.origPreviewVersion !== undefined) a.previewVersion = d.origPreviewVersion;
          else delete a.previewVersion;
          seekTo(d.origViewSec ?? d.origTimeSec);
        }
      }
    } else if (d.kind === "in" && d.origVal !== undefined) {
      state.edl.inSec = d.origVal;
      seekTo(d.origVal);
    } else if (d.kind === "out" && d.origVal !== undefined) {
      state.edl.outSec = d.origVal;
      seekTo(d.origVal);
    } else if (d.kind === "split" && d.origVal !== undefined) {
      state.edl.splits[d.splitIdx] = d.origVal;
      seekTo(d.origVal);
    }
    drawTimeline();
    updateStudioRegions();
    showToast("Spostamento annullato (ESC)", "info");
    return;
  }
  const tag = (ev.target?.tagName || "").toLowerCase();
  if (tag === "input" || tag === "textarea" || tag === "select") return;

  if (ev.key === "Escape" && (hasAnyTimelineSelection() || state.drawingGroupAnnId)) {
    ev.preventDefault();
    clearTimelineSelection();
    updateStudioRegions();
    return;
  }

  if ((ev.ctrlKey || ev.metaKey) && !ev.altKey) {
    const k = ev.key.toLowerCase();
    if (k === "z" && !ev.shiftKey) {
      ev.preventDefault();
      undoEdl();
      return;
    }
    if (k === "y" || (k === "z" && ev.shiftKey)) {
      ev.preventDefault();
      redoEdl();
      return;
    }
    if (k === "c" && !window.getSelection?.()?.toString() && hasAnyTimelineSelection()) {
      ev.preventDefault();
      copySelectedTimelineItem();
      return;
    }
    if (k === "v" && state.clipboardItem) {
      ev.preventDefault();
      pasteTimelineItem(state.currentTime);
      return;
    }
    if (k === "d" && hasAnyTimelineSelection()) {
      ev.preventDefault();
      duplicateSelectedTimelineItem();
      return;
    }
  }

  if (ev.code === "Space") {
    ev.preventDefault();
    togglePlay();
  } else if (ev.key === "ArrowLeft") {
    ev.preventDefault();
    seekTo(state.currentTime - (ev.shiftKey ? 0.1 : getFrameStep()));
    playAudioScrubBlip(state.currentTime);
  } else if (ev.key === "ArrowRight") {
    ev.preventDefault();
    seekTo(state.currentTime + (ev.shiftKey ? 0.1 : getFrameStep()));
    playAudioScrubBlip(state.currentTime);
  } else if (ev.key === "i" || ev.key === "I") {
    setInPoint();
  } else if (ev.key === "o" || ev.key === "O") {
    setOutPoint();
  } else if (ev.key === "s" || ev.key === "S") {
    addSplitAt();
  } else if (ev.key === "m" || ev.key === "M") {
    addTextMarker();
  } else if (ev.key === "c" || ev.key === "C") {
    if (!ev.repeat) startSmartCue();
  } else if (ev.key === "g" || ev.key === "G") {
    previewNearestSeam();
  } else if ((ev.key === "v" || ev.key === "V") && state.preview?.previewUrl) {
    ev.preventDefault();
    switchViewTrack(state.viewTrack === "preview" ? "source" : "preview");
  } else if ((ev.key === "Delete" || ev.key === "Backspace") && state.selectedDelimiter?.kind === "split") {
    const idx = state.selectedDelimiter.splitIdx;
    state.selectedDelimiter = null;
    removeSplitAt(idx);
  } else if ((ev.key === "Delete" || ev.key === "Backspace") && hasAnyTimelineSelection()) {
    deleteSelectedTimelineItems();
  }
});

window.addEventListener("keyup", (ev) => {
  if (ev.key === "c" || ev.key === "C") {
    stopHoldReplay();
  }
});

window.addEventListener("resize", () => {
  drawTimeline();
  drawVideoOverlay();
  positionStageAnnotationPopup();
});

// ---------------------------------------------------------------------------
// Antigravity MCP App Lifecycle
// ---------------------------------------------------------------------------
function applyHostThemeAndStyles(ctx) {
  if (!ctx) return;
  if (ctx.theme) applyDocumentTheme(ctx.theme);
  if (ctx.styles?.variables) applyHostStyleVariables(ctx.styles.variables);
  if (ctx.styles?.css?.fonts) applyHostFonts(ctx.styles.css.fonts);
}

app.ontoolinput = () => {
  if (!state.receivedInitialResult) {
    state.viewMode = "loading";
    render();
  }
};

app.ontoolresult = (result) => {
  const payload = extractPayload(result);
  state.receivedInitialResult = true;
  if (!payload) {
    refreshFilePicker();
    return;
  }
  if (payload.viewMode === "studio" && payload.meta) {
    state.meta = payload.meta;
    state.waveform = payload.waveform;
    state.mediaUrl = resolveSidecarUrl(payload.mediaUrl);
    state.viewTrack = "source";
    state.preview = payload.preview
      ? { ...payload.preview, previewUrl: resolveSidecarUrl(payload.preview.previewUrl) }
      : null;
    state.projectManifest = payload.manifest || null;
    state.recipePath = payload.recipePath || "";
    state.lastSent = payload.lastSent || null;
    state.lastExportResult = null;
    state.lastAgentResult = null;
    initEdlForMeta(payload.meta, payload.edl);
    state.previewBaselineFallback = buildFallbackPreviewBaseline(state.preview, state.lastSent, state.edl);
    state.edlUpdatedAt = payload.edlUpdatedAt || null;
    if (payload.initialMode === "crop") {
      state.overlayTool = "crop";
      state.edl.crop.enabled = true;
    } else if (payload.initialMode === "annotate") {
      state.overlayTool = "rect";
      state.activeTab = "annotations";
    }
    state.viewMode = "studio";
    state.saveStatus = "saved";
    render();
    syncModelContextNow();
    return;
  }
  state.recent = payload.recent || [];
  state.files = payload.files || [];
  state.currentDir = payload.currentDir || "";
  state.dirInput = state.currentDir;
  state.error = payload.error || "";
  state.viewMode = "picker";
  render();
};

app.onhostcontextchanged = (ctx) => {
  applyHostThemeAndStyles(ctx);
};

function isNewerIso(candidateIso, currentIso) {
  if (!candidateIso) return false;
  if (!currentIso) return true;
  const candMs = Date.parse(candidateIso);
  const curMs = Date.parse(currentIso);
  if (!Number.isFinite(candMs)) return false;
  if (!Number.isFinite(curMs)) return true;
  return candMs > curMs;
}

async function syncEdlFromDisk({ force = false, silent = true } = {}) {
  if (state.viewMode !== "studio" || !state.meta?.sourcePath || state.reloadingEdl) return;
  if (!force && (tlDrag || state.saveStatus === "dirty" || state.saveStatus === "saving")) return;
  state.reloadingEdl = true;
  try {
    const res = await callBackendTool("vs_app_get_edl", {
      path: state.meta.sourcePath,
    });
    if (!force && (tlDrag || state.saveStatus === "dirty" || state.saveStatus === "saving")) return;
    const payload = extractPayload(res);
    if (payload?.ok) {
      // Detect preview updates independently of EDL dirty state
      const prevVerBefore = state.preview?.previewVersion || 0;
      const prevAtBefore = state.preview?.previewUpdatedAt || null;
      const nextPrev = payload.preview
        ? { ...payload.preview, previewUrl: resolveSidecarUrl(payload.preview.previewUrl) }
        : null;
      if (nextPrev && (nextPrev.previewVersion !== prevVerBefore || nextPrev.previewUpdatedAt !== prevAtBefore)) {
        state.preview = nextPrev;
        if (payload.manifest) state.projectManifest = payload.manifest;
        if (isPreviewActive()) {
          const mediaEl = getMediaEl();
          if (mediaEl) {
            mountedMediaUrl = nextPrev.previewUrl;
            delete mediaEl.dataset.gwFallback;
            mediaEl.src = nextPrev.previewUrl;
            mediaEl.load();
          }
        }
        updateStudioRegions();
        showToast(`Nuova Anteprima v${nextPrev.previewVersion || 1} pronta`, "success");
      }
      if (payload.lastSent) state.lastSent = payload.lastSent;
      if (payload.edl) {
        const changed = isNewerIso(payload.updatedAt, state.edlUpdatedAt);
        if (force || changed) {
          state.edlUpdatedAt = payload.updatedAt || state.edlUpdatedAt;
          clearTimelineSelection();
          initEdlForMeta(state.meta, payload.edl);
          state.saveStatus = "saved";
          updateStudioRegions();
          syncModelContextNow();
          showToast(force ? "Progetto ricaricato" : "Progetto aggiornato dall'Agente", "info");
        } else if (!silent) {
          showToast("Progetto già aggiornato", "info");
        }
      }
      state.previewBaselineFallback = buildFallbackPreviewBaseline(state.preview, state.lastSent, state.edl);
    }
  } catch {
    if (!silent) showToast("Impossibile ricaricare il progetto", "error");
  } finally {
    state.reloadingEdl = false;
  }
}

window.addEventListener("focus", () => {
  syncEdlFromDisk({ force: false, silent: true });
});

document.addEventListener("visibilitychange", () => {
  if (document.visibilityState === "visible") {
    syncEdlFromDisk({ force: false, silent: true });
  }
});

async function bootstrap() {
  render();
  startPlaybackLoop();
  setInterval(() => {
    if (document.visibilityState === "visible") {
      syncEdlFromDisk({ force: false, silent: true });
    }
  }, 2500);

  if (IS_SIDECAR_MODE) {
    state.hostCaps = {
      canUpdateContext: false,
      canSendMessage: false,
      canOpenLinks: false,
    };
    state.receivedInitialResult = true;
    const params = new URLSearchParams(window.location.search || "");
    const initialFile = String(
      window.__VS_INITIAL_FILE__ ||
      params.get("file") ||
      params.get("path") ||
      params.get("uri") ||
      ""
    ).trim();
    const initialMode = String(
      window.__VS_INITIAL_MODE__ || params.get("mode") || "cut"
    ).trim().toLowerCase();
    if (initialFile) {
      await openMediaPath(initialFile, initialMode);
    } else {
      await refreshFilePicker();
    }
    return;
  }

  try {
    await app.connect();
    const hostCtx = app.getHostContext?.();
    if (hostCtx) applyHostThemeAndStyles(hostCtx);

    const hostCaps = app.getHostCapabilities?.() || {};
    state.hostCaps = {
      canUpdateContext: Boolean(hostCaps.updateModelContext),
      canSendMessage: Boolean(hostCaps.message),
      canOpenLinks: Boolean(hostCaps.openLinks),
    };

    setTimeout(() => {
      if (!state.receivedInitialResult) {
        state.receivedInitialResult = true;
        refreshFilePicker();
      }
    }, 150);
  } catch (err) {
    state.viewMode = "picker";
    state.error = err?.message || "Connessione a Video & Audio Studio non riuscita.";
    render();
  }
}

bootstrap();
