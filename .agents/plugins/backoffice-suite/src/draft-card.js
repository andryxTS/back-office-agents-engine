import {
  App,
  applyDocumentTheme,
  applyHostStyleVariables,
  applyHostFonts,
} from "@modelcontextprotocol/ext-apps";

const app = new App({
  name: "Scheda Bozza",
  version: "1.0.0",
});

const state = {
  viewMode: "loading", // "loading" | "inline_card" | "desk"
  activeTab: "todos", // "todos" | "drafts" | "notifications"
  mobileView: "list", // "list" | "detail"
  loading: false,
  error: "",
  toast: null, // { text, tone }

  hostCaps: {
    canUpdateContext: false,
    canSendMessage: false,
    canOpenLinks: false,
  },

  receivedInitialResult: false,

  // Inline card mode
  inlineDraft: null,
  inlineEmptyReason: "",
  inlineCardArchived: false,

  // Desk mode
  counts: {
    drafts: 0,
    unreadNotifications: 0,
    openTodos: 0,
  },
  drafts: [],
  archivedDrafts: [],
  notifications: [],
  todos: [],

  // Filters
  draftScope: "active", // "active" | "archived"
  draftSearch: "",
  draftStatusFilter: "all", // "all" | "bozza" | "chiarimenti" | "in_attesa" | "inviato"
  notificationFilter: "unread", // "unread" | "all"
  notificationAccountFilter: "all",
  includeArchivedNotifications: false,
  todoFilter: "open", // "open" | "completed"
  availableAccounts: [],

  // Selection & Detail
  selectedDraftId: null,
  selectedDetail: null,
  selectedArchivedDraftId: null,
  selectedArchivedDetail: null,
  detailLoading: false,

  // Editor state for current draft (inline or selected desk detail)
  editorDraftKey: null,
  editorValues: null,
  editorDirty: false,
  editorSaveState: "idle", // "idle" | "dirty" | "saving" | "saved" | "error"
  editorSaveMessage: "",

  // Progressive disclosure toggles
  inlineEditOpen: false,
  alertsExpanded: false,
  extraFieldsOpen: false,

  // Modal & inline confirmation state
  confirmModal: null, // { draft, checked, sending, error }
  confirmDeleteDraftId: null,

  // Busy buttons / attachment feedback
  busyIds: new Set(),
  openedAttachments: new Map(),
};

let eagerSaveTimer = null;
let toastTimer = null;
let searchTimer = null;
let lastContextText = "";

const rootEl = document.getElementById("app");

// ---------------------------------------------------------------------------
// Helpers: parsing, escaping, formatting (Zero-Tech PMI Italian)
// ---------------------------------------------------------------------------

function esc(value) {
  return String(value ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function extractPayload(result) {
  if (!result || typeof result !== "object") return null;
  if (result.structuredContent && typeof result.structuredContent === "object") {
    return result.structuredContent;
  }
  if (Array.isArray(result.content)) {
    for (const part of result.content) {
      if (part && part.type === "text" && typeof part.text === "string") {
        const trimmed = part.text.trim();
        if (trimmed.startsWith("{") || trimmed.startsWith("[")) {
          try {
            const parsed = JSON.parse(trimmed);
            if (parsed && typeof parsed === "object") return parsed;
          } catch {
            // ignore non-structured text
          }
        }
      }
    }
  }
  return null;
}

function extractErrorMessage(result, fallback = "Si è verificato un problema imprevisto. Riprova tra poco.") {
  if (!result) return fallback;
  const payload = extractPayload(result);
  if (payload && typeof payload.error === "string" && payload.error.trim()) {
    return sanitizeUserText(payload.error.trim());
  }
  if (payload && typeof payload.message === "string" && payload.ok === false && payload.message.trim()) {
    return sanitizeUserText(payload.message.trim());
  }
  if (Array.isArray(result.content)) {
    const textPart = result.content.find((p) => p && p.type === "text" && p.text);
    if (textPart) return sanitizeUserText(textPart.text.trim());
  }
  if (result instanceof Error && result.message) {
    return sanitizeUserText(result.message);
  }
  return fallback;
}

function sanitizeUserText(text) {
  if (!text) return "";
  return String(text)
    .replace(/\b[A-Z]{3,5}-[A-Z]{3,5}-\d+\b/g, "Verifica documento")
    .trim();
}

function formatCurrency(val) {
  if (val === null || val === undefined || val === "") return "";
  if (typeof val === "string") {
    if (val.includes("€")) return val;
    const num = Number(val.replace(",", "."));
    if (Number.isFinite(num)) {
      return new Intl.NumberFormat("it-IT", {
        style: "currency",
        currency: "EUR",
      }).format(num);
    }
    return val;
  }
  if (typeof val === "number" && Number.isFinite(val)) {
    return new Intl.NumberFormat("it-IT", {
      style: "currency",
      currency: "EUR",
    }).format(val);
  }
  return String(val);
}

function formatDate(val) {
  if (!val) return "";
  const str = String(val).trim();
  if (!str) return "";
  const parsed = new Date(str);
  if (Number.isNaN(parsed.getTime())) return str;
  const hasTime = /T\d{2}:\d{2}|\d{2}:\d{2}/.test(str);
  try {
    return new Intl.DateTimeFormat("it-IT", {
      day: "2-digit",
      month: "2-digit",
      year: "numeric",
      ...(hasTime ? { hour: "2-digit", minute: "2-digit" } : {}),
    }).format(parsed);
  } catch {
    return str;
  }
}

function normalizeDraft(raw) {
  if (!raw || typeof raw !== "object") return null;
  const kindRaw = String(raw.kind || raw.type || "").toLowerCase();
  const isQuote =
    kindRaw.includes("preventiv") ||
    kindRaw.includes("quote") ||
    kindRaw.includes("proforma") ||
    Boolean(raw.numero && !kindRaw.includes("email") && !kindRaw.includes("pec"));
  const isPec = kindRaw.includes("pec") || Boolean(raw.is_pec || raw.isPec);
  const kind = isQuote ? "preventivo" : isPec ? "pec" : raw.kind || "email";
  const apiKind = isQuote ? "preventivo" : "email";

  const id = String(raw.id || raw.numero || raw.eml_path || raw.path || "");
  const statusRaw = String(raw.status || raw.stato || "bozza").toLowerCase();
  const isArchived = Boolean(
    raw.isArchived ||
      raw.is_archived ||
      statusRaw === "archiviato" ||
      statusRaw === "annullato" ||
      id.toLowerCase().startsWith("arch_eml:")
  );
  let status = "bozza";
  if (isArchived) {
    status = "archiviato";
  } else if (statusRaw.includes("inviat") || statusRaw === "sent") {
    status = "inviato";
  } else if (statusRaw.includes("chiariment") || statusRaw.includes("clarif") || statusRaw === "needs_info") {
    status = "chiarimenti";
  } else if (
    statusRaw.includes("dopo") ||
    statusRaw.includes("attesa") ||
    statusRaw.includes("later") ||
    statusRaw.includes("snooz") ||
    statusRaw.includes("postpon")
  ) {
    status = "in_attesa";
  }

  const rawAttachments = Array.isArray(raw.attachments)
    ? raw.attachments
    : Array.isArray(raw.allegati)
    ? raw.allegati
    : [];
  const attachments = rawAttachments
    .map((att) => {
      if (typeof att === "string") {
        const parts = att.split(/[\\/]/);
        return { name: parts[parts.length - 1] || att, path: att };
      }
      if (att && typeof att === "object") {
        const p = att.path || att.file_path || "";
        const fallbackName = p ? p.split(/[\\/]/).pop() : "Documento";
        return {
          name: att.name || att.label || att.filename || fallbackName,
          path: p,
          left: att.left,
          right: att.right,
          view: att.view,
        };
      }
      return null;
    })
    .filter(Boolean);

  const rawAlerts = Array.isArray(raw.alerts)
    ? raw.alerts
    : Array.isArray(raw.avvisi)
    ? raw.avvisi
    : Array.isArray(raw.warnings)
    ? raw.warnings
    : [];
  const alerts = rawAlerts
    .map((al) => {
      if (typeof al === "string") {
        return { severity: "avviso", title: "", message: sanitizeUserText(al) };
      }
      if (al && typeof al === "object") {
        const sevRaw = String(al.severity || al.level || al.tipo || "info").toLowerCase();
        let severity = "info";
        if (sevRaw.includes("crit") || sevRaw.includes("dang") || sevRaw.includes("err") || sevRaw === "high") {
          severity = "critico";
        } else if (sevRaw.includes("avvis") || sevRaw.includes("warn") || sevRaw === "medium") {
          severity = "avviso";
        }
        return {
          severity,
          title: sanitizeUserText(al.title || al.label || ""),
          message: sanitizeUserText(al.message || al.text || al.description || ""),
        };
      }
      return null;
    })
    .filter((al) => al && (al.title || al.message));

  const rawLines = Array.isArray(raw.righe)
    ? raw.righe
    : Array.isArray(raw.lines)
    ? raw.lines
    : Array.isArray(raw.items)
    ? raw.items
    : [];

  return {
    raw,
    id,
    kind,
    apiKind,
    isQuote,
    isPec,
    account: String(raw.account || "").trim(),
    from_email: String(raw.fromEmail || raw.from_email || "").trim(),
    numero: raw.numero || "",
    eml_path: raw.eml_path || raw.emlPath || "",
    status,
    isArchived,
    client: raw.recipientName || raw.cliente || raw.client || raw.client_name || raw.destinatario_nome || "",
    to: raw.recipientEmail || raw.to || raw.destinatario || raw.recipient || "",
    cc: raw.cc || "",
    subject: raw.subject || raw.oggetto || raw.title || "",
    body_text: raw.bodyText ?? raw.body_text ?? raw.body ?? raw.testo ?? raw.bodyPreview ?? raw.preview ?? "",
    body_preview: raw.bodyPreview ?? raw.preview ?? "",
    hasFullBody: typeof raw.bodyText === "string" || typeof raw.body_text === "string",
    condizioni_pagamento: raw.condizioniPagamento ?? raw.condizioni_pagamento ?? raw.condizioni ?? "",
    validita_fino: raw.validitaFino ?? raw.validita_fino ?? raw.validita ?? "",
    note_documento: raw.noteDocumento ?? raw.note_documento ?? raw.note ?? "",
    totale: raw.totale ?? raw.total ?? raw.totale_ivato ?? raw.importo_totale ?? null,
    imponibile: raw.imponibile ?? raw.subtotal ?? null,
    iva: raw.ivaTotale ?? raw.iva ?? raw.tax ?? null,
    updated_at: raw.updatedAt || raw.updated_at || raw.data || raw.date || raw.created_at || "",
    righe: rawLines,
    alerts,
    attachments,
  };
}

function normalizeNotification(raw) {
  if (!raw || typeof raw !== "object") return null;
  const srcRaw = String(raw.source || raw.sorgente || raw.channel || "").toLowerCase();
  let sourceLabel = typeof raw.sourceLabel === "string" && raw.sourceLabel.trim() ? raw.sourceLabel.trim() : "Aggiornamento";
  if (sourceLabel === "Aggiornamento") {
    if (srcRaw.includes("pec")) sourceLabel = "PEC";
    else if (
      srcRaw.includes("mail") ||
      srcRaw.includes("posta") ||
      srcRaw.startsWith("im")
    ) {
      sourceLabel = "Email";
    } else if (srcRaw.includes("scad") || srcRaw.includes("cal") || srcRaw.includes("prev") || srcRaw.includes("todo")) {
      sourceLabel = "Scadenziario";
    }
  }

  const prioRaw = String(raw.priority || raw.priorita || "media").toLowerCase();
  let priority = "media";
  if (prioRaw.includes("alt") || prioRaw.includes("high") || prioRaw.includes("urg") || prioRaw.includes("crit")) {
    priority = "alta";
  } else if (prioRaw.includes("bas") || prioRaw.includes("low")) {
    priority = "bassa";
  }

  const statusNorm = String(raw.status || "").toLowerCase();
  const isRead =
    typeof raw.isUnread === "boolean"
      ? !raw.isUnread
      : Boolean(
          raw.read ||
            raw.acked ||
            raw.archived ||
            raw.handled ||
            statusNorm === "read" ||
            statusNorm === "handled" ||
            statusNorm === "gestita"
        );

  return {
    raw,
    id: String(raw.id || raw.event_id || ""),
    sourceLabel,
    priority,
    sender: raw.sender || raw.mittente || raw.from || "",
    title: sanitizeUserText(raw.title || raw.subject || raw.oggetto || "Notifica"),
    preview: sanitizeUserText(raw.preview || raw.snippet || raw.summary || raw.message || ""),
    date: raw.createdAt || raw.date || raw.timestamp || raw.created_at || "",
    status: statusNorm,
    statusLabel: sanitizeUserText(raw.statusLabel || (isRead ? "Gestita" : "Da leggere")),
    account: String(raw.account || "").trim(),
    isRead,
  };
}

function normalizeTodo(raw) {
  if (!raw || typeof raw !== "object") return null;
  const prioRaw = String(raw.priority || raw.priorita || "media").toLowerCase();
  let priority = "media";
  if (prioRaw.includes("alt") || prioRaw.includes("high") || prioRaw.includes("urg")) {
    priority = "alta";
  } else if (prioRaw.includes("bas") || prioRaw.includes("low")) {
    priority = "bassa";
  }

  const statusRaw = String(raw.status || raw.stato || "").toLowerCase();
  const isCompleted = Boolean(
    raw.completed ||
      raw.done ||
      statusRaw === "completato" ||
      statusRaw === "completed" ||
      statusRaw === "done" ||
      statusRaw === "chiuso"
  );

  const rawAttachments = Array.isArray(raw.attachments)
    ? raw.attachments
    : Array.isArray(raw.files)
    ? raw.files
    : Array.isArray(raw.allegati)
    ? raw.allegati
    : Array.isArray(raw.linked_files)
    ? raw.linked_files
    : [];
  const attachments = rawAttachments
    .map((att) => {
      if (typeof att === "string") {
        const parts = att.split(/[\\/]/);
        return { name: parts[parts.length - 1] || att, path: att };
      }
      if (att && typeof att === "object") {
        const p = att.path || att.file_path || "";
        return {
          name: att.name || att.label || (p ? p.split(/[\\/]/).pop() : "Documento"),
          path: p,
          left: att.left,
          right: att.right,
          view: att.view,
        };
      }
      return null;
    })
    .filter(Boolean);

  return {
    raw,
    id: String(raw.id || raw.todo_id || ""),
    title: sanitizeUserText(raw.title || raw.titolo || raw.text || "Promemoria"),
    due: raw.due || raw.scadenza || raw.due_date || "",
    priority,
    category: sanitizeUserText(raw.category || raw.categoria || ""),
    notes: sanitizeUserText(raw.notes || raw.note || raw.description || ""),
    isCompleted,
    attachments,
  };
}

function draftStatusMeta(status) {
  switch (status) {
    case "archiviato":
      return { label: "Archiviata", dot: "is-neutral" };
    case "chiarimenti":
      return { label: "In attesa di chiarimenti", dot: "is-warning" };
    case "in_attesa":
      return { label: "Salvato per dopo", dot: "is-neutral" };
    case "inviato":
      return { label: "Inviato", dot: "is-success" };
    default:
      return { label: "Bozza", dot: "is-info" };
  }
}

function draftKindLabel(draft) {
  if (draft.isQuote) return draft.numero ? `Preventivo ${draft.numero}` : "Preventivo";
  if (draft.isPec) return "PEC";
  return "Email";
}

function priorityMeta(priority) {
  if (priority === "alta") return { label: "Alta", dot: "is-danger" };
  if (priority === "bassa") return { label: "Bassa", dot: "is-neutral" };
  return { label: "Media", dot: "is-warning" };
}

function showToast(text, tone = "info") {
  state.toast = { text: sanitizeUserText(text), tone };
  renderToastOnly();
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => {
    state.toast = null;
    renderToastOnly();
  }, 3200);
}

// ---------------------------------------------------------------------------
// Host theme, styles & model context bridge
// ---------------------------------------------------------------------------

function applyHostThemeAndStyles(ctx) {
  if (!ctx || typeof ctx !== "object") return;
  try {
    if (ctx.theme) {
      applyDocumentTheme(ctx.theme);
      document.documentElement.dataset.theme = ctx.theme === "dark" ? "dark" : "light";
    }
    if (ctx.styles?.variables) {
      applyHostStyleVariables(ctx.styles.variables);
    }
    if (ctx.styles?.css?.fonts) {
      applyHostFonts(ctx.styles.css.fonts);
    }
  } catch {
    // Fallback CSS variables remain active
  }
}

function syncModelContext(text) {
  if (!state.hostCaps.canUpdateContext || !text) return;
  const clean = sanitizeUserText(text);
  if (clean === lastContextText) return;
  lastContextText = clean;
  try {
    const res = app.updateModelContext({
      content: [{ type: "text", text: clean }],
    });
    if (res && typeof res.catch === "function") {
      res.catch(() => {});
    }
  } catch {
    // Silent no-op if host rejects context update
  }
}

async function askAssistant(promptText) {
  if (!state.hostCaps.canSendMessage) return;
  if (state.editorDirty) {
    await saveDraftNow();
  }
  try {
    await app.sendMessage({
      role: "user",
      content: [{ type: "text", text: promptText }],
    });
    showToast("Richiesta inviata all'assistente", "info");
  } catch (err) {
    showToast(extractErrorMessage(err, "Impossibile inviare il messaggio all'assistente."), "error");
  }
}

// ---------------------------------------------------------------------------
// Editor state & Eager Save
// ---------------------------------------------------------------------------

function getActiveDraft() {
  if (state.viewMode === "inline_card") return state.inlineDraft;
  if (state.selectedDetail && state.selectedDetail.id === state.selectedDraftId) {
    return state.selectedDetail;
  }
  return state.drafts.find((d) => d.id === state.selectedDraftId) || null;
}

function getSelectedArchivedDraft() {
  if (state.selectedArchivedDetail && state.selectedArchivedDetail.id === state.selectedArchivedDraftId) {
    return state.selectedArchivedDetail;
  }
  return state.archivedDrafts.find((d) => d.id === state.selectedArchivedDraftId) || null;
}

function getCurrentScopeDraft() {
  if (state.viewMode === "inline_card") return state.inlineDraft;
  return state.draftScope === "archived" ? getSelectedArchivedDraft() : getActiveDraft();
}

function initEditorForDraft(draft, force = false) {
  if (!draft) {
    state.editorDraftKey = null;
    state.editorValues = null;
    state.editorDirty = false;
    state.editorSaveState = "idle";
    state.editorSaveMessage = "";
    return;
  }
  const key = `${draft.kind}:${draft.id}:${draft.eml_path}`;
  if (!force && state.editorDraftKey === key && state.editorValues) {
    return;
  }
  clearTimeout(eagerSaveTimer);
  state.editorDraftKey = key;
  state.editorValues = {
    account: draft.account || "",
    to: draft.to || "",
    cc: draft.cc || "",
    subject: draft.subject || "",
    body_text: draft.body_text || "",
    condizioni_pagamento: draft.condizioni_pagamento || "",
    validita_fino: draft.validita_fino || "",
    note_documento: draft.note_documento || "",
  };
  state.editorDirty = false;
  state.editorSaveState = "idle";
  state.editorSaveMessage = "";
  state.inlineEditOpen = false;
  state.alertsExpanded = false;
  state.extraFieldsOpen = false;
}

function updateSaveStatusDom() {
  const el = rootEl.querySelector("[data-save-status]");
  if (!el) return;
  el.className = "save-status";
  if (state.editorSaveState === "saving") {
    el.textContent = "Salvataggio...";
  } else if (state.editorSaveState === "saved") {
    el.classList.add("is-saved");
    el.textContent = "Salvato ✓";
  } else if (state.editorSaveState === "dirty") {
    el.textContent = "Modifiche in corso...";
  } else if (state.editorSaveState === "error") {
    el.classList.add("is-error");
    el.textContent = state.editorSaveMessage || "Errore nel salvataggio";
  } else {
    el.textContent = "";
  }
}

function scheduleEagerSave() {
  state.editorDirty = true;
  state.editorSaveState = "dirty";
  updateSaveStatusDom();
  clearTimeout(eagerSaveTimer);
  eagerSaveTimer = setTimeout(() => {
    saveDraftNow();
  }, 700);
}

async function saveDraftNow() {
  clearTimeout(eagerSaveTimer);
  const draft = getActiveDraft();
  if (!draft || !state.editorValues || !state.editorDirty) return true;
  if (draft.status === "inviato") return true;

  state.editorSaveState = "saving";
  updateSaveStatusDom();

  const args = {
    id: draft.id,
    kind: draft.apiKind || (draft.isQuote ? "preventivo" : "email"),
    ...(draft.numero ? { numero: draft.numero } : {}),
    ...(draft.eml_path ? { eml_path: draft.eml_path } : {}),
    ...(state.editorValues.account ? { account: state.editorValues.account } : {}),
    to: state.editorValues.to,
    cc: state.editorValues.cc,
    subject: state.editorValues.subject,
    body_text: state.editorValues.body_text,
    ...(draft.isQuote
      ? {
          condizioni_pagamento: state.editorValues.condizioni_pagamento,
          validita_fino: state.editorValues.validita_fino,
          note_documento: state.editorValues.note_documento,
        }
      : {}),
  };

  try {
    const res = await app.callServerTool({
      name: "bo_app_save_draft",
      arguments: args,
    });
    const payload = extractPayload(res);
    if (res?.isError || payload?.ok === false) {
      state.editorSaveState = "error";
      state.editorSaveMessage = extractErrorMessage(res, "Salvataggio non riuscito");
      updateSaveStatusDom();
      return false;
    }

    // Apply saved edits into local state without losing input focus
    Object.assign(draft, {
      to: state.editorValues.to,
      cc: state.editorValues.cc,
      subject: state.editorValues.subject,
      body_text: state.editorValues.body_text,
      condizioni_pagamento: state.editorValues.condizioni_pagamento,
      validita_fino: state.editorValues.validita_fino,
      note_documento: state.editorValues.note_documento,
    });
    const savedDraft = payload?.detail || payload?.draft;
    if (savedDraft) {
      const updated = normalizeDraft(savedDraft);
      if (updated) {
        if (state.viewMode === "inline_card") {
          state.inlineDraft = updated;
        } else {
          state.selectedDetail = updated;
          const idx = state.drafts.findIndex((d) => d.id === updated.id);
          if (idx >= 0) state.drafts[idx] = { ...state.drafts[idx], ...updated };
        }
      }
    } else if (state.viewMode === "desk") {
      const idx = state.drafts.findIndex((d) => d.id === draft.id);
      if (idx >= 0) {
        state.drafts[idx].to = draft.to;
        state.drafts[idx].subject = draft.subject;
      }
    }

    state.editorDirty = false;
    state.editorSaveState = "saved";
    state.editorSaveMessage = "";
    updateSaveStatusDom();
    return true;
  } catch (err) {
    state.editorSaveState = "error";
    state.editorSaveMessage = extractErrorMessage(err, "Errore durante il salvataggio");
    updateSaveStatusDom();
    return false;
  }
}

// ---------------------------------------------------------------------------
// Server tool actions
// ---------------------------------------------------------------------------

async function loadDeskData(options = {}) {
  const tab = options.tab || "all";
  const detailId = options.detail_id;
  if (detailId) {
    state.detailLoading = true;
  } else {
    state.loading = true;
  }
  state.error = "";
  render();

  const includeArchived =
    typeof options.include_archived === "boolean"
      ? options.include_archived
      : state.includeArchivedNotifications || state.notificationFilter === "all" || state.todoFilter === "completed";

  const args = {
    tab,
    ...(state.draftSearch.trim() ? { search: state.draftSearch.trim() } : {}),
    ...(state.draftStatusFilter !== "all" ? { status_filter: state.draftStatusFilter } : {}),
    include_archived: includeArchived,
    ...(detailId ? { detail_id: detailId } : {}),
  };

  try {
    const res = await app.callServerTool({
      name: "bo_app_load_desk",
      arguments: args,
    });
    const payload = extractPayload(res);
    if (res?.isError || !payload || payload.ok === false) {
      state.error = extractErrorMessage(res, "Impossibile caricare la scrivania.");
    } else {
      applyDeskPayload(payload, Boolean(detailId));
    }
  } catch (err) {
    state.error = extractErrorMessage(err, "Impossibile caricare i dati della scrivania.");
  } finally {
    state.loading = false;
    state.detailLoading = false;
    render();
  }
}

function applyDeskPayload(payload, isDetailOnly = false) {
  state.viewMode = "desk";
  if (Array.isArray(payload.availableAccounts)) {
    state.availableAccounts = payload.availableAccounts;
  }

  if (payload.counts && typeof payload.counts === "object") {
    state.counts = {
      drafts: Number(payload.counts.drafts ?? state.counts.drafts ?? 0),
      unreadNotifications: Number(payload.counts.unreadNotifications ?? state.counts.unreadNotifications ?? 0),
      openTodos: Number(payload.counts.openTodos ?? state.counts.openTodos ?? 0),
    };
  }

  if (Array.isArray(payload.drafts)) {
    state.drafts = payload.drafts.map(normalizeDraft).filter(Boolean);
    if (!payload.counts) state.counts.drafts = state.drafts.length;
  }
  if (Array.isArray(payload.archived_drafts)) {
    state.archivedDrafts = payload.archived_drafts.map(normalizeDraft).filter(Boolean);
  }
  if (Array.isArray(payload.notifications)) {
    state.notifications = payload.notifications.map(normalizeNotification).filter(Boolean);
  }
  if (Array.isArray(payload.todos)) {
    state.todos = payload.todos.map(normalizeTodo).filter(Boolean);
  }

  if (payload.tab && ["drafts", "notifications", "todos"].includes(payload.tab) && !isDetailOnly) {
    state.activeTab = payload.tab;
  }

  const incomingDetail = payload.detail || payload.selectedDetail;
  if (incomingDetail) {
    const norm = normalizeDraft(incomingDetail);
    if (norm) {
      if (norm.isArchived) {
        state.selectedArchivedDetail = norm;
        state.selectedArchivedDraftId = norm.id;
        const archIdx = state.archivedDrafts.findIndex((d) => d.id === norm.id);
        if (archIdx >= 0) {
          state.archivedDrafts[archIdx] = { ...state.archivedDrafts[archIdx], ...norm };
        }
      } else {
        state.selectedDetail = norm;
        state.selectedDraftId = norm.id;
        initEditorForDraft(norm, true);
        syncModelContext(
          `L'utente sta consultando nella Scrivania Back-Office: ${draftKindLabel(norm)} (${norm.subject || "senza oggetto"}) per ${norm.client || norm.to || "destinatario da definire"}.`
        );
      }
    }
  } else if (payload.selected_id) {
    state.selectedDraftId = String(payload.selected_id);
    const match = state.drafts.find((d) => d.id === state.selectedDraftId);
    if (match) {
      state.selectedDetail = match;
      initEditorForDraft(match, false);
    }
  } else if (state.selectedDraftId && Array.isArray(payload.drafts)) {
    const stillExists = state.drafts.find((d) => d.id === state.selectedDraftId);
    if (!stillExists) {
      const fallback = state.drafts[0] || null;
      state.selectedDraftId = fallback ? fallback.id : null;
      state.selectedDetail = fallback;
      initEditorForDraft(fallback, true);
      if (!fallback && state.draftScope === "active") {
        state.mobileView = "list";
      }
    }
  } else if (!state.selectedDraftId && state.drafts.length > 0 && window.innerWidth >= 700) {
    state.selectedDraftId = state.drafts[0].id;
    state.selectedDetail = state.drafts[0];
    initEditorForDraft(state.drafts[0], false);
  }

  if (Array.isArray(payload.archived_drafts)) {
    if (state.selectedArchivedDraftId) {
      const stillArchived = state.archivedDrafts.find((d) => d.id === state.selectedArchivedDraftId);
      if (!stillArchived) {
        const archFallback = state.archivedDrafts[0] || null;
        state.selectedArchivedDraftId = archFallback ? archFallback.id : null;
        state.selectedArchivedDetail = archFallback;
        if (!archFallback && state.draftScope === "archived") {
          state.mobileView = "list";
        }
      } else if (
        state.selectedArchivedDetail &&
        state.selectedArchivedDetail.id === stillArchived.id &&
        state.selectedArchivedDetail.hasFullBody
      ) {
        state.selectedArchivedDetail = { ...stillArchived, body_text: state.selectedArchivedDetail.body_text, hasFullBody: true };
      } else {
        state.selectedArchivedDetail = stillArchived;
      }
    } else if (state.archivedDrafts.length > 0 && window.innerWidth >= 700) {
      state.selectedArchivedDraftId = state.archivedDrafts[0].id;
      state.selectedArchivedDetail = state.archivedDrafts[0];
    }
  }

  if (
    state.confirmDeleteDraftId &&
    !state.drafts.some((d) => d.id === state.confirmDeleteDraftId) &&
    !state.archivedDrafts.some((d) => d.id === state.confirmDeleteDraftId)
  ) {
    state.confirmDeleteDraftId = null;
  }
}

function applyInitialToolPayload(payload) {
  if (!payload || typeof payload !== "object") return;
  state.receivedInitialResult = true;
  state.error = "";
  state.loading = false;

  if (payload.viewMode === "inline_card" || ("draft" in payload && !("drafts" in payload))) {
    state.viewMode = "inline_card";
    if (Array.isArray(payload.availableAccounts)) {
      state.availableAccounts = payload.availableAccounts;
    }
    state.inlineDraft = normalizeDraft(payload.draft);
    state.inlineEmptyReason = sanitizeUserText(payload.emptyReason || "");
    state.inlineCardArchived = false;
    state.confirmDeleteDraftId = null;
    initEditorForDraft(state.inlineDraft, true);
    if (state.inlineDraft) {
      syncModelContext(
        `L'utente sta rivedendo nella scheda rapida: ${draftKindLabel(state.inlineDraft)} (${state.inlineDraft.subject || "senza oggetto"}) per ${state.inlineDraft.client || state.inlineDraft.to || "destinatario da definire"}.`
      );
    }
    render();
    return;
  }

  applyDeskPayload(payload, false);
  if (payload.selected_id) {
    state.mobileView = "detail";
  }
  render();
}

async function handleSelectDraft(draftId) {
  if (state.editorDirty) {
    await saveDraftNow();
  }
  state.confirmDeleteDraftId = null;
  state.selectedDraftId = draftId;
  state.mobileView = "detail";
  const local = state.drafts.find((d) => d.id === draftId) || null;
  if (local) {
    state.selectedDetail = local;
    initEditorForDraft(local, true);
    syncModelContext(
      `L'utente sta consultando nella Scrivania Back-Office: ${draftKindLabel(local)} (${local.subject || "senza oggetto"}) per ${local.client || local.to || "destinatario da definire"}.`
    );
  }
  render();
  // Fetch full detail from server to ensure complete body, lines, alerts and attachments
  await loadDeskData({ tab: "drafts", detail_id: draftId });
}

async function handleSelectArchivedDraft(draftId) {
  state.confirmDeleteDraftId = null;
  state.selectedArchivedDraftId = draftId;
  state.mobileView = "detail";
  const local = state.archivedDrafts.find((d) => d.id === draftId) || null;
  if (local) {
    state.selectedArchivedDetail = local;
  }
  render();
  await loadDeskData({ tab: "drafts", detail_id: draftId });
}

async function handleSwitchDraftScope(nextScope) {
  if (nextScope !== "active" && nextScope !== "archived") return;
  if (nextScope === state.draftScope) return;
  if (state.editorDirty) {
    await saveDraftNow();
  }
  state.confirmDeleteDraftId = null;
  state.draftScope = nextScope;
  state.mobileView = "list";

  if (nextScope === "archived") {
    const filtered = getFilteredArchivedDrafts();
    let target = getSelectedArchivedDraft();
    if (!target && filtered.length > 0 && window.innerWidth >= 700) {
      target = filtered[0];
      state.selectedArchivedDraftId = target.id;
      state.selectedArchivedDetail = target;
    }
    render();
    if (target && !target.hasFullBody) {
      await loadDeskData({ tab: "drafts", detail_id: target.id });
    }
    return;
  }

  render();
}

async function handleOpenAttachment(att, key) {
  if (!att) return false;
  const args = {};
  if (att.path) args.path = att.path;
  if (att.left) args.left = att.left;
  if (att.right) args.right = att.right;
  if (att.view) args.view = att.view;

  if (!args.path && !(args.left && args.right)) {
    showToast("Documento non disponibile per l'anteprima.", "error");
    return false;
  }

  state.openedAttachments.set(key, "opening");
  render();

  const markAttachmentTempState = (nextStatus, delayMs) => {
    state.openedAttachments.set(key, nextStatus);
    setTimeout(() => {
      if (state.openedAttachments.get(key) === nextStatus) {
        state.openedAttachments.delete(key);
        render();
      }
    }, delayMs);
  };

  try {
    const res = await app.callServerTool({
      name: "bo_app_open_document",
      arguments: args,
    });
    const payload = extractPayload(res) || {};
    if (res?.isError || payload.ok === false || payload.offline === true) {
      state.openedAttachments.delete(key);
      const errFallback =
        payload.offline === true
          ? "Il servizio di anteprima documenti non è al momento raggiungibile. Riprova tra poco."
          : "Impossibile aprire il documento.";
      const errMsg =
        (typeof payload.message === "string" && payload.message.trim()) ||
        (typeof payload.error === "string" && payload.error.trim()) ||
        extractErrorMessage(res, errFallback);
      showToast(errMsg, "error");
      return false;
    }

    if (payload.navigated === true) {
      markAttachmentTempState("opened", 2600);
      showToast("Documento aggiornato nella Finestra di anteprima.", "success");
      return true;
    }

    if (payload.url && state.hostCaps.canOpenLinks) {
      try {
        const linkRes = await app.openLink({ url: payload.url });
        if (!linkRes?.isError) {
          markAttachmentTempState("opened", 2600);
          showToast(
            payload.loadedInBackgroundTab
              ? "Documento aperto in una nuova finestra (pronto anche nella scheda Back-Office Document Suite)."
              : "Documento aperto in una finestra dedicata.",
            "success"
          );
          return true;
        }
      } catch {
        // Fallback informativo onesto sotto: mai fingere che il documento sia aperto
      }
    }

    if (payload.loadedInBackgroundTab) {
      markAttachmentTempState("ready_bg", 3600);
      showToast(
        "Documento caricato nella scheda Back-Office Document Suite in alto: selezionala per visualizzarlo.",
        "info"
      );
    } else {
      state.openedAttachments.delete(key);
      showToast(
        "Apri la scheda Back-Office Document Suite in alto per visualizzare il documento.",
        "info"
      );
    }
    return false;
  } catch (err) {
    state.openedAttachments.delete(key);
    showToast(extractErrorMessage(err, "Impossibile aprire il documento."), "error");
    return false;
  } finally {
    render();
  }
}

async function handleSaveLater(draft) {
  if (!draft) return;
  if (state.editorDirty) {
    await saveDraftNow();
  }
  const busyKey = `later:${draft.id}`;
  state.busyIds.add(busyKey);
  render();

  try {
    const res = await app.callServerTool({
      name: "bo_app_save_later",
      arguments: {
        id: draft.id,
        kind: draft.apiKind || (draft.isQuote ? "preventivo" : "email"),
        ...(draft.numero ? { numero: draft.numero } : {}),
        ...(draft.eml_path ? { eml_path: draft.eml_path } : {}),
        ...(state.editorValues?.note_documento ? { note: state.editorValues.note_documento } : {}),
      },
    });
    const payload = extractPayload(res);
    if (res?.isError || payload?.ok === false) {
      showToast(extractErrorMessage(res, "Operazione non riuscita."), "error");
    } else {
      draft.status = "in_attesa";
      showToast("Salvato per dopo nei tuoi promemoria", "success");
      if (state.viewMode === "desk") {
        await loadDeskData({ tab: "all" });
      }
    }
  } catch (err) {
    showToast(extractErrorMessage(err, "Impossibile salvare per dopo."), "error");
  } finally {
    state.busyIds.delete(busyKey);
    render();
  }
}

function computeNextDraftIdAfterRemoval(removingId) {
  const filtered = getFilteredDrafts();
  const idx = filtered.findIndex((d) => d.id === removingId);
  if (idx === -1) return null;
  if (idx + 1 < filtered.length) return filtered[idx + 1].id;
  if (idx - 1 >= 0) return filtered[idx - 1].id;
  return null;
}

function applyPostDraftRemovalSelection(nextId) {
  const filtered = getFilteredDrafts();
  const nextTarget =
    (nextId && state.drafts.find((d) => d.id === nextId)) ||
    filtered[0] ||
    state.drafts[0] ||
    null;

  if (nextTarget) {
    state.selectedDraftId = nextTarget.id;
    state.selectedDetail = nextTarget;
    initEditorForDraft(nextTarget, true);
    return nextTarget.id;
  }

  state.selectedDraftId = null;
  state.selectedDetail = null;
  state.mobileView = "list";
  initEditorForDraft(null, true);
  return null;
}

async function handleArchiveDraft(draft) {
  if (!draft) return;
  clearTimeout(eagerSaveTimer);
  const busyKey = `archive:${draft.id}`;
  state.busyIds.add(busyKey);
  state.confirmDeleteDraftId = null;
  render();

  const nextId = state.viewMode === "desk" ? computeNextDraftIdAfterRemoval(draft.id) : null;

  try {
    const res = await app.callServerTool({
      name: "bo_app_archive_draft",
      arguments: {
        draft_id: draft.id,
        ...(draft.eml_path ? { eml_path: draft.eml_path } : {}),
      },
    });
    const payload = extractPayload(res);
    if (res?.isError || payload?.ok === false) {
      showToast(extractErrorMessage(res, "Impossibile archiviare la bozza."), "error");
      return;
    }

    if (state.viewMode === "inline_card") {
      state.inlineCardArchived = true;
      state.inlineDraft = null;
      initEditorForDraft(null, true);
      showToast(payload?.message || "Bozza archiviata.", "success");
      return;
    }

    if (payload?.desk && typeof payload.desk === "object") {
      applyDeskPayload(payload.desk, false);
    } else {
      await loadDeskData({ tab: "all" });
    }
    const selectedAfter = applyPostDraftRemovalSelection(nextId);
    showToast(payload?.message || "Bozza archiviata.", "success");
    if (selectedAfter) {
      loadDeskData({ tab: "drafts", detail_id: selectedAfter });
    }
  } catch (err) {
    showToast(extractErrorMessage(err, "Impossibile archiviare la bozza."), "error");
  } finally {
    state.busyIds.delete(busyKey);
    render();
  }
}

function computeNextArchivedDraftIdAfterRemoval(removingId) {
  const filtered = getFilteredArchivedDrafts();
  const idx = filtered.findIndex((d) => d.id === removingId);
  if (idx === -1) return null;
  if (idx + 1 < filtered.length) return filtered[idx + 1].id;
  if (idx - 1 >= 0) return filtered[idx - 1].id;
  return null;
}

function applyPostArchivedRemovalSelection(nextId) {
  const filtered = getFilteredArchivedDrafts();
  const nextTarget =
    (nextId && state.archivedDrafts.find((d) => d.id === nextId)) ||
    filtered[0] ||
    state.archivedDrafts[0] ||
    null;

  if (nextTarget) {
    state.selectedArchivedDraftId = nextTarget.id;
    state.selectedArchivedDetail = nextTarget;
    return nextTarget.id;
  }

  state.selectedArchivedDraftId = null;
  state.selectedArchivedDetail = null;
  state.mobileView = "list";
  return null;
}

async function handleRestoreDraft(draft) {
  if (!draft) return;
  const busyKey = `restore:${draft.id}`;
  state.busyIds.add(busyKey);
  state.confirmDeleteDraftId = null;
  render();

  const nextArchivedId = computeNextArchivedDraftIdAfterRemoval(draft.id);

  try {
    const res = await app.callServerTool({
      name: "bo_app_restore_draft",
      arguments: {
        draft_id: draft.id,
        ...(draft.eml_path ? { eml_path: draft.eml_path } : {}),
      },
    });
    const payload = extractPayload(res);
    if (res?.isError || payload?.ok === false) {
      showToast(extractErrorMessage(res, "Impossibile ripristinare la bozza."), "error");
      return;
    }

    if (payload?.desk && typeof payload.desk === "object") {
      applyDeskPayload(payload.desk, false);
    } else {
      await loadDeskData({ tab: "all" });
    }
    const selectedAfter = applyPostArchivedRemovalSelection(nextArchivedId);
    showToast(payload?.message || "Bozza ripristinata", "success");
    if (selectedAfter) {
      loadDeskData({ tab: "drafts", detail_id: selectedAfter });
    }
  } catch (err) {
    showToast(extractErrorMessage(err, "Impossibile ripristinare la bozza."), "error");
  } finally {
    state.busyIds.delete(busyKey);
    render();
  }
}

async function handleDeleteDraftConfirmed(draft) {
  if (!draft) return;
  clearTimeout(eagerSaveTimer);
  const busyKey = `delete:${draft.id}`;
  state.busyIds.add(busyKey);
  render();

  const wasArchived = Boolean(draft.isArchived || state.draftScope === "archived");
  const nextId = wasArchived
    ? computeNextArchivedDraftIdAfterRemoval(draft.id)
    : computeNextDraftIdAfterRemoval(draft.id);

  try {
    const res = await app.callServerTool({
      name: "bo_app_delete_draft",
      arguments: {
        draft_id: draft.id,
        ...(draft.eml_path ? { eml_path: draft.eml_path } : {}),
        confirmed: true,
        user_confirmed_dialog: true,
      },
    });
    const payload = extractPayload(res);
    if (res?.isError || payload?.ok === false) {
      state.confirmDeleteDraftId = null;
      showToast(extractErrorMessage(res, "Impossibile eliminare la bozza."), "error");
      return;
    }

    state.confirmDeleteDraftId = null;
    if (payload?.desk && typeof payload.desk === "object") {
      applyDeskPayload(payload.desk, false);
    } else {
      await loadDeskData({ tab: "all" });
    }
    const selectedAfter = wasArchived
      ? applyPostArchivedRemovalSelection(nextId)
      : applyPostDraftRemovalSelection(nextId);
    showToast(payload?.message || "Bozza eliminata definitivamente", "success");
    if (selectedAfter) {
      loadDeskData({ tab: "drafts", detail_id: selectedAfter });
    }
  } catch (err) {
    state.confirmDeleteDraftId = null;
    showToast(extractErrorMessage(err, "Impossibile eliminare la bozza."), "error");
  } finally {
    state.busyIds.delete(busyKey);
    render();
  }
}

async function openSendConfirmModal(draft) {
  if (!draft || draft.status === "inviato") return;
  if (state.editorDirty) {
    const saved = await saveDraftNow();
    if (!saved) {
      showToast("Salva prima le modifiche correnti o verifica i campi.", "error");
      return;
    }
  }
  state.confirmModal = {
    draft,
    checked: false,
    sending: false,
    error: "",
  };
  render();
}

async function handleConfirmSend() {
  const modal = state.confirmModal;
  if (!modal || modal.sending || !modal.checked) return;

  const draft = modal.draft;
  const recipient = (state.editorValues?.to ?? draft.to ?? "").trim();
  const subject = (state.editorValues?.subject ?? draft.subject ?? "").trim();

  if (!recipient) {
    modal.error = "Inserisci almeno un destinatario valido prima di procedere con l'invio.";
    render();
    return;
  }

  modal.sending = true;
  modal.error = "";
  render();

  try {
    const selectedAccount = String(state.editorValues?.account ?? draft.account ?? "").trim();
    const res = await app.callServerTool({
      name: "bo_app_send_confirmed",
      arguments: {
        id: draft.id,
        kind: draft.apiKind || (draft.isQuote ? "preventivo" : "email"),
        ...(draft.numero ? { numero: draft.numero } : {}),
        ...(draft.eml_path ? { eml_path: draft.eml_path } : {}),
        ...(selectedAccount ? { account: selectedAccount } : {}),
        confirmed: true,
        user_confirmed_dialog: true,
        confirm_recipient: recipient,
        confirm_subject: subject,
      },
    });
    const payload = extractPayload(res);
    if (res?.isError || payload?.ok === false) {
      modal.sending = false;
      modal.error = extractErrorMessage(res, "Invio non riuscito. Verifica i dati e riprova.");
      render();
      return;
    }

    draft.status = "inviato";
    state.confirmModal = null;
    showToast("Invio completato con successo", "success");

    if (state.viewMode === "desk") {
      await loadDeskData({ tab: "all" });
    } else {
      render();
    }
  } catch (err) {
    modal.sending = false;
    modal.error = extractErrorMessage(err, "Errore durante l'invio. Nessun messaggio è stato spedito.");
    render();
  }
}

async function handleAckNotification(eventId, all = false) {
  const busyKey = all ? "ack:all" : `ack:${eventId}`;
  state.busyIds.add(busyKey);
  render();

  try {
    const numericId = Number(eventId);
    const res = await app.callServerTool({
      name: "bo_app_ack_event",
      arguments: all ? { all: true } : { event_id: Number.isFinite(numericId) ? numericId : eventId },
    });
    const payload = extractPayload(res);
    if (res?.isError || payload?.ok === false) {
      showToast(extractErrorMessage(res, "Impossibile aggiornare la notifica."), "error");
    } else {
      showToast(all ? "Tutte le notifiche segnate come gestite" : "Notifica segnata come gestita", "success");
      await loadDeskData({ tab: "all" });
    }
  } catch (err) {
    showToast(extractErrorMessage(err, "Impossibile aggiornare la notifica."), "error");
  } finally {
    state.busyIds.delete(busyKey);
    render();
  }
}

async function handleCompleteTodo(todoId) {
  const busyKey = `todo:${todoId}`;
  state.busyIds.add(busyKey);
  render();

  try {
    const res = await app.callServerTool({
      name: "bo_app_ack_event",
      arguments: { todo_id: todoId },
    });
    const payload = extractPayload(res);
    if (res?.isError || payload?.ok === false) {
      showToast(extractErrorMessage(res, "Impossibile completare il promemoria."), "error");
    } else {
      showToast("Promemoria segnato come completato", "success");
      await loadDeskData({ tab: "all" });
    }
  } catch (err) {
    showToast(extractErrorMessage(err, "Impossibile completare il promemoria."), "error");
  } finally {
    state.busyIds.delete(busyKey);
    render();
  }
}

// ---------------------------------------------------------------------------
// Rendering
// ---------------------------------------------------------------------------

function renderAttachments(attachments, prefix) {
  if (!attachments || attachments.length === 0) return "";
  return `
    <div class="doc-links">
      ${attachments
        .map((att, idx) => {
          const key = `${prefix}:${idx}`;
          const canOpen = Boolean(att.path || (att.left && att.right));
          if (!canOpen) {
            return `<span class="doc-link" title="Allegato incluso nella bozza">📎 ${esc(att.name)}</span>`;
          }
          const st = state.openedAttachments.get(key);
          const suffix =
            st === "opening"
              ? " · Apertura..."
              : st === "opened"
              ? " · Aperto ✓"
              : st === "ready_bg"
              ? " · Pronto"
              : "";
          return `
            <button
              type="button"
              class="doc-link"
              data-action="open-attachment"
              data-att-prefix="${esc(prefix)}"
              data-att-index="${idx}"
              ${st === "opening" ? "disabled" : ""}
            >
              📎 ${esc(att.name)}${esc(suffix)}
            </button>
          `;
        })
        .join("")}
    </div>
  `;
}

function renderAlertsDisclosure(alerts) {
  if (!alerts || alerts.length === 0) return "";
  const count = alerts.length;
  const hasCritical = alerts.some((a) => a.severity === "critico");
  const dotCls = hasCritical ? "is-danger" : "is-warning";
  const label =
    count === 1 ? "1 avviso da verificare" : `${count} avvisi da verificare`;
  return `
    <div>
      <button
        type="button"
        class="disclosure-btn"
        data-action="toggle-alerts"
        aria-expanded="${state.alertsExpanded ? "true" : "false"}"
      >
        <span class="status-dot ${dotCls}"></span>
        <span>${esc(label)}</span>
        <span class="disclosure-chevron">${state.alertsExpanded ? "▴" : "▾"}</span>
      </button>
      ${
        state.alertsExpanded
          ? `<div class="disclosure-body">
              ${alerts
                .map(
                  (al) => `
                  <div class="alert-note is-${esc(al.severity)}">
                    ${al.title ? `<div class="alert-note-title">${esc(al.title)}</div>` : ""}
                    ${al.message ? `<div>${esc(al.message)}</div>` : ""}
                  </div>
                `
                )
                .join("")}
            </div>`
          : ""
      }
    </div>
  `;
}

function renderQuoteLines(draft) {
  if (!draft.isQuote || !Array.isArray(draft.righe) || draft.righe.length === 0) return "";
  return `
    <div class="field-group">
      <span class="field-label">Voci del preventivo (${draft.righe.length})</span>
      <div class="table-wrap">
        <table class="lines-table">
          <thead>
            <tr>
              <th>Descrizione</th>
              <th class="col-num">Q.tà</th>
              <th class="col-num">Importo</th>
            </tr>
          </thead>
          <tbody>
            ${draft.righe
              .map((row) => {
                const desc = row.nome || row.descrizione || row.description || row.voce || "Voce";
                const qty = row.quantita ?? row.qty ?? row.qta ?? "";
                const amount =
                  row.imponibile_riga ??
                  row.totale ??
                  row.total ??
                  row.importo ??
                  row.prezzo_unitario ??
                  row.unit_price ??
                  "";
                return `
                  <tr>
                    <td>${esc(desc)}</td>
                    <td class="col-num">${esc(qty)}</td>
                    <td class="col-num">${esc(formatCurrency(amount))}</td>
                  </tr>
                `;
              })
              .join("")}
          </tbody>
        </table>
      </div>
    </div>
  `;
}

function hasNonZeroAmount(val) {
  if (val === null || val === undefined || val === "") return false;
  const num = typeof val === "number" ? val : Number(String(val).replace(/[^\d.,-]/g, "").replace(",", "."));
  return Number.isFinite(num) && num > 0;
}

function renderExtraFieldsSection(draft, vals, isSent) {
  const hasQuoteLines = draft.isQuote && Array.isArray(draft.righe) && draft.righe.length > 0;
  return `
    <div>
      <button
        type="button"
        class="disclosure-btn"
        data-action="toggle-extra-fields"
        aria-expanded="${state.extraFieldsOpen ? "true" : "false"}"
      >
        <span>Dettagli aggiuntivi</span>
        <span class="disclosure-chevron">${state.extraFieldsOpen ? "▴" : "▾"}</span>
      </button>
      ${
        state.extraFieldsOpen
          ? `<div class="disclosure-body">
              <div class="field-group">
                <label class="field-label" for="fld-cc">Copia conoscenza (CC)</label>
                <input
                  id="fld-cc"
                  class="field-input"
                  type="text"
                  data-editor-field="cc"
                  value="${esc(vals.cc)}"
                  placeholder="Opzionale"
                  ${isSent ? "disabled" : ""}
                />
              </div>
              ${
                draft.isQuote
                  ? `
                    <div class="field-grid">
                      <div class="field-group">
                        <label class="field-label" for="fld-cond">Condizioni di pagamento</label>
                        <input
                          id="fld-cond"
                          class="field-input"
                          type="text"
                          data-editor-field="condizioni_pagamento"
                          value="${esc(vals.condizioni_pagamento)}"
                          placeholder="Es. Bonifico 30 gg d.f."
                          ${isSent ? "disabled" : ""}
                        />
                      </div>
                      <div class="field-group">
                        <label class="field-label" for="fld-val">Validità offerta</label>
                        <input
                          id="fld-val"
                          class="field-input"
                          type="text"
                          data-editor-field="validita_fino"
                          value="${esc(vals.validita_fino)}"
                          placeholder="Es. 30 giorni"
                          ${isSent ? "disabled" : ""}
                        />
                      </div>
                    </div>
                    <div class="field-group">
                      <label class="field-label" for="fld-note">Note del documento</label>
                      <textarea
                        id="fld-note"
                        class="field-textarea"
                        data-editor-field="note_documento"
                        rows="3"
                        placeholder="Eventuali note aggiuntive..."
                        ${isSent ? "disabled" : ""}
                      >${esc(vals.note_documento)}</textarea>
                    </div>
                    ${hasQuoteLines ? renderQuoteLines(draft) : ""}
                  `
                  : ""
              }
            </div>`
          : ""
      }
    </div>
  `;
}

function renderAccountOptionsHtml(selectedAlias) {
  const accs = Array.isArray(state.availableAccounts) ? state.availableAccounts : [];
  const stdAccs = accs.filter((a) => a.tipo !== "pec");
  const pecAccs = accs.filter((a) => a.tipo === "pec");
  const optHtml = (a) => {
    const tags = [];
    if (a.tipo === "pec") tags.push("PEC");
    if ((a.tipo === "pec" && a.is_default_pec && pecAccs.length > 1) || (a.tipo !== "pec" && a.is_default && stdAccs.length > 1)) {
      tags.push("predefinita");
    }
    const suffix = tags.length ? ` (${tags.join(", ")})` : "";
    const isSel = selectedAlias && a.alias === selectedAlias;
    return `<option value="${esc(a.alias)}" ${isSel ? "selected" : ""}>${esc(a.email)}${esc(suffix)}</option>`;
  };
  if (stdAccs.length > 0 && pecAccs.length > 0) {
    return (
      `<optgroup label="Email ordinarie">${stdAccs.map(optHtml).join("")}</optgroup>` +
      `<optgroup label="Posta Certificata (PEC)">${pecAccs.map(optHtml).join("")}</optgroup>`
    );
  }
  return accs.map(optHtml).join("");
}

function renderAccountSelector(selectedAlias, isDisabled, idSuffix) {
  const accs = Array.isArray(state.availableAccounts) ? state.availableAccounts : [];
  if (accs.length <= 1) return "";
  return `
    <div class="field-group">
      <label class="field-label" for="fld-account-${esc(idSuffix)}">Invia da</label>
      <select
        id="fld-account-${esc(idSuffix)}"
        class="field-input"
        data-editor-field="account"
        ${isDisabled ? "disabled" : ""}
      >
        ${renderAccountOptionsHtml(selectedAlias)}
      </select>
    </div>
  `;
}

function resolveAccountLabel(alias) {
  if (!alias) return "";
  const accs = Array.isArray(state.availableAccounts) ? state.availableAccounts : [];
  const found = accs.find((a) => a.alias === alias);
  return found ? found.email : alias;
}

function renderDraftEditor(draft, isInline) {
  if (isInline && state.inlineCardArchived) {
    return `
      <div class="inline-card">
        <div class="empty-state" style="padding:24px 12px;">
          <div class="empty-title">Bozza archiviata</div>
          <div>La bozza è stata spostata nell'archivio.</div>
        </div>
      </div>
    `;
  }

  if (!draft) {
    return `
      <div class="empty-state">
        <div class="empty-title">Nessuna bozza selezionata</div>
        <div>${esc(state.inlineEmptyReason || "Seleziona una voce dall'elenco per visualizzarla o modificarla.")}</div>
      </div>
    `;
  }

  initEditorForDraft(draft, false);
  const vals = state.editorValues || {};
  const stMeta = draftStatusMeta(draft.status);
  const isSent = draft.status === "inviato";
  const saveBusy = state.busyIds.has(`later:${draft.id}`);
  const archiveBusy = state.busyIds.has(`archive:${draft.id}`);
  const deleteBusy = state.busyIds.has(`delete:${draft.id}`);
  const lifecycleBusy = archiveBusy || deleteBusy;
  const isConfirmingDelete = state.confirmDeleteDraftId === draft.id;
  const showTotal = draft.isQuote && hasNonZeroAmount(draft.totale);
  const totalFormatted = showTotal ? formatCurrency(draft.totale) : "";
  const attPrefix = isInline ? "inline" : `detail-${draft.id}`;
  const saveStatusText =
    state.editorSaveState === "saving"
      ? "Salvataggio..."
      : state.editorSaveState === "saved"
      ? "Salvato ✓"
      : state.editorSaveState === "dirty"
      ? "Modifiche in corso..."
      : state.editorSaveState === "error"
      ? state.editorSaveMessage || "Errore nel salvataggio"
      : "";

  if (isInline) {
    return `
      <div class="inline-card">
        <div class="inline-card-top">
          <span class="status-label">
            <span class="status-dot ${stMeta.dot}"></span>
            <span>${esc(draftKindLabel(draft))} · ${esc(stMeta.label)}</span>
          </span>
          <span class="feed-meta num-tabular">${esc(totalFormatted || formatDate(draft.updated_at))}</span>
        </div>

        <div>
          <h1 class="inline-card-subject">${esc(vals.subject || "(Senza oggetto)")}</h1>
          <div class="inline-card-client">${esc(draft.client || vals.to || "Destinatario da definire")}</div>
          ${
            state.availableAccounts.length > 1 && (draft.from_email || vals.account)
              ? `<div class="feed-meta">Da: ${esc(resolveAccountLabel(vals.account) || draft.from_email)}</div>`
              : ""
          }
        </div>

        ${
          !state.inlineEditOpen && vals.body_text
            ? `<div class="inline-card-preview">${esc(vals.body_text)}</div>`
            : ""
        }

        ${renderAlertsDisclosure(draft.alerts)}
        ${renderAttachments(draft.attachments, attPrefix)}

        ${
          state.inlineEditOpen
            ? `
              <div class="inline-editor-section">
                ${renderAccountSelector(vals.account || draft.account, isSent, "inline")}
                <div class="field-group">
                  <label class="field-label" for="fld-to">Destinatario</label>
                  <input
                    id="fld-to"
                    class="field-input"
                    type="text"
                    data-editor-field="to"
                    value="${esc(vals.to)}"
                    placeholder="nome@azienda.it"
                    ${isSent ? "disabled" : ""}
                  />
                </div>
                <div class="field-group">
                  <label class="field-label" for="fld-subject">Oggetto</label>
                  <input
                    id="fld-subject"
                    class="field-input"
                    type="text"
                    data-editor-field="subject"
                    value="${esc(vals.subject)}"
                    placeholder="Oggetto del messaggio"
                    ${isSent ? "disabled" : ""}
                  />
                </div>
                <div class="field-group">
                  <label class="field-label" for="fld-body">Messaggio</label>
                  <textarea
                    id="fld-body"
                    class="field-textarea"
                    data-editor-field="body_text"
                    rows="5"
                    placeholder="Scrivi o modifica il testo..."
                    ${isSent ? "disabled" : ""}
                  >${esc(vals.body_text)}</textarea>
                </div>
                ${renderExtraFieldsSection(draft, vals, isSent)}
              </div>
            `
            : ""
        }

        <div class="actions-row">
          ${
            !isSent
              ? `<button type="button" class="btn btn-primary" data-action="open-send-modal">Invia…</button>`
              : `<span class="status-label"><span class="status-dot is-success"></span>Già inviato</span>`
          }
          ${
            !isSent
              ? `<button type="button" class="btn btn-secondary" data-action="toggle-inline-edit">${
                  state.inlineEditOpen ? "Chiudi modifica" : "Modifica"
                }</button>`
              : ""
          }
          ${
            !isSent
              ? `<button type="button" class="btn btn-ghost" data-action="save-later" ${
                  saveBusy || lifecycleBusy ? "disabled" : ""
                }>${saveBusy ? "Salvataggio..." : "Salva per dopo"}</button>`
              : ""
          }
          <button type="button" class="btn btn-ghost btn-sm" data-action="archive-draft" ${
            lifecycleBusy ? "disabled" : ""
          }>${archiveBusy ? "Archiviazione..." : "Archivia"}</button>
          ${
            state.hostCaps.canSendMessage
              ? `<button type="button" class="btn btn-ghost" data-action="ask-draft" ${
                  lifecycleBusy ? "disabled" : ""
                }>Assistente</button>`
              : ""
          }
        </div>
        ${
          saveStatusText
            ? `<div class="save-status ${
                state.editorSaveState === "saved"
                  ? "is-saved"
                  : state.editorSaveState === "error"
                  ? "is-error"
                  : ""
              }" data-save-status>${esc(saveStatusText)}</div>`
            : `<span class="save-status" data-save-status></span>`
        }
      </div>
    `;
  }

  return `
    <div class="detail-canvas">
      <div class="detail-topbar">
        <div class="detail-meta-cluster">
          <span class="detail-kind">${esc(draftKindLabel(draft))}</span>
          <span class="status-label">
            <span class="status-dot ${stMeta.dot}"></span>
            <span>${esc(stMeta.label)}</span>
          </span>
          <span class="save-status ${
            state.editorSaveState === "saved" ? "is-saved" : state.editorSaveState === "error" ? "is-error" : ""
          }" data-save-status>${esc(saveStatusText)}</span>
        </div>

        <div class="actions-row">
          ${
            isConfirmingDelete
              ? `
                <div class="inline-confirm-bar" role="group" aria-label="Conferma eliminazione definitiva">
                  <span class="inline-confirm-label">Elimina definitivamente?</span>
                  <button
                    type="button"
                    class="btn btn-danger btn-sm"
                    data-action="confirm-delete-draft"
                    ${deleteBusy ? "disabled" : ""}
                  >${deleteBusy ? "Eliminazione..." : "Conferma"}</button>
                  <button
                    type="button"
                    class="btn btn-ghost btn-sm"
                    data-action="cancel-delete-draft"
                    ${deleteBusy ? "disabled" : ""}
                  >Annulla</button>
                </div>
              `
              : `
                <button type="button" class="btn btn-ghost btn-sm" data-action="archive-draft" ${
                  lifecycleBusy ? "disabled" : ""
                }>${archiveBusy ? "Archiviazione..." : "Archivia"}</button>
                ${
                  !isSent
                    ? `<button type="button" class="btn btn-ghost btn-sm btn-danger-ghost" data-action="request-delete-draft" ${
                        lifecycleBusy ? "disabled" : ""
                      }>Elimina</button>`
                    : ""
                }
                ${
                  !isSent
                    ? `<button type="button" class="btn btn-ghost btn-sm" data-action="save-later" ${
                        saveBusy || lifecycleBusy ? "disabled" : ""
                      }>${saveBusy ? "Salvataggio..." : "Salva per dopo"}</button>`
                    : ""
                }
                ${
                  state.hostCaps.canSendMessage
                    ? `<button type="button" class="btn btn-secondary btn-sm" data-action="ask-draft" ${
                        lifecycleBusy ? "disabled" : ""
                      }>Chiedi all'assistente</button>`
                    : ""
                }
                ${
                  !isSent
                    ? `<button type="button" class="btn btn-primary btn-sm" data-action="open-send-modal" ${
                        lifecycleBusy ? "disabled" : ""
                      }>Invia…</button>`
                    : `<span class="status-label"><span class="status-dot is-success"></span>Già inviato</span>`
                }
              `
          }
        </div>
      </div>

      <div class="detail-header-info">
        <div class="detail-client-row">
          <span class="detail-client-name">${esc(draft.client || vals.to || "Destinatario da definire")}</span>
          ${totalFormatted ? `<span class="detail-total">${esc(totalFormatted)}</span>` : ""}
        </div>
        ${
          draft.updated_at
            ? `<div class="detail-subline num-tabular">${esc(formatDate(draft.updated_at))}${
                draft.isQuote && draft.validita_fino ? ` · Validità ${esc(formatDate(draft.validita_fino))}` : ""
              }</div>`
            : ""
        }
      </div>

      ${renderAlertsDisclosure(draft.alerts)}
      ${renderAttachments(draft.attachments, attPrefix)}

      ${renderAccountSelector(vals.account || draft.account, isSent, "detail")}
      <div class="field-group">
        <label class="field-label" for="fld-to">Destinatario</label>
        <input
          id="fld-to"
          class="field-input"
          type="text"
          data-editor-field="to"
          value="${esc(vals.to)}"
          placeholder="nome@azienda.it"
          ${isSent ? "disabled" : ""}
        />
      </div>

      <div class="field-group">
        <label class="field-label" for="fld-subject">Oggetto</label>
        <input
          id="fld-subject"
          class="field-input"
          type="text"
          data-editor-field="subject"
          value="${esc(vals.subject)}"
          placeholder="Oggetto del messaggio"
          ${isSent ? "disabled" : ""}
        />
      </div>

      <div class="field-group">
        <label class="field-label" for="fld-body">Messaggio</label>
        <textarea
          id="fld-body"
          class="field-textarea"
          data-editor-field="body_text"
          rows="8"
          placeholder="Scrivi o modifica il testo..."
          ${isSent ? "disabled" : ""}
        >${esc(vals.body_text)}</textarea>
      </div>

      ${renderExtraFieldsSection(draft, vals, isSent)}
    </div>
  `;
}

function getFilteredDrafts() {
  const q = state.draftSearch.trim().toLowerCase();
  return state.drafts.filter((d) => {
    if (state.draftStatusFilter !== "all" && d.status !== state.draftStatusFilter) {
      return false;
    }
    if (!q) return true;
    const hay = `${d.subject} ${d.client} ${d.to} ${d.numero} ${d.body_text}`.toLowerCase();
    return hay.includes(q);
  });
}

function getFilteredArchivedDrafts() {
  const q = state.draftSearch.trim().toLowerCase();
  return state.archivedDrafts.filter((d) => {
    if (!q) return true;
    const hay = `${d.subject} ${d.client} ${d.to} ${d.numero} ${d.body_text}`.toLowerCase();
    return hay.includes(q);
  });
}

function renderArchivedDraftDetail(draft) {
  if (!draft) {
    return `
      <div class="empty-state">
        <div class="empty-title">${
          state.archivedDrafts.length === 0 ? "Nessuna bozza archiviata" : "Nessuna bozza selezionata"
        }</div>
        <div>${
          state.archivedDrafts.length === 0
            ? "Le bozze spostate nell'archivio compariranno qui."
            : "Seleziona una bozza archiviata dall'elenco per visualizzarla."
        }</div>
      </div>
    `;
  }

  const restoreBusy = state.busyIds.has(`restore:${draft.id}`);
  const deleteBusy = state.busyIds.has(`delete:${draft.id}`);
  const lifecycleBusy = restoreBusy || deleteBusy;
  const isConfirmingDelete = state.confirmDeleteDraftId === draft.id;
  const showTotal = draft.isQuote && hasNonZeroAmount(draft.totale);
  const totalFormatted = showTotal ? formatCurrency(draft.totale) : "";
  const attPrefix = `detail-${draft.id}`;
  const bodyContent = draft.body_text || draft.body_preview || "";

  return `
    <div class="detail-canvas">
      <div class="detail-topbar">
        <div class="detail-meta-cluster">
          <span class="detail-kind">${esc(draftKindLabel(draft))}</span>
          <span class="status-label">
            <span class="status-dot is-neutral"></span>
            <span>Archiviata</span>
          </span>
        </div>

        <div class="actions-row">
          ${
            isConfirmingDelete
              ? `
                <div class="inline-confirm-bar" role="group" aria-label="Conferma eliminazione definitiva">
                  <span class="inline-confirm-label">Elimina definitivamente?</span>
                  <button
                    type="button"
                    class="btn btn-danger btn-sm"
                    data-action="confirm-delete-draft"
                    ${deleteBusy ? "disabled" : ""}
                  >${deleteBusy ? "Eliminazione..." : "Conferma"}</button>
                  <button
                    type="button"
                    class="btn btn-ghost btn-sm"
                    data-action="cancel-delete-draft"
                    ${deleteBusy ? "disabled" : ""}
                  >Annulla</button>
                </div>
              `
              : `
                <button type="button" class="btn btn-secondary btn-sm" data-action="restore-draft" ${
                  lifecycleBusy ? "disabled" : ""
                }>${restoreBusy ? "Ripristino..." : "Ripristina"}</button>
                <button type="button" class="btn btn-ghost btn-sm btn-danger-ghost" data-action="request-delete-draft" ${
                  lifecycleBusy ? "disabled" : ""
                }>Elimina</button>
              `
          }
        </div>
      </div>

      <div class="detail-header-info">
        <div class="detail-client-row">
          <span class="detail-client-name">${esc(draft.client || draft.to || "Destinatario non indicato")}</span>
          ${totalFormatted ? `<span class="detail-total">${esc(totalFormatted)}</span>` : ""}
        </div>
        ${
          draft.updated_at
            ? `<div class="detail-subline num-tabular">${esc(formatDate(draft.updated_at))}${
                draft.isQuote && draft.validita_fino ? ` · Validità ${esc(formatDate(draft.validita_fino))}` : ""
              }</div>`
            : ""
        }
      </div>

      ${renderAttachments(draft.attachments, attPrefix)}

      <div class="readonly-section">
        <div class="readonly-field">
          <span class="field-label">Destinatario</span>
          <div class="readonly-value">${esc(draft.to || draft.client || "Non indicato")}</div>
        </div>
        ${
          draft.cc
            ? `
              <div class="readonly-field">
                <span class="field-label">Copia conoscenza (CC)</span>
                <div class="readonly-value">${esc(draft.cc)}</div>
              </div>
            `
            : ""
        }
        <div class="readonly-field">
          <span class="field-label">Oggetto</span>
          <div class="readonly-value is-strong">${esc(draft.subject || "(Senza oggetto)")}</div>
        </div>
        <div class="readonly-field">
          <span class="field-label">Messaggio</span>
          <div class="readonly-body">${esc(bodyContent || "(Nessun testo)")}</div>
        </div>
        ${
          draft.isQuote && (draft.condizioni_pagamento || draft.validita_fino || draft.note_documento)
            ? `
              <div class="readonly-quote-meta">
                ${
                  draft.condizioni_pagamento
                    ? `<div class="readonly-field">
                        <span class="field-label">Condizioni di pagamento</span>
                        <div class="readonly-value">${esc(draft.condizioni_pagamento)}</div>
                      </div>`
                    : ""
                }
                ${
                  draft.validita_fino
                    ? `<div class="readonly-field">
                        <span class="field-label">Validità offerta</span>
                        <div class="readonly-value">${esc(draft.validita_fino)}</div>
                      </div>`
                    : ""
                }
                ${
                  draft.note_documento
                    ? `<div class="readonly-field">
                        <span class="field-label">Note del documento</span>
                        <div class="readonly-body">${esc(draft.note_documento)}</div>
                      </div>`
                    : ""
                }
              </div>
            `
            : ""
        }
        ${renderQuoteLines(draft)}
      </div>
    </div>
  `;
}

function renderDraftsTab() {
  const isArchivedScope = state.draftScope === "archived";
  const filtered = isArchivedScope ? getFilteredArchivedDrafts() : getFilteredDrafts();
  const statusFilters = [
    { key: "all", label: "Tutti" },
    { key: "bozza", label: "Bozze" },
    { key: "chiarimenti", label: "Chiarimenti" },
    { key: "in_attesa", label: "In attesa" },
    { key: "inviato", label: "Inviati" },
  ];

  const activeDraft = isArchivedScope ? getSelectedArchivedDraft() : getActiveDraft();

  return `
    <div class="master-detail" data-mobile-view="${esc(state.mobileView)}">
      <section class="list-pane" aria-label="${isArchivedScope ? "Elenco bozze archiviate" : "Elenco bozze e preventivi"}">
        <div class="list-controls">
          <div class="list-search-row">
            <input
              type="search"
              class="search-input"
              data-action="draft-search"
              value="${esc(state.draftSearch)}"
              placeholder="Cerca..."
              aria-label="${isArchivedScope ? "Cerca bozze archiviate" : "Cerca bozze e preventivi"}"
            />
            <div class="draft-scope-switch" role="tablist" aria-label="Ambito bozze">
              <button
                type="button"
                role="tab"
                class="draft-scope-btn ${!isArchivedScope ? "is-active" : ""}"
                aria-selected="${!isArchivedScope}"
                data-action="switch-draft-scope"
                data-scope="active"
              >Attive</button>
              <span class="draft-scope-sep" aria-hidden="true">·</span>
              <button
                type="button"
                role="tab"
                class="draft-scope-btn ${isArchivedScope ? "is-active" : ""}"
                aria-selected="${isArchivedScope}"
                data-action="switch-draft-scope"
                data-scope="archived"
              >Archiviate</button>
            </div>
          </div>
          ${
            !isArchivedScope
              ? `
                <div class="filter-bar" role="group" aria-label="Filtra per stato">
                  ${statusFilters
                    .map(
                      (f) => `
                      <button
                        type="button"
                        class="filter-chip ${state.draftStatusFilter === f.key ? "is-active" : ""}"
                        data-action="draft-status-filter"
                        data-status="${f.key}"
                      >${esc(f.label)}</button>
                    `
                    )
                    .join("")}
                </div>
              `
              : ""
          }
        </div>

        ${
          filtered.length === 0
            ? `
              <div class="empty-state">
                <div class="empty-title">${isArchivedScope ? "Nessuna bozza archiviata" : "Nessun elemento"}</div>
                <div>${
                  isArchivedScope
                    ? state.draftSearch.trim()
                      ? "Nessuna bozza archiviata corrisponde alla ricerca."
                      : "Le bozze archiviate compariranno qui."
                    : "Nessuna bozza corrisponde ai filtri attuali."
                }</div>
              </div>
            `
            : `<div class="inbox-list">
                ${filtered
                  .map((d) => {
                    const stMeta = draftStatusMeta(isArchivedScope ? "archiviato" : d.status);
                    const isSelected = isArchivedScope
                      ? d.id === state.selectedArchivedDraftId
                      : d.id === state.selectedDraftId;
                    const showAmt = hasNonZeroAmount(d.totale);
                    return `
                      <button
                        type="button"
                        class="inbox-row ${isSelected ? "is-selected" : ""}"
                        data-action="${isArchivedScope ? "select-archived-draft" : "select-draft"}"
                        data-draft-id="${esc(d.id)}"
                      >
                        <div class="inbox-row-top">
                          <span class="inbox-client">${esc(d.client || d.to || "Destinatario da definire")}</span>
                          ${showAmt ? `<span class="inbox-amount">${esc(formatCurrency(d.totale))}</span>` : ""}
                        </div>
                        <div class="inbox-subject">${esc(d.subject || "(Senza oggetto)")}</div>
                        <div class="inbox-meta">
                          <span>${esc(draftKindLabel(d))}</span>
                          <span class="status-label">
                            <span class="status-dot ${stMeta.dot}"></span>
                            <span>${esc(stMeta.label)}</span>
                          </span>
                        </div>
                      </button>
                    `;
                  })
                  .join("")}
              </div>`
        }
      </section>

      <section class="detail-pane" aria-label="${isArchivedScope ? "Dettaglio bozza archiviata" : "Dettaglio bozza selezionata"}">
        <div class="mobile-back-row">
          <button type="button" class="btn btn-ghost btn-sm" data-action="back-to-list">
            ← Elenco
          </button>
        </div>
        ${
          state.detailLoading && !activeDraft
            ? `<div class="empty-state"><div class="empty-title">Caricamento...</div></div>`
            : isArchivedScope
            ? renderArchivedDraftDetail(activeDraft)
            : renderDraftEditor(activeDraft, false)
        }
      </section>
    </div>
  `;
}

function renderNotificationsTab() {
  const hasMultiAcc = Array.isArray(state.availableAccounts) && state.availableAccounts.length > 1;
  const items = state.notifications.filter((n) => {
    if (state.notificationFilter === "unread" && !state.includeArchivedNotifications) {
      if (n.isRead) return false;
    }
    if (hasMultiAcc && state.notificationAccountFilter !== "all") {
      if ((n.account || "") !== state.notificationAccountFilter) return false;
    }
    return true;
  });

  const ackAllBusy = state.busyIds.has("ack:all");
  const hasUnread = state.notifications.some((n) => !n.isRead) || state.counts.unreadNotifications > 0;

  return `
    <div class="desk-scroll">
      <div class="centered-list">
        <div class="list-toolbar">
          <div class="filter-bar">
            <button
              type="button"
              class="filter-chip ${state.notificationFilter === "unread" ? "is-active" : ""}"
              data-action="notif-filter"
              data-filter="unread"
            >Da leggere</button>
            <button
              type="button"
              class="filter-chip ${state.notificationFilter === "all" ? "is-active" : ""}"
              data-action="notif-filter"
              data-filter="all"
            >Tutte</button>
            <button
              type="button"
              class="filter-chip ${state.includeArchivedNotifications ? "is-active" : ""}"
              data-action="toggle-archived"
            >${state.includeArchivedNotifications ? "Nascondi archiviate" : "Archiviate"}</button>
            ${
              hasMultiAcc
                ? `<select class="select-inline" data-action="notif-account-filter" aria-label="Filtra per casella">
                    <option value="all" ${state.notificationAccountFilter === "all" ? "selected" : ""}>Tutte le caselle</option>
                    ${renderAccountOptionsHtml(state.notificationAccountFilter === "all" ? "" : state.notificationAccountFilter)}
                  </select>`
                : ""
            }
          </div>
          ${
            hasUnread
              ? `<button
                  type="button"
                  class="btn btn-ghost btn-sm"
                  data-action="ack-all-notifications"
                  ${ackAllBusy ? "disabled" : ""}
                >${ackAllBusy ? "Aggiornamento..." : "Segna tutte gestite"}</button>`
              : ""
          }
        </div>

        ${
          items.length === 0
            ? `
              <div class="empty-state">
                <div class="empty-title">Tutto aggiornato</div>
                <div>Nessuna notifica da gestire.</div>
              </div>
            `
            : items
                .map((n) => {
                  const pMeta = priorityMeta(n.priority);
                  const busy = state.busyIds.has(`ack:${n.id}`);
                  return `
                    <article class="feed-row" data-notif-id="${esc(n.id)}">
                      <div class="feed-row-head">
                        <span class="status-label">
                          <span class="status-dot ${pMeta.dot}"></span>
                          <span>${esc(n.sourceLabel)}${n.sender ? ` · ${esc(n.sender)}` : ""}</span>
                        </span>
                        <span class="feed-meta num-tabular">${esc(formatDate(n.date))}</span>
                      </div>
                      <div class="feed-title">${esc(n.title)}</div>
                      ${n.preview ? `<div class="feed-snippet">${esc(n.preview)}</div>` : ""}
                      <div class="actions-row">
                        ${
                          !n.isRead || n.status === "triage"
                            ? `<button
                                type="button"
                                class="btn btn-ghost btn-sm"
                                data-action="ack-notification"
                                data-notif-id="${esc(n.id)}"
                                ${busy ? "disabled" : ""}
                              >${busy ? "Salvataggio..." : "Segna gestita"}</button>`
                            : ""
                        }
                        ${
                          state.hostCaps.canSendMessage
                            ? `<button
                                type="button"
                                class="btn btn-secondary btn-sm"
                                data-action="ask-notification"
                                data-notif-id="${esc(n.id)}"
                              >Prepara risposta</button>`
                            : ""
                        }
                      </div>
                    </article>
                  `;
                })
                .join("")
        }
      </div>
    </div>
  `;
}

function renderTodosTab() {
  const items = state.todos.filter((t) =>
    state.todoFilter === "completed" ? t.isCompleted : !t.isCompleted
  );

  return `
    <div class="desk-scroll">
      <div class="centered-list">
        <div class="filter-bar">
          <button
            type="button"
            class="filter-chip ${state.todoFilter === "open" ? "is-active" : ""}"
            data-action="todo-filter"
            data-filter="open"
          >Aperti</button>
          <button
            type="button"
            class="filter-chip ${state.todoFilter === "completed" ? "is-active" : ""}"
            data-action="todo-filter"
            data-filter="completed"
          >Completati</button>
        </div>

        ${
          items.length === 0
            ? `
              <div class="empty-state">
                <div class="empty-title">${
                  state.todoFilter === "open" ? "Nessun promemoria aperto" : "Nessun promemoria completato"
                }</div>
                <div>${
                  state.todoFilter === "open"
                    ? "Non ci sono attività in sospeso."
                    : "I promemoria completati compariranno qui."
                }</div>
              </div>
            `
            : items
                .map((t) => {
                  const pMeta = priorityMeta(t.priority);
                  const busy = state.busyIds.has(`todo:${t.id}`);
                  return `
                    <article class="feed-row" data-todo-id="${esc(t.id)}">
                      <div class="feed-row-head">
                        <span class="status-label">
                          <span class="status-dot ${t.isCompleted ? "is-success" : pMeta.dot}"></span>
                          <span>${esc(t.category || (t.isCompleted ? "Completato" : `Priorità ${pMeta.label.toLowerCase()}`))}</span>
                        </span>
                        ${
                          t.due
                            ? `<span class="feed-meta num-tabular">Scadenza ${esc(formatDate(t.due))}</span>`
                            : ""
                        }
                      </div>
                      <div class="feed-title">${esc(t.title)}</div>
                      ${t.notes ? `<div class="feed-meta">${esc(t.notes)}</div>` : ""}
                      ${renderAttachments(t.attachments, `todo-${t.id}`)}
                      <div class="actions-row">
                        ${
                          !t.isCompleted
                            ? `<button
                                type="button"
                                class="btn btn-secondary btn-sm"
                                data-action="complete-todo"
                                data-todo-id="${esc(t.id)}"
                                ${busy ? "disabled" : ""}
                              >${busy ? "Aggiornamento..." : "Segna completato"}</button>`
                            : ""
                        }
                        ${
                          state.hostCaps.canSendMessage
                            ? `<button
                                type="button"
                                class="btn btn-ghost btn-sm"
                                data-action="ask-todo"
                                data-todo-id="${esc(t.id)}"
                              >Chiedi all'assistente</button>`
                            : ""
                        }
                      </div>
                    </article>
                  `;
                })
                .join("")
        }
      </div>
    </div>
  `;
}

function renderConfirmModal() {
  const modal = state.confirmModal;
  if (!modal) return "";
  const draft = modal.draft;
  const recipient = (state.editorValues?.to ?? draft.to ?? "").trim();
  const cc = (state.editorValues?.cc ?? draft.cc ?? "").trim();
  const subject = (state.editorValues?.subject ?? draft.subject ?? "").trim();
  const total = formatCurrency(draft.totale);
  const attachNames = draft.attachments.map((a) => a.name).join(", ");

  return `
    <div class="modal-backdrop" role="dialog" aria-modal="true" aria-labelledby="confirm-modal-title">
      <div class="modal-dialog">
        <h2 id="confirm-modal-title" class="modal-title">Conferma prima dell'invio</h2>
        <div class="item-meta">Controlla il riepilogo qui sotto. L'invio partirà solo dopo la tua conferma esplicita.</div>

        <div class="modal-summary">
          ${
            Array.isArray(state.availableAccounts) && state.availableAccounts.length > 1
              ? `
                <div class="summary-row">
                  <span class="summary-key">Invia da</span>
                  <select class="select-inline" data-action="modal-select-account" ${modal.sending ? "disabled" : ""}>
                    ${renderAccountOptionsHtml(state.editorValues?.account ?? draft.account ?? "")}
                  </select>
                </div>
              `
              : ""
          }
          <div class="summary-row">
            <span class="summary-key">Destinatario</span>
            <strong>${esc(recipient || "Mancante")}</strong>
          </div>
          ${
            cc
              ? `
                <div class="summary-row">
                  <span class="summary-key">In copia (CC)</span>
                  <span>${esc(cc)}</span>
                </div>
              `
              : ""
          }
          <div class="summary-row">
            <span class="summary-key">Oggetto</span>
            <strong>${esc(subject || "(Senza oggetto)")}</strong>
          </div>
          <div class="summary-row">
            <span class="summary-key">Allegati</span>
            <span>${esc(attachNames || "Nessun allegato")}</span>
          </div>
          ${
            draft.isQuote && total
              ? `
                <div class="summary-row">
                  <span class="summary-key">Importo totale</span>
                  <strong>${esc(total)}</strong>
                </div>
              `
              : ""
          }
        </div>

        ${
          modal.error
            ? `<div class="alert-banner is-critico">${esc(modal.error)}</div>`
            : ""
        }

        <label class="confirm-check">
          <input
            type="checkbox"
            data-action="toggle-confirm-check"
            ${modal.checked ? "checked" : ""}
            ${modal.sending ? "disabled" : ""}
          />
          <span>Ho verificato destinatario, oggetto, allegati e confermo di voler inviare ora.</span>
        </label>

        <div class="modal-actions">
          <button
            type="button"
            class="btn btn-secondary"
            data-action="close-send-modal"
            ${modal.sending ? "disabled" : ""}
          >
            Annulla
          </button>
          <button
            type="button"
            class="btn btn-primary"
            data-action="confirm-send-now"
            ${!modal.checked || modal.sending || !recipient ? "disabled" : ""}
          >
            ${modal.sending ? "Invio in corso..." : "Conferma e invia ora"}
          </button>
        </div>
      </div>
    </div>
  `;
}

function renderToastHtml() {
  if (!state.toast) return "";
  return `<div class="toast-bar is-${esc(state.toast.tone)}" role="status" aria-live="polite">${esc(
    state.toast.text
  )}</div>`;
}

function renderToastOnly() {
  const existing = rootEl.querySelector(".toast-bar");
  if (existing) existing.remove();
  if (state.toast) {
    rootEl.insertAdjacentHTML("beforeend", renderToastHtml());
  }
}

function render() {
  if (state.viewMode === "loading") {
    rootEl.innerHTML = `
      <div class="inline-card-root">
        <div class="empty-state">
          <div class="empty-title">Caricamento scheda bozza...</div>
          <div>Recupero della bozza in corso.</div>
        </div>
      </div>
      ${renderToastHtml()}
    `;
    return;
  }

  if (state.viewMode === "inline_card") {
    rootEl.innerHTML = `
      <main class="inline-card-root">
        ${
          state.error
            ? `<div class="alert-banner is-critico" style="margin-bottom:8px;">${esc(state.error)}</div>`
            : ""
        }
        ${renderDraftEditor(state.inlineDraft, true)}
      </main>
      ${renderConfirmModal()}
      ${renderToastHtml()}
    `;
    return;
  }

  rootEl.innerHTML = `
    <main class="inline-card-root">
      ${
        state.error
          ? `<div class="alert-banner is-critico" style="margin-bottom:8px;">${esc(state.error)}</div>`
          : ""
      }
      ${renderDraftEditor(state.inlineDraft, true)}
    </main>
    ${renderConfirmModal()}
    ${renderToastHtml()}
  `;
}

// ---------------------------------------------------------------------------
// Delegated DOM events (keeps listeners stable across renders)
// ---------------------------------------------------------------------------

function resolveAttachmentByPrefix(prefix, index) {
  if (prefix === "inline") {
    return state.inlineDraft?.attachments?.[index] || null;
  }
  if (prefix.startsWith("detail-")) {
    const draft = getCurrentScopeDraft();
    return draft?.attachments?.[index] || null;
  }
  if (prefix.startsWith("todo-")) {
    const todoId = prefix.slice(5);
    const todo = state.todos.find((t) => t.id === todoId);
    return todo?.attachments?.[index] || null;
  }
  return null;
}

rootEl.addEventListener("input", (event) => {
  const target = event.target;
  if (!(target instanceof HTMLElement)) return;

  const field = target.dataset.editorField;
  if (field && state.editorValues) {
    state.editorValues[field] = target.value;
    scheduleEagerSave();
    return;
  }

  if (target.dataset.action === "draft-search") {
    state.draftSearch = target.value;
    clearTimeout(searchTimer);
    searchTimer = setTimeout(() => {
      render();
      const input = rootEl.querySelector('[data-action="draft-search"]');
      if (input instanceof HTMLInputElement) {
        input.focus();
        const len = input.value.length;
        input.setSelectionRange(len, len);
      }
    }, 120);
  }
});

rootEl.addEventListener(
  "blur",
  (event) => {
    const target = event.target;
    if (target instanceof HTMLElement && target.dataset.editorField && state.editorDirty) {
      saveDraftNow();
    }
  },
  true
);

rootEl.addEventListener("change", (event) => {
  const target = event.target;
  if (target instanceof HTMLInputElement && target.dataset.action === "toggle-confirm-check" && state.confirmModal) {
    state.confirmModal.checked = target.checked;
    render();
    return;
  }
  if (target instanceof HTMLSelectElement) {
    if (target.dataset.editorField === "account" && state.editorValues) {
      const nextAlias = target.value;
      state.editorValues.account = nextAlias;
      const draft = getActiveDraft();
      const matched = (state.availableAccounts || []).find((a) => a.alias === nextAlias);
      if (draft && matched) {
        draft.account = matched.alias;
        draft.from_email = matched.email;
        draft.isPec = matched.tipo === "pec";
      }
      state.editorDirty = true;
      saveDraftNow().then(() => render());
      return;
    }
    if (target.dataset.action === "modal-select-account" && state.confirmModal) {
      const nextAlias = target.value;
      if (state.editorValues) state.editorValues.account = nextAlias;
      const draft = state.confirmModal.draft;
      const matched = (state.availableAccounts || []).find((a) => a.alias === nextAlias);
      if (draft && matched) {
        draft.account = matched.alias;
        draft.from_email = matched.email;
        draft.isPec = matched.tipo === "pec";
      }
      state.editorDirty = true;
      saveDraftNow().then(() => render());
      return;
    }
    if (target.dataset.action === "notif-account-filter") {
      state.notificationAccountFilter = target.value || "all";
      render();
      return;
    }
  }
});

rootEl.addEventListener("click", async (event) => {
  const target = event.target instanceof Element ? event.target.closest("[data-action]") : null;
  if (!(target instanceof HTMLElement)) {
    const cardEl = event.target instanceof Element ? event.target.closest("[data-notif-id], [data-todo-id]") : null;
    if (cardEl instanceof HTMLElement) {
      if (cardEl.dataset.notifId) {
        const notif = state.notifications.find((n) => n.id === cardEl.dataset.notifId);
        if (notif) {
          syncModelContext(
            `L'utente sta consultando nella Scrivania Back-Office la notifica "${notif.title}" da ${notif.sender || notif.sourceLabel}.`
          );
        }
      } else if (cardEl.dataset.todoId) {
        const todo = state.todos.find((t) => t.id === cardEl.dataset.todoId);
        if (todo) {
          syncModelContext(
            `L'utente sta consultando nella Scrivania Back-Office il promemoria "${todo.title}"${
              todo.due ? ` (scadenza ${formatDate(todo.due)})` : ""
            }.`
          );
        }
      }
    }
    return;
  }

  const action = target.dataset.action;

  if (action === "toggle-alerts") {
    state.alertsExpanded = !state.alertsExpanded;
    render();
    return;
  }

  if (action === "toggle-extra-fields") {
    state.extraFieldsOpen = !state.extraFieldsOpen;
    render();
    return;
  }

  if (action === "toggle-inline-edit") {
    if (state.inlineEditOpen && state.editorDirty) {
      await saveDraftNow();
    }
    state.inlineEditOpen = !state.inlineEditOpen;
    render();
    return;
  }

  if (action === "switch-tab") {
    const nextTab = target.dataset.tab;
    if (nextTab && nextTab !== state.activeTab) {
      if (state.editorDirty) await saveDraftNow();
      state.confirmDeleteDraftId = null;
      state.activeTab = nextTab;
      state.mobileView = "list";
      render();
      syncModelContext(
        `L'utente sta consultando nella Scrivania Back-Office la sezione: ${
          nextTab === "drafts" ? "Bozze e Preventivi" : nextTab === "notifications" ? "Notifiche" : "Promemoria"
        }.`
      );
    }
    return;
  }

  if (action === "refresh-desk") {
    if (state.editorDirty) await saveDraftNow();
    await loadDeskData({ tab: "all" });
    showToast("Scrivania aggiornata", "info");
    return;
  }

  if (action === "switch-draft-scope") {
    const scope = target.dataset.scope;
    if (scope) await handleSwitchDraftScope(scope);
    return;
  }

  if (action === "draft-status-filter") {
    state.draftStatusFilter = target.dataset.status || "all";
    render();
    return;
  }

  if (action === "select-draft") {
    const draftId = target.dataset.draftId;
    if (draftId) await handleSelectDraft(draftId);
    return;
  }

  if (action === "select-archived-draft") {
    const draftId = target.dataset.draftId;
    if (draftId) await handleSelectArchivedDraft(draftId);
    return;
  }

  if (action === "back-to-list") {
    if (state.editorDirty) await saveDraftNow();
    state.confirmDeleteDraftId = null;
    state.mobileView = "list";
    render();
    return;
  }

  if (action === "open-attachment") {
    const prefix = target.dataset.attPrefix || "";
    const idx = Number(target.dataset.attIndex);
    const att = resolveAttachmentByPrefix(prefix, idx);
    if (att) await handleOpenAttachment(att, `${prefix}:${idx}`);
    return;
  }

  if (action === "save-later") {
    const draft = getActiveDraft();
    if (draft) await handleSaveLater(draft);
    return;
  }

  if (action === "archive-draft") {
    const draft = getActiveDraft();
    if (draft) await handleArchiveDraft(draft);
    return;
  }

  if (action === "restore-draft") {
    const draft = getSelectedArchivedDraft();
    if (draft) await handleRestoreDraft(draft);
    return;
  }

  if (action === "request-delete-draft") {
    const draft = getCurrentScopeDraft();
    if (draft && draft.status !== "inviato") {
      state.confirmDeleteDraftId = draft.id;
      render();
    }
    return;
  }

  if (action === "cancel-delete-draft") {
    state.confirmDeleteDraftId = null;
    render();
    return;
  }

  if (action === "confirm-delete-draft") {
    const draft = getCurrentScopeDraft();
    if (draft && state.confirmDeleteDraftId === draft.id) {
      await handleDeleteDraftConfirmed(draft);
    }
    return;
  }

  if (action === "open-send-modal") {
    const draft = getActiveDraft();
    if (draft) await openSendConfirmModal(draft);
    return;
  }

  if (action === "close-send-modal") {
    if (state.confirmModal && !state.confirmModal.sending) {
      state.confirmModal = null;
      render();
    }
    return;
  }

  if (action === "confirm-send-now") {
    await handleConfirmSend();
    return;
  }

  if (action === "ask-draft") {
    const draft = getActiveDraft();
    if (!draft) return;
    const recipient = state.editorValues?.to || draft.to || "destinatario non indicato";
    const subject = state.editorValues?.subject || draft.subject || "senza oggetto";
    await askAssistant(
      `Puoi aiutarmi a rivedere questa bozza (${draftKindLabel(draft)}) destinata a ${recipient} con oggetto "${subject}"?`
    );
    return;
  }

  if (action === "notif-filter") {
    state.notificationFilter = target.dataset.filter || "unread";
    if (state.notificationFilter === "all") {
      await loadDeskData({ tab: "notifications" });
    } else {
      render();
    }
    return;
  }

  if (action === "toggle-archived") {
    state.includeArchivedNotifications = !state.includeArchivedNotifications;
    await loadDeskData({ tab: "notifications" });
    return;
  }

  if (action === "ack-all-notifications") {
    await handleAckNotification(null, true);
    return;
  }

  if (action === "ack-notification") {
    const notifId = target.dataset.notifId;
    if (notifId) await handleAckNotification(notifId, false);
    return;
  }

  if (action === "ask-notification") {
    const notifId = target.dataset.notifId;
    const notif = state.notifications.find((n) => n.id === notifId);
    if (!notif) return;
    syncModelContext(
      `L'utente sta consultando nella Scrivania Back-Office la notifica "${notif.title}" da ${notif.sender || notif.sourceLabel}.`
    );
    await askAssistant(
      `Prepara una bozza di risposta per la notifica "${notif.title}"${
        notif.sender ? ` ricevuta da ${notif.sender}` : ""
      }.`
    );
    return;
  }

  if (action === "todo-filter") {
    state.todoFilter = target.dataset.filter || "open";
    if (state.todoFilter === "completed") {
      await loadDeskData({ tab: "todos", include_archived: true });
    } else {
      render();
    }
    return;
  }

  if (action === "complete-todo") {
    const todoId = target.dataset.todoId;
    if (todoId) await handleCompleteTodo(todoId);
    return;
  }

  if (action === "ask-todo") {
    const todoId = target.dataset.todoId;
    const todo = state.todos.find((t) => t.id === todoId);
    if (!todo) return;
    syncModelContext(
      `L'utente sta consultando nella Scrivania Back-Office il promemoria "${todo.title}".`
    );
    await askAssistant(
      `Aiutami a gestire questo promemoria: "${todo.title}"${
        todo.due ? ` (scadenza ${formatDate(todo.due)})` : ""
      }.`
    );
  }
});

// Close modal or inline delete confirmation on Escape
window.addEventListener("keydown", (event) => {
  if (event.key === "Escape") {
    if (state.confirmModal && !state.confirmModal.sending) {
      state.confirmModal = null;
      render();
      return;
    }
    if (state.confirmDeleteDraftId && !state.busyIds.has(`delete:${state.confirmDeleteDraftId}`)) {
      state.confirmDeleteDraftId = null;
      render();
    }
  }
});

// ---------------------------------------------------------------------------
// Antigravity App Lifecycle (handlers registered BEFORE app.connect)
// ---------------------------------------------------------------------------

app.ontoolinput = (params) => {
  const requestedTab = params?.arguments?.tab;
  if (["drafts", "notifications", "todos"].includes(requestedTab)) {
    state.activeTab = requestedTab;
  }
  if (!state.receivedInitialResult) {
    state.viewMode = "loading";
    render();
  }
};

app.ontoolresult = (result) => {
  const payload = extractPayload(result);
  if (payload) {
    applyInitialToolPayload(payload);
  } else if (result?.isError) {
    state.receivedInitialResult = true;
    state.viewMode = "desk";
    state.error = extractErrorMessage(result, "Impossibile aprire la scrivania.");
    render();
  }
};

app.onhostcontextchanged = (ctx) => {
  applyHostThemeAndStyles(ctx);
};

async function bootstrap() {
  render();
  try {
    await app.connect();

    const hostCtx = app.getHostContext?.();
    if (hostCtx) {
      applyHostThemeAndStyles(hostCtx);
    }

    const hostCaps = app.getHostCapabilities?.() || {};
    state.hostCaps = {
      canUpdateContext: Boolean(hostCaps.updateModelContext),
      canSendMessage: Boolean(hostCaps.message),
      canOpenLinks: Boolean(hostCaps.openLinks),
    };

    // Direct open fallback (entrypoint "+" or global sidebar without prior tool result)
    setTimeout(() => {
      if (!state.receivedInitialResult) {
        state.receivedInitialResult = true;
        loadDeskData({ tab: "all" });
      }
    }, 150);
  } catch (err) {
    state.viewMode = "desk";
    state.error = extractErrorMessage(err, "Connessione alla scrivania non riuscita.");
    render();
  }
}

bootstrap();
