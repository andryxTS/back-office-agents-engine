import {
  App,
  applyDocumentTheme,
  applyHostStyleVariables,
  applyHostFonts,
} from "@modelcontextprotocol/ext-apps";

const app = new App({
  name: "Scheda File Back-Office",
  version: "1.5.0",
});

const rootEl = document.getElementById("app");
const state = {
  file: null,
  busy: false,
  statusText: "",
  statusTone: "", // "ok" | "err" | ""
  downloadedPath: "",
  downloadedName: "",
  videoStarted: false,
  videoEnded: false,
  videoFailed: false,
  videoFailReason: "", // "" | "missing" | "unsupported"
  videoMetaLabel: "",
  imageExpanded: false,
  imageMetaLabel: "",
  imageFailed: false,
  fileMissing: false,
  healedOnce: false,
};

let statusTimer = null;

function esc(v) {
  return String(v ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function formatDuration(seconds) {
  if (!Number.isFinite(seconds) || seconds <= 0) return "";
  const total = Math.round(seconds);
  const h = Math.floor(total / 3600);
  const m = Math.floor((total % 3600) / 60);
  const s = total % 60;
  const pad = (n) => String(n).padStart(2, "0");
  return h > 0 ? `${h}:${pad(m)}:${pad(s)}` : `${pad(m)}:${pad(s)}`;
}

function toneForFile(f) {
  if (f?.is_dir || f?.preview_kind === "folder") return "folder";
  const ext = String(f?.ext || "").toLowerCase();
  const kind = f?.preview_kind || "";
  if (kind === "video") return "video";
  if (kind === "image") return "image";
  if (kind === "audio") return "audio";
  if ([".html", ".htm"].includes(ext)) return "html";
  if ([".docx", ".doc", ".odt", ".rtf"].includes(ext)) return "word";
  if ([".xlsx", ".xls", ".ods", ".csv"].includes(ext)) return "sheet";
  if (ext === ".pdf" || kind === "pdf") return "pdf";
  if ([".xml", ".p7m"].includes(ext)) return "xml";
  if ([".eml", ".msg"].includes(ext)) return "email";
  if ([".sqlite", ".db"].includes(ext)) return "db";
  if ([".ics", ".vcf"].includes(ext)) return "calendar";
  if ([".cmd", ".bat", ".ps1", ".py", ".js", ".mjs", ".ts", ".json", ".sh"].includes(ext)) return "script";
  if ([".zip", ".7z", ".rar", ".tar", ".gz"].includes(ext) || kind === "archive") return "archive";
  if ([".md", ".txt", ".log"].includes(ext)) return "text";
  return "generic";
}

function svgIcon(name) {
  const icons = {
    play: `<svg viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><path d="M8 5.14v13.72a1 1 0 0 0 1.52.85l11.02-6.86a1 1 0 0 0 0-1.7L9.52 4.29A1 1 0 0 0 8 5.14Z"/></svg>`,
    replay: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M3 12a9 9 0 1 0 3-6.7L3 8"/><path d="M3 3v5h5"/></svg>`,
    folder: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V7Z"/></svg>`,
    open: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M14 4h6v6"/><path d="M10 14 20 4"/><path d="M18 13v6a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V7a1 1 0 0 1 1-1h6"/></svg>`,
    download: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 4v11"/><path d="m7 11 5 5 5-5"/><path d="M4 19h16"/></svg>`,
    html: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="9"/><path d="M3 12h18"/><path d="M12 3a14 14 0 0 1 0 18"/><path d="M12 3a14 14 0 0 0 0 18"/></svg>`,
    word: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8l-5-5Z"/><path d="M14 3v5h5"/><path d="M8.5 13h7"/><path d="M8.5 16.5h5"/></svg>`,
    sheet: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="3" y="4" width="18" height="16" rx="2"/><path d="M3 10h18"/><path d="M3 15h18"/><path d="M9 4v16"/></svg>`,
    pdf: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8l-5-5Z"/><path d="M14 3v5h5"/><path d="M8.5 15.5c1.2-2.6 2.6-4.2 3.5-4.2s1.2 1.8 2.8 3.1"/><path d="M8.5 15.5h7"/></svg>`,
    xml: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M5 4h14v16l-2.5-1.6L14 20l-2-1.6L10 20l-2.5-1.6L5 20V4Z"/><path d="m9 10-2 2 2 2"/><path d="m15 10 2 2-2 2"/></svg>`,
    email: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="3" y="5" width="18" height="14" rx="2"/><path d="m4 7 8 6 8-6"/></svg>`,
    db: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><ellipse cx="12" cy="6" rx="7.5" ry="3"/><path d="M4.5 6v12c0 1.66 3.36 3 7.5 3s7.5-1.34 7.5-3V6"/><path d="M4.5 12c0 1.66 3.36 3 7.5 3s7.5-1.34 7.5-3"/></svg>`,
    calendar: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="3" y="5" width="18" height="16" rx="2"/><path d="M16 3v4"/><path d="M8 3v4"/><path d="M3 10h18"/><path d="M8 14h3"/><path d="M8 17h6"/></svg>`,
    script: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="3" y="4" width="18" height="16" rx="2.5"/><path d="m8 10 3 2.5L8 15"/><path d="M13 15h3.5"/></svg>`,
    video: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="3" y="5" width="14" height="14" rx="2.5"/><path d="m17 10 4-2.5v9L17 14"/></svg>`,
    image: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="3" y="4" width="18" height="16" rx="2.5"/><circle cx="8.5" cy="9.5" r="1.5"/><path d="m21 15-4.5-4.5L7 20"/></svg>`,
    audio: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M9 18V6l11-2v12"/><circle cx="6.5" cy="18" r="2.5"/><circle cx="17.5" cy="16" r="2.5"/></svg>`,
    archive: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="3" y="4" width="18" height="5" rx="1.5"/><path d="M5 9v10a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V9"/><path d="M10 13h4"/></svg>`,
    text: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8l-5-5Z"/><path d="M14 3v5h5"/><path d="M8.5 13h7"/><path d="M8.5 16.5h4.5"/></svg>`,
    file: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8l-5-5Z"/><path d="M14 3v5h5"/></svg>`,
    missing: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8l-5-5Z"/><path d="M14 3v5h5"/><path d="M12 11v4"/><path d="M12 18h.01"/></svg>`,
  };
  return icons[name] || icons.file;
}

function fileSvgForTone(tone) {
  return svgIcon(tone === "generic" ? "file" : tone);
}

function extractPayload(result) {
  if (!result || typeof result !== "object") return null;
  if (result.structuredContent && typeof result.structuredContent === "object") {
    return result.structuredContent;
  }
  if (Array.isArray(result.content)) {
    for (const part of result.content) {
      if (part && part.type === "text" && typeof part.text === "string") {
        try {
          const parsed = JSON.parse(part.text.trim());
          if (parsed && typeof parsed === "object") return parsed;
        } catch {
          // ignore
        }
      }
    }
  }
  return null;
}

function setStatus(text, tone = "ok", opts = {}) {
  state.statusText = text;
  state.statusTone = tone;
  if (opts.downloadedPath !== undefined) {
    state.downloadedPath = opts.downloadedPath || "";
    state.downloadedName = opts.downloadedName || "";
  } else {
    state.downloadedPath = "";
    state.downloadedName = "";
  }
  renderStatusOnly();
  if (statusTimer) clearTimeout(statusTimer);
  if (text) {
    const ttl = opts.ttlMs || (state.downloadedPath ? 10000 : 4500);
    statusTimer = setTimeout(() => {
      state.statusText = "";
      state.statusTone = "";
      state.downloadedPath = "";
      state.downloadedName = "";
      renderStatusOnly();
    }, ttl);
  }
}

function renderStatusHtml() {
  if (!state.statusText) return "";
  const actionsHtml = state.downloadedPath
    ? `<span class="fc-status-actions">
        <button class="fc-mini-btn" id="btnDlOpen" type="button" title="Apri file scaricato">Apri</button>
        <button class="fc-mini-btn" id="btnDlReveal" type="button" title="Apri cartella Download">Cartella</button>
      </span>`
    : "";
  return `<div class="fc-status ${esc(state.statusTone)}"><span class="fc-status-text" title="${esc(state.downloadedPath || state.statusText)}">${esc(state.statusText)}</span>${actionsHtml}</div>`;
}

function bindStatusActions() {
  document.getElementById("btnDlOpen")?.addEventListener("click", () => {
    if (!state.downloadedPath) return;
    runAction("bo_app_open_native", "File scaricato aperto", state.downloadedPath);
  });
  document.getElementById("btnDlReveal")?.addEventListener("click", () => {
    if (!state.downloadedPath) return;
    runAction("bo_app_reveal_file", "Cartella Download aperta", state.downloadedPath);
  });
}

function renderStatusOnly() {
  const el = document.getElementById("fcStatusSlot");
  if (!el) return;
  el.innerHTML = renderStatusHtml();
  bindStatusActions();
}

function setBusyButtons(busy) {
  state.busy = busy;
  for (const id of ["btnReveal", "btnOpen", "btnDownload", "btnFallbackOpen"]) {
    const btn = document.getElementById(id);
    if (btn) btn.disabled = busy;
  }
}

async function trySelfHealPreview() {
  if (!state.file?.path) return { healed: false, missing: state.fileMissing };
  try {
    const res = await app.callServerTool({
      name: "bo_app_get_file_preview",
      arguments: { path: state.file.path },
    });
    const payload = extractPayload(res);
    const errText = `${payload?.error || ""} ${res?.content?.[0]?.text || ""}`;
    const isNotFound =
      payload?.not_found === true ||
      payload?.code === "FILE_NOT_FOUND" ||
      Boolean(res?.isError && /non trovato/i.test(errText));
    if (isNotFound) {
      state.fileMissing = true;
      return { healed: false, missing: true };
    }
    if (payload && payload.ok && (payload.media_url || payload.thumb_url)) {
      const urlChanged =
        (payload.media_url && payload.media_url !== state.file.media_url) ||
        (payload.thumb_url && payload.thumb_url !== state.file.thumb_url);
      if (!state.healedOnce && urlChanged) {
        state.healedOnce = true;
        state.file = {
          ...state.file,
          ...payload,
          title: state.file.title || payload.title,
          subtitle: state.file.subtitle || payload.subtitle,
        };
        return { healed: true, missing: false };
      }
      return { healed: false, missing: false };
    }
  } catch {
    // ignore
  }
  return { healed: false, missing: false };
}

async function runAction(toolName, successMsg, overridePath = "") {
  const targetPath = overridePath || state.file?.path || "";
  if (!targetPath || state.busy) return;
  setBusyButtons(true);
  try {
    const res = await app.callServerTool({
      name: toolName,
      arguments: { path: targetPath },
    });
    const payload = extractPayload(res);
    if (res?.isError || payload?.ok === false) {
      if (payload?.not_found === true || payload?.code === "FILE_NOT_FOUND") {
        state.fileMissing = true;
        const kind = state.file?.preview_kind || "other";
        if (kind === "video") {
          state.videoFailed = true;
          state.videoFailReason = "missing";
          render();
        } else if (kind === "image") {
          state.imageFailed = true;
          render();
        }
      }
      setStatus(payload?.error || "Operazione non riuscita", "err");
    } else if (toolName === "bo_app_copy_to_downloads" && (payload?.dest_path || payload?.dest_name)) {
      setStatus(`Salvato in Download: ${payload.dest_name || payload.dest_path}`, "ok", {
        downloadedPath: payload.dest_path || "",
        downloadedName: payload.dest_name || "",
        ttlMs: 10000,
      });
    } else {
      setStatus(successMsg, "ok");
    }
  } catch (err) {
    setStatus(err?.message || "Errore durante l'azione", "err");
  } finally {
    setBusyButtons(false);
  }
}

function renderPreviewStage(f) {
  const kind = f.preview_kind || "other";

  if (kind === "video" && f.media_url) {
    if (state.videoFailed) {
      if (state.videoFailReason === "missing" || state.fileMissing) {
        return `
          <div class="fc-stage fc-stage-video">
            <div class="fc-video-fallback is-missing">
              <div class="fc-video-fallback-icon">${svgIcon("missing")}</div>
              <div class="fc-video-fallback-title">File non trovato</div>
              <div class="fc-video-fallback-text">Il file potrebbe essere stato spostato, rinominato o eliminato dalla cartella originale.</div>
            </div>
          </div>
        `;
      }
      return `
        <div class="fc-stage fc-stage-video">
          <div class="fc-video-fallback">
            <div class="fc-video-fallback-icon">${svgIcon("video")}</div>
            <div class="fc-video-fallback-text">Anteprima diretta non supportata per questo formato. Puoi aprirlo con il player di sistema.</div>
            <button class="fc-btn fc-btn-accent" id="btnFallbackOpen" type="button">${svgIcon("open")} Apri video</button>
          </div>
        </div>
      `;
    }
    const showOverlay = !state.videoStarted || state.videoEnded;
    return `
      <div class="fc-stage fc-stage-video" id="fcVideoStage">
        ${state.videoMetaLabel ? `<span class="fc-pill fc-pill-br" id="fcVideoMetaPill">${esc(state.videoMetaLabel)}</span>` : `<span class="fc-pill fc-pill-br" id="fcVideoMetaPill" style="display:none"></span>`}
        <video
          id="fcVideoEl"
          class="fc-video-el"
          src="${esc(f.media_url)}"
          preload="metadata"
          playsinline
          ${state.videoStarted ? "controls" : ""}
        ></video>
        ${
          showOverlay
            ? `<button class="fc-play-overlay" id="fcPlayOverlay" type="button" aria-label="${state.videoEnded ? "Riproduci di nuovo" : "Riproduci video"}">
                <span class="fc-play-circle ${state.videoEnded ? "is-replay" : ""}">
                  ${state.videoEnded ? svgIcon("replay") : svgIcon("play")}
                </span>
                <span class="fc-play-hint">${state.videoEnded ? "Riproduci di nuovo" : "Riproduci qui"}</span>
              </button>`
            : ""
        }
      </div>
    `;
  }

  if (kind === "image" && f.media_url) {
    if (state.imageFailed) {
      if (state.fileMissing) {
        return `
          <div class="fc-stage fc-stage-video fc-stage-missing">
            <div class="fc-video-fallback is-missing">
              <div class="fc-video-fallback-icon">${svgIcon("missing")}</div>
              <div class="fc-video-fallback-title">File non trovato</div>
              <div class="fc-video-fallback-text">Il file potrebbe essere stato spostato, rinominato o eliminato dalla cartella originale.</div>
            </div>
          </div>
        `;
      }
      return "";
    }
    return `
      <div class="fc-stage fc-stage-image ${state.imageExpanded ? "is-expanded" : ""}" id="fcImageStage" title="Clicca per ingrandire o ridurre">
        ${state.imageMetaLabel ? `<span class="fc-pill fc-pill-br" id="fcImgMetaPill">${esc(state.imageMetaLabel)}</span>` : `<span class="fc-pill fc-pill-br" id="fcImgMetaPill" style="display:none"></span>`}
        <img id="fcImgEl" class="fc-img-preview" src="${esc(f.media_url)}" alt="${esc(f.title || f.name || "Anteprima immagine")}" />
      </div>
    `;
  }

  return "";
}

function bindPreviewEvents() {
  const f = state.file;
  if (!f) return;

  const videoEl = document.getElementById("fcVideoEl");
  const playOverlay = document.getElementById("fcPlayOverlay");
  if (videoEl) {
    videoEl.addEventListener("loadedmetadata", () => {
      const parts = [];
      const dur = formatDuration(videoEl.duration);
      if (dur) parts.push(dur);
      if (videoEl.videoWidth && videoEl.videoHeight) {
        parts.push(`${videoEl.videoWidth}×${videoEl.videoHeight}`);
      }
      if (parts.length > 0) {
        state.videoMetaLabel = parts.join(" · ");
        const pill = document.getElementById("fcVideoMetaPill");
        if (pill) {
          pill.textContent = state.videoMetaLabel;
          pill.style.display = "";
        }
      }
      if (!state.videoStarted && videoEl.currentTime === 0 && Number.isFinite(videoEl.duration) && videoEl.duration > 0.2) {
        try {
          videoEl.currentTime = Math.min(0.4, videoEl.duration * 0.1);
        } catch {
          // ignore
        }
      }
    });
    videoEl.addEventListener("ended", () => {
      state.videoEnded = true;
      render();
    });
    videoEl.addEventListener("error", async () => {
      const probe = await trySelfHealPreview();
      if (probe.healed) {
        render();
        return;
      }
      state.videoFailed = true;
      state.videoFailReason = probe.missing ? "missing" : "unsupported";
      render();
    });
  }

  if (playOverlay && videoEl) {
    playOverlay.addEventListener("click", () => {
      if (state.videoEnded) {
        videoEl.currentTime = 0;
        state.videoEnded = false;
      }
      state.videoStarted = true;
      videoEl.controls = true;
      playOverlay.remove();
      const pill = document.getElementById("fcVideoMetaPill");
      if (pill) pill.style.display = "none";
      videoEl.play().catch(() => {});
    });
  }

  const imgEl = document.getElementById("fcImgEl");
  const imgStage = document.getElementById("fcImageStage");
  if (imgEl) {
    imgEl.addEventListener("load", () => {
      if (imgEl.naturalWidth && imgEl.naturalHeight) {
        state.imageMetaLabel = `${imgEl.naturalWidth}×${imgEl.naturalHeight}`;
        const pill = document.getElementById("fcImgMetaPill");
        if (pill) {
          pill.textContent = state.imageMetaLabel;
          pill.style.display = "";
        }
      }
    });
    imgEl.addEventListener("error", async () => {
      const probe = await trySelfHealPreview();
      if (probe.healed) {
        render();
        return;
      }
      state.imageFailed = true;
      render();
    });
  }
  if (imgStage) {
    imgStage.addEventListener("click", () => {
      state.imageExpanded = !state.imageExpanded;
      imgStage.classList.toggle("is-expanded", state.imageExpanded);
    });
  }

  document.getElementById("btnFallbackOpen")?.addEventListener("click", () =>
    runAction("bo_app_open_native", "File aperto con l'app predefinita")
  );
}

function render() {
  if (!state.file) {
    rootEl.innerHTML = `
      <div class="fc-wrap">
        <div class="fc-card">
          <div class="fc-body">
            <div class="fc-meta">Caricamento scheda file...</div>
          </div>
        </div>
      </div>
    `;
    return;
  }

  const f = state.file;
  const isDir = Boolean(f.is_dir || f.preview_kind === "folder");
  const tone = toneForFile(f);
  const title = f.title || f.name || (isDir ? "Cartella" : "File");
  const hasCustomTitle = Boolean(f.title && f.name && f.title.trim() !== f.name.trim());
  const badge = esc(f.ext_badge || (isDir ? "DIR" : f.ext ? f.ext.slice(1).toUpperCase() : "FILE"));
  const subParts = [];
  if (f.subtitle) subParts.push(f.subtitle);
  if (f.size_label) subParts.push(f.size_label);
  if (f.folder_name || f.dir) subParts.push(f.folder_name || f.dir);
  const meta = subParts.join(" · ");
  const fullPathTitle = f.path || f.dir || meta;

  const actionsHtml = isDir
    ? `
            <button class="fc-btn" id="btnReveal" type="button" ${state.busy ? "disabled" : ""}>
              ${svgIcon("folder")}<span>Apri cartella</span>
            </button>
      `
    : `
            <button class="fc-btn" id="btnReveal" type="button" ${state.busy ? "disabled" : ""}>
              ${svgIcon("folder")}<span>Apri cartella</span>
            </button>
            <button class="fc-btn" id="btnOpen" type="button" ${state.busy ? "disabled" : ""}>
              ${svgIcon("open")}<span>Apri file</span>
            </button>
            <button class="fc-btn" id="btnDownload" type="button" ${state.busy ? "disabled" : ""}>
              ${svgIcon("download")}<span>Download</span>
            </button>
      `;

  rootEl.innerHTML = `
    <div class="fc-wrap">
      <div class="fc-card tone-${esc(tone)}">
        ${renderPreviewStage(f)}
        <div class="fc-body">
          <div class="fc-header">
            <div class="fc-icon tone-${esc(tone)}">${fileSvgForTone(tone)}</div>
            <div class="fc-info">
              <div class="fc-title-row">
                <div class="fc-title" title="${esc(title)}">${esc(title)}</div>
                <span class="fc-ext-badge tone-${esc(tone)}">${badge}</span>
              </div>
              ${hasCustomTitle ? `<div class="fc-filename" title="${esc(f.name)}">${esc(f.name)}</div>` : ""}
              <div class="fc-meta" title="${esc(fullPathTitle)}">${esc(meta)}</div>
            </div>
          </div>
          <div class="fc-actions">
            ${actionsHtml}
          </div>
          <div id="fcStatusSlot">${renderStatusHtml()}</div>
        </div>
      </div>
    </div>
  `;

  bindPreviewEvents();
  bindStatusActions();

  document.getElementById("btnReveal")?.addEventListener("click", () =>
    runAction("bo_app_reveal_file", "Aperto in Esplora Risorse")
  );
  document.getElementById("btnOpen")?.addEventListener("click", () =>
    runAction("bo_app_open_native", "File aperto con l'app predefinita")
  );
  document.getElementById("btnDownload")?.addEventListener("click", () =>
    runAction("bo_app_copy_to_downloads", "Scaricato nella cartella Download")
  );
}

app.ontoolresult = (result) => {
  const payload = extractPayload(result);
  if (payload && payload.path) {
    state.file = payload;
    state.videoStarted = false;
    state.videoEnded = false;
    state.videoFailed = false;
    state.videoFailReason = "";
    state.videoMetaLabel = "";
    state.imageExpanded = false;
    state.imageMetaLabel = "";
    state.imageFailed = false;
    state.fileMissing = false;
    state.healedOnce = false;
    render();
  }
};

app.onhostcontextchanged = (ctx) => {
  if (ctx?.theme) applyDocumentTheme(ctx.theme);
  if (ctx?.styles?.variables) applyHostStyleVariables(ctx.styles.variables);
  if (ctx?.styles?.css?.fonts) applyHostFonts(ctx.styles.css.fonts);
};

async function init() {
  render();
  await app.connect();
  const ctx = app.getHostContext();
  if (ctx?.theme) applyDocumentTheme(ctx.theme);
  if (ctx?.styles?.variables) applyHostStyleVariables(ctx.styles.variables);
  if (ctx?.styles?.css?.fonts) applyHostFonts(ctx.styles.css.fonts);
}

init().catch(() => {});
