import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { spawn } from 'node:child_process';

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);

const TARGET_RELATIVE_PATH = path.join('tools', 'watcher', 'backoffice_watcher.py');

if (process.stdout && process.stdout.on) {
  process.stdout.on('error', (err) => { if (err.code === 'EPIPE') return; });
}
if (process.stderr && process.stderr.on) {
  process.stderr.on('error', (err) => { if (err.code === 'EPIPE') return; });
}

function hasTarget(rootDir) {
  if (!rootDir) return false;
  try {
    return fs.existsSync(path.join(rootDir, TARGET_RELATIVE_PATH));
  } catch {
    return false;
  }
}

function resolveEngineRoot() {
  const candidates = [];

  // (a) BACKOFFICE_ENGINE_DIR
  if (process.env.BACKOFFICE_ENGINE_DIR && process.env.BACKOFFICE_ENGINE_DIR.trim()) {
    candidates.push(path.resolve(process.env.BACKOFFICE_ENGINE_DIR.trim()));
  }

  // (b) Risalita da __dirname
  let current = path.resolve(__dirname);
  for (let i = 0; i < 12; i++) {
    candidates.push(current);
    const parent = path.dirname(current);
    if (parent === current) break;
    current = parent;
  }

  // (c) %USERPROFILE%\BackOffice\back-office-agents-suite
  candidates.push(path.join(os.homedir(), 'BackOffice', 'back-office-agents-suite'));

  // (d) cwd/back-office-agents-suite e cwd
  const cwd = process.cwd();
  candidates.push(path.join(cwd, 'back-office-agents-suite'));
  candidates.push(cwd);

  const seen = new Set();
  for (const dir of candidates) {
    const normalized = path.resolve(dir);
    if (seen.has(normalized)) continue;
    seen.add(normalized);
    if (hasTarget(normalized)) {
      return normalized;
    }
  }

  return null;
}

function resolvePythonExecutable() {
  // (a) BACKOFFICE_PYTHON
  const envPy = (process.env.BACKOFFICE_PYTHON || '').trim();
  if (envPy) {
    const looksLikePath = envPy.includes('\\') || envPy.includes('/');
    if (!looksLikePath || fs.existsSync(envPy)) {
      return envPy;
    }
  }

  // (b) %LOCALAPPDATA%\Programs\Python\Python312\python.exe (Windows)
  if (process.platform === 'win32') {
    const localAppData = process.env.LOCALAPPDATA || path.join(os.homedir(), 'AppData', 'Local');
    const winPython312 = path.join(localAppData, 'Programs', 'Python', 'Python312', 'python.exe');
    if (fs.existsSync(winPython312)) {
      return winPython312;
    }
  }

  // (c) Fallback: python in PATH
  return 'python';
}

const engineRoot = resolveEngineRoot();
if (!engineRoot) {
  console.error(
    `[backoffice_watcher launcher] Impossibile trovare ${TARGET_RELATIVE_PATH}. ` +
    'Imposta BACKOFFICE_ENGINE_DIR oppure installa la suite in ~/BackOffice/back-office-agents-suite.'
  );
  process.exit(1);
}

const watcherScript = path.join(engineRoot, TARGET_RELATIVE_PATH);
const pythonExe = resolvePythonExecutable();

const child = spawn(pythonExe, ['-u', watcherScript, 'run', '--sidecar', ...process.argv.slice(2)], {
  cwd: engineRoot,
  env: {
    ...process.env,
    BACKOFFICE_NODE_EXE: (process.env.BACKOFFICE_NODE_EXE || '').trim() || process.execPath,
  },
  stdio: 'inherit',
  windowsHide: true
});

let forwardingSignal = false;
function forwardSignal(signal) {
  if (forwardingSignal) return;
  forwardingSignal = true;
  if (child && !child.killed) {
    try {
      child.kill(signal);
    } catch {
      // ignore
    }
  }
}

process.on('SIGINT', () => forwardSignal('SIGINT'));
process.on('SIGTERM', () => forwardSignal('SIGTERM'));

child.on('error', (err) => {
  console.error(`[backoffice_watcher launcher] Errore avvio watcher (${pythonExe} ${watcherScript}):`, err);
  process.exit(1);
});

child.on('exit', (code, signal) => {
  if (typeof code === 'number') {
    process.exit(code);
  }
  process.exit(signal ? 0 : 1);
});
