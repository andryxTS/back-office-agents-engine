import {
  App,
  applyDocumentTheme,
  applyHostStyleVariables,
  applyHostFonts,
} from "@modelcontextprotocol/ext-apps";

const app = new App({
  name: "Scadenze & Ordini",
  version: "1.0.0",
});

const RESET_PHRASE = "RIPRISTINA DEMO";

const state = {
  viewMode: "loading", // "loading" | "inline_card" | "cruscotto"
  activeTab: "anomalies", // "anomalies" | "entries" | "cashflow" | "actions"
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

  // Scenario & controls
  scenario: {
    source: "",
    label: "",
    companyName: "",
    referenceDate: "",
    phase: null,
    isDemoSandbox: false,
    writebackTarget: "Prospetto contabile",
  },
  availableScenarios: [],

  // Data
  kpis: {
    openCredits: 0,
    realOverdue: 0,
    realOverdueCount: 0,
    falseInsolventsCount: 0,
    falseInsolventsAmount: 0,
    partialsAndCumulativeCount: 0,
    partialsAndCumulativeAmount: 0,
    suppliersReadyAmount: 0,
    suppliersReadyCount: 0,
    netCashflow30: 0,
    cashflow30Status: "POSITIVO",
  },
  counts: {
    anomalies: 0,
    entries: 0,
    cashflowItems: 0,
    actionsReady: 0,
  },
  topAnomalies: [],
  anomalies: [],
  entries: [],
  cashflow: {},
  sepaApproved: [],
  sepaBlocked: [],
  whatsappBoxes: [],
  readyOutputs: {
    drafts: [],
    sepa: null,
    report: null,
    extraFiles: [],
  },
  quickLinks: {
    primaryDocPath: "",
    primaryDocLabel: "",
    gsheetId: "",
    gsheetLabel: "",
    splitLeft: "",
    splitRight: "",
    splitLabel: "",
  },

  // UI selection & filters
  selectedAnomalyId: null,
  selectedEntryId: null,
  entrySearch: "",
  entryFilter: "all", // "all" | "da_verificare" | "falsi_insoluti" | "scadute" | "fornitori" | "riconciliate"
  cashflowHorizon: "30", // "7" | "15" | "30"

  // Busy actions
  busyAction: "",

  // Modals
  writebackModal: null, // { docIds, newStatus, targetLabel, counterparty, summary, checked, submitting, error }
  resetModal: null, // { checked, phrase, submitting, error }
};

let toastTimer = null;
let lastContextText = "";

const rootEl = document.getElementById("app");

// ---------------------------------------------------------------------------
// Helpers: escaping, payload extraction, formatting (Zero-Tech Italian)
// ---------------------------------------------------------------------------

function esc(value) {
  return String(value ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function sanitizeUserText(text) {
  if (!text) return "";
  return String(text)
    .replace(/\b[A-Z]{3,5}-[A-Z]{2,5}-\d+\b/g, "Segnalazione")
    .replace(/\bapply_match\b/gi, "aggiornamento stato")
    .trim();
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

function extractErrorMessage(
  result,
  fallback = "Si è verificato un problema imprevisto. Riprova tra poco."
) {
  if (!result) return fallback;
  const payload = extractPayload(result);
  if (payload && typeof payload.error === "string" && payload.error.trim()) {
    return sanitizeUserText(payload.error.trim());
  }
  if (
    payload &&
    typeof payload.message === "string" &&
    payload.ok === false &&
    payload.message.trim()
  ) {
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

function toNum(val, fallback = 0) {
  if (typeof val === "number" && Number.isFinite(val)) return val;
  if (typeof val === "string") {
    const cleaned = val
      .replace(/€/g, "")
      .replace(/EUR/gi, "")
      .replace(/\s+/g, "")
      .replace(/\.(?=\d{3}(?:[.,]|$))/g, "")
      .replace(",", ".");
    const n = Number(cleaned);
    if (Number.isFinite(n)) return n;
  }
  return fallback;
}

function formatEur(val) {
  if (val === null || val === undefined || val === "") return "0,00 €";
  const num = toNum(val, NaN);
  if (!Number.isFinite(num)) return String(val);
  const neg = num < 0;
  const abs = Math.abs(num);
  const [whole, frac] = abs.toFixed(2).split(".");
  const grouped = whole.replace(/\B(?=(\d{3})+(?!\d))/g, ".");
  return `${neg ? "-" : ""}${grouped},${frac} €`;
}

function formatDateIt(val) {
  if (!val) return "";
  const str = String(val).trim();
  if (!str) return "";
  const m = str.match(/^(\d{4})-(\d{2})-(\d{2})/);
  if (m) {
    return `${m[3]}/${m[2]}/${m[1]}`;
  }
  return str;
}

function normalizeSeverity(raw) {
  const s = String(raw || "info").toLowerCase();
  if (s.includes("crit") || s.includes("dang") || s.includes("urg")) return "critico";
  if (s.includes("alt") || s.includes("high") || s.includes("warn")) return "alto";
  if (s.includes("med")) return "medio";
  return "info";
}

function severityMeta(sev) {
  switch (sev) {
    case "critico":
      return { label: "Critico", dot: "is-danger", order: 0 };
    case "alto":
      return { label: "Alto", dot: "is-warning", order: 1 };
    case "medio":
      return { label: "Medio", dot: "is-info", order: 2 };
    default:
      return { label: "Info", dot: "is-neutral", order: 3 };
  }
}

function cashflowStatusMeta(raw) {
  const s = String(raw || "POSITIVO").toUpperCase();
  if (s.includes("CRIT")) return { label: "Critico", dot: "is-danger" };
  if (s.includes("ATT") || s.includes("WARN")) {
    return { label: "Attenzione", dot: "is-warning" };
  }
  return { label: "Positivo", dot: "is-success" };
}

function normalizeScenario(raw) {
  const s = raw && typeof raw === "object" ? raw : {};
  const phaseRaw = s.phase ?? s.currentPhase ?? s.current_phase ?? null;
  const phase =
    phaseRaw === null || phaseRaw === undefined || phaseRaw === ""
      ? null
      : Number(phaseRaw);
  return {
    source: String(s.source || s.id || s.key || s.profileName || s.profile_name || ""),
    label: sanitizeUserText(s.label || s.name || s.title || s.profileLabel || "Prospetto attivo"),
    companyName: sanitizeUserText(
      s.companyName || s.company_name || s.company?.name || ""
    ),
    referenceDate: String(s.referenceDate || s.reference_date || s.date || ""),
    phase: Number.isFinite(phase) ? phase : null,
    isDemoSandbox: Boolean(s.isDemoSandbox ?? s.is_demo_sandbox ?? s.isDemo ?? false),
    writebackTarget: sanitizeUserText(
      s.writebackTarget || s.writeback_target || s.targetLabel || "Prospetto contabile"
    ),
  };
}

function normalizeAvailableScenarios(list) {
  if (!Array.isArray(list)) return [];
  return list
    .map((item) => {
      if (!item || typeof item !== "object") return null;
      const id = String(item.id || item.source || item.key || "");
      if (!id) return null;
      return {
        id,
        label: sanitizeUserText(item.label || item.name || id),
        isDemoSandbox: Boolean(item.isDemoSandbox ?? item.is_demo_sandbox ?? false),
      };
    })
    .filter(Boolean);
}

function normalizeKpis(raw, cashflowMap) {
  const k = raw && typeof raw === "object" ? raw : {};
  const cf30 = cashflowMap?.["30"] || null;
  const net30 =
    k.netCashflow30 ??
    k.net_cashflow_30 ??
    k.cashflow30Net ??
    k.saldoPrevisto30gg ??
    (cf30 ? cf30.netCashflow : 0);
  const status30 =
    k.cashflow30Status ||
    k.cashflow_30_status ||
    k.cashflowStatus ||
    (cf30 ? cf30.status : "POSITIVO");
  return {
    openCredits: toNum(k.openCredits ?? k.open_credits ?? k.totalActiveOpen ?? 0),
    realOverdue: toNum(
      k.realOverdue ?? k.real_overdue ?? k.realOverdueAmount ?? k.real_overdue_amount ?? 0
    ),
    realOverdueCount: Number(
      k.realOverdueCount ?? k.real_overdue_count ?? k.overdueCount ?? 0
    ),
    falseInsolventsCount: Number(
      k.falseInsolventsCount ?? k.false_insolvents_count ?? k.falseInsolvents ?? 0
    ),
    falseInsolventsAmount: toNum(
      k.falseInsolventsAmount ?? k.false_insolvents_amount ?? 0
    ),
    partialsAndCumulativeCount: Number(
      k.partialsAndCumulativeCount ??
        k.partials_and_cumulative_count ??
        k.partialsCount ??
        0
    ),
    partialsAndCumulativeAmount: toNum(
      k.partialsAndCumulativeAmount ?? k.partials_and_cumulative_amount ?? 0
    ),
    suppliersReadyAmount: toNum(
      k.suppliersReadyAmount ??
        k.suppliers_ready_amount ??
        k.sepaApprovedAmount ??
        k.suppliersOutflows ??
        0
    ),
    suppliersReadyCount: Number(
      k.suppliersReadyCount ??
        k.suppliers_ready_count ??
        k.sepaApprovedCount ??
        0
    ),
    netCashflow30: toNum(net30),
    cashflow30Status: String(status30 || "POSITIVO").toUpperCase(),
  };
}

function normalizeAnomaly(raw, idx) {
  if (!raw || typeof raw !== "object") return null;
  const severity = normalizeSeverity(raw.severity || raw.level);
  const docRef = String(raw.docRef || raw.doc_ref || raw.docId || raw.doc_id || "");
  const rawDocIds = Array.isArray(raw.docIds)
    ? raw.docIds
    : Array.isArray(raw.doc_ids)
    ? raw.doc_ids
    : docRef
    ? [docRef]
    : [];
  const docIds = rawDocIds.map((d) => String(d || "").trim()).filter(Boolean);
  const splitLeft = String(raw.splitLeft || raw.split_left || "");
  const splitRight = String(raw.splitRight || raw.split_right || "");
  const canOpenSplit = Boolean(
    (raw.canOpenSplit ?? raw.can_open_split ?? false) || (splitLeft && splitRight)
  );
  return {
    id: String(raw.id || `anom-${idx}-${docRef || "item"}`),
    severity,
    title: sanitizeUserText(raw.title || "Verifica consigliata"),
    counterparty: sanitizeUserText(raw.counterparty || raw.counterparty_name || ""),
    docRef,
    docIds,
    amount: toNum(raw.amount, 0),
    hasAmount: raw.amount !== null && raw.amount !== undefined && raw.amount !== "",
    summary: sanitizeUserText(raw.summary || raw.description || raw.message || ""),
    actionRequired: sanitizeUserText(
      raw.actionRequired || raw.action_required || raw.recommendedAction || ""
    ),
    canWriteback: Boolean(raw.canWriteback ?? raw.can_writeback ?? false) && docIds.length > 0,
    writebackStatus: String(
      raw.writebackStatus || raw.writeback_status || raw.suggestedStatus || "Pagata"
    ),
    writebackTarget: sanitizeUserText(
      raw.writebackTarget || raw.writeback_target || ""
    ),
    canOpenSplit,
    splitLeft,
    splitRight,
    sourcePath: String(raw.sourcePath || raw.source_path || raw.docPath || raw.doc_path || ""),
    gsheetId: String(raw.gsheetId || raw.gsheet_id || ""),
  };
}

function classifyEntryStatus(entry) {
  const computed = String(entry.computedStatus || "").toLowerCase();
  const declared = String(entry.declaredStatus || "").toLowerCase();
  const isSupplier = entry.direction === "passiva";

  if (
    computed.includes("falso") ||
    computed.includes("false") ||
    (computed.includes("pagat") && declared !== "pagata" && declared !== "saldata")
  ) {
    return {
      label: entry.statusLabel || "Falso insoluto",
      dot: "is-warning",
      isFalseInsolvent: true,
      isNeedsCheck: true,
      isOverdue: false,
      isReconciled: false,
    };
  }
  if (computed.includes("cumulativ") || computed.includes("parzial") || computed.includes("accont")) {
    return {
      label: entry.statusLabel || "Parziale / cumulativo",
      dot: "is-info",
      isFalseInsolvent: false,
      isNeedsCheck: true,
      isOverdue: entry.daysOverdue > 0 && entry.residualAmount > 0,
      isReconciled: false,
    };
  }
  if (computed.includes("contest") || computed.includes("blocc")) {
    return {
      label: entry.statusLabel || "Bloccata",
      dot: "is-danger",
      isFalseInsolvent: false,
      isNeedsCheck: true,
      isOverdue: false,
      isReconciled: false,
    };
  }
  if (
    computed.includes("scadut") ||
    computed.includes("insolut") ||
    (entry.daysOverdue > 0 && entry.residualAmount > 0)
  ) {
    return {
      label: entry.statusLabel || (isSupplier ? "Fornitore in scadenza" : "Scaduta"),
      dot: "is-danger",
      isFalseInsolvent: false,
      isNeedsCheck: true,
      isOverdue: !isSupplier,
      isReconciled: false,
    };
  }
  if (computed.includes("pagat") || computed.includes("saldat") || computed.includes("riconciliat")) {
    return {
      label: entry.statusLabel || "Riconciliata",
      dot: "is-success",
      isFalseInsolvent: false,
      isNeedsCheck: false,
      isOverdue: false,
      isReconciled: true,
    };
  }
  return {
    label: entry.statusLabel || (isSupplier ? "Fornitore aperta" : "Aperta"),
    dot: "is-neutral",
    isFalseInsolvent: false,
    isNeedsCheck: false,
    isOverdue: false,
    isReconciled: false,
  };
}

function normalizeEntry(raw, idx) {
  if (!raw || typeof raw !== "object") return null;
  const inv = raw.invoice && typeof raw.invoice === "object" ? raw.invoice : raw;
  const docId = String(raw.docId || raw.doc_id || inv.doc_id || inv.docId || raw.id || `entry-${idx}`);
  const dirRaw = String(raw.direction || inv.direction || "attiva").toLowerCase();
  const direction = dirRaw.includes("passiv") || dirRaw.includes("fornit") ? "passiva" : "attiva";
  const paymentsRaw = Array.isArray(raw.matchedPayments)
    ? raw.matchedPayments
    : Array.isArray(raw.matched_payments)
    ? raw.matched_payments
    : [];
  const matchedPayments = paymentsRaw
    .map((p) => {
      if (!p || typeof p !== "object") return null;
      return {
        paymentId: String(p.paymentId || p.payment_id || p.id || ""),
        valueDate: String(p.valueDate || p.value_date || p.date || ""),
        amount: toNum(p.amount, 0),
        counterpartyHint: sanitizeUserText(p.counterpartyHint || p.counterparty_hint || ""),
        description: sanitizeUserText(p.description || p.causale || ""),
      };
    })
    .filter(Boolean);

  const entry = {
    id: String(raw.id || docId),
    docId,
    direction,
    docType: String(raw.docType || raw.doc_type || inv.doc_type || "fattura").toLowerCase(),
    counterparty: sanitizeUserText(
      raw.counterparty || raw.counterparty_name || inv.counterparty_name || "Controparte"
    ),
    counterpartyVat: String(raw.counterpartyVat || raw.counterparty_vat || inv.counterparty_vat || ""),
    issueDate: String(raw.issueDate || raw.issue_date || inv.issue_date || ""),
    dueDate: String(raw.dueDate || raw.due_date || inv.due_date || ""),
    orderRef: String(raw.orderRef || raw.order_ref || inv.order_ref || ""),
    declaredStatus: String(raw.declaredStatus || raw.declared_status || inv.declared_status || ""),
    computedStatus: String(raw.computedStatus || raw.computed_status || raw.status || ""),
    statusLabel: sanitizeUserText(raw.statusLabel || raw.status_label || ""),
    amountGross: toNum(raw.amountGross ?? raw.amount_gross ?? inv.amount_gross ?? raw.amount ?? 0),
    paidAmount: toNum(raw.paidAmount ?? raw.paid_amount ?? 0),
    residualAmount: toNum(raw.residualAmount ?? raw.residual_amount ?? 0),
    moraAmount: toNum(raw.moraAmount ?? raw.mora_amount ?? 0),
    totalDue: toNum(
      raw.totalDue ?? raw.total_due ?? raw.residualAmount ?? raw.residual_amount ?? 0
    ),
    daysOverdue: Number(raw.daysOverdue ?? raw.days_overdue ?? 0),
    escalationAction: sanitizeUserText(raw.escalationAction || raw.escalation_action || ""),
    reason: sanitizeUserText(raw.reason || raw.note || ""),
    matchedPayments,
    canWriteback: Boolean(raw.canWriteback ?? raw.can_writeback ?? false),
    writebackStatus: String(
      raw.writebackStatus || raw.writeback_status || raw.suggestedStatus || "Pagata"
    ),
    writebackDocIds: Array.isArray(raw.writebackDocIds)
      ? raw.writebackDocIds.map((d) => String(d || "").trim()).filter(Boolean)
      : Array.isArray(raw.writeback_doc_ids)
      ? raw.writeback_doc_ids.map((d) => String(d || "").trim()).filter(Boolean)
      : [],
    sourcePath: String(raw.sourcePath || raw.source_path || inv.source_ref || ""),
    splitLeft: String(raw.splitLeft || raw.split_left || ""),
    splitRight: String(raw.splitRight || raw.split_right || ""),
    gsheetId: String(raw.gsheetId || raw.gsheet_id || ""),
    filterTags: Array.isArray(raw.filterTags)
      ? raw.filterTags.map((t) => String(t).toLowerCase())
      : Array.isArray(raw.filter_tags)
      ? raw.filter_tags.map((t) => String(t).toLowerCase())
      : [],
  };
  entry.statusInfo = classifyEntryStatus(entry);
  return entry;
}

function normalizeCashflow(raw) {
  const out = {};
  if (!raw || typeof raw !== "object") return out;
  const entries = Array.isArray(raw)
    ? raw.map((item) => [String(item?.horizonDays || item?.horizon_days || "30"), item])
    : Object.entries(raw);

  for (const [key, val] of entries) {
    if (!val || typeof val !== "object") continue;
    const normKey = String(key).replace(/[^\d]/g, "") || String(val.horizonDays || val.horizon_days || "30");
    const itemsObj = val.items && typeof val.items === "object" ? val.items : {};
    const inflows = Array.isArray(val.inflows)
      ? val.inflows
      : Array.isArray(itemsObj.inflows)
      ? itemsObj.inflows
      : [];
    const suppliers = Array.isArray(val.suppliers)
      ? val.suppliers
      : Array.isArray(itemsObj.suppliers)
      ? itemsObj.suppliers
      : Array.isArray(itemsObj.outflows_suppliers)
      ? itemsObj.outflows_suppliers
      : [];
    const fixedDues = Array.isArray(val.fixedDues)
      ? val.fixedDues
      : Array.isArray(val.fixed_dues)
      ? val.fixed_dues
      : Array.isArray(itemsObj.fixedDues)
      ? itemsObj.fixedDues
      : Array.isArray(itemsObj.fixed_dues)
      ? itemsObj.fixed_dues
      : Array.isArray(itemsObj.recurring_dues)
      ? itemsObj.recurring_dues
      : [];

    out[normKey] = {
      horizonDays: Number(val.horizonDays ?? val.horizon_days ?? Number(normKey)),
      expectedInflows: toNum(val.expectedInflows ?? val.expected_inflows ?? 0),
      expectedOutflowsSuppliers: toNum(
        val.expectedOutflowsSuppliers ?? val.expected_outflows_suppliers ?? 0
      ),
      expectedOutflowsFixed: toNum(
        val.expectedOutflowsFixed ?? val.expected_outflows_fixed ?? 0
      ),
      netCashflow: toNum(val.netCashflow ?? val.net_cashflow ?? 0),
      status: String(val.status || "POSITIVO").toUpperCase(),
      inflows: inflows.map((it) => ({
        title: sanitizeUserText(it.counterparty || it.counterparty_name || it.title || "Incasso atteso"),
        docRef: String(it.docRef || it.doc_ref || it.doc_id || it.docId || ""),
        dueDate: String(it.dueDate || it.due_date || it.date || ""),
        amount: toNum(it.amount ?? it.residual_amount ?? 0),
      })),
      suppliers: suppliers.map((it) => ({
        title: sanitizeUserText(it.counterparty || it.counterparty_name || it.title || "Fornitore"),
        docRef: String(it.docRef || it.doc_ref || it.doc_id || it.docId || ""),
        dueDate: String(it.dueDate || it.due_date || it.date || ""),
        amount: toNum(it.amount ?? it.residual_amount ?? 0),
      })),
      fixedDues: fixedDues.map((it) => ({
        title: sanitizeUserText(it.title || it.description || "Scadenza fissa"),
        category: sanitizeUserText(it.category || ""),
        dueDate: String(it.dueDate || it.due_date || it.date || ""),
        amount: toNum(it.amount ?? 0),
      })),
    };
  }
  return out;
}

function normalizeReadyOutputs(raw) {
  const result = { drafts: [], sepa: null, report: null, extraFiles: [] };
  if (!raw) return result;
  if (Array.isArray(raw)) {
    for (const item of raw) {
      if (!item || typeof item !== "object") continue;
      const p = String(item.path || item.file || "");
      const label = sanitizeUserText(item.label || item.name || (p ? p.split(/[\\/]/).pop() : "Documento"));
      const kind = String(item.kind || item.type || "").toLowerCase();
      const view = String(item.view || "");
      if (kind === "sepa" || view === "sepa") {
        result.sepa = {
          file: p,
          label,
          count: Number(item.count ?? 0),
          total: toNum(item.total ?? item.amount ?? 0),
        };
      } else if (kind === "draft" || kind === "email" || kind === "pec" || p.toLowerCase().endsWith(".eml")) {
        result.drafts.push({
          label,
          path: p,
          counterparty: sanitizeUserText(item.counterparty || ""),
          subject: sanitizeUserText(item.subject || ""),
          kind: kind || "email",
        });
      } else {
        result.extraFiles.push({ label, path: p, view });
      }
    }
    return result;
  }

  if (typeof raw === "object") {
    const rawDrafts = Array.isArray(raw.drafts)
      ? raw.drafts
      : Array.isArray(raw.email_drafts)
      ? raw.email_drafts
      : [];
    result.drafts = rawDrafts
      .map((d) => {
        if (typeof d === "string") {
          return {
            label: d.split(/[\\/]/).pop() || "Bozza email",
            path: d,
            counterparty: "",
            subject: "",
            kind: "email",
          };
        }
        if (!d || typeof d !== "object") return null;
        const p = String(d.path || d.file || d.eml_path || "");
        return {
          label: sanitizeUserText(
            d.label || d.name || (p ? p.split(/[\\/]/).pop() : "Bozza email")
          ),
          path: p,
          counterparty: sanitizeUserText(d.counterparty || d.recipient || ""),
          subject: sanitizeUserText(d.subject || ""),
          kind: String(d.kind || (d.isPec ? "pec" : "email")),
        };
      })
      .filter((d) => d && d.path);

    const sepaObj = raw.sepa || raw.sepa_file || raw.sepaDistinta || null;
    if (typeof sepaObj === "string" && sepaObj.trim()) {
      result.sepa = {
        file: sepaObj.trim(),
        label: "Verifica distinta bonifici",
        count: 0,
        total: 0,
      };
    } else if (sepaObj && typeof sepaObj === "object" && (sepaObj.file || sepaObj.path)) {
      result.sepa = {
        file: String(sepaObj.file || sepaObj.path),
        label: sanitizeUserText(sepaObj.label || "Verifica distinta bonifici"),
        count: Number(sepaObj.count ?? 0),
        total: toNum(sepaObj.total ?? sepaObj.amount ?? 0),
      };
    }

    const repObj = raw.report || null;
    if (typeof repObj === "string" && repObj.trim()) {
      result.report = { path: repObj.trim(), label: "Apri riepilogo completo" };
    } else if (repObj && typeof repObj === "object" && (repObj.path || repObj.file)) {
      result.report = {
        path: String(repObj.path || repObj.file),
        label: sanitizeUserText(repObj.label || "Apri riepilogo completo"),
      };
    }

    if (Array.isArray(raw.extraFiles)) {
      result.extraFiles = raw.extraFiles
        .map((f) =>
          f && (f.path || f.file)
            ? {
                label: sanitizeUserText(f.label || f.name || "Apri documento"),
                path: String(f.path || f.file),
                view: String(f.view || ""),
              }
            : null
        )
        .filter(Boolean);
    }
  }
  return result;
}

function normalizeQuickLinks(raw) {
  const q = raw && typeof raw === "object" ? raw : {};
  return {
    primaryDocPath: String(q.primaryDocPath || q.primary_doc_path || q.registryPath || ""),
    primaryDocLabel: sanitizeUserText(
      q.primaryDocLabel || q.primary_doc_label || "Apri prospetto principale"
    ),
    gsheetId: String(q.gsheetId || q.gsheet_id || ""),
    gsheetLabel: sanitizeUserText(
      q.gsheetLabel || q.gsheet_label || "Apri foglio online"
    ),
    splitLeft: String(q.splitLeft || q.split_left || ""),
    splitRight: String(q.splitRight || q.split_right || ""),
    splitLabel: sanitizeUserText(
      q.splitLabel || q.split_label || "Confronto affiancato Banca vs Registro"
    ),
  };
}

function normalizeSepaRows(list) {
  if (!Array.isArray(list)) return [];
  return list
    .map((item) => {
      if (!item || typeof item !== "object") return null;
      return {
        docId: String(item.docId || item.doc_id || ""),
        counterparty: sanitizeUserText(item.counterparty || item.counterparty_name || "Fornitore"),
        amount: toNum(item.amount ?? item.amount_gross ?? item.residual_amount ?? 0),
        dueDate: String(item.dueDate || item.due_date || ""),
        iban: String(item.iban || ""),
        reason: sanitizeUserText(item.reason || item.note || ""),
      };
    })
    .filter(Boolean);
}

function normalizeWhatsappBoxes(list) {
  if (!Array.isArray(list)) return [];
  return list
    .map((item, idx) => {
      if (!item || typeof item !== "object") return null;
      const text = sanitizeUserText(item.text || item.message || item.body || "");
      if (!text) return null;
      return {
        id: String(item.id || `wa-${idx}`),
        counterparty: sanitizeUserText(item.counterparty || item.counterparty_name || "Cliente"),
        docRef: String(item.docRef || item.doc_ref || item.doc_id || ""),
        phone: String(item.phone || item.whatsapp || ""),
        text,
      };
    })
    .filter(Boolean);
}

function showToast(text, tone = "info") {
  state.toast = { text: sanitizeUserText(text), tone };
  renderToastOnly();
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => {
    state.toast = null;
    renderToastOnly();
  }, 3400);
}

// ---------------------------------------------------------------------------
// Host theme, styles & model context bridge (strict capability gating)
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
  try {
    await app.sendMessage({
      role: "user",
      content: [{ type: "text", text: sanitizeUserText(promptText) }],
    });
    showToast("Richiesta inviata all'assistente.", "info");
  } catch (err) {
    showToast(
      extractErrorMessage(err, "Impossibile inviare la richiesta all'assistente."),
      "error"
    );
  }
}

// ---------------------------------------------------------------------------
// Data application & Server tool calls
// ---------------------------------------------------------------------------

function applyPayload(payload) {
  if (!payload || typeof payload !== "object") return;
  state.receivedInitialResult = true;
  state.error = "";
  state.loading = false;

  if (payload.scenario) {
    state.scenario = normalizeScenario(payload.scenario);
  }
  if (Array.isArray(payload.availableScenarios)) {
    state.availableScenarios = normalizeAvailableScenarios(payload.availableScenarios);
  }

  state.cashflow = normalizeCashflow(payload.cashflow);
  if (!state.cashflow[state.cashflowHorizon]) {
    if (state.cashflow["30"]) state.cashflowHorizon = "30";
    else {
      const keys = Object.keys(state.cashflow);
      if (keys.length > 0) state.cashflowHorizon = keys[0];
    }
  }

  state.kpis = normalizeKpis(payload.kpis, state.cashflow);

  const rawAnoms = Array.isArray(payload.anomalies)
    ? payload.anomalies
    : Array.isArray(payload.topAnomalies)
    ? payload.topAnomalies
    : [];
  const sortedAnoms = rawAnoms
    .map(normalizeAnomaly)
    .filter(Boolean)
    .sort((a, b) => severityMeta(a.severity).order - severityMeta(b.severity).order);

  state.anomalies = sortedAnoms;
  state.topAnomalies = Array.isArray(payload.topAnomalies)
    ? payload.topAnomalies
        .map(normalizeAnomaly)
        .filter(Boolean)
        .sort((a, b) => severityMeta(a.severity).order - severityMeta(b.severity).order)
    : sortedAnoms.slice(0, 3);

  if (Array.isArray(payload.entries)) {
    state.entries = payload.entries.map(normalizeEntry).filter(Boolean);
  }

  if (Array.isArray(payload.sepaApproved)) {
    state.sepaApproved = normalizeSepaRows(payload.sepaApproved);
  }
  if (Array.isArray(payload.sepaBlocked)) {
    state.sepaBlocked = normalizeSepaRows(payload.sepaBlocked);
  }
  if (Array.isArray(payload.whatsappBoxes)) {
    state.whatsappBoxes = normalizeWhatsappBoxes(payload.whatsappBoxes);
  }
  if (payload.readyOutputs !== undefined) {
    state.readyOutputs = normalizeReadyOutputs(payload.readyOutputs);
  }
  if (payload.quickLinks !== undefined) {
    state.quickLinks = normalizeQuickLinks(payload.quickLinks);
  }

  const actionsReadyCount =
    state.readyOutputs.drafts.length +
    (state.readyOutputs.sepa ? 1 : 0) +
    state.whatsappBoxes.length;

  const activeCf = state.cashflow[state.cashflowHorizon];
  const cfCount = activeCf
    ? activeCf.inflows.length + activeCf.suppliers.length + activeCf.fixedDues.length
    : 0;

  const incomingCounts = payload.counts && typeof payload.counts === "object" ? payload.counts : {};
  state.counts = {
    anomalies: Number(incomingCounts.anomalies ?? state.anomalies.length),
    entries: Number(incomingCounts.entries ?? state.entries.length),
    cashflowItems: Number(incomingCounts.cashflowItems ?? incomingCounts.cashflow ?? cfCount),
    actionsReady: Number(incomingCounts.actionsReady ?? incomingCounts.actions ?? actionsReadyCount),
  };

  const mode = String(payload.viewMode || "").toLowerCase();
  if (mode === "inline_card" || (Array.isArray(payload.topAnomalies) && !Array.isArray(payload.entries))) {
    state.viewMode = "inline_card";
    syncModelContext(
      `Scheda rapida Riconciliazione attiva (${state.scenario.label}${
        state.scenario.companyName ? ` — ${state.scenario.companyName}` : ""
      }): ${state.counts.anomalies} anomalie rilevate, scaduto reale ${formatEur(state.kpis.realOverdue)}.`
    );
    render();
    return;
  }

  state.viewMode = "cruscotto";

  if (payload.tab && ["anomalies", "entries", "cashflow", "actions"].includes(payload.tab)) {
    state.activeTab = payload.tab;
  }
  if (
    payload.filter &&
    ["all", "da_verificare", "falsi_insoluti", "scadute", "fornitori", "riconciliate"].includes(
      payload.filter
    )
  ) {
    state.entryFilter = payload.filter;
  }

  if (payload.selected_id) {
    const sel = String(payload.selected_id);
    const entryMatch = state.entries.find((e) => e.id === sel || e.docId === sel);
    if (entryMatch) {
      state.selectedEntryId = entryMatch.id;
      state.mobileView = "detail";
    } else {
      const anomMatch = state.anomalies.find((a) => a.id === sel || a.docRef === sel);
      if (anomMatch) state.selectedAnomalyId = anomMatch.id;
    }
  } else if (state.entries.length > 0) {
    const stillExists = state.entries.some((e) => e.id === state.selectedEntryId);
    if (!stillExists && window.innerWidth >= 700) {
      state.selectedEntryId = state.entries[0].id;
    } else if (!stillExists) {
      state.selectedEntryId = null;
      state.mobileView = "list";
    }
  } else {
    state.selectedEntryId = null;
    state.mobileView = "list";
  }

  render();
}

async function loadRecData(options = {}) {
  const source = options.source !== undefined ? options.source : state.scenario.source;
  const phase = options.phase !== undefined ? options.phase : state.scenario.phase;

  state.loading = true;
  state.error = "";
  render();

  const args = {};
  if (source) args.source = source;
  if (phase !== null && phase !== undefined && phase !== "") {
    args.phase = Number(phase);
  }

  try {
    const res = await app.callServerTool({
      name: "bo_app_rec_load",
      arguments: args,
    });
    const payload = extractPayload(res);
    if (res?.isError || !payload || payload.ok === false) {
      state.error = extractErrorMessage(
        res,
        "Impossibile caricare i dati di riconciliazione."
      );
      if (state.viewMode === "loading") state.viewMode = "cruscotto";
    } else {
      applyPayload(payload);
      if (options.toastSuccess) {
        showToast(options.toastSuccess, "success");
      }
    }
  } catch (err) {
    state.error = extractErrorMessage(
      err,
      "Impossibile caricare i dati di riconciliazione."
    );
    if (state.viewMode === "loading") state.viewMode = "cruscotto";
  } finally {
    state.loading = false;
    render();
  }
}

async function openDoc(opts) {
  const args = {};
  if (opts.left && opts.right) {
    args.left = opts.left;
    args.right = opts.right;
  } else if (opts.gsheet) {
    args.gsheet = opts.gsheet;
  } else if (opts.path) {
    args.path = opts.path;
  }
  if (opts.view) args.view = opts.view;

  if (!args.path && !args.gsheet && !(args.left && args.right)) {
    showToast("Documento non disponibile per l'anteprima.", "error");
    return false;
  }

  try {
    const res = await app.callServerTool({
      name: "bo_app_rec_open_doc",
      arguments: args,
    });
    const payload = extractPayload(res) || {};
    if (res?.isError || payload.ok === false || payload.offline === true) {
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
      showToast("Documento aggiornato nella Finestra di anteprima.", "success");
      return true;
    }

    if (payload.url && state.hostCaps.canOpenLinks) {
      try {
        const linkRes = await app.openLink({ url: payload.url });
        if (!linkRes?.isError) {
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
      showToast(
        "Documento caricato nella scheda Back-Office Document Suite in alto: selezionala per visualizzarlo.",
        "info"
      );
    } else {
      showToast(
        "Apri la scheda Back-Office Document Suite in alto per visualizzare il documento.",
        "info"
      );
    }
    return false;
  } catch (err) {
    showToast(
      extractErrorMessage(err, "Impossibile aprire il documento selezionato."),
      "error"
    );
    return false;
  }
}

async function runGenerateDrafts() {
  if (state.busyAction) return;
  state.busyAction = "drafts";
  render();
  const args = {};
  if (state.scenario.source) args.source = state.scenario.source;
  if (state.scenario.phase !== null && state.scenario.phase !== undefined) {
    args.phase = state.scenario.phase;
  }
  try {
    const res = await app.callServerTool({
      name: "bo_app_rec_generate_drafts",
      arguments: args,
    });
    const payload = extractPayload(res);
    if (res?.isError || payload?.ok === false) {
      showToast(
        extractErrorMessage(res, "Impossibile preparare le bozze email/PEC."),
        "error"
      );
    } else {
      const msg =
        payload?.message || "Bozze email/PEC preparate e pronte per la revisione (nessun invio automatico).";
      await loadRecData({ toastSuccess: msg });
    }
  } catch (err) {
    showToast(
      extractErrorMessage(err, "Errore durante la preparazione delle bozze."),
      "error"
    );
  } finally {
    state.busyAction = "";
    render();
  }
}

async function runGenerateSepa() {
  if (state.busyAction) return;
  state.busyAction = "sepa";
  render();
  const args = {};
  if (state.scenario.source) args.source = state.scenario.source;
  if (state.scenario.phase !== null && state.scenario.phase !== undefined) {
    args.phase = state.scenario.phase;
  }
  try {
    const res = await app.callServerTool({
      name: "bo_app_rec_generate_sepa",
      arguments: args,
    });
    const payload = extractPayload(res);
    if (res?.isError || payload?.ok === false) {
      showToast(
        extractErrorMessage(res, "Impossibile generare la distinta bonifici."),
        "error"
      );
    } else {
      const msg = payload?.message || "Distinta bonifici fornitori generata e pronta per la verifica.";
      await loadRecData({ toastSuccess: msg });
    }
  } catch (err) {
    showToast(
      extractErrorMessage(err, "Errore durante la generazione della distinta bonifici."),
      "error"
    );
  } finally {
    state.busyAction = "";
    render();
  }
}

function openWritebackModal({ docIds, newStatus, targetLabel, counterparty, summary }) {
  const cleanIds = (Array.isArray(docIds) ? docIds : [docIds])
    .map((d) => String(d || "").trim())
    .filter(Boolean);
  if (cleanIds.length === 0) {
    showToast("Nessun documento selezionato per l'aggiornamento.", "error");
    return;
  }
  state.writebackModal = {
    docIds: cleanIds,
    newStatus: newStatus || "Pagata",
    targetLabel: sanitizeUserText(
      targetLabel || state.scenario.writebackTarget || "Prospetto contabile"
    ),
    counterparty: sanitizeUserText(counterparty || ""),
    summary: sanitizeUserText(summary || ""),
    checked: false,
    submitting: false,
    error: "",
  };
  render();
}

async function confirmWritebackSubmit() {
  const modal = state.writebackModal;
  if (!modal || !modal.checked || modal.submitting) return;

  modal.submitting = true;
  modal.error = "";
  render();

  const args = {
    source: state.scenario.source || undefined,
    ...(state.scenario.phase !== null && state.scenario.phase !== undefined
      ? { phase: state.scenario.phase }
      : {}),
    doc_ids: modal.docIds,
    doc_id: modal.docIds[0],
    new_status: modal.newStatus || "Pagata",
    confirmed: true,
    user_confirmed_dialog: true,
    confirm_target: modal.targetLabel,
  };

  try {
    const res = await app.callServerTool({
      name: "bo_app_rec_writeback",
      arguments: args,
    });
    const payload = extractPayload(res);
    if (res?.isError || payload?.ok === false) {
      modal.submitting = false;
      modal.error = extractErrorMessage(
        res,
        "Aggiornamento nel prospetto non riuscito. Riprova."
      );
      render();
      return;
    }

    const doneMsg =
      payload?.message ||
      `Stato aggiornato a "${modal.newStatus}" nel prospetto per ${modal.docIds.join(", ")}.`;
    state.writebackModal = null;
    await loadRecData({ toastSuccess: doneMsg });
  } catch (err) {
    modal.submitting = false;
    modal.error = extractErrorMessage(
      err,
      "Errore durante l'aggiornamento del prospetto."
    );
    render();
  }
}

function openResetModal() {
  if (!state.scenario.isDemoSandbox) return;
  state.resetModal = {
    checked: false,
    phrase: "",
    submitting: false,
    error: "",
  };
  render();
}

async function confirmResetSubmit() {
  const modal = state.resetModal;
  if (!modal || modal.submitting) return;
  if (!modal.checked || modal.phrase.trim().toUpperCase() !== RESET_PHRASE) {
    modal.error = `Spunta la conferma e digita esattamente "${RESET_PHRASE}".`;
    render();
    return;
  }

  modal.submitting = true;
  modal.error = "";
  render();

  try {
    const res = await app.callServerTool({
      name: "bo_app_rec_reset_demo",
      arguments: {
        source: state.scenario.source || undefined,
        confirmed: true,
        user_confirmed_dialog: true,
        confirm_phrase: RESET_PHRASE,
      },
    });
    const payload = extractPayload(res);
    if (res?.isError || payload?.ok === false) {
      modal.submitting = false;
      modal.error = extractErrorMessage(res, "Ripristino dell'ambiente dimostrativo non riuscito.");
      render();
      return;
    }

    state.resetModal = null;
    state.scenario.phase = null;
    await loadRecData({
      phase: null,
      toastSuccess:
        payload?.message || "Ambiente dimostrativo ripristinato allo stato iniziale.",
    });
  } catch (err) {
    modal.submitting = false;
    modal.error = extractErrorMessage(err, "Errore durante il ripristino dimostrativo.");
    render();
  }
}

async function copyText(text) {
  if (!text) return;
  try {
    if (navigator.clipboard && typeof navigator.clipboard.writeText === "function") {
      await navigator.clipboard.writeText(text);
      showToast("Messaggio copiato negli appunti.", "success");
      return;
    }
  } catch {
    // fallback below
  }
  try {
    const ta = document.createElement("textarea");
    ta.value = text;
    ta.setAttribute("readonly", "");
    ta.style.position = "fixed";
    ta.style.opacity = "0";
    document.body.appendChild(ta);
    ta.select();
    document.execCommand("copy");
    document.body.removeChild(ta);
    showToast("Messaggio copiato negli appunti.", "success");
  } catch {
    showToast("Seleziona il testo manualmente per copiarlo.", "info");
  }
}

// ---------------------------------------------------------------------------
// Filtering helpers
// ---------------------------------------------------------------------------

function getFilteredEntries() {
  const q = state.entrySearch.trim().toLowerCase();
  const f = state.entryFilter;
  return state.entries.filter((entry) => {
    const st = entry.statusInfo;
    if (f === "da_verificare") {
      if (!st.isNeedsCheck && !entry.filterTags.includes("da_verificare")) return false;
    } else if (f === "falsi_insoluti") {
      if (!st.isFalseInsolvent && !entry.filterTags.includes("falsi_insoluti")) return false;
    } else if (f === "scadute") {
      if (!st.isOverdue && !entry.filterTags.includes("scadute")) return false;
    } else if (f === "fornitori") {
      if (entry.direction !== "passiva" && !entry.filterTags.includes("fornitori")) return false;
    } else if (f === "riconciliate") {
      if (!st.isReconciled && !entry.filterTags.includes("riconciliate")) return false;
    }

    if (q) {
      const hay = `${entry.docId} ${entry.counterparty} ${entry.orderRef} ${entry.reason} ${st.label}`.toLowerCase();
      if (!hay.includes(q)) return false;
    }
    return true;
  });
}

// ---------------------------------------------------------------------------
// Rendering — Shared fragments
// ---------------------------------------------------------------------------

function renderToastHtml() {
  if (!state.toast) return "";
  const toneCls =
    state.toast.tone === "success"
      ? "is-success"
      : state.toast.tone === "error"
      ? "is-error"
      : "is-info";
  return `<div class="toast-bar ${toneCls}" role="status" aria-live="polite" data-toast-el>${esc(
    state.toast.text
  )}</div>`;
}

function renderToastOnly() {
  const existing = rootEl.querySelector("[data-toast-el]");
  if (existing) existing.remove();
  if (state.toast) {
    rootEl.insertAdjacentHTML("beforeend", renderToastHtml());
  }
}

function renderReadyPills(outputs) {
  const pills = [];
  if (outputs.sepa && outputs.sepa.file) {
    pills.push(`
      <button type="button" class="doc-link" data-action="open-doc" data-path="${esc(
        outputs.sepa.file
      )}" data-view="sepa">
        🏦 ${esc(outputs.sepa.label || "Verifica distinta bonifici")}
      </button>
    `);
  }
  for (const d of outputs.drafts || []) {
    pills.push(`
      <button type="button" class="doc-link" data-action="open-doc" data-path="${esc(d.path)}">
        ✉️ ${esc(d.label || d.counterparty || "Apri bozza")}
      </button>
    `);
  }
  if (outputs.report && outputs.report.path) {
    pills.push(`
      <button type="button" class="doc-link" data-action="open-doc" data-path="${esc(
        outputs.report.path
      )}">
        📄 ${esc(outputs.report.label || "Apri riepilogo")}
      </button>
    `);
  }
  for (const f of outputs.extraFiles || []) {
    pills.push(`
      <button type="button" class="doc-link" data-action="open-doc" data-path="${esc(
        f.path
      )}" ${f.view ? `data-view="${esc(f.view)}"` : ""}>
        📎 ${esc(f.label)}
      </button>
    `);
  }
  return pills.join("");
}

// ---------------------------------------------------------------------------
// Rendering — Mode 1: Inline Card (Dock-safe 34%, Zero KPI Counter Boxes)
// ---------------------------------------------------------------------------

function renderInlineCard() {
  const sc = state.scenario;
  const k = state.kpis;
  const cfMeta = cashflowStatusMeta(k.cashflow30Status);
  const ql = state.quickLinks;
  const readyHtml = renderReadyPills(state.readyOutputs);
  const topList = state.topAnomalies.slice(0, 3);

  const hasSplit = Boolean(ql.splitLeft && ql.splitRight);
  const hasPrimary = Boolean(ql.primaryDocPath || ql.gsheetId);

  return `
    <div class="inline-card-root">
      <div class="inline-card">
        <div class="inline-card-head">
          <div>
            <h1 class="inline-card-title">${esc(sc.companyName || sc.label || "Riconciliazione")}</h1>
            <div class="inline-card-sub num-tabular">
              ${esc(sc.label || "")}${sc.referenceDate ? ` · ${esc(formatDateIt(sc.referenceDate))}` : ""}
            </div>
          </div>
          <span class="status-label">
            <span class="status-dot ${cfMeta.dot}"></span>
            <span>${esc(cfMeta.label)}</span>
          </span>
        </div>

        ${
          topList.length > 0
            ? `
          <div class="hairline-list">
            ${topList
              .map((a) => {
                const sm = severityMeta(a.severity);
                return `
                  <div class="inline-prio-row">
                    <div class="inline-prio-top">
                      <span class="inline-prio-name">
                        <span class="status-dot ${sm.dot}"></span>
                        <span>${esc(a.counterparty || a.title)}</span>
                      </span>
                      ${a.hasAmount ? `<span class="anom-amount">${esc(formatEur(a.amount))}</span>` : ""}
                    </div>
                    <div class="inline-prio-desc">${esc(a.summary || a.title)}</div>
                  </div>
                `;
              })
              .join("")}
          </div>
        `
            : `<div class="alert-note is-success">Nessuna anomalia rilevata: partite allineate ai movimenti bancari.</div>`
        }

        ${readyHtml ? `<div class="doc-links">${readyHtml}</div>` : ""}

        <div class="actions-row">
          ${
            hasSplit
              ? `<button type="button" class="btn btn-primary" data-action="open-doc" data-left="${esc(
                  ql.splitLeft
                )}" data-right="${esc(ql.splitRight)}">Apri confronto</button>`
              : hasPrimary
              ? `<button type="button" class="btn btn-primary" data-action="open-doc" ${
                  ql.primaryDocPath
                    ? `data-path="${esc(ql.primaryDocPath)}"`
                    : `data-gsheet="${esc(ql.gsheetId)}"`
                }>Apri prospetto</button>`
              : ""
          }
          ${
            state.hostCaps.canSendMessage
              ? `<button type="button" class="btn btn-ghost" data-action="ask-card-summary">Approfondisci</button>`
              : ""
          }
        </div>
      </div>
    </div>
  `;
}

// ---------------------------------------------------------------------------
// Rendering — Mode 2: Cruscotto Full (Apple Minimalist, ZERO Top Counters)
// ---------------------------------------------------------------------------

function renderHeaderAndKpis() {
  const sc = state.scenario;

  const scenarioOptions = state.availableScenarios
    .map(
      (item) =>
        `<option value="${esc(item.id)}" ${item.id === sc.source ? "selected" : ""}>${esc(
          item.label
        )}</option>`
    )
    .join("");

  const phaseVal = sc.phase === null || sc.phase === undefined ? "" : String(sc.phase);
  const subtitleParts = [
    sc.companyName || "",
    sc.referenceDate ? formatDateIt(sc.referenceDate) : "",
  ].filter(Boolean);

  return `
    <header class="rec-header">
      <div class="rec-header-top">
        <div class="rec-title-block">
          <h1 class="rec-title">Scadenze &amp; Ordini</h1>
          ${
            subtitleParts.length > 0
              ? `<div class="rec-subtitle num-tabular">${esc(subtitleParts.join(" · "))}</div>`
              : ""
          }
        </div>

        <div class="rec-controls">
          ${
            state.availableScenarios.length > 0
              ? `
                <label class="sr-only" for="scenario-select">Sorgente prospetto</label>
                <select id="scenario-select" class="quiet-select" data-action="change-source" ${
                  state.loading ? "disabled" : ""
                }>${scenarioOptions}</select>
              `
              : ""
          }
          ${
            sc.isDemoSandbox
              ? `
                <label class="sr-only" for="phase-select">Fase scenario</label>
                <select id="phase-select" class="quiet-select" data-action="change-phase" ${
                  state.loading ? "disabled" : ""
                }>
                  <option value="" ${phaseVal === "" ? "selected" : ""}>Completo</option>
                  <option value="1" ${phaseVal === "1" ? "selected" : ""}>Fase 1</option>
                  <option value="2" ${phaseVal === "2" ? "selected" : ""}>Fase 2</option>
                  <option value="3" ${phaseVal === "3" ? "selected" : ""}>Fase 3</option>
                </select>
              `
              : ""
          }
          <button
            type="button"
            class="btn btn-ghost btn-icon"
            data-action="refresh"
            title="Aggiorna dati"
            aria-label="Aggiorna dati"
            ${state.loading ? "disabled" : ""}
          >↻</button>
        </div>
      </div>

      <nav class="nav-tabs" role="tablist" aria-label="Sezioni riconciliazione">
        <button
          type="button"
          role="tab"
          aria-selected="${state.activeTab === "anomalies" ? "true" : "false"}"
          class="nav-tab ${state.activeTab === "anomalies" ? "is-active" : ""}"
          data-action="switch-tab"
          data-tab="anomalies"
        >Anomalie</button>
        <button
          type="button"
          role="tab"
          aria-selected="${state.activeTab === "entries" ? "true" : "false"}"
          class="nav-tab ${state.activeTab === "entries" ? "is-active" : ""}"
          data-action="switch-tab"
          data-tab="entries"
        >Partite</button>
        <button
          type="button"
          role="tab"
          aria-selected="${state.activeTab === "cashflow" ? "true" : "false"}"
          class="nav-tab ${state.activeTab === "cashflow" ? "is-active" : ""}"
          data-action="switch-tab"
          data-tab="cashflow"
        >Cassa</button>
        <button
          type="button"
          role="tab"
          aria-selected="${state.activeTab === "actions" ? "true" : "false"}"
          class="nav-tab ${state.activeTab === "actions" ? "is-active" : ""}"
          data-action="switch-tab"
          data-tab="actions"
        >Azioni</button>
      </nav>
    </header>
  `;
}

function renderAnomaliesTab() {
  if (state.anomalies.length === 0) {
    return `
      <div class="rec-scroll">
        <div class="centered-canvas">
          <div class="empty-state">
            <div class="empty-title">Nessuna anomalia rilevata</div>
            <div>Tutte le partite e i movimenti bancari risultano allineati.</div>
          </div>
        </div>
      </div>
    `;
  }

  return `
    <div class="rec-scroll">
      <div class="centered-canvas">
        <div class="hairline-list">
          ${state.anomalies
            .map((anom) => {
              const sm = severityMeta(anom.severity);
              const isOpen = state.selectedAnomalyId === anom.id;
              const subParts = [anom.counterparty, anom.docRef].filter(Boolean);
              return `
                <article class="anom-item">
                  <button
                    type="button"
                    class="anom-trigger"
                    data-action="select-anomaly"
                    data-anomaly-id="${esc(anom.id)}"
                    aria-expanded="${isOpen ? "true" : "false"}"
                  >
                    <div class="anom-left">
                      <span class="status-dot ${sm.dot}" title="${esc(sm.label)}"></span>
                      <div class="anom-text">
                        <span class="anom-title">${esc(anom.title)}</span>
                        ${
                          subParts.length > 0
                            ? `<span class="anom-sub">${esc(subParts.join(" · "))}</span>`
                            : ""
                        }
                      </div>
                    </div>
                    <div class="anom-right">
                      ${anom.hasAmount ? `<span class="anom-amount">${esc(formatEur(anom.amount))}</span>` : ""}
                      <span class="anom-chevron">${isOpen ? "▾" : "›"}</span>
                    </div>
                  </button>

                  ${
                    isOpen
                      ? `
                        <div class="anom-detail">
                          ${anom.summary ? `<div class="anom-summary">${esc(anom.summary)}</div>` : ""}
                          ${
                            anom.actionRequired
                              ? `<div class="anom-hint"><strong>Azione consigliata:</strong> ${esc(
                                  anom.actionRequired
                                )}</div>`
                              : ""
                          }
                          <div class="actions-row">
                            ${
                              anom.canWriteback
                                ? `<button type="button" class="btn btn-primary btn-sm" data-action="open-anomaly-writeback" data-anomaly-id="${esc(
                                    anom.id
                                  )}">Aggiorna stato…</button>`
                                : ""
                            }
                            ${
                              anom.canOpenSplit && anom.splitLeft && anom.splitRight
                                ? `<button type="button" class="btn btn-secondary btn-sm" data-action="open-doc" data-left="${esc(
                                    anom.splitLeft
                                  )}" data-right="${esc(anom.splitRight)}">Confronto affiancato</button>`
                                : ""
                            }
                            ${
                              anom.sourcePath || anom.gsheetId
                                ? `<button type="button" class="btn btn-secondary btn-sm" data-action="open-doc" ${
                                    anom.sourcePath
                                      ? `data-path="${esc(anom.sourcePath)}"`
                                      : `data-gsheet="${esc(anom.gsheetId)}"`
                                  }>Apri documento</button>`
                                : ""
                            }
                            ${
                              state.hostCaps.canSendMessage
                                ? `<button type="button" class="btn btn-ghost btn-sm" data-action="ask-anomaly" data-anomaly-id="${esc(
                                    anom.id
                                  )}">Approfondisci</button>`
                                : ""
                            }
                          </div>
                        </div>
                      `
                      : ""
                  }
                </article>
              `;
            })
            .join("")}
        </div>
      </div>
    </div>
  `;
}

function renderEntryDetail(entry) {
  if (!entry) {
    return `
      <div class="empty-state">
        <div class="empty-title">Seleziona una partita</div>
        <div>Scegli una voce dall'elenco per verificare collegamenti, pagamenti e azioni disponibili.</div>
      </div>
    `;
  }

  const st = entry.statusInfo;
  const hasSplit = Boolean(entry.splitLeft && entry.splitRight);
  const hasSource = Boolean(entry.sourcePath || entry.gsheetId);
  const dirLabel = entry.direction === "passiva" ? "Fornitore" : "Cliente";

  return `
    <div class="mobile-back-row">
      <button type="button" class="btn btn-ghost btn-sm" data-action="mobile-back">← Elenco</button>
    </div>

    <div class="detail-canvas">
      <div>
        <span class="status-label">
          <span class="status-dot ${st.dot}"></span>
          <span>${esc(dirLabel)} · ${esc(st.label)}</span>
        </span>
        <h2 class="detail-heading" style="margin-top:6px;">${esc(entry.counterparty)}</h2>
        <div class="detail-sub num-tabular">
          ${esc(entry.docId)}${entry.dueDate ? ` · Scadenza ${esc(formatDateIt(entry.dueDate))}` : ""}${
            entry.daysOverdue > 0 ? ` · ${entry.daysOverdue} gg di ritardo` : ""
          }
        </div>
      </div>

      <div class="chain-line" aria-label="Catena documentale">
        <span>${entry.orderRef ? `Ordine ${esc(entry.orderRef)}` : "Ordine diretto"}</span>
        <span class="chain-sep">↔</span>
        <span>${esc(entry.docId)}</span>
        <span class="chain-sep">↔</span>
        <span>${
          entry.matchedPayments.length > 0
            ? `${entry.matchedPayments.length} ${
                entry.matchedPayments.length === 1 ? "movimento" : "movimenti"
              }`
            : "Nessun movimento"
        }</span>
      </div>

      <div class="figures-strip">
        <div class="figure-cell">
          <span class="figure-label">Importo</span>
          <span class="figure-val">${esc(formatEur(entry.amountGross))}</span>
        </div>
        <div class="figure-cell">
          <span class="figure-label">Pagato</span>
          <span class="figure-val">${esc(formatEur(entry.paidAmount))}</span>
        </div>
        <div class="figure-cell">
          <span class="figure-label">Residuo</span>
          <span class="figure-val">${esc(formatEur(entry.residualAmount))}</span>
        </div>
        <div class="figure-cell">
          <span class="figure-label">${entry.moraAmount > 0 ? "Mora" : "Totale dovuto"}</span>
          <span class="figure-val">${esc(
            entry.moraAmount > 0 ? formatEur(entry.moraAmount) : formatEur(entry.totalDue)
          )}</span>
        </div>
      </div>

      ${
        entry.reason
          ? `<div class="alert-note ${
              st.isFalseInsolvent ? "is-warning" : st.isOverdue ? "is-danger" : "is-info"
            }">${esc(entry.reason)}</div>`
          : ""
      }

      ${
        entry.matchedPayments.length > 0
          ? `
        <div class="open-section" style="padding-top:16px;">
          <div class="section-head">
            <h3 class="section-title">Movimenti bancari abbinati</h3>
          </div>
          <div class="hairline-list">
            ${entry.matchedPayments
              .map(
                (p) => `
              <div class="data-row">
                <div class="data-row-main">
                  <span class="data-row-title num-tabular">${esc(
                    formatDateIt(p.valueDate) || "Movimento bancario"
                  )}</span>
                  ${p.description ? `<span class="data-row-sub">${esc(p.description)}</span>` : ""}
                </div>
                <span class="data-row-val">${esc(formatEur(p.amount))}</span>
              </div>
            `
              )
              .join("")}
          </div>
        </div>
      `
          : ""
      }

      <div class="actions-row">
        ${
          entry.canWriteback
            ? `<button type="button" class="btn btn-primary" data-action="open-entry-writeback" data-entry-id="${esc(
                entry.id
              )}">Aggiorna stato…</button>`
            : ""
        }
        ${
          hasSplit
            ? `<button type="button" class="btn btn-secondary" data-action="open-doc" data-left="${esc(
                entry.splitLeft
              )}" data-right="${esc(entry.splitRight)}">Confronto affiancato</button>`
            : ""
        }
        ${
          hasSource
            ? `<button type="button" class="btn btn-secondary" data-action="open-doc" ${
                entry.sourcePath
                  ? `data-path="${esc(entry.sourcePath)}"`
                  : `data-gsheet="${esc(entry.gsheetId)}"`
              }>Apri documento</button>`
            : ""
        }
        ${
          state.hostCaps.canSendMessage
            ? `<button type="button" class="btn btn-ghost" data-action="ask-entry-reminder" data-entry-id="${esc(
                entry.id
              )}">Prepara sollecito</button>`
            : ""
        }
      </div>
    </div>
  `;
}

function renderEntriesTab() {
  const filters = [
    { key: "all", label: "Tutte" },
    { key: "da_verificare", label: "Da verificare" },
    { key: "falsi_insoluti", label: "Falsi insoluti" },
    { key: "scadute", label: "Scadute" },
    { key: "fornitori", label: "Fornitori" },
    { key: "riconciliate", label: "Riconciliate" },
  ];

  const filtered = getFilteredEntries();
  const selected =
    filtered.find((e) => e.id === state.selectedEntryId) ||
    state.entries.find((e) => e.id === state.selectedEntryId) ||
    null;

  return `
    <div class="master-detail" data-mobile-view="${esc(state.mobileView)}">
      <section class="list-pane" aria-label="Elenco partite e scadenze">
        <div class="list-controls">
          <label class="sr-only" for="entries-search">Cerca partite</label>
          <input
            id="entries-search"
            type="search"
            class="search-input"
            placeholder="Cerca..."
            value="${esc(state.entrySearch)}"
            data-action="entry-search"
          >
          <div class="filter-bar" role="group" aria-label="Filtra partite">
            ${filters
              .map(
                (f) => `
              <button
                type="button"
                class="filter-chip ${state.entryFilter === f.key ? "is-active" : ""}"
                data-action="entry-filter"
                data-filter="${esc(f.key)}"
              >${esc(f.label)}</button>
            `
              )
              .join("")}
          </div>
        </div>

        ${
          filtered.length === 0
            ? `<div class="empty-state">
                <div class="empty-title">Nessuna partita</div>
                <div>Cambia filtro o chiave di ricerca.</div>
              </div>`
            : `<div class="hairline-list">
                ${filtered
                  .map((entry) => {
                    const st = entry.statusInfo;
                    const isSel = selected && selected.id === entry.id;
                    return `
                      <button
                        type="button"
                        class="inbox-row ${isSel ? "is-selected" : ""}"
                        data-action="select-entry"
                        data-entry-id="${esc(entry.id)}"
                      >
                        <div class="inbox-row-top">
                          <span class="inbox-client">${esc(entry.counterparty)}</span>
                          <span class="inbox-amount">${esc(
                            formatEur(entry.residualAmount > 0 ? entry.residualAmount : entry.amountGross)
                          )}</span>
                        </div>
                        <div class="inbox-meta">
                          <span class="num-tabular">${esc(entry.docId)}${
                            entry.dueDate ? ` · ${esc(formatDateIt(entry.dueDate))}` : ""
                          }</span>
                          <span class="status-label">
                            <span class="status-dot ${st.dot}"></span>
                            <span>${esc(st.label)}</span>
                          </span>
                        </div>
                      </button>
                    `;
                  })
                  .join("")}
              </div>`
        }
      </section>

      <section class="detail-pane" aria-label="Dettaglio partita">
        ${renderEntryDetail(selected)}
      </section>
    </div>
  `;
}

function renderCashflowTab() {
  const horizons = [
    { key: "7", label: "7 giorni" },
    { key: "15", label: "15 giorni" },
    { key: "30", label: "30 giorni" },
  ];
  const cf = state.cashflow[state.cashflowHorizon] || null;

  if (!cf) {
    return `
      <div class="rec-scroll">
        <div class="centered-canvas">
          <div class="empty-state">
            <div class="empty-title">Previsione non disponibile</div>
            <div>Nessuna scadenza pianificata per questo orizzonte.</div>
          </div>
        </div>
      </div>
    `;
  }

  const cfMeta = cashflowStatusMeta(cf.status);

  return `
    <div class="rec-scroll">
      <div class="centered-canvas">
        <div class="rec-header-top">
          <div class="filter-bar" role="group" aria-label="Orizzonte previsione cassa">
            ${horizons
              .map(
                (h) => `
              <button
                type="button"
                class="filter-chip ${state.cashflowHorizon === h.key ? "is-active" : ""}"
                data-action="cashflow-horizon"
                data-horizon="${esc(h.key)}"
              >${esc(h.label)}</button>
            `
              )
              .join("")}
          </div>
          <span class="status-label">
            <span class="status-dot ${cfMeta.dot}"></span>
            <span>${esc(cfMeta.label)}</span>
          </span>
        </div>

        <div class="figures-strip">
          <div class="figure-cell">
            <span class="figure-label">Entrate attese</span>
            <span class="figure-val">${esc(formatEur(cf.expectedInflows))}</span>
          </div>
          <div class="figure-cell">
            <span class="figure-label">Uscite fornitori</span>
            <span class="figure-val">${esc(formatEur(cf.expectedOutflowsSuppliers))}</span>
          </div>
          <div class="figure-cell">
            <span class="figure-label">Scadenze fisse</span>
            <span class="figure-val">${esc(formatEur(cf.expectedOutflowsFixed))}</span>
          </div>
          <div class="figure-cell">
            <span class="figure-label">Saldo netto previsto</span>
            <span class="figure-val">${esc(formatEur(cf.netCashflow))}</span>
          </div>
        </div>

        <section class="open-section">
          <div class="section-head">
            <h2 class="section-title">Entrate attese</h2>
            <span class="section-meta">${esc(formatEur(cf.expectedInflows))}</span>
          </div>
          ${
            cf.inflows.length === 0
              ? `<div class="data-row-sub">Nessuna entrata prevista in questo periodo.</div>`
              : `<div class="hairline-list">
                  ${cf.inflows
                    .map(
                      (it) => `
                    <div class="data-row">
                      <div class="data-row-main">
                        <span class="data-row-title">${esc(it.title)}</span>
                        <span class="data-row-sub num-tabular">${esc(it.docRef)}${
                          it.dueDate ? ` · ${esc(formatDateIt(it.dueDate))}` : ""
                        }</span>
                      </div>
                      <span class="data-row-val">${esc(formatEur(it.amount))}</span>
                    </div>
                  `
                    )
                    .join("")}
                </div>`
          }
        </section>

        <section class="open-section">
          <div class="section-head">
            <h2 class="section-title">Uscite fornitori</h2>
            <span class="section-meta">${esc(formatEur(cf.expectedOutflowsSuppliers))}</span>
          </div>
          ${
            cf.suppliers.length === 0
              ? `<div class="data-row-sub">Nessuna uscita fornitori in questo periodo.</div>`
              : `<div class="hairline-list">
                  ${cf.suppliers
                    .map(
                      (it) => `
                    <div class="data-row">
                      <div class="data-row-main">
                        <span class="data-row-title">${esc(it.title)}</span>
                        <span class="data-row-sub num-tabular">${esc(it.docRef)}${
                          it.dueDate ? ` · ${esc(formatDateIt(it.dueDate))}` : ""
                        }</span>
                      </div>
                      <span class="data-row-val">${esc(formatEur(it.amount))}</span>
                    </div>
                  `
                    )
                    .join("")}
                </div>`
          }
        </section>

        <section class="open-section">
          <div class="section-head">
            <h2 class="section-title">Scadenze fisse</h2>
            <span class="section-meta">${esc(formatEur(cf.expectedOutflowsFixed))}</span>
          </div>
          ${
            cf.fixedDues.length === 0
              ? `<div class="data-row-sub">Nessuna scadenza fissa in questo periodo.</div>`
              : `<div class="hairline-list">
                  ${cf.fixedDues
                    .map(
                      (it) => `
                    <div class="data-row">
                      <div class="data-row-main">
                        <span class="data-row-title">${esc(it.title)}</span>
                        <span class="data-row-sub num-tabular">${
                          it.category ? `${esc(it.category)} · ` : ""
                        }${it.dueDate ? esc(formatDateIt(it.dueDate)) : ""}</span>
                      </div>
                      <span class="data-row-val">${esc(formatEur(it.amount))}</span>
                    </div>
                  `
                    )
                    .join("")}
                </div>`
          }
        </section>
      </div>
    </div>
  `;
}

function renderActionsTab() {
  const ro = state.readyOutputs;
  const ql = state.quickLinks;
  const hasSplit = Boolean(ql.splitLeft && ql.splitRight);
  const hasPrimary = Boolean(ql.primaryDocPath || ql.gsheetId);
  const approvedTotal = state.sepaApproved.reduce((acc, r) => acc + r.amount, 0);

  return `
    <div class="rec-scroll">
      <div class="centered-canvas">
        <section class="open-section">
          <div class="section-head">
            <h2 class="section-title">Comunicazioni in bozza</h2>
          </div>
          <div class="data-row-sub">
            Le email e PEC vengono salvate solo in bozza per la tua revisione: nessun invio automatico.
          </div>
          <div class="actions-row">
            <button
              type="button"
              class="btn btn-primary"
              data-action="generate-drafts"
              ${state.busyAction ? "disabled" : ""}
            >${state.busyAction === "drafts" ? "Preparazione bozze..." : "Prepara bozze email/PEC"}</button>
          </div>
          ${
            ro.drafts.length > 0
              ? `<div class="doc-links">
                  ${ro.drafts
                    .map(
                      (d) => `
                    <button type="button" class="doc-link" data-action="open-doc" data-path="${esc(
                      d.path
                    )}">✉️ ${esc(d.label || d.counterparty || "Apri bozza")}</button>
                  `
                    )
                    .join("")}
                </div>`
              : ""
          }
          ${
            state.whatsappBoxes.length > 0
              ? state.whatsappBoxes
                  .map(
                    (w) => `
                  <div class="whatsapp-item">
                    <div class="whatsapp-head">
                      <strong>${esc(w.counterparty)}${w.docRef ? ` · ${esc(w.docRef)}` : ""}</strong>
                      <button type="button" class="btn btn-ghost btn-sm" data-action="copy-whatsapp" data-wa-id="${esc(
                        w.id
                      )}">Copia testo</button>
                    </div>
                    <pre class="whatsapp-text">${esc(w.text)}</pre>
                  </div>
                `
                  )
                  .join("")
              : ""
          }
        </section>

        <section class="open-section">
          <div class="section-head">
            <h2 class="section-title">Bonifici fornitori</h2>
            ${approvedTotal > 0 ? `<span class="section-meta">${esc(formatEur(approvedTotal))}</span>` : ""}
          </div>

          ${
            state.sepaApproved.length > 0
              ? `<div class="hairline-list">
                  ${state.sepaApproved
                    .map(
                      (r) => `
                    <div class="data-row">
                      <div class="data-row-main">
                        <span class="data-row-title">${esc(r.counterparty)}</span>
                        <span class="data-row-sub num-tabular">${esc(r.docId)}${
                          r.dueDate ? ` · ${esc(formatDateIt(r.dueDate))}` : ""
                        }</span>
                      </div>
                      <span class="data-row-val">${esc(formatEur(r.amount))}</span>
                    </div>
                  `
                    )
                    .join("")}
                </div>`
              : ""
          }

          ${
            state.sepaBlocked.length > 0
              ? `<div class="hairline-list">
                  ${state.sepaBlocked
                    .map(
                      (r) => `
                    <div class="data-row">
                      <div class="data-row-main">
                        <span class="data-row-title">
                          <span class="status-dot is-danger" style="display:inline-block;margin-right:6px;"></span>${esc(
                            r.counterparty
                          )}
                        </span>
                        <span class="data-row-sub">${esc(r.docId)}${r.reason ? ` · ${esc(r.reason)}` : ""}</span>
                      </div>
                      <span class="data-row-val">${esc(formatEur(r.amount))}</span>
                    </div>
                  `
                    )
                    .join("")}
                </div>`
              : ""
          }

          <div class="actions-row">
            <button
              type="button"
              class="btn btn-primary"
              data-action="generate-sepa"
              ${state.busyAction ? "disabled" : ""}
            >${state.busyAction === "sepa" ? "Generazione distinta..." : "Genera distinta bonifici"}</button>
            ${
              ro.sepa && ro.sepa.file
                ? `<button type="button" class="doc-link" data-action="open-doc" data-path="${esc(
                    ro.sepa.file
                  )}" data-view="sepa">🏦 Verifica distinta</button>`
                : ""
            }
          </div>
        </section>

        <section class="open-section">
          <div class="section-head">
            <h2 class="section-title">Documenti rapidi</h2>
          </div>
          <div class="doc-links">
            ${
              ql.primaryDocPath
                ? `<button type="button" class="doc-link" data-action="open-doc" data-path="${esc(
                    ql.primaryDocPath
                  )}">📊 ${esc(ql.primaryDocLabel)}</button>`
                : ""
            }
            ${
              ql.gsheetId
                ? `<button type="button" class="doc-link" data-action="open-doc" data-gsheet="${esc(
                    ql.gsheetId
                  )}">🌐 ${esc(ql.gsheetLabel)}</button>`
                : ""
            }
            ${
              hasSplit
                ? `<button type="button" class="doc-link" data-action="open-doc" data-left="${esc(
                    ql.splitLeft
                  )}" data-right="${esc(ql.splitRight)}">🪟 ${esc(ql.splitLabel)}</button>`
                : ""
            }
            ${
              ro.report && ro.report.path
                ? `<button type="button" class="doc-link" data-action="open-doc" data-path="${esc(
                    ro.report.path
                  )}">📄 ${esc(ro.report.label)}</button>`
                : ""
            }
            ${
              !hasPrimary && !hasSplit && !(ro.report && ro.report.path)
                ? `<span class="data-row-sub">Nessun collegamento diretto configurato.</span>`
                : ""
            }
          </div>
        </section>

        ${
          state.scenario.isDemoSandbox
            ? `
          <section class="open-section">
            <div class="rec-header-top">
              <div>
                <div class="data-row-title">Ambiente dimostrativo</div>
                <div class="data-row-sub">Riporta i dati dimostrativi allo stato iniziale.</div>
              </div>
              <button type="button" class="btn btn-ghost btn-sm" data-action="open-reset-modal">Ripristina Demo…</button>
            </div>
          </section>
        `
            : ""
        }
      </div>
    </div>
  `;
}

// ---------------------------------------------------------------------------
// Rendering — Modals (Write-Back & Demo Reset double confirmation)
// ---------------------------------------------------------------------------

function renderWritebackModal() {
  const m = state.writebackModal;
  if (!m) return "";
  const canConfirm = m.checked && !m.submitting;

  return `
    <div class="modal-backdrop" data-action="modal-backdrop">
      <div class="modal-dialog" role="dialog" aria-modal="true" aria-labelledby="wb-modal-title">
        <h2 id="wb-modal-title" class="modal-title">Conferma aggiornamento nel prospetto</h2>
        <div class="modal-summary">
          <div class="summary-row">
            <span class="summary-key">Prospetto di destinazione</span>
            <strong>${esc(m.targetLabel)}</strong>
          </div>
          ${
            m.counterparty
              ? `<div class="summary-row">
                  <span class="summary-key">Controparte</span>
                  <span>${esc(m.counterparty)}</span>
                </div>`
              : ""
          }
          <div class="summary-row">
            <span class="summary-key">Documenti interessati</span>
            <strong>${esc(m.docIds.join(", "))}</strong>
          </div>
          <div class="summary-row">
            <span class="summary-key">Nuovo stato</span>
            <span class="badge badge-success" style="align-self:flex-start;">${esc(
              m.newStatus
            )}</span>
          </div>
        </div>

        <div class="alert-banner is-info">
          <span>Prima di scrivere la modifica verrà salvata automaticamente una copia di sicurezza del prospetto.</span>
        </div>

        <label class="confirm-check">
          <input type="checkbox" data-action="wb-toggle-check" ${m.checked ? "checked" : ""} ${
            m.submitting ? "disabled" : ""
          }>
          <span>Confermo di voler aggiornare lo stato di queste partite nel prospetto</span>
        </label>

        ${m.error ? `<div class="alert-banner is-danger">${esc(m.error)}</div>` : ""}

        <div class="modal-actions">
          <button type="button" class="btn btn-secondary" data-action="close-modal" ${
            m.submitting ? "disabled" : ""
          }>Annulla</button>
          <button type="button" class="btn btn-primary" data-action="wb-confirm" ${
            canConfirm ? "" : "disabled"
          }>${m.submitting ? "Aggiornamento..." : "Conferma aggiornamento"}</button>
        </div>
      </div>
    </div>
  `;
}

function renderResetModal() {
  const m = state.resetModal;
  if (!m) return "";
  const phraseOk = m.phrase.trim().toUpperCase() === RESET_PHRASE;
  const canSubmit = m.checked && phraseOk && !m.submitting;

  return `
    <div class="modal-backdrop" data-action="modal-backdrop">
      <div class="modal-dialog" role="dialog" aria-modal="true" aria-labelledby="reset-modal-title">
        <h2 id="reset-modal-title" class="modal-title">Ripristina ambiente dimostrativo</h2>
        <div class="modal-summary">
          <div class="summary-row">
            <span class="summary-key">Operazione</span>
            <span>Ripristino dei prospetti dimostrativi e pulizia delle bozze generate durante la simulazione.</span>
          </div>
        </div>

        <label class="confirm-check">
          <input type="checkbox" data-action="reset-toggle-check" ${m.checked ? "checked" : ""} ${
            m.submitting ? "disabled" : ""
          }>
          <span>Confermo di voler riportare i dati dimostrativi allo stato iniziale</span>
        </label>

        <div class="field-group">
          <label class="field-label" for="reset-phrase-input">
            Digita <strong>${RESET_PHRASE}</strong> per abilitare il ripristino
          </label>
          <input
            id="reset-phrase-input"
            type="text"
            class="field-input"
            placeholder="${RESET_PHRASE}"
            value="${esc(m.phrase)}"
            data-action="reset-phrase-input"
            ${m.submitting ? "disabled" : ""}
          >
        </div>

        ${m.error ? `<div class="alert-banner is-danger">${esc(m.error)}</div>` : ""}

        <div class="modal-actions">
          <button type="button" class="btn btn-secondary" data-action="close-modal" ${
            m.submitting ? "disabled" : ""
          }>Annulla</button>
          <button type="button" class="btn btn-primary" data-action="reset-confirm" ${
            canSubmit ? "" : "disabled"
          }>${m.submitting ? "Ripristino in corso..." : "Ripristina Demo"}</button>
        </div>
      </div>
    </div>
  `;
}

// ---------------------------------------------------------------------------
// Main Render
// ---------------------------------------------------------------------------

function render() {
  if (state.viewMode === "loading") {
    rootEl.innerHTML = `
      <div class="rec-scroll">
        <div class="empty-state">
          <div class="empty-title">Caricamento riconciliazione e scadenze...</div>
          <div>Sto preparando i prospetti e i controlli aggiornati.</div>
        </div>
      </div>
      ${renderToastHtml()}
    `;
    return;
  }

  if (state.viewMode === "inline_card") {
    rootEl.innerHTML = `${renderInlineCard()}${renderToastHtml()}`;
    return;
  }

  let tabHtml = "";
  if (state.error) {
    tabHtml = `
      <div class="rec-scroll">
        <div class="alert-banner is-danger">
          <span class="alert-title">Impossibile completare il caricamento</span>
          <span>${esc(state.error)}</span>
        </div>
        <div class="actions-bar">
          <button type="button" class="btn btn-primary" data-action="refresh">Riprova</button>
        </div>
      </div>
    `;
  } else if (state.activeTab === "anomalies") {
    tabHtml = renderAnomaliesTab();
  } else if (state.activeTab === "entries") {
    tabHtml = renderEntriesTab();
  } else if (state.activeTab === "cashflow") {
    tabHtml = renderCashflowTab();
  } else {
    tabHtml = renderActionsTab();
  }

  rootEl.innerHTML = `
    ${renderHeaderAndKpis()}
    <main class="rec-body">${tabHtml}</main>
    ${renderWritebackModal()}
    ${renderResetModal()}
    ${renderToastHtml()}
  `;
}

// ---------------------------------------------------------------------------
// Event delegation
// ---------------------------------------------------------------------------

rootEl.addEventListener("click", async (event) => {
  const target = event.target.closest("[data-action]");
  if (!target) return;

  const action = target.dataset.action;

  // Prevent anomaly card selection click when pressing an inner button
  if (action === "select-anomaly" && event.target.closest("button")) {
    return;
  }

  if (action === "modal-backdrop") {
    if (event.target === target) {
      if (state.writebackModal && !state.writebackModal.submitting) {
        state.writebackModal = null;
        render();
      } else if (state.resetModal && !state.resetModal.submitting) {
        state.resetModal = null;
        render();
      }
    }
    return;
  }

  if (action === "close-modal") {
    if (state.writebackModal && !state.writebackModal.submitting) {
      state.writebackModal = null;
      render();
    } else if (state.resetModal && !state.resetModal.submitting) {
      state.resetModal = null;
      render();
    }
    return;
  }

  if (action === "refresh") {
    await loadRecData({ toastSuccess: "Dati di riconciliazione aggiornati." });
    return;
  }

  if (action === "switch-tab") {
    const tab = target.dataset.tab;
    if (tab && ["anomalies", "entries", "cashflow", "actions"].includes(tab)) {
      state.activeTab = tab;
      if (tab === "entries" && window.innerWidth < 700) {
        state.mobileView = "list";
      }
      render();
    }
    return;
  }

  if (action === "open-doc") {
    await openDoc({
      path: target.dataset.path || "",
      left: target.dataset.left || "",
      right: target.dataset.right || "",
      view: target.dataset.view || "",
      gsheet: target.dataset.gsheet || "",
    });
    return;
  }

  if (action === "ask-card-summary") {
    await askAssistant(
      `Analizza nel dettaglio la riconciliazione di ${
        state.scenario.companyName || state.scenario.label || "questo prospetto"
      } e indicami le azioni prioritarie su scaduto reale, falsi insoluti e pagamenti fornitori.`
    );
    return;
  }

  if (action === "select-anomaly") {
    const anomId = target.dataset.anomalyId;
    const anom = state.anomalies.find((a) => a.id === anomId);
    if (!anom) return;
    if (state.selectedAnomalyId === anom.id) {
      state.selectedAnomalyId = null;
    } else {
      state.selectedAnomalyId = anom.id;
      syncModelContext(
        `L'utente sta esaminando l'anomalia "${anom.title}"${
          anom.counterparty ? ` per ${anom.counterparty}` : ""
        }${anom.docRef ? ` (documento ${anom.docRef})` : ""}${
          anom.hasAmount ? `, importo ${formatEur(anom.amount)}` : ""
        }.`
      );
    }
    render();
    return;
  }

  if (action === "open-anomaly-writeback") {
    const anom = state.anomalies.find((a) => a.id === target.dataset.anomalyId);
    if (!anom) return;
    openWritebackModal({
      docIds: anom.docIds,
      newStatus: anom.writebackStatus || "Pagata",
      targetLabel: anom.writebackTarget || state.scenario.writebackTarget,
      counterparty: anom.counterparty,
      summary: anom.summary,
    });
    return;
  }

  if (action === "ask-anomaly") {
    const anom = state.anomalies.find((a) => a.id === target.dataset.anomalyId);
    if (!anom) return;
    syncModelContext(
      `L'utente chiede approfondimento sull'anomalia "${anom.title}" (${anom.counterparty || "controparte"}, documento ${anom.docRef || "n/d"}).`
    );
    await askAssistant(
      `Approfondisci questa segnalazione di riconciliazione: "${anom.title}"${
        anom.counterparty ? ` per ${anom.counterparty}` : ""
      }${anom.docRef ? ` (rif. ${anom.docRef})` : ""}. Qual è il passo operativo migliore?`
    );
    return;
  }

  if (action === "entry-filter") {
    state.entryFilter = target.dataset.filter || "all";
    render();
    return;
  }

  if (action === "select-entry") {
    const entryId = target.dataset.entryId;
    const entry = state.entries.find((e) => e.id === entryId);
    if (!entry) return;
    state.selectedEntryId = entry.id;
    state.mobileView = "detail";
    syncModelContext(
      `L'utente sta consultando la partita ${entry.docId} di ${entry.counterparty} (${entry.statusInfo.label}, residuo ${formatEur(entry.residualAmount)}).`
    );
    render();
    return;
  }

  if (action === "mobile-back") {
    state.mobileView = "list";
    render();
    return;
  }

  if (action === "open-entry-writeback") {
    const entry = state.entries.find((e) => e.id === target.dataset.entryId);
    if (!entry) return;
    openWritebackModal({
      docIds:
        entry.writebackDocIds && entry.writebackDocIds.length > 0
          ? entry.writebackDocIds
          : [entry.docId],
      newStatus: entry.writebackStatus || "Pagata",
      targetLabel: state.scenario.writebackTarget,
      counterparty: entry.counterparty,
      summary: entry.reason,
    });
    return;
  }

  if (action === "ask-entry-reminder") {
    const entry = state.entries.find((e) => e.id === target.dataset.entryId);
    if (!entry) return;
    syncModelContext(
      `L'utente vuole preparare un sollecito per la partita ${entry.docId} di ${entry.counterparty} (residuo ${formatEur(entry.residualAmount)}).`
    );
    await askAssistant(
      `Prepara una bozza di sollecito per ${entry.counterparty} relativa al documento ${entry.docId} (residuo ${formatEur(
        entry.residualAmount
      )}, stato: ${entry.statusInfo.label}). Salvala solo in bozza senza inviarla.`
    );
    return;
  }

  if (action === "cashflow-horizon") {
    const h = target.dataset.horizon;
    if (h && state.cashflow[h]) {
      state.cashflowHorizon = h;
      render();
    }
    return;
  }

  if (action === "generate-drafts") {
    await runGenerateDrafts();
    return;
  }

  if (action === "generate-sepa") {
    await runGenerateSepa();
    return;
  }

  if (action === "copy-whatsapp") {
    const box = state.whatsappBoxes.find((w) => w.id === target.dataset.waId);
    if (box) await copyText(box.text);
    return;
  }

  if (action === "open-reset-modal") {
    openResetModal();
    return;
  }

  if (action === "wb-confirm") {
    await confirmWritebackSubmit();
    return;
  }

  if (action === "reset-confirm") {
    await confirmResetSubmit();
    return;
  }
});

rootEl.addEventListener("change", async (event) => {
  const target = event.target;
  if (!target || !target.dataset) return;
  const action = target.dataset.action;

  if (action === "change-source") {
    const nextSource = target.value;
    state.scenario.source = nextSource;
    state.scenario.phase = null;
    await loadRecData({ source: nextSource, phase: null });
    return;
  }

  if (action === "change-phase") {
    const val = target.value;
    const nextPhase = val === "" ? null : Number(val);
    state.scenario.phase = nextPhase;
    await loadRecData({ source: state.scenario.source, phase: nextPhase });
    return;
  }

  if (action === "wb-toggle-check" && state.writebackModal) {
    state.writebackModal.checked = Boolean(target.checked);
    state.writebackModal.error = "";
    render();
    return;
  }

  if (action === "reset-toggle-check" && state.resetModal) {
    state.resetModal.checked = Boolean(target.checked);
    state.resetModal.error = "";
    render();
  }
});

rootEl.addEventListener("input", (event) => {
  const target = event.target;
  if (!target || !target.dataset) return;
  const action = target.dataset.action;

  if (action === "entry-search") {
    state.entrySearch = target.value;
    const cursorPos = target.selectionStart;
    render();
    const input = rootEl.querySelector("#entries-search");
    if (input) {
      input.focus();
      if (typeof cursorPos === "number") {
        input.setSelectionRange(cursorPos, cursorPos);
      }
    }
    return;
  }

  if (action === "reset-phrase-input" && state.resetModal) {
    state.resetModal.phrase = target.value;
    state.resetModal.error = "";
    const btn = rootEl.querySelector('[data-action="reset-confirm"]');
    if (btn) {
      const ok =
        state.resetModal.checked &&
        state.resetModal.phrase.trim().toUpperCase() === RESET_PHRASE &&
        !state.resetModal.submitting;
      btn.disabled = !ok;
    }
  }
});

window.addEventListener("keydown", (event) => {
  if (event.key === "Escape") {
    if (state.writebackModal && !state.writebackModal.submitting) {
      state.writebackModal = null;
      render();
    } else if (state.resetModal && !state.resetModal.submitting) {
      state.resetModal = null;
      render();
    }
  }
});

// ---------------------------------------------------------------------------
// Antigravity App Lifecycle — handlers registered BEFORE app.connect()
// ---------------------------------------------------------------------------

app.ontoolinput = (params) => {
  const requestedTab = params?.arguments?.tab;
  if (["anomalies", "entries", "cashflow", "actions"].includes(requestedTab)) {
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
    applyPayload(payload);
  } else if (result?.isError) {
    state.receivedInitialResult = true;
    state.viewMode = "cruscotto";
    state.error = extractErrorMessage(
      result,
      "Impossibile aprire il cruscotto di riconciliazione."
    );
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
        loadRecData();
      }
    }, 150);
  } catch (err) {
    state.viewMode = "cruscotto";
    state.error = extractErrorMessage(
      err,
      "Connessione al cruscotto non riuscita."
    );
    render();
  }
}

bootstrap();
