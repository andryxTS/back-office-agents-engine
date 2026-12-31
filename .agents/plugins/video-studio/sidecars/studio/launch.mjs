import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { spawn } from 'node:child_process';

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);

if (process.stdout && process.stdout.on) {
  process.stdout.on('error', (err) => { if (err.code === 'EPIPE') return; });
}
if (process.stderr && process.stderr.on) {
  process.stderr.on('error', (err) => { if (err.code === 'EPIPE') return; });
}

function resolveSidecarServer() {
  const candidates = [
    path.resolve(__dirname, '..', '..', 'bin', 'sidecar-server.mjs'),
  ];

  if (process.env.BACKOFFICE_ENGINE_DIR && process.env.BACKOFFICE_ENGINE_DIR.trim()) {
    candidates.push(
      path.resolve(process.env.BACKOFFICE_ENGINE_DIR.trim(), '.agents', 'plugins', 'video-studio', 'bin', 'sidecar-server.mjs')
    );
  }

  candidates.push(
    path.join(os.homedir(), 'BackOffice', 'back-office-agents-suite', '.agents', 'plugins', 'video-studio', 'bin', 'sidecar-server.mjs')
  );

  for (const cand of candidates) {
    try {
      if (fs.existsSync(cand)) return cand;
    } catch {
      // ignore
    }
  }
  return null;
}

const serverPath = resolveSidecarServer();
if (!serverPath) {
  console.error('[video-studio launcher] Impossibile trovare bin/sidecar-server.mjs.');
  process.exit(1);
}

const child = spawn(process.execPath, [serverPath, ...process.argv.slice(2)], {
  cwd: path.resolve(path.dirname(serverPath), '..'),
  env: process.env,
  stdio: 'inherit',
  windowsHide: true,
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
  console.error(`[video-studio launcher] Errore avvio sidecar (${serverPath}):`, err);
  process.exit(1);
});

child.on('exit', (code, signal) => {
  if (typeof code === 'number') {
    process.exit(code);
  }
  process.exit(signal ? 0 : 1);
});
