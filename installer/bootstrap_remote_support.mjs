#!/usr/bin/env node
/**
 * Back-Office Agents Suite — Remote Support Bootstrap (Pre-Install, Zero-Dipendenze)
 * Runs on Node 20+ (portable signed OpenJS node.exe in installer/packages/node_portable/node.exe
 * or system node.exe). No npm packages required.
 * Fully compatible with the Cloudflare relay (backoffice-remote-support) and rs_* MCP tools.
 */

import { execFile, spawn } from 'node:child_process';
import fs from 'node:fs';
import http from 'node:http';
import net from 'node:net';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const ENGINE_ROOT = path.resolve(__dirname, '..');
const UI_HTML_PATH = path.join(__dirname, 'ui', 'remote_bootstrap.html');
const ICON_ICO_PATH = path.join(__dirname, 'ui', 'icon_bootstrap.ico');
const ICON_PNG_PATH = path.join(__dirname, 'ui', 'icon_bootstrap.png');
const IDENTITY_SCRIPT_PATH = path.join(__dirname, 'set_window_identity.ps1');
const DEFAULT_RELAY_URL = 'https://backoffice-remote-support.sgaia.workers.dev';

function resolveTempDir() {
  for (const c of [process.env.TEMP, process.env.TMP, process.env.LOCALAPPDATA ? path.join(process.env.LOCALAPPDATA, 'Temp') : '']) {
    const trimmed = String(c || '').trim();
    if (trimmed) {
      try {
        if (fs.existsSync(trimmed) && fs.statSync(trimmed).isDirectory()) return trimmed;
      } catch {}
    }
  }
  return os.tmpdir();
}

const TEMP_DIR = resolveTempDir();
const INSTALLER_LOG_PATH = path.join(TEMP_DIR, 'BackOfficeInstaller.log');
const STATE_FILE_PATH = path.join(TEMP_DIR, 'backoffice_remote_bootstrap_state.json');

const METHOD_LABELS_IT = {
  ping: 'Verifica connessione',
  sys_audit: 'Controllo stato sistema (pre-install)',
  list_conversations: 'Elenco chat recenti',
  read_transcript: 'Lettura registro chat',
  fs_list: 'Esplorazione cartella',
  fs_read: 'Lettura file',
  shell_exec: 'Esecuzione comando PowerShell',
  screenshot: 'Acquisizione schermata',
};

const SENSITIVE_PATTERNS = [
  /(^|[\\/])secrets\.key$/i,
  /(^|[\\/])secrets\.enc$/i,
  /(^|[\\/])[^\\/]*token[^\\/]*\.json$/i,
  /(^|[\\/])credentials\.json$/i,
  /(^|[\\/])client_secret[^\\/]*\.json$/i,
  /(^|[\\/])email_accounts\.json$/i,
  /(^|[\\/])\.env(\..+)?$/i,
  /(^|[\\/])\.backoffice_remote_support\.json$/i,
];

function parseArgs(argv) {
  const opts = {
    port: 0,
    mode: 'full',
    relayUrl: DEFAULT_RELAY_URL,
    autoStart: false,
    noBrowser: false,
  };
  for (let i = 0; i < argv.length; i++) {
    const a = String(argv[i] || '');
    const low = a.toLowerCase();
    if (low === '--port' || low === '-port') {
      opts.port = Number(argv[++i]) || 0;
    } else if (low === '--mode' || low === '-mode') {
      const m = String(argv[++i] || '').toLowerCase();
      opts.mode = m === 'read_only' ? 'read_only' : 'full';
    } else if (low === '--relay' || low === '-relay') {
      const r = String(argv[++i] || '').trim().replace(/\/+$/, '');
      if (r) opts.relayUrl = r;
    } else if (low === '--auto-start' || low === '-autostart') {
      opts.autoStart = true;
    } else if (low === '--no-browser' || low === '-nobrowser') {
      opts.noBrowser = true;
    }
  }
  return opts;
}

const OPTS = parseArgs(process.argv.slice(2));

const state = {
  status: 'idle', // idle | connecting | connected | error
  connectionState: 'idle', // idle | online | reconnecting | offline
  code: null,
  clientToken: null,
  mode: OPTS.mode,
  relayUrl: OPTS.relayUrl,
  startedAt: null,
  expiresAt: null,
  lastError: null,
  commandCount: 0,
  events: [],
  stopping: false,
  port: 0,
  url: '',
  pollAbort: null,
  consecutiveErrors: 0,
};

function writeStateFile() {
  try {
    const payload = {
      pid: process.pid,
      port: state.port,
      url: state.url,
      status: state.status,
      connectionState: state.connectionState,
      code: state.code,
      mode: state.mode,
      relayUrl: state.relayUrl,
      startedAt: state.startedAt,
      expiresAt: state.expiresAt,
      logFile: INSTALLER_LOG_PATH,
    };
    const tmp = `${STATE_FILE_PATH}.${process.pid}.tmp`;
    fs.writeFileSync(tmp, JSON.stringify(payload), 'utf8');
    fs.renameSync(tmp, STATE_FILE_PATH);
  } catch {
    try {
      fs.writeFileSync(STATE_FILE_PATH, JSON.stringify({
        pid: process.pid, port: state.port, url: state.url, status: state.status,
        connectionState: state.connectionState, code: state.code, mode: state.mode,
        relayUrl: state.relayUrl, startedAt: state.startedAt, expiresAt: state.expiresAt,
        logFile: INSTALLER_LOG_PATH,
      }), 'utf8');
    } catch {}
  }
}

function clearStateFile() {
  try {
    if (!fs.existsSync(STATE_FILE_PATH)) return;
    const raw = fs.readFileSync(STATE_FILE_PATH, 'utf8').replace(/^\uFEFF/, '');
    const cur = JSON.parse(raw);
    if (Number(cur?.pid) === process.pid) fs.unlinkSync(STATE_FILE_PATH);
  } catch {}
}

function getSnapshot() {
  return {
    ok: true,
    status: state.status,
    active: state.status === 'connected',
    connectionState: state.connectionState,
    code: state.code,
    mode: state.mode,
    relayUrl: state.relayUrl,
    startedAt: state.startedAt,
    expiresAt: state.expiresAt,
    hostname: os.hostname(),
    username: os.userInfo().username,
    psVersion: `Node ${process.version}`,
    engineDir: ENGINE_ROOT,
    commandCount: state.commandCount,
    events: state.events.slice(-40),
    lastError: state.lastError,
    logFile: INSTALLER_LOG_PATH,
    pid: process.pid,
    port: state.port,
    url: state.url,
  };
}

function truncateText(text, maxBytes) {
  const s = String(text ?? '');
  const buf = Buffer.from(s, 'utf8');
  if (buf.length <= maxBytes) return s;
  return `${buf.subarray(0, maxBytes).toString('utf8')}\n...[truncated ${buf.length - maxBytes} bytes]`;
}

function expandPath(rawPath) {
  if (!rawPath) {
    const bo = path.join(os.homedir(), 'BackOffice');
    return fs.existsSync(bo) ? bo : TEMP_DIR;
  }
  let p = String(rawPath).trim();
  if (p === '~' || p.startsWith('~/') || p.startsWith('~\\')) {
    p = path.join(os.homedir(), p.slice(1));
  }
  p = p.replace(/%([^%]+)%/g, (_, name) => process.env[name] ?? `%${name}%`);
  return path.isAbsolute(p) ? path.normalize(p) : path.resolve(os.homedir(), p);
}

function isSensitivePath(resolvedPath) {
  return SENSITIVE_PATTERNS.some((re) => re.test(resolvedPath));
}

function execAsync(file, args, options = {}) {
  return new Promise((resolve) => {
    execFile(
      file,
      args,
      {
        windowsHide: true,
        maxBuffer: 2 * 1024 * 1024,
        timeout: options.timeoutMs || 25000,
        cwd: options.cwd || os.homedir(),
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

async function runPowerShell(command, cwd = '', timeoutSec = 25) {
  const tSec = Math.min(Math.max(Number(timeoutSec) || 25, 2), 50);
  const workDir = cwd ? expandPath(cwd) : os.homedir();
  const safeCwd = fs.existsSync(workDir) ? workDir : os.homedir();
  const wrapped = `[Console]::OutputEncoding=[System.Text.Encoding]::UTF8; $OutputEncoding=[System.Text.Encoding]::UTF8; ${command}`;
  const res = await execAsync(
    'powershell.exe',
    ['-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-Command', wrapped],
    { timeoutMs: tSec * 1000, cwd: safeCwd }
  );
  return {
    cwd: safeCwd,
    exitCode: res.exitCode,
    timedOut: res.timedOut,
    stdout: truncateText(res.stdout, 24000),
    stderr: truncateText(res.stderr, 24000),
  };
}

async function probeUrl(url, timeoutMs = 2000) {
  try {
    const res = await fetch(url, { signal: AbortSignal.timeout(timeoutMs) });
    return { online: res.ok, status: res.status };
  } catch (err) {
    return { online: false, error: err?.message || 'unreachable' };
  }
}

function findExeQuick(names, candidates = []) {
  for (const c of candidates) {
    if (c && fs.existsSync(c)) {
      try {
        if (fs.statSync(c).isFile()) return c;
      } catch {}
    }
  }
  const pathDirs = String(process.env.PATH || '').split(path.delimiter).filter(Boolean);
  for (const d of pathDirs) {
    if (/Microsoft\\WindowsApps/i.test(d)) continue;
    for (const n of names) {
      const full = path.join(d, n);
      if (fs.existsSync(full)) {
        try {
          if (fs.statSync(full).isFile()) return full;
        } catch {}
      }
    }
  }
  return null;
}

function getInstallerLogInfo(tailLines = 40) {
  if (!fs.existsSync(INSTALLER_LOG_PATH)) {
    return { path: INSTALLER_LOG_PATH, exists: false, sizeBytes: 0, lastWriteIso: null, tail: [] };
  }
  try {
    const st = fs.statSync(INSTALLER_LOG_PATH);
    const raw = fs.readFileSync(INSTALLER_LOG_PATH, 'utf8');
    const lines = raw.split(/\r?\n/);
    const tail = lines.slice(Math.max(lines.length - tailLines, 0));
    return {
      path: INSTALLER_LOG_PATH,
      exists: true,
      sizeBytes: st.size,
      lastWriteIso: st.mtime.toISOString(),
      tail,
    };
  } catch {
    return { path: INSTALLER_LOG_PATH, exists: true, sizeBytes: 0, lastWriteIso: null, tail: [] };
  }
}

function detectUserRepoDir() {
  const parent = path.dirname(ENGINE_ROOT);
  try {
    const entries = fs.readdirSync(parent, { withFileTypes: true });
    for (const e of entries) {
      if (e.isDirectory() && e.name.startsWith('back-office-utente-')) {
        return path.join(parent, e.name);
      }
    }
  } catch {}
  return null;
}

async function handleSysAudit() {
  const [s3016, s3055] = await Promise.all([
    probeUrl('http://127.0.0.1:3016/api/list-docs', 2000),
    probeUrl('http://127.0.0.1:3055/health', 2000),
  ]);

  const pf = process.env.ProgramFiles || 'C:\\Program Files';
  const pf86 = process.env['ProgramFiles(x86)'] || 'C:\\Program Files (x86)';
  const localApp = process.env.LOCALAPPDATA || path.join(os.homedir(), 'AppData', 'Local');

  const gitExe = findExeQuick(['git.exe'], [
    path.join(pf, 'Git', 'cmd', 'git.exe'),
    path.join(localApp, 'Programs', 'Git', 'cmd', 'git.exe'),
  ]);
  const pyExe = findExeQuick(['python.exe'], [
    path.join(localApp, 'Programs', 'Python', 'Python312', 'python.exe'),
    path.join(localApp, 'Programs', 'Python', 'Python311', 'python.exe'),
    path.join(pf, 'Python312', 'python.exe'),
  ]);
  const nodeExe = findExeQuick(['node.exe'], [
    path.join(pf, 'nodejs', 'node.exe'),
    path.join(localApp, 'Programs', 'nodejs', 'node.exe'),
  ]);
  const ahkExe = findExeQuick(['AutoHotkey64.exe', 'AutoHotkey.exe'], [
    path.join(localApp, 'Programs', 'AutoHotkey', 'v2', 'AutoHotkey64.exe'),
    path.join(pf, 'AutoHotkey', 'v2', 'AutoHotkey64.exe'),
  ]);
  const agyExe = findExeQuick(['Antigravity.exe', 'antigravity.exe'], [
    path.join(localApp, 'Programs', 'Antigravity', 'Antigravity.exe'),
    path.join(pf, 'Antigravity', 'Antigravity.exe'),
  ]);
  const chromeExe = findExeQuick(['chrome.exe'], [
    path.join(pf, 'Google', 'Chrome', 'Application', 'chrome.exe'),
    path.join(pf86, 'Google', 'Chrome', 'Application', 'chrome.exe'),
  ]);
  const gdriveExe = findExeQuick(['GoogleDriveFS.exe'], [
    path.join(pf, 'Google', 'Drive File Stream', 'GoogleDriveFS.exe'),
  ]);

  let engineGit = { status: 'not_installed', head: '' };
  if (gitExe && fs.existsSync(path.join(ENGINE_ROOT, '.git'))) {
    const [h, st] = await Promise.all([
      execAsync(gitExe, ['rev-parse', '--short', 'HEAD'], { timeoutMs: 5000, cwd: ENGINE_ROOT }),
      execAsync(gitExe, ['status', '-sb'], { timeoutMs: 5000, cwd: ENGINE_ROOT }),
    ]);
    engineGit = { head: h.stdout.trim(), status: truncateText(st.stdout.trim(), 2000) };
  }

  let userRepo = null;
  const userRepoDir = detectUserRepoDir();
  if (gitExe && userRepoDir && fs.existsSync(path.join(userRepoDir, '.git'))) {
    const [h, st] = await Promise.all([
      execAsync(gitExe, ['rev-parse', '--short', 'HEAD'], { timeoutMs: 5000, cwd: userRepoDir }),
      execAsync(gitExe, ['status', '-sb'], { timeoutMs: 5000, cwd: userRepoDir }),
    ]);
    userRepo = { path: userRepoDir, head: h.stdout.trim(), status: truncateText(st.stdout.trim(), 2000) };
  }

  return {
    hostname: os.hostname(),
    username: os.userInfo().username,
    osVersion: `${os.type()} ${os.release()} (${os.arch()})`,
    bootstrapMode: true,
    engineDir: ENGINE_ROOT,
    nodeVersion: `bootstrap-${process.version}`,
    sidecars: {
      docx_preview_3016: s3016,
      docs_sidecar_3055: s3055,
    },
    prerequisites: {
      git: { installed: Boolean(gitExe), path: gitExe },
      python: { installed: Boolean(pyExe), path: pyExe },
      node: { installed: Boolean(nodeExe), path: nodeExe },
      ahk: { installed: Boolean(ahkExe), path: ahkExe },
      antigravity: { installed: Boolean(agyExe), path: agyExe },
      chrome: { installed: Boolean(chromeExe), path: chromeExe },
      gdrive: { installed: Boolean(gdriveExe), path: gdriveExe },
    },
    installerLog: getInstallerLogInfo(40),
    engineGit,
    userRepo,
  };
}

function handleListConversations(params) {
  const limit = Math.min(Math.max(Number(params?.limit) || 15, 1), 50);
  const brainDir = path.join(os.homedir(), '.gemini', 'antigravity', 'brain');
  if (!fs.existsSync(brainDir)) {
    return { brainDir, totalFound: 0, conversations: [] };
  }
  const results = [];
  for (const e of fs.readdirSync(brainDir, { withFileTypes: true })) {
    if (!e.isDirectory()) continue;
    const logsDir = path.join(brainDir, e.name, '.system_generated', 'logs');
    const compactPath = path.join(logsDir, 'transcript.jsonl');
    if (!fs.existsSync(compactPath)) continue;
    try {
      const st = fs.statSync(compactPath);
      results.push({
        conversationId: e.name,
        mtimeMs: st.mtimeMs,
        mtimeIso: st.mtime.toISOString(),
        sizeBytes: st.size,
        hasFullTranscript: fs.existsSync(path.join(logsDir, 'transcript_full.jsonl')),
      });
    } catch {}
  }
  results.sort((a, b) => b.mtimeMs - a.mtimeMs);
  return {
    brainDir,
    totalFound: results.length,
    conversations: results.slice(0, limit).map(({ mtimeMs, ...rest }) => rest),
  };
}

function handleReadTranscript(params) {
  const convId = String(params?.conversationId || '').trim();
  if (!/^[a-zA-Z0-9_-]+$/.test(convId)) throw new Error('invalid_conversation_id');
  const fileName = params?.full ? 'transcript_full.jsonl' : 'transcript.jsonl';
  const targetPath = path.join(os.homedir(), '.gemini', 'antigravity', 'brain', convId, '.system_generated', 'logs', fileName);
  if (!fs.existsSync(targetPath)) throw new Error(`transcript_not_found: ${fileName}`);
  const lines = fs.readFileSync(targetPath, 'utf8').split(/\r?\n/).filter((l) => l.length > 0);
  const totalLines = lines.length;
  const maxBytes = Math.min(Math.max(Number(params?.maxBytes) || 40000, 1000), 120000);
  let selected; let fromLine; let toLine;
  if (params?.startLine !== undefined || params?.endLine !== undefined) {
    fromLine = Math.max(Number(params.startLine) || 1, 1);
    toLine = Math.min(Number(params.endLine) || totalLines, totalLines);
    selected = lines.slice(fromLine - 1, toLine);
  } else {
    const tail = Math.min(Math.max(Number(params?.tailLines) || 40, 1), 300);
    const startIdx = Math.max(totalLines - tail, 0);
    selected = lines.slice(startIdx);
    fromLine = startIdx + 1;
    toLine = totalLines;
  }
  return { conversationId: convId, file: fileName, totalLines, fromLine, toLine, content: truncateText(selected.join('\n'), maxBytes) };
}

function handleFsList(params) {
  const resolved = expandPath(params?.path);
  if (!fs.existsSync(resolved)) throw new Error(`path_not_found: ${resolved}`);
  if (!fs.statSync(resolved).isDirectory()) throw new Error(`not_a_directory: ${resolved}`);
  const items = fs.readdirSync(resolved, { withFileTypes: true }).slice(0, 200).map((e) => {
    const full = path.join(resolved, e.name);
    let size = 0; let mtimeIso = null;
    try {
      const s = fs.statSync(full);
      size = s.size;
      mtimeIso = s.mtime.toISOString();
    } catch {}
    return { name: e.name, isDir: e.isDirectory(), size, mtimeIso };
  });
  return { path: resolved, count: items.length, entries: items };
}

function handleFsRead(params) {
  const resolved = expandPath(params?.path);
  if (isSensitivePath(resolved)) throw new Error(`blocked_sensitive_file: ${path.basename(resolved)}`);
  if (!fs.existsSync(resolved)) throw new Error(`file_not_found: ${resolved}`);
  const st = fs.statSync(resolved);
  if (st.isDirectory()) throw new Error(`is_a_directory: ${resolved}`);
  const maxBytes = Math.min(Math.max(Number(params?.maxBytes) || 32000, 1000), 100000);
  const raw = fs.readFileSync(resolved, 'utf8');
  const lines = raw.split(/\r?\n/);
  const totalLines = lines.length;
  let text = raw; let fromLine = 1; let toLine = totalLines;
  if (params?.startLine !== undefined || params?.endLine !== undefined) {
    fromLine = Math.max(Number(params.startLine) || 1, 1);
    toLine = Math.min(Number(params.endLine) || totalLines, totalLines);
    text = lines.slice(fromLine - 1, toLine).join('\n');
  }
  return { path: resolved, totalLines, fromLine, toLine, sizeBytes: st.size, content: truncateText(text, maxBytes) };
}

async function handleScreenshot() {
  const outPath = path.join(TEMP_DIR, `rs_shot_${Date.now()}.jpg`);
  const localApp = process.env.LOCALAPPDATA || path.join(os.homedir(), 'AppData', 'Local');
  const pyExe = findExeQuick(['python.exe'], [
    path.join(localApp, 'Programs', 'Python', 'Python312', 'python.exe'),
    path.join(localApp, 'Programs', 'Python', 'Python311', 'python.exe'),
  ]);

  try {
    if (pyExe) {
      const pyCode = [
        'import sys',
        'from PIL import ImageGrab',
        'img = ImageGrab.grab(all_screens=True).convert("RGB")',
        'w, h = img.size',
        'if w > 1600: img = img.resize((1600, int(round(h * 1600.0 / w))))',
        'img.save(sys.argv[1], "JPEG", quality=75, optimize=True)',
        'print(f"{img.size[0]},{img.size[1]}")',
      ].join('\n');
      const r = await execAsync(pyExe, ['-c', pyCode, outPath], { timeoutMs: 15000 });
      if (r.exitCode === 0 && fs.existsSync(outPath)) {
        const buf = fs.readFileSync(outPath);
        const dims = r.stdout.trim().split(',');
        return { mimeType: 'image/jpeg', width: Number(dims[0]) || 0, height: Number(dims[1]) || 0, sizeBytes: buf.length, base64: buf.toString('base64') };
      }
    }

    const psShot = `Add-Type -AssemblyName System.Drawing,System.Windows.Forms; $b=[System.Windows.Forms.SystemInformation]::VirtualScreen; $bmp=New-Object System.Drawing.Bitmap($b.Width,$b.Height); $g=[System.Drawing.Graphics]::FromImage($bmp); $g.CopyFromScreen($b.Left,$b.Top,0,0,$bmp.Size); $t=$bmp; if($b.Width -gt 1600){$nw=1600;$nh=[int][Math]::Round($b.Height*(1600.0/$b.Width));$t=New-Object System.Drawing.Bitmap($nw,$nh);$g2=[System.Drawing.Graphics]::FromImage($t);$g2.DrawImage($bmp,0,0,$nw,$nh);$g2.Dispose()}; $c=[System.Drawing.Imaging.ImageCodecInfo]::GetImageEncoders()|Where-Object{$_.MimeType -eq 'image/jpeg'}|Select-Object -First 1; $ep=New-Object System.Drawing.Imaging.EncoderParameters(1); $ep.Param[0]=New-Object System.Drawing.Imaging.EncoderParameter([System.Drawing.Imaging.Encoder]::Quality,[long]75); $t.Save('${outPath.replace(/'/g, "''")}',$c,$ep); Write-Output "$($t.Width),$($t.Height)"; $g.Dispose(); if($t -ne $bmp){$t.Dispose()}; $bmp.Dispose()`;
    const rp = await execAsync('powershell.exe', ['-NoProfile', '-NonInteractive', '-Command', psShot], { timeoutMs: 15000 });
    if (rp.exitCode !== 0 || !fs.existsSync(outPath)) {
      throw new Error(`screenshot_failed: ${rp.stderr.trim() || rp.stdout.trim() || 'no_output'}`);
    }
    const buf = fs.readFileSync(outPath);
    const dims = rp.stdout.trim().split(',');
    return { mimeType: 'image/jpeg', width: Number(dims[0]) || 0, height: Number(dims[1]) || 0, sizeBytes: buf.length, base64: buf.toString('base64') };
  } finally {
    try { if (fs.existsSync(outPath)) fs.unlinkSync(outPath); } catch {}
  }
}

async function dispatchRpc(cmd, activeMode) {
  const { method, params } = cmd;
  switch (method) {
    case 'ping':
      return {
        pong: true,
        hostname: os.hostname(),
        username: os.userInfo().username,
        mode: activeMode,
        engineDir: ENGINE_ROOT,
        nodeVersion: `bootstrap-${process.version}`,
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
    case 'shell_exec': {
      if (activeMode !== 'full') throw new Error('permission_denied: session is in read_only mode');
      const command = String(params?.command || '').trim();
      if (!command) throw new Error('missing_command');
      return runPowerShell(command, params?.cwd || '', params?.timeoutSec || 25);
    }
    case 'screenshot':
      return handleScreenshot();
    default:
      throw new Error(`unknown_method: ${method}`);
  }
}

async function runPollLoop() {
  const activeCode = state.code;
  const activeToken = state.clientToken;
  const activeRelay = state.relayUrl;
  const activeMode = state.mode;

  while (!state.stopping && state.status === 'connected' && state.code === activeCode) {
    try {
      state.pollAbort = new AbortController();
      const timer = setTimeout(() => state.pollAbort?.abort(), 35000);
      let pollRes;
      try {
        pollRes = await fetch(`${activeRelay}/api/session/${encodeURIComponent(activeCode)}/poll`, {
          method: 'GET',
          headers: { 'X-Client-Token': activeToken },
          signal: state.pollAbort.signal,
        });
      } finally {
        clearTimeout(timer);
        state.pollAbort = null;
      }

      if (state.stopping) break;

      if (pollRes.status === 410 || pollRes.status === 401) {
        state.status = 'idle';
        state.connectionState = 'idle';
        state.code = null;
        state.clientToken = null;
        state.lastError = pollRes.status === 410 ? 'Sessione chiusa o scaduta.' : 'Sessione non autorizzata.';
        writeStateFile();
        break;
      }

      if (!pollRes.ok) {
        state.consecutiveErrors += 1;
        state.connectionState = state.consecutiveErrors >= 2 ? 'offline' : 'reconnecting';
        await new Promise((r) => setTimeout(r, state.consecutiveErrors >= 3 ? 3000 : 2000));
        continue;
      }

      state.consecutiveErrors = 0;
      state.connectionState = 'online';
      state.lastError = null;

      const data = await pollRes.json();
      const commands = Array.isArray(data?.commands) ? data.commands : [];
      for (const cmd of commands) {
        if (state.stopping) break;
        const now = new Date();
        let ok = true; let result = null; let error = null;
        try {
          result = await dispatchRpc(cmd, activeMode);
        } catch (err) {
          ok = false;
          error = err?.message || String(err);
        }
        state.commandCount += 1;
        state.events.push({
          ts: now.toISOString(),
          timeLabel: now.toLocaleTimeString('it-IT', { hour: '2-digit', minute: '2-digit', second: '2-digit' }),
          method: cmd.method,
          label: METHOD_LABELS_IT[cmd.method] || cmd.method,
          ok,
          error,
        });
        if (state.events.length > 50) state.events.splice(0, state.events.length - 50);

        try {
          await fetch(`${activeRelay}/api/session/${encodeURIComponent(activeCode)}/reply`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json', 'X-Client-Token': activeToken },
            body: JSON.stringify({ id: cmd.id, ok, result, error }),
            signal: AbortSignal.timeout(15000),
          });
        } catch {}
      }
    } catch {
      if (state.stopping) break;
      state.consecutiveErrors += 1;
      state.connectionState = state.consecutiveErrors >= 2 ? 'offline' : 'reconnecting';
      state.lastError = 'Connessione temporaneamente interrotta, riconnessione in corso…';
      await new Promise((r) => setTimeout(r, 2000));
    }
  }
}

async function startSession(mode, relayUrl) {
  if (state.status === 'connected' || state.status === 'connecting') return getSnapshot();
  const cleanMode = String(mode || 'full').toLowerCase() === 'read_only' ? 'read_only' : 'full';
  const cleanRelay = String(relayUrl || state.relayUrl || DEFAULT_RELAY_URL).trim().replace(/\/+$/, '');

  state.status = 'connecting';
  state.mode = cleanMode;
  state.relayUrl = cleanRelay;
  state.lastError = null;
  state.code = null;
  state.clientToken = null;
  state.commandCount = 0;
  state.events = [];
  state.stopping = false;
  state.consecutiveErrors = 0;

  try {
    const res = await fetch(`${cleanRelay}/api/session/open`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        hostname: os.hostname(),
        username: os.userInfo().username,
        platform: 'win32-bootstrap',
        engineDir: ENGINE_ROOT,
        nodeVersion: `bootstrap-${process.version}`,
        mode: cleanMode,
      }),
      signal: AbortSignal.timeout(12000),
    });
    if (!res.ok) throw new Error(`Impossibile aprire la sessione (HTTP ${res.status}).`);
    const data = await res.json();
    if (!data?.code || !data?.clientToken) throw new Error('Risposta del server di assistenza incompleta.');

    state.code = data.code;
    state.clientToken = data.clientToken;
    state.startedAt = new Date().toISOString();
    state.expiresAt = data.expiresAt || null;
    state.status = 'connected';
    state.connectionState = 'online';
    state.lastError = null;
    writeStateFile();

    runPollLoop().catch(() => {});
    return getSnapshot();
  } catch (err) {
    state.status = 'error';
    state.connectionState = 'offline';
    state.lastError = err?.message || String(err);
    writeStateFile();
    throw err;
  }
}

async function stopSession() {
  const code = state.code;
  const token = state.clientToken;
  const relay = state.relayUrl;
  state.stopping = true;
  try { state.pollAbort?.abort(); } catch {}
  if (code && token) {
    try {
      await fetch(`${relay}/api/session/${encodeURIComponent(code)}/close`, {
        method: 'POST',
        headers: { 'X-Client-Token': token, 'Content-Type': 'application/json' },
        body: '{}',
        signal: AbortSignal.timeout(5000),
      });
    } catch {}
  }
  state.status = 'idle';
  state.connectionState = 'idle';
  state.code = null;
  state.clientToken = null;
  state.startedAt = null;
  state.expiresAt = null;
  state.lastError = null;
  writeStateFile();
  return getSnapshot();
}

function sendJson(res, statusCode, payload) {
  const body = Buffer.from(JSON.stringify(payload), 'utf8');
  res.writeHead(statusCode, {
    'Content-Type': 'application/json; charset=utf-8',
    'Cache-Control': 'no-store',
    'Content-Length': body.length,
  });
  res.end(body);
}

function readBody(req) {
  return new Promise((resolve, reject) => {
    const chunks = [];
    req.on('data', (c) => chunks.push(c));
    req.on('end', () => resolve(Buffer.concat(chunks).toString('utf8')));
    req.on('error', reject);
  });
}

function checkPortFree(port) {
  return new Promise((resolve) => {
    const srv = net.createServer();
    srv.once('error', () => resolve(false));
    srv.once('listening', () => srv.close(() => resolve(true)));
    srv.listen(port, '127.0.0.1');
  });
}

async function findFreePort(preferred) {
  if (preferred > 0) return preferred;
  for (let p = 18960; p <= 18999; p++) {
    if (await checkPortFree(p)) return p;
  }
  throw new Error('Nessuna porta libera nel range 18960..18999.');
}

function applyWindowIdentity(pid, wait = false) {
  if (!fs.existsSync(IDENTITY_SCRIPT_PATH)) return Promise.resolve();
  try {
    // IMPORTANT: detached: false on Windows! Node's detached: true sets
    // DETACHED_PROCESS, causing Windows PowerShell 5.1 ConsoleHost to exit
    // immediately with code 0 without running set_window_identity.ps1.
    const p = spawn(
      'powershell.exe',
      [
        '-NoProfile', '-ExecutionPolicy', 'Bypass', '-WindowStyle', 'Hidden',
        '-File', IDENTITY_SCRIPT_PATH,
        '-TargetPid', String(pid || 0),
        '-TitleMatch', 'Assistenza Remota Bootstrap',
        '-AppId', 'BackOffice.RemoteBootstrap',
        '-DisplayName', 'Assistenza Remota',
        '-IconPath', ICON_ICO_PATH,
      ],
      { detached: false, stdio: 'ignore', windowsHide: true }
    );
    if (!wait) {
      p.unref();
      return Promise.resolve();
    }
    return new Promise((resolve) => {
      const done = () => {
        clearTimeout(timer);
        resolve();
      };
      const timer = setTimeout(done, 15000);
      if (timer.unref) timer.unref();
      p.once('exit', done);
      p.once('error', done);
    });
  } catch {
    return Promise.resolve();
  }
}

async function launchBrowser(url, waitIdentity = false) {
  const pf = process.env.ProgramFiles || 'C:\\Program Files';
  const pf86 = process.env['ProgramFiles(x86)'] || 'C:\\Program Files (x86)';
  const edge = findExeQuick(['msedge.exe'], [
    path.join(pf86, 'Microsoft', 'Edge', 'Application', 'msedge.exe'),
    path.join(pf, 'Microsoft', 'Edge', 'Application', 'msedge.exe'),
  ]);
  if (edge) {
    const profileDir = path.join(os.tmpdir(), 'BackOfficeBootstrapEdge');
    const c = spawn(edge, [`--app=${url}`, '--window-size=640,740', '--window-position=60,20', `--user-data-dir=${profileDir}`, '--no-first-run', '--disable-default-apps'], { detached: true, stdio: 'ignore' });
    c.unref();
    await applyWindowIdentity(c.pid, waitIdentity);
    return;
  }
  const chrome = findExeQuick(['chrome.exe'], [
    path.join(pf, 'Google', 'Chrome', 'Application', 'chrome.exe'),
    path.join(pf86, 'Google', 'Chrome', 'Application', 'chrome.exe'),
  ]);
  if (chrome) {
    const profileDir = path.join(os.tmpdir(), 'BackOfficeBootstrapChrome');
    const c = spawn(chrome, [`--app=${url}`, '--window-size=640,740', '--window-position=60,20', `--user-data-dir=${profileDir}`, '--no-first-run', '--disable-default-apps'], { detached: true, stdio: 'ignore' });
    c.unref();
    await applyWindowIdentity(c.pid, waitIdentity);
    return;
  }
  const c = spawn('cmd.exe', ['/c', 'start', '', url], { detached: true, stdio: 'ignore', windowsHide: true });
  c.unref();
}

async function tryReuseExistingInstance() {
  if (OPTS.port !== 0 || OPTS.noBrowser) return false;
  try {
    if (!fs.existsSync(STATE_FILE_PATH)) return false;
    const raw = fs.readFileSync(STATE_FILE_PATH, 'utf8').replace(/^\uFEFF/, '');
    const cur = JSON.parse(raw);
    const pid = Number(cur?.pid);
    const existingUrl = String(cur?.url || '');
    if (!pid || !existingUrl) return false;
    try {
      process.kill(pid, 0);
    } catch {
      return false;
    }
    const statusUrl = existingUrl.endsWith('/') ? `${existingUrl}api/status` : `${existingUrl}/api/status`;
    const res = await fetch(statusUrl, { signal: AbortSignal.timeout(1500) });
    if (!res.ok) return false;
    const snap = await res.json();
    if (!snap || snap.ok !== true) return false;
    process.stdout.write(`BACKOFFICE_BOOTSTRAP_READY ${existingUrl} code=${snap.code || ''} reused=true\n`);
    await launchBrowser(existingUrl, true);
    return true;
  } catch {
    return false;
  }
}

async function main() {
  if (!fs.existsSync(UI_HTML_PATH)) {
    throw new Error(`UI bootstrap mancante: ${UI_HTML_PATH}`);
  }

  if (await tryReuseExistingInstance()) {
    return;
  }

  const port = await findFreePort(OPTS.port);
  const url = `http://127.0.0.1:${port}/`;
  state.port = port;
  state.url = url;

  const server = http.createServer(async (req, res) => {
    const parsedUrl = new URL(req.url || '/', url);
    const pathname = parsedUrl.pathname;

    try {
      if (req.method === 'OPTIONS') {
        res.writeHead(204);
        res.end();
        return;
      }
      if (req.method === 'GET' && pathname === '/favicon.ico') {
        if (fs.existsSync(ICON_ICO_PATH)) {
          const buf = fs.readFileSync(ICON_ICO_PATH);
          res.writeHead(200, { 'Content-Type': 'image/x-icon', 'Cache-Control': 'no-store', 'Content-Length': buf.length });
          res.end(buf);
        } else {
          res.writeHead(204);
          res.end();
        }
        return;
      }
      if (req.method === 'GET' && pathname === '/favicon.png') {
        if (fs.existsSync(ICON_PNG_PATH)) {
          const buf = fs.readFileSync(ICON_PNG_PATH);
          res.writeHead(200, { 'Content-Type': 'image/png', 'Cache-Control': 'no-store', 'Content-Length': buf.length });
          res.end(buf);
        } else {
          res.writeHead(404);
          res.end();
        }
        return;
      }
      if (req.method === 'GET' && pathname === '/manifest.webmanifest') {
        const buf = Buffer.from(JSON.stringify({
          name: 'Assistenza Remota Bootstrap',
          short_name: 'Assistenza',
          display: 'standalone',
          start_url: '/',
          icons: [{ src: '/favicon.png', sizes: '128x128', type: 'image/png' }],
        }), 'utf8');
        res.writeHead(200, { 'Content-Type': 'application/manifest+json; charset=utf-8', 'Cache-Control': 'no-store', 'Content-Length': buf.length });
        res.end(buf);
        return;
      }
      if (req.method === 'GET' && (pathname === '/' || pathname === '/index.html')) {
        const html = fs.readFileSync(UI_HTML_PATH);
        res.writeHead(200, {
          'Content-Type': 'text/html; charset=utf-8',
          'Cache-Control': 'no-store',
          'Content-Length': html.length,
        });
        res.end(html);
        return;
      }
      if (req.method === 'GET' && pathname === '/api/status') {
        sendJson(res, 200, getSnapshot());
        return;
      }
      if (req.method === 'POST' && pathname === '/api/start') {
        const raw = await readBody(req);
        const body = raw.trim() ? JSON.parse(raw) : {};
        const snap = await startSession(body.mode || OPTS.mode, body.relayUrl || OPTS.relayUrl);
        sendJson(res, 200, snap);
        return;
      }
      if (req.method === 'POST' && pathname === '/api/stop') {
        const snap = await stopSession();
        sendJson(res, 200, snap);
        return;
      }
      if (req.method === 'GET' && pathname === '/api/chat') {
        if (state.status !== 'connected' || !state.code) {
          sendJson(res, 200, { ok: true, latestSeq: 0, messages: [] });
          return;
        }
        const after = Math.max(Number(parsedUrl.searchParams.get('after')) || 0, 0);
        const cRes = await fetch(
          `${state.relayUrl}/api/session/${encodeURIComponent(state.code)}/chat?after=${after}`,
          { headers: { 'X-Client-Token': state.clientToken }, signal: AbortSignal.timeout(10000) }
        );
        const text = await cRes.text();
        res.writeHead(cRes.ok ? 200 : 502, { 'Content-Type': 'application/json; charset=utf-8', 'Cache-Control': 'no-store' });
        res.end(text);
        return;
      }
      if (req.method === 'POST' && pathname === '/api/chat/send') {
        if (state.status !== 'connected' || !state.code) {
          sendJson(res, 400, { ok: false, error: 'Sessione non attiva.' });
          return;
        }
        const raw = await readBody(req);
        const cRes = await fetch(
          `${state.relayUrl}/api/session/${encodeURIComponent(state.code)}/chat`,
          {
            method: 'POST',
            headers: { 'Content-Type': 'application/json', 'X-Client-Token': state.clientToken },
            body: raw,
            signal: AbortSignal.timeout(12000),
          }
        );
        const text = await cRes.text();
        res.writeHead(cRes.status || 502, { 'Content-Type': 'application/json; charset=utf-8', 'Cache-Control': 'no-store' });
        res.end(text);
        return;
      }
      if (req.method === 'POST' && pathname === '/api/chat/send-installer-log') {
        if (state.status !== 'connected' || !state.code) {
          sendJson(res, 400, { ok: false, error: 'Sessione non attiva.' });
          return;
        }
        const info = getInstallerLogInfo(100);
        const text = info.exists && info.tail.length > 0
          ? info.tail.join('\n')
          : `Log installer non ancora presente in: ${INSTALLER_LOG_PATH}`;
        const cRes = await fetch(
          `${state.relayUrl}/api/session/${encodeURIComponent(state.code)}/chat`,
          {
            method: 'POST',
            headers: { 'Content-Type': 'application/json', 'X-Client-Token': state.clientToken },
            body: JSON.stringify({ text, kind: 'log', label: 'Log Installer (ultime 100 righe)' }),
            signal: AbortSignal.timeout(12000),
          }
        );
        const respText = await cRes.text();
        res.writeHead(cRes.status || 502, { 'Content-Type': 'application/json; charset=utf-8', 'Cache-Control': 'no-store' });
        res.end(respText);
        return;
      }
      if (req.method === 'POST' && pathname === '/api/exec-local') {
        const raw = await readBody(req);
        const body = raw.trim() ? JSON.parse(raw) : {};
        const cmdText = String(body.command || '');
        const postToChat = body.postToChat !== false;
        if (!cmdText.trim()) {
          sendJson(res, 400, { ok: false, error: 'Comando vuoto.' });
          return;
        }
        const execRes = await runPowerShell(cmdText, '', 40);
        if (postToChat && state.status === 'connected' && state.code) {
          const parts = [`Exit code: ${execRes.exitCode}${execRes.timedOut ? ' (TIMEOUT)' : ''}`];
          if (execRes.stdout.trim()) parts.push(`--- STDOUT ---\n${execRes.stdout.trimEnd()}`);
          if (execRes.stderr.trim()) parts.push(`--- STDERR ---\n${execRes.stderr.trimEnd()}`);
          try {
            await fetch(
              `${state.relayUrl}/api/session/${encodeURIComponent(state.code)}/chat`,
              {
                method: 'POST',
                headers: { 'Content-Type': 'application/json', 'X-Client-Token': state.clientToken },
                body: JSON.stringify({ text: parts.join('\n'), kind: 'log', label: 'Output PowerShell locale' }),
                signal: AbortSignal.timeout(12000),
              }
            );
          } catch {}
        }
        sendJson(res, 200, { ok: true, ...execRes });
        return;
      }
      if (req.method === 'POST' && pathname === '/api/shutdown') {
        sendJson(res, 200, { ok: true, message: 'Chiusura assistenza remota.' });
        setTimeout(async () => {
          await stopSession();
          clearStateFile();
          server.close(() => process.exit(0));
          setTimeout(() => process.exit(0), 1000);
        }, 50);
        return;
      }
      sendJson(res, 404, { ok: false, error: `Endpoint non trovato: ${pathname}` });
    } catch (err) {
      sendJson(res, 500, { ok: false, error: err?.message || String(err) });
    }
  });

  await new Promise((resolve) => server.listen(port, '127.0.0.1', resolve));
  writeStateFile();

  if (OPTS.autoStart) {
    try {
      await startSession(OPTS.mode, OPTS.relayUrl);
    } catch {}
  }

  process.stdout.write(`BACKOFFICE_BOOTSTRAP_READY ${url} code=${state.code || ''}\n`);

  if (!OPTS.noBrowser) {
    launchBrowser(url);
  }

  const onSig = async () => {
    await stopSession();
    clearStateFile();
    process.exit(0);
  };
  process.on('SIGINT', onSig);
  process.on('SIGTERM', onSig);
}

main().catch((err) => {
  process.stderr.write(`[bootstrap] Fatal: ${err?.message || err}\n`);
  clearStateFile();
  process.exit(1);
});
