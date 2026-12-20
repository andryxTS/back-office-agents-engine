#!/usr/bin/env node
/**
 * mcp-server.mjs
 * --------------
 * Server MCP (Model Context Protocol) zero-dipendenze su Node.js v20+ ESM
 * per il plugin opzionale `scadenze-ordini` ("Scadenze & Ordini",
 * `ui://scadenze-ordini/reconciliation.html`).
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
const REC_HTML_PATH = path.join(PLUGIN_ROOT, 'dist', 'reconciliation.html');
const REC_BRIDGE_PY_PATH = path.join(__dirname, 'reconciliation_bridge.py');

const REC_RESOURCE_URI = 'ui://scadenze-ordini/reconciliation.html';
const RESOURCE_MIME = 'text/html;profile=mcp-app';
const SERVER_INFO = { name: 'scadenze-ordini', version: '1.0.0' };
const DEFAULT_PROTOCOL_VERSION = '2025-06-18';
const MAX_PAYLOAD_BYTES = 180 * 1024;

function logErr(...parts) {
  process.stderr.write(`[scadenze-ordini] ${parts.join(' ')}\n`);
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
// Definizione degli 8 tool MCP (2 model+app + 6 app-only)
// -----------------------------------------------------------------------------
const TOOLS = [
  {
    name: 'bo_reconciliation_card',
    description:
      'Mostra una scheda compatta inline con il riepilogo immediato di riconciliazione, scadenze, falsi insoluti e saldo di cassa.',
    inputSchema: {
      type: 'object',
      additionalProperties: false,
      properties: {
        source: {
          type: 'string',
          description: 'Archivio da analizzare (es. locale_excel o cloud_gsheets_xml; default: auto).',
        },
        phase: {
          type: 'number',
          enum: [1, 2, 3],
          description: 'Fase progressiva opzionale (1, 2 o 3).',
        },
        date: {
          type: 'string',
          description: 'Data di riferimento opzionale in formato YYYY-MM-DD.',
        },
      },
    },
    _meta: {
      ui: {
        resourceUri: REC_RESOURCE_URI,
        visibility: ['model', 'app'],
      },
      'ui/resourceUri': REC_RESOURCE_URI,
    },
  },
  {
    name: 'bo_open_reconciliation',
    description:
      'Apre Scadenze & Ordini per controllare anomalie, fatture clienti e fornitori, cassa a 7/15/30 giorni, bozze e pagamenti SEPA.',
    inputSchema: {
      type: 'object',
      additionalProperties: false,
      properties: {
        tab: {
          type: 'string',
          enum: ['anomalies', 'entries', 'cashflow', 'actions'],
          description: 'Sezione iniziale da aprire (default: anomalies).',
        },
        source: {
          type: 'string',
          description: 'Archivio da aprire (es. locale_excel o cloud_gsheets_xml; default: auto).',
        },
        phase: {
          type: 'number',
          enum: [1, 2, 3],
          description: 'Fase progressiva opzionale (1, 2 o 3).',
        },
        filter: {
          type: 'string',
          description: 'Filtro iniziale opzionale sulla lista movimenti.',
        },
        selected_id: {
          type: 'string',
          description: 'Identificativo opzionale di una voce da evidenziare all apertura.',
        },
        date: {
          type: 'string',
          description: 'Data di riferimento opzionale in formato YYYY-MM-DD.',
        },
      },
    },
    _meta: {
      ui: {
        resourceUri: REC_RESOURCE_URI,
        visibility: ['model', 'app'],
      },
      'ui/resourceUri': REC_RESOURCE_URI,
      'com.google.antigravity/ui': {
        entrypoints: [
          { type: 'aux_pane', title: 'Scadenze & Ordini' },
          { type: 'global', title: 'Scadenze & Ordini' },
        ],
      },
    },
  },
  {
    name: 'bo_app_rec_load',
    description: 'Carica dati aggiornati di riconciliazione, anomalie, scadenze e previsione di cassa.',
    inputSchema: {
      type: 'object',
      additionalProperties: false,
      properties: {
        source: { type: 'string' },
        phase: { type: 'number', enum: [1, 2, 3] },
        date: { type: 'string' },
      },
    },
    _meta: {
      ui: { visibility: ['app'] },
    },
  },
  {
    name: 'bo_app_rec_open_doc',
    description: 'Apre un documento, foglio online o confronto affiancato nella Finestra di anteprima in Antigravity.',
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
    _meta: {
      ui: { visibility: ['app'] },
    },
  },
  {
    name: 'bo_app_rec_generate_drafts',
    description: 'Predispone le bozze email e PEC di sollecito o contestazione senza inviarle.',
    inputSchema: {
      type: 'object',
      additionalProperties: false,
      properties: {
        source: { type: 'string' },
        phase: { type: 'number', enum: [1, 2, 3] },
        date: { type: 'string' },
      },
    },
    _meta: {
      ui: { visibility: ['app'] },
    },
  },
  {
    name: 'bo_app_rec_generate_sepa',
    description: 'Genera la distinta bonifici SEPA per le sole fatture fornitori approvate.',
    inputSchema: {
      type: 'object',
      additionalProperties: false,
      properties: {
        source: { type: 'string' },
        phase: { type: 'number', enum: [1, 2, 3] },
        date: { type: 'string' },
      },
    },
    _meta: {
      ui: { visibility: ['app'] },
    },
  },
  {
    name: 'bo_app_rec_writeback',
    description:
      'Aggiorna lo stato di una o più fatture sul registro SOLO dopo doppia conferma esplicita dell utente.',
    inputSchema: {
      type: 'object',
      additionalProperties: false,
      required: ['confirmed', 'user_confirmed_dialog', 'confirm_target'],
      properties: {
        source: { type: 'string' },
        phase: { type: 'number', enum: [1, 2, 3] },
        doc_id: { type: 'string' },
        doc_ids: { type: 'array', items: { type: 'string' } },
        new_status: { type: 'string' },
        confirmed: { type: 'boolean' },
        user_confirmed_dialog: { type: 'boolean' },
        confirm_target: { type: 'string' },
      },
    },
    _meta: {
      ui: { visibility: ['app'] },
    },
  },
  {
    name: 'bo_app_rec_reset_demo',
    description:
      'Ripristina i dati dimostrativi allo stato iniziale SOLO dopo doppia conferma esplicita e frase di sicurezza.',
    inputSchema: {
      type: 'object',
      additionalProperties: false,
      required: ['confirmed', 'user_confirmed_dialog', 'confirm_phrase'],
      properties: {
        source: { type: 'string' },
        skip_gsheet: { type: 'boolean' },
        confirmed: { type: 'boolean' },
        user_confirmed_dialog: { type: 'boolean' },
        confirm_phrase: { type: 'string' },
      },
    },
    _meta: {
      ui: { visibility: ['app'] },
    },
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

function runBridge(action, payload = {}, timeoutMs = 35000) {
  return new Promise((resolve) => {
    const { bin, prefix } = resolvePythonCommand();
    const args = [...prefix, '-u', REC_BRIDGE_PY_PATH, action, '--stdin'];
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
        const parsed = JSON.parse(trimmed);
        return finish(parsed);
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
// Apertura documenti nella Finestra di anteprima (:3016) — timeout rigidi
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
  if (!rawPath || !path.isAbsolute(rawPath)) {
    return false;
  }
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
      {
        hostname: '127.0.0.1',
        port: 3016,
        path: reqPath,
        method,
        headers,
        timeout: timeoutMs,
      },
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
    req.on('error', () => {
      finish({ ok: false, status: 0, body: '' });
    });

    if (bodyBuf !== null) req.write(bodyBuf);
    req.end();
  });
}

function triggerPreviewTaskStart() {
  return new Promise((resolve) => {
    if (process.platform !== 'win32') {
      return resolve(false);
    }
    execFile(
      'schtasks',
      ['/run', '/tn', 'AntigravityWordServer'],
      { windowsHide: true, timeout: 2000 },
      (err) => resolve(!err)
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
    if (isSplitView) {
      if (isMissingAbsoluteLocalFile(left) || isMissingAbsoluteLocalFile(right)) {
        const missingRes = {
          ok: false,
          navigated: false,
          offline: false,
          error: 'File non trovato su disco.',
          message: 'Il documento richiesto non è stato trovato.',
        };
        return {
          isError: true,
          content: [{ type: 'text', text: JSON.stringify(missingRes) }],
          structuredContent: missingRes,
        };
      }
    } else if (singlePath && isMissingAbsoluteLocalFile(singlePath)) {
      const missingRes = {
        ok: false,
        navigated: false,
        offline: false,
        error: 'File non trovato su disco.',
        message: 'Il documento richiesto non è stato trovato.',
      };
      return {
        isError: true,
        content: [{ type: 'text', text: JSON.stringify(missingRes) }],
        structuredContent: missingRes,
      };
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
    const remaining = Math.max(500, Math.min(2500, deadline - Date.now()));
    probe = await httpRequestLocal({ method: 'GET', reqPath: '/api/list-docs', timeoutMs: remaining });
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
    return {
      isError: false,
      content: [{ type: 'text', text: JSON.stringify(res) }],
      structuredContent: res,
    };
  }

  let navPayloadObj = null;
  if (gsheet) {
    navPayloadObj = {
      gsheet,
      persistPending: true,
      alwaysKeepPendingMs: 30000,
    };
  } else if (isSplitView) {
    navPayloadObj = {
      left,
      right,
      persistPending: true,
      alwaysKeepPendingMs: 30000,
    };
  } else if (singlePath) {
    navPayloadObj = {
      path: singlePath,
      ...(view ? { view } : {}),
      persistPending: true,
      alwaysKeepPendingMs: 30000,
    };
  }

  let navRes = null;
  let navJson = null;

  if (navPayloadObj) {
    const remaining = Math.max(800, Math.min(2500, deadline - Date.now()));
    navRes = await httpRequestLocal({
      method: 'POST',
      reqPath: '/api/navigate',
      body: JSON.stringify(navPayloadObj),
      timeoutMs: remaining,
    });

    if (navRes.body && navRes.body.trim()) {
      try {
        navJson = JSON.parse(navRes.body);
      } catch {
        navJson = null;
      }
    }

    if (!navRes.ok) {
      const isLegacyFallback = navRes.status === 400 && (isSplitView || Boolean(view));
      if (!isLegacyFallback) {
        const errRes = {
          ok: false,
          navigated: false,
          offline: false,
          status: navRes.status,
          error:
            (navJson && typeof navJson.error === 'string' && navJson.error.trim()) ||
            "Documento non trovabile nell'anteprima.",
          message: 'Non è stato possibile aprire il documento richiesto.',
        };
        return {
          isError: true,
          content: [{ type: 'text', text: JSON.stringify(errRes) }],
          structuredContent: errRes,
        };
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

  let resolvedRelUrl =
    navOk && typeof navJson?.url === 'string' && navJson.url.startsWith('/')
      ? navJson.url
      : fallbackRelUrl;

  if (view && !/[?&]view=/i.test(resolvedRelUrl)) {
    const sep = resolvedRelUrl.includes('?') ? '&' : '?';
    resolvedRelUrl = `${resolvedRelUrl}${sep}view=${encodeURIComponent(view)}`;
  }

  const url = `http://127.0.0.1:3016${resolvedRelUrl}`;
  const sidecarUrl = buildSidecarUrl(resolvedRelUrl);

  const message = navigated
    ? 'Documento aggiornato nella Finestra di anteprima in Antigravity.'
    : loadedInBackgroundTab
      ? 'Documento pronto nella scheda Back-Office Document Suite.'
      : "Documento pronto per l'apertura.";

  const result = {
    ok: true,
    url,
    sidecarUrl,
    navigated,
    loadedInBackgroundTab,
    pending,
    clients: liveClients,
    totalSseClients,
    offline: false,
    message,
  };
  return {
    isError: false,
    content: [{ type: 'text', text: JSON.stringify(result) }],
    structuredContent: result,
  };
}

// -----------------------------------------------------------------------------
// Compattazione payload (< 200 KB garantito) e riepiloghi Zero-Tech
// -----------------------------------------------------------------------------
function formatEuroIt(val) {
  if (typeof val !== 'number' || Number.isNaN(val)) return '';
  const fixed = val.toFixed(2).replace('.', ',').replace(/\B(?=(\d{3})+(?!\d))/g, '.');
  return `€ ${fixed}`;
}

function ensureCompactReconciliationPayload(payload) {
  let raw = JSON.stringify(payload);
  if (Buffer.byteLength(raw, 'utf8') <= MAX_PAYLOAD_BYTES) {
    return payload;
  }
  const cloned = JSON.parse(raw);
  if (Array.isArray(cloned.entries) && cloned.entries.length > 80) {
    cloned.entries = cloned.entries.slice(0, 80);
  }
  if (Array.isArray(cloned.entries)) {
    cloned.entries = cloned.entries.map((e) => ({
      ...e,
      reason: typeof e.reason === 'string' ? e.reason.slice(0, 140) : '',
      matchedPayments: Array.isArray(e.matchedPayments)
        ? e.matchedPayments.slice(0, 3).map((p) => ({
            ...p,
            description: typeof p.description === 'string' ? p.description.slice(0, 100) : '',
          }))
        : [],
    }));
  }
  if (cloned.cashflow && typeof cloned.cashflow === 'object') {
    for (const k of Object.keys(cloned.cashflow)) {
      const cf = cloned.cashflow[k];
      if (cf && cf.items && typeof cf.items === 'object') {
        if (Array.isArray(cf.items.inflows)) cf.items.inflows = cf.items.inflows.slice(0, 25);
        if (Array.isArray(cf.items.suppliers)) cf.items.suppliers = cf.items.suppliers.slice(0, 25);
        if (Array.isArray(cf.items.fixedDues)) cf.items.fixedDues = cf.items.fixedDues.slice(0, 25);
      }
    }
  }
  return cloned;
}

function buildReconciliationSummaryText(structured, isCard) {
  const sc = structured.scenario || {};
  const k = structured.kpis || {};
  const c = structured.counts || {};
  const prefix = isCard
    ? `Riepilogo riconciliazione (${sc.label || 'Archivio'}):`
    : `Scadenze & Ordini aperto (${sc.label || 'Archivio'}):`;
  const parts = [
    prefix,
    `${c.anomalies ?? 0} segnalazioni rilevate`,
    `insoluti reali ${formatEuroIt(Number(k.realOverdueTotal || 0))}`,
    `falsi insoluti ${k.falseOverdueCount ?? 0}`,
    `cassa a 30 giorni ${formatEuroIt(Number(k.cashflow30Net || 0))}.`,
  ];
  return parts.join(' ');
}

function collectWritebackDocIds(args) {
  const list = [];
  const seen = new Set();
  if (Array.isArray(args.doc_ids)) {
    for (const item of args.doc_ids) {
      const s = typeof item === 'string' ? item.trim() : '';
      if (s && !seen.has(s.toLowerCase())) {
        list.push(s);
        seen.add(s.toLowerCase());
      }
    }
  }
  const single = typeof args.doc_id === 'string' ? args.doc_id.trim() : '';
  if (single && !seen.has(single.toLowerCase())) {
    list.push(single);
    seen.add(single.toLowerCase());
  }
  return list;
}

// -----------------------------------------------------------------------------
// Dispatcher tools/call
// -----------------------------------------------------------------------------
async function handleToolCall(name, rawArgs) {
  const args = rawArgs && typeof rawArgs === 'object' ? rawArgs : {};

  if (name === 'bo_app_rec_open_doc') {
    return handleOpenDocument(args);
  }

  if (name === 'bo_reconciliation_card') {
    const res = await runBridge('load', { ...args, mode: 'inline_card' }, 35000);
    if (!res.ok) {
      return {
        isError: true,
        content: [{ type: 'text', text: res.error || 'Impossibile caricare la scheda di riconciliazione.' }],
        structuredContent: { viewMode: 'inline_card', error: res.error || 'Errore di caricamento.' },
      };
    }
    const structured = { ...res, viewMode: 'inline_card' };
    return {
      isError: false,
      content: [{ type: 'text', text: buildReconciliationSummaryText(structured, true) }],
      structuredContent: structured,
    };
  }

  if (name === 'bo_open_reconciliation') {
    const res = await runBridge('load', { ...args, mode: 'full' }, 35000);
    if (!res.ok) {
      return {
        isError: true,
        content: [{ type: 'text', text: res.error || 'Impossibile aprire Scadenze & Ordini.' }],
      };
    }
    const structured = ensureCompactReconciliationPayload({
      ...res,
      viewMode: 'reconciliation',
      tab: res.tab || args.tab || 'anomalies',
      filter: res.filter || args.filter || 'all',
      selected_id: res.selected_id ?? args.selected_id ?? null,
    });
    return {
      isError: false,
      content: [{ type: 'text', text: buildReconciliationSummaryText(structured, false) }],
      structuredContent: structured,
    };
  }

  if (name === 'bo_app_rec_load') {
    const res = await runBridge('load', { ...args, mode: 'full' }, 35000);
    if (!res.ok) {
      return {
        isError: true,
        content: [{ type: 'text', text: JSON.stringify(res) }],
        structuredContent: res,
      };
    }
    const compact = ensureCompactReconciliationPayload(res);
    return {
      isError: false,
      content: [{ type: 'text', text: JSON.stringify(compact) }],
      structuredContent: compact,
    };
  }

  if (name === 'bo_app_rec_generate_drafts') {
    const res = await runBridge('generate_drafts', args, 35000);
    return {
      isError: !res.ok,
      content: [{ type: 'text', text: JSON.stringify(res) }],
      structuredContent: res,
    };
  }

  if (name === 'bo_app_rec_generate_sepa') {
    const res = await runBridge('generate_sepa', args, 35000);
    return {
      isError: !res.ok,
      content: [{ type: 'text', text: JSON.stringify(res) }],
      structuredContent: res,
    };
  }

  if (name === 'bo_app_rec_writeback') {
    const docIdList = collectWritebackDocIds(args);
    const confirmTarget = typeof args.confirm_target === 'string' ? args.confirm_target.trim() : '';
    if (
      args.confirmed !== true ||
      args.user_confirmed_dialog !== true ||
      docIdList.length === 0 ||
      !confirmTarget
    ) {
      const blocked = {
        ok: false,
        blocked: true,
        error: 'Aggiornamento registro bloccato: è richiesta la doppia conferma esplicita sui documenti selezionati.',
      };
      return {
        isError: true,
        content: [{ type: 'text', text: JSON.stringify(blocked) }],
        structuredContent: blocked,
      };
    }
    const res = await runBridge('writeback', args, 45000);
    return {
      isError: !res.ok,
      content: [{ type: 'text', text: JSON.stringify(res) }],
      structuredContent: res,
    };
  }

  if (name === 'bo_app_rec_reset_demo') {
    const confirmPhrase = typeof args.confirm_phrase === 'string' ? args.confirm_phrase.trim().toUpperCase() : '';
    if (
      args.confirmed !== true ||
      args.user_confirmed_dialog !== true ||
      confirmPhrase !== 'RIPRISTINA DEMO'
    ) {
      const blocked = {
        ok: false,
        blocked: true,
        error: 'Ripristino bloccato: è richiesta la doppia conferma esplicita con la frase di sicurezza.',
      };
      return {
        isError: true,
        content: [{ type: 'text', text: JSON.stringify(blocked) }],
        structuredContent: blocked,
      };
    }
    const res = await runBridge('reset_demo', args, 60000);
    return {
      isError: !res.ok,
      content: [{ type: 'text', text: JSON.stringify(res) }],
      structuredContent: res,
    };
  }

  return null;
}

// -----------------------------------------------------------------------------
// Router JSON-RPC 2.0
// -----------------------------------------------------------------------------
async function handleMessage(msg) {
  if (!msg || typeof msg !== 'object') {
    return;
  }

  const hasId = Object.prototype.hasOwnProperty.call(msg, 'id') && msg.id !== undefined;
  const { id, method, params } = msg;

  if (!hasId || (typeof method === 'string' && method.startsWith('notifications/'))) {
    return;
  }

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
            uri: REC_RESOURCE_URI,
            name: 'Scadenze & Ordini',
            description: 'Cruscotto interattivo di riconciliazione fatture, scadenze, cassa e pagamenti SEPA',
            mimeType: RESOURCE_MIME,
            _meta: {
              ui: {
                csp: {},
                prefersBorder: false,
              },
            },
          },
        ],
      });
      return;
    }

    if (method === 'resources/read') {
      const uri = params && typeof params.uri === 'string' ? params.uri.trim() : '';
      if (uri !== REC_RESOURCE_URI) {
        sendError(id, -32602, `Risorsa non trovata: ${uri}`);
        return;
      }
      if (!fs.existsSync(REC_HTML_PATH)) {
        sendError(id, -32603, 'Interfaccia Scadenze & Ordini non trovata (dist/reconciliation.html mancante).');
        return;
      }
      const html = fs.readFileSync(REC_HTML_PATH, 'utf8');
      sendResult(id, {
        contents: [
          {
            uri,
            mimeType: RESOURCE_MIME,
            text: html,
            _meta: {
              ui: {
                csp: {},
                prefersBorder: false,
              },
            },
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

// -----------------------------------------------------------------------------
// Lettura framing newline-delimited UTF-8 su stdin
// -----------------------------------------------------------------------------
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
    .catch((err) => {
      logErr('Unhandled dispatch error:', err && err.stack ? err.stack : String(err));
    });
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
  pendingChain.finally(() => {
    process.exit(0);
  });
});

process.stdin.on('error', (err) => {
  logErr('stdin error:', err.message);
});

process.on('uncaughtException', (err) => {
  logErr('uncaughtException:', err && err.stack ? err.stack : String(err));
});

process.on('unhandledRejection', (reason) => {
  logErr('unhandledRejection:', String(reason));
});
