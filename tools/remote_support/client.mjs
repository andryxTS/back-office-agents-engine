#!/usr/bin/env node
/**
 * Back-Office Remote Support Client (PC Beta Tester / Cliente)
 * Zero external npm dependencies (Node 20+ native fetch).
 * Opt-in temporary session with read_only (default) or full (shell) permission mode.
 */

import { execFile } from 'node:child_process';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import readline from 'node:readline';
import { fileURLToPath } from 'node:url';

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const ENGINE_ROOT = path.resolve(__dirname, '..', '..');

const DEFAULT_RELAY_URL = 'https://backoffice-remote-support.sgaia.workers.dev';
const AUDIT_LOG_PATH = path.join(os.tmpdir(), 'backoffice_remote_support_audit.log');

const SENSITIVE_PATTERNS = [
  /(^|[\\/])secrets\.key$/i,
  /(^|[\\/])secrets\.enc$/i,
  /(^|[\\/])[^\\/]*token[^\\/]*\.json$/i,
  /(^|[\\/])credentials\.json$/i,
  /(^|[\\/])client_secret[^\\/]*\.json$/i,
  /(^|[\\/])email_accounts\.json$/i,
  /(^|[\\/])\.env(\..+)?$/i,
  /(^|[\\/])\.backoffice_remote_support\.json$/i
];

function parseArgs(argv) {
  const args = {
    mode: null,
    relayUrl: process.env.REMOTE_SUPPORT_RELAY_URL || DEFAULT_RELAY_URL,
    nonInteractive: false
  };
  for (let i = 2; i < argv.length; i++) {
    const a = argv[i];
    if (a === '--mode' && argv[i + 1]) {
      args.mode = argv[++i].toLowerCase();
    } else if (a.startsWith('--mode=')) {
      args.mode = a.slice('--mode='.length).toLowerCase();
    } else if (a === '--relay' && argv[i + 1]) {
      args.relayUrl = argv[++i];
    } else if (a.startsWith('--relay=')) {
      args.relayUrl = a.slice('--relay='.length);
    } else if (a === '--non-interactive') {
      args.nonInteractive = true;
    }
  }
  args.relayUrl = args.relayUrl.replace(/\/+$/, '');
  return args;
}

function appendAudit(line) {
  try {
    fs.appendFileSync(AUDIT_LOG_PATH, `[${new Date().toISOString()}] ${line}\n`, 'utf8');
  } catch {
    // ignore logging failures
  }
}

function expandPath(rawPath) {
  if (!rawPath) return ENGINE_ROOT;
  let p = String(rawPath).trim();
  if (p === '~' || p.startsWith('~/') || p.startsWith('~\\')) {
    p = path.join(os.homedir(), p.slice(1));
  }
  p = p.replace(/%([^%]+)%/g, (_, name) => process.env[name] ?? `%${name}%`);
  return path.isAbsolute(p) ? path.normalize(p) : path.resolve(ENGINE_ROOT, p);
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
        cwd: options.cwd || ENGINE_ROOT,
        encoding: 'utf8'
      },
      (err, stdout, stderr) => {
        resolve({
          exitCode: err && typeof err.code === 'number' ? err.code : err ? 1 : 0,
          timedOut: Boolean(err?.killed),
          stdout: String(stdout || ''),
          stderr: String(stderr || '')
        });
      }
    );
  });
}

function truncateText(text, maxBytes) {
  const buf = Buffer.from(String(text || ''), 'utf8');
  if (buf.length <= maxBytes) return String(text || '');
  return `${buf.subarray(0, maxBytes).toString('utf8')}\n...[truncated ${buf.length - maxBytes} bytes]`;
}

async function probeLocalHttp(url, timeoutMs = 3000) {
  try {
    const res = await fetch(url, { signal: AbortSignal.timeout(timeoutMs) });
    return { online: res.ok, status: res.status };
  } catch (err) {
    return { online: false, error: err?.message || 'unreachable' };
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
  } catch {
    // ignore
  }
  return null;
}

async function handleSysAudit() {
  const [sidecar3016, sidecar3055] = await Promise.all([
    probeLocalHttp('http://127.0.0.1:3016/api/list-docs', 3000),
    probeLocalHttp('http://127.0.0.1:3055/health', 3000)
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
      status: truncateText(uStatus.stdout.trim(), 2000)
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
        stderr: truncateText(res.stderr, 2000)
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
      docs_sidecar_3055: sidecar3055
    },
    engineGit: {
      head: engineGitHead.stdout.trim(),
      status: truncateText(engineGitStatus.stdout.trim(), 2000)
    },
    userRepo,
    setupAudit
  };
}

function handleListConversations(params) {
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
        hasFullTranscript: fs.existsSync(fullPath)
      });
    } catch {
      // ignore unreadable entry
    }
  }

  results.sort((a, b) => b.mtimeMs - a.mtimeMs);
  return {
    brainDir,
    totalFound: results.length,
    conversations: results.slice(0, limit).map(({ mtimeMs, ...rest }) => rest)
  };
}

function handleReadTranscript(params) {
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
    content
  };
}

function handleFsList(params) {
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
      mtimeIso
    };
  });
  return { path: resolved, count: items.length, entries: items };
}

function handleFsRead(params) {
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
    content: truncateText(text, maxBytes)
  };
}

async function handleShellExec(params, activeMode) {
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
    stderr: truncateText(res.stderr, 24000)
  };
}

async function handleScreenshot() {
  const outPath = path.join(os.tmpdir(), `rs_shot_${Date.now()}.jpg`);
  const pyCode = [
    'import sys',
    'from PIL import ImageGrab',
    'img = ImageGrab.grab(all_screens=True).convert("RGB")',
    'w, h = img.size',
    'if w > 1600: img = img.resize((1600, int(round(h * 1600.0 / w))))',
    'img.save(sys.argv[1], "JPEG", quality=75, optimize=True)',
    'print(f"{img.size[0]},{img.size[1]}")'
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
      base64: buf.toString('base64')
    };
  } finally {
    try {
      if (fs.existsSync(outPath)) fs.unlinkSync(outPath);
    } catch {
      // ignore cleanup error
    }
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
        nodeVersion: process.version,
        time: new Date().toISOString()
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

async function askModeInteractive() {
  console.log('');
  console.log('==============================================================');
  console.log('   ASSISTENZA REMOTA BACK-OFFICE SUITE (Sessione Temporanea)  ');
  console.log('==============================================================');
  console.log('Questa finestra apre una sessione sicura e temporanea (60 min)');
  console.log('per permettere al manutentore di verificare log e configurazione.');
  console.log('');
  const rl = readline.createInterface({ input: process.stdin, output: process.stdout });
  const answer = await new Promise((resolve) => {
    rl.question(
      'Premi INVIO per SOLA LETTURA (diagnostica/log/screenshot) oppure scrivi S per consentire anche interventi/terminale: ',
      (ans) => {
        rl.close();
        resolve(ans.trim().toLowerCase());
      }
    );
  });
  return answer === 's' || answer === 'si' || answer === 'sì' || answer === 'y' ? 'full' : 'read_only';
}

async function main() {
  const opts = parseArgs(process.argv);
  let mode = opts.mode;
  if (!mode) {
    mode = opts.nonInteractive ? 'read_only' : await askModeInteractive();
  }
  if (mode !== 'full' && mode !== 'read_only') {
    mode = 'read_only';
  }

  const openRes = await fetch(`${opts.relayUrl}/api/session/open`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      hostname: os.hostname(),
      username: os.userInfo().username,
      platform: `${process.platform}-${os.arch()}`,
      engineDir: ENGINE_ROOT,
      nodeVersion: process.version,
      mode
    }),
    signal: AbortSignal.timeout(10000)
  });

  if (!openRes.ok) {
    const txt = await openRes.text();
    console.error(`[ERRORE] Impossibile aprire la sessione (${openRes.status}): ${txt}`);
    process.exit(1);
  }

  const session = await openRes.json();
  const { code, clientToken, expiresAt } = session;

  appendAudit(`SESSION_OPEN code=${code} mode=${mode} relay=${opts.relayUrl}`);

  console.log('');
  console.log('==============================================================');
  console.log(`  CODICE SESSIONE:  ${code}`);
  console.log(`  MODALITA':        ${mode === 'full' ? 'INTERVENTO COMPLETO (terminale attivo)' : 'SOLA LETTURA (diagnostica/screenshot)'}`);
  console.log(`  SCADENZA:         ${expiresAt}`);
  console.log('--------------------------------------------------------------');
  console.log('  Invia questo codice al manutentore.');
  console.log('  Premi CTRL+C in qualsiasi momento per disconnetterti subito.');
  console.log('==============================================================');
  console.log('');

  let stopping = false;

  async function closeSession() {
    if (stopping) return;
    stopping = true;
    console.log('\nChiusura sessione di assistenza...');
    appendAudit(`SESSION_CLOSE code=${code}`);
    try {
      await fetch(`${opts.relayUrl}/api/session/${encodeURIComponent(code)}/close`, {
        method: 'POST',
        headers: { 'X-Client-Token': clientToken },
        signal: AbortSignal.timeout(3000)
      });
    } catch {
      // ignore
    }
    process.exit(0);
  }

  process.on('SIGINT', closeSession);
  process.on('SIGTERM', closeSession);

  while (!stopping) {
    try {
      const pollRes = await fetch(`${opts.relayUrl}/api/session/${encodeURIComponent(code)}/poll`, {
        method: 'GET',
        headers: { 'X-Client-Token': clientToken },
        signal: AbortSignal.timeout(35000)
      });

      if (pollRes.status === 410 || pollRes.status === 401) {
        console.log('Sessione chiusa dal manutentore o scaduta. Disconnessione completata.');
        appendAudit(`SESSION_ENDED code=${code} status=${pollRes.status}`);
        process.exit(0);
      }

      if (!pollRes.ok) {
        await new Promise((r) => setTimeout(r, 2000));
        continue;
      }

      const data = await pollRes.json();
      const commands = Array.isArray(data.commands) ? data.commands : [];

      for (const cmd of commands) {
        const ts = new Date().toLocaleTimeString();
        console.log(`[${ts}] Comando ricevuto: ${cmd.method}`);
        let ok = true;
        let result = null;
        let error = null;
        try {
          result = await dispatchRpc(cmd, mode);
        } catch (err) {
          ok = false;
          error = err?.message || String(err);
        }
        appendAudit(`CMD code=${code} method=${cmd.method} ok=${ok}${error ? ` err=${error}` : ''}`);
        console.log(`[${ts}] Esito ${cmd.method}: ${ok ? 'OK' : `ERRORE (${error})`}`);

        await fetch(`${opts.relayUrl}/api/session/${encodeURIComponent(code)}/reply`, {
          method: 'POST',
          headers: {
            'Content-Type': 'application/json',
            'X-Client-Token': clientToken
          },
          body: JSON.stringify({ id: cmd.id, ok, result, error }),
          signal: AbortSignal.timeout(15000)
        });
      }
    } catch (err) {
      if (stopping) break;
      await new Promise((r) => setTimeout(r, 2000));
    }
  }
}

main().catch((err) => {
  console.error('[ERRORE FATALE]', err?.message || err);
  process.exit(1);
});
