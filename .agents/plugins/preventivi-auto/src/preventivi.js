import {
  App,
  applyDocumentTheme,
  applyHostStyleVariables,
  applyHostFonts,
} from "@modelcontextprotocol/ext-apps";

const app = new App({
  name: "Preventivi Automatici",
  version: "1.2.2",
});

const state = {
  viewMode: "loading", // "loading" | "inline_card" | "desk"
  activeTab: "drafts", // "drafts" | "settings"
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
  includeArchivedNotifications: false,
  todoFilter: "open", // "open" | "completed"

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

  // Settings tab state
  settings: {
    loaded: false,
    loading: false,
    error: "",
    watcher: null,
    watcherForm: {
      enabled: false,
      action: "notify_and_wakeup",
      keywordsText: "",
      email_account: "",
    },
    savingWatcher: false,
    config: null,
    configForm: {
      brand_title: "",
      brand_subtitle: "",
      prefisso_numero: "PREV",
      validita_giorni: "30",
      sconto_max_autonomo_pct: "5",
      aliquota_iva_default: "22",
      regime_fiscale_override: "RF01",
      bollo_forfettario_attivo: true,
      pagamento_nuovo_cliente: "",
      pagamento_cliente_storico: "",
      pagamento_insoluto: "",
      followup_giorni_default: "5",
      duplicate_window_days: "45",
      asset_listini: [],
      asset_esempi_preventivi: [],
      usa_storico_email_inviate: true,
      istruzioni_ai: "",
      firma_email: "",
      stile_appreso: "",
    },
    assetsMeta: {
      listini: [],
      esempi: [],
    },
    workDir: "",
    section: "automation", // "automation" | "assets" | "rules"
    browsingTarget: null, // null | "listini" | "esempi"
    advancedCatalogOpen: false,
    savingConfig: false,
    savingInstructions: false,
    catalog: [],
    editingCatalogId: null, // null | "__new__" | item.id
    catalogForm: null,
    savingCatalog: false,
    confirmDeleteCatalogId: null,
    templates: [],
    expandedTemplateId: null,
    templateForm: null,
    savingTemplate: false,
  },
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
  const isPec = kindRaw.includes("pec") || Boolean(raw.is_pec);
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
      name: "bo_app_prev_save",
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
      name: "bo_app_prev_load",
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

  if (payload.tab && ["drafts", "settings"].includes(payload.tab) && !isDetailOnly) {
    state.activeTab = payload.tab;
    if (payload.tab === "settings" && !state.settings.loaded && !state.settings.loading) {
      loadSettingsData();
    }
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
          `L'utente sta consultando in Preventivi Automatici: ${draftKindLabel(norm)} (${norm.subject || "senza oggetto"}) per ${norm.client || norm.to || "destinatario da definire"}.`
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
      `L'utente sta consultando in Preventivi Automatici: ${draftKindLabel(local)} (${local.subject || "senza oggetto"}) per ${local.client || local.to || "destinatario da definire"}.`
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
      name: "bo_app_prev_open_document",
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
      name: "bo_app_prev_save_later",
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
      name: "bo_app_prev_archive",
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
      name: "bo_app_prev_restore",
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
      name: "bo_app_prev_delete",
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
    const res = await app.callServerTool({
      name: "bo_app_prev_send_confirmed",
      arguments: {
        id: draft.id,
        kind: draft.apiKind || (draft.isQuote ? "preventivo" : "email"),
        ...(draft.numero ? { numero: draft.numero } : {}),
        ...(draft.eml_path ? { eml_path: draft.eml_path } : {}),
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

// ---------------------------------------------------------------------------
// Settings Tab: data loading, saving & rendering
// ---------------------------------------------------------------------------

function syncSettingsFormsFromData() {
  const s = state.settings;
  if (s.watcher) {
    s.watcherForm = {
      enabled: Boolean(s.watcher.enabled),
      action: s.watcher.action === "notify_only" ? "notify_only" : "notify_and_wakeup",
      keywordsText: Array.isArray(s.watcher.keywords) ? s.watcher.keywords.join(", ") : "",
      email_account: s.watcher.email_account || "",
    };
  }
  if (s.config) {
    s.configForm = {
      brand_title: s.config.brand_title ?? "",
      brand_subtitle: s.config.brand_subtitle ?? "",
      prefisso_numero: s.config.prefisso_numero ?? "PREV",
      validita_giorni: String(s.config.validita_giorni ?? 30),
      sconto_max_autonomo_pct: String(s.config.sconto_max_autonomo_pct ?? 5),
      aliquota_iva_default: String(s.config.aliquota_iva_default ?? 22),
      regime_fiscale_override: String(s.config.regime_fiscale_override || s.config.effective_regime_fiscale || "RF01").toUpperCase(),
      bollo_forfettario_attivo: s.config.bollo_forfettario_attivo !== false,
      pagamento_nuovo_cliente: s.config.pagamento_nuovo_cliente ?? "",
      pagamento_cliente_storico: s.config.pagamento_cliente_storico ?? "",
      pagamento_insoluto: s.config.pagamento_insoluto ?? "",
      followup_giorni_default: String(s.config.followup_giorni_default ?? 5),
      duplicate_window_days: String(s.config.duplicate_window_days ?? 45),
      asset_listini: Array.isArray(s.config.asset_listini) ? [...s.config.asset_listini] : [],
      asset_esempi_preventivi: Array.isArray(s.config.asset_esempi_preventivi) ? [...s.config.asset_esempi_preventivi] : [],
      usa_storico_email_inviate: s.config.usa_storico_email_inviate !== false,
      istruzioni_ai: s.config.istruzioni_ai ?? "",
      firma_email: s.config.firma_email ?? "",
      stile_appreso: s.config.stile_appreso ?? "",
    };
  }
}

async function loadSettingsData() {
  const s = state.settings;
  s.loading = true;
  s.error = "";
  render();
  try {
    const res = await app.callServerTool({
      name: "bo_app_prev_load_settings",
      arguments: {},
    });
    const payload = extractPayload(res);
    if (res?.isError || !payload || payload.ok === false) {
      s.error = extractErrorMessage(res, "Impossibile caricare le impostazioni.");
    } else {
      s.watcher = payload.watcher || null;
      s.config = payload.config || null;
      s.assetsMeta = payload.assets_meta || { listini: [], esempi: [] };
      s.workDir = payload.work_dir || "";
      s.catalog = Array.isArray(payload.catalog) ? payload.catalog : [];
      s.templates = Array.isArray(payload.templates) ? payload.templates : [];
      s.loaded = true;
      syncSettingsFormsFromData();
    }
  } catch (err) {
    s.error = extractErrorMessage(err, "Impossibile caricare le impostazioni.");
  } finally {
    s.loading = false;
    render();
  }
}

async function saveAssetsConfigNow(toastMsg = "Asset aggiornati.") {
  const s = state.settings;
  try {
    const res = await app.callServerTool({
      name: "bo_app_prev_save_config",
      arguments: {
        asset_listini: s.configForm.asset_listini,
        asset_esempi_preventivi: s.configForm.asset_esempi_preventivi,
        usa_storico_email_inviate: Boolean(s.configForm.usa_storico_email_inviate),
      },
    });
    const payload = extractPayload(res);
    if (res?.isError || !payload || payload.ok === false) {
      showToast(extractErrorMessage(res, "Impossibile salvare gli asset."), "error");
    } else {
      if (payload.config) {
        s.config = payload.config;
        s.configForm.asset_listini = Array.isArray(payload.config.asset_listini) ? [...payload.config.asset_listini] : [];
        s.configForm.asset_esempi_preventivi = Array.isArray(payload.config.asset_esempi_preventivi) ? [...payload.config.asset_esempi_preventivi] : [];
        s.configForm.usa_storico_email_inviate = payload.config.usa_storico_email_inviate !== false;
      }
      if (payload.assets_meta) s.assetsMeta = payload.assets_meta;
      showToast(toastMsg, "success");
    }
  } catch (err) {
    showToast(extractErrorMessage(err, "Errore durante il salvataggio degli asset."), "error");
  } finally {
    render();
  }
}

async function handleBrowseAsset(targetKey) {
  const s = state.settings;
  if (s.browsingTarget) return;
  s.browsingTarget = targetKey;
  render();
  try {
    const res = await app.callServerTool({
      name: "bo_app_prev_browse_asset",
      arguments: {
        mode: "file",
        purpose: targetKey === "esempi" ? "esempi" : "listino",
        ...(s.workDir ? { initial_dir: s.workDir } : {}),
      },
    });
    const payload = extractPayload(res);
    if (res?.isError || !payload || payload.ok === false) {
      showToast(extractErrorMessage(res, "Impossibile aprire la finestra di selezione."), "error");
    } else if (!payload.cancelled && Array.isArray(payload.paths) && payload.paths.length > 0) {
      const fieldKey = targetKey === "esempi" ? "asset_esempi_preventivi" : "asset_listini";
      const current = Array.isArray(s.configForm[fieldKey]) ? [...s.configForm[fieldKey]] : [];
      const seen = new Set(current.map((p) => p.toLowerCase()));
      let added = 0;
      for (const p of payload.paths) {
        if (p && !seen.has(p.toLowerCase())) {
          seen.add(p.toLowerCase());
          current.push(p);
          added += 1;
        }
      }
      if (added > 0) {
        s.configForm[fieldKey] = current;
        await saveAssetsConfigNow(
          added === 1 ? "File aggiunto alla lista." : `${added} file aggiunti alla lista.`
        );
      } else {
        showToast("I file selezionati erano già presenti nella lista.", "info");
      }
    }
  } catch (err) {
    showToast(extractErrorMessage(err, "Selezione interrotta."), "error");
  } finally {
    s.browsingTarget = null;
    render();
  }
}

async function handleRemoveAsset(targetKey, assetPath) {
  const s = state.settings;
  const fieldKey = targetKey === "esempi" ? "asset_esempi_preventivi" : "asset_listini";
  const low = assetPath.toLowerCase();
  s.configForm[fieldKey] = (s.configForm[fieldKey] || []).filter((p) => p.toLowerCase() !== low);
  await saveAssetsConfigNow("Asset rimosso.");
}

async function handleSaveInstructionsAndFirma() {
  const s = state.settings;
  if (s.savingInstructions) return;
  s.savingInstructions = true;
  render();
  try {
    const res = await app.callServerTool({
      name: "bo_app_prev_save_config",
      arguments: {
        istruzioni_ai: s.configForm.istruzioni_ai,
        firma_email: s.configForm.firma_email,
        stile_appreso: s.configForm.stile_appreso,
      },
    });
    const payload = extractPayload(res);
    if (res?.isError || !payload || payload.ok === false) {
      showToast(extractErrorMessage(res, "Impossibile salvare istruzioni e firma."), "error");
    } else {
      if (payload.config) {
        s.config = payload.config;
        syncSettingsFormsFromData();
      }
      showToast("Istruzioni e firma salvate.", "success");
    }
  } catch (err) {
    showToast(extractErrorMessage(err, "Errore durante il salvataggio."), "error");
  } finally {
    s.savingInstructions = false;
    render();
  }
}

async function handleSaveWatcherSettings() {
  const s = state.settings;
  if (s.savingWatcher) return;
  s.savingWatcher = true;
  render();
  try {
    const args = {
      enabled: Boolean(s.watcherForm.enabled),
      action: s.watcherForm.action === "notify_only" ? "notify_only" : "notify_and_wakeup",
      keywords: s.watcherForm.keywordsText,
      ...(s.watcherForm.email_account ? { email_account: s.watcherForm.email_account } : {}),
    };
    const res = await app.callServerTool({
      name: "bo_app_prev_save_watcher",
      arguments: args,
    });
    const payload = extractPayload(res);
    if (res?.isError || !payload || payload.ok === false) {
      showToast(extractErrorMessage(res, "Impossibile salvare il controllo automatico."), "error");
    } else {
      if (payload.watcher) {
        s.watcher = payload.watcher;
        syncSettingsFormsFromData();
      }
      showToast(payload.message || "Controllo automatico email salvato.", "success");
    }
  } catch (err) {
    showToast(extractErrorMessage(err, "Errore durante il salvataggio."), "error");
  } finally {
    s.savingWatcher = false;
    render();
  }
}

async function handleSavePreventiviConfig() {
  const s = state.settings;
  if (s.savingConfig) return;
  s.savingConfig = true;
  render();
  try {
    const f = s.configForm;
    const toNum = (v, fb) => {
      const n = Number(String(v ?? "").replace(",", "."));
      return Number.isFinite(n) ? n : fb;
    };
    const args = {
      brand_title: f.brand_title,
      brand_subtitle: f.brand_subtitle,
      prefisso_numero: f.prefisso_numero,
      validita_giorni: Math.round(toNum(f.validita_giorni, 30)),
      sconto_max_autonomo_pct: toNum(f.sconto_max_autonomo_pct, 5),
      aliquota_iva_default: toNum(f.aliquota_iva_default, 22),
      regime_fiscale_override: f.regime_fiscale_override || "RF01",
      bollo_forfettario_attivo: Boolean(f.bollo_forfettario_attivo),
      pagamento_nuovo_cliente: f.pagamento_nuovo_cliente,
      pagamento_cliente_storico: f.pagamento_cliente_storico,
      pagamento_insoluto: f.pagamento_insoluto,
      followup_giorni_default: Math.round(toNum(f.followup_giorni_default, 5)),
      duplicate_window_days: Math.round(toNum(f.duplicate_window_days, 45)),
    };
    const res = await app.callServerTool({
      name: "bo_app_prev_save_config",
      arguments: args,
    });
    const payload = extractPayload(res);
    if (res?.isError || !payload || payload.ok === false) {
      showToast(extractErrorMessage(res, "Impossibile salvare le regole commerciali."), "error");
    } else {
      if (payload.config) {
        s.config = payload.config;
        syncSettingsFormsFromData();
      }
      showToast(payload.message || "Regole commerciali salvate.", "success");
    }
  } catch (err) {
    showToast(extractErrorMessage(err, "Errore durante il salvataggio."), "error");
  } finally {
    s.savingConfig = false;
    render();
  }
}

function openCatalogForm(item = null) {
  const s = state.settings;
  s.confirmDeleteCatalogId = null;
  if (item) {
    s.editingCatalogId = item.id;
    s.catalogForm = {
      id: item.id,
      codice: item.codice || "",
      nome: item.nome || "",
      categoria: item.categoria || "",
      descrizione: item.descrizione || "",
      unita_misura: item.unita_misura || "una_tantum",
      prezzo_unitario: String(item.prezzo_unitario ?? ""),
      aliquota_iva: String(item.aliquota_iva ?? 22),
      note: item.note || "",
      attivo: item.attivo !== false,
    };
  } else {
    s.editingCatalogId = "__new__";
    s.catalogForm = {
      id: "",
      codice: "",
      nome: "",
      categoria: "",
      descrizione: "",
      unita_misura: "una_tantum",
      prezzo_unitario: "",
      aliquota_iva: String(s.config?.aliquota_iva_default ?? 22),
      note: "",
      attivo: true,
    };
  }
  render();
}

async function handleSaveCatalogItem() {
  const s = state.settings;
  if (s.savingCatalog || !s.catalogForm) return;
  const f = s.catalogForm;
  const nome = (f.nome || "").trim();
  const prezzo = Number(String(f.prezzo_unitario ?? "").replace(",", "."));
  const iva = Number(String(f.aliquota_iva ?? "22").replace(",", "."));
  if (!nome) {
    showToast("Inserisci il nome della voce di listino.", "error");
    return;
  }
  if (!Number.isFinite(prezzo) || prezzo < 0) {
    showToast("Inserisci un prezzo unitario valido.", "error");
    return;
  }

  s.savingCatalog = true;
  render();
  try {
    const args = {
      ...(f.id ? { id: f.id } : {}),
      codice: (f.codice || "").trim(),
      nome,
      categoria: (f.categoria || "").trim(),
      descrizione: (f.descrizione || "").trim(),
      unita_misura: (f.unita_misura || "una_tantum").trim(),
      prezzo_unitario: prezzo,
      aliquota_iva: Number.isFinite(iva) ? iva : 22,
      note: (f.note || "").trim(),
      attivo: Boolean(f.attivo),
    };
    const res = await app.callServerTool({
      name: "bo_app_prev_save_catalog_item",
      arguments: args,
    });
    const payload = extractPayload(res);
    if (res?.isError || !payload || payload.ok === false) {
      showToast(extractErrorMessage(res, "Impossibile salvare la voce di listino."), "error");
    } else {
      if (Array.isArray(payload.catalog)) s.catalog = payload.catalog;
      s.editingCatalogId = null;
      s.catalogForm = null;
      showToast(payload.message || "Voce di listino salvata.", "success");
    }
  } catch (err) {
    showToast(extractErrorMessage(err, "Errore durante il salvataggio."), "error");
  } finally {
    s.savingCatalog = false;
    render();
  }
}

async function handleToggleCatalogItemActive(itemId) {
  const s = state.settings;
  const item = s.catalog.find((it) => it.id === itemId);
  if (!item) return;
  const busyKey = `cat:${itemId}`;
  state.busyIds.add(busyKey);
  render();
  try {
    const res = await app.callServerTool({
      name: "bo_app_prev_save_catalog_item",
      arguments: {
        id: item.id,
        codice: item.codice || "",
        nome: item.nome || "",
        categoria: item.categoria || "",
        descrizione: item.descrizione || "",
        unita_misura: item.unita_misura || "una_tantum",
        prezzo_unitario: Number(item.prezzo_unitario ?? 0),
        aliquota_iva: Number(item.aliquota_iva ?? 22),
        natura_iva: item.natura_iva || "",
        note: item.note || "",
        attivo: item.attivo === false,
      },
    });
    const payload = extractPayload(res);
    if (res?.isError || !payload || payload.ok === false) {
      showToast(extractErrorMessage(res, "Impossibile aggiornare lo stato della voce."), "error");
    } else {
      if (Array.isArray(payload.catalog)) s.catalog = payload.catalog;
      showToast(item.attivo === false ? "Voce attivata nel listino." : "Voce disattivata.", "info");
    }
  } catch (err) {
    showToast(extractErrorMessage(err, "Errore durante l'aggiornamento."), "error");
  } finally {
    state.busyIds.delete(busyKey);
    render();
  }
}

async function handleDeleteCatalogItem(itemId) {
  const s = state.settings;
  const busyKey = `cat-del:${itemId}`;
  state.busyIds.add(busyKey);
  render();
  try {
    const res = await app.callServerTool({
      name: "bo_app_prev_delete_catalog_item",
      arguments: { id: itemId },
    });
    const payload = extractPayload(res);
    if (res?.isError || !payload || payload.ok === false) {
      showToast(extractErrorMessage(res, "Impossibile eliminare la voce."), "error");
    } else {
      if (Array.isArray(payload.catalog)) s.catalog = payload.catalog;
      s.confirmDeleteCatalogId = null;
      if (s.editingCatalogId === itemId) {
        s.editingCatalogId = null;
        s.catalogForm = null;
      }
      showToast(payload.message || "Voce eliminata dal listino.", "info");
    }
  } catch (err) {
    showToast(extractErrorMessage(err, "Errore durante l'eliminazione."), "error");
  } finally {
    state.busyIds.delete(busyKey);
    render();
  }
}

function openTemplateEditor(tplId) {
  const s = state.settings;
  if (s.expandedTemplateId === tplId) {
    s.expandedTemplateId = null;
    s.templateForm = null;
    render();
    return;
  }
  const tpl = s.templates.find((t) => t.id === tplId);
  if (!tpl) return;
  s.expandedTemplateId = tpl.id;
  s.templateForm = {
    id: tpl.id,
    chiave: tpl.chiave || "",
    titolo: tpl.titolo || "",
    oggetto: tpl.oggetto || "",
    corpo: tpl.corpo || "",
    attivo: tpl.attivo !== false,
    categoria: tpl.categoria || "",
    canale: tpl.canale || "",
    variabili: Array.isArray(tpl.variabili) ? tpl.variabili : [],
  };
  render();
}

async function handleSaveTemplateItem() {
  const s = state.settings;
  if (s.savingTemplate || !s.templateForm) return;
  const f = s.templateForm;
  if (!(f.corpo || "").trim()) {
    showToast("Il testo del modello non può essere vuoto.", "error");
    return;
  }
  s.savingTemplate = true;
  render();
  try {
    const res = await app.callServerTool({
      name: "bo_app_prev_save_template",
      arguments: {
        id: f.id,
        chiave: f.chiave,
        titolo: (f.titolo || "").trim(),
        oggetto: (f.oggetto || "").trim(),
        corpo: f.corpo,
        attivo: Boolean(f.attivo),
      },
    });
    const payload = extractPayload(res);
    if (res?.isError || !payload || payload.ok === false) {
      showToast(extractErrorMessage(res, "Impossibile salvare il modello."), "error");
    } else {
      if (Array.isArray(payload.templates)) s.templates = payload.templates;
      showToast(payload.message || "Modello salvato.", "success");
    }
  } catch (err) {
    showToast(extractErrorMessage(err, "Errore durante il salvataggio."), "error");
  } finally {
    s.savingTemplate = false;
    render();
  }
}

function unitLabel(u) {
  const map = {
    una_tantum: "una tantum",
    ora: "ora",
    mese: "mese",
    pacchetto: "pacchetto",
    postazione: "postazione",
    pezzo: "pezzo",
    giorno: "giorno",
    corpo: "a corpo",
  };
  return map[u] || u || "una tantum";
}

function templateCategoryLabel(cat) {
  const map = {
    preventivo: "Modello email",
    firma: "Firma email",
    clausola: "Clausola documento",
  };
  return map[cat] || "Modello";
}

function renderCatalogFormPanel() {
  const s = state.settings;
  const f = s.catalogForm;
  if (!f) return "";
  const isNew = s.editingCatalogId === "__new__";
  const units = ["una_tantum", "ora", "mese", "pacchetto", "postazione", "pezzo", "giorno", "corpo"];

  return `
    <div class="catalog-form">
      <div class="settings-subhead">${isNew ? "Nuova voce di listino" : "Modifica voce di listino"}</div>
      <div class="field-grid">
        <div class="field-group">
          <label class="field-label" for="cat-nome">Nome servizio / prodotto *</label>
          <input id="cat-nome" class="field-input" type="text" data-catalog-field="nome" value="${esc(f.nome)}" placeholder="Es. Consulenza iniziale" />
        </div>
        <div class="field-group">
          <label class="field-label" for="cat-prezzo">Prezzo unitario (€) *</label>
          <input id="cat-prezzo" class="field-input num-tabular" type="text" inputmode="decimal" data-catalog-field="prezzo_unitario" value="${esc(f.prezzo_unitario)}" placeholder="Es. 150,00" />
        </div>
        <div class="field-group">
          <label class="field-label" for="cat-unita">Unità di misura</label>
          <select id="cat-unita" class="field-input" data-catalog-field="unita_misura">
            ${units.map((u) => `<option value="${esc(u)}" ${f.unita_misura === u ? "selected" : ""}>${esc(unitLabel(u))}</option>`).join("")}
            ${!units.includes(f.unita_misura) && f.unita_misura ? `<option value="${esc(f.unita_misura)}" selected>${esc(f.unita_misura)}</option>` : ""}
          </select>
        </div>
        <div class="field-group">
          <label class="field-label" for="cat-iva">Aliquota IVA (%)</label>
          <input id="cat-iva" class="field-input num-tabular" type="text" inputmode="decimal" data-catalog-field="aliquota_iva" value="${esc(f.aliquota_iva)}" placeholder="22" />
        </div>
        <div class="field-group">
          <label class="field-label" for="cat-codice">Codice (opzionale)</label>
          <input id="cat-codice" class="field-input" type="text" data-catalog-field="codice" value="${esc(f.codice)}" placeholder="Generato automaticamente se vuoto" />
        </div>
        <div class="field-group">
          <label class="field-label" for="cat-categoria">Categoria (opzionale)</label>
          <input id="cat-categoria" class="field-input" type="text" data-catalog-field="categoria" value="${esc(f.categoria)}" placeholder="Es. Setup, Manutenzione" />
        </div>
      </div>
      <div class="field-group">
        <label class="field-label" for="cat-desc">Descrizione breve</label>
        <textarea id="cat-desc" class="field-textarea" style="min-height:68px;" data-catalog-field="descrizione" placeholder="Dettagli inclusi nella voce">${esc(f.descrizione)}</textarea>
      </div>
      <div class="field-group">
        <label class="field-label" for="cat-note">Note interne o commerciali</label>
        <input id="cat-note" class="field-input" type="text" data-catalog-field="note" value="${esc(f.note)}" placeholder="Es. Disdetta con 30 giorni di preavviso" />
      </div>
      <label class="confirm-check">
        <input type="checkbox" data-catalog-field="attivo" ${f.attivo ? "checked" : ""} />
        <span>Voce attiva (utilizzabile nei preventivi automatici)</span>
      </label>
      <div class="actions-row">
        <button type="button" class="btn btn-primary btn-sm" data-action="save-catalog-item" ${s.savingCatalog ? "disabled" : ""}>
          ${s.savingCatalog ? "Salvataggio..." : "Salva voce"}
        </button>
        <button type="button" class="btn btn-ghost btn-sm" data-action="cancel-catalog-form" ${s.savingCatalog ? "disabled" : ""}>
          Annulla
        </button>
      </div>
    </div>
  `;
}

function fileExtBadgeMeta(filename, isDir = false) {
  if (isDir) return { label: "DIR", cls: "is-dir" };
  const ext = String(filename || "").split(".").pop().toLowerCase();
  if (["xlsx", "xls", "csv"].includes(ext)) return { label: ext.toUpperCase(), cls: "is-xlsx" };
  if (ext === "pdf") return { label: "PDF", cls: "is-pdf" };
  if (["docx", "doc"].includes(ext)) return { label: ext.toUpperCase(), cls: "is-docx" };
  if (ext === "eml") return { label: "EML", cls: "is-eml" };
  return { label: (ext || "FILE").toUpperCase().slice(0, 4), cls: "is-generic" };
}

function parentFolderHint(fullPath) {
  const parts = String(fullPath || "").replace(/\\/g, "/").split("/").filter(Boolean);
  if (parts.length <= 1) return "";
  return parts[parts.length - 2];
}

function renderAssetRows(targetKey) {
  const s = state.settings;
  const fieldKey = targetKey === "esempi" ? "asset_esempi_preventivi" : "asset_listini";
  const paths = Array.isArray(s.configForm[fieldKey]) ? s.configForm[fieldKey] : [];
  const metaList = Array.isArray(s.assetsMeta?.[targetKey]) ? s.assetsMeta[targetKey] : [];
  const metaByPath = new Map(metaList.map((m) => [String(m.path || "").toLowerCase(), m]));

  if (paths.length === 0) {
    return `<div class="asset-empty">Nessun file collegato. Premi <strong>+ Aggiungi file</strong> per selezionarne uno o più dal PC.</div>`;
  }

  return `
    <div class="asset-list">
      ${paths
        .map((p) => {
          const meta = metaByPath.get(p.toLowerCase());
          const name = meta?.name || p.split(/[\\/]/).pop() || p;
          const isDir = meta?.kind === "dir";
          const isMissing = meta && !meta.exists;
          const extMeta = fileExtBadgeMeta(name, isDir);
          const parentHint = parentFolderHint(p);
          return `
            <div class="asset-row ${isMissing ? "is-missing" : ""}" title="${esc(p)}">
              <span class="file-ext-pill ${extMeta.cls}">${esc(extMeta.label)}</span>
              <div class="asset-info">
                <div class="asset-name">
                  <span class="asset-name-text">${esc(name)}</span>
                  ${isMissing ? `<span class="asset-badge is-warn">Non trovato</span>` : ""}
                </div>
                ${parentHint ? `<div class="asset-path">${esc(parentHint)}</div>` : ""}
              </div>
              <div class="actions-row">
                ${
                  !isDir && !isMissing
                    ? `<button type="button" class="btn btn-ghost btn-sm" data-action="open-asset-file" data-asset-path="${esc(p)}">Apri</button>`
                    : ""
                }
                <button type="button" class="btn btn-danger-ghost btn-sm" data-action="remove-asset" data-asset-target="${esc(targetKey)}" data-asset-path="${esc(p)}" title="Rimuovi dalla lista">✕</button>
              </div>
            </div>
          `;
        })
        .join("")}
    </div>
  `;
}

function renderSettingsAutomation() {
  const s = state.settings;
  const wf = s.watcherForm;
  const wData = s.watcher || {};
  const pollMin = Math.max(1, Math.round(Number(wData.poll_interval_seconds || 300) / 60));
  const monitoredLabel = wData.email_address
    ? `${wData.email_address}`
    : wData.email_account || "Casella principale configurata";
  const accounts = Array.isArray(wData.available_accounts) ? wData.available_accounts : [];

  return `
    <section class="settings-card" aria-labelledby="set-watcher-title">
      <div class="settings-card-head">
        <div>
          <h2 id="set-watcher-title" class="settings-card-title">Monitoraggio email</h2>
          <div class="settings-hint">Controlla in background la casella per intercettare le richieste di preventivo.</div>
        </div>
        <span class="status-pill ${wf.enabled ? "is-active" : ""}">
          <span class="status-dot ${wf.enabled ? "is-success" : "is-neutral"}"></span>
          <span>${wf.enabled ? "Attivo" : "In pausa"}</span>
        </span>
      </div>

      <div class="toggle-row">
        <div class="toggle-copy">
          <div class="toggle-title">Rileva richieste di preventivo in arrivo</div>
          <div class="settings-hint"><strong>${esc(monitoredLabel)}</strong> · controllo ogni ${pollMin} ${pollMin === 1 ? "minuto" : "minuti"}</div>
        </div>
        <label class="switch-control" aria-label="Attiva o disattiva controllo automatico richieste di preventivo">
          <input type="checkbox" data-action="settings-watcher-toggle" ${wf.enabled ? "checked" : ""} />
          <span class="switch-track"></span>
        </label>
      </div>

      ${
        accounts.length > 1
          ? `
            <div class="field-group">
              <label class="field-label" for="set-watcher-account">Casella email da monitorare</label>
              <select id="set-watcher-account" class="field-input" data-watcher-field="email_account">
                ${accounts
                  .map(
                    (a) =>
                      `<option value="${esc(a.alias)}" ${wf.email_account === a.alias ? "selected" : ""}>${esc(a.email || a.alias)}${a.display_name ? ` — ${esc(a.display_name)}` : ""}</option>`
                  )
                  .join("")}
              </select>
            </div>
          `
          : ""
      }
    </section>

    <section class="settings-card" aria-labelledby="set-behavior-title">
      <div class="settings-eyebrow" id="set-behavior-title">Cosa fare all'arrivo di una richiesta</div>
      <div class="mode-grid">
        <button
          type="button"
          class="mode-card ${wf.action === "notify_and_wakeup" ? "is-selected" : ""}"
          data-action="settings-watcher-mode"
          data-mode="notify_and_wakeup"
        >
          <div class="mode-card-head">
            <span class="radio-dot" aria-hidden="true"></span>
            <span class="mode-card-title">Prepara bozza e Pro-Forma</span>
          </div>
          <div class="mode-card-desc">Legge l'email, consulta i tuoi file e prepara bozza + PDF pronti da verificare (nessun invio automatico).</div>
        </button>
        <button
          type="button"
          class="mode-card ${wf.action === "notify_only" ? "is-selected" : ""}"
          data-action="settings-watcher-mode"
          data-mode="notify_only"
        >
          <div class="mode-card-head">
            <span class="radio-dot" aria-hidden="true"></span>
            <span class="mode-card-title">Avvisami soltanto</span>
          </div>
          <div class="mode-card-desc">Mostra una notifica all'arrivo della richiesta senza preparare automaticamente la bozza.</div>
        </button>
      </div>

      <div class="field-group" style="margin-top:4px;">
        <label class="settings-eyebrow" for="set-watcher-kw">Parole chiave di riconoscimento</label>
        <input
          id="set-watcher-kw"
          class="field-input"
          type="text"
          data-watcher-field="keywordsText"
          value="${esc(wf.keywordsText)}"
          placeholder="preventivo, quotazione, offerta economica, listino"
        />
      </div>

      <div class="settings-card-footer">
        <button type="button" class="btn btn-primary btn-sm" data-action="save-watcher-settings" ${s.savingWatcher ? "disabled" : ""}>
          ${s.savingWatcher ? "Salvataggio..." : "Salva automazione"}
        </button>
      </div>
    </section>
  `;
}

function renderSettingsAssets() {
  const s = state.settings;
  const cf = s.configForm;
  const totalLinkedAssets = (cf.asset_listini?.length || 0) + (cf.asset_esempi_preventivi?.length || 0);

  return `
    <section class="settings-card" aria-labelledby="set-assets-title">
      <div class="settings-card-head">
        <div>
          <h2 id="set-assets-title" class="settings-card-title">Documenti di riferimento</h2>
          <div class="settings-hint">Seleziona i tuoi listini e preventivi reali dal PC: puoi aggiungerli anche in più volte.</div>
        </div>
      </div>

      <div class="asset-group">
        <div class="asset-group-head">
          <span class="settings-eyebrow">Listini prezzi e cataloghi</span>
          <button
            type="button"
            class="btn btn-secondary btn-sm"
            data-action="browse-asset"
            data-asset-target="listini"
            ${s.browsingTarget ? "disabled" : ""}
          >${s.browsingTarget === "listini" ? "Selezione..." : "+ Aggiungi file"}</button>
        </div>
        ${renderAssetRows("listini")}
      </div>

      <div class="settings-divider"></div>

      <div class="asset-group">
        <div class="asset-group-head">
          <span class="settings-eyebrow">Preventivi ed email di esempio</span>
          <button
            type="button"
            class="btn btn-secondary btn-sm"
            data-action="browse-asset"
            data-asset-target="esempi"
            ${s.browsingTarget ? "disabled" : ""}
          >${s.browsingTarget === "esempi" ? "Selezione..." : "+ Aggiungi file"}</button>
        </div>
        ${renderAssetRows("esempi")}
      </div>

      <div class="toggle-row">
        <div class="toggle-copy">
          <div class="toggle-title">Impara anche dalle email di preventivo già inviate</div>
          <div class="settings-hint">Consulta la posta inviata per replicare il tuo stile naturale di risposta.</div>
        </div>
        <label class="switch-control" aria-label="Impara anche dalle email inviate">
          <input type="checkbox" data-action="toggle-sent-history" ${cf.usa_storico_email_inviate ? "checked" : ""} />
          <span class="switch-track"></span>
        </label>
      </div>

      ${
        state.hostCaps.canSendMessage
          ? `
            <div class="settings-card-footer">
              <button type="button" class="btn btn-primary btn-sm" data-action="study-assets-assistant">
                ${totalLinkedAssets > 0 ? "Fai studiare i file all'assistente" : "Configura con l'assistente"}
              </button>
            </div>
          `
          : ""
      }
    </section>

    <section class="settings-card" aria-labelledby="set-ai-title">
      <div class="settings-card-head">
        <div>
          <h2 id="set-ai-title" class="settings-card-title">Istruzioni e firma email</h2>
          <div class="settings-hint">Spiega a parole tue come vuoi che l'assistente scriva le risposte ai clienti.</div>
        </div>
      </div>

      <div class="field-group">
        <label class="settings-eyebrow" for="cfg-istruzioni-ai">Come deve scrivere l'assistente</label>
        <textarea
          id="cfg-istruzioni-ai"
          class="field-textarea"
          style="min-height:105px;"
          data-config-field="istruzioni_ai"
          placeholder="Es. Dai del Lei ai nuovi clienti e del tu ai clienti storici. Se la richiesta è vaga fai 3 domande mirate e proponi una chiamata di 15 minuti."
        >${esc(cf.istruzioni_ai)}</textarea>
      </div>

      <div class="field-group">
        <label class="settings-eyebrow" for="cfg-firma-email">Firma email</label>
        <textarea
          id="cfg-firma-email"
          class="field-textarea"
          style="min-height:80px;"
          data-config-field="firma_email"
          placeholder="Cordiali saluti,&#10;Segreteria - Nome Azienda&#10;Email: info@esempio.it"
        >${esc(cf.firma_email)}</textarea>
      </div>

      ${
        cf.stile_appreso
          ? `
            <div class="field-group">
              <label class="settings-eyebrow" for="cfg-stile-appreso">Stile appreso dai tuoi esempi</label>
              <textarea
                id="cfg-stile-appreso"
                class="field-textarea"
                style="min-height:72px;"
                data-config-field="stile_appreso"
              >${esc(cf.stile_appreso)}</textarea>
            </div>
          `
          : ""
      }

      <div class="settings-card-footer">
        <button type="button" class="btn btn-primary btn-sm" data-action="save-instructions-firma" ${s.savingInstructions ? "disabled" : ""}>
          ${s.savingInstructions ? "Salvataggio..." : "Salva istruzioni"}
        </button>
      </div>
    </section>
  `;
}

function renderSettingsRules() {
  const s = state.settings;
  const cf = s.configForm;
  const regime = String(cf.regime_fiscale_override || "RF01").toUpperCase();
  const isNoIva = ["RF19", "RF02", "ESENTE", "FUORI_CAMPO"].includes(regime);
  const regimeNotes = {
    RF19: "Nessuna IVA applicata (Operazione ai sensi della L. 190/2014 — Regime forfettario).",
    RF02: "Nessuna IVA applicata (Regime dei minimi D.L. 98/2011).",
    ESENTE: "Nessuna IVA applicata (Operazione esente art. 10 DPR 633/72).",
    FUORI_CAMPO: "Nessuna IVA applicata (Operazione non imponibile / fuori campo IVA).",
  };

  return `
    <section class="settings-card">
      <div class="settings-eyebrow">Intestazione documento Pro-Forma</div>
      <div class="field-grid">
        <div class="field-group">
          <label class="field-label" for="cfg-brand-title">Intestazione</label>
          <input id="cfg-brand-title" class="field-input" type="text" data-config-field="brand_title" value="${esc(cf.brand_title)}" />
        </div>
        <div class="field-group">
          <label class="field-label" for="cfg-brand-sub">Sottotitolo</label>
          <input id="cfg-brand-sub" class="field-input" type="text" data-config-field="brand_subtitle" value="${esc(cf.brand_subtitle)}" />
        </div>
        <div class="field-group">
          <label class="field-label" for="cfg-prefisso">Prefisso numerazione</label>
          <input id="cfg-prefisso" class="field-input" type="text" data-config-field="prefisso_numero" value="${esc(cf.prefisso_numero)}" placeholder="PREV" />
        </div>
      </div>

      <div class="settings-divider"></div>

      <div class="settings-eyebrow">Regime fiscale e IVA</div>
      <div class="field-grid">
        <div class="field-group">
          <label class="field-label" for="cfg-regime">Regime fiscale</label>
          <select id="cfg-regime" class="field-input" data-config-field="regime_fiscale_override">
            <option value="RF01" ${regime === "RF01" ? "selected" : ""}>Regime ordinario (con IVA)</option>
            <option value="RF19" ${regime === "RF19" ? "selected" : ""}>Regime forfettario (senza IVA)</option>
            <option value="RF02" ${regime === "RF02" ? "selected" : ""}>Regime dei minimi (senza IVA)</option>
            <option value="ESENTE" ${regime === "ESENTE" ? "selected" : ""}>Esente IVA (art. 10)</option>
            <option value="FUORI_CAMPO" ${regime === "FUORI_CAMPO" ? "selected" : ""}>Non imponibile / Fuori campo IVA</option>
          </select>
        </div>
        ${
          !isNoIva
            ? `
              <div class="field-group">
                <label class="field-label" for="cfg-iva">Aliquota IVA predefinita (%)</label>
                <input id="cfg-iva" class="field-input num-tabular" type="text" inputmode="decimal" data-config-field="aliquota_iva_default" value="${esc(cf.aliquota_iva_default)}" placeholder="22" />
              </div>
            `
            : ""
        }
      </div>

      ${
        isNoIva
          ? `
            <div class="settings-hint">${esc(regimeNotes[regime] || "Nessuna IVA applicata nei preventivi.")}</div>
            <div class="toggle-row">
              <div class="toggle-copy">
                <div class="toggle-title">Applica imposta di bollo (€ 2,00 oltre € 77,47)</div>
                <div class="settings-hint">Aggiunge automaticamente i 2,00 € di marca da bollo nel totale del Pro-Forma quando l'importo supera 77,47 €.</div>
              </div>
              <label class="switch-control" aria-label="Applica imposta di bollo">
                <input type="checkbox" data-action="toggle-bollo-forfettario" ${cf.bollo_forfettario_attivo ? "checked" : ""} />
                <span class="switch-track"></span>
              </label>
            </div>
          `
          : ""
      }

      <div class="settings-divider"></div>

      <div class="settings-eyebrow">Validità e soglie di controllo</div>
      <div class="field-grid">
        <div class="field-group">
          <label class="field-label" for="cfg-validita">Validità offerta (giorni)</label>
          <input id="cfg-validita" class="field-input num-tabular" type="number" min="1" max="365" data-config-field="validita_giorni" value="${esc(cf.validita_giorni)}" />
        </div>
        <div class="field-group">
          <label class="field-label" for="cfg-sconto">Sconto max senza blocco (%)</label>
          <input id="cfg-sconto" class="field-input num-tabular" type="text" inputmode="decimal" data-config-field="sconto_max_autonomo_pct" value="${esc(cf.sconto_max_autonomo_pct)}" />
        </div>
        <div class="field-group">
          <label class="field-label" for="cfg-followup">Ricontatto dopo invio (giorni)</label>
          <input id="cfg-followup" class="field-input num-tabular" type="number" min="1" max="90" data-config-field="followup_giorni_default" value="${esc(cf.followup_giorni_default)}" />
        </div>
        <div class="field-group">
          <label class="field-label" for="cfg-dup">Avviso duplicati entro (giorni)</label>
          <input id="cfg-dup" class="field-input num-tabular" type="number" min="1" max="365" data-config-field="duplicate_window_days" value="${esc(cf.duplicate_window_days)}" />
        </div>
      </div>

      <div class="settings-divider"></div>

      <div class="settings-eyebrow">Condizioni di pagamento</div>
      <div class="field-group">
        <label class="field-label" for="cfg-pag-nuovo">Nuovo cliente</label>
        <input id="cfg-pag-nuovo" class="field-input" type="text" data-config-field="pagamento_nuovo_cliente" value="${esc(cf.pagamento_nuovo_cliente)}" />
      </div>
      <div class="field-group">
        <label class="field-label" for="cfg-pag-storico">Cliente abituale</label>
        <input id="cfg-pag-storico" class="field-input" type="text" data-config-field="pagamento_cliente_storico" value="${esc(cf.pagamento_cliente_storico)}" />
      </div>
      <div class="field-group">
        <label class="field-label" for="cfg-pag-insoluto">Cliente con pagamenti in sospeso</label>
        <input id="cfg-pag-insoluto" class="field-input" type="text" data-config-field="pagamento_insoluto" value="${esc(cf.pagamento_insoluto)}" />
      </div>

      <div class="settings-card-footer">
        <button type="button" class="btn btn-primary btn-sm" data-action="save-preventivi-config" ${s.savingConfig ? "disabled" : ""}>
          ${s.savingConfig ? "Salvataggio..." : "Salva regole"}
        </button>
      </div>
    </section>

    <div class="advanced-block">
      <button type="button" class="disclosure-btn" data-action="toggle-advanced-catalog">
        <span class="disclosure-chevron">${s.advancedCatalogOpen ? "▾" : "▸"}</span>
        <span>Avanzate: voci di listino rapide in memoria (${s.catalog.length})</span>
      </button>
      ${
        s.advancedCatalogOpen
          ? `
            <section class="settings-card" style="margin-top:8px;">
              <div class="settings-card-head">
                <div>
                  <h2 class="settings-card-title">Voci di listino rapide</h2>
                  <div class="settings-hint">Archivio opzionale per velocizzare i calcoli ricorrenti.</div>
                </div>
                <button type="button" class="btn btn-secondary btn-sm" data-action="open-new-catalog">
                  + Aggiungi voce
                </button>
              </div>
              ${s.editingCatalogId === "__new__" ? renderCatalogFormPanel() : ""}
              ${
                s.catalog.length === 0
                  ? `<div class="settings-hint">Nessuna voce rapida salvata.</div>`
                  : `
                    <div class="catalog-list">
                      ${s.catalog
                        .map((item) => {
                          const isActive = item.attivo !== false;
                          const isEditing = s.editingCatalogId === item.id;
                          const isConfirmDel = s.confirmDeleteCatalogId === item.id;
                          const busyToggle = state.busyIds.has(`cat:${item.id}`);
                          const busyDel = state.busyIds.has(`cat-del:${item.id}`);
                          return `
                            <div class="catalog-row ${isActive ? "" : "is-inactive"}">
                              <div class="catalog-row-main">
                                <div class="catalog-row-info">
                                  <div class="catalog-name">${esc(item.nome || "Voce senza nome")}</div>
                                  <div class="catalog-meta">
                                    ${item.categoria ? `<span>${esc(item.categoria)}</span> · ` : ""}${item.codice ? `<span>${esc(item.codice)}</span> · ` : ""}<span>${esc(unitLabel(item.unita_misura))}</span> · <span>IVA ${esc(item.aliquota_iva ?? 22)}%</span>
                                  </div>
                                </div>
                                <div class="catalog-row-right">
                                  <div class="catalog-price num-tabular">${esc(formatCurrency(item.prezzo_unitario))}</div>
                                  <div class="actions-row">
                                    <label class="switch-control is-compact" title="${isActive ? "Disattiva voce" : "Attiva voce"}">
                                      <input type="checkbox" data-action="toggle-catalog-active" data-catalog-id="${esc(item.id)}" ${isActive ? "checked" : ""} ${busyToggle ? "disabled" : ""} />
                                      <span class="switch-track"></span>
                                    </label>
                                    <button type="button" class="btn btn-ghost btn-sm" data-action="edit-catalog-item" data-catalog-id="${esc(item.id)}">Modifica</button>
                                    ${
                                      isConfirmDel
                                        ? `
                                          <span class="inline-confirm-bar">
                                            <span class="inline-confirm-label">Eliminare?</span>
                                            <button type="button" class="btn btn-danger btn-sm" data-action="confirm-delete-catalog" data-catalog-id="${esc(item.id)}" ${busyDel ? "disabled" : ""}>${busyDel ? "..." : "Sì"}</button>
                                            <button type="button" class="btn btn-ghost btn-sm" data-action="cancel-delete-catalog">No</button>
                                          </span>
                                        `
                                        : `<button type="button" class="btn btn-danger-ghost btn-sm" data-action="request-delete-catalog" data-catalog-id="${esc(item.id)}">Elimina</button>`
                                    }
                                  </div>
                                </div>
                              </div>
                              ${isEditing ? renderCatalogFormPanel() : ""}
                            </div>
                          `;
                        })
                        .join("")}
                    </div>
                  `
              }
            </section>
          `
          : ""
      }
    </div>
  `;
}

function renderSettingsTab() {
  const s = state.settings;
  if (s.loading && !s.loaded) {
    return `
      <div class="desk-scroll">
        <div class="empty-state">
          <div class="empty-title">Caricamento impostazioni...</div>
          <div>Recupero di regole, file collegati e istruzioni in corso.</div>
        </div>
      </div>
    `;
  }

  const sec = s.section || "automation";
  const secHtml =
    sec === "assets"
      ? renderSettingsAssets()
      : sec === "rules"
      ? renderSettingsRules()
      : renderSettingsAutomation();

  return `
    <div class="desk-scroll">
      <div class="settings-page">
        <div class="settings-subnav" role="tablist" aria-label="Categorie impostazioni">
          <button
            type="button"
            role="tab"
            class="settings-subnav-btn ${sec === "automation" ? "is-active" : ""}"
            aria-selected="${sec === "automation" ? "true" : "false"}"
            data-action="switch-settings-section"
            data-settings-section="automation"
          >
            <span class="status-dot ${s.watcherForm.enabled ? "is-success" : "is-neutral"}"></span>
            <span>Automazione</span>
          </button>
          <button
            type="button"
            role="tab"
            class="settings-subnav-btn ${sec === "assets" ? "is-active" : ""}"
            aria-selected="${sec === "assets" ? "true" : "false"}"
            data-action="switch-settings-section"
            data-settings-section="assets"
          >Fonti e Stile AI</button>
          <button
            type="button"
            role="tab"
            class="settings-subnav-btn ${sec === "rules" ? "is-active" : ""}"
            aria-selected="${sec === "rules" ? "true" : "false"}"
            data-action="switch-settings-section"
            data-settings-section="rules"
          >Regole e Pro-Forma</button>
        </div>

        ${s.error ? `<div class="alert-note is-critico">${esc(s.error)}</div>` : ""}
        ${secHtml}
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
          <div class="empty-title">Caricamento Preventivi Automatici...</div>
          <div>Recupero di preventivi e bozze in corso.</div>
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

  const bodyHtml = state.activeTab === "settings" ? renderSettingsTab() : renderDraftsTab();

  rootEl.innerHTML = `
    <header class="desk-header">
      <div class="desk-header-bar">
        <h1 class="desk-title">Preventivi Automatici</h1>
        <div class="desk-header-right">
          <button
            type="button"
            class="btn btn-ghost btn-icon"
            data-action="refresh-desk"
            title="Aggiorna"
            aria-label="Aggiorna dati"
            ${state.loading || state.settings.loading ? "disabled" : ""}
          >↻</button>
        </div>
      </div>
      <nav class="nav-tabs" role="tablist" aria-label="Sezioni Preventivi Automatici">
        <button
          type="button"
          role="tab"
          class="nav-tab ${state.activeTab === "drafts" ? "is-active" : ""}"
          aria-selected="${state.activeTab === "drafts" ? "true" : "false"}"
          data-action="switch-tab"
          data-tab="drafts"
        >Bozze &amp; Preventivi</button>
        <button
          type="button"
          role="tab"
          class="nav-tab ${state.activeTab === "settings" ? "is-active" : ""}"
          aria-selected="${state.activeTab === "settings" ? "true" : "false"}"
          data-action="switch-tab"
          data-tab="settings"
        >Impostazioni</button>
      </nav>
    </header>

    <main class="desk-body">
      ${
        state.error
          ? `<div style="padding:14px 20px 0 20px;"><div class="alert-note is-critico">${esc(state.error)}</div></div>`
          : ""
      }
      ${bodyHtml}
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

  if (target.dataset.watcherField) {
    state.settings.watcherForm[target.dataset.watcherField] = target.value;
    return;
  }

  if (target.dataset.configField) {
    state.settings.configForm[target.dataset.configField] = target.value;
    return;
  }

  if (target.dataset.catalogField && state.settings.catalogForm) {
    state.settings.catalogForm[target.dataset.catalogField] = target.value;
    return;
  }

  if (target.dataset.templateField && state.settings.templateForm) {
    state.settings.templateForm[target.dataset.templateField] = target.value;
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

rootEl.addEventListener("change", async (event) => {
  const target = event.target;
  if (!(target instanceof HTMLElement)) return;
  if (target instanceof HTMLInputElement && target.dataset.action === "toggle-confirm-check" && state.confirmModal) {
    state.confirmModal.checked = target.checked;
    render();
    return;
  }
  if (target instanceof HTMLInputElement && target.dataset.action === "settings-watcher-toggle") {
    state.settings.watcherForm.enabled = target.checked;
    render();
    return;
  }
  if (target instanceof HTMLSelectElement && target.dataset.watcherField) {
    state.settings.watcherForm[target.dataset.watcherField] = target.value;
    return;
  }
  if (target instanceof HTMLInputElement && target.type === "checkbox" && target.dataset.catalogField && state.settings.catalogForm) {
    state.settings.catalogForm[target.dataset.catalogField] = target.checked;
    return;
  }
  if (target instanceof HTMLSelectElement && target.dataset.catalogField && state.settings.catalogForm) {
    state.settings.catalogForm[target.dataset.catalogField] = target.value;
    return;
  }
  if (target instanceof HTMLInputElement && target.type === "checkbox" && target.dataset.templateField && state.settings.templateForm) {
    state.settings.templateForm[target.dataset.templateField] = target.checked;
    return;
  }
  if (target instanceof HTMLInputElement && target.dataset.action === "toggle-catalog-active") {
    const catId = target.dataset.catalogId;
    if (catId) await handleToggleCatalogItemActive(catId);
    return;
  }
  if (target instanceof HTMLInputElement && target.dataset.action === "toggle-sent-history") {
    state.settings.configForm.usa_storico_email_inviate = target.checked;
    await saveAssetsConfigNow(
      target.checked
        ? "Apprendimento da email inviate attivato."
        : "Apprendimento da email inviate disattivato."
    );
    return;
  }
  if (target instanceof HTMLSelectElement && target.dataset.configField === "regime_fiscale_override") {
    const val = String(target.value || "RF01").toUpperCase();
    state.settings.configForm.regime_fiscale_override = val;
    if (["RF19", "RF02", "ESENTE"].includes(val)) {
      state.settings.configForm.bollo_forfettario_attivo = true;
    } else if (val === "FUORI_CAMPO") {
      state.settings.configForm.bollo_forfettario_attivo = false;
    }
    render();
    return;
  }
  if (target instanceof HTMLInputElement && target.dataset.action === "toggle-bollo-forfettario") {
    state.settings.configForm.bollo_forfettario_attivo = target.checked;
    render();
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
    if (nextTab && ["drafts", "settings"].includes(nextTab) && nextTab !== state.activeTab) {
      if (state.editorDirty) await saveDraftNow();
      state.confirmDeleteDraftId = null;
      state.activeTab = nextTab;
      state.mobileView = "list";
      render();
      if (nextTab === "settings" && !state.settings.loaded && !state.settings.loading) {
        await loadSettingsData();
      }
      syncModelContext(
        nextTab === "settings"
          ? "L'utente sta configurando le impostazioni di Preventivi Automatici (controllo automatico email, listino prezzi, regole commerciali e modelli di testo)."
          : "L'utente sta consultando in Preventivi Automatici la sezione Bozze e Preventivi."
      );
    }
    return;
  }

  if (action === "refresh-desk") {
    if (state.activeTab === "settings") {
      await loadSettingsData();
      showToast("Impostazioni aggiornate", "info");
      return;
    }
    if (state.editorDirty) await saveDraftNow();
    await loadDeskData({ tab: "all" });
    showToast("Preventivi aggiornati", "info");
    return;
  }

  if (action === "settings-watcher-mode") {
    const mode = target.dataset.mode;
    if (mode === "notify_and_wakeup" || mode === "notify_only") {
      state.settings.watcherForm.action = mode;
      render();
    }
    return;
  }

  if (action === "save-watcher-settings") {
    await handleSaveWatcherSettings();
    return;
  }

  if (action === "save-preventivi-config") {
    await handleSavePreventiviConfig();
    return;
  }

  if (action === "save-instructions-firma") {
    await handleSaveInstructionsAndFirma();
    return;
  }

  if (action === "switch-settings-section") {
    const sec = target.dataset.settingsSection;
    if (sec && ["automation", "assets", "rules"].includes(sec)) {
      state.settings.section = sec;
      render();
    }
    return;
  }

  if (action === "browse-asset") {
    const targetKey = target.dataset.assetTarget || "listini";
    await handleBrowseAsset(targetKey);
    return;
  }

  if (action === "remove-asset") {
    const targetKey = target.dataset.assetTarget || "listini";
    const assetPath = target.dataset.assetPath || "";
    if (assetPath) await handleRemoveAsset(targetKey, assetPath);
    return;
  }

  if (action === "open-asset-file") {
    const assetPath = target.dataset.assetPath || "";
    if (assetPath) await handleOpenAttachment({ path: assetPath, name: assetPath.split(/[\\/]/).pop() }, `asset:${assetPath}`);
    return;
  }

  if (action === "study-assets-assistant") {
    const cf = state.settings.configForm;
    const listini = (cf.asset_listini || []).join(", ");
    const esempi = (cf.asset_esempi_preventivi || []).join(", ");
    const msg =
      listini || esempi
        ? `Studia gli asset che ho collegato in Preventivi Automatici (listini: ${listini || "nessuno"}; preventivi/esempi: ${esempi || "nessuno"}) per apprendere i miei prezzi, condizioni e stile di scrittura delle email di preventivo.`
        : "Aiutami a configurare gli asset (listino prezzi e preventivi passati) per i miei preventivi automatici.";
    await askAssistant(msg);
    return;
  }

  if (action === "toggle-advanced-catalog") {
    state.settings.advancedCatalogOpen = !state.settings.advancedCatalogOpen;
    render();
    return;
  }

  if (action === "open-new-catalog") {
    openCatalogForm(null);
    return;
  }

  if (action === "edit-catalog-item") {
    const catId = target.dataset.catalogId;
    const item = state.settings.catalog.find((it) => it.id === catId);
    if (item) openCatalogForm(item);
    return;
  }

  if (action === "cancel-catalog-form") {
    state.settings.editingCatalogId = null;
    state.settings.catalogForm = null;
    render();
    return;
  }

  if (action === "save-catalog-item") {
    await handleSaveCatalogItem();
    return;
  }

  if (action === "request-delete-catalog") {
    state.settings.confirmDeleteCatalogId = target.dataset.catalogId || null;
    render();
    return;
  }

  if (action === "cancel-delete-catalog") {
    state.settings.confirmDeleteCatalogId = null;
    render();
    return;
  }

  if (action === "confirm-delete-catalog") {
    const catId = target.dataset.catalogId;
    if (catId) await handleDeleteCatalogItem(catId);
    return;
  }

  if (action === "import-catalog-assistant") {
    await askAssistant(
      "Vorrei importare o aggiornare il mio listino prezzi per i preventivi automatici. Posso allegarti un file PDF/Excel oppure dettarti le voci."
    );
    return;
  }

  if (action === "toggle-template-editor") {
    const tplId = target.dataset.templateId;
    if (tplId) openTemplateEditor(tplId);
    return;
  }

  if (action === "close-template-editor") {
    state.settings.expandedTemplateId = null;
    state.settings.templateForm = null;
    render();
    return;
  }

  if (action === "save-template-item") {
    await handleSaveTemplateItem();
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
  if (["drafts", "settings"].includes(requestedTab)) {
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
