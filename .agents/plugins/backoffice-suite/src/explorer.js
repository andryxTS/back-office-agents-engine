import {
  App,
  applyDocumentTheme,
  applyHostStyleVariables,
} from "@modelcontextprotocol/ext-apps";

const app = new App({ name: "Esplora Documenti", version: "1.6.1" }, {});

const state = {
  roots: [],
  activeView: "dir", // "dir" | "recent" | "search"
  currentDir: "",
  parentDir: "",
  breadcrumbs: [],
  items: [],
  recent: [],
  recentExpanded: true,
  sortBy: "name", // "name" | "mtime" | "size"
  query: "",
  loading: false,
  error: "",
  copyFallbackText: "",
  selected: new Map(), // normPath -> item
  expanded: new Set(), // normPath of expanded folders in tree
  loadingNodes: new Set(), // normPath currently loading subdirs
  treeChildren: new Map(), // normPath -> dirItem[]
  canUpdateContext: false,
  canOpenLinks: false,
  shellReady: false,
  hydrated: false,
};

let searchTimer = null;

// -----------------------------------------------------------------------------
// Crisp Inline SVG Icon Set (Zero Emojis)
// -----------------------------------------------------------------------------
const ICONS = {
  chevron: `<svg class="exp-svg exp-svg-chev" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M6 4l4 4-4 4"/></svg>`,
  search: `<svg class="exp-svg" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="7" cy="7" r="4.5"/><path d="M10.5 10.5L14 14"/></svg>`,
  close: `<svg class="exp-svg" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" aria-hidden="true"><path d="M4 4l8 8M12 4l-8 8"/></svg>`,
  clock: `<svg class="exp-svg" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="8" cy="8" r="6"/><path d="M8 4.5V8l2.5 1.5"/></svg>`,
  refresh: `<svg class="exp-svg" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M13.5 8a5.5 5.5 0 1 1-1.4-3.7"/><path d="M13.5 2.5v2.8h-2.8"/></svg>`,
  arrowUp: `<svg class="exp-svg" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M8 12.5V3.5M4.5 7L8 3.5 11.5 7"/></svg>`,
  paperclip: `<svg class="exp-svg" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.65" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M13.2 7.3l-5.6 5.6a3.2 3.2 0 0 1-4.5-4.5l5.9-5.9a2.1 2.1 0 0 1 3 3L6.1 11.4a1.05 1.05 0 0 1-1.5-1.5l5.1-5.1"/></svg>`,
  eye: `<svg class="exp-svg" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.65" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M1.5 8s2.4-4.2 6.5-4.2S14.5 8 14.5 8s-2.4 4.2-6.5 4.2S1.5 8 1.5 8z"/><circle cx="8" cy="8" r="1.8"/></svg>`,
  folderOpenExt: `<svg class="exp-svg" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M2 4.5A1.5 1.5 0 0 1 3.5 3h2.8l1.3 1.5h4.9A1.5 1.5 0 0 1 14 6v5.5a1.5 1.5 0 0 1-1.5 1.5h-9A1.5 1.5 0 0 1 2 11.5v-7z"/><path d="M7.5 9.5l3-3M8.5 6.5h2v2"/></svg>`,
  copy: `<svg class="exp-svg" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.65" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="5.5" y="5.5" width="8" height="8" rx="1.5"/><path d="M10.5 5.5V3.8A1.3 1.3 0 0 0 9.2 2.5H3.8A1.3 1.3 0 0 0 2.5 3.8v5.4a1.3 1.3 0 0 0 1.3 1.3h1.7"/></svg>`,
  download: `<svg class="exp-svg exp-svg-item" viewBox="0 0 18 18" fill="none" stroke="#0ea5e9" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M9 3v8.5M5.8 8.5L9 11.7l3.2-3.2"/><path d="M3.5 14.2h11"/></svg>`,
  desktop: `<svg class="exp-svg exp-svg-item" viewBox="0 0 18 18" fill="none" stroke="#64748b" stroke-width="1.65" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="2.2" y="3" width="13.6" height="9.2" rx="1.5"/><path d="M6.2 15h5.6M9 12.2V15"/></svg>`,
  nas: `<svg class="exp-svg exp-svg-item" viewBox="0 0 18 18" fill="none" stroke="#8b5cf6" stroke-width="1.65" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="2.5" y="3" width="13" height="4.8" rx="1.2"/><rect x="2.5" y="10.2" width="13" height="4.8" rx="1.2"/><circle cx="5.2" cy="5.4" r="0.8" fill="#8b5cf6"/><circle cx="5.2" cy="12.6" r="0.8" fill="#8b5cf6"/></svg>`,
};

function svgFolder(isOpen = false, fill = "#f59e0b", stroke = "#d97706") {
  if (isOpen) {
    return `<svg class="exp-svg exp-svg-item" viewBox="0 0 18 18" fill="none" aria-hidden="true">
      <path d="M2 5.2A1.7 1.7 0 0 1 3.7 3.5h3.2l1.4 1.5h6A1.7 1.7 0 0 1 16 6.7v1H3.8a1.4 1.4 0 0 0-1.35 1.03L2 10.5V5.2z" fill="${fill}" fill-opacity="0.28" stroke="${stroke}" stroke-width="1.35" stroke-linejoin="round"/>
      <path d="M2.2 13.8l1.2-5.1A1.2 1.2 0 0 1 4.57 7.8h10.86a1.1 1.1 0 0 1 1.07 1.35l-1.1 4.65a1.4 1.4 0 0 1-1.36 1.1H3.4a1.2 1.2 0 0 1-1.2-1.1z" fill="${fill}" fill-opacity="0.82" stroke="${stroke}" stroke-width="1.35" stroke-linejoin="round"/>
    </svg>`;
  }
  return `<svg class="exp-svg exp-svg-item" viewBox="0 0 18 18" fill="none" aria-hidden="true">
    <path d="M2 5.2A1.7 1.7 0 0 1 3.7 3.5h3.2l1.4 1.5h6A1.7 1.7 0 0 1 16 6.7v6.6a1.7 1.7 0 0 1-1.7 1.7H3.7A1.7 1.7 0 0 1 2 13.3V5.2z" fill="${fill}" fill-opacity="0.82" stroke="${stroke}" stroke-width="1.35" stroke-linejoin="round"/>
  </svg>`;
}

function svgRootIcon(rootId, isExpanded) {
  if (rootId === "work") return svgFolder(isExpanded, "#3b82f6", "#2563eb");
  if (rootId === "downloads") return ICONS.download;
  if (rootId === "desktop") return ICONS.desktop;
  if (rootId === "documents") return svgFolder(isExpanded, "#6366f1", "#4f46e5");
  if (rootId === "nas") return ICONS.nas;
  return svgFolder(isExpanded);
}

function fileAccentColor(ext) {
  const e = String(ext || "").toLowerCase();
  if (e === ".pdf") return { stroke: "#dc2626", fill: "rgba(220,38,38,0.10)" };
  if ([".docx", ".doc", ".odt", ".rtf"].includes(e)) return { stroke: "#2563eb", fill: "rgba(37,99,235,0.10)" };
  if ([".xlsx", ".xls", ".csv", ".ods"].includes(e)) return { stroke: "#16a34a", fill: "rgba(22,163,74,0.10)" };
  if ([".png", ".jpg", ".jpeg", ".webp", ".gif", ".svg"].includes(e)) return { stroke: "#9333ea", fill: "rgba(147,51,234,0.10)" };
  if ([".mp3", ".wav", ".ogg", ".m4a", ".mp4", ".mov", ".webm"].includes(e)) return { stroke: "#0284c7", fill: "rgba(2,132,199,0.10)" };
  if ([".zip", ".7z", ".rar", ".tar", ".gz"].includes(e)) return { stroke: "#d97706", fill: "rgba(217,119,6,0.10)" };
  return { stroke: "#64748b", fill: "rgba(100,116,139,0.08)" };
}

function svgFileIcon(item) {
  if (item.is_dir) return svgFolder(false);
  const { stroke, fill } = fileAccentColor(item.ext);
  return `<svg class="exp-svg exp-svg-item" viewBox="0 0 18 18" fill="none" aria-hidden="true">
    <path d="M4.2 2.5h6.1l3.5 3.5v8.8a1.2 1.2 0 0 1-1.2 1.2H4.2A1.2 1.2 0 0 1 3 14.8V3.7a1.2 1.2 0 0 1 1.2-1.2z" fill="${fill}" stroke="${stroke}" stroke-width="1.4" stroke-linejoin="round"/>
    <path d="M10.3 2.5v3.5h3.5" stroke="${stroke}" stroke-width="1.35" stroke-linejoin="round"/>
    <path d="M5.8 9.2h6.4M5.8 11.8h4.2" stroke="${stroke}" stroke-width="1.25" stroke-linecap="round"/>
  </svg>`;
}

function badgeClass(item) {
  const e = String(item.ext || "").toLowerCase();
  if (e === ".pdf") return "badge-pdf";
  if ([".docx", ".doc", ".odt", ".rtf"].includes(e)) return "badge-doc";
  if ([".xlsx", ".xls", ".csv", ".ods"].includes(e)) return "badge-xls";
  if ([".png", ".jpg", ".jpeg", ".webp", ".gif", ".svg"].includes(e)) return "badge-img";
  if ([".mp3", ".wav", ".ogg", ".m4a", ".mp4", ".mov", ".webm"].includes(e)) return "badge-media";
  return "";
}

function normPath(p) {
  return String(p || "").replace(/[\\/]+$/, "").toLowerCase();
}

function esc(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function showToast(msg) {
  const root = document.getElementById("toast-root");
  if (!root) return;
  root.innerHTML = `<div class="exp-toast">${esc(msg)}</div>`;
  setTimeout(() => {
    if (root) root.innerHTML = "";
  }, 2600);
}

async function callTool(name, args = {}) {
  try {
    const res = await app.callServerTool({ name, arguments: args });
    return res?.structuredContent || { ok: false, error: "Risposta vuota dal server." };
  } catch (err) {
    return { ok: false, error: err?.message || "Errore di comunicazione con il server." };
  }
}

function cacheDirSubdirs(dirPath, items) {
  if (!dirPath || !Array.isArray(items)) return;
  const subdirs = items.filter((it) => it && it.is_dir);
  state.treeChildren.set(normPath(dirPath), subdirs);
}

async function ensureNodeChildren(dirPath) {
  const key = normPath(dirPath);
  if (state.treeChildren.has(key) || state.loadingNodes.has(key)) return;
  state.loadingNodes.add(key);
  renderTree();
  const res = await callTool("bo_app_explorer_list", {
    dir: dirPath,
    dirs_only: true,
    sort: "name",
  });
  state.loadingNodes.delete(key);
  if (res.ok && Array.isArray(res.items)) {
    state.treeChildren.set(key, res.items.filter((i) => i.is_dir));
  } else {
    state.treeChildren.set(key, []);
  }
  renderTree();
}

async function toggleTreeNode(dirPath) {
  const key = normPath(dirPath);
  if (state.expanded.has(key)) {
    state.expanded.delete(key);
    renderTree();
    return;
  }
  state.expanded.add(key);
  renderTree();
  await ensureNodeChildren(dirPath);
}

async function loadDir(dirPath, opts = {}) {
  state.loading = true;
  state.error = "";
  state.activeView = "dir";
  if (opts.clearSearch) {
    state.query = "";
    syncSearchInput();
  }
  renderContent();
  renderTree();

  const res = await callTool("bo_app_explorer_list", {
    dir: dirPath,
    sort: state.sortBy,
  });
  state.loading = false;
  if (!res.ok) {
    state.error = res.error || "Impossibile aprire la cartella.";
    state.items = [];
  } else {
    state.currentDir = res.dir || dirPath;
    state.parentDir = res.parent_dir || "";
    state.breadcrumbs = res.breadcrumbs || [];
    state.items = res.items || [];
    cacheDirSubdirs(state.currentDir, state.items);
    state.expanded.add(normPath(state.currentDir));
    if (state.parentDir) {
      state.expanded.add(normPath(state.parentDir));
    }
  }
  renderTree();
  renderContent();
}

async function loadRecentAll() {
  state.loading = true;
  state.error = "";
  state.activeView = "recent";
  renderContent();
  renderTree();
  const res = await callTool("bo_app_explorer_recent", { limit: 40 });
  state.loading = false;
  if (res.ok) {
    state.recent = res.items || [];
    state.items = state.recent;
  } else {
    state.error = res.error || "Impossibile leggere i documenti recenti.";
    state.items = [];
  }
  renderRecentSection();
  renderContent();
}

async function refreshRecentStrip() {
  const res = await callTool("bo_app_explorer_recent", { limit: 15 });
  if (res.ok && Array.isArray(res.items)) {
    state.recent = res.items;
    renderRecentSection();
  }
}

async function runSearch(q) {
  const clean = String(q || "").trim();
  state.query = clean;
  updateSearchClearBtn();
  if (!clean) {
    if (state.currentDir) return loadDir(state.currentDir);
    state.activeView = "dir";
    renderContent();
    return;
  }
  state.loading = true;
  state.error = "";
  state.activeView = "search";
  renderContent();
  const res = await callTool("bo_app_explorer_search", {
    query: clean,
    dir: state.currentDir,
    all_roots: true,
    limit: 50,
  });
  state.loading = false;
  state.items = res.ok ? (res.items || []) : [];
  if (!res.ok) state.error = res.error || "Ricerca non riuscita.";
  renderContent();
}

// -----------------------------------------------------------------------------
// Attach / Inject / Copy Fallback (never exposes raw "permission denied")
// -----------------------------------------------------------------------------
async function attachNativeContext(itemsList) {
  if (!state.canUpdateContext || !itemsList.length) return false;
  const blocks = itemsList.map((item) => ({
    type: "text",
    text: item.is_dir
      ? `Cartella locale selezionata: "${item.path}"`
      : `File locale selezionato: "${item.path}"`,
    _meta: {
      "com.google.antigravity/ui": {
        label: item.name,
      },
    },
  }));
  await app.updateModelContext({ content: blocks });
  showToast(`Allegato al prossimo messaggio (${itemsList.length})`);
  return true;
}

async function copyTextFallback(text) {
  if (!text) return false;
  // 1. Modern Clipboard API
  try {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      await navigator.clipboard.writeText(text);
      showToast("Percorso copiato — incolla in chat con Ctrl+V");
      return true;
    }
  } catch (_) {}

  // 2. Classic execCommand('copy') fallback (often works in sandboxed iframes)
  try {
    const ta = document.createElement("textarea");
    ta.value = text;
    ta.setAttribute("readonly", "");
    ta.style.position = "fixed";
    ta.style.left = "-9999px";
    ta.style.top = "0";
    document.body.appendChild(ta);
    ta.select();
    const ok = document.execCommand("copy");
    document.body.removeChild(ta);
    if (ok) {
      showToast("Percorso copiato — incolla in chat con Ctrl+V");
      return true;
    }
  } catch (_) {}

  // 3. Inline pre-selected copy bar fallback
  state.copyFallbackText = text;
  renderCopyFallback();
  return false;
}

async function injectToChat(paths) {
  const formatted = paths.length === 1 ? `"${paths[0]}" ` : paths.map((p) => `"${p}"`).join("\n");
  const res = await callTool("bo_app_explorer_inject_chat", { paths });
  if (res.ok) {
    state.copyFallbackText = "";
    renderCopyFallback();
    if (res.message) {
      showToast(res.message);
    } else if (res.mode === "clipboard") {
      showToast("Percorso copiato — premi Ctrl+V in chat");
    } else {
      showToast(`Inserito in chat (${paths.length})`);
    }
    return;
  }
  await copyTextFallback(res.formatted || formatted);
}

async function openDocumentPreview(item) {
  if (!item || !item.path) return false;
  const res = await callTool("bo_app_open_document", { path: item.path });
  if (!res.ok || res.offline) {
    showToast(res.message || res.error || "Impossibile aprire l'anteprima del documento.");
    return false;
  }
  if (res.navigated === true) {
    showToast("Documento aperto nella Finestra di anteprima.");
    return true;
  }
  if (res.url && state.canOpenLinks) {
    try {
      const linkRes = await app.openLink({ url: res.url });
      if (!linkRes?.isError) {
        showToast(
          res.loadedInBackgroundTab
            ? "Documento aperto (pronto anche nella scheda Back-Office Document Suite)."
            : "Documento aperto in anteprima."
        );
        return true;
      }
    } catch (_) {}
  }
  if (res.loadedInBackgroundTab) {
    showToast("Documento caricato nella scheda Back-Office Document Suite in alto.");
    return true;
  }
  const nat = await callTool("bo_app_open_native", { path: item.path });
  if (nat.ok) {
    showToast("Documento aperto con l'app predefinita.");
    return true;
  }
  showToast("Apri la scheda Back-Office Document Suite in alto per visualizzare il documento.");
  return false;
}

function attachDragHandlers(container, selector, getItem) {
  container.querySelectorAll(selector).forEach((el) => {
    el.addEventListener("dragstart", (e) => {
      const item = getItem(el);
      if (!item || !e.dataTransfer) return;
      const k = normPath(item.path);
      const payload =
        state.selected.size > 1 && state.selected.has(k)
          ? Array.from(state.selected.values())
              .map((i) => `"${i.path}"`)
              .join("\n") + "\n"
          : `"${item.path}" `;
      e.dataTransfer.effectAllowed = "copy";
      e.dataTransfer.setData("text/plain", payload);
      el.classList.add("is-dragging");
    });
    el.addEventListener("dragend", () => {
      el.classList.remove("is-dragging");
    });
  });
}

function attachButtonTitle() {
  return state.canUpdateContext
    ? "Allega al prossimo messaggio in chat"
    : "Copia il percorso per incollarlo in chat (oppure trascina la riga nella chat dal pannello laterale)";
}

async function handleAttachItems(itemsList) {
  if (!itemsList.length) return;
  if (state.canUpdateContext) {
    try {
      await attachNativeContext(itemsList);
      return;
    } catch (_) {}
  }
  await injectToChat(itemsList.map((i) => i.path));
}

function toggleSelect(item) {
  const k = normPath(item.path);
  if (state.selected.has(k)) {
    state.selected.delete(k);
  } else {
    state.selected.set(k, item);
  }
  renderContent();
  renderSelectionBar();
}

function syncSearchInput() {
  const inp = document.getElementById("exp-search");
  if (inp && inp.value !== state.query) {
    inp.value = state.query;
  }
  updateSearchClearBtn();
}

function updateSearchClearBtn() {
  const btn = document.getElementById("btn-search-clear");
  if (btn) {
    btn.style.display = state.query ? "inline-flex" : "none";
  }
}

function renderCopyFallback() {
  const host = document.getElementById("exp-copy-fallback");
  if (!host) return;
  if (!state.copyFallbackText) {
    host.innerHTML = "";
    host.style.display = "none";
    return;
  }
  host.style.display = "flex";
  host.innerHTML = `
    <span class="exp-copy-hint">Premi <strong>Ctrl+C</strong> per copiare e <strong>Ctrl+V</strong> in chat:</span>
    <input type="text" id="exp-copy-input" class="exp-copy-input" readonly value="${esc(state.copyFallbackText)}" />
    <button type="button" class="exp-icon-btn" id="btn-copy-dismiss" title="Chiudi">${ICONS.close}</button>
  `;
  const inp = document.getElementById("exp-copy-input");
  if (inp) {
    inp.focus();
    inp.select();
  }
  const dismiss = document.getElementById("btn-copy-dismiss");
  if (dismiss) {
    dismiss.addEventListener("click", () => {
      state.copyFallbackText = "";
      renderCopyFallback();
    });
  }
}

function ensureShell() {
  if (state.shellReady) return;
  const rootEl = document.getElementById("app");
  if (!rootEl) return;

  rootEl.innerHTML = `
    <div class="exp-header">
      <h1 class="exp-title">Esplora Documenti</h1>
      <button type="button" class="exp-btn" id="btn-refresh" title="Aggiorna vista">${ICONS.refresh}<span>Aggiorna</span></button>
    </div>

    <div class="exp-search-row">
      <div class="exp-search-wrap">
        <span class="exp-search-icon" aria-hidden="true">${ICONS.search}</span>
        <input type="text" id="exp-search" class="exp-search-input" placeholder="Cerca documenti per nome o contenuto..." autocomplete="off" />
        <button type="button" id="btn-search-clear" class="exp-search-clear" title="Pulisci ricerca" style="display:none;">${ICONS.close}</button>
      </div>
    </div>

    <div id="exp-copy-fallback" class="exp-copy-fallback" style="display:none;"></div>

    <section class="exp-recent-card" id="exp-recent-section">
      <div class="exp-recent-head">
        <button type="button" class="exp-recent-toggle" id="btn-recent-toggle">
          <span id="recent-chev" class="exp-chev-wrap is-open">${ICONS.chevron}</span>
          <span class="exp-recent-icon">${ICONS.clock}</span>
          <span>Documenti recenti</span>
          <span class="exp-count-pill" id="recent-count">0</span>
        </button>
        <button type="button" class="exp-link-btn" id="btn-recent-all">Mostra tutti</button>
      </div>
      <div id="exp-recent-body" class="exp-recent-body"></div>
    </section>

    <div class="exp-workspace" id="exp-workspace">
      <aside class="exp-tree-pane" id="exp-tree-pane" aria-label="Albero cartelle">
        <div class="exp-pane-title">Cartelle</div>
        <div id="exp-tree-body" class="exp-tree-body"></div>
      </aside>
      <main class="exp-content-pane" id="exp-content-pane">
        <div id="exp-content-header" class="exp-content-header"></div>
        <div id="exp-list-body" class="exp-list"></div>
      </main>
    </div>

    <div id="exp-sel-bar"></div>
  `;

  state.shellReady = true;

  const searchInput = document.getElementById("exp-search");
  if (searchInput) {
    searchInput.addEventListener("input", (e) => {
      clearTimeout(searchTimer);
      const val = e.target.value;
      state.query = val;
      updateSearchClearBtn();
      searchTimer = setTimeout(() => runSearch(val), 250);
    });
    searchInput.addEventListener("keydown", (e) => {
      if (e.key === "Escape" && state.query) {
        clearTimeout(searchTimer);
        state.query = "";
        syncSearchInput();
        if (state.currentDir) loadDir(state.currentDir);
      }
    });
  }

  const clearBtn = document.getElementById("btn-search-clear");
  if (clearBtn) {
    clearBtn.addEventListener("click", () => {
      clearTimeout(searchTimer);
      state.query = "";
      syncSearchInput();
      if (state.currentDir) loadDir(state.currentDir);
      if (searchInput) searchInput.focus();
    });
  }

  const refreshBtn = document.getElementById("btn-refresh");
  if (refreshBtn) {
    refreshBtn.addEventListener("click", async () => {
      state.treeChildren.clear();
      if (state.activeView === "recent") {
        await loadRecentAll();
      } else if (state.activeView === "search" && state.query) {
        await runSearch(state.query);
      } else if (state.currentDir) {
        await Promise.all([loadDir(state.currentDir), refreshRecentStrip()]);
      } else {
        await bootstrapFromServer();
      }
    });
  }

  const recentToggle = document.getElementById("btn-recent-toggle");
  if (recentToggle) {
    recentToggle.addEventListener("click", () => {
      state.recentExpanded = !state.recentExpanded;
      renderRecentSection();
    });
  }

  const recentAllBtn = document.getElementById("btn-recent-all");
  if (recentAllBtn) {
    recentAllBtn.addEventListener("click", () => loadRecentAll());
  }
}

function renderRecentSection() {
  const body = document.getElementById("exp-recent-body");
  const chev = document.getElementById("recent-chev");
  const countEl = document.getElementById("recent-count");
  if (!body) return;

  if (countEl) countEl.textContent = String(state.recent.length);
  if (chev) chev.classList.toggle("is-open", state.recentExpanded);

  if (!state.recentExpanded) {
    body.style.display = "none";
    return;
  }
  body.style.display = "block";

  if (!state.recent.length) {
    body.innerHTML = `<div class="exp-recent-empty">Nessun documento recente trovato.</div>`;
    return;
  }

  const topItems = state.recent.slice(0, 6);
  const attTitle = attachButtonTitle();
  body.innerHTML = `<div class="exp-recent-grid">${topItems
    .map((item, idx) => {
      const meta = [item.parent_label, item.mtime_label].filter(Boolean).join(" · ");
      return `
        <div class="exp-recent-item" draggable="true" data-recent-idx="${idx}">
          <span class="exp-item-icon">${svgFileIcon(item)}</span>
          <div class="exp-recent-info" data-recent-open="${idx}" title="${esc(item.path)}">
            <div class="exp-recent-name">${esc(item.name)}</div>
            <div class="exp-recent-meta">${esc(meta)}</div>
          </div>
          <div class="exp-actions">
            <button type="button" class="exp-icon-btn" data-recent-attach="${idx}" title="${esc(attTitle)}">${ICONS.paperclip}</button>
            ${item.preview_supported ? `<button type="button" class="exp-icon-btn" data-recent-preview="${idx}" title="Apri anteprima">${ICONS.eye}</button>` : ""}
          </div>
        </div>`;
    })
    .join("")}</div>`;

  attachDragHandlers(body, ".exp-recent-item", (el) => topItems[Number(el.getAttribute("data-recent-idx"))]);

  body.querySelectorAll("[data-recent-open]").forEach((el) => {
    el.addEventListener("click", () => {
      const item = topItems[Number(el.getAttribute("data-recent-open"))];
      if (!item) return;
      if (item.preview_supported) openDocumentPreview(item);
      else handleAttachItems([item]);
    });
  });
  body.querySelectorAll("[data-recent-attach]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const item = topItems[Number(btn.getAttribute("data-recent-attach"))];
      if (item) handleAttachItems([item]);
    });
  });
  body.querySelectorAll("[data-recent-preview]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const item = topItems[Number(btn.getAttribute("data-recent-preview"))];
      if (item) openDocumentPreview(item);
    });
  });
}

function renderTreeNodes(nodes, depth) {
  if (!nodes || !nodes.length) return "";
  const curNorm = normPath(state.currentDir);

  return nodes
    .map((node) => {
      const nKey = normPath(node.path);
      const isExpanded = state.expanded.has(nKey);
      const isLoading = state.loadingNodes.has(nKey);
      const isActive = state.activeView === "dir" && curNorm === nKey;
      const children = state.treeChildren.get(nKey);
      const canExpand = node.has_subdirs !== false;
      const padLeft = 8 + depth * 14;

      let chevHtml = `<span class="exp-tree-spacer"></span>`;
      if (canExpand) {
        chevHtml = isLoading
          ? `<span class="exp-tree-chev is-loading">…</span>`
          : `<button type="button" class="exp-tree-chev ${isExpanded ? "is-open" : ""}" data-tree-toggle="${esc(node.path)}" aria-label="Espandi cartella">${ICONS.chevron}</button>`;
      }

      let childHtml = "";
      if (isExpanded && Array.isArray(children) && children.length > 0) {
        childHtml = renderTreeNodes(children, depth + 1);
      }

      const iconSvg = depth === 0 && node.id ? svgRootIcon(node.id, isExpanded) : svgFolder(isExpanded);
      const label = node.label || node.name;
      return `
        <div class="exp-tree-node">
          <div class="exp-tree-row ${isActive ? "active" : ""}" style="padding-left:${padLeft}px">
            ${chevHtml}
            <button type="button" class="exp-tree-label" data-tree-open="${esc(node.path)}" title="${esc(node.path)}">
              <span class="exp-tree-icon">${iconSvg}</span>
              <span class="exp-tree-text">${esc(label)}</span>
            </button>
          </div>
          ${childHtml}
        </div>`;
    })
    .join("");
}

function renderTree() {
  const treeBody = document.getElementById("exp-tree-body");
  if (!treeBody) return;

  if (!state.roots.length) {
    treeBody.innerHTML = `<div class="exp-tree-empty">${state.loading ? "Caricamento..." : "Nessuna cartella"}</div>`;
    return;
  }

  treeBody.innerHTML = renderTreeNodes(state.roots, 0);

  treeBody.querySelectorAll("[data-tree-toggle]").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      toggleTreeNode(btn.getAttribute("data-tree-toggle"));
    });
  });

  treeBody.querySelectorAll("[data-tree-open]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const target = btn.getAttribute("data-tree-open");
      if (target) loadDir(target, { clearSearch: true });
    });
  });
}

function renderContent() {
  const headerEl = document.getElementById("exp-content-header");
  const listEl = document.getElementById("exp-list-body");
  if (!headerEl || !listEl) return;

  if (state.activeView === "search") {
    headerEl.innerHTML = `
      <div class="exp-bar-left">
        <span class="exp-view-title">Risultati per "${esc(state.query)}" (${state.items.length})</span>
      </div>
      <div class="exp-bar-right">
        <button type="button" class="exp-btn exp-btn-xs" id="btn-back-dir">Torna alla cartella</button>
      </div>`;
    const backBtn = document.getElementById("btn-back-dir");
    if (backBtn) {
      backBtn.addEventListener("click", () => {
        state.query = "";
        syncSearchInput();
        if (state.currentDir) loadDir(state.currentDir);
      });
    }
  } else if (state.activeView === "recent") {
    headerEl.innerHTML = `
      <div class="exp-bar-left">
        <span class="exp-view-title">${ICONS.clock}<span>Tutti i documenti recenti (${state.items.length})</span></span>
      </div>
      <div class="exp-bar-right">
        <button type="button" class="exp-btn exp-btn-xs" id="btn-back-dir">Torna alla cartella</button>
      </div>`;
    const backBtn = document.getElementById("btn-back-dir");
    if (backBtn) {
      backBtn.addEventListener("click", () => {
        if (state.currentDir) loadDir(state.currentDir);
      });
    }
  } else {
    const crumbs = state.breadcrumbs
      .slice(-4)
      .map(
        (c, idx, arr) =>
          `<button type="button" class="exp-crumb" data-dir="${esc(c.path)}">${esc(c.label)}</button>${idx < arr.length - 1 ? "<span class=\"exp-crumb-sep\">/</span>" : ""}`
      )
      .join("");
    headerEl.innerHTML = `
      <div class="exp-breadcrumbs">
        ${state.parentDir ? `<button type="button" class="exp-crumb exp-crumb-up" data-dir="${esc(state.parentDir)}" title="Cartella superiore">${ICONS.arrowUp}<span>Su</span></button><span class="exp-crumb-sep">·</span>` : ""}
        ${crumbs}
      </div>
      <div class="exp-bar-right">
        <select id="exp-sort" class="exp-sort-select" aria-label="Ordina per">
          <option value="name" ${state.sortBy === "name" ? "selected" : ""}>Nome</option>
          <option value="mtime" ${state.sortBy === "mtime" ? "selected" : ""}>Data</option>
          <option value="size" ${state.sortBy === "size" ? "selected" : ""}>Dimensione</option>
        </select>
      </div>`;

    headerEl.querySelectorAll("[data-dir]").forEach((btn) => {
      btn.addEventListener("click", () => loadDir(btn.getAttribute("data-dir")));
    });
    const sortSel = document.getElementById("exp-sort");
    if (sortSel) {
      sortSel.addEventListener("change", (e) => {
        state.sortBy = e.target.value;
        if (state.currentDir) loadDir(state.currentDir);
      });
    }
  }

  if (state.loading) {
    listEl.innerHTML = `<div class="exp-empty">Caricamento...</div>`;
    return;
  }
  if (state.error) {
    listEl.innerHTML = `
      <div class="exp-empty exp-error">
        <div>${esc(state.error)}</div>
        <button type="button" class="exp-btn" id="btn-retry" style="margin-top:8px;">Riprova</button>
      </div>`;
    const retryBtn = document.getElementById("btn-retry");
    if (retryBtn) retryBtn.addEventListener("click", () => bootstrapFromServer());
    return;
  }
  if (!state.items.length) {
    listEl.innerHTML = `<div class="exp-empty">Nessun elemento trovato.</div>`;
    return;
  }

  const attTitle = attachButtonTitle();
  listEl.innerHTML = state.items
    .map((item, idx) => {
      const isSel = state.selected.has(normPath(item.path));
      const metaParts = [];
      if (item.parent_label) metaParts.push(item.parent_label);
      if (item.size_label) metaParts.push(item.size_label);
      if (item.mtime_label) metaParts.push(item.mtime_label);
      if (item.snippet) metaParts.push(item.snippet);
      const extPill = !item.is_dir && item.ext_badge
        ? `<span class="exp-ext-pill ${badgeClass(item)}">${esc(item.ext_badge)}</span>`
        : "";
      return `
        <div class="exp-row ${isSel ? "selected" : ""}" draggable="true" data-idx="${idx}">
          <input type="checkbox" class="exp-check" data-check="${idx}" ${isSel ? "checked" : ""} />
          <span class="exp-item-icon">${svgFileIcon(item)}</span>
          <div class="exp-main" data-open="${idx}" title="${esc(item.path)}">
            <div class="exp-name-line">
              <span class="exp-name">${esc(item.name)}</span>
              ${extPill}
            </div>
            <div class="exp-meta">${esc(metaParts.join(" · "))}</div>
          </div>
          <div class="exp-actions">
            <button type="button" class="exp-btn-attach" data-attach="${idx}" title="${esc(attTitle)}">${ICONS.paperclip}<span>Allega</span></button>
            ${item.preview_supported ? `<button type="button" class="exp-icon-btn" data-preview="${idx}" title="Apri in Anteprima">${ICONS.eye}</button>` : ""}
            <button type="button" class="exp-icon-btn" data-reveal="${idx}" title="Mostra in Esplora Risorse">${ICONS.folderOpenExt}</button>
          </div>
        </div>`;
    })
    .join("");

  attachDragHandlers(listEl, ".exp-row", (el) => state.items[Number(el.getAttribute("data-idx"))]);

  listEl.querySelectorAll("[data-check]").forEach((cb) => {
    cb.addEventListener("change", () => {
      const item = state.items[Number(cb.getAttribute("data-check"))];
      if (item) toggleSelect(item);
    });
  });
  listEl.querySelectorAll("[data-open]").forEach((el) => {
    el.addEventListener("click", () => {
      const item = state.items[Number(el.getAttribute("data-open"))];
      if (!item) return;
      if (item.is_dir) loadDir(item.path, { clearSearch: true });
      else if (item.preview_supported) openDocumentPreview(item);
      else toggleSelect(item);
    });
  });
  listEl.querySelectorAll("[data-attach]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const item = state.items[Number(btn.getAttribute("data-attach"))];
      if (item) handleAttachItems([item]);
    });
  });
  listEl.querySelectorAll("[data-preview]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const item = state.items[Number(btn.getAttribute("data-preview"))];
      if (item) openDocumentPreview(item);
    });
  });
  listEl.querySelectorAll("[data-reveal]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const item = state.items[Number(btn.getAttribute("data-reveal"))];
      if (item) callTool("bo_app_reveal_file", { path: item.path });
    });
  });
}

function renderSelectionBar() {
  const host = document.getElementById("exp-sel-bar");
  if (!host) return;
  const selCount = state.selected.size;
  if (!selCount) {
    host.innerHTML = "";
    return;
  }
  host.innerHTML = `
    <div class="exp-selection-bar">
      <span><strong>${selCount}</strong> ${selCount === 1 ? "elemento selezionato" : "elementi selezionati"}</span>
      <div class="exp-actions">
        <button type="button" class="exp-btn exp-btn-sel-primary" id="btn-sel-attach">${ICONS.paperclip}<span>Allega in chat</span></button>
        ${state.canUpdateContext ? `<button type="button" class="exp-btn exp-btn-sel" id="btn-sel-inject">${ICONS.copy}<span>Copia percorsi</span></button>` : ""}
        <button type="button" class="exp-btn exp-btn-sel" id="btn-sel-clear">Deseleziona</button>
      </div>
    </div>`;

  const btnSelAttach = document.getElementById("btn-sel-attach");
  if (btnSelAttach) {
    btnSelAttach.addEventListener("click", () => handleAttachItems(Array.from(state.selected.values())));
  }
  const btnSelInject = document.getElementById("btn-sel-inject");
  if (btnSelInject) {
    btnSelInject.addEventListener("click", () => injectToChat(Array.from(state.selected.values()).map((i) => i.path)));
  }
  const btnSelClear = document.getElementById("btn-sel-clear");
  if (btnSelClear) {
    btnSelClear.addEventListener("click", () => {
      state.selected.clear();
      renderContent();
      renderSelectionBar();
    });
  }
}

function renderAll() {
  ensureShell();
  renderCopyFallback();
  renderRecentSection();
  renderTree();
  renderContent();
  renderSelectionBar();
}

function hydrateFromResult(sc) {
  if (!sc || typeof sc !== "object") return;
  state.hydrated = true;
  if (sc.ok === false) {
    state.error = sc.error || "Impossibile inizializzare Esplora Documenti.";
    state.loading = false;
    renderAll();
    return;
  }
  state.error = sc.error || "";
  if (Array.isArray(sc.roots)) state.roots = sc.roots;
  if (sc.dir) state.currentDir = sc.dir;
  if (typeof sc.parent_dir === "string") state.parentDir = sc.parent_dir;
  if (Array.isArray(sc.breadcrumbs)) state.breadcrumbs = sc.breadcrumbs;
  if (Array.isArray(sc.items)) state.items = sc.items;
  if (Array.isArray(sc.recent)) state.recent = sc.recent;
  if (state.currentDir && Array.isArray(state.items)) {
    cacheDirSubdirs(state.currentDir, state.items);
    state.expanded.add(normPath(state.currentDir));
  }
  state.loading = false;
  renderAll();
}

async function bootstrapFromServer() {
  state.loading = true;
  state.error = "";
  renderAll();
  const [rootsRes, recentRes] = await Promise.all([
    callTool("bo_app_explorer_roots", {}),
    callTool("bo_app_explorer_recent", { limit: 15 }),
  ]);
  if (recentRes.ok && Array.isArray(recentRes.items)) {
    state.recent = recentRes.items;
  }
  if (!rootsRes.ok) {
    state.loading = false;
    state.error = rootsRes.error || "Impossibile caricare le cartelle locali.";
    renderAll();
    return;
  }
  state.roots = rootsRes.roots || [];
  renderRecentSection();
  renderTree();
  if (rootsRes.default_dir) {
    await loadDir(rootsRes.default_dir);
  } else {
    state.loading = false;
    renderAll();
  }
}

app.ontoolresult = (result) => {
  hydrateFromResult(result?.structuredContent);
};

app.onhostcontextchanged = (ctx) => {
  if (ctx?.theme) applyDocumentTheme(ctx.theme);
  if (ctx?.styles?.variables) applyHostStyleVariables(ctx.styles.variables);
};

(async () => {
  ensureShell();
  state.loading = true;
  renderAll();
  await app.connect();
  const ctx = app.getHostContext();
  if (ctx?.theme) applyDocumentTheme(ctx.theme);
  if (ctx?.styles?.variables) applyHostStyleVariables(ctx.styles.variables);
  const caps = app.getHostCapabilities() || {};
  state.canUpdateContext = Boolean(caps.updateModelContext);
  state.canOpenLinks = Boolean(caps.openLinks);
  renderAll();
  if (!state.hydrated && !state.roots.length) {
    await bootstrapFromServer();
  }
})();
