#!/usr/bin/env node
/**
 * mcp-server.mjs
 * --------------
 * Server MCP (Model Context Protocol) 100% zero-dipendenze su Node.js v20+ ESM
 * per il plugin opzionale `preventivi-auto` ("Preventivi Automatici",
 * `ui://preventivi-auto/preventivi.html`).
 *
 * Trasporto: JSON-RPC 2.0 newline-delimited UTF-8 su stdin/stdout.
 * Regola ferrea: MAI scrivere log su stdout (solo process.stderr).
 */

import fs from 'node:fs';
import http from 'node:http';
import os from 'node:os';
import path from 'node:path';
import { spawn, execFile } from 'node:child_process';
import { fileURLToPath } from 'node:url';

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const PLUGIN_ROOT = path.resolve(__dirname, '..');
const PREVENTIVI_HTML_PATH = path.join(PLUGIN_ROOT, 'dist', 'preventivi.html');
const BRIDGE_PY_PATH = path.join(__dirname, 'preventivi_bridge.py');

const RESOURCE_URI = 'ui://preventivi-auto/preventivi.html';
const RESOURCE_MIME = 'text/html;profile=mcp-app';
const SERVER_INFO = { name: 'preventivi-auto', version: '1.2.2' };
const DEFAULT_PROTOCOL_VERSION = '2025-06-18';
const MAX_PAYLOAD_BYTES = 180 * 1024;

function logErr(...parts) {
  process.stderr.write(`[preventivi-auto] ${parts.join(' ')}\n`);
}

function sendJsonRpc(message) {
  process.stdout.write(`${JSON.stringify(message)}\n`);
}

function sendResult(id, result) {
  sendJsonRpc({ jsonrpc: '2.0', id, result });
}

function sendError(id, code, message, data) {
  const err = { code, message };
  if (data !== undefined) err.data = data;
  sendJsonRpc({ jsonrpc: '2.0', id, error: err });
}

// -----------------------------------------------------------------------------
// Definizione dei tool MCP (1 model+app + 14 app-only con prefisso bo_app_prev_*)
// -----------------------------------------------------------------------------
const TOOLS = [
  {
    name: 'bo_open_preventivi',
    description:
      'Apre Preventivi Automatici per consultare, modificare, archiviare e confermare le bozze di preventivo, oppure configurare controllo automatico email, listino prezzi, regole commerciali e modelli.',
    inputSchema: {
      type: 'object',
      additionalProperties: false,
      properties: {
        tab: {
          type: 'string',
          enum: ['drafts', 'settings'],
          description: 'Scheda iniziale da aprire (drafts o settings).',
        },
        selected_id: {
          type: 'string',
          description: 'Identificativo del preventivo o della bozza da selezionare all apertura.',
        },
        status_filter: {
          type: 'string',
          description: 'Filtro stato opzionale (all, bozza, chiarimenti, in_attesa, inviato).',
        },
        search: {
          type: 'string',
          description: 'Testo di ricerca iniziale opzionale.',
        },
      },
    },
    _meta: {
      ui: {
        resourceUri: RESOURCE_URI,
        visibility: ['model', 'app'],
      },
      'ui/resourceUri': RESOURCE_URI,
      'com.google.antigravity/ui': {
        entrypoints: [
          { type: 'aux_pane', title: 'Preventivi Automatici' },
          { type: 'global', title: 'Preventivi Automatici' },
        ],
      },
    },
  },
  {
    name: 'bo_app_prev_load',
    description: 'Carica dati e conteggi aggiornati per Preventivi Automatici.',
    inputSchema: {
      type: 'object',
      additionalProperties: false,
      properties: {
        tab: { type: 'string' },
        search: { type: 'string' },
        status_filter: { type: 'string' },
        include_archived: { type: 'boolean' },
        limit: { type: 'number' },
        offset: { type: 'number' },
        detail_id: { type: 'string' },
      },
    },
    _meta: { ui: { visibility: ['app'] } },
  },
  {
    name: 'bo_app_prev_save',
    description: 'Salva le modifiche apportate a una bozza email o a un preventivo.',
    inputSchema: {
      type: 'object',
      additionalProperties: false,
      required: ['id', 'kind'],
      properties: {
        id: { type: 'string' },
        kind: { type: 'string', enum: ['preventivo', 'email'] },
        numero: { type: 'string' },
        eml_path: { type: 'string' },
        to: { type: 'string' },
        cc: { type: 'string' },
        subject: { type: 'string' },
        body_text: { type: 'string' },
        condizioni_pagamento: { type: 'string' },
        validita_fino: { type: 'string' },
        note_documento: { type: 'string' },
      },
    },
    _meta: { ui: { visibility: ['app'] } },
  },
  {
    name: 'bo_app_prev_save_later',
    description: 'Salva una bozza per dopo e aggiunge un promemoria.',
    inputSchema: {
      type: 'object',
      additionalProperties: false,
      required: ['id', 'kind'],
      properties: {
        id: { type: 'string' },
        kind: { type: 'string', enum: ['preventivo', 'email'] },
        numero: { type: 'string' },
        eml_path: { type: 'string' },
        note: { type: 'string' },
        due: { type: 'string' },
      },
    },
    _meta: { ui: { visibility: ['app'] } },
  },
  {
    name: 'bo_app_prev_send_confirmed',
    description:
      'Invia una bozza di preventivo o email SOLO dopo doppia conferma esplicita dell utente su destinatario e oggetto.',
    inputSchema: {
      type: 'object',
      additionalProperties: false,
      required: [
        'id',
        'kind',
        'confirmed',
        'user_confirmed_dialog',
        'confirm_recipient',
        'confirm_subject',
      ],
      properties: {
        id: { type: 'string' },
        kind: { type: 'string', enum: ['preventivo', 'email'] },
        numero: { type: 'string' },
        eml_path: { type: 'string' },
        confirmed: { type: 'boolean' },
        user_confirmed_dialog: { type: 'boolean' },
        confirm_recipient: { type: 'string' },
        confirm_subject: { type: 'string' },
        account: { type: 'string' },
      },
    },
    _meta: { ui: { visibility: ['app'] } },
  },
  {
    name: 'bo_app_prev_open_document',
    description: 'Apre un documento locale allegato nella Finestra di anteprima in Antigravity.',
    inputSchema: {
      type: 'object',
      additionalProperties: false,
      properties: {
        path: { type: 'string' },
        left: { type: 'string' },
        right: { type: 'string' },
        view: { type: 'string' },
        gsheet: { type: 'string' },
      },
    },
    _meta: { ui: { visibility: ['app'] } },
  },
  {
    name: 'bo_app_prev_archive',
    description: 'Archivia una bozza email o un preventivo spostandolo nell archivio senza perdita irreversibile.',
    inputSchema: {
      type: 'object',
      additionalProperties: false,
      properties: {
        draft_id: { type: 'string' },
        eml_path: { type: 'string' },
        user_root: { type: 'string' },
      },
    },
    _meta: { ui: { visibility: ['app'] } },
  },
  {
    name: 'bo_app_prev_restore',
    description: 'Ripristina una bozza email o un preventivo archiviato riportandolo tra le bozze attive.',
    inputSchema: {
      type: 'object',
      additionalProperties: false,
      properties: {
        draft_id: { type: 'string' },
        eml_path: { type: 'string' },
        user_root: { type: 'string' },
      },
    },
    _meta: { ui: { visibility: ['app'] } },
  },
  {
    name: 'bo_app_prev_delete',
    description: 'Elimina definitivamente una bozza SOLO dopo conferma esplicita dell utente.',
    inputSchema: {
      type: 'object',
      additionalProperties: false,
      required: ['confirmed', 'user_confirmed_dialog'],
      properties: {
        draft_id: { type: 'string' },
        eml_path: { type: 'string' },
        confirmed: { type: 'boolean' },
        user_confirmed_dialog: { type: 'boolean' },
        user_root: { type: 'string' },
      },
    },
    _meta: { ui: { visibility: ['app'] } },
  },
  {
    name: 'bo_app_prev_load_settings',
    description: 'Carica le impostazioni di Preventivi Automatici (controllo automatico email, listino prezzi, regole commerciali e modelli di testo).',
    inputSchema: {
      type: 'object',
      additionalProperties: false,
      properties: {
        user_root: { type: 'string' },
      },
    },
    _meta: { ui: { visibility: ['app'] } },
  },
  {
    name: 'bo_app_prev_save_watcher',
    description: 'Salva le impostazioni del controllo automatico email per le richieste di preventivo.',
    inputSchema: {
      type: 'object',
      additionalProperties: false,
      properties: {
        enabled: { type: 'boolean' },
        action: { type: 'string', enum: ['notify_and_wakeup', 'notify_only'] },
        keywords: {
          oneOf: [
            { type: 'array', items: { type: 'string' } },
            { type: 'string' },
          ],
        },
        email_account: { type: 'string' },
        user_root: { type: 'string' },
      },
    },
    _meta: { ui: { visibility: ['app'] } },
  },
  {
    name: 'bo_app_prev_save_config',
    description: 'Salva le regole commerciali e le impostazioni del documento Pro-Forma.',
    inputSchema: {
      type: 'object',
      additionalProperties: false,
      properties: {
        brand_title: { type: 'string' },
        brand_subtitle: { type: 'string' },
        prefisso_numero: { type: 'string' },
        validita_giorni: { type: 'number' },
        sconto_max_autonomo_pct: { type: 'number' },
        aliquota_iva_default: { type: 'number' },
        regime_fiscale_override: { type: 'string' },
        bollo_forfettario_attivo: { type: 'boolean' },
        pagamento_nuovo_cliente: { type: 'string' },
        pagamento_cliente_storico: { type: 'string' },
        pagamento_insoluto: { type: 'string' },
        followup_giorni_default: { type: 'number' },
        duplicate_window_days: { type: 'number' },
        default_email_account: { type: 'string' },
        asset_listini: { type: 'array', items: { type: 'string' } },
        asset_esempi_preventivi: { type: 'array', items: { type: 'string' } },
        usa_storico_email_inviate: { type: 'boolean' },
        istruzioni_ai: { type: 'string' },
        firma_email: { type: 'string' },
        stile_appreso: { type: 'string' },
        user_root: { type: 'string' },
      },
    },
    _meta: { ui: { visibility: ['app'] } },
  },
  {
    name: 'bo_app_prev_save_catalog_item',
    description: 'Aggiunge o modifica una voce del listino prezzi.',
    inputSchema: {
      type: 'object',
      additionalProperties: false,
      required: ['nome', 'prezzo_unitario'],
      properties: {
        id: { type: 'string' },
        codice: { type: 'string' },
        nome: { type: 'string' },
        categoria: { type: 'string' },
        descrizione: { type: 'string' },
        unita_misura: { type: 'string' },
        prezzo_unitario: { type: 'number' },
        aliquota_iva: { type: 'number' },
        natura_iva: { type: 'string' },
        note: { type: 'string' },
        attivo: { type: 'boolean' },
        user_root: { type: 'string' },
      },
    },
    _meta: { ui: { visibility: ['app'] } },
  },
  {
    name: 'bo_app_prev_delete_catalog_item',
    description: 'Elimina una voce dal listino prezzi.',
    inputSchema: {
      type: 'object',
      additionalProperties: false,
      required: ['id'],
      properties: {
        id: { type: 'string' },
        user_root: { type: 'string' },
      },
    },
    _meta: { ui: { visibility: ['app'] } },
  },
  {
    name: 'bo_app_prev_save_template',
    description: 'Salva un modello di testo, firma o clausola.',
    inputSchema: {
      type: 'object',
      additionalProperties: false,
      required: ['corpo'],
      properties: {
        id: { type: 'string' },
        chiave: { type: 'string' },
        titolo: { type: 'string' },
        oggetto: { type: 'string' },
        corpo: { type: 'string' },
        attivo: { type: 'boolean' },
        user_root: { type: 'string' },
      },
    },
    _meta: { ui: { visibility: ['app'] } },
  },
  {
    name: 'bo_app_prev_browse_asset',
    description: 'Apre la finestra nativa di Windows per scegliere file o cartelle (listini o esempi di preventivi).',
    inputSchema: {
      type: 'object',
      additionalProperties: false,
      properties: {
        mode: { type: 'string', enum: ['file', 'folder'] },
        purpose: { type: 'string', enum: ['listino', 'esempi'] },
        initial_dir: { type: 'string' },
        user_root: { type: 'string' },
      },
    },
    _meta: { ui: { visibility: ['app'] } },
  },
  {
    name: 'bo_app_prev_list_workspace_assets',
    description: 'Elenca rapidamente file e cartelle disponibili nella cartella documenti di lavoro.',
    inputSchema: {
      type: 'object',
      additionalProperties: false,
      properties: {
        user_root: { type: 'string' },
      },
    },
    _meta: { ui: { visibility: ['app'] } },
  },
];

// -----------------------------------------------------------------------------
// Esecuzione bridge Python
// -----------------------------------------------------------------------------
let _cachedPythonCmd = null;

function isRealWindowsPython(candidatePath) {
  if (!candidatePath) return false;
  const norm = String(candidatePath).replace(/\//g, '\\').toLowerCase();
  if (norm.includes('\\microsoft\\windowsapps')) return false;
  try {
    const st = fs.statSync(candidatePath);
    return st.isFile() && st.size > 0;
  } catch {
    return false;
  }
}

function resolvePythonCommand() {
  if (_cachedPythonCmd) return _cachedPythonCmd;

  const envPy = (process.env.BACKOFFICE_PYTHON || '').trim();
  if (envPy) {
    const looksLikePath = envPy.includes('\\') || envPy.includes('/');
    if (process.platform !== 'win32' || !looksLikePath || isRealWindowsPython(envPy)) {
      _cachedPythonCmd = { bin: envPy, prefix: [] };
      return _cachedPythonCmd;
    }
  }

  if (process.platform === 'win32') {
    const localAppData = process.env.LOCALAPPDATA || path.join(os.homedir(), 'AppData', 'Local');
    const programFiles = process.env.ProgramFiles || 'C:\\Program Files';
    const windir = process.env.WINDIR || 'C:\\Windows';

    for (const ver of ['Python312', 'Python313', 'Python311', 'Python310']) {
      const cands = [
        path.join(localAppData, 'Programs', 'Python', ver, 'python.exe'),
        path.join(programFiles, ver, 'python.exe'),
      ];
      for (const c of cands) {
        if (isRealWindowsPython(c)) {
          _cachedPythonCmd = { bin: c, prefix: [] };
          return _cachedPythonCmd;
        }
      }
    }

    const pathDirs = String(process.env.PATH || '').split(';');
    for (const rawDir of pathDirs) {
      const dir = rawDir.trim().replace(/^"|"$/g, '');
      if (!dir) continue;
      if (dir.replace(/\//g, '\\').toLowerCase().includes('microsoft\\windowsapps')) continue;
      const cand = path.join(dir, 'python.exe');
      if (isRealWindowsPython(cand)) {
        _cachedPythonCmd = { bin: cand, prefix: [] };
        return _cachedPythonCmd;
      }
    }

    const pyLaunchers = [
      path.join(windir, 'py.exe'),
      path.join(localAppData, 'Programs', 'Python', 'Launcher', 'py.exe'),
    ];
    for (const launcher of pyLaunchers) {
      if (isRealWindowsPython(launcher)) {
        _cachedPythonCmd = { bin: launcher, prefix: ['-3'] };
        return _cachedPythonCmd;
      }
    }

    _cachedPythonCmd = { bin: 'python', prefix: [] };
    return _cachedPythonCmd;
  }

  _cachedPythonCmd = { bin: 'python3', prefix: [] };
  return _cachedPythonCmd;
}

function runBridge(action, payload = {}, timeoutMs = 25000, scriptPath = BRIDGE_PY_PATH) {
  return new Promise((resolve) => {
    const { bin, prefix } = resolvePythonCommand();
    const args = [...prefix, '-u', scriptPath, action, '--stdin'];
    const env = {
      ...process.env,
      PYTHONUTF8: '1',
      PYTHONIOENCODING: 'utf-8',
    };

    let settled = false;
    const finish = (obj) => {
      if (!settled) {
        settled = true;
        resolve(obj);
      }
    };

    let child;
    try {
      child = spawn(bin, args, {
        stdio: ['pipe', 'pipe', 'pipe'],
        windowsHide: true,
        env,
      });
    } catch (err) {
      return finish({ ok: false, error: `Impossibile avviare il modulo operativo: ${err.message}` });
    }

    let stdout = '';
    let stderr = '';
    const timer = setTimeout(() => {
      try {
        child.kill('SIGKILL');
      } catch {
        // ignore
      }
      finish({ ok: false, error: 'Operazione interrotta per superamento del tempo limite.' });
    }, timeoutMs);

    child.stdout.on('data', (chunk) => {
      stdout += chunk.toString('utf8');
    });
    child.stderr.on('data', (chunk) => {
      stderr += chunk.toString('utf8');
    });

    child.on('error', (err) => {
      clearTimeout(timer);
      logErr(`Bridge spawn error (${action}):`, err.message);
      finish({ ok: false, error: 'Servizio operativo locale non disponibile.' });
    });

    child.on('close', (code) => {
      clearTimeout(timer);
      if (stderr.trim()) {
        logErr(`Bridge stderr (${action}):`, stderr.trim().slice(0, 400));
      }
      const trimmed = stdout.trim();
      if (!trimmed) {
        return finish({
          ok: false,
          error: code === 0 ? 'Risposta vuota dal modulo operativo.' : 'Errore durante elaborazione dati.',
        });
      }
      try {
        return finish(JSON.parse(trimmed));
      } catch {
        const lines = trimmed.split(/\r?\n/).filter(Boolean);
        for (let i = lines.length - 1; i >= 0; i -= 1) {
          try {
            return finish(JSON.parse(lines[i]));
          } catch {
            // continue
          }
        }
        return finish({ ok: false, error: 'Formato risposta non valido dal modulo operativo.' });
      }
    });

    try {
      child.stdin.write(JSON.stringify(payload || {}));
      child.stdin.end();
    } catch {
      // ignore
    }
  });
}

// -----------------------------------------------------------------------------
// Apertura documenti nella Finestra di anteprima (:3016)
// -----------------------------------------------------------------------------
function encodeFileQueryPath(rawPath) {
  const normalized = String(rawPath || '').trim().replace(/\\/g, '/');
  return encodeURI(normalized)
    .replace(/\?/g, '%3F')
    .replace(/#/g, '%23')
    .replace(/&/g, '%26')
    .replace(/\+/g, '%2B');
}

function buildPreviewRelUrl({ path: singlePath, left, right, view, gsheet }) {
  if (gsheet && String(gsheet).trim()) {
    return `/?gsheet=${encodeURIComponent(String(gsheet).trim())}`;
  }
  if (left && right) {
    return `/?left=${encodeFileQueryPath(left)}&right=${encodeFileQueryPath(right)}`;
  }
  if (singlePath) {
    const base = `/?file=${encodeFileQueryPath(singlePath)}`;
    if (view && String(view).trim()) {
      return `${base}&view=${encodeURIComponent(String(view).trim())}`;
    }
    return base;
  }
  return '/';
}

function buildPreviewUrl(params) {
  return `http://127.0.0.1:3016${buildPreviewRelUrl(params)}`;
}

function buildSidecarUrl(relUrl) {
  const normalizedRel = typeof relUrl === 'string' && relUrl.startsWith('/') ? relUrl : '/';
  return `sidecar://backoffice-suite/docx_preview${normalizedRel}`;
}

function isMissingAbsoluteLocalFile(rawPath) {
  if (!rawPath || !path.isAbsolute(rawPath)) return false;
  try {
    return !fs.existsSync(path.resolve(rawPath));
  } catch {
    return true;
  }
}

function httpRequestLocal({ method, reqPath, body = null, timeoutMs = 2500 }) {
  return new Promise((resolve) => {
    let done = false;
    const finish = (res) => {
      if (!done) {
        done = true;
        resolve(res);
      }
    };
    const bodyBuf = body !== null ? Buffer.from(body, 'utf8') : null;
    const headers = {};
    if (bodyBuf !== null) {
      headers['Content-Type'] = 'application/json; charset=utf-8';
      headers['Content-Length'] = bodyBuf.length;
    }
    const req = http.request(
      { hostname: '127.0.0.1', port: 3016, path: reqPath, method, headers, timeout: timeoutMs },
      (res) => {
        let data = '';
        res.setEncoding('utf8');
        res.on('data', (chunk) => {
          if (data.length < 32768) data += chunk;
        });
        res.on('end', () => {
          finish({ ok: res.statusCode >= 200 && res.statusCode < 300, status: res.statusCode, body: data });
        });
      }
    );
    req.on('timeout', () => {
      req.destroy();
      finish({ ok: false, status: 0, body: '', timeout: true });
    });
    req.on('error', () => finish({ ok: false, status: 0, body: '' }));
    if (bodyBuf !== null) req.write(bodyBuf);
    req.end();
  });
}

function triggerPreviewTaskStart() {
  return new Promise((resolve) => {
    if (process.platform !== 'win32') return resolve(false);
    execFile('schtasks', ['/run', '/tn', 'AntigravityWordServer'], { windowsHide: true, timeout: 2000 }, (err) =>
      resolve(!err)
    );
  });
}

function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

async function handleOpenDocument(args) {
  const singlePath = typeof args.path === 'string' ? args.path.trim() : '';
  const left = typeof args.left === 'string' ? args.left.trim() : '';
  const right = typeof args.right === 'string' ? args.right.trim() : '';
  const view = typeof args.view === 'string' ? args.view.trim() : '';
  const gsheet = typeof args.gsheet === 'string' ? args.gsheet.trim() : '';
  const isSplitView = Boolean(!gsheet && left && right);

  if (!gsheet) {
    if (isSplitView && (isMissingAbsoluteLocalFile(left) || isMissingAbsoluteLocalFile(right))) {
      const missingRes = { ok: false, navigated: false, offline: false, error: 'File non trovato su disco.', message: 'Il documento richiesto non è stato trovato.' };
      return { isError: true, content: [{ type: 'text', text: JSON.stringify(missingRes) }], structuredContent: missingRes };
    }
    if (!isSplitView && singlePath && isMissingAbsoluteLocalFile(singlePath)) {
      const missingRes = { ok: false, navigated: false, offline: false, error: 'File non trovato su disco.', message: 'Il documento richiesto non è stato trovato.' };
      return { isError: true, content: [{ type: 'text', text: JSON.stringify(missingRes) }], structuredContent: missingRes };
    }
  }

  const fallbackRelUrl = buildPreviewRelUrl({ path: singlePath, left, right, view, gsheet });
  const fallbackUrl = buildPreviewUrl({ path: singlePath, left, right, view, gsheet });
  const fallbackSidecarUrl = buildSidecarUrl(fallbackRelUrl);
  const deadline = Date.now() + 5000;

  let probe = await httpRequestLocal({ method: 'GET', reqPath: '/api/list-docs', timeoutMs: 2500 });
  let online = probe.ok && probe.body.trim().length > 0;
  if (!online && Date.now() + 1800 < deadline) {
    await triggerPreviewTaskStart();
    await sleep(1500);
    probe = await httpRequestLocal({ method: 'GET', reqPath: '/api/list-docs', timeoutMs: Math.max(500, Math.min(2500, deadline - Date.now())) });
    online = probe.ok && probe.body.trim().length > 0;
  }

  if (!online) {
    const res = {
      ok: false,
      url: fallbackUrl,
      sidecarUrl: fallbackSidecarUrl,
      navigated: false,
      offline: true,
      message: 'La Finestra di anteprima in Antigravity non è al momento disponibile. Riprova tra qualche secondo.',
    };
    return { isError: false, content: [{ type: 'text', text: JSON.stringify(res) }], structuredContent: res };
  }

  let navPayloadObj = null;
  if (gsheet) navPayloadObj = { gsheet, persistPending: true, alwaysKeepPendingMs: 30000 };
  else if (isSplitView) navPayloadObj = { left, right, persistPending: true, alwaysKeepPendingMs: 30000 };
  else if (singlePath) navPayloadObj = { path: singlePath, ...(view ? { view } : {}), persistPending: true, alwaysKeepPendingMs: 30000 };

  let navRes = null;
  let navJson = null;
  if (navPayloadObj) {
    navRes = await httpRequestLocal({
      method: 'POST',
      reqPath: '/api/navigate',
      body: JSON.stringify(navPayloadObj),
      timeoutMs: Math.max(800, Math.min(2500, deadline - Date.now())),
    });
    if (navRes.body && navRes.body.trim()) {
      try { navJson = JSON.parse(navRes.body); } catch { navJson = null; }
    }
    if (!navRes.ok) {
      const isLegacyFallback = navRes.status === 400 && (isSplitView || Boolean(view));
      if (!isLegacyFallback) {
        const errRes = {
          ok: false,
          navigated: false,
          offline: false,
          status: navRes.status,
          error: (navJson && typeof navJson.error === 'string' && navJson.error.trim()) || "Documento non trovabile nell'anteprima.",
          message: 'Non è stato possibile aprire il documento richiesto.',
        };
        return { isError: true, content: [{ type: 'text', text: JSON.stringify(errRes) }], structuredContent: errRes };
      }
      navJson = null;
    }
  }

  const navOk = Boolean(navRes && navRes.ok);
  const rawLive = navOk ? Number(navJson?.clients ?? 0) : 0;
  const liveClients = Number.isFinite(rawLive) && rawLive > 0 ? rawLive : 0;
  const rawTotal = navOk ? Number(navJson?.totalSseClients ?? liveClients) : 0;
  const totalSseClients = Number.isFinite(rawTotal) && rawTotal >= 0 ? rawTotal : liveClients;
  const navigated = Boolean(navOk && liveClients > 0);
  const loadedInBackgroundTab = Boolean(navOk && liveClients === 0 && totalSseClients > 0);
  const pending = Boolean(navOk && !navigated);

  let resolvedRelUrl = navOk && typeof navJson?.url === 'string' && navJson.url.startsWith('/') ? navJson.url : fallbackRelUrl;
  if (view && !/[?&]view=/i.test(resolvedRelUrl)) {
    resolvedRelUrl = `${resolvedRelUrl}${resolvedRelUrl.includes('?') ? '&' : '?'}view=${encodeURIComponent(view)}`;
  }

  const result = {
    ok: true,
    url: `http://127.0.0.1:3016${resolvedRelUrl}`,
    sidecarUrl: buildSidecarUrl(resolvedRelUrl),
    navigated,
    loadedInBackgroundTab,
    pending,
    clients: liveClients,
    totalSseClients,
    offline: false,
    message: navigated
      ? 'Documento aggiornato nella Finestra di anteprima in Antigravity.'
      : loadedInBackgroundTab
        ? 'Documento pronto nella scheda Back-Office Document Suite.'
        : "Documento pronto per l'apertura.",
  };
  return { isError: false, content: [{ type: 'text', text: JSON.stringify(result) }], structuredContent: result };
}

// -----------------------------------------------------------------------------
// Compattazione payload (< 200 KB) e riepiloghi Zero-Tech
// -----------------------------------------------------------------------------
function ensureCompactPayload(payload) {
  let raw = JSON.stringify(payload);
  if (Buffer.byteLength(raw, 'utf8') <= MAX_PAYLOAD_BYTES) return payload;
  const cloned = JSON.parse(raw);
  if (Array.isArray(cloned.drafts)) {
    cloned.drafts = cloned.drafts.slice(0, 25).map((d) => ({
      ...d,
      righe: Array.isArray(d.righe) ? d.righe.slice(0, 5) : [],
      bodyPreview: typeof d.bodyPreview === 'string' ? d.bodyPreview.slice(0, 140) : '',
    }));
  }
  if (Array.isArray(cloned.archived_drafts)) {
    cloned.archived_drafts = cloned.archived_drafts.slice(0, 25).map((d) => ({
      ...d,
      righe: Array.isArray(d.righe) ? d.righe.slice(0, 5) : [],
      bodyPreview: typeof d.bodyPreview === 'string' ? d.bodyPreview.slice(0, 140) : '',
    }));
  }
  if (cloned.selectedDetail && typeof cloned.selectedDetail.bodyText === 'string' && cloned.selectedDetail.bodyText.length > 16000) {
    cloned.selectedDetail.bodyText = `${cloned.selectedDetail.bodyText.slice(0, 16000)}…`;
  }
  if (cloned.detail && typeof cloned.detail.bodyText === 'string' && cloned.detail.bodyText.length > 16000) {
    cloned.detail.bodyText = `${cloned.detail.bodyText.slice(0, 16000)}…`;
  }
  return cloned;
}

function buildSummaryText(structured) {
  const c = structured.counts || { drafts: 0 };
  const n = Number(c.drafts || 0);
  return n === 1
    ? 'Preventivi Automatici aperto: 1 bozza di preventivo/email da gestire.'
    : `Preventivi Automatici aperto: ${n} bozze di preventivo/email da gestire.`;
}

// -----------------------------------------------------------------------------
// Dispatcher tools/call
// -----------------------------------------------------------------------------
async function handleToolCall(name, rawArgs) {
  const args = rawArgs && typeof rawArgs === 'object' ? rawArgs : {};

  if (name === 'bo_app_prev_open_document') {
    return handleOpenDocument(args);
  }

  if (name === 'bo_open_preventivi') {
    const res = await runBridge('open_desk', { ...args, tab: 'drafts' }, 25000);
    if (!res.ok) {
      return {
        isError: true,
        content: [{ type: 'text', text: res.error || 'Impossibile aprire Preventivi Automatici.' }],
      };
    }
    const initialTab = args.tab === 'settings' ? 'settings' : 'drafts';
    const structured = ensureCompactPayload({
      viewMode: 'desk',
      tab: initialTab,
      selected_id: res.selected_id ?? null,
      counts: { drafts: res.counts?.drafts ?? (Array.isArray(res.drafts) ? res.drafts.length : 0) },
      drafts: Array.isArray(res.drafts) ? res.drafts : [],
      archived_drafts: Array.isArray(res.archived_drafts) ? res.archived_drafts : [],
      selectedDetail: res.selectedDetail ?? null,
    });
    return {
      isError: false,
      content: [{ type: 'text', text: buildSummaryText(structured) }],
      structuredContent: structured,
    };
  }

  if (name === 'bo_app_prev_load') {
    const res = await runBridge('load_desk', { ...args, tab: 'drafts' }, 25000);
    if (!res.ok) {
      return { isError: true, content: [{ type: 'text', text: JSON.stringify(res) }], structuredContent: res };
    }
    const compact = ensureCompactPayload(res);
    return { isError: false, content: [{ type: 'text', text: JSON.stringify(compact) }], structuredContent: compact };
  }

  if (name === 'bo_app_prev_save') {
    const res = await runBridge('save_draft', args, 25000);
    return { isError: !res.ok, content: [{ type: 'text', text: JSON.stringify(res) }], structuredContent: res };
  }

  if (name === 'bo_app_prev_save_later') {
    const res = await runBridge('save_later', args, 40000);
    return { isError: !res.ok, content: [{ type: 'text', text: JSON.stringify(res) }], structuredContent: res };
  }

  if (name === 'bo_app_prev_send_confirmed') {
    if (args.confirmed !== true || args.user_confirmed_dialog !== true) {
      const blocked = {
        ok: false,
        blocked: true,
        error: 'Invio bloccato: è richiesta la conferma esplicita dell utente nella finestra di dialogo.',
      };
      return { isError: true, content: [{ type: 'text', text: JSON.stringify(blocked) }], structuredContent: blocked };
    }
    const rec = typeof args.confirm_recipient === 'string' ? args.confirm_recipient.trim() : '';
    const sub = typeof args.confirm_subject === 'string' ? args.confirm_subject.trim() : '';
    if (!rec || !sub) {
      const blocked = {
        ok: false,
        blocked: true,
        error: 'Invio bloccato: destinatario e oggetto di conferma sono obbligatori.',
      };
      return { isError: true, content: [{ type: 'text', text: JSON.stringify(blocked) }], structuredContent: blocked };
    }
    const res = await runBridge('send_confirmed', args, 40000);
    return { isError: !res.ok, content: [{ type: 'text', text: JSON.stringify(res) }], structuredContent: res };
  }

  if (name === 'bo_app_prev_archive') {
    const res = await runBridge('archive_draft', args, 25000);
    if (res && res.ok && res.desk && typeof res.desk === 'object') {
      res.desk = ensureCompactPayload(res.desk);
    }
    return { isError: !res.ok, content: [{ type: 'text', text: JSON.stringify(res) }], structuredContent: res };
  }

  if (name === 'bo_app_prev_restore') {
    const res = await runBridge('restore_draft', args, 25000);
    if (res && res.ok && res.desk && typeof res.desk === 'object') {
      res.desk = ensureCompactPayload(res.desk);
    }
    return { isError: !res.ok, content: [{ type: 'text', text: JSON.stringify(res) }], structuredContent: res };
  }

  if (name === 'bo_app_prev_delete') {
    if (args.confirmed !== true || args.user_confirmed_dialog !== true) {
      const blocked = {
        ok: false,
        blocked: true,
        error: 'Conferma esplicita richiesta per eliminare definitivamente la bozza.',
      };
      return { isError: true, content: [{ type: 'text', text: JSON.stringify(blocked) }], structuredContent: blocked };
    }
    const res = await runBridge('delete_draft', args, 25000);
    if (res && res.ok && res.desk && typeof res.desk === 'object') {
      res.desk = ensureCompactPayload(res.desk);
    }
    return { isError: !res.ok, content: [{ type: 'text', text: JSON.stringify(res) }], structuredContent: res };
  }

  if (name === 'bo_app_prev_load_settings') {
    const res = await runBridge('load_settings', args, 20000);
    return { isError: !res.ok, content: [{ type: 'text', text: JSON.stringify(res) }], structuredContent: res };
  }

  if (name === 'bo_app_prev_save_watcher') {
    const res = await runBridge('save_watcher_settings', args, 20000);
    return { isError: !res.ok, content: [{ type: 'text', text: JSON.stringify(res) }], structuredContent: res };
  }

  if (name === 'bo_app_prev_save_config') {
    const res = await runBridge('save_preventivi_config', args, 20000);
    return { isError: !res.ok, content: [{ type: 'text', text: JSON.stringify(res) }], structuredContent: res };
  }

  if (name === 'bo_app_prev_save_catalog_item') {
    const res = await runBridge('save_catalog_item', args, 20000);
    return { isError: !res.ok, content: [{ type: 'text', text: JSON.stringify(res) }], structuredContent: res };
  }

  if (name === 'bo_app_prev_delete_catalog_item') {
    const res = await runBridge('delete_catalog_item', args, 20000);
    return { isError: !res.ok, content: [{ type: 'text', text: JSON.stringify(res) }], structuredContent: res };
  }

  if (name === 'bo_app_prev_save_template') {
    const res = await runBridge('save_template', args, 20000);
    return { isError: !res.ok, content: [{ type: 'text', text: JSON.stringify(res) }], structuredContent: res };
  }

  if (name === 'bo_app_prev_browse_asset') {
    const res = await runBridge('browse_asset', args, 130000);
    return { isError: !res.ok, content: [{ type: 'text', text: JSON.stringify(res) }], structuredContent: res };
  }

  if (name === 'bo_app_prev_list_workspace_assets') {
    const res = await runBridge('list_workspace_assets', args, 15000);
    return { isError: !res.ok, content: [{ type: 'text', text: JSON.stringify(res) }], structuredContent: res };
  }

  return null;
}

// -----------------------------------------------------------------------------
// Router JSON-RPC 2.0
// -----------------------------------------------------------------------------
async function handleMessage(msg) {
  if (!msg || typeof msg !== 'object') return;
  const hasId = Object.prototype.hasOwnProperty.call(msg, 'id') && msg.id !== undefined;
  const { id, method, params } = msg;
  if (!hasId || (typeof method === 'string' && method.startsWith('notifications/'))) return;
  if (typeof method !== 'string') {
    sendError(id, -32600, 'Invalid Request');
    return;
  }

  try {
    if (method === 'initialize') {
      const clientVer =
        params && typeof params.protocolVersion === 'string' && params.protocolVersion.trim()
          ? params.protocolVersion.trim()
          : DEFAULT_PROTOCOL_VERSION;
      sendResult(id, {
        protocolVersion: clientVer,
        capabilities: {
          tools: { listChanged: false },
          resources: { subscribe: false, listChanged: false },
        },
        serverInfo: SERVER_INFO,
      });
      return;
    }

    if (method === 'ping') {
      sendResult(id, {});
      return;
    }

    if (method === 'resources/list') {
      sendResult(id, {
        resources: [
          {
            uri: RESOURCE_URI,
            name: 'Preventivi Automatici',
            description: 'Gestione interattiva Preventivi Automatici, revisione bozze e invio sicuro',
            mimeType: RESOURCE_MIME,
            _meta: { ui: { csp: {}, prefersBorder: false } },
          },
        ],
      });
      return;
    }

    if (method === 'resources/read') {
      const uri = params && typeof params.uri === 'string' ? params.uri.trim() : '';
      if (uri !== RESOURCE_URI) {
        sendError(id, -32602, `Risorsa non trovata: ${uri}`);
        return;
      }
      if (!fs.existsSync(PREVENTIVI_HTML_PATH)) {
        sendError(id, -32603, 'Interfaccia Preventivi Automatici non trovata (dist/preventivi.html mancante).');
        return;
      }
      const html = fs.readFileSync(PREVENTIVI_HTML_PATH, 'utf8');
      sendResult(id, {
        contents: [
          {
            uri,
            mimeType: RESOURCE_MIME,
            text: html,
            _meta: { ui: { csp: {}, prefersBorder: false } },
          },
        ],
      });
      return;
    }

    if (method === 'tools/list') {
      sendResult(id, { tools: TOOLS });
      return;
    }

    if (method === 'tools/call') {
      const toolName = params && typeof params.name === 'string' ? params.name.trim() : '';
      const toolArgs = params && typeof params.arguments === 'object' ? params.arguments : {};
      const result = await handleToolCall(toolName, toolArgs);
      if (result === null) {
        sendError(id, -32602, `Tool non riconosciuto: ${toolName}`);
        return;
      }
      sendResult(id, result);
      return;
    }

    sendError(id, -32601, `Method not found: ${method}`);
  } catch (err) {
    logErr(`Errore gestione metodo ${method}:`, err && err.stack ? err.stack : String(err));
    sendError(id, -32603, 'Errore interno del server MCP.');
  }
}

let inputBuffer = '';
let pendingChain = Promise.resolve();

function processLine(line) {
  const trimmed = line.trim();
  if (!trimmed) return;
  let parsed;
  try {
    parsed = JSON.parse(trimmed);
  } catch (err) {
    logErr('JSON parse error:', err.message);
    sendError(null, -32700, 'Parse error');
    return;
  }
  pendingChain = pendingChain
    .then(() => handleMessage(parsed))
    .catch((err) => logErr('Unhandled dispatch error:', err && err.stack ? err.stack : String(err)));
}

process.stdin.setEncoding('utf8');
process.stdin.on('data', (chunk) => {
  inputBuffer += chunk;
  let idx = inputBuffer.indexOf('\n');
  while (idx !== -1) {
    const line = inputBuffer.slice(0, idx);
    inputBuffer = inputBuffer.slice(idx + 1);
    processLine(line);
    idx = inputBuffer.indexOf('\n');
  }
});

process.stdin.on('end', () => {
  if (inputBuffer.trim()) {
    processLine(inputBuffer);
    inputBuffer = '';
  }
  pendingChain.finally(() => process.exit(0));
});

process.stdin.on('error', (err) => logErr('stdin error:', err.message));
process.on('uncaughtException', (err) => logErr('uncaughtException:', err && err.stack ? err.stack : String(err)));
process.on('unhandledRejection', (reason) => logErr('unhandledRejection:', String(reason)));
