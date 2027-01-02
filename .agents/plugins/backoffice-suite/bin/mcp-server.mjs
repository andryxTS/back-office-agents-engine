#!/usr/bin/env node
/**
 * mcp-server.mjs
 * --------------
 * Server MCP (Model Context Protocol) 100% zero-dipendenze su Node.js v20+ ESM
 * per il plugin `backoffice-suite` e la MCP App "Scrivania Safe Drafts & Preventivi"
 * (`ui://backoffice-suite/desk.html`).
 *
 * Trasporto: JSON-RPC 2.0 newline-delimited UTF-8 su stdin/stdout.
 * Regola ferrea: MAI scrivere log su stdout (solo process.stderr).
 */

import crypto from 'node:crypto';
import fs from 'node:fs';
import http from 'node:http';
import os from 'node:os';
import path from 'node:path';
import { spawn, execFile } from 'node:child_process';
import { fileURLToPath } from 'node:url';

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const PLUGIN_ROOT = path.resolve(__dirname, '..');
const REVEAL_PY_PATH = path.join(__dirname, 'reveal_file.py');
const DRAFT_CARD_HTML_PATH = path.join(PLUGIN_ROOT, 'dist', 'draft-card.html');
const FILE_CARD_HTML_PATH = path.join(PLUGIN_ROOT, 'dist', 'file-card.html');
const SETTINGS_HTML_PATH = path.join(PLUGIN_ROOT, 'dist', 'settings.html');
const EXPLORER_HTML_PATH = path.join(PLUGIN_ROOT, 'dist', 'explorer.html');
const BRIDGE_PY_PATH = path.join(__dirname, 'backoffice_bridge.py');
const SETTINGS_BRIDGE_PY_PATH = path.join(__dirname, 'settings_bridge.py');
const EXPLORER_BRIDGE_PY_PATH = path.join(__dirname, 'explorer_bridge.py');

const DRAFT_CARD_RESOURCE_URI = 'ui://backoffice-suite/draft-card.html';
const FILE_CARD_RESOURCE_URI = 'ui://backoffice-suite/file-card.html';
const SETTINGS_RESOURCE_URI = 'ui://backoffice-suite/settings.html';
const EXPLORER_RESOURCE_URI = 'ui://backoffice-suite/explorer.html';
const RESOURCE_MIME = 'text/html;profile=mcp-app';
const SERVER_INFO = { name: 'backoffice-suite', version: '1.5.0' };
const DEFAULT_PROTOCOL_VERSION = '2025-06-18';
const MAX_PAYLOAD_BYTES = 180 * 1024;

// -----------------------------------------------------------------------------
// Embedded Localhost HTTP Range Media & Thumbnail Server (127.0.0.1:0)
// -----------------------------------------------------------------------------
const SESSION_TOKEN = crypto.randomBytes(24).toString('hex');
const MEDIA_REGISTRY = new Map(); // mediaId -> { filePath, mimeType }
const PATH_TO_MEDIA_ID = new Map(); // resolvedPath -> mediaId
const THUMB_CACHE_DIR = path.join(os.tmpdir(), 'bo-filecard-thumbs');
let mediaPort = 0;

function mimeForExt(filePath) {
  const ext = path.extname(filePath).toLowerCase();
  const map = {
    '.mp4': 'video/mp4',
    '.m4v': 'video/mp4',
    '.mov': 'video/quicktime',
    '.webm': 'video/webm',
    '.mkv': 'video/x-matroska',
    '.avi': 'video/x-msvideo',
    '.png': 'image/png',
    '.jpg': 'image/jpeg',
    '.jpeg': 'image/jpeg',
    '.webp': 'image/webp',
    '.gif': 'image/gif',
    '.bmp': 'image/bmp',
    '.svg': 'image/svg+xml',
    '.avif': 'image/avif',
    '.ico': 'image/x-icon',
    '.mp3': 'audio/mpeg',
    '.wav': 'audio/wav',
    '.m4a': 'audio/mp4',
    '.aac': 'audio/aac',
    '.flac': 'audio/flac',
    '.ogg': 'audio/ogg',
    '.opus': 'audio/opus',
    '.pdf': 'application/pdf',
  };
  return map[ext] || 'application/octet-stream';
}

function registerMediaFile(filePath) {
  const resolved = path.resolve(filePath);
  let id = PATH_TO_MEDIA_ID.get(resolved);
  if (!id) {
    id = crypto.randomBytes(12).toString('hex');
    MEDIA_REGISTRY.set(id, { filePath: resolved, mimeType: mimeForExt(resolved) });
    PATH_TO_MEDIA_ID.set(resolved, id);
  }
  const base = mediaPort ? `http://127.0.0.1:${mediaPort}` : '';
  return {
    id,
    mediaUrl: base ? `${base}/media/${id}?token=${SESSION_TOKEN}` : '',
    thumbUrl: base ? `${base}/thumb/${id}?token=${SESSION_TOKEN}` : '',
  };
}

function getFileCardCsp() {
  if (!mediaPort) return {};
  const origin = `http://127.0.0.1:${mediaPort}`;
  return {
    resourceDomains: [origin],
    connectDomains: [origin],
  };
}

function classifyPreviewKind(ext) {
  const e = String(ext || '').toLowerCase();
  if (['.mp4', '.m4v', '.mov', '.webm', '.mkv', '.avi'].includes(e)) return 'video';
  if (['.png', '.jpg', '.jpeg', '.webp', '.gif', '.bmp', '.svg', '.avif'].includes(e)) return 'image';
  if (['.mp3', '.wav', '.m4a', '.aac', '.flac', '.ogg', '.opus'].includes(e)) return 'audio';
  if (e === '.pdf') return 'pdf';
  if (
    [
      '.txt', '.md', '.csv', '.json', '.xml', '.eml', '.log',
      '.html', '.htm', '.css', '.js', '.ts', '.py', '.sql',
      '.yaml', '.yml', '.ics', '.vcf',
    ].includes(e)
  ) {
    return 'text';
  }
  if (['.docx', '.doc', '.odt', '.rtf', '.xlsx', '.xls', '.ods', '.pptx', '.ppt'].includes(e)) {
    return 'document';
  }
  if (['.zip', '.7z', '.rar', '.tar', '.gz'].includes(e)) return 'archive';
  return 'other';
}

function extractTextPreview(filePath, ext) {
  let raw = '';
  let fd = null;
  try {
    fd = fs.openSync(filePath, 'r');
    const buf = Buffer.alloc(4096);
    const bytesRead = fs.readSync(fd, buf, 0, 4096, 0);
    raw = buf.slice(0, bytesRead).toString('utf8').replace(/\u0000/g, '');
  } catch {
    return null;
  } finally {
    if (fd !== null) {
      try { fs.closeSync(fd); } catch { /* ignore */ }
    }
  }
  if (!raw.trim()) return null;

  const e = String(ext || '').toLowerCase();
  if (e === '.csv') {
    const lines = raw.split(/\r?\n/).filter((l) => l.trim().length > 0).slice(0, 5);
    const sep = lines[0] && lines[0].includes(';') && !lines[0].includes(',') ? ';' : ',';
    const rows = lines.map((line) =>
      line.split(sep).slice(0, 6).map((cell) => cell.trim().replace(/^"(.*)"$/, '$1').slice(0, 40))
    );
    return { type: 'csv', rows };
  }

  if (e === '.eml') {
    const headerEnd = raw.search(/\r?\n\r?\n/);
    const headerPart = headerEnd >= 0 ? raw.slice(0, headerEnd) : raw;
    const bodyPart = headerEnd >= 0 ? raw.slice(headerEnd).trim() : '';
    const pickHeader = (name) => {
      const m = headerPart.match(new RegExp(`^${name}:\\s*(.+)$`, 'im'));
      return m ? m[1].trim().slice(0, 120) : '';
    };
    const excerpt = bodyPart
      .replace(/<[^>]+>/g, ' ')
      .replace(/\s+/g, ' ')
      .trim()
      .slice(0, 220);
    return {
      type: 'eml',
      from: pickHeader('From'),
      subject: pickHeader('Subject'),
      date: pickHeader('Date'),
      excerpt,
    };
  }

  const lines = raw
    .split(/\r?\n/)
    .map((l) => l.replace(/\t/g, '  ').trimEnd())
    .filter((l) => l.trim().length > 0)
    .slice(0, 9)
    .map((l) => (l.length > 110 ? `${l.slice(0, 110)}…` : l));
  return lines.length > 0 ? { type: 'text', lines } : null;
}

function buildFileCardPayload(resolved, opts = {}) {
  const stat = fs.statSync(resolved);
  const isDir = stat.isDirectory();
  const sizeLabel = isDir
    ? 'Cartella'
    : (stat.size >= 1024 * 1024
      ? `${(stat.size / (1024 * 1024)).toFixed(2)} MB`
      : `${Math.max(1, Math.round(stat.size / 1024))} KB`);
  const fileName = path.basename(resolved);
  const dir = path.dirname(resolved);
  const folderName = path.basename(dir) || dir;
  const ext = isDir ? '' : path.extname(resolved).toLowerCase();
  const extBadge = isDir ? 'DIR' : (ext ? ext.slice(1).toUpperCase() : 'FILE');
  const previewKind = isDir ? 'folder' : classifyPreviewKind(ext);

  let mediaUrl = '';
  let thumbUrl = '';
  let previewData = null;

  if (!isDir && (previewKind === 'video' || previewKind === 'image')) {
    const reg = registerMediaFile(resolved);
    mediaUrl = reg.mediaUrl;
  }

  return {
    ok: true,
    is_dir: isDir,
    path: resolved,
    name: fileName,
    dir,
    folder_name: folderName,
    ext,
    ext_badge: extBadge,
    size_bytes: stat.size,
    size_label: sizeLabel,
    title: typeof opts?.title === 'string' && opts.title.trim() ? opts.title.trim() : fileName,
    subtitle: typeof opts?.subtitle === 'string' ? opts.subtitle.trim() : '',
    preview_kind: previewKind,
    media_url: mediaUrl,
    thumb_url: thumbUrl,
    preview_data: previewData,
  };
}

function renderPdfThumbCached(filePath, stat) {
  return new Promise((resolve) => {
    const hash = crypto
      .createHash('sha1')
      .update(`${filePath}|${stat.mtimeMs}|${stat.size}`)
      .digest('hex');
    const outPng = path.join(THUMB_CACHE_DIR, `${hash}.png`);
    if (fs.existsSync(outPng)) {
      return resolve({ ok: true, outPath: outPng });
    }
    try {
      fs.mkdirSync(THUMB_CACHE_DIR, { recursive: true });
    } catch {
      return resolve({ ok: false });
    }
    const { bin, prefix } = resolvePythonCommand();
    execFile(
      bin,
      [...prefix, REVEAL_PY_PATH, 'pdf-thumb', filePath, outPng],
      { windowsHide: true, timeout: 8000 },
      (err) => {
        if (err || !fs.existsSync(outPng)) {
          resolve({ ok: false });
          return;
        }
        resolve({ ok: true, outPath: outPng });
      }
    );
  });
}

function createMediaServer() {
  return http.createServer(async (req, res) => {
    const corsHeaders = {
      'Access-Control-Allow-Origin': '*',
      'Access-Control-Allow-Methods': 'GET, HEAD, OPTIONS',
      'Access-Control-Allow-Headers': 'Range, Content-Type',
      'Access-Control-Expose-Headers': 'Content-Range, Content-Length, Accept-Ranges',
      'Cache-Control': 'no-store',
    };

    if (req.method === 'OPTIONS') {
      res.writeHead(204, corsHeaders);
      res.end();
      return;
    }

    if (req.method !== 'GET' && req.method !== 'HEAD') {
      res.writeHead(405, corsHeaders);
      res.end('Method Not Allowed');
      return;
    }

    let urlObj;
    try {
      urlObj = new URL(req.url || '/', `http://127.0.0.1:${mediaPort}`);
    } catch {
      res.writeHead(400, corsHeaders);
      res.end('Bad Request');
      return;
    }

    const token = urlObj.searchParams.get('token') || '';
    if (!token || token !== SESSION_TOKEN) {
      res.writeHead(403, corsHeaders);
      res.end('Forbidden');
      return;
    }

    const thumbMatch = urlObj.pathname.match(/^\/thumb\/([a-f0-9]+)$/i);
    if (thumbMatch) {
      const entry = MEDIA_REGISTRY.get(thumbMatch[1]);
      if (!entry || !fs.existsSync(entry.filePath)) {
        res.writeHead(404, corsHeaders);
        res.end('Thumbnail Not Found');
        return;
      }
      let stat;
      try {
        stat = fs.statSync(entry.filePath);
      } catch {
        res.writeHead(500, corsHeaders);
        res.end('Stat Error');
        return;
      }
      const rendered = await renderPdfThumbCached(entry.filePath, stat);
      if (!rendered.ok) {
        res.writeHead(404, corsHeaders);
        res.end('Thumbnail Unavailable');
        return;
      }
      let pngStat;
      try {
        pngStat = fs.statSync(rendered.outPath);
      } catch {
        res.writeHead(500, corsHeaders);
        res.end('Stat Error');
        return;
      }
      res.writeHead(200, {
        ...corsHeaders,
        'Content-Type': 'image/png',
        'Content-Length': String(pngStat.size),
      });
      if (req.method === 'HEAD') {
        res.end();
        return;
      }
      const stream = fs.createReadStream(rendered.outPath);
      stream.on('error', () => {
        if (!res.headersSent) res.writeHead(500, corsHeaders);
        res.end();
      });
      stream.pipe(res);
      return;
    }

    const match = urlObj.pathname.match(/^\/media\/([a-f0-9]+)$/i);
    if (!match) {
      res.writeHead(404, corsHeaders);
      res.end('Not Found');
      return;
    }

    const entry = MEDIA_REGISTRY.get(match[1]);
    if (!entry || !fs.existsSync(entry.filePath)) {
      res.writeHead(404, corsHeaders);
      res.end('Media Not Found');
      return;
    }

    let stat;
    try {
      stat = fs.statSync(entry.filePath);
    } catch {
      res.writeHead(500, corsHeaders);
      res.end('Stat Error');
      return;
    }

    const fileSize = stat.size;
    const rangeHeader = req.headers.range;

    if (rangeHeader) {
      const m = /^bytes=(\d*)-(\d*)$/i.exec(String(rangeHeader).trim());
      if (!m) {
        res.writeHead(416, { ...corsHeaders, 'Content-Range': `bytes */${fileSize}` });
        res.end();
        return;
      }
      const start = m[1] ? parseInt(m[1], 10) : 0;
      let end = m[2] ? parseInt(m[2], 10) : Math.min(fileSize - 1, start + 2 * 1024 * 1024 - 1);
      if (Number.isNaN(start) || Number.isNaN(end) || start >= fileSize || start > end) {
        res.writeHead(416, { ...corsHeaders, 'Content-Range': `bytes */${fileSize}` });
        res.end();
        return;
      }
      end = Math.min(end, fileSize - 1);
      const chunkSize = end - start + 1;
      res.writeHead(206, {
        ...corsHeaders,
        'Content-Type': entry.mimeType,
        'Accept-Ranges': 'bytes',
        'Content-Range': `bytes ${start}-${end}/${fileSize}`,
        'Content-Length': String(chunkSize),
      });
      if (req.method === 'HEAD') {
        res.end();
        return;
      }
      const stream = fs.createReadStream(entry.filePath, { start, end });
      stream.on('error', () => {
        if (!res.headersSent) res.writeHead(500, corsHeaders);
        res.end();
      });
      stream.pipe(res);
      return;
    }

    res.writeHead(200, {
      ...corsHeaders,
      'Content-Type': entry.mimeType,
      'Accept-Ranges': 'bytes',
      'Content-Length': String(fileSize),
    });
    if (req.method === 'HEAD') {
      res.end();
      return;
    }
    const stream = fs.createReadStream(entry.filePath);
    stream.on('error', () => {
      if (!res.headersSent) res.writeHead(500, corsHeaders);
      res.end();
    });
    stream.pipe(res);
  });
}

function logErr(...parts) {
  process.stderr.write(`[backoffice-suite] ${parts.join(' ')}\n`);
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
// Definizione dei 19 tool MCP (4 model+app + 15 app-only)
// -----------------------------------------------------------------------------
const TOOLS = [
  {
    name: 'bo_file_card',
    description:
      'Mostra una card inline compatta e color-coded per un file o cartella locale (anteprima visiva inline solo per video e immagini) con azioni rapide OS: Esplora Risorse, Apri e Download.',
    inputSchema: {
      type: 'object',
      additionalProperties: false,
      required: ['path'],
      properties: {
        path: {
          type: 'string',
          description: 'Percorso assoluto locale del file.',
        },
        title: {
          type: 'string',
          description: 'Titolo opzionale da mostrare nella card (default: nome file).',
        },
        subtitle: {
          type: 'string',
          description: 'Sottotitolo opzionale (es. durata o risoluzione).',
        },
      },
    },
    _meta: {
      ui: {
        resourceUri: FILE_CARD_RESOURCE_URI,
        visibility: ['model', 'app'],
      },
      'ui/resourceUri': FILE_CARD_RESOURCE_URI,
    },
  },
  {
    name: 'bo_app_get_file_preview',
    description: 'Restituisce URL di anteprima aggiornati (media/thumb) per un file locale nella sessione corrente.',
    inputSchema: {
      type: 'object',
      additionalProperties: false,
      required: ['path'],
      properties: {
        path: { type: 'string' },
      },
    },
    _meta: {
      ui: { visibility: ['app'] },
    },
  },
  {
    name: 'bo_app_reveal_file',
    description: 'Apre Esplora Risorse di Windows con il file selezionato in primo piano.',
    inputSchema: {
      type: 'object',
      additionalProperties: false,
      required: ['path'],
      properties: {
        path: { type: 'string' },
      },
    },
    _meta: {
      ui: { visibility: ['app'] },
    },
  },
  {
    name: 'bo_app_open_native',
    description: 'Apre il file con il programma predefinito di Windows.',
    inputSchema: {
      type: 'object',
      additionalProperties: false,
      required: ['path'],
      properties: {
        path: { type: 'string' },
      },
    },
    _meta: {
      ui: { visibility: ['app'] },
    },
  },
  {
    name: 'bo_app_copy_to_downloads',
    description: 'Copia il file nella cartella Download di Windows senza sovrascrivere file esistenti.',
    inputSchema: {
      type: 'object',
      additionalProperties: false,
      required: ['path'],
      properties: {
        path: { type: 'string' },
      },
    },
    _meta: {
      ui: { visibility: ['app'] },
    },
  },
  {
    name: 'bo_draft_card',
    description:
      'Mostra una scheda compatta inline con il riepilogo di una bozza email o di un preventivo pronto per la revisione.',
    inputSchema: {
      type: 'object',
      additionalProperties: false,
      properties: {
        kind: {
          type: 'string',
          enum: ['auto', 'email', 'preventivo'],
          description: 'Tipo di bozza da mostrare (default: auto).',
        },
        id: {
          type: 'string',
          description: 'Identificativo bozza o numero preventivo (es. PREV-2026-0001).',
        },
        path: {
          type: 'string',
          description: 'Percorso locale del file bozza o documento associato.',
        },
      },
    },
    _meta: {
      ui: {
        resourceUri: DRAFT_CARD_RESOURCE_URI,
        visibility: ['model', 'app'],
      },
      'ui/resourceUri': DRAFT_CARD_RESOURCE_URI,
    },
  },
  {
    name: 'bo_app_save_draft',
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
        account: { type: 'string' },
      },
    },
    _meta: {
      ui: { visibility: ['app'] },
    },
  },
  {
    name: 'bo_app_save_later',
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
    _meta: {
      ui: { visibility: ['app'] },
    },
  },
  {
    name: 'bo_app_send_confirmed',
    description:
      'Invia una bozza email SOLO dopo doppia conferma esplicita dell utente su destinatario e oggetto.',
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
    _meta: {
      ui: { visibility: ['app'] },
    },
  },
  {
    name: 'bo_app_open_document',
    description: 'Apre un documento locale nella Finestra di anteprima in Antigravity.',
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
    name: 'bo_app_archive_draft',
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
    _meta: {
      ui: { visibility: ['app'] },
    },
  },
  {
    name: 'bo_app_restore_draft',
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
    _meta: {
      ui: { visibility: ['app'] },
    },
  },
  {
    name: 'bo_app_delete_draft',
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
    _meta: {
      ui: { visibility: ['app'] },
    },
  },
  {
    name: 'bo_open_settings',
    description:
      'Apre le Impostazioni Back-Office per gestire controlli automatici, fascia silenziosa, passaggio PC/Telegram, stato live e orari Telegram Cloud, utenti Telegram, profilo aziendale, caselle email/PEC, credenziali Vault, avvisi personalizzati, scadenziario, assistente proattivo e assistenza remota.',
    inputSchema: {
      type: 'object',
      additionalProperties: false,
      properties: {
        section: {
          type: 'string',
          enum: ['general', 'telegram', 'profile', 'email', 'automations', 'proactive', 'mailing_lists', 'antispam', 'computer_use', 'remote_support', 'installer'],
          description: 'Sezione iniziale da mostrare (default: general).',
        },
      },
    },
    _meta: {
      ui: {
        resourceUri: SETTINGS_RESOURCE_URI,
        visibility: ['model', 'app'],
      },
      'ui/resourceUri': SETTINGS_RESOURCE_URI,
      'com.google.antigravity/ui': {
        entrypoints: [
          { type: 'global', title: 'Impostazioni Back-Office' },
          { type: 'aux_pane', title: 'Impostazioni Back-Office' },
        ],
      },
    },
  },
  {
    name: 'bo_open_explorer',
    description:
      'Apre Esplora Documenti per sfogliare cartelle locali, Download e file recenti, cercare per nome o contenuto e allegare file o cartelle in chat senza upload (anche >20 MB).',
    inputSchema: {
      type: 'object',
      additionalProperties: false,
      properties: {
        dir: {
          type: 'string',
          description: 'Cartella iniziale opzionale da aprire.',
        },
      },
    },
    _meta: {
      ui: {
        resourceUri: EXPLORER_RESOURCE_URI,
        visibility: ['model', 'app'],
      },
      'ui/resourceUri': EXPLORER_RESOURCE_URI,
      'com.google.antigravity/ui': {
        entrypoints: [
          { type: 'global', title: 'Esplora Documenti' },
          { type: 'aux_pane', title: 'Esplora Documenti' },
        ],
      },
    },
  },
  {
    name: 'bo_app_explorer_roots',
    description: 'Restituisce le cartelle rapide configurate per Esplora Documenti.',
    inputSchema: { type: 'object', additionalProperties: true, properties: {} },
    annotations: { readOnlyHint: true, idempotentHint: true },
    _meta: { ui: { visibility: ['app'] } },
  },
  {
    name: 'bo_app_explorer_list',
    description: 'Elenca file e cartelle in una directory locale.',
    inputSchema: { type: 'object', additionalProperties: true, properties: {} },
    annotations: { readOnlyHint: true, idempotentHint: true },
    _meta: { ui: { visibility: ['app'] } },
  },
  {
    name: 'bo_app_explorer_recent',
    description: 'Restituisce gli ultimi file scaricati o recenti.',
    inputSchema: { type: 'object', additionalProperties: true, properties: {} },
    annotations: { readOnlyHint: true, idempotentHint: true },
    _meta: { ui: { visibility: ['app'] } },
  },
  {
    name: 'bo_app_explorer_search',
    description: 'Cerca file per nome o contenuto full-text.',
    inputSchema: { type: 'object', additionalProperties: true, properties: {} },
    annotations: { readOnlyHint: true, idempotentHint: true },
    _meta: { ui: { visibility: ['app'] } },
  },
  {
    name: 'bo_app_explorer_inject',
    description: 'Inietta uno o piu percorsi locali nel composer della chat di Antigravity.',
    inputSchema: { type: 'object', additionalProperties: true, properties: {} },
    annotations: { readOnlyHint: false, destructiveHint: false, idempotentHint: true },
    _meta: { ui: { visibility: ['app'] } },
  },
  {
    name: 'bo_app_cfg_load',
    description: 'Carica tutte le impostazioni Back-Office.',
    inputSchema: { type: 'object', additionalProperties: true, properties: {} },
    _meta: { ui: { visibility: ['app'] } },
  },
  {
    name: 'bo_app_cfg_save_watcher',
    description: 'Salva impostazioni controlli automatici, fascia silenziosa, triage, scadenziario e assistente proattivo.',
    inputSchema: { type: 'object', additionalProperties: true, properties: {} },
    _meta: { ui: { visibility: ['app'] } },
  },
  {
    name: 'bo_app_cfg_remote_support',
    description: 'Avvia, controlla o interrompe la sessione di assistenza remota lato cliente.',
    inputSchema: { type: 'object', additionalProperties: true, properties: {} },
    _meta: { ui: { visibility: ['app'] } },
  },
  {
    name: 'bo_app_cfg_set_presence',
    description: 'Imposta dispositivo in controllo (PC o Telegram fuori ufficio).',
    inputSchema: { type: 'object', additionalProperties: true, properties: {} },
    _meta: { ui: { visibility: ['app'] } },
  },
  {
    name: 'bo_app_cfg_manage_rule',
    description: 'Attiva, disattiva, crea o elimina avvisi email e regole.',
    inputSchema: { type: 'object', additionalProperties: true, properties: {} },
    _meta: { ui: { visibility: ['app'] } },
  },
  {
    name: 'bo_app_cfg_save_keepalive',
    description: 'Salva configurazione Keep-Alive Telegram o esegue azioni rapide (ping, avvio servizio, login).',
    inputSchema: { type: 'object', additionalProperties: true, properties: {} },
    _meta: { ui: { visibility: ['app'] } },
  },
  {
    name: 'bo_app_cfg_shift_relay',
    description: 'Controlla lo stato live della staffetta Telegram Cloud, invia arresto pulito del turno attivo, salva la fascia oraria o disattiva il vecchio timer locale Windows.',
    inputSchema: { type: 'object', additionalProperties: true, properties: {} },
    _meta: { ui: { visibility: ['app'] } },
  },
  {
    name: 'bo_app_cfg_telegram_user',
    description: 'Gestisce utenti autorizzati, ruoli e modalità rigida del Bot Telegram.',
    inputSchema: { type: 'object', additionalProperties: true, properties: {} },
    _meta: { ui: { visibility: ['app'] } },
  },
  {
    name: 'bo_app_cfg_save_profile',
    description: 'Salva i dati del profilo aziendale e la cartella documenti locale.',
    inputSchema: { type: 'object', additionalProperties: true, properties: {} },
    _meta: { ui: { visibility: ['app'] } },
  },
  {
    name: 'bo_app_cfg_email_account',
    description: 'Aggiunge, modifica, elimina o verifica una casella email/PEC.',
    inputSchema: { type: 'object', additionalProperties: true, properties: {} },
    _meta: { ui: { visibility: ['app'] } },
  },
  {
    name: 'bo_app_cfg_vault_action',
    description: 'Consulta stato Vault mascherato o salva/rimuove una credenziale cifrata.',
    inputSchema: { type: 'object', additionalProperties: true, properties: {} },
    _meta: { ui: { visibility: ['app'] } },
  },
  {
    name: 'bo_app_cfg_watcher_action',
    description: 'Esegue azioni operative rapide del Centro Notifiche (controlla ora, verifica incerte, sync Keep, segna letto).',
    inputSchema: { type: 'object', additionalProperties: true, properties: {} },
    _meta: { ui: { visibility: ['app'] } },
  },
  {
    name: 'bo_app_cfg_mailing_lists',
    description: 'Gestisce impostazioni, liste approvate, email alternative inoltranti, scansione 30gg, storico e irriducibili per la disiscrizione automatica dalle newsletter.',
    inputSchema: { type: 'object', additionalProperties: true, properties: {} },
    _meta: { ui: { visibility: ['app'] } },
  },
  {
    name: 'bo_app_cfg_manage_antispam',
    description: 'Gestisce impostazioni Anti-Spam, Blacklist mittenti/domini, Whitelist e ripristino email spostate in Spam.',
    inputSchema: { type: 'object', additionalProperties: true, properties: {} },
    _meta: { ui: { visibility: ['app'] } },
  },
  {
    name: 'bo_app_cfg_computer_use',
    description: 'Aggiorna i pulsanti di arresto rapido AI Computer Use e ripristina le posizioni predefinite.',
    inputSchema: { type: 'object', additionalProperties: true, properties: {} },
    _meta: { ui: { visibility: ['app'] } },
  },
  {
    name: 'bo_app_cfg_send_policy',
    description: 'Aggiorna la conferma prima dell\'invio per singolo canale (WhatsApp, Telegram, Email, PEC).',
    inputSchema: { type: 'object', additionalProperties: true, properties: {} },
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

const HOST_APP_ENV_EXACT = new Set([
  'ELECTRON_RUN_AS_NODE',
  'ELECTRON_NO_ATTACH_CONSOLE',
  'ELECTRON_NO_ASAR',
  'NODE_OPTIONS',
  'NODE_INSPECT',
  'NODE_DEBUG',
  'CHROME_CRASHPAD_PIPE_NAME',
]);

function buildCleanExternalEnv(extra = {}) {
  const clean = { ...process.env, ...extra };
  for (const key of Object.keys(clean)) {
    const upper = key.toUpperCase();
    if (HOST_APP_ENV_EXACT.has(upper) || upper.startsWith('VSCODE_')) {
      delete clean[key];
    }
  }
  return clean;
}

function runBridge(action, payload = {}, timeoutMs = 25000, scriptPath = BRIDGE_PY_PATH) {
  return new Promise((resolve) => {
    const { bin, prefix } = resolvePythonCommand();
    const args = [...prefix, '-u', scriptPath, action, '--stdin'];
    const env = buildCleanExternalEnv({
      PYTHONUTF8: '1',
      PYTHONIOENCODING: 'utf-8',
    });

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

  // 1. Validazione immediata esistenza file locali assoluti (mai fingere successo)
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

  // 2. Sonda :3016 + auto-avvio silenzioso AntigravityWordServer (windowsHide: true)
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

  // 3. POST /api/navigate per tutte le modalità (Cloud, Split-View, File singolo)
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
      // Fallback non bloccante per server legacy che rispondono 400 su Split-View o view (es. view=sepa)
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

  // 4. Calcolo veritiero di navigated, loadedInBackgroundTab, pending, url, sidecarUrl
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
function ensureCompactDeskPayload(payload) {
  let raw = JSON.stringify(payload);
  if (Buffer.byteLength(raw, 'utf8') <= MAX_PAYLOAD_BYTES) {
    return payload;
  }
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
  if (Array.isArray(cloned.notifications)) {
    cloned.notifications = cloned.notifications.slice(0, 25);
  }
  if (Array.isArray(cloned.todos)) {
    cloned.todos = cloned.todos.slice(0, 25);
  }
  if (cloned.selectedDetail && typeof cloned.selectedDetail.bodyText === 'string' && cloned.selectedDetail.bodyText.length > 16000) {
    cloned.selectedDetail.bodyText = `${cloned.selectedDetail.bodyText.slice(0, 16000)}…`;
  }
  if (cloned.detail && typeof cloned.detail.bodyText === 'string' && cloned.detail.bodyText.length > 16000) {
    cloned.detail.bodyText = `${cloned.detail.bodyText.slice(0, 16000)}…`;
  }
  return cloned;
}

function formatEuroIt(val) {
  if (typeof val !== 'number' || Number.isNaN(val)) return '';
  const fixed = val.toFixed(2).replace('.', ',').replace(/\B(?=(\d{3})+(?!\d))/g, '.');
  return `€ ${fixed}`;
}

function buildDraftCardSummaryText(structured) {
  const d = structured.draft;
  if (!d) {
    return structured.emptyReason || 'Nessuna bozza pronta al momento.';
  }
  const parts = [];
  if (d.kind === 'preventivo') {
    const tot = d.totale !== null && d.totale !== undefined ? ` (${formatEuroIt(d.totale)})` : '';
    parts.push(`Preventivo ${d.numero || ''} per ${d.recipientName || d.recipientEmail || 'cliente'}${tot} — Stato: ${d.statusLabel || d.status}.`);
  } else {
    parts.push(`Bozza email per ${d.recipientName || d.recipientEmail || 'destinatario'} — Oggetto: "${d.subject || ''}".`);
  }
  if (Array.isArray(d.alerts) && d.alerts.length > 0) {
    parts.push(`Segnalazioni da verificare: ${d.alerts.length}.`);
  }
  parts.push('Nessun invio è stato effettuato: puoi rivedere o confermare dalla scheda.');
  return parts.join(' ');
}

function buildDeskSummaryText(structured) {
  const c = structured.counts || { drafts: 0, unreadNotifications: 0, openTodos: 0 };
  return (
    `Scrivania Back-Office aperta: ${c.drafts} bozze da gestire, ` +
    `${c.unreadNotifications} notifiche da leggere, ${c.openTodos} promemoria aperti.`
  );
}

// -----------------------------------------------------------------------------
// Dispatcher tools/call
// -----------------------------------------------------------------------------
function extractPathArg(args) {
  if (!args || typeof args !== 'object') return '';
  for (const key of ['path', 'filePath', 'file_path', 'file']) {
    if (typeof args[key] === 'string' && args[key].trim()) {
      return args[key].trim();
    }
  }
  return '';
}

async function handleToolCall(name, rawArgs) {
  const args = rawArgs && typeof rawArgs === 'object' ? rawArgs : {};

  if (name === 'bo_file_card') {
    const rawPath = extractPathArg(args);
    if (!rawPath || rawPath.includes('..')) {
      return {
        isError: true,
        content: [{ type: 'text', text: 'Percorso file non valido o mancante (passare il parametro "path" con il percorso assoluto locale).' }],
      };
    }
    const resolved = path.resolve(rawPath);
    if (!fs.existsSync(resolved)) {
      return {
        isError: true,
        content: [{ type: 'text', text: `File non trovato: ${resolved}` }],
      };
    }
    const structured = buildFileCardPayload(resolved, {
      title: args?.title,
      subtitle: args?.subtitle,
    });
    return {
      isError: false,
      content: [{ type: 'text', text: `${structured.title} (${structured.size_label})` }],
      structuredContent: structured,
    };
  }

  if (name === 'bo_app_get_file_preview') {
    const rawPath = extractPathArg(args);
    if (!rawPath || rawPath.includes('..')) {
      return {
        isError: true,
        content: [{ type: 'text', text: 'Percorso file non valido.' }],
        structuredContent: { ok: false, error: 'Percorso file non valido.' },
      };
    }
    const resolved = path.resolve(rawPath);
    if (!fs.existsSync(resolved)) {
      return {
        isError: true,
        content: [{ type: 'text', text: `File non trovato: ${resolved}` }],
        structuredContent: {
          ok: false,
          not_found: true,
          code: 'FILE_NOT_FOUND',
          error: 'File non trovato (potrebbe essere stato spostato o eliminato).',
        },
      };
    }
    const structured = buildFileCardPayload(resolved);
    return {
      isError: false,
      content: [{ type: 'text', text: JSON.stringify(structured) }],
      structuredContent: structured,
    };
  }

  if (name === 'bo_app_reveal_file' || name === 'bo_app_open_native') {
    const rawPath = extractPathArg(args);
    if (!rawPath || rawPath.includes('..')) {
      return { isError: true, content: [{ type: 'text', text: 'Percorso file non valido.' }] };
    }
    const resolved = path.resolve(rawPath);
    if (!fs.existsSync(resolved)) {
      return {
        isError: true,
        content: [{ type: 'text', text: `File non trovato: ${resolved}` }],
        structuredContent: {
          ok: false,
          not_found: true,
          code: 'FILE_NOT_FOUND',
          error: 'File non trovato (potrebbe essere stato spostato o eliminato).',
        },
      };
    }
    const action = name === 'bo_app_reveal_file' ? 'reveal' : 'open';
    const { bin, prefix } = resolvePythonCommand();
    const env = buildCleanExternalEnv({ PYTHONUTF8: '1', PYTHONIOENCODING: 'utf-8' });
    return await new Promise((resolvePromise) => {
      execFile(bin, [...prefix, REVEAL_PY_PATH, action, resolved], { windowsHide: true, timeout: 10000, env }, (err, stdout, stderr) => {
        let parsed = null;
        const trimmedOut = (stdout || '').trim();
        if (trimmedOut) {
          try {
            parsed = JSON.parse(trimmedOut);
          } catch {
            parsed = null;
          }
        }
        if (err || (parsed && parsed.ok === false)) {
          const errMsg =
            (parsed && typeof parsed.error === 'string' && parsed.error.trim()) ||
            stderr?.trim() ||
            trimmedOut ||
            (err ? err.message : 'Operazione non riuscita.');
          resolvePromise({
            isError: true,
            content: [{ type: 'text', text: errMsg }],
            structuredContent: { ok: false, error: errMsg },
          });
          return;
        }
        resolvePromise({
          isError: false,
          content: [{ type: 'text', text: trimmedOut || 'OK' }],
          structuredContent: parsed && typeof parsed === 'object' ? { ...parsed, ok: true, action, path: resolved } : { ok: true, action, path: resolved },
        });
      });
    });
  }

  if (name === 'bo_app_copy_to_downloads') {
    const rawPath = extractPathArg(args);
    if (!rawPath || rawPath.includes('..')) {
      return { isError: true, content: [{ type: 'text', text: 'Percorso file non valido.' }] };
    }
    const resolved = path.resolve(rawPath);
    if (!fs.existsSync(resolved)) {
      return {
        isError: true,
        content: [{ type: 'text', text: `File non trovato: ${resolved}` }],
        structuredContent: {
          ok: false,
          not_found: true,
          code: 'FILE_NOT_FOUND',
          error: 'File non trovato (potrebbe essere stato spostato o eliminato).',
        },
      };
    }
    const { bin, prefix } = resolvePythonCommand();
    const env = buildCleanExternalEnv({ PYTHONUTF8: '1', PYTHONIOENCODING: 'utf-8' });
    return await new Promise((resolvePromise) => {
      execFile(bin, [...prefix, REVEAL_PY_PATH, 'copy-downloads', resolved], { windowsHide: true, timeout: 60000, env }, (err, stdout, stderr) => {
        if (err) {
          resolvePromise({
            isError: true,
            content: [{ type: 'text', text: stderr?.trim() || err.message }],
            structuredContent: { ok: false, error: stderr?.trim() || err.message },
          });
          return;
        }
        try {
          const parsed = JSON.parse((stdout || '').trim());
          resolvePromise({
            isError: false,
            content: [{ type: 'text', text: `Salvato in ${parsed.dest_path || parsed.dest_name}` }],
            structuredContent: parsed,
          });
        } catch {
          resolvePromise({
            isError: false,
            content: [{ type: 'text', text: stdout?.trim() || 'Salvato in Download' }],
            structuredContent: { ok: true },
          });
        }
      });
    });
  }

  if (name === 'bo_app_open_document') {
    return handleOpenDocument(args);
  }

  if (name === 'bo_draft_card') {
    const res = await runBridge('draft_card', args, 25000);
    if (!res.ok) {
      return {
        isError: true,
        content: [{ type: 'text', text: res.error || 'Impossibile caricare la scheda bozza.' }],
        structuredContent: { viewMode: 'inline_card', draft: null, emptyReason: res.error || 'Errore di caricamento.' },
      };
    }
    const structured = {
      viewMode: 'inline_card',
      draft: res.draft ?? null,
      ...(res.emptyReason ? { emptyReason: res.emptyReason } : {}),
    };
    return {
      isError: false,
      content: [{ type: 'text', text: buildDraftCardSummaryText(structured) }],
      structuredContent: structured,
    };
  }

  if (name === 'bo_app_save_draft') {
    const res = await runBridge('save_draft', args, 25000);
    return {
      isError: !res.ok,
      content: [{ type: 'text', text: JSON.stringify(res) }],
      structuredContent: res,
    };
  }

  if (name === 'bo_app_save_later') {
    const res = await runBridge('save_later', args, 40000);
    return {
      isError: !res.ok,
      content: [{ type: 'text', text: JSON.stringify(res) }],
      structuredContent: res,
    };
  }

  if (name === 'bo_app_send_confirmed') {
    // GUARDRAIL SAFE DRAFTS BLOCCANTE SERVER-SIDE (prima ancora del bridge Python!)
    if (args.confirmed !== true || args.user_confirmed_dialog !== true) {
      const blocked = {
        ok: false,
        blocked: true,
        error: 'Invio bloccato: è richiesta la conferma esplicita dell utente nella finestra di dialogo.',
      };
      return {
        isError: true,
        content: [{ type: 'text', text: JSON.stringify(blocked) }],
        structuredContent: blocked,
      };
    }
    const rec = typeof args.confirm_recipient === 'string' ? args.confirm_recipient.trim() : '';
    const sub = typeof args.confirm_subject === 'string' ? args.confirm_subject.trim() : '';
    if (!rec || !sub) {
      const blocked = {
        ok: false,
        blocked: true,
        error: 'Invio bloccato: destinatario e oggetto di conferma sono obbligatori.',
      };
      return {
        isError: true,
        content: [{ type: 'text', text: JSON.stringify(blocked) }],
        structuredContent: blocked,
      };
    }

    const res = await runBridge('send_confirmed', args, 40000);
    return {
      isError: !res.ok,
      content: [{ type: 'text', text: JSON.stringify(res) }],
      structuredContent: res,
    };
  }

  if (name === 'bo_app_archive_draft') {
    const res = await runBridge('archive_draft', args, 25000);
    if (res && res.ok && res.desk && typeof res.desk === 'object') {
      res.desk = ensureCompactDeskPayload(res.desk);
    }
    return {
      isError: !res.ok,
      content: [{ type: 'text', text: JSON.stringify(res) }],
      structuredContent: res,
    };
  }

  if (name === 'bo_app_restore_draft') {
    const res = await runBridge('restore_draft', args, 25000);
    if (res && res.ok && res.desk && typeof res.desk === 'object') {
      res.desk = ensureCompactDeskPayload(res.desk);
    }
    return {
      isError: !res.ok,
      content: [{ type: 'text', text: JSON.stringify(res) }],
      structuredContent: res,
    };
  }

  if (name === 'bo_app_delete_draft') {
    if (args.confirmed !== true || args.user_confirmed_dialog !== true) {
      const blocked = {
        ok: false,
        blocked: true,
        error: 'Conferma esplicita richiesta per eliminare definitivamente la bozza.',
      };
      return {
        isError: true,
        content: [{ type: 'text', text: JSON.stringify(blocked) }],
        structuredContent: blocked,
      };
    }
    const res = await runBridge('delete_draft', args, 25000);
    if (res && res.ok && res.desk && typeof res.desk === 'object') {
      res.desk = ensureCompactDeskPayload(res.desk);
    }
    return {
      isError: !res.ok,
      content: [{ type: 'text', text: JSON.stringify(res) }],
      structuredContent: res,
    };
  }

  if (name === 'bo_open_settings') {
    const res = await runBridge('load_all', args, 20000, SETTINGS_BRIDGE_PY_PATH);
    if (!res.ok) {
      return {
        isError: true,
        content: [{ type: 'text', text: res.error || 'Impossibile aprire le Impostazioni Back-Office.' }],
      };
    }
    const structured = {
      viewMode: 'settings',
      initialSection: typeof args.section === 'string' && args.section.trim() ? args.section.trim() : 'general',
      ...res,
    };
    return {
      isError: false,
      content: [{ type: 'text', text: 'Impostazioni Back-Office aperte.' }],
      structuredContent: structured,
    };
  }

  const SETTINGS_APP_TOOL_MAP = {
    bo_app_cfg_load: ['load_all', 20000],
    bo_app_cfg_save_watcher: ['save_watcher', 15000],
    bo_app_cfg_set_presence: ['set_presence', 15000],
    bo_app_cfg_manage_rule: ['manage_rule', 15000],
    bo_app_cfg_save_keepalive: ['save_keepalive', 100000],
    bo_app_cfg_shift_relay: ['shift_relay', 20000],
    bo_app_cfg_telegram_user: ['manage_telegram_user', 15000],
    bo_app_cfg_save_profile: ['save_profile', 15000],
    bo_app_cfg_email_account: ['manage_email_account', 25000],
    bo_app_cfg_vault_action: ['vault_action', 20000],
    bo_app_cfg_watcher_action: ['watcher_action', 35000],
    bo_app_cfg_mailing_lists: ['manage_mailing_lists', 90000],
    bo_app_cfg_manage_antispam: ['manage_antispam', 30000],
    bo_app_cfg_computer_use: ['save_computer_use', 15000],
    bo_app_cfg_send_policy: ['save_send_policy', 15000],
    bo_app_cfg_remote_support: ['remote_support_action', 20000],
  };

  if (name === 'bo_app_cfg_load' && args && args._action === 'installer_export') {
    const res = await runBridge('installer_export', args, 300000, SETTINGS_BRIDGE_PY_PATH);
    return {
      isError: !res.ok,
      content: [{ type: 'text', text: JSON.stringify(res) }],
      structuredContent: res,
    };
  }

  if (name === 'bo_app_cfg_load' && args && args._action === 'second_pc_kit') {
    const res = await runBridge('second_pc_kit', args, 180000, SETTINGS_BRIDGE_PY_PATH);
    return {
      isError: !res.ok,
      content: [{ type: 'text', text: JSON.stringify(res) }],
      structuredContent: res,
    };
  }

  if (Object.prototype.hasOwnProperty.call(SETTINGS_APP_TOOL_MAP, name)) {
    const [actionName, timeoutMs] = SETTINGS_APP_TOOL_MAP[name];
    const res = await runBridge(actionName, args, timeoutMs, SETTINGS_BRIDGE_PY_PATH);
    return {
      isError: !res.ok,
      content: [{ type: 'text', text: JSON.stringify(res) }],
      structuredContent: res,
    };
  }

  if (name === 'bo_open_explorer') {
    const rootsRes = await runBridge('roots', {}, 15000, EXPLORER_BRIDGE_PY_PATH);
    if (!rootsRes.ok) {
      const errMsg = rootsRes.error || 'Impossibile inizializzare Esplora Documenti.';
      return {
        isError: true,
        content: [{ type: 'text', text: errMsg }],
        structuredContent: {
          ok: false,
          error: errMsg,
          roots: [],
          dir: '',
          parent_dir: '',
          breadcrumbs: [],
          items: [],
          recent: [],
        },
      };
    }
    const targetDir = (typeof args.dir === 'string' && args.dir.trim()) ? args.dir.trim() : (rootsRes.default_dir || '');
    const [listRes, recentRes] = await Promise.all([
      targetDir
        ? runBridge('list', { dir: targetDir, sort: 'name' }, 15000, EXPLORER_BRIDGE_PY_PATH)
        : Promise.resolve({ ok: true, items: [], breadcrumbs: [] }),
      runBridge('recent', { limit: 15 }, 15000, EXPLORER_BRIDGE_PY_PATH),
    ]);
    const structured = {
      ok: true,
      roots: rootsRes.roots || [],
      dir: listRes.dir || targetDir,
      parent_dir: listRes.parent_dir || '',
      breadcrumbs: listRes.breadcrumbs || [],
      items: listRes.ok ? (listRes.items || []) : [],
      recent: recentRes.ok ? (recentRes.items || []) : [],
      ...(listRes.ok ? {} : { error: listRes.error || 'Impossibile leggere la cartella iniziale.' }),
    };
    return {
      isError: false,
      content: [{ type: 'text', text: 'Esplora Documenti aperto.' }],
      structuredContent: structured,
    };
  }

  const EXPLORER_APP_TOOL_MAP = {
    bo_app_explorer_roots: ['roots', 15000],
    bo_app_explorer_list: ['list', 15000],
    bo_app_explorer_recent: ['recent', 15000],
    bo_app_explorer_search: ['search', 20000],
    bo_app_explorer_inject: ['inject_chat', 10000],
  };

  if (Object.prototype.hasOwnProperty.call(EXPLORER_APP_TOOL_MAP, name)) {
    const [actionName, timeoutMs] = EXPLORER_APP_TOOL_MAP[name];
    const res = await runBridge(actionName, args, timeoutMs, EXPLORER_BRIDGE_PY_PATH);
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

  // Notifiche: nessuna risposta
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
            uri: DRAFT_CARD_RESOURCE_URI,
            name: 'Scheda Bozza Email',
            description: 'Mini-card inline interattiva per rivedere, modificare, archiviare e confermare una bozza email',
            mimeType: RESOURCE_MIME,
            _meta: {
              ui: {
                csp: {},
                prefersBorder: false,
              },
            },
          },
          {
            uri: FILE_CARD_RESOURCE_URI,
            name: 'Scheda File Rapida',
            description: 'Card inline con anteprima media/documenti e azioni dirette su file locale (Esplora Risorse, Apri, Download)',
            mimeType: RESOURCE_MIME,
            _meta: {
              ui: {
                csp: getFileCardCsp(),
                prefersBorder: false,
              },
            },
          },
          {
            uri: SETTINGS_RESOURCE_URI,
            name: 'Impostazioni Back-Office',
            description: 'Pannello completo di configurazione Back-Office (controlli, Telegram, profilo azienda, email/Vault, avvisi e proattività)',
            mimeType: RESOURCE_MIME,
            _meta: {
              ui: {
                csp: {},
                prefersBorder: false,
              },
            },
          },
          {
            uri: EXPLORER_RESOURCE_URI,
            name: 'Esplora Documenti',
            description: 'Browser rapido file locali, Download, Recenti e ricerca full-text con allegato diretto in chat senza upload',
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
      let targetHtmlPath = null;
      let missingMsg = '';
      if (uri === DRAFT_CARD_RESOURCE_URI) {
        targetHtmlPath = DRAFT_CARD_HTML_PATH;
        missingMsg = 'Interfaccia Scheda Bozza non trovata (dist/draft-card.html mancante).';
      } else if (uri === FILE_CARD_RESOURCE_URI) {
        targetHtmlPath = FILE_CARD_HTML_PATH;
        missingMsg = 'Interfaccia Scheda File non trovata (dist/file-card.html mancante).';
      } else if (uri === SETTINGS_RESOURCE_URI) {
        targetHtmlPath = SETTINGS_HTML_PATH;
        missingMsg = 'Interfaccia Impostazioni Back-Office non trovata (dist/settings.html mancante).';
      } else if (uri === EXPLORER_RESOURCE_URI) {
        targetHtmlPath = EXPLORER_HTML_PATH;
        missingMsg = 'Interfaccia Esplora Documenti non trovata (dist/explorer.html mancante).';
      } else {
        sendError(id, -32602, `Risorsa non trovata: ${uri}`);
        return;
      }
      if (!fs.existsSync(targetHtmlPath)) {
        sendError(id, -32603, missingMsg);
        return;
      }
      const html = fs.readFileSync(targetHtmlPath, 'utf8');
      const resourceCsp = uri === FILE_CARD_RESOURCE_URI ? getFileCardCsp() : {};
      sendResult(id, {
        contents: [
          {
            uri,
            mimeType: RESOURCE_MIME,
            text: html,
            _meta: {
              ui: {
                csp: resourceCsp,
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
// Startup: bind HTTP Range media server first, then drain buffered stdin lines
// -----------------------------------------------------------------------------
const mediaServer = createMediaServer();
let serverReady = false;
const pendingLines = [];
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
    if (serverReady) {
      processLine(line);
    } else {
      pendingLines.push(line);
    }
    idx = inputBuffer.indexOf('\n');
  }
});

process.stdin.on('end', () => {
  if (inputBuffer.trim()) {
    if (serverReady) {
      processLine(inputBuffer);
    } else {
      pendingLines.push(inputBuffer);
    }
    inputBuffer = '';
  }
  pendingChain.finally(() => {
    try {
      mediaServer.close();
    } catch {
      // ignore
    }
    process.exit(0);
  });
});

mediaServer.listen(0, '127.0.0.1', () => {
  const addr = mediaServer.address();
  mediaPort = typeof addr === 'object' && addr ? addr.port : 0;
  serverReady = true;
  logErr(`File card media server listening on http://127.0.0.1:${mediaPort}`);
  while (pendingLines.length > 0) {
    processLine(pendingLines.shift());
  }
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
