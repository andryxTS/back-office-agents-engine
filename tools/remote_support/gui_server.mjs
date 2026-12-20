#!/usr/bin/env node
/**
 * Back-Office Remote Support — Local GUI & Headless Control Server
 * Zero external npm dependencies (Node 20+).
 * Serves tools/remote_support/ui/index.html on 127.0.0.1:<ephemeral>,
 * exposes SSE + control API, and launches Microsoft Edge in --app mode.
 */

import crypto from 'node:crypto';
import { spawn } from 'node:child_process';
import fs from 'node:fs';
import http from 'node:http';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import {
  DEFAULT_RELAY_URL,
  RemoteSupportSession,
  clearRuntimeState,
  isPidAlive,
  readRuntimeState,
  writeRuntimeState,
} from './session_core.mjs';

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const UI_HTML_PATH = path.join(__dirname, 'ui', 'index.html');

function parseArgs(argv) {
  const args = {
    headless: false,
    autoStart: false,
    noBrowser: false,
    mode: 'read_only',
    relayUrl: process.env.REMOTE_SUPPORT_RELAY_URL || DEFAULT_RELAY_URL,
  };
  for (let i = 2; i < argv.length; i++) {
    const a = argv[i];
    if (a === '--headless') args.headless = true;
    else if (a === '--auto-start') args.autoStart = true;
    else if (a === '--no-browser') args.noBrowser = true;
    else if (a === '--mode' && argv[i + 1]) args.mode = argv[++i].toLowerCase();
    else if (a.startsWith('--mode=')) args.mode = a.slice('--mode='.length).toLowerCase();
    else if (a === '--relay' && argv[i + 1]) args.relayUrl = argv[++i];
    else if (a.startsWith('--relay=')) args.relayUrl = a.slice('--relay='.length);
  }
  if (args.mode !== 'full' && args.mode !== 'read_only') args.mode = 'read_only';
  args.relayUrl = args.relayUrl.replace(/\/+$/, '');
  return args;
}

function findBrowserExecutable() {
  const pf86 = process.env['ProgramFiles(x86)'] || 'C:\\Program Files (x86)';
  const pf = process.env.ProgramFiles || 'C:\\Program Files';
  const localApp = process.env.LOCALAPPDATA || '';

  const candidates = [
    path.join(pf86, 'Microsoft', 'Edge', 'Application', 'msedge.exe'),
    path.join(pf, 'Microsoft', 'Edge', 'Application', 'msedge.exe'),
    path.join(pf, 'Google', 'Chrome', 'Application', 'chrome.exe'),
    path.join(pf86, 'Google', 'Chrome', 'Application', 'chrome.exe'),
    localApp ? path.join(localApp, 'Google', 'Chrome', 'Application', 'chrome.exe') : '',
  ].filter(Boolean);

  for (const exe of candidates) {
    if (fs.existsSync(exe)) return exe;
  }
  return null;
}

function launchAppWindow(url) {
  const browserExe = findBrowserExecutable();
  if (browserExe) {
    const profileDir = path.join(os.tmpdir(), 'bo-remote-support-edge-profile');
    const child = spawn(
      browserExe,
      [
        `--app=${url}`,
        '--window-size=480,720',
        `--user-data-dir=${profileDir}`,
        '--no-first-run',
        '--disable-default-apps',
      ],
      { detached: true, stdio: 'ignore', windowsHide: false }
    );
    child.unref();
    return;
  }
  const fallback = spawn('cmd.exe', ['/c', 'start', '', url], {
    detached: true,
    stdio: 'ignore',
    windowsHide: true,
  });
  fallback.unref();
}

async function tryReuseExistingInstance(opts) {
  const existing = readRuntimeState();
  if (!existing || !existing.pid || !existing.controlPort || !isPidAlive(existing.pid)) {
    return false;
  }
  const baseUrl = `http://127.0.0.1:${existing.controlPort}`;
  try {
    const res = await fetch(`${baseUrl}/api/status`, { signal: AbortSignal.timeout(1500) });
    if (!res.ok) return false;
    const snap = await res.json();

    if (snap.active && opts.autoStart && snap.mode && snap.mode !== opts.mode && existing.controlToken) {
      try {
        await fetch(`${baseUrl}/api/shutdown`, {
          method: 'POST',
          headers: { 'X-Control-Token': existing.controlToken },
          signal: AbortSignal.timeout(4000),
        });
      } catch {
        // ignore shutdown error, proceed to start fresh instance
      }
      await new Promise((r) => setTimeout(r, 350));
      return false;
    }

    if (snap.active && (opts.headless || opts.autoStart)) {
      process.stdout.write(
        `RS_READY code=${snap.code || ''} mode=${snap.mode || opts.mode} expires=${snap.expiresAt || ''} pid=${existing.pid} reused=true\n`
      );
    } else if (opts.autoStart && !snap.active && existing.controlToken) {
      const startRes = await fetch(`${baseUrl}/api/start`, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          'X-Control-Token': existing.controlToken,
        },
        body: JSON.stringify({ mode: opts.mode, relayUrl: opts.relayUrl }),
        signal: AbortSignal.timeout(12000),
      });
      const started = await startRes.json().catch(() => ({}));
      if (started?.code) {
        process.stdout.write(
          `RS_READY code=${started.code} mode=${started.mode || opts.mode} expires=${started.expiresAt || ''} pid=${existing.pid} reused=true\n`
        );
      }
    }

    if (!opts.headless && !opts.noBrowser) {
      launchAppWindow(`${baseUrl}/`);
    }
    return true;
  } catch {
    return false;
  }
}

function readJsonBody(req) {
  return new Promise((resolve) => {
    const chunks = [];
    req.on('data', (c) => chunks.push(c));
    req.on('end', () => {
      const raw = Buffer.concat(chunks).toString('utf8').trim();
      if (!raw) return resolve({});
      try {
        resolve(JSON.parse(raw));
      } catch {
        resolve({});
      }
    });
    req.on('error', () => resolve({}));
  });
}

function sendJson(res, status, obj) {
  const body = JSON.stringify(obj);
  res.writeHead(status, {
    'Content-Type': 'application/json; charset=utf-8',
    'Cache-Control': 'no-store',
  });
  res.end(body);
}

async function main() {
  const opts = parseArgs(process.argv);

  if (await tryReuseExistingInstance(opts)) {
    process.exit(0);
  }

  const controlToken = crypto.randomBytes(24).toString('hex');
  const session = new RemoteSupportSession(opts.relayUrl);
  const sseClients = new Set();
  const windowOwned = !opts.headless && !opts.noBrowser;
  let hasEverConnectedSse = false;
  let disconnectGraceTimer = null;
  let idleBootTimer = null;
  let controlPort = 0;
  let shuttingDown = false;

  function persistState() {
    if (!controlPort || shuttingDown) return;
    writeRuntimeState({
      pid: process.pid,
      controlPort,
      controlToken,
      headless: opts.headless,
      updatedAt: new Date().toISOString(),
      ...session.getSnapshot(),
    });
  }

  function broadcastSse(eventName, payload) {
    const data = `event: ${eventName}\ndata: ${JSON.stringify(payload)}\n\n`;
    for (const res of sseClients) {
      try {
        res.write(data);
      } catch {
        sseClients.delete(res);
      }
    }
  }

  async function shutdownCleanly(reason) {
    if (shuttingDown) return;
    shuttingDown = true;
    if (disconnectGraceTimer) clearTimeout(disconnectGraceTimer);
    if (idleBootTimer) clearTimeout(idleBootTimer);
    try {
      await session.stop(reason);
    } catch {
      // ignore
    }
    clearRuntimeState(process.pid);
    for (const res of sseClients) {
      try { res.end(); } catch {}
    }
    sseClients.clear();
    server.close(() => process.exit(0));
    setTimeout(() => process.exit(0), 500);
  }

  session.on('state', (snap) => {
    persistState();
    broadcastSse('state', { ok: true, headless: opts.headless, controlPort, ...snap });
  });

  session.on('ended', (info) => {
    persistState();
    broadcastSse('ended', info);
    if (opts.headless) {
      setTimeout(() => shutdownCleanly('remote_ended'), 500);
    }
  });

  function isAuthorized(req, urlObj) {
    const headerTok = String(req.headers['x-control-token'] || '');
    const queryTok = String(urlObj.searchParams.get('token') || '');
    return headerTok === controlToken || queryTok === controlToken;
  }

  const server = http.createServer(async (req, res) => {
    const urlObj = new URL(req.url || '/', `http://127.0.0.1:${controlPort || 80}`);
    const { pathname } = urlObj;

    if (req.method === 'GET' && pathname === '/') {
      try {
        const html = fs
          .readFileSync(UI_HTML_PATH, 'utf8')
          .replace('<!-- CONTROL_TOKEN -->', `<meta name="rs-control-token" content="${controlToken}">`);
        res.writeHead(200, {
          'Content-Type': 'text/html; charset=utf-8',
          'Cache-Control': 'no-store',
        });
        res.end(html);
      } catch (err) {
        res.writeHead(500, { 'Content-Type': 'text/plain; charset=utf-8' });
        res.end(`UI load error: ${err?.message || err}`);
      }
      return;
    }

    if (req.method === 'GET' && pathname === '/api/status') {
      const doProbe = urlObj.searchParams.get('probe') === '1' || urlObj.searchParams.get('probe') === 'true';
      let probe = null;
      if (doProbe) {
        probe = await session.probeConnection();
        persistState();
      }
      sendJson(res, 200, {
        ok: true,
        headless: opts.headless,
        controlPort,
        ...(probe ? { probe } : {}),
        ...session.getSnapshot(),
      });
      return;
    }

    if (req.method === 'GET' && pathname === '/api/events') {
      if (!isAuthorized(req, urlObj)) {
        sendJson(res, 401, { ok: false, error: 'unauthorized' });
        return;
      }
      res.writeHead(200, {
        'Content-Type': 'text/event-stream; charset=utf-8',
        'Cache-Control': 'no-cache, no-transform',
        Connection: 'keep-alive',
      });
      res.write(`event: state\ndata: ${JSON.stringify({ ok: true, headless: opts.headless, controlPort, ...session.getSnapshot() })}\n\n`);

      sseClients.add(res);
      hasEverConnectedSse = true;
      if (disconnectGraceTimer) {
        clearTimeout(disconnectGraceTimer);
        disconnectGraceTimer = null;
      }
      if (idleBootTimer) {
        clearTimeout(idleBootTimer);
        idleBootTimer = null;
      }

      const hb = setInterval(() => {
        try { res.write(': ping\n\n'); } catch {}
      }, 15000);

      req.on('close', () => {
        clearInterval(hb);
        sseClients.delete(res);
        if (windowOwned && hasEverConnectedSse && sseClients.size === 0 && !shuttingDown) {
          disconnectGraceTimer = setTimeout(() => {
            if (sseClients.size === 0) {
              shutdownCleanly('window_closed');
            }
          }, 4000);
        }
      });
      return;
    }

    if (req.method === 'POST' && pathname === '/api/start') {
      if (!isAuthorized(req, urlObj)) {
        sendJson(res, 401, { ok: false, error: 'unauthorized' });
        return;
      }
      const body = await readJsonBody(req);
      try {
        const snap = await session.start({
          mode: body.mode || opts.mode,
          relayUrl: body.relayUrl || opts.relayUrl,
        });
        persistState();
        sendJson(res, 200, { ok: true, headless: opts.headless, controlPort, ...snap });
      } catch (err) {
        sendJson(res, 502, { ok: false, error: err?.message || String(err), ...session.getSnapshot() });
      }
      return;
    }

    if (req.method === 'POST' && pathname === '/api/stop') {
      if (!isAuthorized(req, urlObj)) {
        sendJson(res, 401, { ok: false, error: 'unauthorized' });
        return;
      }
      const snap = await session.stop('user_stop');
      persistState();
      sendJson(res, 200, { ok: true, headless: opts.headless, controlPort, ...snap });
      if (opts.headless) {
        setTimeout(() => shutdownCleanly('headless_stop'), 200);
      }
      return;
    }

    if (req.method === 'POST' && pathname === '/api/shutdown') {
      if (!isAuthorized(req, urlObj)) {
        sendJson(res, 401, { ok: false, error: 'unauthorized' });
        return;
      }
      sendJson(res, 200, { ok: true, shuttingDown: true });
      setTimeout(() => shutdownCleanly('api_shutdown'), 150);
      return;
    }

    sendJson(res, 404, { ok: false, error: 'not_found' });
  });

  await new Promise((resolve, reject) => {
    server.once('error', reject);
    server.listen(0, '127.0.0.1', () => {
      controlPort = server.address().port;
      resolve();
    });
  });

  persistState();

  if (opts.autoStart) {
    try {
      const snap = await session.start({ mode: opts.mode, relayUrl: opts.relayUrl });
      if (snap?.code) {
        process.stdout.write(
          `RS_READY code=${snap.code} mode=${snap.mode} expires=${snap.expiresAt || ''} pid=${process.pid}\n`
        );
      }
    } catch (err) {
      process.stderr.write(`RS_ERROR error=${err?.message || String(err)}\n`);
    }
  }

  if (windowOwned) {
    launchAppWindow(`http://127.0.0.1:${controlPort}/`);
    idleBootTimer = setTimeout(() => {
      if (!hasEverConnectedSse && session.status === 'idle') {
        shutdownCleanly('idle_boot_timeout');
      }
    }, 60000);
  }

  process.on('SIGINT', () => shutdownCleanly('sigint'));
  process.on('SIGTERM', () => shutdownCleanly('sigterm'));
}

main().catch((err) => {
  process.stderr.write(`[remote-support-gui] Fatal error: ${err?.message || err}\n`);
  clearRuntimeState(process.pid);
  process.exit(1);
});
