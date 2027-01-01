import {
  App,
  applyDocumentTheme,
  applyHostStyleVariables,
  applyHostFonts,
} from "@modelcontextprotocol/ext-apps";

const app = new App({
  name: "Impostazioni Back-Office",
  version: "1.4.0",
});

const SECTIONS = [
  { id: "general", label: "Generali & Controlli" },
  { id: "telegram", label: "Telegram & Remoto" },
  { id: "profile", label: "Profilo Azienda" },
  { id: "email", label: "Email, PEC & Vault" },
  { id: "automations", label: "Avvisi & Scadenziario" },
  { id: "proactive", label: "Assistente Proattivo" },
  { id: "mailing_lists", label: "Newsletter & Disiscrizioni" },
  { id: "antispam", label: "Anti-Spam & Blacklist" },
  { id: "computer_use", label: "AI Computer Use" },
  { id: "remote_support", label: "Assistenza Remota" },
  { id: "installer", label: "Installer" },
];

function getVisibleSections(_d) {
  return SECTIONS;
}

const EMAIL_PRESETS = {
  netsons: { imap_host: "mail.tuodominio.it", imap_port: 993, smtp_host: "mail.tuodominio.it", smtp_port: 465, drafts_folder: "INBOX.Drafts", tipo: "standard" },
  aruba: { imap_host: "imaps.aruba.it", imap_port: 993, smtp_host: "smtps.aruba.it", smtp_port: 465, drafts_folder: "Drafts", tipo: "standard" },
  aruba_pec: { imap_host: "imaps.pec.aruba.it", imap_port: 993, smtp_host: "smtps.pec.aruba.it", smtp_port: 465, drafts_folder: "Drafts", tipo: "pec" },
  legalmail: { imap_host: "mbox.cert.legalmail.it", imap_port: 993, smtp_host: "sendm.cert.legalmail.it", smtp_port: 465, drafts_folder: "Drafts", tipo: "pec" },
  namirial_pec: { imap_host: "mail.sicurezzapostale.it", imap_port: 993, smtp_host: "smtp.sicurezzapostale.it", smtp_port: 465, drafts_folder: "Drafts", tipo: "pec" },
  postecert: { imap_host: "mail.postecert.it", imap_port: 993, smtp_host: "mail.postecert.it", smtp_port: 465, drafts_folder: "Drafts", tipo: "pec" },
  register_pec: { imap_host: "imaps.pec.register.it", imap_port: 993, smtp_host: "smtps.pec.register.it", smtp_port: 465, drafts_folder: "Drafts", tipo: "pec" },
  custom: { imap_host: "", imap_port: 993, smtp_host: "", smtp_port: 465, drafts_folder: "Drafts", tipo: "standard" },
};

const CHAT_MODEL_OPTIONS = [
  { id: "gemini-4-neon-low", label: "Flash (veloce, consigliato)" },
  { id: "gemini-4-neon-medium", label: "Bilanciato" },
  { id: "gemini-4-neon-high", label: "Approfondito" },
];

const state = {
  loading: true,
  busy: false,
  busyOp: null,
  activeSection: "general",
  data: null,
  error: "",
  toast: null,
  toastTimer: null,
  showAddRule: false,
  editingRuleId: null,
  showAddEmail: false,
  editingEmailAlias: null,
  showAddSecret: false,
  showUnlockVault: false,
  showAddTgUser: false,
  pendingConfirm: null,
  proDirty: false,
  mlFilter: "all",
  rsSelectedMode: "read_only",
  rsPollTimer: null,
  instIncludePackages: null,
  instCreateSubfolder: true,
  instIncludeDropKey: null,
  instShowDropKey: false,
  instDestInput: "",
  instLastResult: null,
  spcSyncGitFirst: true,
  spcIncludeSshKey: true,
  spcIncludeInstallerCore: true,
  spcCreateSubfolder: true,
  spcDestInput: "",
  spcLastResult: null,
};

function esc(v) {
  return String(v == null ? "" : v)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function renderToastOnly() {
  const host = document.getElementById("toast-root");
  if (!host) return;
  if (!state.toast) {
    host.innerHTML = "";
    return;
  }
  host.innerHTML = `<div class="toast-bar is-${esc(state.toast.tone)}">${esc(state.toast.text)}</div>`;
}

function showToast(text, tone = "info", durationMs = 3600) {
  if (state.toastTimer) clearTimeout(state.toastTimer);
  state.toast = { text: String(text || ""), tone };
  renderToastOnly();
  if (durationMs > 0) {
    state.toastTimer = setTimeout(() => {
      state.toast = null;
      renderToastOnly();
    }, durationMs);
  } else {
    state.toastTimer = null;
  }
}

const SR_OP_LABELS = {
  refresh: ["Aggiorna stato", "Verifica…"],
  request_stop: ["Ferma turno attivo", "Invio arresto…"],
  cleanup_legacy: ["Disattiva vecchio timer Windows", "Disattivazione…"],
};

function updateBusyIndicator() {
  const btn = document.getElementById("btnReloadAll");
  if (btn) {
    btn.disabled = Boolean(state.busy);
    btn.textContent = state.busy ? "Attendere…" : "Aggiorna";
  }
  document.querySelectorAll('[data-action="sr-op"]').forEach((el) => {
    const op = el.getAttribute("data-op") || "";
    const pair = SR_OP_LABELS[op];
    el.disabled = Boolean(state.busy);
    if (pair) {
      el.textContent = state.busy && state.busyOp === op ? pair[1] : pair[0];
    }
  });
}

function applyHostContext(ctx) {
  if (!ctx) return;
  if (ctx.theme) applyDocumentTheme(ctx.theme);
  if (ctx.styles?.variables) applyHostStyleVariables(ctx.styles.variables);
  if (ctx.styles?.css?.fonts) applyHostFonts(ctx.styles.css.fonts);
}

async function callCfgTool(name, args = {}) {
  state.busy = true;
  updateBusyIndicator();
  try {
    const res = await app.callServerTool({ name, arguments: args });
    const sc = res?.structuredContent;
    if (sc && typeof sc === "object") {
      return sc;
    }
    const txt = res?.content?.[0]?.text || "";
    try {
      return JSON.parse(txt);
    } catch {
      return { ok: !res?.isError, message: txt };
    }
  } catch (err) {
    return { ok: false, error: err?.message || "Errore di comunicazione con il servizio." };
  } finally {
    state.busy = false;
    updateBusyIndicator();
  }
}

function renderDeleteOrConfirm(kind, key, label = "Elimina", extraAttrs = "") {
  const isConfirming =
    state.pendingConfirm &&
    state.pendingConfirm.kind === kind &&
    state.pendingConfirm.key === key;
  if (isConfirming) {
    return `
      <span class="inline-confirm-bar">
        <span class="inline-confirm-label">Sicuro?</span>
        <button type="button" class="btn btn-danger btn-sm" data-action="confirm-delete" data-kind="${esc(kind)}" data-key="${esc(key)}" ${extraAttrs}>Conferma</button>
        <button type="button" class="btn btn-ghost btn-sm" data-action="cancel-delete">Annulla</button>
      </span>
    `;
  }
  return `<button type="button" class="btn btn-danger-ghost btn-sm" data-action="ask-delete" data-kind="${esc(kind)}" data-key="${esc(key)}">${esc(label)}</button>`;
}

async function reloadAll(silent = false) {
  const res = await callCfgTool("bo_app_cfg_load", {});
  if (res && res.ok) {
    state.data = res;
    state.error = "";
    state.loading = false;
    render();
    if (!silent) showToast("Impostazioni aggiornate.", "success");
  } else {
    state.error = (res && res.error) || "Impossibile caricare le impostazioni.";
    state.loading = false;
    render();
  }
}

function formatLastRun(ts) {
  if (!ts || Number(ts) <= 0) return "Nessun controllo registrato oggi";
  try {
    const d = new Date(Number(ts) * 1000);
    return d.toLocaleTimeString("it-IT", { hour: "2-digit", minute: "2-digit" });
  } catch {
    return "Recente";
  }
}

// ============================================================================
// Render delle 6 sezioni
// ============================================================================

function renderGeneralSection(d) {
  const w = d.watcher || {};
  const live = d.watcher_live || {};
  const pollSec = Number(w.poll_interval_seconds || 300);
  const pollOpts = [
    [120, "Ogni 2 min"],
    [300, "Ogni 5 min"],
    [600, "Ogni 10 min"],
    [900, "Ogni 15 min"],
    [1800, "Ogni 30 min"],
  ];
  const pollHasExact = pollOpts.some(([v]) => v === pollSec);
  const qh = w.quiet_hours || { enabled: false, start: "21:00", end: "07:30" };
  const qhOn = Boolean(qh.enabled);
  const pr = (live.online && live.presence) ? live.presence : (w.presence || {});
  const paused = Boolean(pr.local_email_paused || pr.handoff_active);
  const rb = live.remote_bridge || {};
  const qCount = Number(rb.pending_queue_count || 0);
  const hasRemoteNotifs = Boolean(rb.has_notifications && rb.notifications_text);
  const curModel = String(w.interactive_model || "gemini-4-neon-low");
  const modelHasExact = CHAT_MODEL_OPTIONS.some((o) => o.id === curModel);
  const sp = d.send_policy || {};
  const spChannels = Array.isArray(sp.channels) ? sp.channels : [];
  const anyAutoSend = Boolean(sp.any_auto_send);

  return `
    <div class="sec-block">
      <div class="sec-head">Controlli automatici e fascia silenziosa</div>
      <div class="settings-card">
        <div class="s-row">
          <div class="s-row-info">
            <div class="setting-name">Frequenza controlli</div>
            <div class="setting-desc">Ogni quanto verificare automaticamente nuove email e aggiornamenti.</div>
          </div>
          <select id="cfgPollInterval" class="select-inline">
            ${!pollHasExact ? `<option value="${esc(pollSec)}" selected>Ogni ${Math.max(1, Math.round(pollSec / 60))} min</option>` : ""}
            ${pollOpts.map(([v, l]) => `<option value="${v}" ${v === pollSec ? "selected" : ""}>${esc(l)}</option>`).join("")}
          </select>
        </div>
        <div class="s-row-col">
          <div style="display:flex;align-items:center;justify-content:space-between;gap:12px;">
            <div class="s-row-info">
              <div class="setting-name">Fascia silenziosa</div>
              <div class="setting-desc">Sospende le elaborazioni automatiche nelle ore notturne o fuori orario.</div>
            </div>
            <button type="button" class="ios-switch ${qhOn ? "on" : ""}" data-action="toggle-quiet" data-val="${!qhOn}" role="switch" aria-checked="${qhOn}"><span class="ios-switch-knob"></span></button>
          </div>
          ${qhOn ? `
            <div class="inline-controls">
              <label class="time-field">Dalle <input id="cfgQuietStart" class="time-input" type="time" value="${esc(qh.start || "21:00")}" /></label>
              <label class="time-field">Alle <input id="cfgQuietEnd" class="time-input" type="time" value="${esc(qh.end || "07:30")}" /></label>
              <button type="button" class="btn btn-secondary btn-sm" data-action="save-quiet-times">Salva orari</button>
            </div>
          ` : ""}
        </div>
      </div>
    </div>

    <div class="sec-block">
      <div class="sec-head">Conferma prima di inviare messaggi</div>
      <div class="settings-card">
        <div class="s-row">
          <div class="s-row-info">
            <div class="setting-desc">Quando è attivo, l'assistente prepara sempre una bozza e ti chiede conferma prima di inviare. Puoi disattivarlo singolarmente per i canali su cui preferisci l'invio diretto.</div>
          </div>
        </div>
        ${spChannels.map((ch) => {
          const req = ch.require_confirmation !== false;
          return `
            <div class="s-row">
              <div class="s-row-info">
                <div class="inline-controls">
                  <span class="setting-name">${esc(ch.label || ch.channel)}</span>
                  <span class="pill ${req ? "is-ok" : "is-warn"}">${req ? "Conferma attiva" : "Invio diretto"}</span>
                </div>
                <div class="setting-desc">${esc(ch.description || "")}</div>
              </div>
              <button
                type="button"
                class="ios-switch ${req ? "on" : ""}"
                data-action="send-policy-toggle"
                data-channel="${esc(ch.channel)}"
                data-val="${!req}"
                role="switch"
                aria-checked="${req}"
              ><span class="ios-switch-knob"></span></button>
            </div>
          `;
        }).join("")}
        ${anyAutoSend ? `
          <div class="s-row">
            <div class="s-row-info">
              <div class="setting-desc">Vuoi tornare alla protezione massima su tutti i canali?</div>
            </div>
            <button type="button" class="btn btn-secondary btn-sm" data-action="send-policy-reset">Ripristina conferme su tutti i canali</button>
          </div>
        ` : ""}
      </div>
    </div>

    <div class="sec-block">
      <div class="sec-head">Dove gestire le notifiche email</div>
      <div class="settings-card">
        <div class="s-row-col">
          <div style="display:flex;align-items:center;justify-content:space-between;gap:10px;flex-wrap:wrap;">
            <div class="s-row-info">
              <div class="setting-name">Dispositivo in controllo</div>
              <div class="setting-desc">${paused
                ? "Le notifiche email vengono gestite su Telegram mentre sei fuori ufficio o col PC in pausa."
                : "Questo PC gestisce le notifiche email. Quando è spento subentra Telegram automaticamente."}</div>
            </div>
            <span class="pill ${paused ? "is-warn" : "is-ok"}">${paused ? "Telegram attivo" : "PC attivo"}</span>
          </div>
          <div class="seg-control full">
            <button type="button" class="seg-opt ${paused ? "" : "active-ok"}" data-action="set-presence" data-paused="false">Questo PC</button>
            <button type="button" class="seg-opt ${paused ? "active-warn" : ""}" data-action="set-presence" data-paused="true">Telegram (fuori ufficio)</button>
          </div>
        </div>
      </div>
    </div>

    <div class="sec-block">
      <div class="sec-head">Promemoria dal telefono &amp; Azioni rapide</div>
      <div class="settings-card">
        <div class="s-row">
          <div class="s-row-info">
            <div class="inline-controls">
              <span class="setting-name">Sincronizzazione promemoria</span>
              <span class="pill ${qCount > 0 ? "is-info" : "is-ok"}">${qCount > 0 ? `${qCount} in attesa` : "Allineato"}</span>
            </div>
            <div class="setting-desc">${live.online ? "Servizio notifiche attivo sul PC." : "Servizio notifiche attualmente non attivo."}</div>
          </div>
          <div class="inline-controls">
            <button type="button" class="btn btn-secondary btn-sm" data-action="watcher-op" data-op="sync_remote" ${!live.online ? "disabled" : ""}>Sincronizza ora</button>
          </div>
        </div>
        ${hasRemoteNotifs ? `
          <div class="s-row-col">
            <div style="display:flex;align-items:center;justify-content:space-between;gap:8px;">
              <span class="setting-name">Avvisi dal telefono</span>
              <button type="button" class="btn btn-ghost btn-sm" data-action="watcher-op" data-op="clear_remote_notifications">Segna letti</button>
            </div>
            <div class="setting-desc" style="white-space:pre-wrap;">${esc(rb.notifications_text)}</div>
          </div>
        ` : ""}
        <div class="s-row">
          <div class="s-row-info">
            <div class="setting-name">Centro Notifiche &amp; Controllo immediato</div>
            <div class="setting-desc">${live.online ? `Notifiche non lette: ${Number(live.unread_count || 0)}.` : "Avvia Antigravity in background per attivare le notifiche."}</div>
          </div>
          <div class="inline-controls">
            <button type="button" class="btn btn-secondary btn-sm" data-action="watcher-op" data-op="poll_now" ${!live.online ? "disabled" : ""}>Controlla ora</button>
            <button type="button" class="btn btn-secondary btn-sm" data-action="watcher-op" data-op="ack_all" ${!live.online ? "disabled" : ""}>Segna tutto letto</button>
            ${live.online ? `<button type="button" class="btn btn-ghost btn-sm" data-action="watcher-op" data-op="open_notifications_ui">Apri Centro Notifiche</button>` : ""}
          </div>
        </div>
      </div>
    </div>

    <details class="more-panel">
      <summary><span>Opzioni avanzate</span><span>Espandi</span></summary>
      <div class="more-body">
        <div class="s-row" style="padding:4px 0;">
          <div class="s-row-info">
            <div class="setting-name">Modello per nuove chat</div>
            <div class="setting-desc">Modello usato quando apri una nuova conversazione dal Centro Notifiche.</div>
          </div>
          <select id="cfgInteractiveModel" class="select-inline">
            ${!modelHasExact ? `<option value="${esc(curModel)}" selected>${esc(curModel)}</option>` : ""}
            ${CHAT_MODEL_OPTIONS.map((o) => `<option value="${esc(o.id)}" ${o.id === curModel ? "selected" : ""}>${esc(o.label)}</option>`).join("")}
          </select>
        </div>
      </div>
    </details>
  `;
}

function formatTimeHHMM(val) {
  if (val == null || val === "") return "";
  try {
    const d = typeof val === "number" || /^\d+(\.\d+)?$/.test(String(val).trim())
      ? new Date(Number(val) * 1000)
      : new Date(String(val));
    if (Number.isNaN(d.getTime())) return "";
    return d.toLocaleTimeString("it-IT", { hour: "2-digit", minute: "2-digit" });
  } catch {
    return "";
  }
}

function renderTelegramSection(d) {
  const sr = d.shift_relay || {};
  const tg = d.telegram || {};
  const strictOn = Boolean(tg.strict_mode);
  const allowed = Array.isArray(tg.allowed) ? tg.allowed : [];
  const bots = Array.isArray(tg.bots) && tg.bots.length
    ? tg.bots.map((b) => `${b.display_name}: ${b.bot_username}`).join(" · ")
    : (tg.bot_username || "Non configurato");

  const isActive = Boolean(sr.active);
  const isStopping = Boolean(sr.active && sr.handoff_pending);
  const isConfigured = Boolean(sr.kv_configured);
  const statusPillCls = isStopping ? "is-warn" : (isActive ? "is-ok" : (isConfigured ? "" : "is-warn"));
  const statusPillTxt = isStopping
    ? "Chiusura in corso…"
    : (isActive ? "Attivo in Cloud" : (isConfigured ? "In pausa / Fuori orario" : "Collegamento cloud non configurato"));

  const startedHHMM = formatTimeHHMM(sr.started_at);
  const endsHHMM = formatTimeHHMM(sr.ends_at);
  const updatedHHMM = formatTimeHHMM(sr.updated_at);
  const lastRelHHMM = formatTimeHHMM(sr.last_released_at);

  const presets = Array.isArray(sr.presets) && sr.presets.length ? sr.presets : [
    { id: "08_2015", label: "08:00 – 20:15 (4 turni, ~12h15m — consigliata)" },
    { id: "08_20", label: "08:00 – 19:58 (3 turni, ~12h — margine extra)" },
    { id: "09_2115", label: "09:00 – 21:15 (4 turni, ~12h15m — allineata al reset 09:00)" },
    { id: "08_2h", label: "08:00 – 22:58 dinamico (7 turni da 2h + PC locale)" },
  ];
  const curPreset = String(sr.preset || "08_2015");
  const slotsDisplay = Array.isArray(sr.slots_display) && sr.slots_display.length
    ? sr.slots_display
    : ["08:00 – 11:58", "12:00 – 15:58", "16:00 – 19:58", "20:00 – 20:15"];
  const autoHours = Array.isArray(sr.automation_hours) && sr.automation_hours.length
    ? sr.automation_hours.join(", ")
    : "08:00, 12:00, 16:00, 20:00";

  const statusMetaParts = [`Bot: <strong>${esc(bots)}</strong>`];
  if (isActive) {
    if (startedHHMM) statusMetaParts.push(`Avviato alle ${esc(startedHHMM)}`);
    if (endsHHMM) statusMetaParts.push(`Fine turno ${esc(endsHHMM)}`);
    if (updatedHHMM) statusMetaParts.push(`Ultimo segnale ${esc(updatedHHMM)}`);
  } else if (lastRelHHMM) {
    statusMetaParts.push(`Ultimo turno chiuso alle ${esc(lastRelHHMM)}`);
  }

  return `
    <div class="sec-block">
      <div class="sec-head">Assistente Telegram (Cloud)</div>
      <div class="settings-card">
        <div class="s-row">
          <div class="s-row-info">
            <div class="inline-controls">
              <span class="setting-name">Stato servizio in Cloud</span>
              <span class="pill ${statusPillCls}">${esc(statusPillTxt)}</span>
            </div>
            <div class="setting-desc">${
              isActive
                ? `In ascolto automatico dal cloud (non serve tenere acceso il PC).${endsHHMM ? ` Turno attuale attivo fino alle ${esc(endsHHMM)}.` : ""}`
                : "Il servizio gira automaticamente in cloud negli orari programmati, senza bisogno di tenere acceso il PC."
            }</div>
            <div class="rule-meta-line">${statusMetaParts.join(" · ")}</div>
          </div>
          <div class="inline-controls">
            <button type="button" class="btn btn-secondary btn-sm" data-action="sr-op" data-op="refresh">Aggiorna stato</button>
            ${isActive && !isStopping ? `<button type="button" class="btn btn-danger-ghost btn-sm" data-action="sr-op" data-op="request_stop">Ferma turno attivo</button>` : ""}
          </div>
        </div>
        ${sr.legacy_keepalive_active ? `
          <div class="s-row-col">
            <div class="alert-note is-warning">
              <span class="alert-note-title">Vecchio timer locale su Windows ancora attivo</span>
              <span>Con il nuovo sistema in cloud il vecchio timer su questo PC non serve più e può creare doppioni. Disattivalo con un clic.</span>
            </div>
            <div class="form-footer">
              <button type="button" class="btn btn-primary btn-sm" data-action="sr-op" data-op="cleanup_legacy">Disattiva vecchio timer Windows</button>
            </div>
          </div>
        ` : ""}
      </div>
    </div>

    <div class="sec-block">
      <div class="sec-head">Orari di copertura automatica</div>
      <div class="settings-card">
        <div class="s-row">
          <div class="s-row-info">
            <div class="setting-name">Fascia oraria giornaliera</div>
            <div class="setting-desc">Copertura automatica in 4 turni senza consumi notturni (rispetta il limite giornaliero del servizio cloud).</div>
          </div>
          <select id="srPresetSelect" class="select-inline">
            ${presets.map((p) => `<option value="${esc(p.id)}" ${p.id === curPreset ? "selected" : ""}>${esc(p.label)}</option>`).join("")}
          </select>
        </div>
        <div class="s-row-col">
          <div class="sr-slots-row">
            ${slotsDisplay.map((s) => `<span class="pill is-info">${esc(s)}</span>`).join("")}
          </div>
          <div class="setting-desc">Orari di avvio nelle Automazioni Cloud: <strong>${esc(autoHours)}</strong> (modello: <strong>Flash</strong>). Notte spenta.</div>
        </div>
      </div>
      <details class="more-panel">
        <summary><span>Configurazione Automazioni Cloud (prompt pronto da copiare)</span><span>Espandi</span></summary>
        <div class="more-body">
          <ol class="sr-steps-list">
            <li>Apri <strong>Automations</strong> in Antigravity sul progetto remoto e crea o aggiorna le 4 automazioni giornaliere agli orari <strong>${esc(autoHours)}</strong>.</li>
            <li>Imposta il modello su <strong>Flash</strong> in ciascuna delle 4 automazioni.</li>
            <li>Copia e incolla il prompt qui sotto tale e quale in tutte e 4 le automazioni.</li>
          </ol>
          <textarea id="srPromptBox" class="field-input sr-prompt-box" readonly rows="10">${esc(sr.prompt_template || "")}</textarea>
          <div class="form-footer">
            <button type="button" class="btn btn-primary btn-sm" data-action="sr-copy-prompt">Copia prompt</button>
          </div>
        </div>
      </details>
    </div>

    <div class="sec-block">
      <div class="sec-head">Utenti autorizzati su Telegram</div>
      <div class="settings-card">
        <div class="s-row">
          <div class="s-row-info">
            <div class="setting-name">Modalità rigida (blocca sconosciuti)</div>
            <div class="setting-desc">Se attiva, ignora silenziosamente chiunque non sia già autorizzato in elenco.</div>
          </div>
          <button type="button" class="ios-switch ${strictOn ? "on" : ""}" data-action="tg-strict" data-val="${!strictOn}" role="switch" aria-checked="${strictOn}"><span class="ios-switch-knob"></span></button>
        </div>
        ${!allowed.length ? `
          <div class="s-row"><div class="setting-desc">Nessun utente autorizzato configurato.</div></div>
        ` : allowed.map((u) => {
          const fullName = `${u.nome || ""} ${u.cognome || ""}`.trim() || u.numero || u.id || "Utente";
          const role = u.role || "titolare";
          return `
            <div class="s-row">
              <div class="s-row-info">
                <div class="inline-controls">
                  <span class="setting-name">${esc(fullName)}</span>
                  <span class="pill ${u.id ? "is-ok" : "is-warn"}">${u.id ? "Verificato" : "In attesa di 1° messaggio"}</span>
                </div>
                <div class="setting-desc">${esc(u.numero || "Telefono non indicato")}</div>
              </div>
              <div class="inline-controls">
                <select class="select-inline" data-action="tg-role" data-id="${esc(u.id || "")}" data-num="${esc(u.numero || "")}">
                  ${["titolare", "amministrazione", "tecnico", "operatore"].map((r) => `<option value="${r}" ${r === role ? "selected" : ""}>${esc(r)}</option>`).join("")}
                </select>
                ${renderDeleteOrConfirm("tg", `${u.id || ""}|${u.numero || ""}|${u.nome || ""}`, "Rimuovi", `data-id="${esc(u.id || "")}" data-num="${esc(u.numero || "")}" data-nome="${esc(u.nome || "")}"`)}
              </div>
            </div>
          `;
        }).join("")}
        <div class="s-row" style="justify-content:flex-end;">
          <button type="button" class="btn btn-secondary btn-sm" data-action="toggle-add-tg-user">${state.showAddTgUser ? "Chiudi modulo" : "+ Aggiungi utente"}</button>
        </div>
        ${state.showAddTgUser ? `
          <div class="form-box">
            <div class="field-grid">
              <div class="field-group"><label class="field-label">Nome</label><input id="tgNewNome" class="field-input" type="text" placeholder="Es. Mario" /></div>
              <div class="field-group"><label class="field-label">Cognome</label><input id="tgNewCognome" class="field-input" type="text" placeholder="Es. Rossi" /></div>
              <div class="field-group"><label class="field-label">Numero di telefono</label><input id="tgNewNumero" class="field-input" type="text" placeholder="Es. +39 333 1234567" /></div>
              <div class="field-group">
                <label class="field-label">Ruolo</label>
                <select id="tgNewRole" class="field-input">
                  <option value="titolare">Titolare</option>
                  <option value="amministrazione">Amministrazione</option>
                  <option value="tecnico">Tecnico</option>
                  <option value="operatore">Operatore</option>
                </select>
              </div>
            </div>
            <div class="form-footer">
              <button type="button" class="btn btn-primary btn-sm" data-action="tg-add-submit">Salva utente</button>
            </div>
          </div>
        ` : ""}
      </div>
    </div>
  `;
  syncRsPolling();
}

function computeCommPreview(register, rawTitle) {
  const reg = String(register || "").trim().toLowerCase() === "lei" ? "lei" : "default";
  const title = String(rawTitle || "").replace(/[`<>"]/g, "").replace(/--+/g, " ").replace(/\s+/g, " ").trim().slice(0, 60);
  if (reg === "lei" && title) {
    return `Buongiorno ${title}, sono a Sua disposizione, mi dica da dove dobbiamo partire.`;
  }
  if (reg === "lei") {
    return "Buongiorno, sono a Sua disposizione, mi dica pure da dove dobbiamo partire.";
  }
  if (title) {
    return `Buongiorno ${title}, sono qui per aiutarti: dimmi pure da dove vuoi partire.`;
  }
  return "Comportamento predefinito (tono cordiale del tu — nessuna istruzione aggiuntiva).";
}

function renderProfileSection(d) {
  const p = d.profile || {};
  const comm = d.communication_style || {
    register: p.comm_register || "default",
    title: p.comm_title || "",
  };
  const commReg = comm.register === "lei" ? "lei" : "default";
  const commTitle = comm.title || "";
  const commPreview = computeCommPreview(commReg, commTitle);
  const pecAccounts = (Array.isArray(d.email_accounts) ? d.email_accounts : []).filter((a) => a && a.tipo === "pec");
  const extraPecs = pecAccounts.length > 1
    ? pecAccounts.filter((a) => a.email && a.email.toLowerCase() !== String(p.pec_indirizzo || "").toLowerCase())
    : [];
  return `
    <div class="sec-block">
      <div class="sec-head">Anagrafica &amp; Dati Fiscali</div>
      <div class="settings-card">
        <div class="form-box">
          <div class="field-grid">
            <div class="field-group"><label class="field-label">Ragione sociale / Studio</label><input id="profRagione" class="field-input" type="text" value="${esc(p.ragione_sociale)}" /></div>
            <div class="field-group"><label class="field-label">Forma giuridica</label><input id="profForma" class="field-input" type="text" value="${esc(p.forma_giuridica)}" placeholder="Es. S.r.l., Ditta individuale" /></div>
            <div class="field-group"><label class="field-label">Partita IVA</label><input id="profPiva" class="field-input" type="text" value="${esc(p.partita_iva)}" /></div>
            <div class="field-group"><label class="field-label">Codice Fiscale</label><input id="profCf" class="field-input" type="text" value="${esc(p.codice_fiscale)}" /></div>
            <div class="field-group"><label class="field-label">Codice SDI</label><input id="profSdi" class="field-input" type="text" value="${esc(p.codice_sdi)}" /></div>
            <div class="field-group">
              <label class="field-label">Regime fiscale</label>
              <select id="profRegime" class="field-input">
                <option value="RF01" ${p.regime_fiscale === "RF01" ? "selected" : ""}>RF01 — Ordinario</option>
                <option value="RF19" ${p.regime_fiscale === "RF19" ? "selected" : ""}>RF19 — Forfettario</option>
                <option value="RF02" ${p.regime_fiscale === "RF02" ? "selected" : ""}>RF02 — Contribuenti minimi</option>
              </select>
            </div>
            <div class="field-group"><label class="field-label">Sede legale</label><input id="profSede" class="field-input" type="text" value="${esc(p.sede_legale)}" /></div>
            <div class="field-group"><label class="field-label">Rappresentante legale</label><input id="profRappr" class="field-input" type="text" value="${esc(p.rappresentante_legale)}" /></div>
          </div>
        </div>
      </div>
    </div>

    <div class="sec-block">
      <div class="sec-head">Coordinate Bancarie Principali</div>
      <div class="settings-card">
        <div class="form-box">
          <div class="field-grid">
            <div class="field-group"><label class="field-label">Etichetta conto</label><input id="profIbanLbl" class="field-input" type="text" value="${esc(p.iban_etichetta)}" placeholder="Es. Conto Principale" /></div>
            <div class="field-group"><label class="field-label">Banca / Istituto</label><input id="profIbanBanca" class="field-input" type="text" value="${esc(p.iban_banca)}" /></div>
            <div class="field-group"><label class="field-label">IBAN</label><input id="profIban" class="field-input" type="text" value="${esc(p.iban)}" /></div>
            <div class="field-group"><label class="field-label">BIC / SWIFT</label><input id="profBic" class="field-input" type="text" value="${esc(p.bic)}" /></div>
          </div>
        </div>
      </div>
    </div>

    <div class="sec-block">
      <div class="sec-head">Canali Principali &amp; Cartella Documenti</div>
      <div class="settings-card">
        <div class="form-box">
          <div class="setting-desc">Indirizzi di riferimento aziendali. Le caselle collegate per leggere e inviare posta si gestiscono nella sezione <strong>Email, PEC &amp; Vault</strong>.</div>
          <div class="field-grid">
            <div class="field-group"><label class="field-label">Email primaria</label><input id="profEmail1" class="field-input" type="email" value="${esc(p.email_primaria)}" /></div>
            <div class="field-group"><label class="field-label">Email secondaria</label><input id="profEmail2" class="field-input" type="email" value="${esc(p.email_secondaria)}" /></div>
            <div class="field-group">
              <label class="field-label">${pecAccounts.length > 1 ? "Indirizzo PEC principale" : "Indirizzo PEC"}</label>
              <input id="profPec" class="field-input" type="email" value="${esc(p.pec_indirizzo)}" />
              ${extraPecs.length ? `<div class="setting-desc">Altre PEC collegate: ${esc(extraPecs.map((x) => x.email).join(", "))} (gestibili in Email, PEC &amp; Vault).</div>` : ""}
            </div>
            <div class="field-group"><label class="field-label">Account Google Calendar</label><input id="profCal" class="field-input" type="email" value="${esc(p.calendario_account)}" /></div>
            <div class="field-group"><label class="field-label">Gestionale in uso</label><input id="profGest" class="field-input" type="text" value="${esc(p.gestionale)}" placeholder="Es. Danea, TeamSystem, Fatture in Cloud" /></div>
            <div class="field-group"><label class="field-label">CRM (opzionale)</label><input id="profCrm" class="field-input" type="text" value="${esc(p.crm)}" placeholder="Es. HubSpot, Pipedrive, Zoho" /></div>
            <div class="field-group field-full"><label class="field-label">Cartella documenti locale</label><input id="profWorkDir" class="field-input" type="text" value="${esc(p.work_dir)}" placeholder="Es. D:/Documenti/Back-Office Documenti" /></div>
          </div>
          <div class="form-footer">
            <button type="button" class="btn btn-primary" data-action="save-profile">Salva profilo aziendale</button>
          </div>
        </div>
      </div>
    </div>

    <div class="sec-block">
      <div class="sec-head">Stile di Comunicazione dell'Assistente</div>
      <div class="settings-card">
        <div class="form-box">
          <div class="setting-desc">Scegli come il tuo assistente deve rivolgersi a te in chat e su Telegram. Con l'impostazione predefinita mantiene il tono cordiale abituale del tu. Le modifiche sono attive dalla prossima chat.</div>
          <div class="field-grid">
            <div class="field-group">
              <label class="field-label">Registro di cortesia</label>
              <select id="profCommRegister" class="field-input" data-action="comm-style-change">
                <option value="default" ${commReg === "default" ? "selected" : ""}>Predefinito — del tu</option>
                <option value="lei" ${commReg === "lei" ? "selected" : ""}>Formale — del Lei</option>
              </select>
            </div>
            <div class="field-group">
              <label class="field-label">Qualifica / Appellativo (opzionale)</label>
              <input id="profCommTitle" class="field-input" type="text" list="profCommTitleList" value="${esc(commTitle)}" placeholder="Opzionale (es. Ingegnere, Dottore, Avvocato)" data-action="comm-style-change" />
              <datalist id="profCommTitleList">
                <option value="Dottore"></option>
                <option value="Dottoressa"></option>
                <option value="Ingegnere"></option>
                <option value="Avvocato"></option>
                <option value="Architetto"></option>
                <option value="Geometra"></option>
                <option value="Ragioniere"></option>
                <option value="Direttore"></option>
                <option value="Prof."></option>
                <option value="Prof.ssa"></option>
              </datalist>
            </div>
            <div class="field-group field-full">
              <div class="setting-desc"><strong>Anteprima saluto:</strong> <span id="profCommPreview">${esc(commPreview)}</span></div>
            </div>
          </div>
          <div class="form-footer">
            <button type="button" class="btn btn-primary" data-action="save-comm-style">Salva stile comunicazione</button>
          </div>
        </div>
      </div>
    </div>
  `;
  syncRsPolling();
}

function renderEmailVaultSection(d) {
  const accounts = Array.isArray(d.email_accounts) ? d.email_accounts : [];
  const stdAccounts = accounts.filter((a) => a.tipo !== "pec");
  const pecAccounts = accounts.filter((a) => a.tipo === "pec");
  const showGrouped = accounts.length > 1;
  const vault = d.vault || {};
  const keys = Array.isArray(vault.keys) ? vault.keys : [];
  const editingAcc = state.editingEmailAlias
    ? accounts.find((a) => a.alias === state.editingEmailAlias) || null
    : null;
  const isEditingPec = (editingAcc?.tipo || "standard") === "pec";
  const renderEmailRow = (a) => {
    const isPec = a.tipo === "pec";
    const watchOn = a.monitor_in_watcher !== false;
    const defBadge = isPec
      ? (pecAccounts.length > 1 && a.is_default_pec ? `<span class="pill is-ok">PEC predefinita</span>` : "")
      : (a.is_default ? `<span class="pill is-ok">Predefinita</span>` : "");
    return `
      <div class="s-row">
        <div class="s-row-info">
          <div class="inline-controls">
            <span class="setting-name">${esc(a.email)}</span>
            <span class="pill ${isPec ? "is-info" : ""}">${isPec ? "PEC" : "Email"}</span>
            ${defBadge}
          </div>
          <div class="setting-desc">Alias: ${esc(a.alias)} · Provider: ${esc(a.provider)} · Server: ${esc(a.imap_host)}</div>
        </div>
        <div class="inline-controls">
          ${showGrouped ? `
            <button type="button" class="btn btn-ghost btn-sm" data-action="email-toggle-watcher" data-alias="${esc(a.alias)}" data-val="${!watchOn}" title="Attiva o disattiva le notifiche automatiche per questa casella">${watchOn ? "Notifiche ON" : "Notifiche OFF"}</button>
          ` : ""}
          <button type="button" class="btn btn-secondary btn-sm" data-action="email-test" data-alias="${esc(a.alias)}">Verifica</button>
          <button type="button" class="btn btn-ghost btn-sm" data-action="email-edit" data-alias="${esc(a.alias)}">Modifica</button>
          ${renderDeleteOrConfirm("email", a.alias, "Elimina")}
        </div>
      </div>
    `;
  };

  return `
    <div class="sec-block">
      <div class="sec-head">Caselle Email &amp; PEC Aziendali</div>
      <div class="settings-card">
        ${!accounts.length ? `
          <div class="s-row"><div class="setting-desc">Nessuna casella email/PEC configurata.</div></div>
        ` : showGrouped ? `
          ${stdAccounts.length ? `<div class="s-row" style="padding-bottom:2px;"><div class="setting-desc" style="font-weight:600;">Email ordinarie (${stdAccounts.length})</div></div>${stdAccounts.map(renderEmailRow).join("")}` : ""}
          ${pecAccounts.length ? `<div class="s-row" style="padding-bottom:2px;"><div class="setting-desc" style="font-weight:600;">Posta Certificata PEC (${pecAccounts.length})</div></div>${pecAccounts.map(renderEmailRow).join("")}` : ""}
        ` : accounts.map(renderEmailRow).join("")}
        <div class="s-row" style="justify-content:flex-end;">
          <button type="button" class="btn btn-secondary btn-sm" data-action="toggle-add-email">${state.showAddEmail ? "Chiudi modulo" : "+ Aggiungi casella"}</button>
        </div>
        ${state.showAddEmail ? `
          <div class="form-box">
            <div class="field-grid">
              <div class="field-group">
                <label class="field-label">Preset provider</label>
                <select id="emPreset" class="field-input" data-action="email-preset-change">
                  <option value="netsons" ${(editingAcc?.provider || "netsons") === "netsons" ? "selected" : ""}>Netsons / cPanel</option>
                  <option value="aruba" ${editingAcc?.provider === "aruba" ? "selected" : ""}>Aruba Mail</option>
                  <option value="aruba_pec" ${editingAcc?.provider === "aruba_pec" ? "selected" : ""}>Aruba PEC</option>
                  <option value="legalmail" ${editingAcc?.provider === "legalmail" ? "selected" : ""}>Legalmail PEC</option>
                  <option value="namirial_pec" ${editingAcc?.provider === "namirial_pec" ? "selected" : ""}>Namirial PEC</option>
                  <option value="postecert" ${editingAcc?.provider === "postecert" ? "selected" : ""}>PosteCert PEC</option>
                  <option value="register_pec" ${editingAcc?.provider === "register_pec" ? "selected" : ""}>Register PEC</option>
                  <option value="custom" ${editingAcc?.provider === "custom" ? "selected" : ""}>Personalizzato</option>
                </select>
              </div>
              <div class="field-group">
                <label class="field-label">Tipo casella</label>
                <select id="emTipo" class="field-input" data-action="email-tipo-change">
                  <option value="standard" ${(editingAcc?.tipo || "standard") === "standard" ? "selected" : ""}>Email ordinaria</option>
                  <option value="pec" ${editingAcc?.tipo === "pec" ? "selected" : ""}>PEC</option>
                </select>
              </div>
              <div class="field-group"><label class="field-label">Alias breve (senza spazi)</label><input id="emAlias" class="field-input" type="text" value="${esc(editingAcc?.alias || "")}" ${editingAcc ? "readonly" : ""} placeholder="Es. info_azienda" /></div>
              <div class="field-group"><label class="field-label">Indirizzo email</label><input id="emEmail" class="field-input" type="email" value="${esc(editingAcc?.email || "")}" placeholder="info@azienda.it" /></div>
              <div class="field-group"><label class="field-label">Nome visualizzato</label><input id="emDisplay" class="field-input" type="text" value="${esc(editingAcc?.display_name || "")}" placeholder="Es. Studio Rossi" /></div>
              <div class="field-group"><label class="field-label">Password casella (salvata cifrata, opzionale se invariata)</label><input id="emPass" class="field-input" type="password" placeholder="••••••••" /></div>
              <div class="field-group"><label class="field-label">Server posta in arrivo (IMAP)</label><input id="emImapHost" class="field-input" type="text" value="${esc(editingAcc?.imap_host || "mail.tuodominio.it")}" /></div>
              <div class="field-group"><label class="field-label">Porta IMAP</label><input id="emImapPort" class="field-input" type="number" value="${esc(editingAcc?.imap_port || 993)}" /></div>
              <div class="field-group"><label class="field-label">Server posta in uscita (SMTP)</label><input id="emSmtpHost" class="field-input" type="text" value="${esc(editingAcc?.smtp_host || "mail.tuodominio.it")}" /></div>
              <div class="field-group"><label class="field-label">Porta SMTP</label><input id="emSmtpPort" class="field-input" type="number" value="${esc(editingAcc?.smtp_port || 465)}" /></div>
              <div class="field-group"><label class="field-label">Cartella Bozze (IMAP)</label><input id="emDraftsFolder" class="field-input" type="text" value="${esc(editingAcc?.drafts_folder || "INBOX.Drafts")}" placeholder="Es. INBOX.Drafts o Drafts" /></div>
              <div class="field-group">
                <label class="field-label">Modalità connessione</label>
                <select id="emTransport" class="field-input">
                  <option value="auto" ${(editingAcc?.transport || "auto") === "auto" ? "selected" : ""}>Automatica (consigliata)</option>
                  <option value="direct" ${editingAcc?.transport === "direct" ? "selected" : ""}>Diretta (IMAP/SMTP)</option>
                  <option value="worker" ${(editingAcc?.transport === "worker" || editingAcc?.transport === "bridge") ? "selected" : ""}>Bridge remoto</option>
                </select>
              </div>
            </div>
            <label class="confirm-check"><input id="emDefault" type="checkbox" ${isEditingPec ? (editingAcc?.is_default_pec ? "checked" : "") : (editingAcc?.is_default ? "checked" : "")} /> <span id="emDefaultLbl">${isEditingPec ? "Imposta come PEC predefinita" : "Imposta come casella predefinita"}</span></label>
            <label class="confirm-check"><input id="emMonitorWatcher" type="checkbox" ${editingAcc?.monitor_in_watcher !== false ? "checked" : ""} /> Monitora in automatico (notifiche in background)</label>
            <div class="form-footer">
              <button type="button" class="btn btn-primary btn-sm" data-action="email-save-submit">Salva casella</button>
            </div>
          </div>
        ` : ""}
      </div>
    </div>

    <div class="sec-block">
      <div class="sec-head">Archivio Sicuro Credenziali (Cifrato)</div>
      <div class="settings-card">
        <div class="s-row">
          <div class="s-row-info">
            <div class="inline-controls">
              <span class="setting-name">Stato archivio credenziali</span>
              <span class="pill ${vault.key_configured ? "is-ok" : (vault.cache_ready ? "is-info" : "is-warn")}">${vault.key_configured ? "Pronto (lettura e scrittura)" : (vault.cache_ready ? "Attivo in lettura (chiave locale assente)" : "Da sbloccare")}</span>
            </div>
            <div class="setting-desc">Le password e i token salvati qui sono cifrati sul disco e non passano mai nella chat.</div>
          </div>
          <div class="inline-controls">
            ${!vault.key_configured ? `<button type="button" class="btn btn-secondary btn-sm" data-action="toggle-unlock-vault">${state.showUnlockVault ? "Chiudi sblocco" : "Sblocca per modifiche"}</button>` : ""}
            <button type="button" class="btn btn-secondary btn-sm" data-action="toggle-add-secret">${state.showAddSecret ? "Chiudi modulo" : "+ Salva password / token"}</button>
          </div>
        </div>
        ${state.showUnlockVault ? `
          <div class="form-box">
            <div class="field-grid">
              <div class="field-group field-full"><label class="field-label">Passphrase archivio credenziali</label><input id="vaultUnlockPass" class="field-input" type="password" placeholder="Inserisci la passphrase del Vault" /></div>
            </div>
            <label class="confirm-check"><input id="vaultSaveKeyFile" type="checkbox" checked /> Ricorda chiave su questo PC (file locale escluso da Git)</label>
            <div class="form-footer">
              <button type="button" class="btn btn-primary btn-sm" data-action="vault-unlock-submit">Sblocca archivio</button>
            </div>
          </div>
        ` : ""}
        ${state.showAddSecret ? `
          <div class="form-box">
            <div class="field-grid">
              <div class="field-group"><label class="field-label">Nome chiave</label><input id="secName" class="field-input" type="text" placeholder="Es. TELEGRAM_BOT_TOKEN o EMAIL_PASS_INFO" /></div>
              <div class="field-group"><label class="field-label">Valore segreto</label><input id="secValue" class="field-input" type="password" placeholder="Incolla password o token" /></div>
            </div>
            <div class="form-footer">
              <button type="button" class="btn btn-primary btn-sm" data-action="vault-save-submit">Salva cifrato</button>
            </div>
          </div>
        ` : ""}
        ${!keys.length ? `
          <div class="s-row"><div class="setting-desc">Nessuna credenziale salvata visibile al momento.</div></div>
        ` : keys.map((k) => `
          <div class="s-row">
            <div class="s-row-info">
              <div class="setting-name">${esc(k.name)}</div>
              <div class="mono-masked">${esc(k.masked || "••••")}</div>
            </div>
            ${renderDeleteOrConfirm("vault", k.name, "Rimuovi")}
          </div>
        `).join("")}
      </div>
    </div>
  `;
  syncRsPolling();
}

function renderAutomationsSection(d) {
  const w = d.watcher || {};
  const live = d.watcher_live || {};
  const tCfg = w.doubtful_triage || { enabled: true, interval_minutes: 120 };
  const tPending = Number(live.triage_pending_count || 0);
  const tVal = tCfg.enabled ? String(tCfg.interval_minutes || 120) : "0";
  const tOpts = [
    ["60", "Ogni 1 ora"],
    ["120", "Ogni 2 ore"],
    ["240", "Ogni 4 ore"],
    ["360", "Ogni 6 ore"],
    ["0", "Disattivato"],
  ];
  const tHasExact = tOpts.some(([v]) => v === tVal);

  const allRules = Array.isArray(w.rules) ? w.rules : [];
  const emailRules = allRules.filter((r) => !r.source || String(r.source).toLowerCase() === "email");
  const customRules = emailRules.filter((r) => String(r.origin || "").toLowerCase() === "custom");
  const systemRules = emailRules.filter((r) => String(r.origin || "").toLowerCase() !== "custom");
  const scadRules = allRules.filter((r) => String(r.source || "").toLowerCase() === "scadenziario");
  const scad = w.scadenziario || { enabled: false, sync_todo: false, configured: false };
  const editingRule = state.editingRuleId
    ? customRules.find((r) => r.id === state.editingRuleId) || null
    : null;

  const formatRuleMeta = (r) => {
    const m = r.match || {};
    const parts = [];
    const kws = (m.any_keywords || []).slice(0, 6);
    if (kws.length) parts.push(`Parole: ${kws.join(", ")}${(m.any_keywords || []).length > 6 ? "…" : ""}`);
    const frms = (m.from_contains || []).concat(m.from_domains || []);
    if (frms.length) parts.push(`Mittente: ${frms.slice(0, 3).join(", ")}`);
    const excl = (m.exclude_keywords || []).slice(0, 4);
    if (excl.length) parts.push(`Escludi: ${excl.join(", ")}${(m.exclude_keywords || []).length > 4 ? "…" : ""}`);
    return parts.join(" · ");
  };

  return `
    <div class="sec-block">
      <div class="sec-head">Verifica automatica email incerte</div>
      <div class="settings-card">
        <div class="s-row">
          <div class="s-row-info">
            <div class="setting-name">Controllo email incerte</div>
            <div class="setting-desc">${tPending > 0 ? `${tPending} email incerte in attesa di verifica.` : "Nessuna email incerta in coda al momento."}</div>
          </div>
          <div class="inline-controls">
            <select id="cfgTriageSelect" class="select-inline">
              ${!tHasExact ? `<option value="${esc(tVal)}" selected>Ogni ${esc(tVal)} min</option>` : ""}
              ${tOpts.map(([v, l]) => `<option value="${v}" ${v === tVal ? "selected" : ""}>${esc(l)}</option>`).join("")}
            </select>
            <button type="button" class="btn btn-secondary btn-sm" data-action="watcher-op" data-op="run_triage_now" ${!live.online || tPending === 0 ? "disabled" : ""}>Verifica ora</button>
          </div>
        </div>
      </div>
    </div>

    <div class="sec-block">
      <div class="sec-head">Avvisi email personalizzati</div>
      <div class="settings-card">
        ${!customRules.length ? `
          <div class="s-row"><div class="setting-desc">Nessun avviso personalizzato attivo. Creane uno qui o chiedilo in chat.</div></div>
        ` : customRules.map((r) => {
          const metaLine = formatRuleMeta(r);
          return `
            <div class="s-row">
              <div class="s-row-info">
                <div class="inline-controls">
                  <span class="setting-name">${esc(r.name || r.id)}</span>
                  <span class="pill ${r.mode === "one_shot" ? "is-warn" : "is-ok"}">${r.mode === "one_shot" ? "Una tantum" : "Permanente"}</span>
                  <span class="pill">${r.action === "notify_and_wakeup" ? "Avvisa e analizza" : "Solo notifica"}</span>
                </div>
                <div class="setting-desc">${esc(r.user_intent || "Avviso personalizzato attivo")}</div>
                ${metaLine ? `<div class="rule-meta-line">${esc(metaLine)}</div>` : ""}
              </div>
              <div class="inline-controls">
                <button type="button" class="btn btn-ghost btn-sm" data-action="rule-edit" data-id="${esc(r.id)}">Modifica</button>
                ${renderDeleteOrConfirm("rule", r.id, "Elimina")}
                <button type="button" class="ios-switch ${r.enabled ? "on" : ""}" data-action="rule-toggle" data-id="${esc(r.id)}" data-val="${!r.enabled}" role="switch" aria-checked="${r.enabled}"><span class="ios-switch-knob"></span></button>
              </div>
            </div>
          `;
        }).join("")}
        <div class="s-row" style="justify-content:flex-end;">
          <button type="button" class="btn btn-secondary btn-sm" data-action="toggle-add-rule">${state.showAddRule ? "Chiudi modulo" : "+ Nuovo avviso email"}</button>
        </div>
        ${state.showAddRule ? `
          <div class="form-box">
            <div class="field-grid">
              <div class="field-group field-full">
                <label class="field-label">Nome avviso</label>
                <input id="ruleNewName" class="field-input" type="text" value="${esc(editingRule?.name || "")}" placeholder="Es. Risultati esami del sangue o Avviso quota Cloudflare" />
              </div>
              <div class="field-group field-full">
                <label class="field-label">Descrizione / Cosa cercare (usata anche dall'assistente nella verifica email incerte)</label>
                <textarea id="ruleNewIntent" class="field-textarea field-textarea-sm" rows="2" placeholder="Es. Avvisami appena arriva un'email sul superamento della quota KV al 50% o il referto delle analisi del sangue.">${esc(editingRule?.user_intent || "")}</textarea>
              </div>
              <div class="field-group">
                <label class="field-label">Parole chiave (separate da virgola)</label>
                <input id="ruleNewKw" class="field-input" type="text" value="${esc((editingRule?.match?.any_keywords || []).join(", "))}" placeholder="referto, analisi, laboratorio" />
              </div>
              <div class="field-group">
                <label class="field-label">Parole da escludere (opzionale, separate da virgola)</label>
                <input id="ruleNewExcl" class="field-input" type="text" value="${esc((editingRule?.match?.exclude_keywords || []).join(", "))}" placeholder="newsletter, promozione, coupon" />
              </div>
              <div class="field-group">
                <label class="field-label">Mittente contiene (opzionale)</label>
                <input id="ruleNewFrom" class="field-input" type="text" value="${esc((editingRule?.match?.from_contains || []).join(", "))}" placeholder="Es. asl, corriere, notify.cloudflare.com" />
              </div>
              <div class="field-group">
                <label class="field-label">Durata</label>
                <select id="ruleNewMode" class="field-input">
                  <option value="one_shot" ${(editingRule?.mode || "one_shot") === "one_shot" ? "selected" : ""}>Una tantum (si elimina al 1° arrivo)</option>
                  <option value="recurring" ${editingRule?.mode === "recurring" ? "selected" : ""}>Permanente</option>
                </select>
              </div>
              <div class="field-group field-full">
                <label class="field-label">Azione all'arrivo</label>
                <select id="ruleNewAction" class="field-input">
                  <option value="notify_only" ${(editingRule?.action || "notify_only") === "notify_only" ? "selected" : ""}>Solo notifica rapida</option>
                  <option value="notify_and_wakeup" ${editingRule?.action === "notify_and_wakeup" ? "selected" : ""}>Avvisa e prepara analisi con l'assistente</option>
                </select>
              </div>
            </div>
            <div class="form-footer">
              ${editingRule ? `<button type="button" class="btn btn-ghost btn-sm" data-action="toggle-add-rule">Annulla</button>` : ""}
              <button type="button" class="btn btn-primary btn-sm" data-action="rule-add-submit">${editingRule ? "Salva modifiche" : "Crea avviso"}</button>
            </div>
          </div>
        ` : ""}
      </div>
    </div>

    <div class="sec-block">
      <div class="sec-head">Regole email di sistema</div>
      <div class="settings-card">
        ${!systemRules.length ? `
          <div class="s-row"><div class="setting-desc">Nessuna regola email di sistema configurata.</div></div>
        ` : systemRules.map((r) => `
          <div class="s-row">
            <div class="s-row-info">
              <div class="setting-name">${esc(r.name || r.id)}</div>
              <div class="setting-desc">${r.action === "notify_and_wakeup" ? "Prepara una proposta di risposta e ti avvisa" : "Mostra una notifica rapida"}</div>
            </div>
            <button type="button" class="ios-switch ${r.enabled ? "on" : ""}" data-action="rule-toggle" data-id="${esc(r.id)}" data-val="${!r.enabled}" role="switch" aria-checked="${r.enabled}"><span class="ios-switch-knob"></span></button>
          </div>
        `).join("")}
      </div>
    </div>

    <div class="sec-block">
      <div class="sec-head">Monitoraggio Scadenziario &amp; Pagamenti</div>
      <div class="settings-card">
        <div class="s-row">
          <div class="s-row-info">
            <div class="inline-controls">
              <span class="setting-name">Controllo automatico scadenziario</span>
              <span class="pill ${scad.configured ? "is-ok" : "is-warn"}">${scad.configured ? "Origine collegata" : "Da configurare"}</span>
            </div>
            <div class="setting-desc">Controlla periodicamente ordini, fatture e pagamenti segnalando anomalie.</div>
          </div>
          <button type="button" class="ios-switch ${scad.enabled ? "on" : ""}" data-action="scad-toggle" data-key="enabled" data-val="${!scad.enabled}" role="switch" aria-checked="${Boolean(scad.enabled)}"><span class="ios-switch-knob"></span></button>
        </div>
        <div class="s-row">
          <div class="s-row-info">
            <div class="setting-name">Promemoria automatici scadenziario</div>
            <div class="setting-desc">Aggiunge automaticamente le anomalie scadenziario ai promemoria.</div>
          </div>
          <button type="button" class="ios-switch ${scad.sync_todo ? "on" : ""}" data-action="scad-toggle" data-key="sync_todo" data-val="${!scad.sync_todo}" role="switch" aria-checked="${Boolean(scad.sync_todo)}"><span class="ios-switch-knob"></span></button>
        </div>
        ${scadRules.map((r) => `
          <div class="s-row">
            <div class="s-row-info"><div class="setting-name">${esc(r.name || r.id)}</div></div>
            <button type="button" class="ios-switch ${r.enabled ? "on" : ""}" data-action="rule-toggle" data-id="${esc(r.id)}" data-val="${!r.enabled}" role="switch" aria-checked="${r.enabled}"><span class="ios-switch-knob"></span></button>
          </div>
        `).join("")}
      </div>
    </div>
  `;
  syncRsPolling();
}

function renderProactiveSection(d) {
  const pro = (d.watcher && d.watcher.proactive) || {};
  const preset = String(pro.preset || "assistant").toLowerCase();
  const slots = pro.time_slots || { morning: "08:30", afternoon: "14:30", evening: "18:30" };
  const schedOn = (pro.scheduled_tasks || {}).enabled !== false;
  const cal = pro.calendar || {};
  const calOn = cal.enabled !== false;
  const dndOn = calOn && cal.meeting_aware_dnd !== false;
  const prepOn = calOn && cal.pre_meeting_briefing === true;
  const prepMins = Number(cal.briefing_lead_minutes != null ? cal.briefing_lead_minutes : 45);
  const conflictOn = calOn && cal.conflict_alerts !== false;
  const aiTagOn = calOn && cal.ai_tag_enabled !== false;
  const digest = pro.daily_digest || {};
  const stale = pro.stale_followups || {};
  const modelPref = String(pro.model || "flash").toLowerCase();
  const catchupHours = Number(pro.catchup_max_hours != null ? pro.catchup_max_hours : 48);
  const toastSnoozeMins = Number(pro.toast_snooze_minutes != null ? pro.toast_snooze_minutes : 10);

  return `
    <div class="sec-block">
      <div class="sec-head">Livello di autonomia &amp; Fasce orarie</div>
      <div class="settings-card">
        <div class="s-row">
          <div class="s-row-info">
            <div class="setting-name">Preset rapido</div>
            <div class="setting-desc">Scegli quanto supporto proattivo desideri durante la giornata.</div>
          </div>
          <select id="proPreset" class="select-inline" data-action="pro-preset-change">
            <option value="silent" ${preset === "silent" ? "selected" : ""}>Spento</option>
            <option value="essential" ${preset === "essential" ? "selected" : ""}>Essenziale</option>
            <option value="assistant" ${preset === "assistant" ? "selected" : ""}>Assistente</option>
            <option value="full" ${preset === "full" ? "selected" : ""}>Completo</option>
          </select>
        </div>
        <div class="s-row">
          <div class="s-row-info">
            <div class="setting-name">Fasce orarie preferite</div>
            <div class="setting-desc">Usate quando posticipi un promemoria a domani mattina, pomeriggio o sera.</div>
          </div>
          <div class="inline-controls">
            <label class="time-field">Mattina <input id="proSlotMorning" class="time-input" type="time" value="${esc(slots.morning || "08:30")}" /></label>
            <label class="time-field">Pomeriggio <input id="proSlotAfternoon" class="time-input" type="time" value="${esc(slots.afternoon || "14:30")}" /></label>
            <label class="time-field">Sera <input id="proSlotEvening" class="time-input" type="time" value="${esc(slots.evening || "18:30")}" /></label>
          </div>
        </div>
      </div>
    </div>

    <div class="sec-block">
      <div class="sec-head">Promemoria &amp; Agenda</div>
      <div class="settings-card">
        <div class="s-row">
          <div class="s-row-info"><div class="setting-name">Promemoria e incarichi programmati</div><div class="setting-desc">Esegue puntualmente promemoria e incarichi salvati in programma.</div></div>
          <button type="button" id="proSchedOn" class="ios-switch ${schedOn ? "on" : ""}" data-action="pro-toggle" role="switch" aria-checked="${schedOn}"><span class="ios-switch-knob"></span></button>
        </div>
        <div class="s-row">
          <div class="s-row-info"><div class="setting-name">Silenzia notifiche durante le riunioni</div><div class="setting-desc">Sospende gli avvisi non urgenti quando sei impegnato in calendario.</div></div>
          <button type="button" id="proDndOn" class="ios-switch ${dndOn ? "on" : ""}" data-action="pro-toggle" role="switch" aria-checked="${dndOn}"><span class="ios-switch-knob"></span></button>
        </div>
        <div class="s-row">
          <div class="s-row-info"><div class="setting-name">Scheda prima degli appuntamenti con clienti noti</div><div class="setting-desc">Prepara un breve promemoria con lo storico prima dell'incontro.</div></div>
          <div class="inline-controls">
            <input id="proPrepMins" class="num-input" type="number" min="5" max="180" value="${prepMins}" data-pro-field="1" />
            <span class="setting-desc">min prima</span>
            <button type="button" id="proPrepOn" class="ios-switch ${prepOn ? "on" : ""}" data-action="pro-toggle" role="switch" aria-checked="${prepOn}"><span class="ios-switch-knob"></span></button>
          </div>
        </div>
        <div class="s-row">
          <div class="s-row-info"><div class="setting-name">Avvisi conflitti in agenda</div><div class="setting-desc">Segnala nuovi appuntamenti sovrapposti dello stesso colore; ignora colori diversi e impegni già presenti con inizio allineato.</div></div>
          <button type="button" id="proConflictOn" class="ios-switch ${conflictOn ? "on" : ""}" data-action="pro-toggle" role="switch" aria-checked="${conflictOn}"><span class="ios-switch-knob"></span></button>
        </div>
        <div class="s-row">
          <div class="s-row-info"><div class="setting-name">Attività automatiche da eventi [AI] in agenda</div><div class="setting-desc">Esegue le attività programmate in calendario con il tag [AI] o #ai nel titolo.</div></div>
          <button type="button" id="proAiTagOn" class="ios-switch ${aiTagOn ? "on" : ""}" data-action="pro-toggle" role="switch" aria-checked="${aiTagOn}"><span class="ios-switch-knob"></span></button>
        </div>
      </div>
    </div>

    <div class="sec-block">
      <div class="sec-head">Riepiloghi, Follow-up &amp; Preferenze</div>
      <div class="settings-card">
        <div class="s-row">
          <div class="s-row-info"><div class="setting-name">Riepilogo giornaliero automatico</div><div class="setting-desc">Riassume appuntamenti, scadenze e priorità della giornata.</div></div>
          <div class="inline-controls">
            <input id="proDigestTime" class="time-input" type="time" value="${esc(digest.time || "08:45")}" data-pro-field="1" />
            <button type="button" id="proDigestOn" class="ios-switch ${digest.enabled ? "on" : ""}" data-action="pro-toggle" role="switch" aria-checked="${Boolean(digest.enabled)}"><span class="ios-switch-knob"></span></button>
          </div>
        </div>
        <div class="s-row">
          <div class="s-row-info"><div class="setting-name">Follow-up su pratiche ferme</div><div class="setting-desc">Segnala preventivi o richieste senza risposta dopo alcuni giorni.</div></div>
          <div class="inline-controls">
            <input id="proStaleDays" class="num-input" type="number" min="1" max="60" value="${Number(stale.stale_days != null ? stale.stale_days : 5)}" data-pro-field="1" />
            <span class="setting-desc">gg</span>
            <label class="time-field"><input id="proStaleDraft" type="checkbox" ${stale.prepare_draft !== false ? "checked" : ""} data-pro-field="1" /> Bozza</label>
            <button type="button" id="proStaleOn" class="ios-switch ${stale.enabled ? "on" : ""}" data-action="pro-toggle" role="switch" aria-checked="${Boolean(stale.enabled)}"><span class="ios-switch-knob"></span></button>
          </div>
        </div>
        <div class="s-row">
          <div class="s-row-info"><div class="setting-name">Modello assistente</div><div class="setting-desc">Flash è più rapido; Pro è indicato per analisi più articolate.</div></div>
          <select id="proModel" class="select-inline" data-pro-field="1">
            <option value="flash" ${modelPref !== "pro" ? "selected" : ""}>Flash (veloce)</option>
            <option value="pro" ${modelPref === "pro" ? "selected" : ""}>Pro (approfondito)</option>
          </select>
        </div>
        <div class="s-row">
          <div class="s-row-info"><div class="setting-name">Posticipo rapido avvisi (minuti)</div><div class="setting-desc">Durata del pulsante "Postponi" sugli avvisi desktop: ripresenta la notifica su PC o Telegram allo scadere.</div></div>
          <input id="proToastSnoozeMins" class="num-input" type="number" min="1" max="240" value="${toastSnoozeMins}" data-pro-field="1" />
        </div>
        <div class="s-row">
          <div class="s-row-info"><div class="setting-name">Finestra recupero PC spento (ore)</div><div class="setting-desc">Recupera gli incarichi scaduti entro questo intervallo al riavvio.</div></div>
          <input id="proCatchupHours" class="num-input" type="number" min="1" max="168" value="${catchupHours}" data-pro-field="1" />
        </div>
        <div class="s-row" style="justify-content:space-between;">
          <span id="proDirtyBadge" class="pill is-warn" style="display:${state.proDirty ? "inline-flex" : "none"};">Modifiche non salvate</span>
          <button type="button" class="btn btn-primary" data-action="save-proactive">Salva impostazioni proattive</button>
        </div>
      </div>
    </div>
  `;
  syncRsPolling();
}

const ML_STATUS_LABELS = {
  pending_review: "In attesa conferma",
  deferred: "Rimandata (prossima email)",
  approved_queued: "In coda",
  in_progress: "Verifica manuale",
  manual_check: "Verifica manuale",
  unsubscribed_grace: "Disiscritta (verifica)",
  unsubscribed: "Disiscritta",
  whitelisted: "Approvata",
  abandoned_persistent: "Irriducibile (ignorata)",
  ignored_suspicious: "Sospetta / Ignorata",
  requires_login: "Richiede accesso manuale",
  captcha_blocked: "Bloccata da verifica anti-bot",
};

const ANTISPAM_SOURCE_LABELS = {
  ai_auto: "Bloccato dall'assistente",
  ai_triage: "Bloccato dalla cernita periodica",
  manual: "Bloccato manualmente",
  deterministic_spam: "Filtro automatico",
  blacklist: "Blacklist",
};

function renderAntispamSection(d) {
  const sp = d.antispam || {};
  const cfg = sp.settings || {};
  const entries = Array.isArray(sp.entries) ? sp.entries : [];
  const whitelist = Array.isArray(sp.whitelist) ? sp.whitelist : [];
  const quarantine = Array.isArray(sp.quarantine) ? sp.quarantine : [];
  const enabled = cfg.enabled !== false;
  const moveBlk = cfg.auto_move_blacklisted_to_spam !== false;
  const moveAi = cfg.auto_move_ai_spam_to_spam !== false;
  const moveDet = cfg.auto_move_deterministic_spam_to_spam !== false;
  const blkDom = cfg.block_domain_for_corporate !== false;

  return `
    <div class="sec-block">
      <div class="sec-head">Protezione automatica &amp; spostamento in Spam</div>
      <div class="settings-card">
        <div class="s-row">
          <div class="s-row-info">
            <div class="setting-name">Attiva filtro Blacklist</div>
            <div class="setting-desc">Intercetta subito i mittenti bloccati senza avvisi e senza sprecare risorse.</div>
          </div>
          <button type="button" id="asEnabled" class="ios-switch ${enabled ? "on" : ""}" data-action="ml-toggle-switch" role="switch" aria-checked="${enabled}"><span class="ios-switch-knob"></span></button>
        </div>
        <div class="s-row">
          <div class="s-row-info">
            <div class="setting-name">Sposta in Spam i mittenti in Blacklist</div>
            <div class="setting-desc">Le nuove email da mittenti bloccati vengono spostate automaticamente nella cartella Spam (mai eliminate definitivamente).</div>
          </div>
          <button type="button" id="asMoveBlk" class="ios-switch ${moveBlk ? "on" : ""}" data-action="ml-toggle-switch" role="switch" aria-checked="${moveBlk}"><span class="ios-switch-knob"></span></button>
        </div>
        <div class="s-row">
          <div class="s-row-info">
            <div class="setting-name">Sposta in Spam le proposte commerciali rilevate dall'assistente</div>
            <div class="setting-desc">Quando l'assistente riconosce spam commerciale o offerte non richieste, blocca il mittente e sposta il messaggio in Spam senza disturbarti.</div>
          </div>
          <button type="button" id="asMoveAi" class="ios-switch ${moveAi ? "on" : ""}" data-action="ml-toggle-switch" role="switch" aria-checked="${moveAi}"><span class="ios-switch-knob"></span></button>
        </div>
        <div class="s-row">
          <div class="s-row-info">
            <div class="setting-name">Sposta in Spam lo spam rilevato dai filtri automatici</div>
            <div class="setting-desc">Sposta in Spam anche email commerciali indesiderate e spam confermato dai filtri automatici. Contatti in Rubrica, PEC, banche e fatture restano sempre protetti.</div>
          </div>
          <button type="button" id="asMoveDet" class="ios-switch ${moveDet ? "on" : ""}" data-action="ml-toggle-switch" role="switch" aria-checked="${moveDet}"><span class="ios-switch-knob"></span></button>
        </div>
        <div class="s-row">
          <div class="s-row-info">
            <div class="setting-name">Blocca intero dominio per mittenti aziendali</div>
            <div class="setting-desc">Per domini aziendali dedicati (es. @pagheonline.info) blocca tutto il dominio; per caselle comuni (Gmail, Libero, Outlook, PEC) blocca sempre solo il singolo indirizzo.</div>
          </div>
          <button type="button" id="asBlockDom" class="ios-switch ${blkDom ? "on" : ""}" data-action="ml-toggle-switch" role="switch" aria-checked="${blkDom}"><span class="ios-switch-knob"></span></button>
        </div>
        <div class="s-row" style="justify-content:flex-start;">
          <button type="button" class="btn btn-primary btn-sm" data-action="as-save-settings">Salva impostazioni</button>
        </div>
      </div>
    </div>

    <div class="sec-block">
      <div class="sec-head">Mittenti e domini bloccati — Blacklist (${entries.length})</div>
      <div class="settings-card">
        <div class="s-row" style="gap:8px;">
          <input id="asNewBlacklist" class="text-input" type="text" placeholder="es. offerte@spammer.it oppure @spammer.it" style="flex:1;" />
          <button type="button" class="btn btn-secondary btn-sm" data-action="as-add-blacklist">Blocca</button>
        </div>
        ${entries.length === 0 ? `<div class="s-row"><span class="setting-desc">Nessun mittente bloccato al momento.</span></div>` : entries.map((e) => `
          <div class="s-row">
            <div class="s-row-info">
              <div class="setting-name">${esc(e.pattern)} <span class="badge">${esc(ANTISPAM_SOURCE_LABELS[e.source] || e.source || "Blacklist")}</span></div>
              <div class="setting-desc">${esc(e.reason || e.sample_subject || "Mittente bloccato")} · Intercettate: ${Number(e.blocked_count || 1)}</div>
            </div>
            <div class="inline-controls">
              <button type="button" class="btn btn-secondary btn-sm" data-action="as-unblock-whitelist" data-id="${esc(e.id || e.pattern)}">Sblocca e proteggi</button>
              ${renderDeleteOrConfirm("as_blk", e.id || e.pattern, "Rimuovi")}
            </div>
          </div>
        `).join("")}
      </div>
    </div>

    <div class="sec-block">
      <div class="sec-head">Mittenti protetti — Whitelist (${whitelist.length})</div>
      <div class="settings-card">
        <div class="s-row" style="gap:8px;">
          <input id="asNewWhitelist" class="text-input" type="text" placeholder="es. fornitore@esempio.it oppure @cliente.it" style="flex:1;" />
          <button type="button" class="btn btn-secondary btn-sm" data-action="as-add-whitelist">Proteggi</button>
        </div>
        ${whitelist.length === 0 ? `<div class="s-row"><span class="setting-desc">Nessun mittente aggiuntivo in Whitelist. Rubrica, PEC, banche e fatture sono già sempre protetti.</span></div>` : whitelist.map((w) => `
          <div class="s-row">
            <div class="s-row-info">
              <div class="setting-name">${esc(w.pattern)}</div>
              <div class="setting-desc">${esc(w.note || "Protetto dallo spostamento in Spam")}</div>
            </div>
            ${renderDeleteOrConfirm("as_wl", w.pattern, "Rimuovi")}
          </div>
        `).join("")}
      </div>
    </div>

    <div class="sec-block">
      <div class="sec-head">Registro email spostate in Spam (${quarantine.length})</div>
      <div class="settings-card">
        ${quarantine.length === 0 ? `<div class="s-row"><span class="setting-desc">Nessuna email spostata in Spam finora.</span></div>` : quarantine.map((q) => `
          <div class="s-row">
            <div class="s-row-info">
              <div class="setting-name">${esc(q.subject || "(Senza oggetto)")}</div>
              <div class="setting-desc">${esc(q.sender || "")} · ${esc(String(q.moved_at || "").replace("T", " ").slice(0, 16))} · ${esc(q.reason || "")}</div>
            </div>
            <div class="inline-controls">
              ${q.restored_at ? `<span class="badge">Ripristinata</span>` : `<button type="button" class="btn btn-secondary btn-sm" data-action="as-restore-email" data-id="${Number(q.id)}">Ripristina in Posta in Arrivo</button>`}
            </div>
          </div>
        `).join("")}
      </div>
    </div>
  `;
  syncRsPolling();
}

function renderMailingListsSection(d) {
  const ml = d.mailing_lists || {};
  const cfg = ml.config || {};
  const stats = ml.stats || {};
  const enabled = cfg.enabled !== false;
  const digestTime = cfg.daily_digest_time || "18:00";
  const graceDays = Number(cfg.grace_period_days != null ? cfg.grace_period_days : 4);
  const maxAtt = Number(cfg.max_attempts != null ? cfg.max_attempts : 3);
  const persAction = String(cfg.persistent_action || "ignore");
  const cleanupDef = Boolean(cfg.cleanup_old_emails_default);
  const gdprOn = Boolean(cfg.gdpr_notice_enabled);
  const whitelist = Array.isArray(cfg.whitelist) ? cfg.whitelist : [];
  const altEmails = Array.isArray(cfg.alternative_emails) ? cfg.alternative_emails : [];
  const persistent = Array.isArray(ml.persistent_lists) ? ml.persistent_lists : [];
  const historyAll = Array.isArray(ml.history_lists) ? ml.history_lists : [];
  const filterVal = state.mlFilter || "all";
  const MANUAL_STATUSES = new Set(["manual_check", "in_progress", "requires_login", "captcha_blocked"]);
  const history = filterVal === "all"
    ? historyAll
    : (filterVal === "manual_action"
        ? historyAll.filter((it) => MANUAL_STATUSES.has(String(it.status || "")))
        : historyAll.filter((it) => String(it.status || "") === filterVal));

  return `
    <div class="sec-block">
      <div class="sec-head">Disiscrizione automatica dalle newsletter</div>
      <div class="settings-card">
        <div class="s-row">
          <div class="s-row-info">
            <div class="setting-name">Rilevamento e disiscrizione proattiva</div>
            <div class="setting-desc">Raccoglie automaticamente le newsletter non desiderate e ti propone 1 volta al giorno di disiscriverti con un clic.</div>
          </div>
          <button type="button" id="mlEnabled" class="ios-switch ${enabled ? "on" : ""}" data-action="ml-toggle-switch" role="switch" aria-checked="${enabled}"><span class="ios-switch-knob"></span></button>
        </div>
        <div class="s-row">
          <div class="s-row-info">
            <div class="setting-name">Orario riepilogo giornaliero</div>
            <div class="setting-desc">Una sola notifica al giorno, solo quando ci sono nuove liste da confermare.</div>
          </div>
          <input id="mlDigestTime" class="time-input" type="time" value="${esc(digestTime)}" />
        </div>
        <div class="s-row">
          <div class="s-row-info">
            <div class="setting-name">Giorni di attesa prima di ritentare</div>
            <div class="setting-desc">Alcune liste impiegano 2–4 giorni ad aggiornarsi: evita di contare subito come fallito un invio già in coda.</div>
          </div>
          <input id="mlGraceDays" class="num-input" type="number" min="1" max="30" value="${graceDays}" />
        </div>
        <div class="s-row">
          <div class="s-row-info">
            <div class="setting-name">Tentativi massimi prima di rinunciare</div>
            <div class="setting-desc">Dopo questo numero di tentativi senza effetto, la lista viene spostata tra le irriducibili e ignorata.</div>
          </div>
          <input id="mlMaxAttempts" class="num-input" type="number" min="1" max="10" value="${maxAtt}" />
        </div>
        <div class="s-row">
          <div class="s-row-info">
            <div class="setting-name">Comportamento sulle liste irriducibili</div>
            <div class="setting-desc">Cosa fare quando un mittente continua a scrivere dopo tutti i tentativi.</div>
          </div>
          <select id="mlPersistentAction" class="select-inline">
            <option value="ignore" ${persAction === "ignore" ? "selected" : ""}>Ignora e smetti di riprovare</option>
            <option value="move_spam" ${persAction === "move_spam" ? "selected" : ""}>Sposta automaticamente in Spam</option>
            <option value="move_trash" ${persAction === "move_trash" ? "selected" : ""}>Sposta automaticamente nel Cestino</option>
          </select>
        </div>
        <div class="s-row">
          <div class="s-row-info">
            <div class="setting-name">Pulisci vecchie email di default al riepilogo</div>
            <div class="setting-desc">Pre-seleziona l'opzione per spostare nel Cestino anche i vecchi messaggi delle liste disiscritte.</div>
          </div>
          <button type="button" id="mlCleanupDef" class="ios-switch ${cleanupDef ? "on" : ""}" data-action="ml-toggle-switch" role="switch" aria-checked="${cleanupDef}"><span class="ios-switch-knob"></span></button>
        </div>
        <div class="s-row">
          <div class="s-row-info">
            <div class="setting-name">Bozza diffida privacy (GDPR Art. 21) — Opzionale</div>
            <div class="setting-desc">Aggiunge un pulsante sulle liste irriducibili per preparare una bozza formale di opposizione (mai inviata in automatico).</div>
          </div>
          <button type="button" id="mlGdprOn" class="ios-switch ${gdprOn ? "on" : ""}" data-action="ml-toggle-switch" role="switch" aria-checked="${gdprOn}"><span class="ios-switch-knob"></span></button>
        </div>
        <div class="s-row" style="gap:8px;flex-wrap:wrap;justify-content:flex-start;">
          <button type="button" class="btn btn-primary btn-sm" data-action="ml-save-settings">Salva impostazioni</button>
          <button type="button" class="btn btn-secondary btn-sm" data-action="ml-scan-recent">Scansiona ultimi 30 giorni</button>
          <button type="button" class="btn btn-secondary btn-sm" data-action="ml-trigger-digest">Genera riepilogo ora (${Number(stats.pending_review || 0)} in attesa)</button>
        </div>
      </div>
    </div>

    <div class="sec-block">
      <div class="sec-head">Email alternative / inoltranti (${altEmails.length})</div>
      <div class="settings-card">
        <div class="s-row">
          <div class="s-row-info">
            <div class="setting-desc">Altre caselle che inoltrano posta su quella principale. Quando una newsletter arriva da uno di questi indirizzi, la disiscrizione viene eseguita per entrambi.</div>
          </div>
        </div>
        <div class="s-row" style="gap:8px;">
          <input id="mlNewAltEmail" class="text-input" type="email" placeholder="es. vecchia.casella@libero.it" style="flex:1;" />
          <button type="button" class="btn btn-secondary btn-sm" data-action="ml-add-alt">Aggiungi</button>
        </div>
        ${altEmails.length === 0 ? `<div class="s-row"><span class="setting-desc">Nessuna email alternativa registrata. Quelle rilevate nelle newsletter appariranno qui in automatico.</span></div>` : altEmails.map((a) => `
          <div class="s-row">
            <div class="s-row-info">
              <div class="setting-name">${esc(a.email)}</div>
              <div class="setting-desc">${a.status === "confirmed" ? "Confermata" : "Rilevata automaticamente"}</div>
            </div>
            <div class="inline-controls">
              ${a.status !== "confirmed" ? `<button type="button" class="btn btn-secondary btn-sm" data-action="ml-confirm-alt" data-email="${esc(a.email)}">Conferma</button>` : ""}
              ${renderDeleteOrConfirm("ml_alt", a.email, "Rimuovi")}
            </div>
          </div>
        `).join("")}
      </div>
    </div>

    <div class="sec-block">
      <div class="sec-head">Liste approvate — Whitelist (${whitelist.length})</div>
      <div class="settings-card">
        <div class="s-row" style="gap:8px;">
          <input id="mlNewWhitelist" class="text-input" type="text" placeholder="es. newsletter@fornitore.it oppure @dominio.it" style="flex:1;" />
          <button type="button" class="btn btn-secondary btn-sm" data-action="ml-add-whitelist">Aggiungi</button>
        </div>
        ${whitelist.length === 0 ? `<div class="s-row"><span class="setting-desc">Nessuna lista approvata. I contatti in Rubrica, PEC, banche e fatture sono già protetti in automatico.</span></div>` : whitelist.map((w) => `
          <div class="s-row">
            <div class="s-row-info">
              <div class="setting-name">${esc(w.pattern)}</div>
              <div class="setting-desc">${esc(w.label || "")}</div>
            </div>
            ${renderDeleteOrConfirm("ml_wl", w.pattern, "Rimuovi")}
          </div>
        `).join("")}
      </div>
    </div>

    <div class="sec-block">
      <div class="sec-head">Liste irriducibili / ignorate (${persistent.length})</div>
      <div class="settings-card">
        ${persistent.length === 0 ? `<div class="s-row"><span class="setting-desc">Nessuna lista irriducibile al momento.</span></div>` : persistent.map((p) => `
          <div class="s-row">
            <div class="s-row-info">
              <div class="setting-name">${esc(p.sender_name || p.sender_email)} <span class="setting-desc">(${esc(p.sender_email)})</span></div>
              <div class="setting-desc">Tentativi: ${Number(p.attempt_count || 0)}/${maxAtt} · ${esc(p.last_attempt_result || "Ignorata automaticamente")}</div>
            </div>
            <div class="inline-controls">
              <button type="button" class="btn btn-secondary btn-sm" data-action="ml-retry-list" data-id="${Number(p.id)}">Riprova</button>
              ${gdprOn ? `<button type="button" class="btn btn-secondary btn-sm" data-action="ml-gdpr-draft" data-id="${Number(p.id)}">Bozza diffida GDPR</button>` : ""}
            </div>
          </div>
        `).join("")}
      </div>
    </div>

    <div class="sec-block">
      <div class="sec-head">Registro disiscrizioni (${historyAll.length} liste · ${Number(stats.total_attempts || 0)} tentativi totali)</div>
      <div class="settings-card">
        <div class="s-row" style="gap:6px;flex-wrap:wrap;justify-content:flex-start;">
          ${[
            ["all", "Tutte"],
            ["pending_review", "In attesa"],
            ["deferred", "Rimandate"],
            ["unsubscribed_grace", "Disiscritte"],
            ["ignored_suspicious", "Sospette"],
            ["manual_action", "Verifica manuale"],
          ].map(([k, lbl]) => `<button type="button" class="btn ${filterVal === k ? "btn-primary" : "btn-ghost"} btn-sm" data-action="ml-filter" data-val="${k}">${lbl}</button>`).join("")}
        </div>
        ${history.length === 0 ? `<div class="s-row"><span class="setting-desc">Nessuna voce nel registro per questo filtro.</span></div>` : history.slice(0, 40).map((it) => {
          const isManual = MANUAL_STATUSES.has(String(it.status || ""));
          const hasSafeUrl = it.safety_level !== "suspicious" && /^https?:\/\//i.test(String(it.unsubscribe_url || "").trim());
          return `
          <div class="s-row">
            <div class="s-row-info">
              <div class="setting-name">${esc(it.sender_name || it.sender_email)} <span class="pill">${esc(ML_STATUS_LABELS[it.status] || it.status)}</span></div>
              <div class="setting-desc">${esc(it.sender_email)} · Tentativi: ${Number(it.attempt_count || 0)}/${maxAtt}${Array.isArray(it.associated_alt_emails) && it.associated_alt_emails.length ? ` · Inoltrata da: ${esc(it.associated_alt_emails.join(", "))}` : ""}${isManual && it.last_attempt_result ? ` · ${esc(it.last_attempt_result)}` : ""}</div>
            </div>
            <div class="inline-controls">
              ${isManual && hasSafeUrl ? `<button type="button" class="btn btn-secondary btn-sm" data-action="ml-open-unsub" data-id="${Number(it.id)}">Apri pagina</button>` : ""}
              ${isManual ? `<button type="button" class="btn btn-secondary btn-sm" data-action="ml-mark-unsubscribed" data-id="${Number(it.id)}">Segna disiscritta</button>` : ""}
              ${it.status === "deferred" ? `<button type="button" class="btn btn-secondary btn-sm" data-action="ml-retry-list" data-id="${Number(it.id)}">Rimetti in attesa</button>` : ""}
              ${it.status !== "whitelisted" ? `<button type="button" class="btn btn-ghost btn-sm" data-action="ml-whitelist-from-row" data-id="${Number(it.id)}">Approva</button>` : ""}
            </div>
          </div>
        `;
        }).join("")}
      </div>
    </div>
  `;
  syncRsPolling();
}

// ============================================================================
// Render principale & Event Delegation
// ============================================================================
function renderComputerUseSection(d) {
  const cu = d.computer_use || {};
  const corners = cu.corners || {};
  const visibleCount = Number(cu.visible_count || 0);
  const items = [
    { id: "top-left", label: "Alto sinistra", desc: "Angolo superiore sinistro dello schermo." },
    { id: "top-right", label: "Alto destra", desc: "Angolo superiore destro dello schermo." },
    { id: "bottom-left", label: "Basso sinistra", desc: "Angolo inferiore sinistro dello schermo (attivo di default)." },
    { id: "bottom-right", label: "Basso destra", desc: "Angolo inferiore destro dello schermo (attivo di default)." },
  ];

  return `
    <div class="sec-block">
      <div class="sec-head">Pulsanti di arresto rapido (ARRESTA)</div>
      <div class="settings-card">
        ${items.map((it) => {
          const entry = corners[it.id] || {};
          const isOn = Boolean(entry.visible);
          const isLastActive = isOn && visibleCount <= 1;
          return `
            <div class="s-row">
              <div class="s-row-info">
                <div class="setting-name">${esc(it.label)}</div>
                <div class="setting-desc">${esc(isLastActive ? "Almeno un pulsante ARRESTA deve restare attivo." : it.desc)}</div>
              </div>
              <button
                type="button"
                class="ios-switch ${isOn ? "on" : ""}"
                data-action="cu-toggle-corner"
                data-corner="${esc(it.id)}"
                data-val="${!isOn}"
                role="switch"
                aria-checked="${isOn}"
                ${isLastActive ? "disabled" : ""}
              ><span class="ios-switch-knob"></span></button>
            </div>
          `;
        }).join("")}
        <div class="s-row">
          <div class="s-row-info">
            <div class="setting-name">Posizione sullo schermo</div>
            <div class="setting-desc">Puoi anche trascinare qualsiasi pulsante ARRESTA direttamente sullo schermo usando la maniglia a sinistra.</div>
          </div>
          <button type="button" class="btn btn-secondary btn-sm" data-action="cu-reset-positions">Ripristina posizioni predefinite</button>
        </div>
      </div>
    </div>

    <div class="sec-block">
      <div class="sec-head">Icona sulla barra &amp; Arresto d'emergenza</div>
      <div class="settings-card">
        <div class="s-row">
          <div class="s-row-info">
            <div class="inline-controls">
              <span class="setting-name">Icona nella barra delle applicazioni</span>
              <span class="pill is-ok">Solo durante operazioni attive</span>
            </div>
            <div class="setting-desc">L'icona appare solo mentre l'assistente sta operando sul PC (gialla in esecuzione, rossa per pochi secondi dopo uno stop) e scompare a riposo.</div>
          </div>
        </div>
        <div class="s-row">
          <div class="s-row-info">
            <div class="setting-name">Come interrompere all'istante</div>
            <div class="setting-desc">Premi il tasto <strong>ESC</strong> sulla tastiera, clicca su uno dei pulsanti rossi <strong>ARRESTA (ESC)</strong> sullo schermo, oppure clicca sull'icona gialla nella barra.</div>
          </div>
        </div>
      </div>
    </div>
  `;
  syncRsPolling();
}

function formatRsRemaining(expiresAt) {
  if (!expiresAt) return "60 min";
  const ms = new Date(expiresAt).getTime() - Date.now();
  if (!Number.isFinite(ms) || ms <= 0) return "In scadenza";
  const mins = Math.ceil(ms / 60000);
  return `${mins} min rimanenti`;
}

function _rsSnapshotKey(rs) {
  if (!rs || typeof rs !== "object") return "";
  return [
    rs.active ? "1" : "0",
    rs.status || "idle",
    rs.connectionState || "idle",
    String(rs.consecutiveErrors || 0),
    rs.lastPollError || "",
    rs.relayReachable === undefined || rs.relayReachable === null ? "" : (rs.relayReachable ? "1" : "0"),
    rs.code || "",
    rs.mode || "read_only",
    String(rs.commandCount || 0),
    rs.lastError || "",
  ].join("|");
}

async function refreshRemoteSupportStatusSilently() {
  if (state.busy || state.activeSection !== "remote_support" || !state.data) return;
  try {
    const prevKey = _rsSnapshotKey(state.data.remote_support);
    const res = await app.callServerTool({
      name: "bo_app_cfg_remote_support",
      arguments: { op: "status" },
    });
    const sc = res?.structuredContent;
    if (sc && sc.ok && sc.remote_support && state.data) {
      const nextKey = _rsSnapshotKey(sc.remote_support);
      state.data.remote_support = sc.remote_support;
      if (nextKey !== prevKey) {
        render();
      }
    }
  } catch {
    // silent poll
  }
}

function syncRsPolling() {
  const shouldPoll = state.activeSection === "remote_support";
  if (shouldPoll && !state.rsPollTimer) {
    state.rsPollTimer = setInterval(() => {
      refreshRemoteSupportStatusSilently();
    }, 4000);
  } else if (!shouldPoll && state.rsPollTimer) {
    clearInterval(state.rsPollTimer);
    state.rsPollTimer = null;
  }
}

function renderRemoteSupportSection(d) {
  const rs = d.remote_support || { active: false, status: "idle", mode: "read_only", events: [] };
  const isActive = Boolean(rs.active && rs.code);
  const selectedMode = isActive ? (rs.mode || "read_only") : state.rsSelectedMode;
  const events = Array.isArray(rs.events) ? [...rs.events].reverse() : [];

  const mainCard = !isActive
    ? `
      <div class="settings-card">
        <div class="settings-card-head">
          <div>
            <h3>Avvia una sessione di assistenza</h3>
            <p class="settings-help">
              Apri una sessione temporanea (60 minuti) per consentire al manutentore di controllare il sistema.
              File riservati e password restano sempre protetti e puoi disconnetterti in qualsiasi momento.
            </p>
          </div>
          <span class="badge">Pronto</span>
        </div>
        ${rs.lastError ? `<div class="rs-error-box">${esc(rs.lastError)}</div>` : ""}
        <div class="rs-mode-grid">
          <button type="button" class="rs-mode-card ${selectedMode === "read_only" ? "is-selected" : ""}" data-action="rs-select-mode" data-mode="read_only">
            <div class="rs-mode-title">Sola lettura (Consigliata)</div>
            <div class="rs-mode-desc">Controllo stato, log e schermata. Nessuna modifica sul computer.</div>
          </button>
          <button type="button" class="rs-mode-card ${selectedMode === "full" ? "is-selected" : ""}" data-action="rs-select-mode" data-mode="full">
            <div class="rs-mode-title">Intervento completo</div>
            <div class="rs-mode-desc">Consente al manutentore anche di eseguire comandi di riparazione.</div>
          </button>
        </div>
        <div class="settings-actions-row">
          <button type="button" class="btn btn-primary" data-action="rs-start" ${state.busy ? "disabled" : ""}>
            ${state.busy ? "Apertura sessione…" : "Avvia Assistenza Remota"}
          </button>
        </div>
      </div>
    `
    : `
      <div class="settings-card">
        <div class="settings-card-head">
          <div>
            <h3>Sessione di assistenza attiva</h3>
            <p class="settings-help">Comunica questo codice al manutentore. Puoi chiudere la connessione in qualsiasi momento.</p>
          </div>
          ${rs.connectionState === "offline"
            ? `<span class="badge is-err">Connessione assente</span>`
            : rs.connectionState === "reconnecting"
              ? `<span class="badge is-warn">Riconnessione…</span>`
              : `<span class="badge is-ok">Connessa</span>`}
        </div>
        ${rs.lastPollError ? `<div class="rs-error-box">${esc(rs.lastPollError)}</div>` : ""}
        <div class="rs-code-panel">
          <div class="rs-code-caption">Codice sessione</div>
          <div class="rs-code-big">${esc(rs.code)}</div>
          <div class="rs-code-meta">
            <span class="badge ${rs.mode === "full" ? "is-warn" : "is-info"}">
              ${rs.mode === "full" ? "Intervento completo" : "Sola lettura"}
            </span>
            <span class="badge">${esc(formatRsRemaining(rs.expiresAt))}</span>
            <span class="badge">${Number(rs.commandCount || 0)} operazioni</span>
          </div>
          <div class="settings-actions-row" style="justify-content:center; margin-top:4px;">
            <button type="button" class="btn btn-secondary" data-action="rs-copy-code" data-code="${esc(rs.code)}">Copia codice</button>
            <button type="button" class="btn btn-secondary" data-action="rs-refresh" ${state.busy ? "disabled" : ""}>Aggiorna</button>
            <button type="button" class="btn btn-danger" data-action="rs-stop" ${state.busy ? "disabled" : ""}>Disconnetti subito</button>
          </div>
        </div>
      </div>

      <div class="settings-card">
        <div class="settings-card-head">
          <div>
            <h3>Attività del manutentore</h3>
            <p class="settings-help">Elenco trasparente delle verifiche eseguite durante questa sessione.</p>
          </div>
        </div>
        ${events.length === 0
          ? `<div class="settings-empty">In attesa di collegamento del manutentore…</div>`
          : `<div class="rs-events-list">${events.map((ev) => `
              <div class="rs-event-row">
                <div>
                  <div class="rs-event-label">${esc(ev.label || ev.method)}</div>
                  <div class="rs-event-time">${esc(ev.timeLabel || "")}</div>
                </div>
                <span class="badge ${ev.ok ? "is-ok" : "is-err"}">${ev.ok ? "OK" : "Errore"}</span>
              </div>
            `).join("")}</div>`
        }
      </div>
    `;

  return `
    <div class="settings-section-head">
      <h2>Assistenza Remota</h2>
      <p>Collega temporaneamente il tuo computer con il manutentore in totale sicurezza.</p>
    </div>
    ${mainCard}
    <div class="settings-card">
      <div class="settings-card-head">
        <div>
          <h3>Finestra desktop separata</h3>
          <p class="settings-help">
            Utile anche quando Antigravity è chiuso o non si avvia. Puoi aprirla subito oppure creare un'icona dedicata sul Desktop.
          </p>
        </div>
      </div>
      <div class="settings-actions-row">
        <button type="button" class="btn btn-secondary" data-action="rs-open-window" ${state.busy ? "disabled" : ""}>Apri finestra dedicata</button>
        <button type="button" class="btn btn-secondary" data-action="rs-create-shortcut" ${state.busy ? "disabled" : ""}>
          ${rs.desktopShortcutExists ? "Aggiorna collegamento Desktop" : "Crea collegamento sul Desktop"}
        </button>
      </div>
    </div>
  `;
}

function renderSecondPcKitBlock(d) {
  const spc = d.second_pc_kit || {};
  const inv = spc.inventory || {};
  const drives = Array.isArray(spc.drives) ? spc.drives : [];
  const quickFolders = Array.isArray(spc.quick_folders) ? spc.quick_folders : [];
  const lastExport = state.spcLastResult || spc.last_export || null;
  const destVal = state.spcDestInput || (lastExport && lastExport.raw_destination) || "";
  const hasRemote = Boolean(inv.user_remote_url);
  const hasVaultKey = Boolean(inv.has_secrets_key);
  const hasOauth = Number(inv.oauth_count || 0) > 0;
  const hasSsh = Boolean(inv.has_ssh_key);

  return `
    <div class="sec-block">
      <div class="sec-head">Trasferisci su un 2° PC (Kit su chiavetta USB — 1-Clic)</div>
      <div class="settings-card">
        <div class="s-row">
          <div class="s-row-info">
            <div class="inline-controls">
              <span class="setting-name">${esc(inv.client_label || inv.slug || "Profilo utente")}</span>
              <span class="pill is-info">${esc(inv.slug || "azienda")}</span>
              <span class="pill ${hasRemote ? "is-ok" : "is-warn"}">${hasRemote ? "GitHub collegato" : "Solo locale (userà snapshot)"}</span>
            </div>
            <div class="setting-desc">
              Prepara una chiavetta USB (o cartella) con tutto l'occorrente per installare la suite sul 2° PC dello stesso utente, condividendo automaticamente Vault, Email/PEC, Worker Cloudflare, OAuth Google e backup GitHub — senza comandi a terminale.
            </div>
          </div>
          <button type="button" class="btn btn-secondary btn-sm" data-action="spc-refresh" ${state.busy ? "disabled" : ""}>Rileva chiavette</button>
        </div>
        <div class="s-row-col">
          <div class="inst-pkg-grid">
            <span class="pill ${hasVaultKey ? "is-ok" : "is-warn"}">${hasVaultKey ? "✓" : "○"} Chiave Vault (<code>secrets.key</code>)</span>
            <span class="pill ${hasOauth ? "is-ok" : "is-warn"}">${hasOauth ? "✓" : "○"} OAuth Google (${Number(inv.oauth_count || 0)} file)</span>
            <span class="pill ${hasSsh ? "is-ok" : "is-warn"}">${hasSsh ? "✓" : "○"} Chiave SSH GitHub</span>
            <span class="pill ${inv.has_drop_key ? "is-ok" : "is-info"}">${inv.has_drop_key ? "✓" : "○"} Telemetria (<code>drop_key</code>)</span>
            <span class="pill ${inv.installer_core_ready ? "is-ok" : "is-danger"}">${inv.installer_core_ready ? "✓" : "✕"} Installer base</span>
          </div>
        </div>
        ${drives.length === 0 ? `
          <div class="s-row">
            <div class="setting-desc">Nessuna chiavetta USB rilevata. Inserisci la chiavetta e clicca <strong>Rileva chiavette</strong>, oppure scegli una cartella qui sotto.</div>
          </div>
        ` : drives.map((drv) => `
          <div class="s-row">
            <div class="s-row-info">
              <div class="inline-controls">
                <span class="setting-name">${esc(drv.root)} — ${esc(drv.label)}</span>
                <span class="pill ${drv.has_existing_second_pc_kit ? "is-info" : (drv.has_existing_installer ? "is-ok" : "is-info")}">
                  ${drv.has_existing_second_pc_kit ? "Kit già presente · aggiorna" : (drv.has_existing_installer ? "Installer già presente" : "Pronta")}
                </span>
              </div>
              <div class="inst-drive-meta">
                ${esc(drv.fs)} · ${esc(drv.free_label)} liberi su ${esc(drv.total_label)}
              </div>
            </div>
            <button
              type="button"
              class="btn btn-primary btn-sm"
              data-action="spc-export-drive"
              data-path="${esc(drv.root)}"
              ${state.busy ? "disabled" : ""}
            >Prepara Kit 2° PC su ${esc(drv.letter)}</button>
          </div>
        `).join("")}
        <div class="form-box">
          <div class="field-group field-full">
            <label class="field-label" for="spcDestDir">Oppure prepara il Kit in una cartella locale</label>
            <div class="inline-controls" style="width:100%;">
              <input
                id="spcDestDir"
                class="field-input"
                style="flex:1;min-width:220px;"
                type="text"
                placeholder="Es. E:\\ oppure C:\\Users\\...\\Desktop"
                value="${esc(destVal)}"
              />
              <button type="button" class="btn btn-secondary btn-sm" data-action="spc-browse" ${state.busy ? "disabled" : ""}>Sfoglia…</button>
            </div>
          </div>
          <div class="inline-controls" style="justify-content:space-between;">
            <div class="inline-controls">
              ${quickFolders.map((qf) => `
                <button type="button" class="btn btn-ghost btn-sm" data-action="spc-quick-folder" data-path="${esc(qf.path)}">${esc(qf.label)}</button>
              `).join("")}
            </div>
            <button type="button" class="btn btn-primary btn-sm" data-action="spc-export-folder" ${state.busy ? "disabled" : ""}>Prepara Kit nella cartella</button>
          </div>
        </div>
        <div class="s-row">
          <div class="s-row-info">
            <div class="setting-name">Sincronizza Git del 1° PC prima di esportare</div>
            <div class="setting-desc">Invia subito le ultime modifiche di profilo, memoria e <code>secrets.enc</code> su GitHub così il 2° PC li riceve aggiornati.</div>
          </div>
          <button
            type="button"
            class="ios-switch ${state.spcSyncGitFirst ? "on" : ""}"
            data-action="spc-toggle-sync"
            data-val="${!state.spcSyncGitFirst}"
            role="switch"
            aria-checked="${state.spcSyncGitFirst}"
          ><span class="ios-switch-knob"></span></button>
        </div>
        <div class="s-row">
          <div class="s-row-info">
            <div class="setting-name">Includi chiave SSH Deploy Key GitHub</div>
            <div class="setting-desc">Evita di dover copiare e incollare una nuova Deploy Key su GitHub dal 2° PC. Se disattivato, esporta uno snapshot offline.</div>
          </div>
          <button
            type="button"
            class="ios-switch ${state.spcIncludeSshKey ? "on" : ""}"
            data-action="spc-toggle-ssh"
            data-val="${!state.spcIncludeSshKey}"
            role="switch"
            aria-checked="${state.spcIncludeSshKey}"
            ${!hasSsh ? "disabled" : ""}
          ><span class="ios-switch-knob"></span></button>
        </div>
        <div class="s-row">
          <div class="s-row-info">
            <div class="setting-name">Includi/aggiorna file core dell'Installer</div>
            <div class="setting-desc">Copia <code>Installa_BackOffice.cmd</code> e <code>installer/</code> senza toccare eventuali pacchetti offline già presenti sulla chiavetta.</div>
          </div>
          <button
            type="button"
            class="ios-switch ${state.spcIncludeInstallerCore ? "on" : ""}"
            data-action="spc-toggle-core"
            data-val="${!state.spcIncludeInstallerCore}"
            role="switch"
            aria-checked="${state.spcIncludeInstallerCore}"
          ><span class="ios-switch-knob"></span></button>
        </div>
        <div class="s-row">
          <div class="setting-desc">
            <strong>Nota sicurezza:</strong> la cartella <code>second_pc_bundle/</code> contiene chiavi private e token OAuth. Dopo l'installazione sul 2° PC clicca <em>«Elimina dati sensibili dalla chiavetta»</em> direttamente nell'Installer.
          </div>
        </div>
      </div>
    </div>

    ${lastExport && lastExport.target_dir ? `
      <div class="sec-block">
        <div class="sec-head">Ultimo Kit 2° PC esportato</div>
        <div class="settings-card">
          <div class="s-row">
            <div class="s-row-info">
              <div class="inline-controls">
                <span class="setting-name">${esc(lastExport.target_dir)}</span>
                <span class="pill is-ok">Pronto</span>
              </div>
              <div class="setting-desc">
                ${Number(lastExport.copied_count || 0)} file preparati${lastExport.elapsed_sec != null ? ` in ${esc(lastExport.elapsed_sec)}s` : ""}${lastExport.timestamp_label ? ` · ${esc(lastExport.timestamp_label)}` : ""}
              </div>
            </div>
            <button type="button" class="btn btn-secondary btn-sm" data-action="spc-open-folder" data-path="${esc(lastExport.target_dir)}">Apri in Esplora Risorse</button>
          </div>
        </div>
      </div>
    ` : ""}
  `;
}

function renderInstallerSection(d) {
  if (!d || !d.is_maintainer) {
    return renderSecondPcKitBlock(d || {});
  }
  const ie = d.installer_export || {};
  const inv = ie.inventory || {};
  const drives = Array.isArray(ie.drives) ? ie.drives : [];
  const quickFolders = Array.isArray(ie.quick_folders) ? ie.quick_folders : [];
  const slots = Array.isArray(inv.slots) ? inv.slots : [];
  const lastExport = state.instLastResult || ie.last_export || null;

  const hasPackages = Number(inv.packages_present_count || 0) > 0;
  if (state.instIncludePackages === null) {
    state.instIncludePackages = hasPackages;
  }
  const dk = ie.optimizer_drop_key || {};
  const hasDropKey = Boolean(dk.configured && dk.value);
  if (state.instIncludeDropKey === null) {
    state.instIncludeDropKey = hasDropKey;
  }
  const incPkg = Boolean(state.instIncludePackages);
  const createSub = Boolean(state.instCreateSubfolder);
  const incDropKey = Boolean(state.instIncludeDropKey);
  const destVal = state.instDestInput || (lastExport && lastExport.raw_destination) || "";

  return `
    <div class="sec-block">
      <div class="sec-head">Pacchetto Installer sorgente (solo Manutentore)</div>
      <div class="settings-card">
        <div class="s-row">
          <div class="s-row-info">
            <div class="inline-controls">
              <span class="setting-name">File core Installer</span>
              <span class="pill ${inv.core_ready ? "is-ok" : "is-danger"}">${inv.core_ready ? "Pronto" : "Incompleto"}</span>
              <span class="pill">${esc(inv.core_size_label || "0 KB")}</span>
            </div>
            <div class="setting-desc">
              <code>Installa_BackOffice.cmd</code> + <code>Avvia_Assistenza_Bootstrap.cmd</code> + cartella <code>installer/</code> (${Number(inv.core_files_count || 0)} file${inv.latest_mtime_label ? ` · ultimo agg. ${esc(inv.latest_mtime_label)}` : ""}).
            </div>
          </div>
          <div class="inline-controls">
            <button type="button" class="btn btn-secondary btn-sm" data-action="inst-refresh" ${state.busy ? "disabled" : ""}>Aggiorna stato</button>
            <button type="button" class="btn btn-secondary btn-sm" data-action="inst-download-packages" ${state.busy ? "disabled" : ""}>Scarica/Aggiorna pacchetti offline</button>
          </div>
        </div>
        <div class="s-row-col">
          <div class="inline-controls">
            <span class="setting-name">Pacchetti offline pre-scaricati</span>
            <span class="pill ${Number(inv.packages_present_count || 0) >= Number(inv.packages_total_slots || 8) ? "is-ok" : (hasPackages ? "is-info" : "is-warn")}">
              ${Number(inv.packages_present_count || 0)}/${Number(inv.packages_total_slots || 8)} pronti · ${esc(inv.packages_size_label || "0 B")}
            </span>
          </div>
          <div class="inst-pkg-grid">
            ${slots.map((s) => `
              <span class="pill ${s.present ? "is-ok" : "is-warn"}" title="${esc(s.file_name || "Non scaricato — l'installer userà winget online")}">
                ${s.present ? "✓" : "○"} ${esc(s.label)}${s.size_label ? ` (${esc(s.size_label)})` : ""}
              </span>
            `).join("")}
          </div>
        </div>
      </div>
    </div>

    <div class="sec-block">
      <div class="sec-head">Chiave Telemetria Ottimizzazione (<code>drop_key</code> — <code>SYS-004</code>)</div>
      <div class="settings-card">
        <div class="form-box">
          <div class="inline-controls">
            <span class="setting-name">Chiave Drop-Box Cloudflare</span>
            <span class="pill ${hasDropKey ? "is-ok" : "is-warn"}">${hasDropKey ? "Configurata" : "Non configurata"}</span>
            <span class="pill is-info">Write-only</span>
          </div>
          <div class="setting-desc">
            Salvata solo in <code>local_machine.json</code> (esclusa da Git). I nuovi PC la ricevono automaticamente con l'Installer; sui PC già installati puoi incollare il comando chat copiabile qui sotto.
          </div>
          <div class="inline-controls" style="width:100%;">
            <input
              id="instDropKeyInput"
              class="field-input"
              style="flex:1;min-width:220px;font-family:monospace;"
              type="${state.instShowDropKey ? "text" : "password"}"
              placeholder="Incolla la drop_key del Drop-Box Cloudflare"
              value="${esc(dk.value || "")}"
            />
            <button type="button" class="btn btn-ghost btn-sm" data-action="inst-toggle-drop-key-vis">${state.instShowDropKey ? "Nascondi" : "Mostra"}</button>
            <button type="button" class="btn btn-primary btn-sm" data-action="inst-save-drop-key" ${state.busy ? "disabled" : ""}>Salva</button>
          </div>
          <div class="inline-controls">
            <button type="button" class="btn btn-secondary btn-sm" data-action="inst-copy-drop-key" ${!hasDropKey ? "disabled" : ""}>Copia chiave</button>
            <button type="button" class="btn btn-secondary btn-sm" data-action="inst-copy-drop-key-cmd" ${!hasDropKey ? "disabled" : ""}>Copia comando chat (<code>aggiungi la drop_key = …</code>)</button>
          </div>
        </div>
      </div>
    </div>

    <div class="sec-block">
      <div class="sec-head">Chiavette USB rilevate</div>
      <div class="settings-card">
        <div class="s-row">
          <div class="s-row-info">
            <div class="setting-name">Copia diretta su chiavetta USB</div>
            <div class="setting-desc">Rileva automaticamente chiavette e dischi USB collegati. Se l'installer è già presente, aggiorna solo i file cambiati.</div>
          </div>
          <button type="button" class="btn btn-secondary btn-sm" data-action="inst-refresh" ${state.busy ? "disabled" : ""}>Rileva chiavette</button>
        </div>
        ${drives.length === 0 ? `
          <div class="s-row">
            <div class="setting-desc">Nessuna chiavetta USB rilevata. Inserisci una chiavetta e clicca <strong>Rileva chiavette</strong>, oppure scegli una cartella qui sotto.</div>
          </div>
        ` : drives.map((drv) => `
          <div class="s-row">
            <div class="s-row-info">
              <div class="inline-controls">
                <span class="setting-name">${esc(drv.root)} — ${esc(drv.label)}</span>
                <span class="pill ${drv.has_existing_installer ? "is-info" : "is-ok"}">
                  ${drv.has_existing_installer ? "Già presente · aggiornamento rapido" : "Pronta"}
                </span>
              </div>
              <div class="inst-drive-meta">
                ${esc(drv.fs)} · ${esc(drv.free_label)} liberi su ${esc(drv.total_label)}
              </div>
            </div>
            <button
              type="button"
              class="btn btn-primary btn-sm"
              data-action="inst-copy-drive"
              data-path="${esc(drv.root)}"
              ${state.busy || !inv.core_ready ? "disabled" : ""}
            >Copia su ${esc(drv.letter)}</button>
          </div>
        `).join("")}
      </div>
    </div>

    <div class="sec-block">
      <div class="sec-head">Copia in una cartella locale</div>
      <div class="settings-card">
        <div class="form-box">
          <div class="field-group field-full">
            <label class="field-label" for="instDestDir">Cartella di destinazione</label>
            <div class="inline-controls" style="width:100%;">
              <input
                id="instDestDir"
                class="field-input"
                style="flex:1;min-width:220px;"
                type="text"
                placeholder="Es. E:\\ oppure C:\\Users\\...\\Desktop"
                value="${esc(destVal)}"
              />
              <button type="button" class="btn btn-secondary btn-sm" data-action="inst-browse" ${state.busy ? "disabled" : ""}>Sfoglia…</button>
            </div>
          </div>
          <div class="inline-controls" style="justify-content:space-between;">
            <div class="inline-controls">
              ${quickFolders.map((qf) => `
                <button type="button" class="btn btn-ghost btn-sm" data-action="inst-quick-folder" data-path="${esc(qf.path)}">${esc(qf.label)}</button>
              `).join("")}
            </div>
            <button type="button" class="btn btn-primary btn-sm" data-action="inst-copy-folder" ${state.busy || !inv.core_ready ? "disabled" : ""}>Copia nella cartella</button>
          </div>
        </div>
      </div>
    </div>

    <div class="sec-block">
      <div class="sec-head">Opzioni di copia</div>
      <div class="settings-card">
        <div class="s-row">
          <div class="s-row-info">
            <div class="setting-name">Includi pacchetti offline pre-scaricati (${esc(inv.packages_size_label || "0 B")})</div>
            <div class="setting-desc">Copia anche <code>installer/packages/</code> per installazioni lampo senza attesa Wi-Fi. I file invariati già presenti sulla chiavetta vengono saltati automaticamente.</div>
          </div>
          <button
            type="button"
            class="ios-switch ${incPkg ? "on" : ""}"
            data-action="inst-toggle-packages"
            data-val="${!incPkg}"
            role="switch"
            aria-checked="${incPkg}"
          ><span class="ios-switch-knob"></span></button>
        </div>
        <div class="s-row">
          <div class="s-row-info">
            <div class="setting-name">Crea sottocartella <code>BackOffice_Installer</code></div>
            <div class="setting-desc">Consigliato per tenere ordinata la chiavetta USB. Se scegli già una cartella chiamata <code>BackOffice_Installer</code>, non viene annidata due volte.</div>
          </div>
          <button
            type="button"
            class="ios-switch ${createSub ? "on" : ""}"
            data-action="inst-toggle-subfolder"
            data-val="${!createSub}"
            role="switch"
            aria-checked="${createSub}"
          ><span class="ios-switch-knob"></span></button>
        </div>
        <div class="s-row">
          <div class="s-row-info">
            <div class="setting-name">Includi automaticamente la <code>drop_key</code> nell'Installer</div>
            <div class="setting-desc">Scrive <code>installer/optimizer_seed.json</code> solo nella cartella/chiavetta esportata (mai nel repo Git), così il setup configura automaticamente <code>SYS-004</code> sui nuovi PC.</div>
          </div>
          <button
            type="button"
            class="ios-switch ${incDropKey ? "on" : ""}"
            data-action="inst-toggle-drop-key"
            data-val="${!incDropKey}"
            role="switch"
            aria-checked="${incDropKey}"
            ${!hasDropKey ? "disabled" : ""}
          ><span class="ios-switch-knob"></span></button>
        </div>
      </div>
    </div>

    ${lastExport && lastExport.target_dir ? `
      <div class="sec-block">
        <div class="sec-head">Ultimo export completato</div>
        <div class="settings-card">
          <div class="s-row">
            <div class="s-row-info">
              <div class="inline-controls">
                <span class="setting-name">${esc(lastExport.target_dir)}</span>
                <span class="pill is-ok">Pronto</span>
              </div>
              <div class="setting-desc">
                ${Number(lastExport.copied_count || 0)} file copiati${Number(lastExport.skipped_count || 0) > 0 ? ` · ${Number(lastExport.skipped_count)} invariati saltati` : ""} · ${esc(lastExport.bytes_copied_label || "0 B")}${lastExport.elapsed_sec != null ? ` in ${esc(lastExport.elapsed_sec)}s` : ""}${lastExport.timestamp_label ? ` · ${esc(lastExport.timestamp_label)}` : ""}
              </div>
            </div>
            <button type="button" class="btn btn-secondary btn-sm" data-action="inst-open-folder" data-path="${esc(lastExport.target_dir)}">Apri in Esplora Risorse</button>
          </div>
        </div>
      </div>
    ` : ""}
    ${renderSecondPcKitBlock(d)}
  `;
}

function render() {
  const root = document.getElementById("app");
  if (!root) return;

  if (state.loading) {
    root.innerHTML = `<div class="empty-state"><div class="empty-title">Caricamento Impostazioni Back-Office…</div></div>`;
    return;
  }

  if (state.error && !state.data) {
    root.innerHTML = `
      <div class="empty-state">
        <div class="empty-title">Impossibile caricare le impostazioni</div>
        <div class="setting-desc">${esc(state.error)}</div>
        <button type="button" class="btn btn-primary btn-sm" data-action="reload-all">Riprova</button>
      </div>
    `;
    return;
  }

  const d = state.data || {};
  const visibleSections = getVisibleSections(d);
  if (!visibleSections.some((s) => s.id === state.activeSection)) {
    state.activeSection = "general";
  }
  let sectionHtml = "";
  if (state.activeSection === "general") sectionHtml = renderGeneralSection(d);
  else if (state.activeSection === "telegram") sectionHtml = renderTelegramSection(d);
  else if (state.activeSection === "profile") sectionHtml = renderProfileSection(d);
  else if (state.activeSection === "email") sectionHtml = renderEmailVaultSection(d);
  else if (state.activeSection === "automations") sectionHtml = renderAutomationsSection(d);
  else if (state.activeSection === "proactive") sectionHtml = renderProactiveSection(d);
  else if (state.activeSection === "mailing_lists") sectionHtml = renderMailingListsSection(d);
  else if (state.activeSection === "antispam") sectionHtml = renderAntispamSection(d);
  else if (state.activeSection === "computer_use") sectionHtml = renderComputerUseSection(d);
  else if (state.activeSection === "remote_support") sectionHtml = renderRemoteSupportSection(d);
  else if (state.activeSection === "installer") sectionHtml = renderInstallerSection(d);

  root.innerHTML = `
    <div class="settings-shell">
      <header class="settings-topbar">
        <div class="settings-topbar-title">
          <h1>Impostazioni Back-Office</h1>
          <span class="settings-topbar-sub">${esc((d.profile && d.profile.ragione_sociale) || "Configurazione suite e preferenze")}</span>
        </div>
        <button type="button" id="btnReloadAll" class="btn btn-secondary btn-sm" data-action="reload-all" ${state.busy ? "disabled" : ""}>${state.busy ? "Attendere…" : "Aggiorna"}</button>
      </header>
      <div class="settings-layout">
        <nav class="settings-nav" aria-label="Sezioni impostazioni">
          ${visibleSections.map((s) => `
            <button type="button" class="settings-nav-item ${state.activeSection === s.id ? "is-active" : ""}" data-action="switch-section" data-section="${s.id}">${esc(s.label)}</button>
          `).join("")}
        </nav>
        <main class="settings-main">
          <div class="settings-container">${sectionHtml}</div>
        </main>
      </div>
    </div>
  `;
  syncRsPolling();
}

// Delegation: click
document.addEventListener("click", async (ev) => {
  const btn = ev.target.closest("[data-action]");
  if (!btn) return;
  const act = btn.getAttribute("data-action");

  if (act === "switch-section") {
    state.activeSection = btn.getAttribute("data-section") || "general";
    state.pendingConfirm = null;
    render();
    if (state.activeSection === "remote_support") {
      refreshRemoteSupportStatusSilently();
    }
    return;
  }
  if (act === "rs-select-mode") {
    state.rsSelectedMode = btn.getAttribute("data-mode") || "read_only";
    render();
    return;
  }
  if (act === "rs-copy-code") {
    const code = btn.getAttribute("data-code") || "";
    if (code) {
      try {
        await navigator.clipboard.writeText(code);
        showToast("Codice copiato negli appunti.", "success");
      } catch {
        const ta = document.createElement("textarea");
        ta.value = code;
        ta.style.position = "fixed";
        ta.style.opacity = "0";
        document.body.appendChild(ta);
        ta.select();
        document.execCommand("copy");
        document.body.removeChild(ta);
        showToast("Codice copiato negli appunti.", "success");
      }
    }
    return;
  }
  if (act === "rs-start") {
    const r = await callCfgTool("bo_app_cfg_remote_support", { op: "start", mode: state.rsSelectedMode });
    if (r.remote_support && state.data) state.data.remote_support = r.remote_support;
    showToast(r.message || r.error || "Sessione avviata.", r.ok ? "success" : "error");
    render();
    return;
  }
  if (act === "rs-stop") {
    const r = await callCfgTool("bo_app_cfg_remote_support", { op: "stop" });
    if (r.remote_support && state.data) state.data.remote_support = r.remote_support;
    showToast(r.message || r.error || "Sessione disconnessa.", r.ok ? "success" : "error");
    render();
    return;
  }
  if (act === "rs-refresh") {
    const r = await callCfgTool("bo_app_cfg_remote_support", { op: "status", probe: true });
    if (r.remote_support && state.data) state.data.remote_support = r.remote_support;
    if (r.warning) {
      showToast(r.warning, "error");
    } else if (r.message) {
      showToast(r.message, "success");
    }
    render();
    return;
  }
  if (act === "rs-open-window") {
    const r = await callCfgTool("bo_app_cfg_remote_support", { op: "open_window" });
    showToast(r.message || r.error || "Finestra aperta.", r.ok ? "success" : "error");
    return;
  }
  if (act === "rs-create-shortcut") {
    const r = await callCfgTool("bo_app_cfg_remote_support", { op: "create_shortcut" });
    if (r.remote_support && state.data) state.data.remote_support = r.remote_support;
    showToast(r.message || r.error || "Collegamento creato.", r.ok ? "success" : "error");
    render();
    return;
  }
  if (act === "inst-refresh") {
    const r = await callCfgTool("bo_app_cfg_load", { _action: "installer_export", op: "refresh" });
    if (r.installer_export && state.data) state.data.installer_export = r.installer_export;
    showToast(r.message || r.error || "Stato aggiornato.", r.ok ? "success" : "error");
    render();
    return;
  }
  if (act === "inst-download-packages") {
    const r = await callCfgTool("bo_app_cfg_load", { _action: "installer_export", op: "download_packages" });
    showToast(r.message || r.error || "Download avviato.", r.ok ? "success" : "error");
    return;
  }
  if (act === "inst-browse") {
    const curVal = (document.getElementById("instDestDir")?.value || state.instDestInput || "").trim();
    const r = await callCfgTool("bo_app_cfg_load", { _action: "installer_export", op: "browse_folder", initial_dir: curVal });
    if (r.ok && !r.cancelled && r.path) {
      state.instDestInput = r.path;
      render();
    } else if (!r.ok) {
      showToast(r.error || "Impossibile aprire il selettore cartelle.", "error");
    }
    return;
  }
  if (act === "inst-quick-folder") {
    const p = btn.getAttribute("data-path") || "";
    if (p) {
      state.instDestInput = p;
      render();
    }
    return;
  }
  if (act === "inst-toggle-packages") {
    state.instIncludePackages = btn.getAttribute("data-val") === "true";
    render();
    return;
  }
  if (act === "inst-toggle-subfolder") {
    state.instCreateSubfolder = btn.getAttribute("data-val") === "true";
    render();
    return;
  }
  if (act === "inst-toggle-drop-key") {
    state.instIncludeDropKey = btn.getAttribute("data-val") === "true";
    render();
    return;
  }
  if (act === "inst-toggle-drop-key-vis") {
    state.instShowDropKey = !state.instShowDropKey;
    render();
    return;
  }
  if (act === "inst-save-drop-key") {
    const val = (document.getElementById("instDropKeyInput")?.value || "").trim();
    const r = await callCfgTool("bo_app_cfg_load", {
      _action: "installer_export",
      op: "save_drop_key",
      drop_key: val,
    });
    if (r.installer_export && state.data) {
      state.data.installer_export = r.installer_export;
      state.instIncludeDropKey = Boolean(r.installer_export.optimizer_drop_key?.configured);
    }
    showToast(r.message || r.error || "Chiave salvata.", r.ok ? "success" : "error");
    render();
    return;
  }
  if (act === "inst-copy-drop-key" || act === "inst-copy-drop-key-cmd") {
    const dkVal = String(state.data?.installer_export?.optimizer_drop_key?.value || "").trim();
    if (!dkVal) {
      showToast("Nessuna drop_key configurata.", "error");
      return;
    }
    const toCopy = act === "inst-copy-drop-key-cmd" ? `aggiungi la drop_key = ${dkVal}` : dkVal;
    let copied = false;
    if (navigator.clipboard && navigator.clipboard.writeText) {
      try {
        await navigator.clipboard.writeText(toCopy);
        copied = true;
      } catch (_e) {
        copied = false;
      }
    }
    if (!copied) {
      try {
        const ta = document.createElement("textarea");
        ta.value = toCopy;
        ta.readOnly = true;
        ta.style.position = "fixed";
        ta.style.left = "-9999px";
        ta.style.top = "0";
        document.body.appendChild(ta);
        ta.focus();
        ta.select();
        ta.setSelectionRange(0, toCopy.length);
        copied = Boolean(document.execCommand("copy"));
        document.body.removeChild(ta);
      } catch (_e2) {
        copied = false;
      }
    }
    if (copied) {
      showToast(
        act === "inst-copy-drop-key-cmd"
          ? "Comando chat copiato negli appunti."
          : "Chiave drop_key copiata negli appunti.",
        "success"
      );
    } else {
      showToast("Impossibile copiare negli appunti.", "error");
    }
    return;
  }
  if (act === "inst-copy-drive" || act === "inst-copy-folder") {
    const dest = act === "inst-copy-drive"
      ? (btn.getAttribute("data-path") || "").trim()
      : (document.getElementById("instDestDir")?.value || state.instDestInput || "").trim();
    if (!dest) {
      showToast("Inserisci o seleziona una cartella di destinazione.", "error");
      return;
    }
    state.instDestInput = dest;
    const incPkg = state.instIncludePackages !== false;
    showToast(
      incPkg
        ? "Copia dei file dell'Installer e pacchetti offline in corso…"
        : "Copia dei file dell'Installer in corso…",
      "info",
      0
    );
    const r = await callCfgTool("bo_app_cfg_load", {
      _action: "installer_export",
      op: "copy",
      destination: dest,
      include_packages: incPkg,
      create_subfolder: Boolean(state.instCreateSubfolder),
      include_drop_key: Boolean(state.instIncludeDropKey),
    });
    if (r.installer_export && state.data) state.data.installer_export = r.installer_export;
    if (r.ok) {
      state.instLastResult = r;
    }
    showToast(r.message || r.error || "Copia completata.", r.ok ? "success" : "error", 5500);
    render();
    return;
  }
  if (act === "inst-open-folder") {
    const p = btn.getAttribute("data-path") || "";
    const r = await callCfgTool("bo_app_cfg_load", { _action: "installer_export", op: "open_folder", path: p });
    showToast(r.message || r.error || "Cartella aperta.", r.ok ? "success" : "error");
    return;
  }
  if (act === "spc-refresh") {
    const r = await callCfgTool("bo_app_cfg_load", { _action: "second_pc_kit", op: "refresh" });
    if (r.second_pc_kit && state.data) state.data.second_pc_kit = r.second_pc_kit;
    showToast(r.message || r.error || "Stato aggiornato.", r.ok ? "success" : "error");
    render();
    return;
  }
  if (act === "spc-browse") {
    const curVal = (document.getElementById("spcDestDir")?.value || state.spcDestInput || "").trim();
    const r = await callCfgTool("bo_app_cfg_load", { _action: "second_pc_kit", op: "browse_folder", initial_dir: curVal });
    if (r.ok && !r.cancelled && r.path) {
      state.spcDestInput = r.path;
      render();
    } else if (!r.ok) {
      showToast(r.error || "Impossibile aprire il selettore cartelle.", "error");
    }
    return;
  }
  if (act === "spc-quick-folder") {
    const p = btn.getAttribute("data-path") || "";
    if (p) {
      state.spcDestInput = p;
      render();
    }
    return;
  }
  if (act === "spc-toggle-sync") {
    state.spcSyncGitFirst = btn.getAttribute("data-val") === "true";
    render();
    return;
  }
  if (act === "spc-toggle-ssh") {
    state.spcIncludeSshKey = btn.getAttribute("data-val") === "true";
    render();
    return;
  }
  if (act === "spc-toggle-core") {
    state.spcIncludeInstallerCore = btn.getAttribute("data-val") === "true";
    render();
    return;
  }
  if (act === "spc-export-drive" || act === "spc-export-folder") {
    const dest = act === "spc-export-drive"
      ? (btn.getAttribute("data-path") || "").trim()
      : (document.getElementById("spcDestDir")?.value || state.spcDestInput || "").trim();
    if (!dest) {
      showToast("Inserisci o seleziona una chiavetta o cartella di destinazione.", "error");
      return;
    }
    state.spcDestInput = dest;
    showToast("Preparazione del Kit 2° PC in corso…", "info", 0);
    const r = await callCfgTool("bo_app_cfg_load", {
      _action: "second_pc_kit",
      op: "export",
      destination: dest,
      sync_git_first: Boolean(state.spcSyncGitFirst),
      include_ssh_key: Boolean(state.spcIncludeSshKey),
      include_installer_core: Boolean(state.spcIncludeInstallerCore),
      create_subfolder: Boolean(state.spcCreateSubfolder),
    });
    if (r.second_pc_kit && state.data) state.data.second_pc_kit = r.second_pc_kit;
    if (r.ok) {
      state.spcLastResult = r;
    }
    showToast(r.message || r.error || "Kit 2° PC pronto.", r.ok ? "success" : "error", 6000);
    render();
    return;
  }
  if (act === "spc-open-folder") {
    const p = btn.getAttribute("data-path") || "";
    const r = await callCfgTool("bo_app_cfg_load", { _action: "second_pc_kit", op: "open_folder", path: p });
    showToast(r.message || r.error || "Cartella aperta.", r.ok ? "success" : "error");
    return;
  }
  if (act === "ask-delete") {
    state.pendingConfirm = {
      kind: btn.getAttribute("data-kind") || "",
      key: btn.getAttribute("data-key") || "",
    };
    render();
    return;
  }
  if (act === "cancel-delete") {
    state.pendingConfirm = null;
    render();
    return;
  }
  if (act === "confirm-delete") {
    const kind = btn.getAttribute("data-kind") || "";
    const key = btn.getAttribute("data-key") || "";
    state.pendingConfirm = null;
    if (kind === "rule") {
      const r = await callCfgTool("bo_app_cfg_manage_rule", { op: "delete", rule_id: key });
      showToast(r.message || r.error || "Eliminato.", r.ok ? "success" : "error");
      if (r.ok && state.editingRuleId === key) {
        state.editingRuleId = null;
        state.showAddRule = false;
      }
      await reloadAll(true);
      return;
    }
    if (kind === "email") {
      const r = await callCfgTool("bo_app_cfg_email_account", { op: "delete", alias: key });
      showToast(r.message || r.error || "Rimossa.", r.ok ? "success" : "error");
      await reloadAll(true);
      return;
    }
    if (kind === "vault") {
      const r = await callCfgTool("bo_app_cfg_vault_action", { op: "remove_secret", name: key });
      showToast(r.message || r.error || "Rimosso.", r.ok ? "success" : "error");
      await reloadAll(true);
      return;
    }
    if (kind === "tg") {
      const r = await callCfgTool("bo_app_cfg_telegram_user", {
        op: "remove",
        id: btn.getAttribute("data-id") || "",
        numero: btn.getAttribute("data-num") || "",
        nome: btn.getAttribute("data-nome") || "",
      });
      showToast(r.message || r.error || "Rimosso.", r.ok ? "success" : "error");
      await reloadAll(true);
      return;
    }
    if (kind === "ml_wl") {
      const r = await callCfgTool("bo_app_cfg_mailing_lists", { op: "remove_whitelist", pattern: key });
      showToast(r.message || r.error || "Rimosso.", r.ok ? "success" : "error");
      if (r.mailing_lists && state.data) state.data.mailing_lists = r.mailing_lists;
      render();
      return;
    }
    if (kind === "ml_alt") {
      const r = await callCfgTool("bo_app_cfg_mailing_lists", { op: "remove_alt_email", email: key });
      showToast(r.message || r.error || "Rimossa.", r.ok ? "success" : "error");
      if (r.mailing_lists && state.data) state.data.mailing_lists = r.mailing_lists;
      render();
      return;
    }
    if (kind === "as_blk") {
      const r = await callCfgTool("bo_app_cfg_manage_antispam", { op: "remove_blacklist", id: key });
      showToast(r.message || r.error || "Rimosso.", r.ok ? "success" : "error");
      if (r.antispam && state.data) state.data.antispam = r.antispam;
      render();
      return;
    }
    if (kind === "as_wl") {
      const r = await callCfgTool("bo_app_cfg_manage_antispam", { op: "remove_whitelist", pattern: key });
      showToast(r.message || r.error || "Rimosso.", r.ok ? "success" : "error");
      if (r.antispam && state.data) state.data.antispam = r.antispam;
      render();
      return;
    }
    return;
  }
  if (act === "as-save-settings") {
    const payload = {
      op: "save_settings",
      enabled: Boolean(document.getElementById("asEnabled")?.classList.contains("on")),
      auto_move_blacklisted_to_spam: Boolean(document.getElementById("asMoveBlk")?.classList.contains("on")),
      auto_move_ai_spam_to_spam: Boolean(document.getElementById("asMoveAi")?.classList.contains("on")),
      auto_move_deterministic_spam_to_spam: Boolean(document.getElementById("asMoveDet")?.classList.contains("on")),
      block_domain_for_corporate: Boolean(document.getElementById("asBlockDom")?.classList.contains("on")),
    };
    const r = await callCfgTool("bo_app_cfg_manage_antispam", payload);
    showToast(r.message || r.error || "Salvato.", r.ok ? "success" : "error");
    if (r.antispam && state.data) state.data.antispam = r.antispam;
    render();
    return;
  }
  if (act === "as-add-blacklist") {
    const pat = (document.getElementById("asNewBlacklist")?.value || "").trim();
    const r = await callCfgTool("bo_app_cfg_manage_antispam", { op: "add_blacklist", pattern: pat });
    showToast(r.message || r.error || "Bloccato.", r.ok ? "success" : "error");
    if (r.antispam && state.data) state.data.antispam = r.antispam;
    render();
    return;
  }
  if (act === "as-unblock-whitelist") {
    const id = btn.getAttribute("data-id") || "";
    const r = await callCfgTool("bo_app_cfg_manage_antispam", { op: "remove_blacklist", id, also_whitelist: true });
    showToast(r.message || r.error || "Sbloccato.", r.ok ? "success" : "error");
    if (r.antispam && state.data) state.data.antispam = r.antispam;
    render();
    return;
  }
  if (act === "as-add-whitelist") {
    const pat = (document.getElementById("asNewWhitelist")?.value || "").trim();
    const r = await callCfgTool("bo_app_cfg_manage_antispam", { op: "add_whitelist", pattern: pat });
    showToast(r.message || r.error || "Protetto.", r.ok ? "success" : "error");
    if (r.antispam && state.data) state.data.antispam = r.antispam;
    render();
    return;
  }
  if (act === "as-restore-email") {
    const id = Number(btn.getAttribute("data-id") || 0);
    showToast("Ripristino in Posta in Arrivo in corso…", "info", 0);
    const r = await callCfgTool("bo_app_cfg_manage_antispam", { op: "restore_email", id, also_whitelist: true });
    showToast(r.message || r.error || "Ripristinata.", r.ok ? "success" : "error");
    if (r.antispam && state.data) state.data.antispam = r.antispam;
    render();
    return;
  }
  if (act === "ml-toggle-switch") {
    const isOn = btn.classList.toggle("on");
    btn.setAttribute("aria-checked", String(isOn));
    return;
  }
  if (act === "ml-filter") {
    state.mlFilter = btn.getAttribute("data-val") || "all";
    render();
    return;
  }
  if (act === "ml-save-settings") {
    const payload = {
      op: "save_settings",
      enabled: Boolean(document.getElementById("mlEnabled")?.classList.contains("on")),
      daily_digest_time: document.getElementById("mlDigestTime")?.value || "18:00",
      grace_period_days: Number(document.getElementById("mlGraceDays")?.value || 4),
      max_attempts: Number(document.getElementById("mlMaxAttempts")?.value || 3),
      persistent_action: document.getElementById("mlPersistentAction")?.value || "ignore",
      cleanup_old_emails_default: Boolean(document.getElementById("mlCleanupDef")?.classList.contains("on")),
      gdpr_notice_enabled: Boolean(document.getElementById("mlGdprOn")?.classList.contains("on")),
    };
    const r = await callCfgTool("bo_app_cfg_mailing_lists", payload);
    showToast(r.message || r.error || "Salvato.", r.ok ? "success" : "error");
    if (r.mailing_lists && state.data) state.data.mailing_lists = r.mailing_lists;
    render();
    return;
  }
  if (act === "ml-add-whitelist") {
    const pat = (document.getElementById("mlNewWhitelist")?.value || "").trim();
    const r = await callCfgTool("bo_app_cfg_mailing_lists", { op: "add_whitelist", pattern: pat });
    showToast(r.message || r.error || "Aggiunto.", r.ok ? "success" : "error");
    if (r.mailing_lists && state.data) state.data.mailing_lists = r.mailing_lists;
    render();
    return;
  }
  if (act === "ml-add-alt") {
    const em = (document.getElementById("mlNewAltEmail")?.value || "").trim();
    const r = await callCfgTool("bo_app_cfg_mailing_lists", { op: "add_alt_email", email: em });
    showToast(r.message || r.error || "Aggiunta.", r.ok ? "success" : "error");
    if (r.mailing_lists && state.data) state.data.mailing_lists = r.mailing_lists;
    render();
    return;
  }
  if (act === "ml-confirm-alt") {
    const em = btn.getAttribute("data-email") || "";
    const r = await callCfgTool("bo_app_cfg_mailing_lists", { op: "confirm_alt_email", email: em });
    showToast(r.message || r.error || "Confermata.", r.ok ? "success" : "error");
    if (r.mailing_lists && state.data) state.data.mailing_lists = r.mailing_lists;
    render();
    return;
  }
  if (act === "ml-scan-recent") {
    showToast("Scansione degli ultimi 30 giorni in corso…", "info", 0);
    const r = await callCfgTool("bo_app_cfg_mailing_lists", { op: "scan_recent", days: 30 });
    showToast(r.message || r.error || "Scansione completata.", r.ok ? "success" : "error");
    if (r.mailing_lists && state.data) state.data.mailing_lists = r.mailing_lists;
    render();
    return;
  }
  if (act === "ml-trigger-digest") {
    const r = await callCfgTool("bo_app_cfg_mailing_lists", { op: "trigger_digest_now" });
    showToast(r.message || r.error || "Riepilogo aggiornato.", r.ok ? "success" : "error");
    if (r.mailing_lists && state.data) state.data.mailing_lists = r.mailing_lists;
    render();
    return;
  }
  if (act === "ml-retry-list") {
    const lid = Number(btn.getAttribute("data-id") || 0);
    const r = await callCfgTool("bo_app_cfg_mailing_lists", { op: "set_list_status", id: lid, status: "pending_review", reset_attempts: true });
    showToast(r.message || r.error || "Ripristinata.", r.ok ? "success" : "error");
    if (r.mailing_lists && state.data) state.data.mailing_lists = r.mailing_lists;
    render();
    return;
  }
  if (act === "ml-whitelist-from-row") {
    const lid = Number(btn.getAttribute("data-id") || 0);
    const r = await callCfgTool("bo_app_cfg_mailing_lists", { op: "set_list_status", id: lid, status: "whitelisted" });
    showToast(r.message || r.error || "Lista approvata.", r.ok ? "success" : "error");
    if (r.mailing_lists && state.data) state.data.mailing_lists = r.mailing_lists;
    render();
    return;
  }
  if (act === "ml-open-unsub") {
    const lid = Number(btn.getAttribute("data-id") || 0);
    const r = await callCfgTool("bo_app_cfg_mailing_lists", { op: "open_unsubscribe_url", id: lid });
    showToast(r.message || r.error || "Apertura pagina...", r.ok ? "success" : "error");
    return;
  }
  if (act === "ml-mark-unsubscribed") {
    const lid = Number(btn.getAttribute("data-id") || 0);
    const r = await callCfgTool("bo_app_cfg_mailing_lists", { op: "mark_manual_unsubscribed", id: lid });
    showToast(r.message || r.error || "Aggiornata.", r.ok ? "success" : "error");
    if (r.mailing_lists && state.data) state.data.mailing_lists = r.mailing_lists;
    render();
    return;
  }
  if (act === "ml-gdpr-draft") {
    const lid = Number(btn.getAttribute("data-id") || 0);
    const r = await callCfgTool("bo_app_cfg_mailing_lists", { op: "prepare_gdpr_draft", id: lid });
    showToast(r.message || r.error || "Bozza pronta.", r.ok ? "success" : "error");
    return;
  }
  if (act === "reload-all") {
    await reloadAll(false);
    return;
  }
  if (act === "toggle-quiet") {
    const enabled = btn.getAttribute("data-val") === "true";
    const cur = (state.data?.watcher?.quiet_hours) || { start: "21:00", end: "07:30" };
    const r = await callCfgTool("bo_app_cfg_save_watcher", {
      quiet_hours: { enabled, start: cur.start || "21:00", end: cur.end || "07:30" },
    });
    showToast(r.ok ? (enabled ? "Fascia silenziosa attivata." : "Fascia silenziosa disattivata.") : (r.error || "Errore"), r.ok ? "success" : "error");
    await reloadAll(true);
    return;
  }
  if (act === "save-quiet-times") {
    const start = document.getElementById("cfgQuietStart")?.value || "21:00";
    const end = document.getElementById("cfgQuietEnd")?.value || "07:30";
    const r = await callCfgTool("bo_app_cfg_save_watcher", { quiet_hours: { enabled: true, start, end } });
    showToast(r.ok ? `Fascia silenziosa aggiornata (${start} – ${end}).` : (r.error || "Errore"), r.ok ? "success" : "error");
    await reloadAll(true);
    return;
  }
  if (act === "set-presence") {
    const paused = btn.getAttribute("data-paused") === "true";
    const r = await callCfgTool("bo_app_cfg_set_presence", { local_email_paused: paused });
    showToast(r.message || r.error || "Aggiornato.", r.ok ? "success" : "error");
    await reloadAll(true);
    return;
  }
  if (act === "watcher-op") {
    const op = btn.getAttribute("data-op");
    const r = await callCfgTool("bo_app_cfg_watcher_action", { op });
    showToast(r.message || r.error || "Operazione completata.", r.ok ? "success" : "error");
    await reloadAll(true);
    return;
  }
  if (act === "sr-op") {
    if (state.busy) return;
    const op = btn.getAttribute("data-op") || "refresh";
    state.busyOp = op;
    const r = await callCfgTool("bo_app_cfg_shift_relay", { action: op });
    state.busyOp = null;
    showToast(r.message || r.error || "Operazione completata.", r.ok ? "success" : "error");
    await reloadAll(true);
    return;
  }
  if (act === "sr-copy-prompt") {
    const box = document.getElementById("srPromptBox");
    const txt = String(box?.value || "");
    if (!txt) {
      showToast("Prompt non disponibile.", "error");
      return;
    }
    try {
      if (navigator.clipboard && navigator.clipboard.writeText) {
        await navigator.clipboard.writeText(txt);
      } else if (box) {
        box.focus();
        box.select();
        document.execCommand("copy");
      }
      showToast("Prompt copiato negli appunti.", "success");
    } catch {
      try {
        if (box) {
          box.focus();
          box.select();
          document.execCommand("copy");
          showToast("Prompt copiato negli appunti.", "success");
          return;
        }
      } catch {}
      showToast("Seleziona e copia manualmente il testo dal riquadro.", "info");
    }
    return;
  }
  if (act === "tg-strict") {
    const strict_mode = btn.getAttribute("data-val") === "true";
    const r = await callCfgTool("bo_app_cfg_telegram_user", { op: "set_strict", strict_mode });
    showToast(r.message || r.error || "Aggiornato.", r.ok ? "success" : "error");
    await reloadAll(true);
    return;
  }
  if (act === "toggle-add-tg-user") {
    state.showAddTgUser = !state.showAddTgUser;
    render();
    return;
  }
  if (act === "tg-add-submit") {
    const r = await callCfgTool("bo_app_cfg_telegram_user", {
      op: "add",
      nome: document.getElementById("tgNewNome")?.value || "",
      cognome: document.getElementById("tgNewCognome")?.value || "",
      numero: document.getElementById("tgNewNumero")?.value || "",
      role: document.getElementById("tgNewRole")?.value || "titolare",
    });
    showToast(r.message || r.error || "Fatto.", r.ok ? "success" : "error");
    if (r.ok) state.showAddTgUser = false;
    await reloadAll(true);
    return;
  }
  if (act === "tg-remove") {
    const r = await callCfgTool("bo_app_cfg_telegram_user", {
      op: "remove",
      id: btn.getAttribute("data-id") || "",
      numero: btn.getAttribute("data-num") || "",
      nome: btn.getAttribute("data-nome") || "",
    });
    showToast(r.message || r.error || "Rimosso.", r.ok ? "success" : "error");
    await reloadAll(true);
    return;
  }
  if (act === "save-comm-style") {
    const r = await callCfgTool("bo_app_cfg_save_profile", {
      _only_communication_style: true,
      comm_register: document.getElementById("profCommRegister")?.value || "default",
      comm_title: document.getElementById("profCommTitle")?.value || "",
    });
    showToast(r.message || r.error || "Salvato.", r.ok ? "success" : "error");
    await reloadAll(true);
    return;
  }
  if (act === "save-profile") {
    const r = await callCfgTool("bo_app_cfg_save_profile", {
      ragione_sociale: document.getElementById("profRagione")?.value || "",
      forma_giuridica: document.getElementById("profForma")?.value || "",
      partita_iva: document.getElementById("profPiva")?.value || "",
      codice_fiscale: document.getElementById("profCf")?.value || "",
      codice_sdi: document.getElementById("profSdi")?.value || "",
      regime_fiscale: document.getElementById("profRegime")?.value || "RF01",
      sede_legale: document.getElementById("profSede")?.value || "",
      rappresentante_legale: document.getElementById("profRappr")?.value || "",
      iban_etichetta: document.getElementById("profIbanLbl")?.value || "",
      iban_banca: document.getElementById("profIbanBanca")?.value || "",
      iban: document.getElementById("profIban")?.value || "",
      bic: document.getElementById("profBic")?.value || "",
      email_primaria: document.getElementById("profEmail1")?.value || "",
      email_secondaria: document.getElementById("profEmail2")?.value || "",
      pec_indirizzo: document.getElementById("profPec")?.value || "",
      calendario_account: document.getElementById("profCal")?.value || "",
      gestionale: document.getElementById("profGest")?.value || "",
      crm: document.getElementById("profCrm")?.value || "",
      work_dir: document.getElementById("profWorkDir")?.value || "",
      comm_register: document.getElementById("profCommRegister")?.value || "default",
      comm_title: document.getElementById("profCommTitle")?.value || "",
    });
    showToast(r.message || r.error || "Salvato.", r.ok ? "success" : "error");
    await reloadAll(true);
    return;
  }
  if (act === "toggle-add-email") {
    state.showAddEmail = !state.showAddEmail;
    state.editingEmailAlias = null;
    render();
    return;
  }
  if (act === "email-edit") {
    state.editingEmailAlias = btn.getAttribute("data-alias");
    state.showAddEmail = true;
    render();
    return;
  }
  if (act === "email-test") {
    const r = await callCfgTool("bo_app_cfg_email_account", { op: "test", alias: btn.getAttribute("data-alias") });
    showToast(r.message || r.error || "Verifica completata.", r.ok ? "success" : "error");
    return;
  }
  if (act === "email-delete") {
    const r = await callCfgTool("bo_app_cfg_email_account", { op: "delete", alias: btn.getAttribute("data-alias") });
    showToast(r.message || r.error || "Rimossa.", r.ok ? "success" : "error");
    await reloadAll(true);
    return;
  }
  if (act === "email-toggle-watcher") {
    const r = await callCfgTool("bo_app_cfg_email_account", {
      op: "toggle_watcher",
      alias: btn.getAttribute("data-alias"),
      monitor_in_watcher: btn.getAttribute("data-val") === "true",
    });
    showToast(r.message || r.error || "Aggiornato.", r.ok ? "success" : "error");
    await reloadAll(true);
    return;
  }
  if (act === "email-save-submit") {
    const tipoVal = document.getElementById("emTipo")?.value || "standard";
    const defChecked = Boolean(document.getElementById("emDefault")?.checked);
    const monChecked = document.getElementById("emMonitorWatcher")
      ? Boolean(document.getElementById("emMonitorWatcher").checked)
      : true;
    const r = await callCfgTool("bo_app_cfg_email_account", {
      op: "upsert",
      provider: document.getElementById("emPreset")?.value || "custom",
      tipo: tipoVal,
      alias: document.getElementById("emAlias")?.value || "",
      email: document.getElementById("emEmail")?.value || "",
      display_name: document.getElementById("emDisplay")?.value || "",
      password: document.getElementById("emPass")?.value || "",
      imap_host: document.getElementById("emImapHost")?.value || "",
      imap_port: Number(document.getElementById("emImapPort")?.value || 993),
      imap_ssl: true,
      smtp_host: document.getElementById("emSmtpHost")?.value || "",
      smtp_port: Number(document.getElementById("emSmtpPort")?.value || 465),
      smtp_ssl: true,
      drafts_folder: document.getElementById("emDraftsFolder")?.value || "",
      transport: document.getElementById("emTransport")?.value || "auto",
      is_default: tipoVal === "pec" ? false : defChecked,
      is_default_pec: tipoVal === "pec" ? defChecked : false,
      monitor_in_watcher: monChecked,
    });
    showToast(r.message || r.error || "Salvata.", r.ok ? "success" : "error");
    if (r.ok) {
      state.showAddEmail = false;
      state.editingEmailAlias = null;
    }
    await reloadAll(true);
    return;
  }
  if (act === "toggle-unlock-vault") {
    state.showUnlockVault = !state.showUnlockVault;
    render();
    return;
  }
  if (act === "vault-unlock-submit") {
    const r = await callCfgTool("bo_app_cfg_vault_action", {
      op: "unlock",
      passphrase: document.getElementById("vaultUnlockPass")?.value || "",
      save_key_file: Boolean(document.getElementById("vaultSaveKeyFile")?.checked),
    });
    showToast(r.message || r.error || "Operazione completata.", r.ok ? "success" : "error");
    if (r.ok) state.showUnlockVault = false;
    await reloadAll(true);
    return;
  }
  if (act === "toggle-add-secret") {
    state.showAddSecret = !state.showAddSecret;
    render();
    return;
  }
  if (act === "vault-save-submit") {
    const r = await callCfgTool("bo_app_cfg_vault_action", {
      op: "set_secret",
      name: document.getElementById("secName")?.value || "",
      value: document.getElementById("secValue")?.value || "",
    });
    showToast(r.message || r.error || "Salvato.", r.ok ? "success" : "error");
    if (r.ok) state.showAddSecret = false;
    await reloadAll(true);
    return;
  }
  if (act === "vault-remove") {
    const r = await callCfgTool("bo_app_cfg_vault_action", { op: "remove_secret", name: btn.getAttribute("data-name") });
    showToast(r.message || r.error || "Rimosso.", r.ok ? "success" : "error");
    await reloadAll(true);
    return;
  }
  if (act === "toggle-add-rule") {
    state.showAddRule = !state.showAddRule;
    state.editingRuleId = null;
    render();
    return;
  }
  if (act === "rule-edit") {
    state.editingRuleId = btn.getAttribute("data-id") || null;
    state.showAddRule = true;
    render();
    return;
  }
  if (act === "rule-add-submit") {
    const existingRule = state.editingRuleId
      ? ((state.data?.watcher?.rules) || []).find((x) => x.id === state.editingRuleId) || null
      : null;
    const rulePayload = {
      op: "add",
      name: document.getElementById("ruleNewName")?.value || "",
      user_intent: document.getElementById("ruleNewIntent")?.value || "",
      keywords: document.getElementById("ruleNewKw")?.value || "",
      exclude_keywords: document.getElementById("ruleNewExcl")?.value || "",
      from_contains: document.getElementById("ruleNewFrom")?.value || "",
      mode: document.getElementById("ruleNewMode")?.value || "one_shot",
      action: document.getElementById("ruleNewAction")?.value || "notify_only",
    };
    if (existingRule) {
      rulePayload.rule_id = existingRule.id;
      rulePayload.enabled = Boolean(existingRule.enabled);
    }
    const r = await callCfgTool("bo_app_cfg_manage_rule", rulePayload);
    showToast(r.message || r.error || "Salvato.", r.ok ? "success" : "error");
    if (r.ok) {
      state.showAddRule = false;
      state.editingRuleId = null;
    }
    await reloadAll(true);
    return;
  }
  if (act === "rule-toggle") {
    const r = await callCfgTool("bo_app_cfg_manage_rule", {
      op: "toggle",
      rule_id: btn.getAttribute("data-id"),
      enabled: btn.getAttribute("data-val") === "true",
    });
    showToast(r.message || r.error || "Aggiornato.", r.ok ? "success" : "error");
    await reloadAll(true);
    return;
  }
  if (act === "rule-delete") {
    const r = await callCfgTool("bo_app_cfg_manage_rule", { op: "delete", rule_id: btn.getAttribute("data-id") });
    showToast(r.message || r.error || "Eliminato.", r.ok ? "success" : "error");
    await reloadAll(true);
    return;
  }
  if (act === "scad-toggle") {
    const key = btn.getAttribute("data-key");
    const val = btn.getAttribute("data-val") === "true";
    const r = await callCfgTool("bo_app_cfg_save_watcher", { scadenziario: { [key]: val } });
    showToast(r.ok ? "Impostazione scadenziario aggiornata." : (r.error || "Errore"), r.ok ? "success" : "error");
    await reloadAll(true);
    return;
  }
  if (act === "cu-toggle-corner") {
    const cid = btn.getAttribute("data-corner") || "";
    const val = btn.getAttribute("data-val") === "true";
    const r = await callCfgTool("bo_app_cfg_computer_use", { op: "toggle_corner", corner_id: cid, visible: val });
    showToast(r.message || r.error || "Aggiornato.", r.ok ? "success" : "error");
    await reloadAll(true);
    return;
  }
  if (act === "cu-reset-positions") {
    const r = await callCfgTool("bo_app_cfg_computer_use", { op: "reset_positions" });
    showToast(r.message || r.error || "Ripristinato.", r.ok ? "success" : "error");
    await reloadAll(true);
    return;
  }
  if (act === "send-policy-toggle") {
    const ch = btn.getAttribute("data-channel") || "";
    const val = btn.getAttribute("data-val") === "true";
    const r = await callCfgTool("bo_app_cfg_send_policy", { op: "set_channel", channel: ch, require_confirmation: val });
    showToast(r.message || r.error || "Aggiornato.", r.ok ? "success" : "error");
    if (r.ok && r.send_policy && state.data) {
      state.data.send_policy = r.send_policy;
      render();
    } else {
      await reloadAll(true);
    }
    return;
  }
  if (act === "send-policy-reset") {
    const r = await callCfgTool("bo_app_cfg_send_policy", { op: "reset_defaults" });
    showToast(r.message || r.error || "Ripristinato.", r.ok ? "success" : "error");
    if (r.ok && r.send_policy && state.data) {
      state.data.send_policy = r.send_policy;
      render();
    } else {
      await reloadAll(true);
    }
    return;
  }
  if (act === "pro-toggle") {
    const next = btn.getAttribute("aria-checked") !== "true";
    btn.setAttribute("aria-checked", String(next));
    btn.classList.toggle("on", next);
    state.proDirty = true;
    const badge = document.getElementById("proDirtyBadge");
    if (badge) badge.style.display = "inline-flex";
    return;
  }
  if (act === "save-proactive") {
    const val = (id, def) => document.getElementById(id)?.value ?? def;
    const sw = (id, def) => {
      const n = document.getElementById(id);
      if (!n) return def;
      if (n.getAttribute("role") === "switch") return n.getAttribute("aria-checked") === "true";
      return Boolean(n.checked);
    };
    const dndOn = sw("proDndOn", true);
    const prepOn = sw("proPrepOn", false);
    const conflictOn = sw("proConflictOn", true);
    const aiTagOn = sw("proAiTagOn", true);
    const r = await callCfgTool("bo_app_cfg_save_watcher", {
      proactive: {
        preset: val("proPreset", "assistant"),
        time_slots: {
          morning: val("proSlotMorning", "08:30"),
          afternoon: val("proSlotAfternoon", "14:30"),
          evening: val("proSlotEvening", "18:30"),
        },
        scheduled_tasks: { enabled: sw("proSchedOn", true) },
        calendar: {
          enabled: Boolean(dndOn || prepOn || conflictOn || aiTagOn),
          meeting_aware_dnd: dndOn,
          pre_meeting_briefing: prepOn,
          briefing_lead_minutes: Number(val("proPrepMins", 45)) || 45,
          conflict_alerts: conflictOn,
          ai_tag_enabled: aiTagOn,
        },
        daily_digest: { enabled: sw("proDigestOn", false), time: val("proDigestTime", "08:45") },
        stale_followups: {
          enabled: sw("proStaleOn", false),
          stale_days: Number(val("proStaleDays", 5)) || 5,
          prepare_draft: sw("proStaleDraft", true),
        },
        model: val("proModel", "flash"),
        catchup_max_hours: Number(val("proCatchupHours", 48)) || 48,
        toast_snooze_minutes: Math.max(1, Math.min(240, Number(val("proToastSnoozeMins", 10)) || 10)),
      },
    });
    if (r.ok) state.proDirty = false;
    showToast(r.ok ? "Impostazioni assistente proattivo salvate." : (r.error || "Errore"), r.ok ? "success" : "error");
    await reloadAll(true);
  }
});

// Delegation: input (keep instDestInput synced)
document.addEventListener("input", (ev) => {
  const el = ev.target;
  if (el && el.id === "instDestDir") {
    state.instDestInput = el.value || "";
  }
});

// Delegation: change (select)
document.addEventListener("change", async (ev) => {
  const el = ev.target;
  if (!el) return;

  if (el.id === "srPresetSelect") {
    const preset = String(el.value || "").trim();
    if (!preset) return;
    const r = await callCfgTool("bo_app_cfg_shift_relay", { action: "save_schedule", preset });
    showToast(r.message || r.error || "Fascia oraria aggiornata.", r.ok ? "success" : "error");
    await reloadAll(true);
    return;
  }
  if (el.id === "cfgPollInterval") {
    const sec = Number(el.value || 300);
    const r = await callCfgTool("bo_app_cfg_save_watcher", { poll_interval_seconds: sec });
    showToast(r.ok ? `Controlli impostati ogni ${Math.round(sec / 60)} min.` : (r.error || "Errore"), r.ok ? "success" : "error");
    await reloadAll(true);
    return;
  }
  if (el.id === "cfgTriageSelect") {
    const v = Number(el.value || 0);
    const r = await callCfgTool("bo_app_cfg_save_watcher", {
      doubtful_triage: { enabled: v > 0, interval_minutes: v > 0 ? v : 120 },
    });
    showToast(r.ok ? "Verifica email incerte aggiornata." : (r.error || "Errore"), r.ok ? "success" : "error");
    await reloadAll(true);
    return;
  }
  if (el.getAttribute("data-action") === "tg-role") {
    const r = await callCfgTool("bo_app_cfg_telegram_user", {
      op: "set_role",
      id: el.getAttribute("data-id") || "",
      numero: el.getAttribute("data-num") || "",
      role: el.value,
    });
    showToast(r.message || r.error || "Ruolo aggiornato.", r.ok ? "success" : "error");
    await reloadAll(true);
    return;
  }
  if (el.id === "cfgInteractiveModel") {
    const m = String(el.value || "").trim();
    if (!m) return;
    const r = await callCfgTool("bo_app_cfg_save_watcher", { interactive_model: m });
    showToast(r.ok ? "Modello per nuove chat aggiornato." : (r.error || "Errore"), r.ok ? "success" : "error");
    await reloadAll(true);
    return;
  }
  if (el.getAttribute("data-pro-field") === "1") {
    state.proDirty = true;
    const badge = document.getElementById("proDirtyBadge");
    if (badge) badge.style.display = "inline-flex";
    return;
  }
  if (el.getAttribute("data-action") === "comm-style-change") {
    const previewEl = document.getElementById("profCommPreview");
    if (previewEl) {
      previewEl.textContent = computeCommPreview(
        document.getElementById("profCommRegister")?.value || "default",
        document.getElementById("profCommTitle")?.value || ""
      );
    }
    return;
  }
  if (el.getAttribute("data-action") === "email-preset-change") {
    const p = EMAIL_PRESETS[el.value];
    if (p) {
      const setV = (id, v) => { const n = document.getElementById(id); if (n) n.value = v; };
      setV("emTipo", p.tipo);
      setV("emImapHost", p.imap_host);
      setV("emImapPort", p.imap_port);
      setV("emSmtpHost", p.smtp_host);
      setV("emSmtpPort", p.smtp_port);
      setV("emDraftsFolder", p.drafts_folder);
      const lbl = document.getElementById("emDefaultLbl");
      if (lbl) lbl.textContent = p.tipo === "pec" ? "Imposta come PEC predefinita" : "Imposta come casella predefinita";
    }
    return;
  }
  if (el.getAttribute("data-action") === "email-tipo-change") {
    const lbl = document.getElementById("emDefaultLbl");
    if (lbl) lbl.textContent = el.value === "pec" ? "Imposta come PEC predefinita" : "Imposta come casella predefinita";
    return;
  }
  if (el.getAttribute("data-action") === "pro-preset-change") {
    const setSw = (id, v) => {
      const n = document.getElementById(id);
      if (!n) return;
      if (n.getAttribute("role") === "switch") {
        n.setAttribute("aria-checked", String(Boolean(v)));
        n.classList.toggle("on", Boolean(v));
      } else {
        n.checked = Boolean(v);
      }
    };
    const p = el.value;
    if (p === "silent") {
      setSw("proSchedOn", false); setSw("proDndOn", false); setSw("proPrepOn", false);
      setSw("proConflictOn", false); setSw("proAiTagOn", false); setSw("proDigestOn", false); setSw("proStaleOn", false);
    } else if (p === "essential") {
      setSw("proSchedOn", true); setSw("proDndOn", true); setSw("proPrepOn", false);
      setSw("proConflictOn", true); setSw("proAiTagOn", true); setSw("proDigestOn", false); setSw("proStaleOn", false);
    } else if (p === "assistant") {
      setSw("proSchedOn", true); setSw("proDndOn", true); setSw("proPrepOn", true);
      setSw("proConflictOn", true); setSw("proAiTagOn", true); setSw("proDigestOn", false); setSw("proStaleOn", false);
    } else if (p === "full") {
      setSw("proSchedOn", true); setSw("proDndOn", true); setSw("proPrepOn", true);
      setSw("proConflictOn", true); setSw("proAiTagOn", true); setSw("proDigestOn", true); setSw("proStaleOn", true); setSw("proStaleDraft", true);
    }
    state.proDirty = true;
    const badge = document.getElementById("proDirtyBadge");
    if (badge) badge.style.display = "inline-flex";
  }
});

document.addEventListener("input", (ev) => {
  const el = ev.target;
  if (el && el.getAttribute && el.getAttribute("data-action") === "comm-style-change") {
    const previewEl = document.getElementById("profCommPreview");
    if (previewEl) {
      previewEl.textContent = computeCommPreview(
        document.getElementById("profCommRegister")?.value || "default",
        document.getElementById("profCommTitle")?.value || ""
      );
    }
  }
});

// ============================================================================
// Bootstrap MCP App (handlers registrati PRIMA di connect)
// ============================================================================
app.ontoolinput = ({ arguments: args }) => {
  const allSec = [...SECTIONS, ...MAINTAINER_SECTIONS];
  if (args && typeof args.section === "string" && allSec.some((s) => s.id === args.section)) {
    state.activeSection = args.section;
  }
  state.loading = true;
  render();
};

app.ontoolresult = (result) => {
  const sc = result?.structuredContent;
  if (sc && typeof sc === "object") {
    const allowedSec = getVisibleSections(sc);
    if (typeof sc.initialSection === "string" && allowedSec.some((s) => s.id === sc.initialSection)) {
      state.activeSection = sc.initialSection;
    } else if (!allowedSec.some((s) => s.id === state.activeSection)) {
      state.activeSection = "general";
    }
    state.data = sc;
    state.error = "";
    state.loading = false;
    render();
  }
};

app.onhostcontextchanged = (ctx) => {
  applyHostContext(ctx);
};

async function init() {
  render();
  await app.connect();
  applyHostContext(app.getHostContext());
  if (!state.data) {
    await reloadAll(true);
  }
}

init();
