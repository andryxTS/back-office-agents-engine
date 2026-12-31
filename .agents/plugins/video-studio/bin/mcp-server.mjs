#!/usr/bin/env node
/**
 * mcp-server.mjs
 * --------------
 * Server MCP (Model Context Protocol) zero-dipendenze su Node.js v20+ ESM
 * per il plugin `video-studio` ("Video & Audio Studio", `ui://video-studio/studio.html`).
 *
 * Delega tutta la logica di backend a `./studio-core.mjs`.
 * Espone un micro-server HTTP Range su 127.0.0.1:<porta_effimera> per lo streaming
 * nell'iframe MCP App (sidebar full-page `global`).
 *
 * Trasporto MCP: JSON-RPC 2.0 newline-delimited UTF-8 su stdin/stdout.
 * Regola ferrea: MAI scrivere log su stdout (solo process.stderr).
 */

import fs from 'node:fs';
import http from 'node:http';
import {
  DEFAULT_PROTOCOL_VERSION,
  RESOURCE_MIME,
  RESOURCE_URI,
  SERVER_INFO,
  TOOLS,
  createMediaContext,
  getStudioHtmlPath,
  handleToolCall,
  logErr,
  resolveBackOfficeProject,
} from './studio-core.mjs';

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

let mediaPort = 0;
const mediaCtx = createMediaContext(
  (id, token) => `http://127.0.0.1:${mediaPort}/media/${id}?token=${token}`
);

function createMediaServer() {
  return http.createServer((req, res) => {
    let urlObj;
    try {
      urlObj = new URL(req.url || '/', `http://127.0.0.1:${mediaPort}`);
    } catch {
      res.writeHead(400);
      res.end('Bad Request');
      return;
    }
    mediaCtx.handleMediaHttpRequest(req, res, urlObj);
  });
}

function getUiCsp() {
  const origin = `http://127.0.0.1:${mediaPort}`;
  return {
    resourceDomains: [origin],
    connectDomains: [origin],
  };
}

async function handleMessage(msg) {
  if (!msg || typeof msg !== 'object') return;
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
            uri: RESOURCE_URI,
            name: 'Video & Audio Studio',
            description: 'Timeline frame-accurate con forma d onda, trim, tagli, crop e annotazioni grafiche',
            mimeType: RESOURCE_MIME,
            _meta: {
              ui: {
                csp: getUiCsp(),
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
      if (uri !== RESOURCE_URI) {
        sendError(id, -32602, `Risorsa non trovata: ${uri}`);
        return;
      }
      const htmlPath = getStudioHtmlPath();
      if (!fs.existsSync(htmlPath)) {
        sendError(id, -32603, `Interfaccia Video & Audio Studio non trovata (${htmlPath} mancante).`);
        return;
      }
      const html = fs.readFileSync(htmlPath, 'utf8');
      sendResult(id, {
        contents: [
          {
            uri: RESOURCE_URI,
            mimeType: RESOURCE_MIME,
            text: html,
            _meta: {
              ui: {
                csp: getUiCsp(),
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
      const toolName = params && typeof params.name === 'string' ? params.name : '';
      const toolArgs = params && params.arguments ? params.arguments : {};
      const result = await handleToolCall(toolName, toolArgs, mediaCtx);
      if (!result) {
        sendError(id, -32601, `Tool non trovato: ${toolName}`);
        return;
      }
      sendResult(id, result);
      return;
    }

    sendError(id, -32601, `Metodo non supportato: ${method}`);
  } catch (err) {
    logErr(`Unhandled error on ${method}:`, err?.stack || String(err));
    sendError(id, -32603, err?.message || 'Errore interno del server MCP.');
  }
}

// -----------------------------------------------------------------------------
// Startup: bind HTTP Range server first, then drain buffered stdin lines
// -----------------------------------------------------------------------------
const mediaServer = createMediaServer();
let serverReady = false;
const pendingLines = [];
let stdinBuffer = '';

function processLine(line) {
  const trimmed = line.trim();
  if (!trimmed) return;
  let parsed;
  try {
    parsed = JSON.parse(trimmed);
  } catch {
    sendError(null, -32700, 'Parse error');
    return;
  }
  handleMessage(parsed);
}

process.stdin.setEncoding('utf8');
process.stdin.on('data', (chunk) => {
  stdinBuffer += chunk;
  const lines = stdinBuffer.split(/\r?\n/);
  stdinBuffer = lines.pop() ?? '';
  for (const line of lines) {
    if (serverReady) {
      processLine(line);
    } else {
      pendingLines.push(line);
    }
  }
});

process.stdin.on('end', () => {
  try {
    mediaServer.close();
  } catch {
    // ignore
  }
});

mediaServer.listen(0, '127.0.0.1', () => {
  const addr = mediaServer.address();
  mediaPort = typeof addr === 'object' && addr ? addr.port : 0;
  serverReady = true;
  const resolvedProj = resolveBackOfficeProject();
  logErr(
    `Media Range server listening on http://127.0.0.1:${mediaPort} | LS env:`,
    Boolean(process.env.ANTIGRAVITY_LS_ADDRESS && process.env.ANTIGRAVITY_CSRF_TOKEN),
    '| project:',
    resolvedProj.projectId || 'none'
  );
  while (pendingLines.length > 0) {
    processLine(pendingLines.shift());
  }
});
