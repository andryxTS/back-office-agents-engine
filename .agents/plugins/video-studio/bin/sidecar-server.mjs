#!/usr/bin/env node
/**
 * sidecar-server.mjs
 * ------------------
 * Server HTTP Sidecar per il plugin `video-studio` (`video-studio/studio`).
 * Permette l'apertura automatica e predefinita dei file video/audio in
 * Video & Audio Studio dal pannello laterale (`SIDECAR_UI_ENTRYPOINT_AUX_PANE`
 * + `file_extensions`) e tramite link `sidecar://video-studio/studio/?file=...`.
 */

import fs from 'node:fs';
import http from 'node:http';
import {
  DATA_DIR,
  createMediaContext,
  getStudioHtmlPath,
  handleToolCall,
  injectTextToActiveChat,
  logErr,
  normalizeFileParam,
} from './studio-core.mjs';

const LISTEN_HOST = '127.0.0.1';

// Protezione Broken Pipe e stdin chiuso (ambienti headless / sidecar Antigravity)
if (process.stdout && process.stdout.on) {
  process.stdout.on('error', (err) => {
    if (err.code === 'EPIPE') return;
  });
}
if (process.stderr && process.stderr.on) {
  process.stderr.on('error', (err) => {
    if (err.code === 'EPIPE') return;
  });
}
if (process.stdin && process.stdin.on) {
  try {
    process.stdin.on('error', () => {});
    process.stdin.resume();
  } catch {
    // ignore
  }
}

process.on('uncaughtException', (err) => {
  logErr('Sidecar uncaughtException:', err?.stack || String(err));
});
process.on('unhandledRejection', (reason) => {
  logErr('Sidecar unhandledRejection:', String(reason));
});

function resolveListenPort() {
  const envSidecarPort = parseInt(process.env.ANTIGRAVITY_SIDECAR_WEB_PORT || '', 10);
  if (Number.isInteger(envSidecarPort) && envSidecarPort > 0 && envSidecarPort <= 65535) {
    return envSidecarPort;
  }

  const args = process.argv.slice(2);
  for (let i = 0; i < args.length; i++) {
    const arg = args[i];
    if (arg.startsWith('--port=')) {
      const p = parseInt(arg.slice('--port='.length), 10);
      if (Number.isInteger(p) && p > 0 && p <= 65535) return p;
    } else if (arg === '--port' && i + 1 < args.length) {
      const p = parseInt(args[i + 1], 10);
      if (Number.isInteger(p) && p > 0 && p <= 65535) return p;
    }
  }

  const envPort = parseInt(process.env.PORT || '', 10);
  if (Number.isInteger(envPort) && envPort > 0 && envPort <= 65535) {
    return envPort;
  }

  return 3019;
}

const LISTEN_PORT = resolveListenPort();

const ALLOWED_TOOLS = new Set([
  'vs_open_studio',
  'vs_get_project',
  'vs_save_project_artifacts',
]);

function isToolAllowed(name) {
  return typeof name === 'string' && (ALLOWED_TOOLS.has(name) || name.startsWith('vs_app_'));
}

const GATEWAY_SIDECAR_PREFIX_RE = /^\/gateway\/v\d+\/sidecars\/(?:[^/]+%2f[^/]+|[^/]+(?:\/(?!(?:api|media|health)(?:\/|$))[^/.]+(?=\/|$))?)/i;

function normalizePathname(rawPathname) {
  let clean = String(rawPathname || '/').replace(GATEWAY_SIDECAR_PREFIX_RE, '');
  clean = clean.replace(/\/{2,}/g, '/');
  if (!clean) clean = '/';
  return clean;
}

function setCorsHeaders(res) {
  res.setHeader('Access-Control-Allow-Origin', '*');
  res.setHeader('Access-Control-Allow-Methods', 'GET, HEAD, POST, OPTIONS');
  res.setHeader('Access-Control-Allow-Headers', 'Range, Content-Type');
  res.setHeader('Access-Control-Expose-Headers', 'Content-Range, Content-Length, Accept-Ranges');
}

function readJsonBody(req, maxBytes = 20 * 1024 * 1024) {
  return new Promise((resolve, reject) => {
    const chunks = [];
    let total = 0;
    req.on('data', (chunk) => {
      total += chunk.length;
      if (total > maxBytes) {
        reject(new Error('Body troppo grande.'));
        req.destroy();
        return;
      }
      chunks.push(chunk);
    });
    req.on('end', () => {
      const raw = Buffer.concat(chunks).toString('utf8').trim();
      if (!raw) return resolve({});
      try {
        resolve(JSON.parse(raw));
      } catch {
        reject(new Error('JSON non valido.'));
      }
    });
    req.on('error', reject);
  });
}

function sendJson(res, statusCode, payload) {
  const body = JSON.stringify(payload);
  res.writeHead(statusCode, {
    'Content-Type': 'application/json; charset=utf-8',
    'Cache-Control': 'no-store',
    'Content-Length': String(Buffer.byteLength(body, 'utf8')),
  });
  res.end(body);
}

function safeJsonForInlineScript(val) {
  return JSON.stringify(val).replace(/<\//g, '<\\/');
}

let actualPort = LISTEN_PORT;
const mediaCtx = createMediaContext(
  (id, token) => `http://127.0.0.1:${actualPort}/media/${id}?token=${token}`
);
const activeSockets = new Set();

const server = http.createServer(async (req, res) => {
  setCorsHeaders(res);

  if (req.method === 'OPTIONS') {
    res.writeHead(204);
    res.end();
    return;
  }

  let urlObj;
  try {
    urlObj = new URL(req.url || '/', `http://${req.headers.host || `${LISTEN_HOST}:${LISTEN_PORT}`}`);
  } catch {
    res.writeHead(400, { 'Content-Type': 'text/plain; charset=utf-8' });
    res.end('Bad Request');
    return;
  }

  const pathname = normalizePathname(urlObj.pathname);

  // Health check
  if (pathname === '/health' && (req.method === 'GET' || req.method === 'HEAD')) {
    sendJson(res, 200, {
      ok: true,
      service: 'video-studio-sidecar',
      dataDir: DATA_DIR,
    });
    return;
  }

  // HTTP Range media streaming
  if (pathname.startsWith('/media/')) {
    mediaCtx.handleMediaHttpRequest(req, res, urlObj, pathname);
    return;
  }

  // Tool RPC bridge
  if (pathname === '/api/tool' && req.method === 'POST') {
    let body;
    try {
      body = await readJsonBody(req);
    } catch (err) {
      sendJson(res, 400, { isError: true, content: [{ type: 'text', text: err.message }], structuredContent: { ok: false, error: err.message } });
      return;
    }

    const toolName = typeof body?.name === 'string' ? body.name.trim() : '';
    if (!isToolAllowed(toolName)) {
      sendJson(res, 403, {
        isError: true,
        content: [{ type: 'text', text: `Tool non consentito: ${toolName}` }],
        structuredContent: { ok: false, error: `Tool non consentito: ${toolName}` },
      });
      return;
    }

    try {
      const result = await handleToolCall(toolName, body?.arguments || {}, mediaCtx);
      if (!result) {
        sendJson(res, 404, {
          isError: true,
          content: [{ type: 'text', text: `Tool non trovato: ${toolName}` }],
          structuredContent: { ok: false, error: `Tool non trovato: ${toolName}` },
        });
        return;
      }
      sendJson(res, 200, result);
    } catch (err) {
      logErr(`Sidecar tool error (${toolName}):`, err?.stack || String(err));
      sendJson(res, 500, {
        isError: true,
        content: [{ type: 'text', text: err?.message || 'Errore interno.' }],
        structuredContent: { ok: false, error: err?.message || 'Errore interno.' },
      });
    }
    return;
  }

  // Active chat composer injection
  if (pathname === '/api/inject-chat' && req.method === 'POST') {
    let body;
    try {
      body = await readJsonBody(req);
    } catch (err) {
      sendJson(res, 400, { ok: false, error: err.message });
      return;
    }
    const text = typeof body?.text === 'string' ? body.text : '';
    const injectRes = await injectTextToActiveChat(text);
    sendJson(res, 200, injectRes);
    return;
  }

  // Main UI HTML (/)
  if ((pathname === '/' || pathname === '/index.html') && (req.method === 'GET' || req.method === 'HEAD')) {
    const htmlPath = getStudioHtmlPath();
    if (!fs.existsSync(htmlPath)) {
      res.writeHead(500, { 'Content-Type': 'text/plain; charset=utf-8' });
      res.end(`Interfaccia Video & Audio Studio non trovata (${htmlPath}).`);
      return;
    }

    const rawFile =
      urlObj.searchParams.get('file') ||
      urlObj.searchParams.get('path') ||
      urlObj.searchParams.get('uri') ||
      urlObj.searchParams.get('fileUri') ||
      urlObj.searchParams.get('filePath') ||
      '';
    const initialFile = normalizeFileParam(rawFile);

    const rawMode = String(urlObj.searchParams.get('mode') || '').trim().toLowerCase();
    const initialMode = rawMode === 'annotate' || rawMode === 'crop' || rawMode === 'cut' ? rawMode : 'cut';

    const bootstrapScript =
      `<script>` +
      `window.__VS_SIDECAR_MODE__=true;` +
      `window.__VS_INITIAL_FILE__=${safeJsonForInlineScript(initialFile)};` +
      `window.__VS_INITIAL_MODE__=${safeJsonForInlineScript(initialMode)};` +
      `</script>`;

    let html = fs.readFileSync(htmlPath, 'utf8');
    if (/<\/head>/i.test(html)) {
      html = html.replace(/<\/head>/i, () => `${bootstrapScript}\n</head>`);
    } else {
      html = `${bootstrapScript}\n${html}`;
    }

    res.writeHead(200, {
      'Content-Type': 'text/html; charset=utf-8',
      'Cache-Control': 'no-store',
    });
    if (req.method === 'HEAD') {
      res.end();
      return;
    }
    res.end(html);
    return;
  }

  res.writeHead(404, { 'Content-Type': 'text/plain; charset=utf-8' });
  res.end('Not Found');
});

server.timeout = 0;

server.on('connection', (socket) => {
  activeSockets.add(socket);
  socket.on('close', () => activeSockets.delete(socket));
});

server.on('error', (err) => {
  logErr('Sidecar HTTP server error:', err?.stack || String(err));
  process.exit(1);
});

let shuttingDown = false;
function gracefulShutdown(signal) {
  if (shuttingDown) return;
  shuttingDown = true;
  logErr(`Ricevuto ${signal}, chiusura Video & Audio Studio sidecar...`);
  server.close(() => {
    process.exit(0);
  });
  for (const socket of activeSockets) {
    try {
      socket.destroy();
    } catch {
      // ignore
    }
  }
  setTimeout(() => process.exit(0), 3000).unref();
}

process.on('SIGINT', () => gracefulShutdown('SIGINT'));
process.on('SIGTERM', () => gracefulShutdown('SIGTERM'));

server.listen(LISTEN_PORT, LISTEN_HOST, () => {
  const addr = server.address();
  if (addr && typeof addr === 'object' && addr.port) {
    actualPort = addr.port;
  }
  logErr(`Sidecar Video & Audio Studio in ascolto su http://${LISTEN_HOST}:${actualPort} | dataDir=${DATA_DIR}`);
});
