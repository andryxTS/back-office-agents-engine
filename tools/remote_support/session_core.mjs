#!/usr/bin/env node
/**
 * Back-Office Remote Support — Shared Client Session Engine
 * Zero external npm dependencies (Node 20+ native fetch).
 * Used by both CLI (client.mjs) and Desktop/Headless GUI Server (gui_server.mjs).
 */

import { execFile } from 'node:child_process';
import { EventEmitter } from 'node:events';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);

function resolveSharedTempDir() {
  if (process.platform === 'win32') {
    const candidates = [
      process.env.TEMP,
      process.env.TMP,
      process.env.LOCALAPPDATA ? path.join(process.env.LOCALAPPDATA, 'Temp') : '',
    ];
    for (const c of candidates) {
      const trimmed = String(c || '').trim();
      if (trimmed) {
        try {
          if (fs.existsSync(trimmed) && fs.statSync(trimmed).isDirectory()) {
            return trimmed;
          }
        } catch {
          // continue
        }
      }
    }
  }
  return os.tmpdir();
}

export const ENGINE_ROOT = path.resolve(__dirname, '..', '..');
export const DEFAULT_RELAY_URL = 'https://backoffice-remote-support.sgaia.workers.dev';
const SHARED_TEMP_DIR = resolveSharedTempDir();
export const AUDIT_LOG_PATH = path.join(SHARED_TEMP_DIR, 'backoffice_remote_support_audit.log');
export const STATE_FILE_PATH = path.join(SHARED_TEMP_DIR, 'backoffice_remote_support_state.json');

export const METHOD_LABELS_IT = {
  ping: 'Verifica connessione',
  sys_audit: 'Controllo stato del sistema',
  list_conversations: 'Elenco chat recenti',
  read_transcript: 'Lettura registro chat',
  fs_list: 'Esplorazione cartella',
  fs_read: 'Lettura file',
  shell_exec: 'Esecuzione comando di riparazione',
  screenshot: 'Acquisizione schermata',
};

export const SENSITIVE_PATTERNS = [
  /(^|[\\/])secrets\.key$/i,
  /(^|[\\/])secrets\.enc$/i,
  /(^|[\\/])[^\\/]*token[^\\/]*\.json$/i,
  /(^|[\\/])credentials\.json$/i,
  /(^|[\\/])client_secret[^\\/]*\.json$/i,
  /(^|[\\/])email_accounts\.json$/i,
  /(^|[\\/])\.env(\..+)?$/i,
  /(^|[\\/])\.backoffice_remote_support\.json$/i,
];

export function appendAudit(line) {
  try {
    fs.appendFileSync(AUDIT_LOG_PATH, `[${new Date().toISOString()}] ${line}\n`, 'utf8');
  } catch {
    // ignore logging failures
  }
}

export function isPidAlive(pid) {
  const n = Number(pid);
  if (!Number.isInteger(n) || n <= 0) return false;
  try {
    process.kill(n, 0);
    return true;
  } catch (err) {
    return err?.code === 'EPERM';
  }
}

export function readRuntimeState() {
  try {
    if (!fs.existsSync(STATE_FILE_PATH)) return null;
    const raw = fs.readFileSync(STATE_FILE_PATH, 'utf8').replace(/^\uFEFF/, '');
    const parsed = JSON.parse(raw);
    return parsed && typeof parsed === 'object' ? parsed : null;
  } catch {
    return null;
  }
}

export function writeRuntimeState(data) {
  try {
    const tmpPath = `${STATE_FILE_PATH}.${process.pid}.tmp`;
    fs.writeFileSync(tmpPath, JSON.stringify(data, null, 2), 'utf8');
    fs.renameSync(tmpPath, STATE_FILE_PATH);
  } catch {
    try {
      fs.writeFileSync(STATE_FILE_PATH, JSON.stringify(data, null, 2), 'utf8');
    } catch {
      // ignore state write errors
    }
  }
}

export function clearRuntimeState(expectedPid = process.pid) {
  try {
    const cur = readRuntimeState();
    if (!cur) return;
    if (cur.pid === expectedPid || !isPidAlive(cur.pid)) {
      if (fs.existsSync(STATE_FILE_PATH)) {
        fs.unlinkSync(STATE_FILE_PATH);
      }
    }
  } catch {
    // ignore cleanup errors
  }
}

export function expandPath(rawPath) {
  if (!rawPath) return ENGINE_ROOT;
  let p = String(rawPath).trim();
  if (p === '~' || p.startsWith('~/') || p.startsWith('~\\')) {
    p = path.join(os.homedir(), p.slice(1));
  }
  p = p.replace(/%([^%]+)%/g, (_, name) => process.env[name] ?? `%${name}%`);
  return path.isAbsolute(p) ? path.normalize(p) : path.resolve(ENGINE_ROOT, p);
}

export function isSensitivePath(resolvedPath) {
  return SENSITIVE_PATTERNS.some((re) => re.test(resolvedPath));
}

export function execAsync(file, args, options = {}) {
  return new Promise((resolve) => {
    execFile(
      file,
      args,
      {
        windowsHide: true,
        maxBuffer: 2 * 1024 * 1024,
        timeout: options.timeoutMs || 25000,
        cwd: options.cwd || ENGINE_ROOT,
        encoding: 'utf8',
      },
      (err, stdout, stderr) => {
        resolve({
          exitCode: err && typeof err.code === 'number' ? err.code : err ? 1 : 0,
          timedOut: Boolean(err?.killed),
          stdout: String(stdout || ''),
          stderr: String(stderr || ''),
        });
      }
    );
  });
}

export function truncateText(text, maxBytes) {
  const buf = Buffer.from(String(text || ''), 'utf8');
  if (buf.length <= maxBytes) return String(text || '');
  return `${buf.subarray(0, maxBytes).toString('utf8')}\n...[truncated ${buf.length - maxBytes} bytes]`;
}

export async function probeLocalHttp(url, timeoutMs = 3000) {
  try {
    const res = await fetch(url, { signal: AbortSignal.timeout(timeoutMs) });
    return { online: res.ok, status: res.status };
  } catch (err) {
    return { online: false, error: err?.message || 'unreachable' };
  }
}

export function detectUserRepoDir() {
  const parent = path.dirname(ENGINE_ROOT);
  try {
    const entries = fs.readdirSync(parent, { withFileTypes: true });
    for (const e of entries) {
      if (e.isDirectory() && e.name.startsWith('back-office-utente-')) {
        return path.join(parent, e.name);
      }
    }
  } catch {
    // ignore
  }
  return null;
}

export async function handleSysAudit() {
  const [sidecar3016, sidecar3055] = await Promise.all([
    probeLocalHttp('http://127.0.0.1:3016/api/list-docs', 3000),
    probeLocalHttp('http://127.0.0.1:3055/health', 3000),
  ]);

  const engineGitHead = await execAsync('git', ['rev-parse', '--short', 'HEAD'], { timeoutMs: 5000, cwd: ENGINE_ROOT });
  const engineGitStatus = await execAsync('git', ['status', '-sb'], { timeoutMs: 5000, cwd: ENGINE_ROOT });

  const userRepoDir = detectUserRepoDir();
  let userRepo = null;
  if (userRepoDir) {
    const uHead = await execAsync('git', ['rev-parse', '--short', 'HEAD'], { timeoutMs: 5000, cwd: userRepoDir });
    const uStatus = await execAsync('git', ['status', '-sb'], { timeoutMs: 5000, cwd: userRepoDir });
    userRepo = {
      path: userRepoDir,
      head: uHead.stdout.trim(),
      status: truncateText(uStatus.stdout.trim(), 2000),
    };
  }

  let setupAudit = null;
  const sys008 = path.join(
    ENGINE_ROOT,
    'Procedure',
    '_sistema',
    'SYS-008-completamento-installazione-pc',
    'verify_and_complete_setup.py'
  );
  if (fs.existsSync(sys008)) {
    const res = await execAsync('python', [sys008, 'audit', '--json'], { timeoutMs: 15000, cwd: ENGINE_ROOT });
    try {
      setupAudit = JSON.parse(res.stdout);
    } catch {
      setupAudit = {
        exitCode: res.exitCode,
        stdout: truncateText(res.stdout, 4000),
        stderr: truncateText(res.stderr, 2000),
      };
    }
  }

  return {
    hostname: os.hostname(),
    username: os.userInfo().username,
    engineDir: ENGINE_ROOT,
    nodeVersion: process.version,
    sidecars: {
      docx_preview_3016: sidecar3016,
      docs_sidecar_3055: sidecar3055,
    },
    engineGit: {
      head: engineGitHead.stdout.trim(),
      status: truncateText(engineGitStatus.stdout.trim(), 2000),
    },
    userRepo,
    setupAudit,
  };
}

export function handleListConversations(params) {
  const limit = Math.min(Math.max(Number(params?.limit) || 15, 1), 50);
  const brainDir = path.join(os.homedir(), '.gemini', 'antigravity', 'brain');
  if (!fs.existsSync(brainDir)) {
    return { brainDir, conversations: [] };
  }

  const results = [];
  const entries = fs.readdirSync(brainDir, { withFileTypes: true });
  for (const e of entries) {
    if (!e.isDirectory()) continue;
    const convId = e.name;
    const logsDir = path.join(brainDir, convId, '.system_generated', 'logs');
    const compactPath = path.join(logsDir, 'transcript.jsonl');
    const fullPath = path.join(logsDir, 'transcript_full.jsonl');
    if (!fs.existsSync(compactPath)) continue;
    try {
      const st = fs.statSync(compactPath);
      results.push({
        conversationId: convId,
        mtimeMs: st.mtimeMs,
        mtimeIso: st.mtime.toISOString(),
        sizeBytes: st.size,
        hasFullTranscript: fs.existsSync(fullPath),
      });
    } catch {
      // ignore unreadable entry
    }
  }

  results.sort((a, b) => b.mtimeMs - a.mtimeMs);
  return {
    brainDir,
    totalFound: results.length,
    conversations: results.slice(0, limit).map(({ mtimeMs, ...rest }) => rest),
  };
}

export function handleReadTranscript(params) {
  const convId = String(params?.conversationId || '').trim();
  if (!/^[a-zA-Z0-9_-]+$/.test(convId)) {
    throw new Error('invalid_conversation_id');
  }

  const useFull = Boolean(params?.full);
  const fileName = useFull ? 'transcript_full.jsonl' : 'transcript.jsonl';
  const targetPath = path.join(
    os.homedir(),
    '.gemini',
    'antigravity',
    'brain',
    convId,
    '.system_generated',
    'logs',
    fileName
  );

  if (!fs.existsSync(targetPath)) {
    throw new Error(`transcript_not_found: ${fileName}`);
  }

  const raw = fs.readFileSync(targetPath, 'utf8');
  const lines = raw.split(/\r?\n/).filter((l) => l.length > 0);
  const totalLines = lines.length;
  const maxBytes = Math.min(Math.max(Number(params?.maxBytes) || 40000, 1000), 120000);

  let selected;
  let fromLine;
  let toLine;

  if (params?.startLine !== undefined || params?.endLine !== undefined) {
    const start = Math.max(Number(params.startLine) || 1, 1);
    const end = Math.min(Number(params.endLine) || totalLines, totalLines);
    selected = lines.slice(start - 1, end);
    fromLine = start;
    toLine = Math.max(start - 1 + selected.length, start);
  } else {
    const tail = Math.min(Math.max(Number(params?.tailLines) || 40, 1), 300);
    const startIdx = Math.max(totalLines - tail, 0);
    selected = lines.slice(startIdx);
    fromLine = startIdx + 1;
    toLine = totalLines;
  }

  const content = truncateText(selected.join('\n'), maxBytes);
  return {
    conversationId: convId,
    file: fileName,
    totalLines,
    fromLine,
    toLine,
    content,
  };
}

export function handleFsList(params) {
  const resolved = expandPath(params?.path);
  if (!fs.existsSync(resolved)) {
    throw new Error(`path_not_found: ${resolved}`);
  }
  const st = fs.statSync(resolved);
  if (!st.isDirectory()) {
    throw new Error(`not_a_directory: ${resolved}`);
  }
  const entries = fs.readdirSync(resolved, { withFileTypes: true }).slice(0, 200);
  const items = entries.map((e) => {
    const full = path.join(resolved, e.name);
    let size = 0;
    let mtimeIso = null;
    try {
      const s = fs.statSync(full);
      size = s.size;
      mtimeIso = s.mtime.toISOString();
    } catch {
      // ignore
    }
    return {
      name: e.name,
      isDir: e.isDirectory(),
      size,
      mtimeIso,
    };
  });
  return { path: resolved, count: items.length, entries: items };
}

export function handleFsRead(params) {
  const resolved = expandPath(params?.path);
  if (isSensitivePath(resolved)) {
    throw new Error(`blocked_sensitive_file: ${path.basename(resolved)}`);
  }
  if (!fs.existsSync(resolved)) {
    throw new Error(`file_not_found: ${resolved}`);
  }
  const st = fs.statSync(resolved);
  if (st.isDirectory()) {
    throw new Error(`is_a_directory: ${resolved}`);
  }

  const maxBytes = Math.min(Math.max(Number(params?.maxBytes) || 32000, 1000), 100000);
  const raw = fs.readFileSync(resolved, 'utf8');
  const lines = raw.split(/\r?\n/);
  const totalLines = lines.length;

  let text = raw;
  let fromLine = 1;
  let toLine = totalLines;

  if (params?.startLine !== undefined || params?.endLine !== undefined) {
    fromLine = Math.max(Number(params.startLine) || 1, 1);
    toLine = Math.min(Number(params.endLine) || totalLines, totalLines);
    text = lines.slice(fromLine - 1, toLine).join('\n');
  }

  return {
    path: resolved,
    totalLines,
    fromLine,
    toLine,
    sizeBytes: st.size,
    content: truncateText(text, maxBytes),
  };
}

export async function handleShellExec(params, activeMode) {
  if (activeMode !== 'full') {
    throw new Error('permission_denied: session is in read_only mode');
  }
  const command = String(params?.command || '').trim();
  if (!command) {
    throw new Error('missing_command');
  }
  const cwd = params?.cwd ? expandPath(params.cwd) : ENGINE_ROOT;
  const timeoutSec = Math.min(Math.max(Number(params?.timeoutSec) || 25, 2), 50);

  const res = await execAsync(
    'powershell.exe',
    ['-NoProfile', '-NonInteractive', '-Command', command],
    { timeoutMs: timeoutSec * 1000, cwd }
  );

  return {
    cwd,
    exitCode: res.exitCode,
    timedOut: res.timedOut,
    stdout: truncateText(res.stdout, 24000),
    stderr: truncateText(res.stderr, 24000),
  };
}

export async function handleScreenshot() {
  const outPath = path.join(os.tmpdir(), `rs_shot_${Date.now()}.jpg`);
  const pyCode = [
    'import sys',
    'from PIL import ImageGrab',
    'img = ImageGrab.grab(all_screens=True).convert("RGB")',
    'w, h = img.size',
    'if w > 1600: img = img.resize((1600, int(round(h * 1600.0 / w))))',
    'img.save(sys.argv[1], "JPEG", quality=75, optimize=True)',
    'print(f"{img.size[0]},{img.size[1]}")',
  ].join('\n');

  try {
    const res = await execAsync('python', ['-c', pyCode, outPath], { timeoutMs: 15000 });
    if (res.exitCode !== 0 || !fs.existsSync(outPath)) {
      throw new Error(`screenshot_failed: ${res.stderr.trim() || res.stdout.trim() || 'no_output'}`);
    }
    const buf = fs.readFileSync(outPath);
    const dims = res.stdout.trim().split(',');
    return {
      mimeType: 'image/jpeg',
      width: Number(dims[0]) || 0,
      height: Number(dims[1]) || 0,
      sizeBytes: buf.length,
      base64: buf.toString('base64'),
    };
  } finally {
    try {
      if (fs.existsSync(outPath)) fs.unlinkSync(outPath);
    } catch {
      // ignore cleanup error
    }
  }
}

export async function dispatchRpc(cmd, activeMode) {
  const { method, params } = cmd;
  switch (method) {
    case 'ping':
      return {
        pong: true,
        hostname: os.hostname(),
        username: os.userInfo().username,
        mode: activeMode,
        engineDir: ENGINE_ROOT,
        nodeVersion: process.version,
        time: new Date().toISOString(),
      };
    case 'sys_audit':
      return handleSysAudit();
    case 'list_conversations':
      return handleListConversations(params);
    case 'read_transcript':
      return handleReadTranscript(params);
    case 'fs_list':
      return handleFsList(params);
    case 'fs_read':
      return handleFsRead(params);
    case 'shell_exec':
      return handleShellExec(params, activeMode);
    case 'screenshot':
      return handleScreenshot();
    default:
      throw new Error(`unknown_method: ${method}`);
  }
}

const MSG_NETWORK_OFFLINE = 'Connessione Internet assente o server di assistenza non raggiungibile. Verifica il Wi-Fi.';
const MSG_NETWORK_RECONNECTING = 'Connessione temporaneamente interrotta, tentativo di riconnessione in corso…';

function _friendlyNetworkError(err) {
  const raw = String(err?.message || err || '');
  const lower = raw.toLowerCase();
  if (
    err?.name === 'TimeoutError' ||
    err?.name === 'AbortError' ||
    lower.includes('fetch failed') ||
    lower.includes('enotfound') ||
    lower.includes('econnrefused') ||
    lower.includes('econnreset') ||
    lower.includes('enetunreach') ||
    lower.includes('ehostunreach') ||
    lower.includes('timeout') ||
    lower.includes('aborted')
  ) {
    return MSG_NETWORK_OFFLINE;
  }
  return raw || MSG_NETWORK_OFFLINE;
}

export class RemoteSupportSession extends EventEmitter {
  constructor(defaultRelayUrl = DEFAULT_RELAY_URL) {
    super();
    this.status = 'idle'; // idle | connecting | connected | error
    this.connectionState = 'idle'; // idle | online | reconnecting | offline
    this.consecutiveErrors = 0;
    this.lastPollOkAt = null;
    this.lastPollError = null;
    this.code = null;
    this.clientToken = null;
    this.mode = 'read_only';
    this.relayUrl = String(defaultRelayUrl || DEFAULT_RELAY_URL).replace(/\/+$/, '');
    this.startedAt = null;
    this.expiresAt = null;
    this.lastError = null;
    this.commandCount = 0;
    this.events = [];
    this._stopping = false;
    this._pollAbort = null;
    this._pollLoopPromise = null;
  }

  getSnapshot() {
    return {
      status: this.status,
      active: this.status === 'connected',
      connectionState: this.connectionState,
      consecutiveErrors: this.consecutiveErrors,
      lastPollOkAt: this.lastPollOkAt,
      lastPollError: this.lastPollError,
      code: this.code,
      mode: this.mode,
      relayUrl: this.relayUrl,
      startedAt: this.startedAt,
      expiresAt: this.expiresAt,
      hostname: os.hostname(),
      username: os.userInfo().username,
      platform: `${process.platform}-${os.arch()}`,
      engineDir: ENGINE_ROOT,
      nodeVersion: process.version,
      commandCount: this.commandCount,
      events: this.events.slice(-50),
      lastError: this.lastError,
      auditLogPath: AUDIT_LOG_PATH,
      pid: process.pid,
    };
  }

  _emitState() {
    this.emit('state', this.getSnapshot());
  }

  _recordEvent(entry) {
    this.events.push(entry);
    if (this.events.length > 50) {
      this.events.splice(0, this.events.length - 50);
    }
    this.emit('command', entry);
    this._emitState();
  }

  async start({ mode = 'read_only', relayUrl } = {}) {
    if (this.status === 'connected' || this.status === 'connecting') {
      return this.getSnapshot();
    }

    const cleanMode = String(mode || 'read_only').toLowerCase() === 'full' ? 'full' : 'read_only';
    const cleanRelay = String(relayUrl || this.relayUrl || DEFAULT_RELAY_URL).replace(/\/+$/, '');

    this.status = 'connecting';
    this.mode = cleanMode;
    this.relayUrl = cleanRelay;
    this.lastError = null;
    this.code = null;
    this.clientToken = null;
    this.startedAt = null;
    this.expiresAt = null;
    this.commandCount = 0;
    this.events = [];
    this._stopping = false;
    this._emitState();

    try {
      const openRes = await fetch(`${cleanRelay}/api/session/open`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          hostname: os.hostname(),
          username: os.userInfo().username,
          platform: `${process.platform}-${os.arch()}`,
          engineDir: ENGINE_ROOT,
          nodeVersion: process.version,
          mode: cleanMode,
        }),
        signal: AbortSignal.timeout(10000),
      });

      if (!openRes.ok) {
        const txt = await openRes.text();
        throw new Error(`Impossibile aprire la sessione (${openRes.status}): ${txt.slice(0, 200)}`);
      }

      const session = await openRes.json();
      if (!session?.code || !session?.clientToken) {
        throw new Error('Risposta del server incompleta.');
      }

      this.code = session.code;
      this.clientToken = session.clientToken;
      this.startedAt = new Date().toISOString();
      this.expiresAt = session.expiresAt || null;
      this.status = 'connected';
      this.connectionState = 'online';
      this.consecutiveErrors = 0;
      this.lastPollOkAt = new Date().toISOString();
      this.lastPollError = null;
      this.lastError = null;

      appendAudit(`SESSION_OPEN code=${this.code} mode=${this.mode} relay=${this.relayUrl}`);
      this._emitState();
      this._pollLoopPromise = this._runPollLoop();
      return this.getSnapshot();
    } catch (err) {
      this.status = 'error';
      this.connectionState = 'offline';
      this.lastError = _friendlyNetworkError(err);
      this._emitState();
      throw err;
    }
  }

  async probeConnection() {
    if (this.status === 'connected' && this.expiresAt) {
      const expMs = Date.parse(this.expiresAt);
      if (Number.isFinite(expMs) && Date.now() >= expMs) {
        appendAudit(`SESSION_EXPIRED_LOCAL code=${this.code}`);
        this._resetToIdle();
        this.lastError = 'Sessione scaduta.';
        this._emitState();
        this.emit('ended', { reason: 'expired_local' });
        return { ok: false, reachable: true, expired: true, error: 'Sessione scaduta.' };
      }
    }

    try {
      const res = await fetch(`${this.relayUrl}/health`, {
        method: 'GET',
        signal: AbortSignal.timeout(3500),
      });
      if (!res.ok) {
        throw new Error(`HTTP ${res.status}`);
      }
      if (this.status === 'connected') {
        const lastOkMs = this.lastPollOkAt ? Date.parse(this.lastPollOkAt) : 0;
        const isStale = !Number.isFinite(lastOkMs) || (Date.now() - lastOkMs) > 28000;
        if (this.consecutiveErrors > 0 || this.connectionState !== 'online' || isStale) {
          try { this._pollAbort?.abort(); } catch {}
          await new Promise((r) => setTimeout(r, 350));
        }
      }
      return { ok: true, reachable: true };
    } catch {
      if (this.status === 'connected') {
        this.connectionState = 'offline';
        this.consecutiveErrors = Math.max(this.consecutiveErrors + 1, 2);
        this.lastPollError = MSG_NETWORK_OFFLINE;
        try { this._pollAbort?.abort(); } catch {}
        this._emitState();
      }
      return { ok: false, reachable: false, error: MSG_NETWORK_OFFLINE };
    }
  }

  async _runPollLoop() {
    const activeCode = this.code;
    const activeToken = this.clientToken;
    const activeRelay = this.relayUrl;
    const activeMode = this.mode;

    while (!this._stopping && this.status === 'connected' && this.code === activeCode) {
      if (this.expiresAt) {
        const expMs = Date.parse(this.expiresAt);
        if (Number.isFinite(expMs) && Date.now() >= expMs) {
          appendAudit(`SESSION_EXPIRED_LOCAL code=${activeCode}`);
          this._resetToIdle();
          this.lastError = 'Sessione scaduta.';
          this._emitState();
          this.emit('ended', { reason: 'expired_local' });
          return;
        }
      }

      try {
        this._pollAbort = new AbortController();
        const timeoutId = setTimeout(() => this._pollAbort?.abort(), 35000);
        let pollRes;
        try {
          pollRes = await fetch(`${activeRelay}/api/session/${encodeURIComponent(activeCode)}/poll`, {
            method: 'GET',
            headers: { 'X-Client-Token': activeToken },
            signal: this._pollAbort.signal,
          });
        } finally {
          clearTimeout(timeoutId);
          this._pollAbort = null;
        }

        if (this._stopping) break;

        if (pollRes.status === 410 || pollRes.status === 401) {
          appendAudit(`SESSION_ENDED code=${activeCode} status=${pollRes.status}`);
          this._resetToIdle();
          this.emit('ended', { reason: pollRes.status === 410 ? 'closed_or_expired' : 'unauthorized', status: pollRes.status });
          return;
        }

        if (!pollRes.ok) {
          this.consecutiveErrors += 1;
          this.connectionState = this.consecutiveErrors >= 2 ? 'offline' : 'reconnecting';
          this.lastPollError = this.consecutiveErrors >= 2 ? MSG_NETWORK_OFFLINE : MSG_NETWORK_RECONNECTING;
          this._emitState();
          await new Promise((r) => setTimeout(r, this.consecutiveErrors >= 3 ? 3000 : 2000));
          continue;
        }

        this.lastPollOkAt = new Date().toISOString();
        if (this.consecutiveErrors > 0 || this.connectionState !== 'online' || this.lastPollError) {
          this.consecutiveErrors = 0;
          this.connectionState = 'online';
          this.lastPollError = null;
          this._emitState();
        }

        const data = await pollRes.json();
        const commands = Array.isArray(data.commands) ? data.commands : [];

        for (const cmd of commands) {
          if (this._stopping) break;
          const now = new Date();
          const ts = now.toISOString();
          const timeLabel = now.toLocaleTimeString('it-IT', { hour: '2-digit', minute: '2-digit', second: '2-digit' });
          let ok = true;
          let result = null;
          let error = null;
          try {
            result = await dispatchRpc(cmd, activeMode);
          } catch (err) {
            ok = false;
            error = err?.message || String(err);
          }

          this.commandCount += 1;
          appendAudit(`CMD code=${activeCode} method=${cmd.method} ok=${ok}${error ? ` err=${error}` : ''}`);
          this._recordEvent({
            ts,
            timeLabel,
            method: cmd.method,
            label: METHOD_LABELS_IT[cmd.method] || cmd.method,
            ok,
            error,
          });

          try {
            await fetch(`${activeRelay}/api/session/${encodeURIComponent(activeCode)}/reply`, {
              method: 'POST',
              headers: {
                'Content-Type': 'application/json',
                'X-Client-Token': activeToken,
              },
              body: JSON.stringify({ id: cmd.id, ok, result, error }),
              signal: AbortSignal.timeout(15000),
            });
          } catch {
            // ignore reply network failure; loop continues
          }
        }
      } catch {
        if (this._stopping) break;
        this.consecutiveErrors += 1;
        this.connectionState = this.consecutiveErrors >= 2 ? 'offline' : 'reconnecting';
        this.lastPollError = this.consecutiveErrors >= 2 ? MSG_NETWORK_OFFLINE : MSG_NETWORK_RECONNECTING;
        this._emitState();
        await new Promise((r) => setTimeout(r, this.consecutiveErrors >= 3 ? 3000 : 2000));
      }
    }
  }

  _resetToIdle() {
    this.status = 'idle';
    this.connectionState = 'idle';
    this.consecutiveErrors = 0;
    this.lastPollOkAt = null;
    this.lastPollError = null;
    this.code = null;
    this.clientToken = null;
    this.startedAt = null;
    this.expiresAt = null;
    this._emitState();
  }

  async stop(reason = 'user_stop') {
    if (this._stopping) return this.getSnapshot();
    const prevCode = this.code;
    const prevToken = this.clientToken;
    const prevRelay = this.relayUrl;

    this._stopping = true;
    try {
      this._pollAbort?.abort();
    } catch {
      // ignore
    }

    if (prevCode && prevToken) {
      appendAudit(`SESSION_CLOSE code=${prevCode} reason=${reason}`);
      try {
        await fetch(`${prevRelay}/api/session/${encodeURIComponent(prevCode)}/close`, {
          method: 'POST',
          headers: { 'X-Client-Token': prevToken },
          signal: AbortSignal.timeout(3000),
        });
      } catch {
        // ignore network errors on close
      }
    }

    this._resetToIdle();
    this._stopping = false;
    this.emit('stopped', { reason });
    return this.getSnapshot();
  }
}
