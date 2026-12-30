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

  // (a) BACKOFFICE_PYTHON
  const envPy = (process.env.BACKOFFICE_PYTHON || '').trim();
  if (envPy) {
    const looksLikePath = envPy.includes('\\') || envPy.includes('/');
    if (process.platform !== 'win32' || !looksLikePath || isRealWindowsPython(envPy)) {
      _cachedPythonCmd = { bin: envPy, prefix: [] };
      return _cachedPythonCmd;
    }
  }

  // (b) Installazioni standard Windows + PATH (no WindowsApps) + py.exe launcher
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

  // (c) Fallback non-Windows
  _cachedPythonCmd = { bin: 'python3', prefix: [] };
  return _cachedPythonCmd;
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
const { bin: pythonExe, prefix: pythonPrefix } = resolvePythonCommand();

const execBase = path.basename(process.execPath || '').toLowerCase();
const isRealNodeExec = execBase === 'node' || execBase === 'node.exe';
const envNodeOverride = (process.env.BACKOFFICE_NODE_EXE || '').trim();
const childEnv = { ...process.env };
if (envNodeOverride) {
  childEnv.BACKOFFICE_NODE_EXE = envNodeOverride;
} else if (isRealNodeExec) {
  childEnv.BACKOFFICE_NODE_EXE = process.execPath;
}

const child = spawn(pythonExe, [...pythonPrefix, '-u', watcherScript, 'run', '--sidecar', ...process.argv.slice(2)], {
  cwd: engineRoot,
  env: childEnv,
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
