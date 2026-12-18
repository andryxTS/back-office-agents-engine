#!/usr/bin/env node
/**
 * Computer-Use MCP Server Bridge & On-The-Fly C# 5 Compiler Launcher
 * Zero external npm dependencies. Designed for Antigravity 2.0 Standalone on Windows 10/11.
 * Consolidated 6-tool eager MCP surface (WP5) with DSL ops v2 and WP6 PiP hook.
 */

import { execFile, execFileSync, spawn, spawnSync } from 'node:child_process';
import crypto from 'node:crypto';
import fs from 'node:fs';
import net from 'node:net';
import os from 'node:os';
import path from 'node:path';
import readline from 'node:readline';
import { fileURLToPath } from 'node:url';

import {
  fetchSuiteDocsIndex,
  isSuiteAvailable,
  probeSuiteSidecarTier1,
  searchSuiteFts5
} from './suite-integration.mjs';
import {
  analyzeBrowserContext,
  probeChromeBackOfficeTabs
} from './web-app-advisor.mjs';
import {
  DEFAULT_SHELL_TARGETS,
  FACILITATOR_ACTION_ALIASES,
  KNOWN_PARAMS_BY_TOOL,
  SEMANTIC_ANCHORS,
  VALID_INSPECT_MODES as FACILITATOR_INSPECT_MODES,
  VALID_SCRIPT_MODES as FACILITATOR_SCRIPT_MODES,
  applyKeyInputCanonicalization,
  camelToSnake,
  canonicalizeKeyInput,
  canonicalizeKeyToken,
  cleanClixmlStderr,
  cleanScriptResponseEgress,
  classifyStringTarget,
  coerceFieldTypes,
  collapseModifierKeyArray,
  detectUnknownParams,
  facilitateInspectArgs,
  facilitateRunArgs,
  facilitateRunStep,
  facilitateScriptArgs,
  facilitateToolArgs,
  flattenSemanticContainers,
  formatLaunchArgs,
  levenshteinDistance,
  normalizeCompactOpVerb,
  normalizeFlexibleRect,
  normalizeKeysToSnakeCase,
  normalizeSemanticAnchor,
  parseFlexibleCoordValue,
  parseFlexiblePoint,
  suggestClosestKey
} from './facilitator.mjs';
import * as coach from './coach.mjs';

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const PLUGIN_ROOT = path.resolve(__dirname, '..');
const SRC_DIR = path.join(PLUGIN_ROOT, 'src');
const CACHE_DIR = path.join(__dirname, 'cache');
const PREBUILT_EXE = path.join(__dirname, 'prebuilt', 'ComputerUseWorker.exe');
const PREBUILT_PIPHOST_EXE = path.join(__dirname, 'prebuilt', 'PiPHost.exe');
const PIP_PIPE_NAME = 'Antigravity_CuPip_Worker';
const PIP_PIPE_PATH = `\\\\.\\pipe\\${PIP_PIPE_NAME}`;

const SERVER_INFO = {
  name: 'computer-use',
  version: '2.7.0'
};

const LOG_LEVELS = { silent: 0, error: 1, warn: 2, info: 3, debug: 4 };
const ACTIVE_LOG_LEVEL =
  LOG_LEVELS[String(process.env.COMPUTER_USE_LOG_LEVEL || 'info').toLowerCase()] ?? LOG_LEVELS.info;

function logAt(level, msg, extra) {
  if ((LOG_LEVELS[level] ?? LOG_LEVELS.info) > ACTIVE_LOG_LEVEL) {
    return;
  }
  const ts = new Date().toISOString();
  if (extra !== undefined) {
    process.stderr.write(
      `[computer-use ${ts}] ${msg} ${typeof extra === 'string' ? extra : JSON.stringify(extra)}\n`
    );
  } else {
    process.stderr.write(`[computer-use ${ts}] ${msg}\n`);
  }
}

function logErr(msg, extra) {
  logAt('info', msg, extra);
}

function stripBom(str) {
  if (typeof str !== 'string') return '';
  return str.charCodeAt(0) === 0xFEFF ? str.slice(1) : str;
}

function sendMcpMessage(obj) {
  const line = stripBom(JSON.stringify(obj));
  process.stdout.write(line + '\n');
}

const COMPACT_ARRAY_KEYS = new Set([
  'nodes',
  'matches',
  'windows',
  'windows_z_order',
  'monitors',
  'resolved_documents',
  'unresolved_candidates',
  'browser_and_viewer_context',
  'browser_context',
  'explorer_windows',
  'office_open_docs',
  'file_dialogs',
  'tabs',
  'results',
  'events',
  'rows',
  'lines',
  'words',
  'files',
  'visible_side_by_side_windows',
  'visible_side_by_side_by_monitor',
  'same_monitor',
  'other_monitors',
  'column_headers',
  'apps',
  'recipes',
  'members',
  'diff',
  'added',
  'changed',
  'removed',
  'did_you_mean',
  'buttons',
  'available_windows',
  'active_dialogs',
  'closest_elements',
  'steps_executed'
]);

const PRIMARY_EMPTY_ARRAY_KEYS = new Set([
  'nodes',
  'matches',
  'windows',
  'windows_z_order',
  'results',
  'events',
  'rows',
  'monitors'
]);

const TIER1_KEEP_FALSE_KEYS = new Set(['ok', 'focus_stolen', 'reachable']);

const PRIORITY_RESPONSE_KEYS = [
  'ok',
  'error_code',
  'error',
  'hwnd',
  'op',
  'action',
  'pending_dialog_action',
  'still_unsaved',
  'window_still_open',
  'next_step_hint',
  'blocking_dialog',
  'blocking_modal',
  'unresolved_pending_dialog',
  'loop_detected',
  'coach_escalation',
  'no_visible_change',
  'coaching_hint',
  'reality_snapshot'
];

const DEFERRED_CONTAINER_KEYS = new Set(['snapshot_after', 'popup_snapshot', 'results']);

function prioritizeCoachResponseKeys(obj) {
  if (!obj || typeof obj !== 'object' || Array.isArray(obj)) {
    return obj;
  }

  let workObj = obj;
  const topDlgHwnd =
    obj.blocking_dialog && typeof obj.blocking_dialog === 'object'
      ? normalizeHwndValue(obj.blocking_dialog.hwnd)
      : undefined;
  const snapDlgHwnd =
    obj.snapshot_after &&
    typeof obj.snapshot_after === 'object' &&
    obj.snapshot_after.blocking_dialog &&
    typeof obj.snapshot_after.blocking_dialog === 'object'
      ? normalizeHwndValue(obj.snapshot_after.blocking_dialog.hwnd)
      : undefined;
  if (topDlgHwnd && snapDlgHwnd && topDlgHwnd.toLowerCase() === snapDlgHwnd.toLowerCase()) {
    const snapCopy = { ...obj.snapshot_after };
    delete snapCopy.blocking_dialog;
    workObj = { ...obj, snapshot_after: snapCopy };
  }

  const ordered = {};
  const seen = new Set();
  for (const key of PRIORITY_RESPONSE_KEYS) {
    if (Object.prototype.hasOwnProperty.call(workObj, key) && workObj[key] !== undefined) {
      ordered[key] = workObj[key];
      seen.add(key);
    }
  }
  for (const [key, val] of Object.entries(workObj)) {
    if (!seen.has(key)) {
      ordered[key] = val;
    }
  }
  return ordered;
}

function pruneResponseValue(val, { isCollectionContainer = false, inTier1Sidecar = false } = {}) {
  if (val === null || val === undefined || val === '') {
    return undefined;
  }
  if (Array.isArray(val)) {
    const out = [];
    for (const item of val) {
      if (item && typeof item === 'object') {
        const cleaned = pruneResponseValue(item, { isCollectionContainer: false, inTier1Sidecar });
        if (cleaned !== undefined) {
          out.push(cleaned);
        }
      } else if (item !== undefined) {
        out.push(item);
      }
    }
    return out;
  }
  if (typeof val === 'object') {
    const out = {};
    for (const [k, v] of Object.entries(val)) {
      if (v === null || v === undefined || v === '') {
        continue;
      }
      if (v === false && inTier1Sidecar && !TIER1_KEEP_FALSE_KEYS.has(k)) {
        continue;
      }
      const nextInTier1 = inTier1Sidecar || k === 'tier1_sidecar';
      const nextContainer = k === 'snapshot_after';
      const cleaned = pruneResponseValue(v, {
        isCollectionContainer: nextContainer,
        inTier1Sidecar: nextInTier1
      });
      if (cleaned === undefined) {
        continue;
      }
      if (Array.isArray(cleaned) && cleaned.length === 0) {
        if (!(isCollectionContainer && PRIMARY_EMPTY_ARRAY_KEYS.has(k))) {
          continue;
        }
      }
      if (
        cleaned &&
        typeof cleaned === 'object' &&
        !Array.isArray(cleaned) &&
        Object.keys(cleaned).length === 0
      ) {
        continue;
      }
      out[k] = cleaned;
    }
    return out;
  }
  return val;
}

function hasExpandableCompactArrays(val, depth = 0) {
  if (!val || typeof val !== 'object' || Array.isArray(val) || depth > 5) {
    return false;
  }
  for (const [k, v] of Object.entries(val)) {
    if (Array.isArray(v) && COMPACT_ARRAY_KEYS.has(k) && v.length > 0) {
      return true;
    }
    if (v && typeof v === 'object' && !Array.isArray(v) && hasExpandableCompactArrays(v, depth + 1)) {
      return true;
    }
  }
  return false;
}

function serializeCompactObject(obj, depth = 0) {
  if (!obj || typeof obj !== 'object' || Array.isArray(obj) || !hasExpandableCompactArrays(obj, depth)) {
    return JSON.stringify(obj);
  }
  const inlineParts = [];
  const blockParts = [];
  for (const [k, v] of Object.entries(obj)) {
    if (Array.isArray(v) && COMPACT_ARRAY_KEYS.has(k) && v.length > 0) {
      const items = v.map((item) => JSON.stringify(item)).join(',\n');
      blockParts.push(`${JSON.stringify(k)}:[\n${items}\n]`);
    } else if (v && typeof v === 'object' && !Array.isArray(v) && hasExpandableCompactArrays(v, depth + 1)) {
      blockParts.push(`${JSON.stringify(k)}:${serializeCompactObject(v, depth + 1)}`);
    } else if (depth === 0 && DEFERRED_CONTAINER_KEYS.has(k)) {
      blockParts.push(`${JSON.stringify(k)}:${JSON.stringify(v)}`);
    } else {
      inlineParts.push(`${JSON.stringify(k)}:${JSON.stringify(v)}`);
    }
  }
  if (inlineParts.length === 0) {
    return `{\n${blockParts.join(',\n')}\n}`;
  }
  return `{${inlineParts.join(',')},\n${blockParts.join(',\n')}}`;
}

/**
 * Formats tool response JSON in ultra-compact machine-to-machine form:
 * - Recursively removes null, undefined, "", and non-primary empty arrays.
 * - Moves high-salience Coach & dialog fields to the top of the JSON object.
 * - Emits single-line minified JSON when no non-empty compact arrays exist.
 * - Packs scalar/metadata keys and emits compact array items 1-per-line without indentation.
 */
function formatToolResponse(res) {
  if (!res || typeof res !== 'object' || Array.isArray(res)) {
    return JSON.stringify(res);
  }
  const cleaned = pruneResponseValue(res, { isCollectionContainer: true, inTier1Sidecar: false });
  if (!cleaned || typeof cleaned !== 'object') {
    return '{}';
  }
  const prioritized = prioritizeCoachResponseKeys(cleaned);
  return serializeCompactObject(prioritized, 0);
}

/**
 * Collects all .cs files in src/ recursively in deterministic relative-path order (matching build.ps1)
 */
function collectCsSourceEntries(baseDir = SRC_DIR) {
  if (!fs.existsSync(baseDir)) return [];
  const results = [];
  function walk(currentDir) {
    const entries = fs.readdirSync(currentDir, { withFileTypes: true });
    for (const entry of entries) {
      const fullPath = path.join(currentDir, entry.name);
      if (entry.isDirectory()) {
        walk(fullPath);
      } else if (entry.isFile() && entry.name.toLowerCase().endsWith('.cs')) {
        const relPath = path.relative(baseDir, fullPath).split(path.sep).join('/');
        results.push({ relPath, fullPath });
      }
    }
  }
  walk(baseDir);
  results.sort((a, b) => (a.relPath < b.relPath ? -1 : a.relPath > b.relPath ? 1 : 0));
  return results;
}

/**
 * Computes an 8-char SHA-256 hash of all .cs files in src/ recursively (matching build.ps1)
 */
function computeSourceHash() {
  const hash = crypto.createHash('sha256');
  const entries = collectCsSourceEntries(SRC_DIR);
  if (entries.length === 0) {
    return '00000000';
  }
  for (const item of entries) {
    hash.update(item.relPath + '\n');
    hash.update(fs.readFileSync(item.fullPath));
  }
  return hash.digest('hex').slice(0, 8);
}

/**
 * Finds System.Runtime.dll in the Windows GAC_MSIL directory
 */
function findSystemRuntimeDll(winDir) {
  const gacBase = path.join(winDir, 'Microsoft.NET', 'assembly', 'GAC_MSIL', 'System.Runtime');
  const defaultPath = path.join(gacBase, 'v4.0_4.0.0.0__b03f5f7f11d50a3a', 'System.Runtime.dll');
  if (fs.existsSync(defaultPath)) {
    return defaultPath;
  }
  if (fs.existsSync(gacBase)) {
    const subdirs = fs.readdirSync(gacBase);
    for (const sub of subdirs) {
      const candidate = path.join(gacBase, sub, 'System.Runtime.dll');
      if (fs.existsSync(candidate)) {
        return candidate;
      }
    }
  }
  return null;
}

/**
 * Cleans old unlocked ComputerUseWorker_*.exe binaries in bin/cache/
 */
function cleanOldCacheBinaries(activeExePath) {
  try {
    if (!fs.existsSync(CACHE_DIR)) return;
    const entries = fs.readdirSync(CACHE_DIR);
    for (const entry of entries) {
      if (!entry.startsWith('ComputerUseWorker_') || (!entry.endsWith('.exe') && !entry.endsWith('.pdb'))) {
        continue;
      }
      const fullPath = path.join(CACHE_DIR, entry);
      if (path.resolve(fullPath).toLowerCase() === path.resolve(activeExePath).toLowerCase()) {
        continue;
      }
      try {
        fs.unlinkSync(fullPath);
      } catch (_err) {
        // Locked by another running instance; safely ignore
      }
    }
  } catch (_e) {
    // Ignore cleanup errors
  }
}

/**
 * Ensures the C# worker executable is compiled and returns its path + build metadata.
 */
function ensureWorkerBinary(forceRebuild = false) {
  fs.mkdirSync(CACHE_DIR, { recursive: true });
  const hash8 = computeSourceHash();
  const cachedExe = path.join(CACHE_DIR, `ComputerUseWorker_${hash8}.exe`);

  if (!forceRebuild && fs.existsSync(cachedExe)) {
    cleanOldCacheBinaries(cachedExe);
    return {
      exePath: cachedExe,
      sourceHash: hash8,
      compiledOnTheFly: false,
      usedPrebuiltFallback: false
    };
  }

  const winDir = process.env.WINDIR || 'C:\\Windows';
  const cscPath = path.join(winDir, 'Microsoft.NET', 'Framework64', 'v4.0.30319', 'csc.exe');
  const sysRuntimePath = findSystemRuntimeDll(winDir);
  const winMdDir = path.join(winDir, 'System32', 'WinMetadata');

  const winMdFiles = [
    'Windows.Foundation.winmd',
    'Windows.Media.winmd',
    'Windows.Globalization.winmd',
    'Windows.Graphics.winmd',
    'Windows.Storage.winmd'
  ].map((f) => path.join(winMdDir, f));

  const csEntries = collectCsSourceEntries(SRC_DIR);
  const csFiles = csEntries.map((e) => e.fullPath);

  // Also ensure StopOverlay.exe is compiled if overlay/StopOverlay.cs exists
  const overlaySrc = path.join(PLUGIN_ROOT, 'overlay', 'StopOverlay.cs');
  const prebuiltOverlay = path.join(__dirname, 'prebuilt', 'StopOverlay.exe');
  const cacheOverlay = path.join(CACHE_DIR, 'StopOverlay.exe');
  if (fs.existsSync(cscPath) && fs.existsSync(overlaySrc) && (forceRebuild || !fs.existsSync(prebuiltOverlay))) {
    const tempOverlay = path.join(CACHE_DIR, `StopOverlay_tmp_${process.pid}.exe`);
    const overlayRes = spawnSync(
      cscPath,
      [
        '/nologo',
        '/target:winexe',
        '/optimize+',
        '/platform:x64',
        `/out:${tempOverlay}`,
        '/r:System.dll',
        '/r:System.Core.dll',
        '/r:System.Drawing.dll',
        '/r:System.Windows.Forms.dll',
        '/r:System.Web.Extensions.dll',
        overlaySrc
      ],
      { cwd: PLUGIN_ROOT, encoding: 'utf8', windowsHide: true, timeout: 25000 }
    );
    if (overlayRes.status === 0 && fs.existsSync(tempOverlay)) {
      try {
        fs.mkdirSync(path.dirname(prebuiltOverlay), { recursive: true });
        fs.copyFileSync(tempOverlay, prebuiltOverlay);
      } catch (_e) {}
      try {
        fs.copyFileSync(tempOverlay, cacheOverlay);
      } catch (_e) {}
      try {
        fs.unlinkSync(tempOverlay);
      } catch (_e) {}
    }
  }

  // Also ensure PiPHost.exe is compiled if pip/PiPHost.cs exists
  const pipHostSrc = path.join(PLUGIN_ROOT, 'pip', 'PiPHost.cs');
  if (fs.existsSync(cscPath) && fs.existsSync(pipHostSrc) && (forceRebuild || !fs.existsSync(PREBUILT_PIPHOST_EXE))) {
    const tempPipHost = path.join(CACHE_DIR, `PiPHost_tmp_${process.pid}.exe`);
    const pipHostRes = spawnSync(
      cscPath,
      [
        '/nologo',
        '/target:winexe',
        '/optimize+',
        '/platform:x64',
        `/out:${tempPipHost}`,
        '/r:System.dll',
        '/r:System.Drawing.dll',
        '/r:System.Windows.Forms.dll',
        pipHostSrc
      ],
      { cwd: PLUGIN_ROOT, encoding: 'utf8', windowsHide: true, timeout: 25000 }
    );
    if (pipHostRes.status === 0 && fs.existsSync(tempPipHost)) {
      try {
        fs.mkdirSync(path.dirname(PREBUILT_PIPHOST_EXE), { recursive: true });
        fs.copyFileSync(tempPipHost, PREBUILT_PIPHOST_EXE);
      } catch (_e) {}
      try {
        fs.unlinkSync(tempPipHost);
      } catch (_e) {}
    }
  }

  if (fs.existsSync(cscPath) && sysRuntimePath && csFiles.length > 0 && winMdFiles.every((p) => fs.existsSync(p))) {
    const tempExe = path.join(CACHE_DIR, `ComputerUseWorker_${hash8}_tmp_${process.pid}.exe`);
    const args = [
      '/nologo',
      '/target:exe',
      '/optimize+',
      '/platform:x64',
      `/out:${tempExe}`,
      `/r:${sysRuntimePath}`,
      '/r:System.dll',
      '/r:System.Core.dll',
      '/r:System.Drawing.dll',
      '/r:System.Web.Extensions.dll',
      ...winMdFiles.map((w) => `/r:${w}`),
      ...csFiles
    ];

    logErr(`Compiling C# worker (${hash8}) via csc.exe...`);
    const t0 = Date.now();
    const res = spawnSync(cscPath, args, {
      cwd: PLUGIN_ROOT,
      encoding: 'utf8',
      windowsHide: true,
      timeout: 30000
    });

    if (res.status === 0 && fs.existsSync(tempExe)) {
      try {
        if (!fs.existsSync(cachedExe)) {
          fs.renameSync(tempExe, cachedExe);
        } else {
          fs.unlinkSync(tempExe);
        }
      } catch (_renameErr) {
        if (!fs.existsSync(cachedExe)) {
          fs.copyFileSync(tempExe, cachedExe);
        }
        try { fs.unlinkSync(tempExe); } catch (_e) {}
      }

      // Also refresh prebuilt fallback if possible
      try {
        fs.mkdirSync(path.dirname(PREBUILT_EXE), { recursive: true });
        fs.copyFileSync(cachedExe, PREBUILT_EXE);
      } catch (_e) {
        // Ignore if prebuilt is locked
      }

      cleanOldCacheBinaries(cachedExe);
      logErr(`Compiled ComputerUseWorker_${hash8}.exe in ${Date.now() - t0}ms`);
      return {
        exePath: cachedExe,
        sourceHash: hash8,
        compiledOnTheFly: true,
        compileDurationMs: Date.now() - t0,
        usedPrebuiltFallback: false
      };
    } else {
      logAt('error', 'csc.exe compilation failed:', {
        status: res.status,
        stdout: res.stdout,
        stderr: res.stderr
      });
      try { if (fs.existsSync(tempExe)) fs.unlinkSync(tempExe); } catch (_e) {}
    }
  } else {
    logAt('warn', 'Toolchain prerequisites missing for on-the-fly compilation; checking prebuilt fallback.');
  }

  if (fs.existsSync(PREBUILT_EXE)) {
    logErr(`Using prebuilt fallback binary: ${PREBUILT_EXE}`);
    return {
      exePath: PREBUILT_EXE,
      sourceHash: hash8,
      compiledOnTheFly: false,
      usedPrebuiltFallback: true
    };
  }

  throw new Error('Unable to compile ComputerUseWorker.exe and no prebuilt binary found in bin/prebuilt/ComputerUseWorker.exe');
}

/**
 * Persistent C# Worker Manager over NDJSON stdio pipes
 */
class WorkerClient {
  constructor() {
    this.proc = null;
    this.rl = null;
    this.pending = new Map();
    this.nextId = 1;
    this.buildMeta = null;
    this.shuttingDown = false;
  }

  ensureStarted() {
    if (this.proc && !this.proc.killed && this.proc.exitCode === null) {
      return;
    }
    this.buildMeta = ensureWorkerBinary(false);
    this.proc = spawn(this.buildMeta.exePath, [], {
      cwd: PLUGIN_ROOT,
      env: { ...process.env, CU_PLUGIN_ROOT: PLUGIN_ROOT },
      stdio: ['pipe', 'pipe', 'pipe'],
      windowsHide: true
    });

    this.proc.stderr.on('data', (chunk) => {
      const text = chunk.toString('utf8').trim();
      if (text) {
        logAt('debug', `[worker stderr] ${text}`);
      }
    });

    this.rl = readline.createInterface({
      input: this.proc.stdout,
      crlfDelay: Infinity
    });

    this.rl.on('line', (rawLine) => {
      const line = stripBom(rawLine).trim();
      if (!line) return;
      try {
        const msg = JSON.parse(line);
        if (msg && msg.id !== undefined && this.pending.has(msg.id)) {
          const entry = this.pending.get(msg.id);
          this.pending.delete(msg.id);
          clearTimeout(entry.timer);
          if (msg.error) {
            entry.reject(new Error(typeof msg.error === 'string' ? msg.error : JSON.stringify(msg.error)));
          } else {
            entry.resolve(msg.result);
          }
        }
      } catch (_err) {
        logAt('warn', 'Failed to parse line from C# worker:', line);
      }
    });

    this.proc.on('exit', (code, signal) => {
      if (!this.shuttingDown) {
        logAt('warn', `C# worker exited unexpectedly (code=${code}, signal=${signal})`);
      }
      for (const [, entry] of this.pending.entries()) {
        clearTimeout(entry.timer);
        entry.reject(new Error(`C# worker process exited (code=${code})`));
      }
      this.pending.clear();
      clearSessionState();
      this.proc = null;
    });
  }

  call(command, params = {}, timeoutMs = 30000) {
    this.ensureStarted();
    return new Promise((resolve, reject) => {
      const id = this.nextId++;
      const timer = setTimeout(() => {
        if (this.pending.has(id)) {
          this.pending.delete(id);
          reject(new Error(`Worker request '${command}' timed out after ${timeoutMs}ms`));
        }
      }, timeoutMs);

      this.pending.set(id, { resolve, reject, timer });
      const payload = JSON.stringify({ id, command, params }) + '\n';
      try {
        this.proc.stdin.write(payload, 'utf8');
      } catch (err) {
        clearTimeout(timer);
        this.pending.delete(id);
        reject(err);
      }
    });
  }

  async shutdown() {
    this.shuttingDown = true;
    if (!this.proc || this.proc.exitCode !== null) {
      return;
    }
    const pid = this.proc.pid;
    try {
      this.proc.stdin.write(JSON.stringify({ id: 0, command: 'shutdown', params: {} }) + '\n');
      this.proc.stdin.end();
    } catch (_e) {}

    await new Promise((resolve) => {
      const timer = setTimeout(() => {
        if (this.proc && this.proc.exitCode === null && pid) {
          logAt('warn', `Force-killing C# worker PID ${pid} via taskkill...`);
          try {
            spawnSync('taskkill', ['/F', '/T', '/PID', String(pid)], { windowsHide: true });
          } catch (_e) {}
        }
        resolve();
      }, 500);

      if (this.proc) {
        this.proc.once('exit', () => {
          clearTimeout(timer);
          resolve();
        });
      } else {
        clearTimeout(timer);
        resolve();
      }
    });
  }
}

const worker = new WorkerClient();

// ============================================================================
// WP6: PiP Capability Probe & Named Pipe Client (Windows Pro/Enterprise)
// ============================================================================
let _cachedPipProbe = null;

function invalidatePipProbeCache() {
  _cachedPipProbe = null;
}

function probePipCapability(forceRefresh = false) {
  if (!forceRefresh && _cachedPipProbe !== null) {
    return _cachedPipProbe;
  }

  const hostAvailable = fs.existsSync(PREBUILT_PIPHOST_EXE);
  if (!hostAvailable) {
    _cachedPipProbe = {
      pip_host_available: false,
      edition_id: null,
      edition_supported: false,
      child_sessions_enabled: false,
      child_session_id: 0,
      pip_supported: false,
      needs_admin_enable: false
    };
    return _cachedPipProbe;
  }

  try {
    const raw = execFileSync(PREBUILT_PIPHOST_EXE, ['--probe'], {
      timeout: 3000,
      encoding: 'utf8',
      windowsHide: true
    });
    const cleaned = stripBom(String(raw || '')).trim();
    const lastLine = cleaned.split(/\r?\n/).filter(Boolean).pop() || '';
    const parsed = JSON.parse(lastLine);
    _cachedPipProbe = {
      pip_host_available: true,
      edition_id: parsed.edition_id ?? null,
      edition_supported: Boolean(parsed.edition_supported),
      child_sessions_enabled: Boolean(parsed.child_sessions_enabled),
      child_session_id: Number(parsed.child_session_id) || 0,
      pip_supported: Boolean(parsed.pip_supported),
      needs_admin_enable: Boolean(parsed.needs_admin_enable)
    };
    return _cachedPipProbe;
  } catch (err) {
    logAt('warn', 'PiPHost --probe failed:', err.message);
    _cachedPipProbe = {
      pip_host_available: true,
      edition_id: null,
      edition_supported: false,
      child_sessions_enabled: false,
      child_session_id: 0,
      pip_supported: false,
      needs_admin_enable: false,
      probe_error: err.message
    };
    return _cachedPipProbe;
  }
}

class PipWorkerClient {
  constructor(pipeName = PIP_PIPE_NAME) {
    this.pipeName = pipeName;
    this.pipePath = `\\\\.\\pipe\\${pipeName}`;
    this.socket = null;
    this.rl = null;
    this.pending = new Map();
    this.nextId = 1;
    this.connectingPromise = null;
  }

  get isConnected() {
    return Boolean(this.socket && !this.socket.destroyed && this.socket.writable);
  }

  tryConnectOnce(timeoutMs = 500) {
    return new Promise((resolve) => {
      let settled = false;
      const sock = net.createConnection({ path: this.pipePath });
      const timer = setTimeout(() => {
        if (settled) return;
        settled = true;
        sock.destroy();
        const err = new Error(`Pipe connect timed out after ${timeoutMs}ms`);
        err.code = 'ETIMEDOUT';
        resolve({ connected: false, error: err });
      }, timeoutMs);

      sock.once('connect', () => {
        if (settled) {
          sock.destroy();
          return;
        }
        settled = true;
        clearTimeout(timer);
        resolve({ connected: true, socket: sock });
      });

      sock.once('error', (err) => {
        if (settled) return;
        settled = true;
        clearTimeout(timer);
        sock.destroy();
        resolve({ connected: false, error: err });
      });
    });
  }

  attachSocket(sock) {
    this.socket = sock;
    this.rl = readline.createInterface({
      input: sock,
      crlfDelay: Infinity
    });

    this.rl.on('line', (rawLine) => {
      const line = stripBom(rawLine).trim();
      if (!line) return;
      try {
        const msg = JSON.parse(line);
        if (msg && msg.id !== undefined && this.pending.has(msg.id)) {
          const entry = this.pending.get(msg.id);
          this.pending.delete(msg.id);
          clearTimeout(entry.timer);
          if (msg.error) {
            entry.reject(new Error(typeof msg.error === 'string' ? msg.error : JSON.stringify(msg.error)));
          } else {
            entry.resolve(msg.result);
          }
        }
      } catch (_err) {
        logAt('warn', 'Failed to parse line from PiP worker:', line);
      }
    });

    const tearDown = (reason) => {
      if (this.socket === sock) {
        this.socket = null;
      }
      if (this.rl) {
        try {
          this.rl.close();
        } catch (_e) {}
        this.rl = null;
      }
      for (const [, entry] of this.pending.entries()) {
        clearTimeout(entry.timer);
        entry.reject(new Error(reason));
      }
      this.pending.clear();
    };

    sock.on('error', (err) => {
      logAt('warn', 'PiP worker pipe error:', err.message);
      tearDown(`PiP worker pipe error: ${err.message}`);
    });

    sock.on('close', () => {
      tearDown('PiP worker pipe closed');
    });
  }

  async ensureConnected(workerExePath) {
    if (this.isConnected) {
      return { ok: true };
    }
    if (this.connectingPromise) {
      return this.connectingPromise;
    }
    this.connectingPromise = this._doEnsureConnected(workerExePath);
    try {
      return await this.connectingPromise;
    } finally {
      this.connectingPromise = null;
    }
  }

  async _doEnsureConnected(workerExePath) {
    // 1. Direct connection attempt (500ms): instant attach if PiP window is already running
    const direct = await this.tryConnectOnce(500);
    if (direct.connected && direct.socket) {
      this.attachSocket(direct.socket);
      return { ok: true };
    }

    // 2. Probe host capability for graceful degradation on Home / unenabled Pro
    const probe = probePipCapability(false);
    if (!probe.pip_host_available) {
      return {
        ok: false,
        error: 'PiPHost.exe not found.',
        error_code: 'PIP_HOST_MISSING',
        recovery_hint: "PiPHost.exe mancante: esegui build.ps1 o usa session:'main'."
      };
    }
    if (!probe.edition_supported) {
      return {
        ok: false,
        error: `Windows Home (${probe.edition_id || 'Core'}) does not support Child Sessions PiP.`,
        error_code: 'PIP_UNSUPPORTED_WINDOWS_HOME',
        recovery_hint: "Windows Home non supporta Child Sessions PiP. Usa session:'main' (UIA zero-focus)."
      };
    }
    if (!probe.child_sessions_enabled) {
      return {
        ok: false,
        error: 'Child Sessions are not enabled on this Windows Pro host.',
        error_code: 'PIP_NEEDS_ONE_TIME_ENABLE',
        recovery_hint:
          "Child Sessions non ancora abilitate su questo Windows Pro. Esegui una tantum: .\\bin\\prebuilt\\PiPHost.exe --enable-child-sessions (poi disconnetti/riconnetti Windows 1 volta) oppure usa session:'main'."
      };
    }

    // 3. Launch detached PiPHost.exe GUI and poll Named Pipe every 400ms up to 25000ms
    const resolvedWorkerExe = workerExePath || ensureWorkerBinary(false).exePath;
    try {
      const child = spawn(
        PREBUILT_PIPHOST_EXE,
        ['--pipe', this.pipeName, '--worker', resolvedWorkerExe],
        {
          cwd: PLUGIN_ROOT,
          env: { ...process.env, CU_PLUGIN_ROOT: PLUGIN_ROOT },
          detached: true,
          stdio: 'ignore',
          windowsHide: false
        }
      );
      child.unref();
    } catch (spawnErr) {
      return {
        ok: false,
        error: `Failed to launch PiPHost.exe: ${spawnErr.message}`,
        error_code: 'PIP_HOST_LAUNCH_FAILED',
        recovery_hint: "Impossibile avviare PiPHost.exe: verifica bin/prebuilt/PiPHost.exe o usa session:'main'."
      };
    }

    const deadline = Date.now() + 25000;
    while (Date.now() < deadline) {
      await sleepAsync(400);
      const attempt = await this.tryConnectOnce(400);
      if (attempt.connected && attempt.socket) {
        this.attachSocket(attempt.socket);
        return { ok: true };
      }
    }

    return {
      ok: false,
      error: 'PiP host launched, but worker pipe did not connect within 25s.',
      error_code: 'PIP_CONNECT_TIMEOUT',
      recovery_hint:
        "Finestra PiP avviata ma worker non connesso entro 25s (controlla se Windows richiede la password nella finestra PiP o se serve 1 disconnessione dopo la prima abilitazione) oppure usa session:'main'."
    };
  }

  async send(command, params = {}, timeoutMs = 45000, workerExePath = null) {
    const conn = await this.ensureConnected(workerExePath);
    if (!conn.ok) {
      return conn;
    }
    if (!this.isConnected) {
      return {
        ok: false,
        error: 'PiP worker pipe disconnected before send.',
        error_code: 'PIP_DISCONNECTED',
        recovery_hint: "Connessione pipe PiP interrotta; riprova o usa session:'main'."
      };
    }

    return new Promise((resolve, reject) => {
      const id = this.nextId++;
      const timer = setTimeout(() => {
        if (this.pending.has(id)) {
          this.pending.delete(id);
          reject(new Error(`PiP worker request '${command}' timed out after ${timeoutMs}ms`));
        }
      }, timeoutMs);

      this.pending.set(id, { resolve, reject, timer });
      const payload = JSON.stringify({ id, command, params }) + '\n';
      try {
        this.socket.write(payload, 'utf8');
      } catch (err) {
        clearTimeout(timer);
        this.pending.delete(id);
        reject(err);
      }
    });
  }

  disconnect() {
    if (this.rl) {
      try {
        this.rl.close();
      } catch (_e) {}
      this.rl = null;
    }
    if (this.socket) {
      try {
        this.socket.destroy();
      } catch (_e) {}
      this.socket = null;
    }
    for (const [, entry] of this.pending.entries()) {
      clearTimeout(entry.timer);
      entry.reject(new Error('PiP worker client disconnected'));
    }
    this.pending.clear();
  }
}

const pipClient = new PipWorkerClient(PIP_PIPE_NAME);

/**
 * Single worker transport dispatcher.
 * Routes 'main' to local stdio WorkerClient and 'pip' to Named Pipe PipWorkerClient.
 *
 * @param {string} command - NDJSON worker command name
 * @param {object} [params={}] - Command payload
 * @param {number} [timeoutMs=45000] - Timeout in milliseconds
 * @param {'main'|'pip'} [session='main'] - Execution session target
 * @returns {Promise<object>}
 */
async function sendToWorker(command, params = {}, timeoutMs = 45000, session = 'main') {
  const normSession =
    typeof session === 'string' && session.trim() ? session.trim().toLowerCase() : 'main';
  if (normSession === 'pip') {
    const workerExePath = worker.buildMeta ? worker.buildMeta.exePath : null;
    return pipClient.send(command, params, timeoutMs, workerExePath);
  }
  if (normSession !== 'main') {
    return {
      ok: false,
      error: `Invalid session "${session}".`,
      error_code: 'INVALID_SESSION',
      recovery_hint: 'Ometti session o usa session:"main".'
    };
  }
  return worker.call(command, params, timeoutMs);
}

// ============================================================================
// Structured Error Classes
// ============================================================================
class OpsParseError extends Error {
  constructor(lineNum, lineText, expected, example) {
    super(`Invalid ops syntax at line ${lineNum}: "${lineText}". Expected: ${expected}`);
    this.name = 'OpsParseError';
    this.error_code = 'OPS_PARSE_ERROR';
    this.line = lineNum;
    this.recovery_hint = `Syntax: ${expected}. Example: ${example}`;
  }
}

class ToolValidationError extends Error {
  constructor(message, errorCode, recoveryHint, extra = null) {
    super(message);
    this.name = 'ToolValidationError';
    this.error_code = errorCode || 'INVALID_PARAMS';
    this.recovery_hint = recoveryHint;
    if (extra && typeof extra === 'object') {
      if (Array.isArray(extra.did_you_mean) && extra.did_you_mean.length > 0) {
        this.did_you_mean = extra.did_you_mean;
      }
      if (Array.isArray(extra.unknown_params) && extra.unknown_params.length > 0) {
        this.unknown_params = extra.unknown_params;
      }
    }
  }
}

// ============================================================================
// Session HWND / Ref Cache & Anti-Serialization / Anti-Double-Verify Trackers
// ============================================================================
const sessionHwndMap = new Map();
const refHwndMap = new Map();
const consecutiveActionsByHwnd = new Map();
const consecutiveScreenshotBatchesByHwnd = new Map();
const lastOcrWithoutMutationByHwnd = new Map();
let lastSnapshotHwnd = null;
let lastSnapshotId = null;
let lastActionHwnd = null;
let lastActionForegroundAfter = null;

function resetToolTrackers() {
  consecutiveActionsByHwnd.clear();
  consecutiveScreenshotBatchesByHwnd.clear();
  lastOcrWithoutMutationByHwnd.clear();
  lastActionHwnd = null;
  lastActionForegroundAfter = null;
  coach.resetCoachState();
}

function clearSessionState() {
  sessionHwndMap.clear();
  refHwndMap.clear();
  resetToolTrackers();
  lastSnapshotHwnd = null;
  lastSnapshotId = null;
}

/**
 * Normalizes an HWND value (hex string "0x...", bare hex, decimal string, or number)
 * into canonical uppercase "0x..." hex string compatible with the C# worker.
 */
function normalizeHwndValue(rawHwnd) {
  if (rawHwnd === null || rawHwnd === undefined) {
    return undefined;
  }
  if (typeof rawHwnd === 'number') {
    if (Number.isFinite(rawHwnd) && Number.isInteger(rawHwnd) && rawHwnd > 0) {
      return '0x' + rawHwnd.toString(16).toUpperCase();
    }
    return undefined;
  }
  if (typeof rawHwnd === 'string') {
    const trimmed = rawHwnd.trim();
    if (!trimmed) {
      return undefined;
    }
    if (/^0x[0-9a-f]+$/i.test(trimmed)) {
      const val = BigInt(trimmed);
      return val > 0n ? '0x' + trimmed.slice(2).toUpperCase() : undefined;
    }
    if (/^[0-9]+$/.test(trimmed)) {
      try {
        const val = BigInt(trimmed);
        return val > 0n ? '0x' + val.toString(16).toUpperCase() : undefined;
      } catch (_e) {
        return trimmed;
      }
    }
    if (/^[0-9a-f]+$/i.test(trimmed)) {
      return '0x' + trimmed.toUpperCase();
    }
    return trimmed;
  }
  return undefined;
}

function normalizeRefIdValue(rawRef) {
  if (typeof rawRef !== 'string') return rawRef;
  const trimmed = rawRef.trim();
  if (!trimmed) return trimmed;
  if (/^s\d+:[A-Za-z0-9_]+$/i.test(trimmed)) {
    return '@' + trimmed;
  }
  return trimmed;
}

function extractSessionIdFromRef(refId) {
  if (typeof refId !== 'string') return null;
  const m = refId.trim().match(/^@?(s\d+):[A-Za-z0-9_]+/i);
  return m ? m[1].toLowerCase() : null;
}

function recordRefTokenHwnd(refToken, normHwnd) {
  if (typeof refToken !== 'string' || !normHwnd) return;
  const trimmed = refToken.trim();
  if (!trimmed) return;
  const m = trimmed.match(/^@?(s\d+):([A-Za-z0-9_]+)$/i);
  if (m) {
    const sid = m[1].toLowerCase();
    const key = m[2].toLowerCase();
    sessionHwndMap.set(sid, normHwnd);
    lastSnapshotId = sid;
    refHwndMap.set(`@${sid}:${key}`, normHwnd);
    refHwndMap.set(`${sid}:${key}`, normHwnd);
    refHwndMap.set(key, normHwnd);
  }
}

function recordSessionHwnds(result) {
  if (!result || typeof result !== 'object') return;
  const normHwnd = normalizeHwndValue(result.hwnd);
  if (normHwnd) {
    if (
      typeof result.snapshot_id === 'string' ||
      Array.isArray(result.nodes) ||
      Array.isArray(result.matches) ||
      Array.isArray(result.diff)
    ) {
      lastSnapshotHwnd = normHwnd;
    }
    if (typeof result.snapshot_id === 'string' && result.snapshot_id.trim()) {
      const sid = result.snapshot_id.trim().toLowerCase();
      sessionHwndMap.set(sid, normHwnd);
      lastSnapshotId = sid;
    }
    for (const key of ['nodes', 'matches', 'diff', 'added', 'changed']) {
      if (Array.isArray(result[key])) {
        for (const item of result[key]) {
          if (typeof item === 'string') {
            const firstCol = item.replace(/^[+~-]\s*/, '').split('|')[0].trim();
            recordRefTokenHwnd(firstCol, normHwnd);
          } else if (item && typeof item === 'object') {
            if (typeof item.ref === 'string') recordRefTokenHwnd(item.ref, normHwnd);
            if (typeof item.ref_id === 'string') recordRefTokenHwnd(item.ref_id, normHwnd);
          }
        }
      }
    }
  }
  if (result.snapshot_after && typeof result.snapshot_after === 'object') {
    recordSessionHwnds(result.snapshot_after);
  }
  if (result.popup_snapshot && typeof result.popup_snapshot === 'object') {
    recordSessionHwnds(result.popup_snapshot);
  }
}

function extractRawRefId(obj) {
  if (!obj || typeof obj !== 'object' || Array.isArray(obj)) return '';
  for (const key of ['ref', 'ref_id', 'id', 'element_id']) {
    if (typeof obj[key] === 'string' && obj[key].trim()) {
      return obj[key].trim();
    }
  }
  return '';
}

function resolveHwndFromRef(rawRef) {
  if (!rawRef) return undefined;
  const sid = extractSessionIdFromRef(rawRef);
  if (sid && sessionHwndMap.has(sid)) {
    return sessionHwndMap.get(sid);
  }
  const norm = normalizeRefIdValue(rawRef);
  return refHwndMap.get(norm.toLowerCase()) || refHwndMap.get(rawRef.toLowerCase()) || undefined;
}

function inferBatchHwnd(args) {
  if (!args || typeof args !== 'object') return undefined;
  const direct = normalizeHwndValue(args.hwnd);
  if (direct) return direct;
  const topRef = extractRawRefId(args);
  if (topRef) {
    const mapped = resolveHwndFromRef(topRef);
    if (mapped) return mapped;
  }
  const steps = Array.isArray(args.steps) && args.steps.length > 0
    ? args.steps
    : (Array.isArray(args.actions) ? args.actions : []);
  let hasBareRef = Boolean(topRef);
  for (const step of steps) {
    if (typeof step === 'string') {
      const trimmed = step.trim();
      if (!trimmed) continue;
      const mapped = resolveHwndFromRef(trimmed);
      if (mapped) return mapped;
      hasBareRef = true;
      continue;
    }
    if (!step || typeof step !== 'object') continue;
    const stepHwnd = normalizeHwndValue(step.hwnd);
    if (stepHwnd) return stepHwnd;
    const rawRef = extractRawRefId(step);
    if (rawRef) {
      const mapped = resolveHwndFromRef(rawRef);
      if (mapped) return mapped;
      hasBareRef = true;
    }
  }
  if (hasBareRef && lastSnapshotHwnd) {
    return lastSnapshotHwnd;
  }
  return undefined;
}

function normalizeHwndField(obj) {
  if (!obj || typeof obj !== 'object' || !('hwnd' in obj)) return;
  const norm = normalizeHwndValue(obj.hwnd);
  if (norm) {
    obj.hwnd = norm;
  } else {
    delete obj.hwnd;
  }
}

function normalizeRectField(rawRect) {
  const norm = normalizeFlexibleRect(rawRect);
  return norm || undefined;
}

const ACTION_ALIASES = {
  ...FACILITATOR_ACTION_ALIASES,
  send_keys_post: 'type_text',
  wheel: 'mouse_wheel',
  scroll_wheel: 'mouse_wheel',
  physical_scroll: 'mouse_wheel',
  drag: 'drag_and_drop',
  physical_drag: 'drag_and_drop',
  stroke: 'drag_and_drop',
  hotkey: 'physical_type',
  key_combo: 'physical_type',
  press: 'physical_type',
  shortcut: 'physical_type',
  send_keys: 'physical_type',
  type: 'physical_type',
  close: 'close_window',
  close_window: 'close_window',
  close_app: 'close_window',
  quit: 'close_window',
  exit: 'close_window',
  open: 'launch_app',
  start: 'launch_app',
  launch: 'launch_app',
  start_app: 'launch_app',
  fill: 'set_value',
  write: 'set_value',
  input: 'set_value',
  enter_text: 'set_value',
  move: 'move_window',
  move_to_monitor: 'move_window',
  resize: 'resize_window',
  maximize: 'window_state',
  minimize: 'window_state',
  restore: 'window_state',
  wait_closed: 'wait_window_closed',
  sleep: 'sleep_ms'
};

function normalizeKeyComboToken(tok) {
  return canonicalizeKeyToken(tok);
}

function extractPointXY(val) {
  const pt = parseFlexiblePoint(val);
  if (pt && !pt.anchor) {
    return pt;
  }
  return null;
}

function normalizeActionName(rawAction) {
  if (typeof rawAction !== 'string') return undefined;
  const trimmed = camelToSnake(rawAction.trim()).toLowerCase();
  if (!trimmed) return undefined;
  return ACTION_ALIASES[trimmed] || trimmed;
}

function hasElementSelectors(obj) {
  if (!obj || typeof obj !== 'object') return false;
  return Boolean(
    (typeof obj.ref === 'string' && obj.ref.trim()) ||
    (typeof obj.ref_id === 'string' && obj.ref_id.trim()) ||
    (typeof obj.automation_id === 'string' && obj.automation_id.trim()) ||
    (typeof obj.target_automation_id === 'string' && obj.target_automation_id.trim()) ||
    (typeof obj.name === 'string' && obj.name.trim()) ||
    (typeof obj.control_type === 'string' && obj.control_type.trim()) ||
    (typeof obj.contains === 'string' && obj.contains.trim()) ||
    (typeof obj.target_role === 'string' && obj.target_role.trim()) ||
    (typeof obj.target_name_contains === 'string' && obj.target_name_contains.trim())
  );
}

function normalizeCommonUiFields(obj) {
  if (!obj || typeof obj !== 'object' || Array.isArray(obj)) return obj;

  flattenSemanticContainers(obj, 'cu_run', { shellTargetEnum: DEFAULT_SHELL_TARGETS });
  coerceFieldTypes(obj, 'cu_run');

  facilitateRunStep(obj, { shellTargetEnum: DEFAULT_SHELL_TARGETS });

  normalizeHwndField(obj);

  if (obj.title !== undefined && obj.title_contains === undefined) {
    obj.title_contains = obj.title;
  }
  delete obj.title;

  if (obj.process_name !== undefined && obj.process === undefined) {
    obj.process = obj.process_name;
  }
  delete obj.process_name;

  if (obj.exclude_antigravity !== undefined && obj.exclude_harness === undefined) {
    obj.exclude_harness = Boolean(obj.exclude_antigravity);
  }
  delete obj.exclude_antigravity;

  if (obj.from !== undefined) {
    const fp = extractPointXY(obj.from);
    if (fp) {
      if (obj.x === undefined) obj.x = fp.x;
      if (obj.y === undefined) obj.y = fp.y;
      if (obj.from_x === undefined) obj.from_x = fp.x;
      if (obj.from_y === undefined) obj.from_y = fp.y;
    }
    delete obj.from;
  }
  if (obj.to !== undefined) {
    const tp = extractPointXY(obj.to);
    if (tp) {
      if (obj.to_x === undefined) obj.to_x = tp.x;
      if (obj.to_y === undefined) obj.to_y = tp.y;
    }
    delete obj.to;
  }

  const rawRef = extractRawRefId(obj);
  if (rawRef) {
    const normRef = normalizeRefIdValue(rawRef);
    obj.ref = normRef;
    obj.ref_id = normRef;
  }
  delete obj.id;
  delete obj.element_id;

  const rawAct = obj.action !== undefined ? obj.action : obj.op;
  const rawActLower = typeof rawAct === 'string' ? camelToSnake(rawAct.trim()).toLowerCase() : '';
  if (
    (rawActLower === 'physical_drag' ||
      rawActLower === 'stroke' ||
      ((rawActLower === 'drag' || rawActLower === 'drag_to' || rawActLower === 'drag_and_drop') &&
        obj.atomic_physical === true)) &&
    obj.use_physical_drag === undefined
  ) {
    obj.use_physical_drag = true;
  }
  if (
    (rawActLower === 'drag' || rawActLower === 'drag_to') &&
    obj.allow_foreground_fallback === undefined &&
    obj.allow_physical_fallback === undefined
  ) {
    obj.allow_foreground_fallback = true;
  }
  if (rawActLower === 'physical_scroll' && obj.force_foreground_fallback === undefined) {
    obj.force_foreground_fallback = true;
  }
  if ((rawActLower === 'maximize' || rawActLower === 'minimize' || rawActLower === 'restore') && obj.state === undefined) {
    obj.state = rawActLower;
  }
  let normAct = normalizeActionName(rawAct);
  if (rawActLower === 'type') {
    normAct = hasElementSelectors(obj) ? 'type_text' : 'physical_type';
  }
  if (normAct !== undefined) {
    obj.action = normAct;
  }
  delete obj.op;

  if (obj.app !== undefined && normAct !== 'launch_app') {
    if (obj.process === undefined) {
      obj.process = obj.app;
    }
    delete obj.app;
  }

  if (normAct === 'sleep_ms') {
    if (obj.ms === undefined && obj.wait_ms !== undefined) {
      obj.ms = obj.wait_ms;
      delete obj.wait_ms;
    } else if (obj.ms === undefined && obj.timeout_ms !== undefined) {
      obj.ms = obj.timeout_ms;
      delete obj.timeout_ms;
    }
  }

  if (obj.keys !== undefined || obj.hotkey !== undefined || obj.shortcut !== undefined || obj.combo !== undefined) {
    applyKeyInputCanonicalization(obj, { isKeyAction: normAct === 'physical_type' });
  }

  if (obj.count !== undefined && obj.repeat === undefined) {
    obj.repeat = obj.count;
  }
  delete obj.count;

  if (obj.wheel_delta !== undefined && obj.delta === undefined) {
    obj.delta = obj.wheel_delta;
  }
  delete obj.wheel_delta;

  if (obj.screen_x !== undefined && obj.x === undefined) {
    obj.x = obj.screen_x;
  }
  if (obj.screen_y !== undefined && obj.y === undefined) {
    obj.y = obj.screen_y;
  }
  if ((obj.screen_x !== undefined || obj.screen_y !== undefined) && obj.is_screen_coords === undefined) {
    obj.is_screen_coords = true;
  }
  delete obj.screen_x;
  delete obj.screen_y;

  if (obj.until !== undefined && obj.condition === undefined) {
    obj.condition = obj.until;
  }
  delete obj.until;

  if (obj.allow_physical_fallback !== undefined && obj.allow_foreground_fallback === undefined) {
    obj.allow_foreground_fallback = Boolean(obj.allow_physical_fallback);
  }

  normalizeWaitStepFields(obj);

  return obj;
}

function normalizeWaitStepFields(obj) {
  if (!obj || typeof obj !== 'object' || Array.isArray(obj)) return obj;

  if (typeof obj.state === 'string') {
    const stLow = obj.state.trim().toLowerCase();
    if (stLow === 'closed' || stLow === 'disappeared' || stLow === 'hidden' || stLow === 'removed') {
      obj.state = 'gone';
    } else if (stLow === 'visible' || stLow === 'exists' || stLow === 'found' || stLow === 'open') {
      obj.state = 'present';
    } else if (stLow === 'ready' || stLow === 'clickable') {
      obj.state = 'enabled';
    }
  }

  const hasWinSelector = Boolean(
    (typeof obj.class_name === 'string' && obj.class_name.trim()) ||
    (typeof obj.title_contains === 'string' && obj.title_contains.trim())
  );
  const hasSelectors = hasElementSelectors(obj);

  if (obj.action === 'wait_el' && !hasSelectors && (hasWinSelector || obj.state === 'gone')) {
    obj.action = obj.state === 'gone' ? 'wait_window_closed' : 'wait_for_window';
    delete obj.state;
    if (obj.same_pid === undefined) obj.same_pid = true;
    if (obj.action === 'wait_window_closed' && obj.restore_parent_hwnd === undefined && !obj.hwnd) {
      obj.restore_parent_hwnd = true;
    }
  } else if (obj.action === 'wait') {
    if (hasSelectors) {
      obj.action = 'wait_el';
    } else if (hasWinSelector || obj.state === 'gone') {
      obj.action = obj.state === 'gone' ? 'wait_window_closed' : 'wait_for_window';
      delete obj.state;
      if (obj.same_pid === undefined) obj.same_pid = true;
      if (obj.action === 'wait_window_closed' && obj.restore_parent_hwnd === undefined && !obj.hwnd) {
        obj.restore_parent_hwnd = true;
      }
    } else if (
      obj.ms !== undefined ||
      obj.wait_ms !== undefined ||
      obj.sleep_ms !== undefined ||
      obj.timeout_ms !== undefined
    ) {
      if (obj.ms === undefined) {
        obj.ms = obj.wait_ms !== undefined
          ? obj.wait_ms
          : (obj.sleep_ms !== undefined ? obj.sleep_ms : obj.timeout_ms);
      }
      delete obj.wait_ms;
      obj.action = 'sleep_ms';
    }
  } else if (obj.action === 'wait_window_closed') {
    if (obj.restore_parent_hwnd === undefined && !obj.hwnd) {
      obj.restore_parent_hwnd = true;
    }
  }

  return obj;
}

// ============================================================================
// Compact DSL `ops` v2 Parser (100% v1 compatible + `expect` & `wait_el`)
// ============================================================================
const COMPACT_OPS_VALID_MODIFIERS = new Set(['shift', 'ctrl', 'alt']);
const COMPACT_OPS_VALID_BUTTONS = new Set(['right', 'double', 'middle']);
const COMPACT_OPS_VALID_SCROLL_DIRS = new Set(['up', 'down', 'left', 'right']);
const WAIT_EL_VALID_STATES = new Set(['present', 'enabled', 'gone']);

function readQuotedToken(str, startIdx = 0) {
  if (typeof str !== 'string' || startIdx < 0 || startIdx >= str.length) return null;
  const quote = str[startIdx];
  if (quote !== '"' && quote !== "'") return null;

  let out = '';
  let i = startIdx + 1;
  if (quote === "'") {
    // Raw single-quoted string: verbatim content (ideal for Windows paths), '' -> '
    while (i < str.length) {
      const ch = str[i];
      if (ch === "'") {
        if (str[i + 1] === "'") {
          out += "'";
          i += 2;
          continue;
        }
        return { value: out, nextIndex: i + 1, quote };
      }
      out += ch;
      i += 1;
    }
    return null;
  }

  // Double-quoted string: detect Windows drive/UNC paths to keep \t/\n/\r verbatim
  let scan = startIdx + 1;
  let closeIdx = -1;
  while (scan < str.length) {
    if (str[scan] === '\\') {
      if (scan + 1 >= str.length) return null;
      scan += 2;
      continue;
    }
    if (str[scan] === '"') {
      closeIdx = scan;
      break;
    }
    scan += 1;
  }
  if (closeIdx < 0) return null;

  const rawInner = str.slice(startIdx + 1, closeIdx);
  const isWinPath = /^(?:[A-Za-z]:\\|\\\\[^\\]|\\\\\\\\[^\\])/.test(rawInner);

  i = startIdx + 1;
  while (i < closeIdx) {
    const ch = str[i];
    if (ch === '\\') {
      const next = str[i + 1];
      if (next === '\\') out += '\\';
      else if (next === '"') out += '"';
      else if (!isWinPath && next === 'n') out += '\n';
      else if (!isWinPath && next === 'r') out += '\r';
      else if (!isWinPath && next === 't') out += '\t';
      else out += '\\' + next;
      i += 2;
      continue;
    }
    out += ch;
    i += 1;
  }
  return { value: out, nextIndex: closeIdx + 1, quote };
}

function readQuotedAndTail(str, startIdx = 0) {
  const tok = readQuotedToken(str, startIdx);
  if (!tok) return null;
  if (tok.nextIndex < str.length && !/\s/.test(str[tok.nextIndex])) {
    return null;
  }
  return {
    value: tok.value,
    tail: str.slice(tok.nextIndex).trim(),
    nextIndex: tok.nextIndex
  };
}

function parseExactQuotedString(str) {
  if (typeof str !== 'string') return null;
  const s = str.trim();
  const tok = readQuotedToken(s, 0);
  if (!tok || tok.nextIndex !== s.length) return null;
  return tok.value;
}

function parseCoordPairToken(token) {
  let s = String(token || '').trim();
  if (s.startsWith('(') && s.endsWith(')')) {
    s = s.slice(1, -1).trim();
  }
  const m = s.match(/^(-?\d+(?:\.\d+)?%?),(-?\d+(?:\.\d+)?%?)$/);
  if (!m) return null;
  const x = parseFlexibleCoordValue(m[1]);
  const y = parseFlexibleCoordValue(m[2]);
  if (x === null || y === null) return null;
  return { x, y };
}

function parseDragPairToken(token) {
  const m = String(token || '').match(/^(-?\d+),(-?\d+)->(-?\d+),(-?\d+)$/);
  if (!m) return null;
  return {
    start_x: Number(m[1]),
    start_y: Number(m[2]),
    end_x: Number(m[3]),
    end_y: Number(m[4])
  };
}

function readTargetAndTail(str, { allowBareRole = false } = {}) {
  const s = typeof str === 'string' ? str.trim() : '';
  if (!s) return null;

  if (s.startsWith('@')) {
    const m = s.match(/^(@\S+)(?:\s+(.*))?$/);
    if (!m || m[1].length < 2) return null;
    return { target: { ref_id: normalizeRefIdValue(m[1]) }, tail: (m[2] || '').trim() };
  }

  if (s[0] === '"' || s[0] === "'") {
    const qt = readQuotedAndTail(s, 0);
    if (qt && qt.value.trim().startsWith('@') && qt.value.trim().length >= 2) {
      return { target: { ref_id: normalizeRefIdValue(qt.value.trim()) }, tail: qt.tail };
    }
  }

  const prefixMatch = s.match(/^([A-Za-z][A-Za-z0-9_]*):/);
  if (prefixMatch) {
    const prefix = prefixMatch[1];
    const low = prefix.toLowerCase();
    if (low === 'ref') {
      const afterRef = s.slice(prefixMatch[0].length).trim();
      if (afterRef.startsWith('@')) {
        const rm = afterRef.match(/^(@\S+)(?:\s+(.*))?$/);
        if (rm && rm[1].length >= 2) {
          return { target: { ref_id: normalizeRefIdValue(rm[1]) }, tail: (rm[2] || '').trim() };
        }
      }
      const rqt = readQuotedAndTail(s, prefixMatch[0].length);
      if (rqt && rqt.value.trim()) {
        return { target: { ref_id: normalizeRefIdValue(rqt.value.trim()) }, tail: rqt.tail };
      }
      return null;
    }
    const qt = readQuotedAndTail(s, prefixMatch[0].length);
    if (!qt) return null;
    if (low === 'aid') {
      return { target: { automation_id: qt.value }, tail: qt.tail };
    }
    if (low === 'name') {
      return { target: { target_name_contains: qt.value }, tail: qt.tail };
    }
    return { target: { target_role: prefix, target_name_contains: qt.value }, tail: qt.tail };
  }

  if (allowBareRole) {
    const bareMatch = s.match(/^([A-Za-z][A-Za-z0-9_]*)(?:\s+(.*))?$/);
    if (bareMatch) {
      return { target: { target_role: bareMatch[1] }, tail: (bareMatch[2] || '').trim() };
    }
  }

  return null;
}

function parseCompactTarget(str, { allowBareRole = false } = {}) {
  const res = readTargetAndTail(str, { allowBareRole });
  if (!res || res.tail !== '') return null;
  return res.target;
}

function compactOpsError(lineNum, lineText, expected, example) {
  return new OpsParseError(
    lineNum,
    lineText,
    expected,
    example || 'invoke @s1:btn_ok'
  );
}

function parseExpectOp(lineNum, line, rest) {
  const expectedSyntax =
    'expect #ClassName | "title" [!exists] | expect <@ref|Role:"name"|aid:"Id"|name:"..."> [val:"..."] [!exists] [enabled|disabled]';
  const example = 'expect #32770 | expect Button:"Salva" enabled | expect aid:"Total" val:"100"';

  if (!rest) {
    throw compactOpsError(lineNum, line, expectedSyntax, example);
  }

  const step = { action: 'expect' };
  let tail = '';
  let isWindowTarget = false;

  const prefixMatch = rest.match(/^([A-Za-z][A-Za-z0-9_]*):/);
  if (prefixMatch) {
    const qt = readQuotedAndTail(rest, prefixMatch[0].length);
    if (!qt) {
      throw compactOpsError(lineNum, line, expectedSyntax, example);
    }
    const prefix = prefixMatch[1];
    const low = prefix.toLowerCase();
    if (low === 'aid') {
      step.automation_id = qt.value;
    } else if (low === 'name') {
      step.target_name_contains = qt.value;
    } else {
      step.target_role = prefix;
      step.target_name_contains = qt.value;
    }
    tail = qt.tail;
  } else if (rest[0] === '"' || rest[0] === "'") {
    const qt = readQuotedAndTail(rest, 0);
    if (!qt) {
      throw compactOpsError(lineNum, line, expectedSyntax, example);
    }
    step.title_contains = qt.value;
    tail = qt.tail;
    isWindowTarget = true;
  } else if (rest.startsWith('@')) {
    const refMatch = rest.match(/^(@\S+)(?:\s+(.*))?$/);
    if (!refMatch || refMatch[1].length < 2) {
      throw compactOpsError(lineNum, line, expectedSyntax, example);
    }
    step.ref = normalizeRefIdValue(refMatch[1]);
    tail = (refMatch[2] || '').trim();
  } else if (rest.startsWith('#')) {
    const classMatch = rest.match(/^(#\S+)(?:\s+(.*))?$/);
    if (!classMatch || classMatch[1].length < 2) {
      throw compactOpsError(lineNum, line, expectedSyntax, example);
    }
    step.class_name = classMatch[1];
    tail = (classMatch[2] || '').trim();
    isWindowTarget = true;
  } else {
    throw compactOpsError(lineNum, line, expectedSyntax, example);
  }

  let rem = tail;
  let sawVal = false;
  let sawExists = false;
  let sawEnabled = false;

  while (rem.length > 0) {
    if (/^val:/i.test(rem)) {
      const qt = readQuotedAndTail(rem, 4);
      if (!qt || isWindowTarget || sawVal) {
        throw compactOpsError(lineNum, line, expectedSyntax, example);
      }
      step.value_contains = qt.value;
      sawVal = true;
      rem = qt.tail;
      continue;
    }

    const notExistsMatch = rem.match(/^!exists(?:\s+(.*))?$/);
    if (notExistsMatch) {
      if (sawExists) {
        throw compactOpsError(lineNum, line, expectedSyntax, example);
      }
      step.exists = false;
      sawExists = true;
      rem = (notExistsMatch[1] || '').trim();
      continue;
    }

    const enabledMatch = rem.match(/^(enabled|disabled)(?:\s+(.*))?$/);
    if (enabledMatch) {
      if (isWindowTarget || sawEnabled) {
        throw compactOpsError(lineNum, line, expectedSyntax, example);
      }
      step.enabled = enabledMatch[1] === 'enabled';
      sawEnabled = true;
      rem = (enabledMatch[2] || '').trim();
      continue;
    }

    throw compactOpsError(lineNum, line, expectedSyntax, example);
  }

  return step;
}

function parseWaitElOp(lineNum, line, rest) {
  const expectedSyntax =
    'wait_el <Role:"name"|"name"|aid:"AutomationId"|name:"..."> [timeout_ms] [present|enabled|gone]';
  const example = 'wait_el Button:"Salva" 5000 enabled | wait_el "Caricamento" gone 8000';

  if (!rest) {
    throw compactOpsError(lineNum, line, expectedSyntax, example);
  }

  const step = { action: 'wait_el' };
  let tail = '';

  const prefixMatch = rest.match(/^([A-Za-z][A-Za-z0-9_]*):/);
  if (prefixMatch) {
    const qt = readQuotedAndTail(rest, prefixMatch[0].length);
    if (!qt) {
      throw compactOpsError(lineNum, line, expectedSyntax, example);
    }
    const prefix = prefixMatch[1];
    const low = prefix.toLowerCase();
    if (low === 'aid') {
      step.automation_id = qt.value;
    } else if (low === 'name') {
      step.target_name_contains = qt.value;
    } else {
      step.target_role = prefix;
      step.target_name_contains = qt.value;
    }
    tail = qt.tail;
  } else if (rest[0] === '"' || rest[0] === "'") {
    const qt = readQuotedAndTail(rest, 0);
    if (!qt) {
      throw compactOpsError(lineNum, line, expectedSyntax, example);
    }
    step.target_name_contains = qt.value;
    tail = qt.tail;
  } else {
    throw compactOpsError(lineNum, line, expectedSyntax, example);
  }

  let timeoutMs = null;
  let state = null;
  const tokens = tail ? tail.split(/\s+/) : [];
  for (const tok of tokens) {
    if (/^\d+$/.test(tok)) {
      if (timeoutMs !== null) {
        throw compactOpsError(lineNum, line, expectedSyntax, example);
      }
      timeoutMs = Number(tok);
      continue;
    }
    const low = tok.toLowerCase();
    if (WAIT_EL_VALID_STATES.has(low)) {
      if (state !== null) {
        throw compactOpsError(lineNum, line, expectedSyntax, example);
      }
      state = low;
      continue;
    }
    throw compactOpsError(lineNum, line, expectedSyntax, example);
  }

  step.state = state || 'present';
  step.timeout_ms = timeoutMs !== null ? timeoutMs : 3000;
  return step;
}

/**
 * Parses compact DSL v2 `ops` text into native C# worker step objects.
 */
function parseCompactOps(opsText) {
  if (typeof opsText !== 'string') {
    throw new OpsParseError(
      0,
      String(opsText),
      'multi-line DSL string',
      'invoke @s1:btn_salva\\nwait #32770 3000\\nexpect #32770'
    );
  }
  const steps = [];
  const lines = opsText.split(/\r?\n/);

  for (let i = 0; i < lines.length; i++) {
    const lineNum = i + 1;
    const line = lines[i].trim();
    if (!line || line.startsWith('#')) {
      continue;
    }

    const headMatch = line.match(/^([A-Za-z_]+)(?:\s+(.*))?$/);
    if (!headMatch) {
      throw compactOpsError(
        lineNum,
        line,
        "<cmd> [args...] (launch_app|invoke|toggle|click|clicks|drag|drags|scroll|set|type|keys|sleep|wait|wait_closed|close|expect|wait_el); use '...' for raw Windows paths",
        'invoke @s1:btn_salva'
      );
    }

    const rawCmd = headMatch[1];
    const rest = (headMatch[2] || '').trim();
    const cmd = normalizeCompactOpVerb(rawCmd);

    if (cmd === 'launch_app') {
      const expected = `launch_app "<cmd>" ["<args>"] [reuse] [foreground] (or '...')`;
      const example = "launch_app 'notepad.exe' reuse";
      if (!rest) {
        throw compactOpsError(lineNum, line, expected, example);
      }
      let command = '';
      let rem = '';
      if (rest[0] === '"' || rest[0] === "'") {
        const cmdQt = readQuotedAndTail(rest, 0);
        if (!cmdQt || !cmdQt.value) {
          throw compactOpsError(lineNum, line, expected, example);
        }
        command = cmdQt.value;
        rem = cmdQt.tail;
      } else {
        const bareCmd = rest.match(/^(\S+)(?:\s+(.*))?$/);
        if (!bareCmd) {
          throw compactOpsError(lineNum, line, expected, example);
        }
        command = bareCmd[1];
        rem = (bareCmd[2] || '').trim();
      }
      let argsVal;
      let reuse = false;
      let background;
      if (rem && (rem[0] === '"' || rem[0] === "'")) {
        const argsQt = readQuotedAndTail(rem, 0);
        if (!argsQt) {
          throw compactOpsError(lineNum, line, expected, example);
        }
        argsVal = argsQt.value;
        rem = argsQt.tail;
      }
      if (rem) {
        const flags = rem.split(/\s+/).filter(Boolean);
        for (const f of flags) {
          const low = f.toLowerCase();
          if (low === 'reuse' || low === 'reuse_existing') {
            reuse = true;
          } else if (low === 'foreground' || low === 'fg' || low === 'background=false' || low === 'bg=false') {
            background = false;
          } else if (low === 'background' || low === 'bg' || low === 'background=true' || low === 'bg=true') {
            background = true;
          } else {
            throw compactOpsError(lineNum, line, expected, example);
          }
        }
      }
      steps.push({
        action: 'launch_app',
        command,
        ...(argsVal ? { args: argsVal } : {}),
        ...(reuse ? { reuse_existing: true } : {}),
        ...(background === false ? { background: false } : {})
      });
      continue;
    }

    if (cmd === 'invoke') {
      const target = parseCompactTarget(rest, { allowBareRole: true });
      if (!target) {
        throw compactOpsError(
          lineNum,
          line,
          'invoke <@ref_id> | invoke <Role>:"<name>" | invoke <Role>',
          'invoke @s1:btn_ok | invoke Button:"Salva"'
        );
      }
      steps.push({ action: 'invoke', ...target });
      continue;
    }

    if (cmd === 'toggle') {
      const target = parseCompactTarget(rest, { allowBareRole: false });
      if (!target) {
        throw compactOpsError(
          lineNum,
          line,
          'toggle <@ref_id> | toggle <Role>:"<name>"',
          'toggle @s1:chk_ok | toggle CheckBox:"Conferma"'
        );
      }
      steps.push({ action: 'toggle', ...target });
      continue;
    }

    if (cmd === 'click') {
      const normRest = rest.replace(/\(\s*([^)]+?)\s*\)/g, (_, inner) => inner.replace(/\s*,\s*/g, ','));
      const coordMatch =
        normRest.match(/^(-?\d+(?:\.\d+)?%?),(-?\d+(?:\.\d+)?%?)(?:\s+([A-Za-z]+))?$/) ||
        normRest.match(/^(-?\d+(?:\.\d+)?%?)\s+(-?\d+(?:\.\d+)?%?)(?:\s+([A-Za-z]+))?$/);
      if (coordMatch) {
        const px = parseFlexibleCoordValue(coordMatch[1]);
        const py = parseFlexibleCoordValue(coordMatch[2]);
        if (px !== null && py !== null) {
          const step = {
            action: 'physical_click',
            x: px,
            y: py
          };
          if (coordMatch[3]) {
            const btn = coordMatch[3].toLowerCase();
            if (!COMPACT_OPS_VALID_BUTTONS.has(btn)) {
              throw compactOpsError(
                lineNum,
                line,
                'click <x>,<y> [right|double|middle]',
                'click 120,240 right'
              );
            }
            step.button = btn;
          }
          steps.push(step);
          continue;
        }
      }
      const anchorParts = normRest.split(/\s+/).filter(Boolean);
      const anchor = anchorParts.length >= 1 ? normalizeSemanticAnchor(anchorParts[0]) : null;
      if (anchor && anchorParts.length <= 2) {
        const step = { action: 'physical_click', anchor };
        if (anchorParts[1]) {
          const btn = anchorParts[1].toLowerCase();
          if (COMPACT_OPS_VALID_BUTTONS.has(btn)) {
            step.button = btn;
          } else {
            throw compactOpsError(
              lineNum,
              line,
              'click <x>,<y> [right|double|middle] | click <anchor> [right|double|middle]',
              'click center'
            );
          }
        }
        steps.push(step);
        continue;
      }
      const target = parseCompactTarget(rest, { allowBareRole: false });
      if (!target) {
        throw compactOpsError(
          lineNum,
          line,
          'click <x>,<y> [right|double|middle] | click <@ref_id> | click <Role>:"<name>"',
          'click 120,240 | click @s1:btn_ok'
        );
      }
      steps.push({ action: 'click', ...target });
      continue;
    }

    if (cmd === 'clicks') {
      const tokens = rest ? rest.split(/\s+/) : [];
      if (tokens.length === 0) {
        throw compactOpsError(
          lineNum,
          line,
          'clicks <x1>,<y1> [<x2>,<y2> ...]',
          'clicks 100,200 150,200'
        );
      }
      for (const tok of tokens) {
        const pt = parseCoordPairToken(tok);
        if (!pt) {
          throw compactOpsError(
            lineNum,
            line,
            'clicks <x1>,<y1> [<x2>,<y2> ...]',
            'clicks 100,200 150,200'
          );
        }
        steps.push({ action: 'physical_click', x: pt.x, y: pt.y });
      }
      continue;
    }

    if (cmd === 'double_click' || cmd === 'right_click') {
      const coordMatch =
        rest.match(/^(-?\d+%?),(-?\d+%?)$/) ||
        rest.match(/^(-?\d+%?)\s+(-?\d+%?)$/);
      if (coordMatch) {
        const px = parseFlexibleCoordValue(coordMatch[1]);
        const py = parseFlexibleCoordValue(coordMatch[2]);
        if (px !== null && py !== null) {
          steps.push({ action: `${cmd}_at`, x: px, y: py });
          continue;
        }
      }
      const anchor = normalizeSemanticAnchor(rest);
      if (anchor) {
        steps.push({ action: `${cmd}_at`, anchor });
        continue;
      }
      const target = parseCompactTarget(rest, { allowBareRole: false });
      if (!target) {
        throw compactOpsError(
          lineNum,
          line,
          `${cmd} <x>,<y> | ${cmd} <@ref_id> | ${cmd} <Role>:"<name>"`,
          `${cmd} 120,240`
        );
      }
      steps.push({ action: cmd, ...target });
      continue;
    }

    if (cmd === 'mouse_move') {
      const coordMatch =
        rest.match(/^(-?\d+%?),(-?\d+%?)$/) ||
        rest.match(/^(-?\d+%?)\s+(-?\d+%?)$/);
      if (coordMatch) {
        const px = parseFlexibleCoordValue(coordMatch[1]);
        const py = parseFlexibleCoordValue(coordMatch[2]);
        if (px !== null && py !== null) {
          steps.push({ action: 'mouse_move', x: px, y: py });
          continue;
        }
      }
      const anchor = normalizeSemanticAnchor(rest);
      if (anchor) {
        steps.push({ action: 'mouse_move', anchor });
        continue;
      }
      throw compactOpsError(
        lineNum,
        line,
        'mouse_move <x>,<y> | mouse_move <x%> <y%> | mouse_move <anchor>',
        'mouse_move 50%,50%'
      );
    }

    if (cmd === 'drag' || cmd === 'drag_and_drop') {
      const normDragRest = rest
        .replace(/\(\s*([^)]+?)\s*\)/g, (_, inner) => `(${inner.replace(/\s*,\s*/g, ',')})`)
        .replace(/\s*->\s*/g, '->');
      const tokens = normDragRest ? normDragRest.split(/\s+/) : [];
      const modifiers = [];
      while (tokens.length > 0 && COMPACT_OPS_VALID_MODIFIERS.has(tokens[tokens.length - 1].toLowerCase())) {
        modifiers.unshift(tokens.pop().toLowerCase());
      }
      const pts = [];
      if (tokens.length === 1 && tokens[0].includes('->')) {
        for (const part of tokens[0].split('->')) {
          const pt = parseCoordPairToken(part);
          if (!pt) {
            throw compactOpsError(
              lineNum,
              line,
              'drag <x1>,<y1> <x2>,<y2> [x3,y3 ...] [shift|ctrl|alt] | drag <x1> <y1> <x2> <y2>',
              'drag 100,100 300,200 shift'
            );
          }
          pts.push(pt);
        }
      } else if (tokens.length === 4 && tokens.every((t) => /^-?\d+(?:\.\d+)?%?$/.test(t))) {
        pts.push({ x: parseFlexibleCoordValue(tokens[0]), y: parseFlexibleCoordValue(tokens[1]) });
        pts.push({ x: parseFlexibleCoordValue(tokens[2]), y: parseFlexibleCoordValue(tokens[3]) });
      } else {
        for (const tok of tokens) {
          const pt = parseCoordPairToken(tok);
          if (!pt) {
            throw compactOpsError(
              lineNum,
              line,
              'drag <x1>,<y1> <x2>,<y2> [x3,y3 ...] [shift|ctrl|alt] | drag <x1>,<y1>-><x2>,<y2>[->x3,y3...] [shift|ctrl|alt]',
              'drag 100,100 300,200 shift'
            );
          }
          pts.push(pt);
        }
      }
      if (pts.length < 2) {
        throw compactOpsError(
          lineNum,
          line,
          'drag <x1>,<y1> <x2>,<y2> [x3,y3 ...] [shift|ctrl|alt]',
          'drag 100,100 300,200 shift'
        );
      }
      const step =
        pts.length === 2
          ? {
              action: 'drag_and_drop',
              start_x: pts[0].x,
              start_y: pts[0].y,
              end_x: pts[1].x,
              end_y: pts[1].y,
              use_physical_drag: true
            }
          : {
              action: 'drag_and_drop',
              points: pts,
              use_physical_drag: true
            };
      if (modifiers.length > 0) {
        step.modifiers = modifiers;
      }
      steps.push(step);
      continue;
    }

    if (cmd === 'drags') {
      const tokens = rest ? rest.split(/\s+/) : [];
      if (tokens.length === 0) {
        throw compactOpsError(
          lineNum,
          line,
          'drags <x1>,<y1>-><x2>,<y2>[->x3,y3...] [...] [shift|ctrl|alt]',
          'drags 100,100->200,100 200,100->200,200'
        );
      }
      const modifiers = [];
      while (tokens.length > 0 && COMPACT_OPS_VALID_MODIFIERS.has(tokens[tokens.length - 1].toLowerCase())) {
        modifiers.unshift(tokens.pop().toLowerCase());
      }
      if (tokens.length === 0) {
        throw compactOpsError(
          lineNum,
          line,
          'drags <x1>,<y1>-><x2>,<y2>[->x3,y3...] [...] [shift|ctrl|alt]',
          'drags 100,100->200,100'
        );
      }
      for (const tok of tokens) {
        if (!tok.includes('->')) {
          throw compactOpsError(
            lineNum,
            line,
            'drags <x1>,<y1>-><x2>,<y2>[->x3,y3...] [...] [shift|ctrl|alt]',
            'drags 100,100->200,100'
          );
        }
        const parts = tok.split('->');
        const pts = [];
        for (const part of parts) {
          const pt = parseCoordPairToken(part);
          if (!pt) {
            throw compactOpsError(
              lineNum,
              line,
              'drags <x1>,<y1>-><x2>,<y2>[->x3,y3...] [...] [shift|ctrl|alt]',
              'drags 100,100->200,100->200,200'
            );
          }
          pts.push(pt);
        }
        if (pts.length < 2) {
          throw compactOpsError(
            lineNum,
            line,
            'drags <x1>,<y1>-><x2>,<y2>[->x3,y3...] [...] [shift|ctrl|alt]',
            'drags 100,100->200,100'
          );
        }
        const step =
          pts.length === 2
            ? {
                action: 'drag_and_drop',
                start_x: pts[0].x,
                start_y: pts[0].y,
                end_x: pts[1].x,
                end_y: pts[1].y,
                use_physical_drag: true
              }
            : {
                action: 'drag_and_drop',
                points: pts,
                use_physical_drag: true
              };
        if (modifiers.length > 0) {
          step.modifiers = [...modifiers];
        }
        steps.push(step);
      }
      continue;
    }

    if (cmd === 'scroll' || cmd === 'mouse_wheel' || cmd === 'wheel') {
      const expected = 'scroll <up|down|left|right> [<amount>] [<x> <y> | <x>,<y>]';
      const example = 'scroll down 5 | scroll up 3 640 400';
      const tokens = rest ? rest.split(/\s+/) : [];
      if (tokens.length === 0) {
        throw compactOpsError(lineNum, line, expected, example);
      }
      const dir = tokens[0].toLowerCase();
      if (!COMPACT_OPS_VALID_SCROLL_DIRS.has(dir)) {
        throw compactOpsError(lineNum, line, expected, example);
      }
      const rem = tokens.slice(1);
      let amount = 1;
      let sx;
      let sy;
      if (rem.length === 1) {
        if (/^[1-9]\d*$/.test(rem[0])) {
          amount = Number(rem[0]);
        } else {
          const pt = parseCoordPairToken(rem[0]);
          if (!pt) {
            throw compactOpsError(lineNum, line, expected, example);
          }
          sx = pt.x;
          sy = pt.y;
        }
      } else if (rem.length === 2) {
        const pt = parseCoordPairToken(rem[1]);
        if (!/^[1-9]\d*$/.test(rem[0]) || !pt) {
          throw compactOpsError(lineNum, line, expected, example);
        }
        amount = Number(rem[0]);
        sx = pt.x;
        sy = pt.y;
      } else if (rem.length === 3) {
        if (!/^[1-9]\d*$/.test(rem[0]) || !/^-?\d+$/.test(rem[1]) || !/^-?\d+$/.test(rem[2])) {
          throw compactOpsError(lineNum, line, expected, example);
        }
        amount = Number(rem[0]);
        sx = Number(rem[1]);
        sy = Number(rem[2]);
      } else if (rem.length > 3) {
        throw compactOpsError(lineNum, line, expected, example);
      }
      const step = { action: 'scroll', direction: dir, amount };
      if (sx !== undefined && sy !== undefined) {
        step.x = sx;
        step.y = sy;
      }
      steps.push(step);
      continue;
    }

    if (cmd === 'set') {
      const targetRes = readTargetAndTail(rest, { allowBareRole: true });
      const val = targetRes && targetRes.tail ? parseExactQuotedString(targetRes.tail) : null;
      if (!targetRes || val === null) {
        throw compactOpsError(
          lineNum,
          line,
          `set <@ref|Role|Role:"name"|aid:"Id"> "<val>" (or '...' for raw Windows paths)`,
          "set Edit 'C:\\temp\\report.pdf'"
        );
      }
      steps.push({
        action: 'set_value',
        ...targetRes.target,
        value: val
      });
      continue;
    }

    if (cmd === 'type') {
      const text = parseExactQuotedString(rest);
      if (text === null) {
        throw compactOpsError(lineNum, line, `type "<text>" (or '...')`, 'type "Fattura 2026"');
      }
      steps.push({ action: 'physical_type', text });
      continue;
    }

    if (cmd === 'keys') {
      if (!rest) {
        throw compactOpsError(lineNum, line, 'keys "<combo>"', 'keys "Ctrl+S"');
      }
      let keyTokens = null;
      const exactQuoted = parseExactQuotedString(rest);
      if (exactQuoted !== null) {
        if (exactQuoted.length > 0) {
          keyTokens = canonicalizeKeyInput(exactQuoted);
        }
      } else if (!rest.includes('"') && !rest.includes("'")) {
        const parts = rest.split(/\s+/).filter(Boolean);
        if (parts.length > 0) {
          keyTokens = canonicalizeKeyInput(parts);
        }
      } else {
        const parts = [];
        let pos = 0;
        let valid = true;
        while (pos < rest.length) {
          while (pos < rest.length && /\s/.test(rest[pos])) pos += 1;
          if (pos >= rest.length) break;
          if (rest[pos] === '"' || rest[pos] === "'") {
            const qt = readQuotedToken(rest, pos);
            if (!qt || !qt.value || (qt.nextIndex < rest.length && !/\s/.test(rest[qt.nextIndex]))) {
              valid = false;
              break;
            }
            parts.push(qt.value);
            pos = qt.nextIndex;
          } else {
            const start = pos;
            while (pos < rest.length && !/\s/.test(rest[pos])) pos += 1;
            parts.push(rest.slice(start, pos));
          }
        }
        if (valid && parts.length > 0) {
          keyTokens = canonicalizeKeyInput(parts);
        }
      }
      if (!keyTokens || keyTokens.length === 0) {
        throw compactOpsError(lineNum, line, 'keys "<combo>"', 'keys "Ctrl+S"');
      }
      steps.push({ action: 'physical_type', keys: keyTokens });
      continue;
    }

    if (cmd === 'sleep') {
      const coercedSleep = coerceFieldTypes({ ms: rest }, 'cu_run').ms;
      if (typeof coercedSleep !== 'number' || !Number.isFinite(coercedSleep) || coercedSleep < 0) {
        throw compactOpsError(lineNum, line, 'sleep <ms>', 'sleep 300');
      }
      steps.push({ action: 'sleep_ms', ms: Math.round(coercedSleep) });
      continue;
    }

    if (cmd === 'wait') {
      if (/^\d+$/.test(rest)) {
        steps.push({ action: 'sleep_ms', ms: Number(rest) });
        continue;
      }
      let rawTarget = '';
      let timeoutStr;
      if (rest[0] === '"' || rest[0] === "'") {
        const qt = readQuotedAndTail(rest, 0);
        if (!qt || (qt.tail && !/^\d+$/.test(qt.tail))) {
          throw compactOpsError(
            lineNum,
            line,
            'wait <class_or_title> [timeout_ms]',
            'wait #32770 3000'
          );
        }
        rawTarget = qt.value;
        timeoutStr = qt.tail || undefined;
      } else {
        const bareWait = rest.match(/^(\S+)(?:\s+(\d+))?$/);
        if (!bareWait) {
          throw compactOpsError(
            lineNum,
            line,
            'wait <class_or_title> [timeout_ms]',
            'wait #32770 3000'
          );
        }
        rawTarget = bareWait[1];
        timeoutStr = bareWait[2];
      }
      if (!rawTarget) {
        throw compactOpsError(
          lineNum,
          line,
          'wait <class_or_title> [timeout_ms]',
          'wait #32770 3000'
        );
      }
      const timeoutMs = timeoutStr !== undefined ? Number(timeoutStr) : 3000;
      const step = {
        action: 'wait_for_window',
        same_pid: true,
        timeout_ms: timeoutMs
      };
      if (rawTarget.startsWith('#')) {
        step.class_name = rawTarget;
      } else {
        step.title_contains = rawTarget;
      }
      steps.push(step);
      continue;
    }

    if (cmd === 'wait_closed') {
      if (!rest || /^\d+$/.test(rest)) {
        const timeoutMs = rest ? Number(rest) : 3000;
        steps.push({
          action: 'wait_window_closed',
          restore_parent_hwnd: true,
          timeout_ms: timeoutMs
        });
        continue;
      }
      const expected = 'wait_closed [#Class|"title"|0xHWND|title] [timeout_ms]';
      const example = 'wait_closed #32770 5000';
      if (rest[0] === '"' || rest[0] === "'") {
        const qt = readQuotedAndTail(rest, 0);
        if (!qt || !qt.value || (qt.tail && !/^\d+$/.test(qt.tail))) {
          throw compactOpsError(lineNum, line, expected, example);
        }
        steps.push({
          action: 'wait_window_closed',
          title_contains: qt.value,
          timeout_ms: qt.tail ? Number(qt.tail) : 3000,
          restore_parent_hwnd: true
        });
        continue;
      }
      const bareMatch = rest.match(/^(\S+)(?:\s+(\d+))?$/);
      if (!bareMatch) {
        throw compactOpsError(lineNum, line, expected, example);
      }
      const rawTarget = bareMatch[1];
      const timeoutMs = bareMatch[2] !== undefined ? Number(bareMatch[2]) : 3000;
      const step = {
        action: 'wait_window_closed',
        timeout_ms: timeoutMs,
        restore_parent_hwnd: true
      };
      if (rawTarget.startsWith('#')) {
        if (rawTarget.length < 2) {
          throw compactOpsError(lineNum, line, expected, example);
        }
        step.class_name = rawTarget;
      } else if (/^0x[0-9a-f]+$/i.test(rawTarget)) {
        step.hwnd = rawTarget;
      } else {
        step.title_contains = rawTarget;
      }
      steps.push(step);
      continue;
    }

    if (cmd === 'move_window') {
      const expected = 'move_window monitor <N> | move_window <x>,<y> [<w>,<h>]';
      const example = 'move_window monitor 2';
      const monMatch = rest.match(/^(?:monitor\s+|m)(\d+)$/i);
      if (monMatch) {
        steps.push({ action: 'move_window', monitor: Number(monMatch[1]) });
        continue;
      }
      const tokens = rest ? rest.split(/\s+/) : [];
      const nums = [];
      for (const tok of tokens) {
        const pt = parseCoordPairToken(tok);
        if (pt) {
          nums.push(pt.x, pt.y);
        } else if (/^-?\d+$/.test(tok)) {
          nums.push(Number(tok));
        } else {
          throw compactOpsError(lineNum, line, expected, example);
        }
      }
      if (nums.length !== 2 && nums.length !== 4) {
        throw compactOpsError(lineNum, line, expected, example);
      }
      const step = { action: 'move_window', x: nums[0], y: nums[1] };
      if (nums.length === 4) {
        step.width = nums[2];
        step.height = nums[3];
      }
      steps.push(step);
      continue;
    }

    if (cmd === 'resize_window') {
      const expected = 'resize_window <w>,<h> | resize_window <w> <h>';
      const example = 'resize_window 1024,768';
      const m = rest.match(/^(\d+)(?:,|\s+)(\d+)$/);
      if (!m) {
        throw compactOpsError(lineNum, line, expected, example);
      }
      steps.push({ action: 'resize_window', width: Number(m[1]), height: Number(m[2]) });
      continue;
    }

    if (
      cmd === 'maximize' ||
      cmd === 'minimize' ||
      cmd === 'restore' ||
      ((cmd === 'focus' || cmd === 'bring_to_front' || cmd === 'activate') && !rest)
    ) {
      if (rest) {
        throw compactOpsError(lineNum, line, cmd, cmd);
      }
      const st = cmd === 'bring_to_front' || cmd === 'activate' ? 'focus' : cmd;
      steps.push({ action: 'window_state', state: st });
      continue;
    }

    if (cmd === 'close' || cmd === 'close_window') {
      if (rest) {
        throw compactOpsError(lineNum, line, 'close', 'close');
      }
      steps.push({ action: 'close_window' });
      continue;
    }

    if (cmd === 'expect') {
      steps.push(parseExpectOp(lineNum, line, rest));
      continue;
    }

    if (cmd === 'wait_el') {
      steps.push(parseWaitElOp(lineNum, line, rest));
      continue;
    }

    throw compactOpsError(
      lineNum,
      line,
      "supported commands: launch_app, invoke, toggle, click, clicks, drag, scroll, set, type, keys, sleep, wait, wait_closed, close, move_window, resize_window, maximize, minimize, restore, focus, expect, wait_el",
      'invoke @s1:btn_ok'
    );
  }

  return steps;
}

function parseOpsInput(rawOps) {
  if (Array.isArray(rawOps)) {
    const out = [];
    for (const item of rawOps) {
      if (typeof item === 'string') {
        out.push(...parseCompactOps(item));
      } else if (typeof item === 'number' && Number.isFinite(item) && item > 0) {
        out.push({ action: 'sleep', ms: Math.round(item) });
      } else if (item && typeof item === 'object' && !Array.isArray(item)) {
        out.push(item);
      } else {
        throw new OpsParseError(
          0,
          String(item),
          'DSL string or step object array',
          'invoke @s1:btn_salva'
        );
      }
    }
    return out;
  }
  return parseCompactOps(rawOps);
}

function normalizeBatchStep(step) {
  if (typeof step === 'string') {
    const trimmed = step.trim();
    if (!trimmed) return step;
    const norm = normalizeRefIdValue(trimmed);
    return { action: 'click', ref: norm, ref_id: norm };
  }
  if (!step || typeof step !== 'object' || Array.isArray(step)) return step;
  return normalizeCommonUiFields(normalizeKeysToSnakeCase(step));
}

const VALID_INSPECT_MODES = new Set(FACILITATOR_INSPECT_MODES);
const VALID_SCRIPT_MODES = new Set(FACILITATOR_SCRIPT_MODES);

const PHYSICAL_ACTIONS = new Set([
  'physical_click',
  'physical_type',
  'key_down',
  'key_up',
  'mouse_move',
  'mouse_down',
  'mouse_up'
]);

function prepareToolArgs(toolName, rawArgs) {
  const args = facilitateToolArgs(toolName, rawArgs, { shellTargetEnum: DEFAULT_SHELL_TARGETS });

  if (toolName === 'cu_observe') {
    if (args.include_suite === undefined && args.include_suite_context !== undefined) {
      args.include_suite = Boolean(args.include_suite_context);
    }
    delete args.include_suite_context;
    if (args.include_suite === undefined) {
      args.include_suite = true;
    }
    return args;
  }

  if (toolName === 'cu_script') {
    facilitateScriptArgs(args);
    const hasExplicitMode = typeof args.mode === 'string' && args.mode.trim().length > 0;
    const mode = hasExplicitMode ? args.mode.trim().toLowerCase() : 'com_discover';
    if (!VALID_SCRIPT_MODES.has(mode)) {
      const suggestions = suggestClosestKey(mode, FACILITATOR_SCRIPT_MODES, 3);
      throw new ToolValidationError(
        `Invalid cu_script mode "${args.mode}".`,
        'INVALID_MODE',
        suggestions.length > 0
          ? `Did you mean: ${suggestions.join(', ')}? Valid modes: ${FACILITATOR_SCRIPT_MODES.join(' | ')}.`
          : `Use mode: ${FACILITATOR_SCRIPT_MODES.join(' | ')}.`,
        { did_you_mean: suggestions }
      );
    }
    args.mode = mode;
    return args;
  }

  if (toolName === 'cu_inspect') {
    normalizeHwndField(args);
    facilitateInspectArgs(args, { shellTargetEnum: DEFAULT_SHELL_TARGETS });
    if (args.target !== undefined && args.shell_target === undefined) {
      args.shell_target = args.target;
    }
    let mode = typeof args.mode === 'string' && args.mode.trim()
      ? camelToSnake(args.mode.trim()).toLowerCase()
      : 'snapshot';
    if (!VALID_INSPECT_MODES.has(mode)) {
      const dist1 = FACILITATOR_INSPECT_MODES.filter((m) => levenshteinDistance(mode, m) <= 1);
      if (dist1.length === 1) {
        mode = dist1[0];
      } else {
        const suggestions = suggestClosestKey(mode, FACILITATOR_INSPECT_MODES, 3);
        throw new ToolValidationError(
          `Invalid cu_inspect mode "${args.mode}".`,
          'INVALID_MODE',
          suggestions.length > 0
            ? `Did you mean: ${suggestions.join(', ')}? Valid modes: ${FACILITATOR_INSPECT_MODES.join(' | ')}.`
            : `Use mode: ${FACILITATOR_INSPECT_MODES.join(' | ')}.`,
          { did_you_mean: suggestions }
        );
      }
    }
    args.mode = mode;

    if (args.interactive_only === undefined && args.only_interactive !== undefined) {
      args.interactive_only = Boolean(args.only_interactive);
    }
    delete args.only_interactive;

    if (args.parent_ref === undefined && args.parent_ref_id !== undefined) {
      args.parent_ref = args.parent_ref_id;
    }
    delete args.parent_ref_id;
    if (typeof args.parent_ref === 'string' && args.parent_ref.trim()) {
      args.parent_ref = normalizeRefIdValue(args.parent_ref);
    }

    if (args.region !== undefined) {
      const normRegion = normalizeRectField(args.region);
      if (normRegion) {
        args.region = normRegion;
      } else {
        throw new ToolValidationError(
          'Invalid cu_inspect.region rectangle.',
          'INVALID_PARAMS',
          'Pass region as { x, y, w, h } with integer coordinates.'
        );
      }
    }

    if (mode === 'snapshot') {
      if (args.max_bytes === undefined) args.max_bytes = 12288;
      if (args.max_nodes === undefined) args.max_nodes = 150;
    } else if (mode === 'ocr') {
      if (args.include_words === undefined) args.include_words = false;
    }

    if (!args.hwnd && !args.shell_target && args.parent_ref) {
      const inferred = resolveHwndFromRef(args.parent_ref) || lastSnapshotHwnd;
      if (inferred) {
        args.hwnd = inferred;
      }
    }
    return args;
  }

  if (toolName === 'cu_screenshot') {
    normalizeHwndField(args);
    if (args.target !== undefined && args.shell_target === undefined) {
      args.shell_target = args.target;
    }
    const drawGrid = args.grid !== undefined
      ? Boolean(args.grid)
      : (args.draw_grid !== undefined ? Boolean(args.draw_grid) : true);
    args.grid = drawGrid;
    args.draw_grid = drawGrid;
    if (drawGrid && args.grid_labels === undefined) {
      args.grid_labels = 'edges';
    }
    if (args.crop !== undefined) {
      const normCrop = normalizeRectField(args.crop);
      if (normCrop) {
        args.crop = normCrop;
      } else {
        throw new ToolValidationError(
          'Invalid cu_screenshot.crop rectangle.',
          'INVALID_PARAMS',
          'Pass crop as { x, y, w, h } with integer coordinates.'
        );
      }
    }
    if (args.max_dim === undefined) {
      args.max_dim = 1280;
    }
    if (args.scope === undefined) {
      args.scope = (args.hwnd || args.shell_target) ? 'window' : 'virtual_desktop';
    }
    const hasExplicitPngOutPath =
      typeof args.out_path === 'string' && args.out_path.trim().toLowerCase().endsWith('.png');
    if (args.return_compressed_if_needed === undefined) {
      args.return_compressed_if_needed = !hasExplicitPngOutPath;
    }
    if (args.max_inline_bytes === undefined) {
      args.max_inline_bytes = 150000;
    }
    if (args.jpeg_quality === undefined) {
      args.jpeg_quality = 80;
    }
    return args;
  }

  if (toolName === 'cu_run') {
    normalizeCommonUiFields(args);

    if (args.actions !== undefined) {
      const hasSteps = Array.isArray(args.steps) && args.steps.length > 0;
      if (!hasSteps && Array.isArray(args.actions)) {
        args.steps = args.actions;
      }
      delete args.actions;
    }

    if (args.ops !== undefined) {
      const parsedOps = parseOpsInput(args.ops);
      const existingSteps = Array.isArray(args.steps) ? args.steps : [];
      args.steps = [...parsedOps, ...existingSteps];
      delete args.ops;
    }

    if (Array.isArray(args.steps)) {
      args.steps = args.steps.map(normalizeBatchStep);
    }

    const hasSteps = Array.isArray(args.steps) && args.steps.length > 0;
    const hasAction = typeof args.action === 'string' && args.action.length > 0;
    if (!hasSteps && !hasAction) {
      throw new ToolValidationError(
        'cu_run requires "action", "ops", or a non-empty "steps" array.',
        'INVALID_PARAMS',
        'Pass action:"invoke" with ref, or ops:"invoke @s1:btn_ok\\nexpect #32770", or steps:[...].'
      );
    }

    const isPhysicalStep = (st) =>
      Boolean(
        st &&
          typeof st === 'object' &&
          (PHYSICAL_ACTIONS.has(st.action) ||
            st.use_physical_drag === true ||
            st.atomic_physical === true ||
            st.force_foreground_fallback === true)
      );
    const usesPhysical =
      args.atomic_physical === true ||
      args.use_physical_drag === true ||
      args.force_foreground_fallback === true ||
      (hasAction && PHYSICAL_ACTIONS.has(args.action)) ||
      (hasSteps && args.steps.some(isPhysicalStep));

    if (usesPhysical && args.confirm_foreground_intrusion === false) {
      throw new ToolValidationError(
        'Refused cu_run: confirm_foreground_intrusion was explicitly set to false.',
        'CONFIRM_FOREGROUND_INTRUSION_REQUIRED',
        'Omit confirm_foreground_intrusion or set confirm_foreground_intrusion: true to allow physical input.'
      );
    }
    if (usesPhysical && args.confirm_foreground_intrusion === undefined) {
      args.confirm_foreground_intrusion = true;
    }

    if (hasSteps) {
      if (args.snapshot_after === undefined) {
        args.snapshot_after = args.screenshot_after === true ? false : true;
      }
      args.steps = args.steps.map((st) => {
        if (!st || typeof st !== 'object' || Array.isArray(st)) return st;
        const next = { ...st };
        normalizeHwndField(next);
        if (args.keep_popup_open !== undefined && next.keep_popup_open === undefined) {
          next.keep_popup_open = Boolean(args.keep_popup_open);
        }
        if (args.coord_mode !== undefined && next.coord_mode === undefined) {
          next.coord_mode = args.coord_mode;
        }
        if (args.is_screen_coords !== undefined && next.is_screen_coords === undefined) {
          next.is_screen_coords = Boolean(args.is_screen_coords);
        }
        const hasStepWin = Boolean(
          next.hwnd || next.shell_target || next.target || next.title_contains || next.class_name
        );
        if (!hasStepWin && args.shell_target !== undefined) {
          next.shell_target = args.shell_target;
        }
        return next;
      });
    }

    if (args.screenshot_after === true) {
      const hasExplicitPngOutPath =
        typeof args.out_path === 'string' && args.out_path.trim().toLowerCase().endsWith('.png');
      if (args.return_compressed_if_needed === undefined) {
        args.return_compressed_if_needed = !hasExplicitPngOutPath;
      }
      if (args.max_inline_bytes === undefined) {
        args.max_inline_bytes = 150000;
      }
      if (args.jpeg_quality === undefined) {
        args.jpeg_quality = 80;
      }
    }

    const isLaunch =
      (hasAction && args.action === 'launch_app' && !hasSteps) ||
      (hasSteps && args.steps[0]?.action === 'launch_app');
    const hasTopWin = Boolean(
      args.hwnd || args.shell_target || args.title_contains || args.class_name || args.process
    );
    if (!isLaunch && !hasTopWin) {
      const inferred = inferBatchHwnd(args);
      if (inferred) {
        args.hwnd = inferred;
      }
    }
    return args;
  }

  if (toolName === 'cu_watch') {
    normalizeCommonUiFields(args);

    if (args.then_ops !== undefined) {
      const parsedThenOps = parseOpsInput(args.then_ops);
      const existingBatch = Array.isArray(args.then_batch) ? args.then_batch : [];
      args.then_batch = [...parsedThenOps, ...existingBatch];
      delete args.then_ops;
    }

    if (Array.isArray(args.then_batch)) {
      args.then_batch = args.then_batch.map(normalizeBatchStep);
    }

    const hasTopTarget = Boolean(
      args.hwnd || args.shell_target || args.title_contains || args.class_name || args.process
    );
    if (!hasTopTarget) {
      const refForHwnd = extractRawRefId(args);
      if (refForHwnd) {
        const mapped = resolveHwndFromRef(refForHwnd) || lastSnapshotHwnd;
        if (mapped) args.hwnd = mapped;
      } else if (lastSnapshotHwnd) {
        args.hwnd = lastSnapshotHwnd;
      }
    }
    return args;
  }

  return args;
}

function toWorkerActionStep(step) {
  if (!step || typeof step !== 'object' || Array.isArray(step)) return step;
  const out = { ...step };

  if (out.ref && !out.ref_id) out.ref_id = out.ref;
  if (out.ref_id && !out.ref) out.ref = out.ref_id;
  for (const aidAlias of ['aid', 'target_aid']) {
    if (out[aidAlias] !== undefined) {
      const v = typeof out[aidAlias] === 'string' ? out[aidAlias].trim() : out[aidAlias];
      if (v) {
        if (!out.target_automation_id) out.target_automation_id = v;
        if (!out.automation_id) out.automation_id = v;
      }
      delete out[aidAlias];
    }
  }
  if (out.target_automation_id && !out.automation_id) out.automation_id = out.target_automation_id;

  if (out.shell_target !== undefined && out.target === undefined) {
    out.target = out.shell_target;
  }

  if (out.x2 !== undefined && out.to_x === undefined) {
    out.to_x = out.x2;
  }
  if (out.y2 !== undefined && out.to_y === undefined) {
    out.to_y = out.y2;
  }
  if (out.w !== undefined && out.width === undefined) {
    out.width = out.w;
  }
  if (out.h !== undefined && out.height === undefined) {
    out.height = out.h;
  }

  const act = out.action;
  if (act === 'type_text' || act === 'set_value' || act === 'physical_type') {
    if (out.text !== undefined && out.value === undefined) {
      out.value = out.text;
    } else if (out.value !== undefined && out.text === undefined) {
      out.text = out.value;
    }
  }

  const hasSelectors = hasElementSelectors(out);
  const hasCoords = (out.x !== undefined && out.y !== undefined) || Boolean(out.anchor);
  const hasPoints = Array.isArray(out.points) && out.points.length >= 2;

  if (act === 'double_click' && hasCoords && !hasSelectors) {
    out.action = 'double_click_at';
  } else if (act === 'right_click' && hasCoords && !hasSelectors) {
    out.action = 'right_click_at';
  } else if (act === 'middle_click' && hasCoords && !hasSelectors) {
    out.action = 'middle_click_at';
  } else if (act === 'scroll' && !hasSelectors) {
    out.action = 'mouse_wheel';
    if (!out.raw_action) out.raw_action = 'scroll';
  } else if (act === 'click' && hasPoints && !hasSelectors && out.to_x === undefined && out.to_y === undefined) {
    out.action = 'drag_and_drop';
  }

  if (out.allow_foreground_fallback !== undefined && out.allow_physical_fallback === undefined) {
    out.allow_physical_fallback = Boolean(out.allow_foreground_fallback);
  }

  if (out.coord_mode === 'screen' && out.is_screen_coords === undefined) {
    out.is_screen_coords = true;
  } else if (out.coord_mode === 'window' && out.is_screen_coords === undefined) {
    out.is_screen_coords = false;
  } else if (out.is_screen_coords === true && out.coord_mode === undefined) {
    out.coord_mode = 'screen';
  }

  if (
    (out.action === 'scroll' || out.action === 'scroll_to' || out.action === 'mouse_wheel') &&
    out.amount !== undefined &&
    out.repeat === undefined
  ) {
    out.repeat = out.amount;
  }

  if (
    out.atomic_physical === true &&
    out.force_foreground_fallback === undefined &&
    (out.action === 'click' ||
      out.action === 'click_at' ||
      out.action === 'double_click' ||
      out.action === 'double_click_at' ||
      out.action === 'right_click' ||
      out.action === 'right_click_at' ||
      out.action === 'middle_click' ||
      out.action === 'middle_click_at' ||
      out.action === 'mouse_wheel')
  ) {
    out.force_foreground_fallback = true;
  }

  normalizeWaitStepFields(out);

  return out;
}

const BATCH_ONLY_TOP_ACTIONS = new Set(['wait_for_window', 'wait_window_closed', 'sleep_ms']);

function toWorkerPayload(toolName, preparedArgs) {
  const payload = { ...preparedArgs };
  delete payload.session;

  if (toolName === 'cu_script' || toolName === 'cu_observe') {
    return payload;
  }

  if (toolName === 'cu_inspect' || toolName === 'cu_screenshot') {
    if (payload.shell_target !== undefined && payload.target === undefined) {
      payload.target = payload.shell_target;
    }
    return payload;
  }

  const normalized = toWorkerActionStep(payload);
  if (Array.isArray(normalized.steps)) {
    normalized.steps = normalized.steps.map(toWorkerActionStep);
  }
  if (Array.isArray(normalized.then_batch)) {
    normalized.then_batch = normalized.then_batch.map(toWorkerActionStep);
  }
  if (!Array.isArray(normalized.steps) && BATCH_ONLY_TOP_ACTIONS.has(normalized.action)) {
    const stepCopy = { ...normalized };
    delete stepCopy.snapshot_after;
    delete stepCopy.snapshot_after_options;
    delete stepCopy.confirm_foreground_intrusion;
    delete stepCopy.atomic_physical;
    delete stepCopy.screenshot_after;
    delete stepCopy.return_compressed_if_needed;
    delete stepCopy.max_inline_bytes;
    delete stepCopy.jpeg_quality;
    delete stepCopy.grid;
    const wrapped = { steps: [stepCopy] };
    if (normalized.hwnd) wrapped.hwnd = normalized.hwnd;
    if (normalized.snapshot_after !== undefined) wrapped.snapshot_after = normalized.snapshot_after;
    if (normalized.snapshot_after_options !== undefined) {
      wrapped.snapshot_after_options = normalized.snapshot_after_options;
    }
    if (normalized.screenshot_after !== undefined) wrapped.screenshot_after = normalized.screenshot_after;
    if (normalized.return_compressed_if_needed !== undefined) {
      wrapped.return_compressed_if_needed = normalized.return_compressed_if_needed;
    }
    if (normalized.max_inline_bytes !== undefined) wrapped.max_inline_bytes = normalized.max_inline_bytes;
    if (normalized.jpeg_quality !== undefined) wrapped.jpeg_quality = normalized.jpeg_quality;
    if (normalized.grid !== undefined) wrapped.grid = normalized.grid;
    return wrapped;
  }
  return normalized;
}

// ============================================================================
// Universal Path Resolution Helpers (Everything CLI es.exe + Suite Integration)
// ============================================================================
let _cachedEsExe = undefined;

function findEsExecutable() {
  if (_cachedEsExe !== undefined) {
    return _cachedEsExe;
  }

  const pathEnv = process.env.PATH || '';
  for (const dir of pathEnv.split(path.delimiter)) {
    if (!dir) continue;
    const candidate = path.join(dir, 'es.exe');
    try {
      if (fs.existsSync(candidate) && fs.statSync(candidate).isFile()) {
        _cachedEsExe = candidate;
        return _cachedEsExe;
      }
    } catch (_e) {}
  }

  const standardPaths = [
    'C:\\Program Files\\Everything\\es.exe',
    'C:\\Program Files (x86)\\Everything\\es.exe',
    'C:\\Tools\\Everything\\es.exe'
  ];
  for (const candidate of standardPaths) {
    try {
      if (fs.existsSync(candidate) && fs.statSync(candidate).isFile()) {
        _cachedEsExe = candidate;
        return _cachedEsExe;
      }
    } catch (_e) {}
  }

  _cachedEsExe = null;
  return null;
}

function matchCandidateFilename(candidate, filePath) {
  if (!candidate || !filePath) return false;
  const base = path.basename(String(filePath));
  const candLow = String(candidate).trim().toLowerCase();
  const baseLow = base.toLowerCase();
  if (!candLow || !baseLow) return false;
  if (baseLow === candLow) return true;

  const candExt = path.extname(candLow);
  const candStem = candExt ? candLow.slice(0, -candExt.length) : candLow;
  const baseExt = path.extname(baseLow);
  const baseStem = baseExt ? baseLow.slice(0, -baseExt.length) : baseLow;
  return !candExt && baseStem === candStem;
}

function extractCandidateInfo(rawCand) {
  if (typeof rawCand === 'string') {
    const trimmed = rawCand.trim();
    return trimmed
      ? { hwnd: null, process_name: null, window_title: trimmed, candidate_name: trimmed, z_index: null }
      : null;
  }
  if (rawCand && typeof rawCand === 'object') {
    const candName = String(
      rawCand.candidate_name || rawCand.candidate || rawCand.name || rawCand.window_title || rawCand.title || ''
    ).trim();
    if (!candName) return null;
    return {
      hwnd: rawCand.hwnd ?? null,
      process_name: rawCand.process_name ?? rawCand.process ?? null,
      window_title: rawCand.window_title ?? rawCand.title ?? candName,
      candidate_name: candName,
      z_index: rawCand.z_index ?? null
    };
  }
  return null;
}

function queryEverythingCli(esExe, candidateName, timeoutMs = 1500) {
  return new Promise((resolve) => {
    execFile(
      esExe,
      ['-n', '10', candidateName],
      { encoding: 'utf8', timeout: timeoutMs, windowsHide: true },
      (err, stdout) => {
        if (err || !stdout) {
          resolve(null);
          return;
        }
        const lines = stdout.split(/\r?\n/);
        for (const raw of lines) {
          const p = raw.trim();
          if (p && matchCandidateFilename(candidateName, p)) {
            try {
              if (fs.existsSync(p) && fs.statSync(p).isFile()) {
                resolve(p);
                return;
              }
            } catch (_e) {}
          }
        }
        resolve(null);
      }
    );
  });
}

function attachResolvedDocument(observeRes, docEntry) {
  if (!Array.isArray(observeRes.resolved_documents)) {
    observeRes.resolved_documents = [];
  }
  const already = observeRes.resolved_documents.some(
    (d) =>
      d &&
      d.resolved_path === docEntry.resolved_path &&
      (d.hwnd || null) === (docEntry.hwnd || null)
  );
  if (!already) {
    observeRes.resolved_documents.push(docEntry);
  }
  const et = observeRes.effective_target_window;
  if (et && docEntry.hwnd && et.hwnd === docEntry.hwnd && !et.resolved_path) {
    et.resolved_path = docEntry.resolved_path;
    et.resolution_source = docEntry.resolution_source;
  }
}

async function handleObserveTool(preparedArgs) {
  const normSession =
    typeof preparedArgs.session === 'string' && preparedArgs.session.trim()
      ? preparedArgs.session.trim().toLowerCase()
      : 'main';
  if (normSession !== 'main' && normSession !== 'pip') {
    const res = await sendToWorker('cu_observe', {}, 45000, preparedArgs.session);
    if (res && typeof res === 'object' && !res.latest_shot) {
      res.latest_shot = getLatestShotPath();
    }
    return res;
  }

  const wantRebuild = preparedArgs.rebuild === true;
  const wantStatus = preparedArgs.include_status === true || wantRebuild;
  const includeSuite = preparedArgs.include_suite !== false;

  if (wantRebuild) {
    clearSessionState();
    invalidatePipProbeCache();
    pipClient.disconnect();
    await worker.shutdown();
    worker.shuttingDown = false;
    worker.buildMeta = ensureWorkerBinary(true);
  }

  const workerParams = {
    exclude_harness: true,
    with_url: true,
    with_tabs: true,
    with_com: true,
    with_screens: false,
    include_shell: preparedArgs.include_shell === true,
    include_untitled: preparedArgs.include_untitled === true,
    include_status: wantStatus
  };

  // Run native C# cu_observe, optional Suite :3016 probe, and fast ChromeBackOffice :9223 tab probe concurrently
  const [workerResult, tier1, cdpProbe] = await Promise.all([
    sendToWorker('cu_observe', workerParams, 45000, normSession),
    includeSuite ? probeSuiteSidecarTier1(500) : Promise.resolve(null),
    probeChromeBackOfficeTabs(9223, 150)
  ]);

  if (!workerResult || typeof workerResult !== 'object' || workerResult.ok === false) {
    if (workerResult && typeof workerResult === 'object' && !workerResult.latest_shot) {
      workerResult.latest_shot = getLatestShotPath();
    }
    return workerResult;
  }

  if (tier1 && tier1.hit) {
    workerResult.tier1_sidecar = tier1.tier1_sidecar;
    if (tier1.summary) {
      workerResult.suite_summary = tier1.summary;
    }
    if (Array.isArray(tier1.resolved_documents)) {
      for (const doc of tier1.resolved_documents) {
        attachResolvedDocument(workerResult, doc);
      }
    }
  }

  // Universal & Suite path resolution on unresolved_candidates
  const rawUnresolved = Array.isArray(workerResult.unresolved_candidates)
    ? workerResult.unresolved_candidates
    : [];

  if (rawUnresolved.length > 0) {
    let remaining = [];
    const esExe = findEsExecutable();

    if (esExe) {
      const esResolvedList = await Promise.all(
        rawUnresolved.map(async (rawCand) => {
          const info = extractCandidateInfo(rawCand);
          if (!info) return { rawCand, hit: null, info: null };
          const hit = await queryEverythingCli(esExe, info.candidate_name, 1500);
          return { rawCand, hit, info };
        })
      );

      for (const item of esResolvedList) {
        if (item.hit && item.info) {
          attachResolvedDocument(workerResult, {
            hwnd: item.info.hwnd,
            process_name: item.info.process_name,
            window_title: item.info.window_title,
            candidate_name: item.info.candidate_name,
            resolved_path: item.hit,
            resolution_source: 'everything_cli',
            z_index: item.info.z_index
          });
        } else {
          remaining.push(item.rawCand);
        }
      }
    } else {
      remaining = [...rawUnresolved];
    }

    if (includeSuite && remaining.length > 0) {
      const docsRes = await fetchSuiteDocsIndex(500, remaining);
      const matchedKeys = new Set();
      if (docsRes.ok && docsRes.matches.length > 0) {
        for (const m of docsRes.matches) {
          attachResolvedDocument(workerResult, m);
          matchedKeys.add(`${m.hwnd || ''}|${m.candidate_name.toLowerCase()}`);
        }
      }

      const afterSidecar = remaining.filter((rawCand) => {
        const info = extractCandidateInfo(rawCand);
        if (!info) return false;
        return !matchedKeys.has(`${info.hwnd || ''}|${info.candidate_name.toLowerCase()}`);
      });

      if (afterSidecar.length > 0) {
        const ftsRes = await searchSuiteFts5(afterSidecar, undefined, 1500);
        const ftsMatchedKeys = new Set();
        if (ftsRes.matches.length > 0) {
          for (const m of ftsRes.matches) {
            attachResolvedDocument(workerResult, m);
            ftsMatchedKeys.add(`${m.hwnd || ''}|${m.candidate_name.toLowerCase()}`);
          }
        }
        remaining = afterSidecar.filter((rawCand) => {
          const info = extractCandidateInfo(rawCand);
          if (!info) return false;
          return !ftsMatchedKeys.has(`${info.hwnd || ''}|${info.candidate_name.toLowerCase()}`);
        });
      } else {
        remaining = [];
      }
    }

    workerResult.unresolved_candidates = remaining;
  }

  if (wantStatus) {
    const pipProbe = probePipCapability(wantRebuild);
    workerResult.worker_alive =
      normSession === 'pip'
        ? pipClient.isConnected
        : workerResult.worker_alive !== undefined
          ? workerResult.worker_alive
          : Boolean(worker.proc && !worker.proc.killed && worker.proc.exitCode === null);
    workerResult.tools_count = TOOLS.length;
    workerResult.source_hash = worker.buildMeta ? worker.buildMeta.sourceHash : null;
    workerResult.compiledOnTheFly = worker.buildMeta ? Boolean(worker.buildMeta.compiledOnTheFly) : false;
    workerResult.pip_supported = Boolean(pipProbe.pip_supported);
    workerResult.pip_edition_id = pipProbe.edition_id;
    workerResult.pip_edition_supported = Boolean(pipProbe.edition_supported);
    workerResult.pip_child_sessions_enabled = Boolean(pipProbe.child_sessions_enabled);
    workerResult.pip_needs_admin_enable = Boolean(pipProbe.needs_admin_enable);
    workerResult.pip_host_available = Boolean(pipProbe.pip_host_available);
    workerResult.pip_connected = Boolean(pipClient.isConnected);
    if (worker.buildMeta) {
      workerResult.build_meta = worker.buildMeta;
    }
    workerResult.suite_integration_available = await isSuiteAvailable();
  }

  if (Array.isArray(workerResult.browser_and_viewer_context) && workerResult.browser_and_viewer_context.length > 0) {
    try {
      const advice = analyzeBrowserContext(workerResult.browser_and_viewer_context, {
        cdpTabs: cdpProbe && Array.isArray(cdpProbe.tabs) ? cdpProbe.tabs : []
      });
      if (advice.length > 0) {
        workerResult.web_app_background_advice = advice;
      }
    } catch (_e) {}
  }

  if (!workerResult.latest_shot) {
    workerResult.latest_shot = getLatestShotPath();
  }

  return workerResult;
}

// ============================================================================
// Zero-Focus Watch & Reactive Trigger Engine (extractNumericValue + handleWatchTool)
// ============================================================================
const NUMERIC_TOKEN_REGEX = /[-+]?(?:\d{1,3}(?:[.,]\d{3})+|\d+)(?:[.,]\d+)?/g;

function stripInvisibleDirectionChars(raw) {
  if (typeof raw !== 'string' || !raw) return '';
  return raw
    .replace(/[\u200E\u200F\u202A-\u202E\u2066-\u2069\uFEFF]/g, '')
    .replace(/[\u2212\u2013\u2014]/g, '-')
    .replace(/[\u00A0\u202F]/g, ' ');
}

export function extractNumericValue(raw) {
  if (typeof raw === 'number') {
    return Number.isFinite(raw) ? raw : null;
  }
  if (typeof raw !== 'string') return null;
  const cleaned = stripInvisibleDirectionChars(raw).trim();
  if (!cleaned) return null;

  const matches = cleaned.match(NUMERIC_TOKEN_REGEX);
  if (!matches || matches.length === 0) return null;

  let token = matches[matches.length - 1];
  if (!token) return null;

  let isNegative = false;
  if (token.startsWith('-')) {
    isNegative = true;
    token = token.slice(1);
  } else if (token.startsWith('+')) {
    token = token.slice(1);
  }

  const lastDot = token.lastIndexOf('.');
  const lastComma = token.lastIndexOf(',');
  let normalized;

  if (lastDot >= 0 && lastComma >= 0) {
    if (lastComma > lastDot) {
      normalized = token.replace(/\./g, '').replace(',', '.');
    } else {
      normalized = token.replace(/,/g, '');
    }
  } else if (lastComma >= 0) {
    const parts = token.split(',');
    if (parts.length > 2) {
      normalized = token.replace(/,/g, '');
    } else {
      const englishContext = /display\s+is/i.test(cleaned);
      if (
        englishContext &&
        parts.length === 2 &&
        parts[1].length === 3 &&
        parts[0].length >= 1 &&
        parts[0].length <= 3 &&
        parts[0] !== '0'
      ) {
        normalized = parts[0] + parts[1];
      } else {
        normalized = token.replace(',', '.');
      }
    }
  } else if (lastDot >= 0) {
    const parts = token.split('.');
    if (parts.length > 2) {
      normalized = token.replace(/\./g, '');
    } else {
      const italianContext = /schermo|totale|€/i.test(cleaned);
      if (
        italianContext &&
        parts.length === 2 &&
        parts[1].length === 3 &&
        parts[0].length >= 1 &&
        parts[0].length <= 3 &&
        parts[0] !== '0'
      ) {
        normalized = parts[0] + parts[1];
      } else {
        normalized = token;
      }
    }
  } else {
    normalized = token;
  }

  const parsed = Number(normalized);
  if (!Number.isFinite(parsed)) return null;
  const val = isNegative ? -parsed : parsed;
  return Math.abs(val) < 1e-12 ? 0 : val;
}

export function evaluateWatchCondition(
  condition,
  currentRaw,
  currentNum,
  currentExists,
  baselineRaw,
  baselineNum,
  expectedStr,
  expectedNum,
  compiledRegex
) {
  const cur = String(currentRaw ?? '').trim();
  const baseStr = String(baselineRaw ?? '').trim();
  const exp = String(expectedStr ?? '').trim();

  switch (condition) {
    case 'appears':
      return Boolean(currentExists);
    case 'disappears':
      return !currentExists;
    case 'equals':
    case 'eq':
      if (expectedNum !== null && currentNum !== null && Math.abs(currentNum - expectedNum) <= 1e-6) {
        return true;
      }
      return cur.toLowerCase() === exp.toLowerCase();
    case 'not_equals':
    case 'neq':
    case 'ne':
      if (expectedNum !== null) {
        if (currentNum !== null) {
          return Math.abs(currentNum - expectedNum) > 1e-6;
        }
        return cur.toLowerCase() !== exp.toLowerCase();
      }
      return cur.toLowerCase() !== exp.toLowerCase();
    case 'contains':
      return exp.length > 0 && cur.toLowerCase().includes(exp.toLowerCase());
    case 'not_contains':
      return exp.length === 0 || !cur.toLowerCase().includes(exp.toLowerCase());
    case 'regex':
    case 'matches':
      return compiledRegex ? compiledRegex.test(cur) : false;
    case 'changed':
    default:
      if (baselineNum !== null && currentNum !== null) {
        if (Math.abs(currentNum - baselineNum) > 1e-6) return true;
      }
      return cur !== baseStr;
  }
}

function sleepAsync(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

async function handleWatchTool(preparedArgs) {
  const session =
    typeof preparedArgs.session === 'string' && preparedArgs.session.trim()
      ? preparedArgs.session.trim().toLowerCase()
      : 'main';
  if (session !== 'main' && session !== 'pip') {
    return sendToWorker('cu_watch', {}, 45000, preparedArgs.session);
  }

  const startWallMs = Date.now();
  let condition = String(preparedArgs.condition || preparedArgs.until || '')
    .trim()
    .toLowerCase();
  if (!condition) {
    condition = 'changed';
  }

  let expectedStr = '';
  if (preparedArgs.expected !== undefined && preparedArgs.expected !== null) {
    expectedStr = String(preparedArgs.expected);
  }
  const expectedNum = expectedStr.trim() ? extractNumericValue(expectedStr) : null;

  let explicitBaseline =
    preparedArgs.baseline !== undefined && preparedArgs.baseline !== null
      ? String(preparedArgs.baseline)
      : null;
  if (explicitBaseline === null && condition === 'changed' && expectedStr.length > 0) {
    explicitBaseline = expectedStr;
  }

  const intervalMs = Math.max(10, Math.min(2000, Number(preparedArgs.interval_ms ?? 40) || 40));
  const defaultSettleMs =
    condition === 'changed' || condition === 'not_equals' || condition === 'neq' || condition === 'ne'
      ? 150
      : 0;
  const settleMs = Math.max(
    0,
    Math.min(
      10000,
      preparedArgs.settle_ms !== undefined && preparedArgs.settle_ms !== null
        ? Number(preparedArgs.settle_ms)
        : defaultSettleMs
    )
  );
  const timeoutMs = Math.max(50, Math.min(300000, Number(preparedArgs.timeout_ms ?? 30000) || 30000));
  const durationMs = Math.max(0, Math.min(300000, Number(preparedArgs.duration_ms ?? 0) || 0));
  const maxTriggers = Math.max(0, Number(preparedArgs.max_triggers ?? 0) || 0);
  const snapshotAfter = preparedArgs.snapshot_after === true;

  let compiledRegex = null;
  if (condition === 'regex' || condition === 'matches') {
    try {
      compiledRegex = new RegExp(expectedStr, 'i');
    } catch (reErr) {
      throw new ToolValidationError(
        `Invalid regex pattern "${expectedStr}": ${reErr.message}`,
        'INVALID_REGEX',
        'Provide a valid JavaScript regular expression in expected.'
      );
    }
  }

  const readPayload = { ...toWorkerPayload('cu_watch', preparedArgs), condition };
  let firstSample;
  try {
    firstSample = await sendToWorker('cu_read_fast', readPayload, 15000, session);
    if (firstSample && firstSample.ok === false && /unknown command/i.test(String(firstSample.error || ''))) {
      return sendToWorker('cu_watch', readPayload, Math.min(300000, Math.max(timeoutMs, durationMs) + 15000), session);
    }
  } catch (err) {
    if (/unknown command/i.test(String(err.message || ''))) {
      return sendToWorker('cu_watch', readPayload, Math.min(300000, Math.max(timeoutMs, durationMs) + 15000), session);
    }
    throw err;
  }

  if (
    firstSample &&
    firstSample.ok === false &&
    typeof firstSample.error_code === 'string' &&
    firstSample.error_code.startsWith('PIP_')
  ) {
    return firstSample;
  }

  if (firstSample && firstSample.hwnd) {
    readPayload.hwnd = normalizeHwndValue(firstSample.hwnd) || firstSample.hwnd;
  }
  if (firstSample && (firstSample.ref || firstSample.ref_id) && !readPayload.ref_id) {
    const foundRef = firstSample.ref || firstSample.ref_id;
    readPayload.ref = foundRef;
    readPayload.ref_id = foundRef;
  }

  const initialRaw = String(firstSample?.value_raw ?? '');
  const initialNum =
    firstSample?.value_numeric !== undefined && firstSample?.value_numeric !== null
      ? Number(firstSample.value_numeric)
      : extractNumericValue(initialRaw);

  let baselineRaw = explicitBaseline !== null ? explicitBaseline : initialRaw;
  let baselineNum = extractNumericValue(baselineRaw);

  const guardianEvents = [];
  let lastBatchResult = null;
  let polls = 0;
  let anyMatched = false;
  let timedOut = false;
  let focusStolenAny = Boolean(firstSample?.focus_stolen);
  let finalRaw = initialRaw;
  let finalNum = initialNum;

  const isContinuous = durationMs > 0 || maxTriggers > 1;
  const loopBudgetMs = durationMs > 0 ? durationMs : timeoutMs;

  let candidateRaw = null;
  let candidateSinceMs = -1;

  while (true) {
    const sample = polls === 0 ? firstSample : await sendToWorker('cu_read_fast', readPayload, 10000, session);
    polls++;
    if (sample?.focus_stolen) {
      focusStolenAny = true;
    }

    const exists = Boolean(sample?.exists);
    const curRaw = String(sample?.value_raw ?? '');
    const curNum =
      sample?.value_numeric !== undefined && sample?.value_numeric !== null
        ? Number(sample.value_numeric)
        : extractNumericValue(curRaw);

    finalRaw = curRaw;
    finalNum = curNum;

    const condMet = evaluateWatchCondition(
      condition,
      curRaw,
      curNum,
      exists,
      baselineRaw,
      baselineNum,
      expectedStr,
      expectedNum,
      compiledRegex
    );

    const nowElapsedMs = Date.now() - startWallMs;
    if (condMet) {
      if (candidateRaw === null || candidateRaw !== curRaw) {
        candidateRaw = curRaw;
        candidateSinceMs = nowElapsedMs;
      }

      if (nowElapsedMs - candidateSinceMs >= settleMs) {
        anyMatched = true;
        const hasThenBatch = Array.isArray(preparedArgs.then_batch) && preparedArgs.then_batch.length > 0;

        if (hasThenBatch) {
          const reactPayload = {
            ...readPayload,
            then_batch: preparedArgs.then_batch.map(toWorkerActionStep)
          };
          const reactOut = await sendToWorker('cu_watch_react', reactPayload, 30000, session);
          if (
            reactOut &&
            reactOut.ok === false &&
            typeof reactOut.error_code === 'string' &&
            reactOut.error_code.startsWith('PIP_')
          ) {
            return reactOut;
          }
          if (reactOut?.focus_stolen) {
            focusStolenAny = true;
          }
          if (reactOut?.batch_result) {
            lastBatchResult = reactOut.batch_result;
          }

          const restRaw = String(reactOut?.value_restored ?? curRaw);
          const restNum =
            reactOut?.value_numeric_restored !== undefined && reactOut?.value_numeric_restored !== null
              ? Number(reactOut.value_numeric_restored)
              : extractNumericValue(restRaw);

          finalRaw = restRaw;
          finalNum = restNum;

          guardianEvents.push({
            timestamp: new Date().toISOString(),
            elapsed_ms: Date.now() - startWallMs,
            value_detected: curRaw,
            value_numeric_detected: curNum,
            value_restored: restRaw,
            value_numeric_restored: restNum,
            reaction_ms: reactOut?.reaction_ms ?? 0,
            focus_stolen: Boolean(reactOut?.focus_stolen)
          });

          baselineRaw = restRaw;
          baselineNum = restNum;
          candidateRaw = null;
          candidateSinceMs = -1;
        } else {
          guardianEvents.push({
            timestamp: new Date().toISOString(),
            elapsed_ms: Date.now() - startWallMs,
            value_detected: curRaw,
            value_numeric_detected: curNum,
            focus_stolen: false
          });

          baselineRaw = curRaw;
          baselineNum = curNum;
          candidateRaw = null;
          candidateSinceMs = -1;
        }

        if (!isContinuous) {
          break;
        }
        if (maxTriggers > 0 && guardianEvents.length >= maxTriggers) {
          break;
        }
      }
    } else {
      candidateRaw = null;
      candidateSinceMs = -1;
    }

    if (Date.now() - startWallMs >= loopBudgetMs) {
      if (!isContinuous && !anyMatched) {
        timedOut = true;
      }
      break;
    }

    await sleepAsync(intervalMs);
  }

  const totalElapsedMs = Date.now() - startWallMs;
  const resolvedHwnd = readPayload.hwnd || firstSample?.hwnd;
  const resolvedRef = readPayload.ref || readPayload.ref_id || firstSample?.ref || firstSample?.ref_id;

  let snapAfterRes;
  if (snapshotAfter && resolvedHwnd) {
    try {
      snapAfterRes = await sendToWorker(
        'cu_inspect',
        {
          mode: 'snapshot',
          hwnd: resolvedHwnd,
          diff: true,
          interactive_only: true,
          max_bytes: 12288,
          max_nodes: 150
        },
        30000,
        session
      );
    } catch (snapErr) {
      snapAfterRes = { ok: false, error: snapErr.message };
    }
  }

  const out = {
    ok: true,
    action: 'watch',
    matched: anyMatched,
    timed_out: timedOut,
    condition,
    hwnd: resolvedHwnd,
    ref: resolvedRef,
    value_before: initialRaw,
    value_after: finalRaw,
    value_numeric: finalNum,
    polls,
    elapsed_ms: totalElapsedMs,
    duration_ms: totalElapsedMs,
    interval_ms: intervalMs,
    settle_ms: settleMs,
    method_used: 'UIA_ZeroFocusWatch',
    focus_stolen: focusStolenAny
  };

  if (durationMs > 0) {
    out.duration_ms_configured = durationMs;
  }
  if (maxTriggers > 0) {
    out.max_triggers = maxTriggers;
  }
  if (guardianEvents.length > 0 || durationMs > 0 || maxTriggers > 0) {
    out.events_count = guardianEvents.length;
    out.events = guardianEvents;
  }
  if (lastBatchResult) {
    out.batch_result = lastBatchResult;
  }
  if (snapAfterRes) {
    out.snapshot_after = snapAfterRes;
  }

  return out;
}

// ============================================================================
// Consolidated 6-Tool Eager-Friendly MCP Schema Surface (~6.4 KB total)
// ============================================================================
const SHELL_TARGET_ENUM = [
  'desktop',
  'taskbar',
  'tray',
  'tray_overflow',
  'start_menu',
  'context_menu'
];

const SESSION_PROP = {
  type: 'string',
  enum: ['main', 'pip']
};

const RECT_PROP = {
  type: 'object',
  properties: {
    x: { type: 'integer' },
    y: { type: 'integer' },
    w: { type: 'integer' },
    h: { type: 'integer' }
  },
  required: ['x', 'y', 'w', 'h']
};

const STEP_LIST_PROP = {
  type: 'array',
  items: {
    type: 'object',
    properties: {
      action: { type: 'string' }
    }
  }
};

const RUN_ACTION_ENUM = [
  'launch_app',
  'invoke',
  'toggle',
  'select',
  'set_value',
  'click',
  'click_at',
  'double_click',
  'right_click',
  'drag_and_drop',
  'mouse_wheel',
  'expand',
  'collapse',
  'focus',
  'move_window',
  'resize_window',
  'window_state',
  'close_window',
  'physical_click',
  'physical_type',
  'sleep_ms',
  'expect',
  'wait_el'
];

const WATCH_CONDITION_ENUM = [
  'changed',
  'not_equals',
  'equals',
  'contains',
  'not_contains',
  'regex',
  'appears',
  'disappears'
];

/**
 * Exactly 6 consolidated MCP tools with eager-friendly compact schemas.
 */
const TOOLS = [
  {
    name: 'cu_observe',
    description:
      'List windows (Z-order, HWND, PID, bounds), Browser/Office/Explorer, Shell, Suite :3016 and worker status/rebuild.',
    annotations: {
      readOnlyHint: true,
      destructiveHint: false,
      idempotentHint: true,
      openWorldHint: false
    },
    inputSchema: {
      type: 'object',
      properties: {
        include_shell: { type: 'boolean' },
        include_untitled: { type: 'boolean' },
        include_suite: { type: 'boolean', default: true },
        include_status: { type: 'boolean' },
        rebuild: { type: 'boolean' },
        session: SESSION_PROP
      }
    }
  },
  {
    name: 'cu_inspect',
    description:
      'Zero-focus UI inspection: snapshot/diff, find, ERP grid, or WinRT OCR.',
    annotations: {
      readOnlyHint: true,
      destructiveHint: false,
      idempotentHint: true,
      openWorldHint: false
    },
    inputSchema: {
      type: 'object',
      properties: {
        mode: { type: 'string', enum: ['snapshot', 'find', 'grid', 'ocr'], default: 'snapshot' },
        hwnd: { type: 'string', description: 'Hex HWND.' },
        shell_target: { type: 'string', enum: SHELL_TARGET_ENUM },
        diff: { type: 'boolean' },
        max_bytes: { type: 'integer', default: 12288 },
        max_nodes: { type: 'integer', default: 150 },
        max_depth: { type: 'integer' },
        filter_text: { type: 'string', description: 'OR (a|b).' },
        region: RECT_PROP,
        interactive_only: { type: 'boolean' },
        parent_ref: { type: 'string' },
        name_contains: { type: 'string' },
        control_type: { type: 'string' },
        automation_id: { type: 'string' },
        max_rows: { type: 'integer' },
        session: SESSION_PROP
      }
    }
  },
  {
    name: 'cu_run',
    description:
      'Run single UI action or batch via ops DSL (preferred for 2+ steps) or steps. Zero-focus UIA first; atomic_physical for canvas/combos.',
    annotations: {
      readOnlyHint: false,
      destructiveHint: true,
      idempotentHint: false,
      openWorldHint: false
    },
    inputSchema: {
      type: 'object',
      properties: {
        hwnd: { type: 'string', description: 'Hex HWND.' },
        shell_target: { type: 'string', enum: SHELL_TARGET_ENUM },
        session: SESSION_PROP,
        action: { type: 'string', enum: RUN_ACTION_ENUM },
        ref: { type: 'string' },
        x: { type: 'integer' },
        y: { type: 'integer' },
        x2: { type: 'integer' },
        y2: { type: 'integer' },
        width: { type: 'integer' },
        height: { type: 'integer' },
        monitor: { type: 'integer' },
        button: { type: 'string', enum: ['left', 'right', 'middle', 'double'] },
        modifiers: { type: 'array', items: { type: 'string' } },
        hold_ms: { type: 'integer' },
        text: { type: 'string' },
        value: { type: 'string' },
        keys: { type: 'array', items: { type: 'string' } },
        command: { type: 'string' },
        args: { type: 'string' },
        reuse_existing: { type: 'boolean' },
        background: { type: 'boolean' },
        target_role: { type: 'string' },
        target_name_contains: { type: 'string' },
        automation_id: { type: 'string' },
        title_contains: { type: 'string' },
        class_name: { type: 'string' },
        exists: { type: 'boolean' },
        value_contains: { type: 'string' },
        enabled: { type: 'boolean' },
        state: { type: 'string', enum: ['present', 'enabled', 'gone', 'maximize', 'minimize', 'restore', 'focus'] },
        timeout_ms: { type: 'integer' },
        delta: { type: 'integer' },
        steps: STEP_LIST_PROP,
        ops: { type: 'string', description: 'DSL v2 batch ops.' },
        atomic_physical: { type: 'boolean' },
        snapshot_after: { type: 'boolean' },
        screenshot_after: { type: 'boolean' },
        keep_popup_open: { type: 'boolean' },
        confirm_foreground_intrusion: { type: 'boolean' }
      }
    }
  },
  {
    name: 'cu_screenshot',
    description:
      'Zero-focus window/desktop capture with 1:1 window_relative grid. Offloads to media_0.png (+1 read_file turn): use only for canvas/visual checks when cu_inspect is insufficient.',
    annotations: {
      readOnlyHint: true,
      destructiveHint: false,
      idempotentHint: true,
      openWorldHint: false
    },
    inputSchema: {
      type: 'object',
      properties: {
        hwnd: { type: 'string', description: 'Hex HWND.' },
        shell_target: { type: 'string', description: 'Shell alias.' },
        grid: { type: 'boolean', default: true },
        crop: RECT_PROP,
        max_dim: { type: 'integer', default: 1280 },
        session: SESSION_PROP
      }
    }
  },
  {
    name: 'cu_script',
    description:
      "Level 0C native Windows COM & safe-draft bridge (zero focus steal). Call mode:'com_discover' first on unknown apps; load playbooks lazily with mode:'recipe_help'.",
    annotations: {
      readOnlyHint: false,
      destructiveHint: true,
      idempotentHint: false,
      openWorldHint: false
    },
    inputSchema: {
      type: 'object',
      properties: {
        mode: {
          type: 'string',
          enum: ['com_discover', 'office_live', 'adobe_jsx', 'deeplink', 'recipe_help', 'com_inspect', 'com_eval'],
          default: 'com_discover'
        },
        app: { type: 'string' },
        op: { type: 'string' },
        range: { type: 'string' },
        cell: { type: 'string' },
        sheet: { type: 'string' },
        value: { description: 'Scalar.' },
        values: { type: 'array' },
        formula: { type: 'string' },
        text: { type: 'string' },
        find: { type: 'string' },
        replace: { type: 'string' },
        replace_all: { type: 'boolean' },
        bookmark: { type: 'string' },
        slide_index: { type: 'integer' },
        save: { type: 'boolean' },
        code: { type: 'string' },
        file_path: { type: 'string' },
        wrap_history: { type: 'boolean' },
        history_name: { type: 'string' },
        export_jpg_path: { type: 'string' },
        url: { type: 'string' },
        phone: { type: 'string' },
        username: { type: 'string' },
        to: { type: 'string' },
        subject: { type: 'string' },
        body: { type: 'string' },
        name: { type: 'string' },
        prog_id: { type: 'string' },
        filter: { type: 'string' },
        attach_only: { type: 'boolean' },
        script: {
          type: 'string',
          description: 'PowerShell script for com_eval ($app/$com/$obj pre-bound with prog_id; not Python)'
        },
        timeout_ms: { type: 'integer' }
      }
    }
  },
  {
    name: 'cu_watch',
    description:
      'Zero-focus reactive UI sensor; polls until condition settles, with optional local then_ops/then_batch.',
    annotations: {
      readOnlyHint: false,
      destructiveHint: false,
      idempotentHint: false,
      openWorldHint: false
    },
    inputSchema: {
      type: 'object',
      properties: {
        hwnd: { type: 'string' },
        title_contains: { type: 'string' },
        shell_target: { type: 'string' },
        ref: { type: 'string' },
        automation_id: { type: 'string' },
        name: { type: 'string' },
        control_type: { type: 'string' },
        condition: { type: 'string', enum: WATCH_CONDITION_ENUM },
        expected: { description: 'Value/regex.' },
        baseline: { type: 'string' },
        timeout_ms: { type: 'integer' },
        interval_ms: { type: 'integer' },
        settle_ms: { type: 'integer' },
        duration_ms: { type: 'integer' },
        max_triggers: { type: 'integer' },
        then_ops: { type: 'string', description: 'DSL v2 ops on trigger.' },
        then_batch: STEP_LIST_PROP,
        snapshot_after: { type: 'boolean' },
        session: SESSION_PROP
      }
    }
  }
];

/**
 * Sanitizes and normalizes Antigravity initialize parameters and capabilities
 */
function normalizeInitializeParams(params) {
  const raw = params && typeof params === 'object' ? params : {};
  const protocolVersion =
    typeof raw.protocolVersion === 'string' && raw.protocolVersion.trim()
      ? raw.protocolVersion.trim()
      : '2024-11-05';

  const rawClient = raw.clientInfo && typeof raw.clientInfo === 'object' ? raw.clientInfo : {};
  const clientInfo = {
    name: typeof rawClient.name === 'string' && rawClient.name ? rawClient.name : 'antigravity',
    version: typeof rawClient.version === 'string' && rawClient.version ? rawClient.version : '1.0.0'
  };

  if (Array.isArray(rawClient.icons)) {
    const validIcons = rawClient.icons.filter(
      (ic) => ic && typeof ic === 'object' && typeof ic.src === 'string' && ic.src.trim().length > 0
    );
    if (validIcons.length > 0) {
      clientInfo.icons = validIcons;
    }
  }

  const rawCaps = raw.capabilities && typeof raw.capabilities === 'object' ? raw.capabilities : {};
  const capabilities = {};

  if (rawCaps.roots && typeof rawCaps.roots === 'object') {
    capabilities.roots = {
      listChanged: Boolean(rawCaps.roots.listChanged)
    };
  }

  if (rawCaps.sampling && typeof rawCaps.sampling === 'object') {
    capabilities.sampling = {};
  }

  if (rawCaps.experimental && typeof rawCaps.experimental === 'object' && !Array.isArray(rawCaps.experimental)) {
    const cleanExp = {};
    for (const [k, v] of Object.entries(rawCaps.experimental)) {
      if (v && typeof v === 'object' && !Array.isArray(v)) {
        cleanExp[k] = v;
      }
    }
    capabilities.experimental = cleanExp;
  }

  return { protocolVersion, clientInfo, capabilities };
}

// Target JPEG file size on disk stays 150 KB (max_inline_bytes: 150000, jpeg_quality: 80).
// MCP inline { type: "image" } block is ONLY emitted for tiny micro-crops <= 7500 bytes (avoids media_0.png offload).
const MAX_INLINE_MCP_IMAGE_BYTES = 7500;

function getLatestShotPath() {
  return path.join(os.tmpdir(), 'computer_use_shots', 'latest.jpg').replace(/\\/g, '/');
}

function cleanupTempCompressedFile(compressedPath, pngPath) {
  if (!compressedPath) return;
  try {
    if (pngPath && path.resolve(compressedPath).toLowerCase() === path.resolve(pngPath).toLowerCase()) {
      return;
    }
    if (fs.existsSync(compressedPath)) {
      fs.unlinkSync(compressedPath);
    }
  } catch (_unlinkErr) {
    // Ignore cleanup errors on temp compressed files
  }
}

function inferImageMimeFromPath(filePath) {
  const ext = path.extname(String(filePath || '')).toLowerCase();
  if (ext === '.jpg' || ext === '.jpeg') return 'image/jpeg';
  if (ext === '.webp') return 'image/webp';
  return 'image/png';
}

function extractInlineImageFromScreenshotResult(shotResult) {
  let imageBlock = null;
  let inlineIncluded = false;
  if (!shotResult || typeof shotResult !== 'object') {
    return { imageBlock, inlineIncluded };
  }
  const pngPath = typeof shotResult.file_path === 'string' ? shotResult.file_path.trim() : '';
  const compressedPath =
    typeof shotResult.compressed_file_path === 'string' ? shotResult.compressed_file_path.trim() : '';
  const inlineBase64 =
    typeof shotResult.inline_image_base64 === 'string' ? shotResult.inline_image_base64.trim() : '';

  try {
    if (shotResult.ok !== false && inlineBase64) {
      const approxBytes =
        typeof shotResult.inline_image_bytes === 'number' && shotResult.inline_image_bytes > 0
          ? shotResult.inline_image_bytes
          : Buffer.byteLength(inlineBase64, 'base64');
      if (approxBytes > 0 && approxBytes <= MAX_INLINE_MCP_IMAGE_BYTES) {
        imageBlock = {
          type: 'image',
          data: inlineBase64,
          mimeType: shotResult.inline_image_mime || shotResult.compressed_mime_type || inferImageMimeFromPath(pngPath || compressedPath)
        };
        inlineIncluded = true;
      }
    }

    if (!imageBlock && shotResult.ok !== false && pngPath) {
      try {
        const pngStat = fs.statSync(pngPath);
        if (pngStat.isFile() && pngStat.size > 0 && pngStat.size <= MAX_INLINE_MCP_IMAGE_BYTES) {
          const pngBuf = fs.readFileSync(pngPath);
          if (pngBuf.length <= MAX_INLINE_MCP_IMAGE_BYTES) {
            imageBlock = {
              type: 'image',
              data: pngBuf.toString('base64'),
              mimeType: shotResult.inline_image_mime || inferImageMimeFromPath(pngPath)
            };
            inlineIncluded = true;
          }
        }
      } catch (_pngErr) {
        // Fall through to compressed_file_path or inline_image_included: false
      }

      if (!imageBlock && compressedPath) {
        try {
          const compStat = fs.statSync(compressedPath);
          if (compStat.isFile() && compStat.size > 0 && compStat.size <= MAX_INLINE_MCP_IMAGE_BYTES) {
            const compBuf = fs.readFileSync(compressedPath);
            if (compBuf.length <= MAX_INLINE_MCP_IMAGE_BYTES) {
              imageBlock = {
                type: 'image',
                data: compBuf.toString('base64'),
                mimeType: shotResult.compressed_mime_type || inferImageMimeFromPath(compressedPath)
              };
              inlineIncluded = true;
            }
          }
        } catch (_compErr) {
          imageBlock = null;
          inlineIncluded = false;
        }
      }
    }
  } finally {
    cleanupTempCompressedFile(compressedPath, pngPath);
  }

  return { imageBlock, inlineIncluded };
}

function stripInlineBase64Deep(val) {
  if (!val || typeof val !== 'object') return val;
  if (Array.isArray(val)) return val.map(stripInlineBase64Deep);
  const out = {};
  for (const [k, v] of Object.entries(val)) {
    if (k === 'inline_image_base64') continue;
    out[k] = v && typeof v === 'object' ? stripInlineBase64Deep(v) : v;
  }
  return out;
}

function buildScreenshotToolContent(workerResult) {
  if (!workerResult || typeof workerResult !== 'object') {
    return [{ type: 'text', text: formatToolResponse(workerResult) }];
  }

  const { imageBlock, inlineIncluded } = extractInlineImageFromScreenshotResult(workerResult);
  const latestShot = workerResult.latest_shot || getLatestShotPath();
  const responseMeta = stripInlineBase64Deep({
    ...workerResult,
    latest_shot: latestShot,
    inline_image_included: inlineIncluded
  });
  if (inlineIncluded) {
    delete responseMeta.compressed_file_path;
  }
  const content = [{ type: 'text', text: formatToolResponse(responseMeta) }];
  if (imageBlock) {
    content.push(imageBlock);
  }
  return content;
}

const SUBOBJECT_REDUNDANT_TELEMETRY_KEYS = [
  'foreground_before',
  'foreground_after',
  'target_z_order_before',
  'target_z_order_after',
  'focus_stolen',
  'auto_set_focus',
  'method_used'
];

const SCREENSHOT_AFTER_DEBUG_KEYS = [
  ...SUBOBJECT_REDUNDANT_TELEMETRY_KEYS,
  'capture_method_used',
  'compressed_mime_type',
  'compressed_size_bytes',
  'compressed_quality',
  'compressed_resized_max_side',
  'draw_grid',
  'grid_step',
  'grid_labels',
  'scope',
  'window_title'
];

const RESULT_STEP_PAYLOAD_KEYS = [
  'val',
  'value',
  'text',
  'name',
  'window_closed',
  'spawned_windows',
  'blocking_dialog',
  'reality_snapshot',
  'error',
  'error_code',
  'hint',
  'recovery_hint',
  'hwnd'
];

function compactRunResponseMeta(rawMeta) {
  if (!rawMeta || typeof rawMeta !== 'object' || Array.isArray(rawMeta)) {
    return rawMeta;
  }
  const meta = { ...rawMeta };

  if (meta.screenshot_after && typeof meta.screenshot_after === 'object') {
    const shot = { ...meta.screenshot_after };
    for (const k of SCREENSHOT_AFTER_DEBUG_KEYS) {
      delete shot[k];
    }
    if (shot.compressed_file_path && shot.compressed_file_path === shot.file_path) {
      delete shot.compressed_file_path;
    }
    meta.screenshot_after = shot;
  }

  if (meta.snapshot_after && typeof meta.snapshot_after === 'object') {
    const snap = { ...meta.snapshot_after };
    for (const k of SUBOBJECT_REDUNDANT_TELEMETRY_KEYS) {
      delete snap[k];
    }
    meta.snapshot_after = snap;
  }

  if (Array.isArray(meta.results) && meta.results.length > 0) {
    const cleanedResults = meta.results.map((r) => {
      if (!r || typeof r !== 'object') return r;
      if (r.ok === true && r.reason === 'UIA_PATTERN_UNAVAILABLE') {
        const copy = { ...r };
        delete copy.reason;
        return copy;
      }
      return r;
    });

    const canCollapse =
      cleanedResults.length > 10 &&
      cleanedResults.every(
        (r) =>
          r &&
          typeof r === 'object' &&
          r.ok === true &&
          !RESULT_STEP_PAYLOAD_KEYS.some((k) => r[k] !== undefined && r[k] !== null && r[k] !== '')
      );

    if (canCollapse) {
      delete meta.results;
      meta.results_summary = { count: cleanedResults.length, all_ok: true };
    } else {
      meta.results = cleanedResults;
    }
  }

  return meta;
}

function buildRunToolContent(workerResult) {
  if (!workerResult || typeof workerResult !== 'object') {
    return [{ type: 'text', text: formatToolResponse(workerResult) }];
  }

  if (!workerResult.screenshot_after || typeof workerResult.screenshot_after !== 'object') {
    const responseMeta = compactRunResponseMeta(
      stripInlineBase64Deep({
        ...workerResult,
        latest_shot: workerResult.latest_shot || getLatestShotPath()
      })
    );
    return [{ type: 'text', text: formatToolResponse(responseMeta) }];
  }

  const { imageBlock, inlineIncluded } = extractInlineImageFromScreenshotResult(workerResult.screenshot_after);
  const latestShot =
    workerResult.latest_shot || workerResult.screenshot_after.latest_shot || getLatestShotPath();
  const shotMeta = stripInlineBase64Deep({
    ...workerResult.screenshot_after,
    latest_shot: workerResult.screenshot_after.latest_shot || latestShot,
    inline_image_included: inlineIncluded
  });
  if (inlineIncluded) {
    delete shotMeta.compressed_file_path;
  }
  const responseMeta = compactRunResponseMeta(
    stripInlineBase64Deep({
      ...workerResult,
      latest_shot: latestShot,
      screenshot_after: shotMeta
    })
  );
  const content = [{ type: 'text', text: formatToolResponse(responseMeta) }];
  if (imageBlock) {
    content.push(imageBlock);
  }
  return content;
}

const BATCHING_HINT_TEXT =
  'BATCHING: hai fatto 2 cu_run singole consecutive su questo hwnd senza popup. Accorpa le prossime >=2 azioni in 1 solo cu_run(ops:"...").';
const SCREENSHOT_BATCHING_HINT_TEXT =
  'BATCHING: >=2 batch consecutivi con screenshot_after su questo hwnd. Accorpa gli step con coordinate/ref noti in 1 solo cu_run(ops) e usa screenshot_after:true solo sullo step finale.';
const OCR_SCREENSHOT_NOTE_TEXT =
  'Hai chiamato cu_screenshot subito dopo cu_inspect(mode:"ocr") senza mutazioni intermedie: usa 1 sola verifica finale (cu_inspect per testo/UIA, cu_screenshot solo per grafica).';

function collectTrackerHwnds(preparedArgs, workerResult) {
  const hwnds = new Set();
  const add = (val) => {
    const norm = normalizeHwndValue(val);
    if (norm) hwnds.add(norm);
  };
  if (workerResult && typeof workerResult === 'object') {
    add(workerResult.hwnd);
    add(workerResult.popup_hwnd);
    if (workerResult.popup_snapshot && typeof workerResult.popup_snapshot === 'object') {
      add(workerResult.popup_snapshot.hwnd);
    }
    if (workerResult.snapshot_after && typeof workerResult.snapshot_after === 'object') {
      add(workerResult.snapshot_after.hwnd);
    }
    if (Array.isArray(workerResult.spawned_windows)) {
      for (const w of workerResult.spawned_windows) {
        if (w && typeof w === 'object') add(w.hwnd);
      }
    }
    if (Array.isArray(workerResult.results)) {
      for (const r of workerResult.results) {
        if (r && typeof r === 'object') add(r.hwnd);
      }
    }
  }
  if (preparedArgs && typeof preparedArgs === 'object') {
    add(preparedArgs.hwnd);
    if (Array.isArray(preparedArgs.steps)) {
      for (const st of preparedArgs.steps) {
        if (st && typeof st === 'object') add(st.hwnd);
      }
    }
  }
  if (hwnds.size === 0 && preparedArgs) {
    add(inferBatchHwnd(preparedArgs));
  }
  return [...hwnds];
}

function resolvePrimaryTrackerHwnd(preparedArgs, workerResult) {
  const fromResult = normalizeHwndValue(workerResult?.hwnd);
  if (fromResult) return fromResult;
  const fromArgs = normalizeHwndValue(preparedArgs?.hwnd);
  if (fromArgs) return fromArgs;
  const inferred = inferBatchHwnd(preparedArgs);
  if (inferred) return inferred;
  if (workerResult?.snapshot_after?.hwnd) {
    const snapHwnd = normalizeHwndValue(workerResult.snapshot_after.hwnd);
    if (snapHwnd) return snapHwnd;
  }
  return undefined;
}

function applyToolTrackers(toolName, preparedArgs, workerResult) {
  if (!workerResult || typeof workerResult !== 'object') {
    return workerResult;
  }

  const primaryHwnd = resolvePrimaryTrackerHwnd(preparedArgs, workerResult);
  const allHwnds = collectTrackerHwnds(preparedArgs, workerResult);
  const isSingleRun =
    toolName === 'cu_run' &&
    (!Array.isArray(preparedArgs?.steps) || preparedArgs.steps.length === 0) &&
    preparedArgs?.action !== 'launch_app';
  const isBatchRun =
    toolName === 'cu_run' &&
    Array.isArray(preparedArgs?.steps) &&
    preparedArgs.steps.length > 0;

  // 1. Anti-serialization tracker per hwnd (consecutive single cu_run calls without popup/batch/snapshot)
  if (isSingleRun) {
    const hasSpawnedWindows =
      Array.isArray(workerResult.spawned_windows) && workerResult.spawned_windows.length > 0;
    const hasPopupSnapshot =
      Boolean(workerResult.popup_snapshot && typeof workerResult.popup_snapshot === 'object');
    const fgBefore = typeof workerResult.foreground_before === 'string' ? workerResult.foreground_before : '';
    const fgAfter = typeof workerResult.foreground_after === 'string' ? workerResult.foreground_after : '';
    const fgChanged = Boolean(
      fgAfter &&
      ((fgBefore && fgAfter !== fgBefore) || (lastActionForegroundAfter && fgAfter !== lastActionForegroundAfter))
    );
    const hwndChanged = Boolean(primaryHwnd && lastActionHwnd && primaryHwnd !== lastActionHwnd);

    if (hwndChanged) {
      consecutiveActionsByHwnd.delete(lastActionHwnd);
    }

    if (hasSpawnedWindows || hasPopupSnapshot || fgChanged) {
      for (const h of allHwnds) consecutiveActionsByHwnd.delete(h);
      if (primaryHwnd) consecutiveActionsByHwnd.delete(primaryHwnd);
    } else if (primaryHwnd && workerResult.ok !== false) {
      const nextCount = (consecutiveActionsByHwnd.get(primaryHwnd) || 0) + 1;
      consecutiveActionsByHwnd.set(primaryHwnd, nextCount);
      if (nextCount >= 2) {
        workerResult.hint = BATCHING_HINT_TEXT;
      }
    }

    if (primaryHwnd) lastActionHwnd = primaryHwnd;
    if (fgAfter) lastActionForegroundAfter = fgAfter;
  } else if (isBatchRun || (toolName === 'cu_inspect' && preparedArgs?.mode === 'snapshot')) {
    for (const h of allHwnds) {
      consecutiveActionsByHwnd.delete(h);
    }
    if (isBatchRun) {
      const hasSpawnedWindows =
        Array.isArray(workerResult.spawned_windows) && workerResult.spawned_windows.length > 0;
      const hasPopupSnapshot =
        Boolean(workerResult.popup_snapshot && typeof workerResult.popup_snapshot === 'object');
      const fgBefore = typeof workerResult.foreground_before === 'string' ? workerResult.foreground_before : '';
      const fgAfter = typeof workerResult.foreground_after === 'string' ? workerResult.foreground_after : '';
      const fgChanged = Boolean(fgBefore && fgAfter && fgAfter !== fgBefore);
      if (
        primaryHwnd &&
        workerResult.ok !== false &&
        preparedArgs?.screenshot_after === true &&
        !hasSpawnedWindows &&
        !hasPopupSnapshot &&
        !fgChanged
      ) {
        const nextShotCount = (consecutiveScreenshotBatchesByHwnd.get(primaryHwnd) || 0) + 1;
        consecutiveScreenshotBatchesByHwnd.set(primaryHwnd, nextShotCount);
        if (nextShotCount >= 2 && !workerResult.hint) {
          workerResult.hint = SCREENSHOT_BATCHING_HINT_TEXT;
        }
      } else {
        for (const h of allHwnds) consecutiveScreenshotBatchesByHwnd.delete(h);
        if (primaryHwnd) consecutiveScreenshotBatchesByHwnd.delete(primaryHwnd);
      }
    }
  } else if (toolName === 'cu_screenshot') {
    for (const h of allHwnds) consecutiveScreenshotBatchesByHwnd.delete(h);
    if (primaryHwnd) consecutiveScreenshotBatchesByHwnd.delete(primaryHwnd);
  }

  // 2. Anti-double-verification tracker: cu_inspect(mode:"ocr") -> cu_screenshot without intermediate mutation
  if (toolName === 'cu_inspect' && preparedArgs?.mode === 'ocr') {
    if (workerResult.ok !== false && primaryHwnd) {
      lastOcrWithoutMutationByHwnd.set(primaryHwnd, true);
    }
  } else if (toolName === 'cu_run' || toolName === 'cu_script') {
    if (allHwnds.length > 0) {
      for (const h of allHwnds) lastOcrWithoutMutationByHwnd.delete(h);
    } else {
      lastOcrWithoutMutationByHwnd.clear();
    }
  } else if (toolName === 'cu_screenshot' && workerResult.ok !== false) {
    if (primaryHwnd) {
      if (lastOcrWithoutMutationByHwnd.get(primaryHwnd) === true) {
        workerResult.note = OCR_SCREENSHOT_NOTE_TEXT;
        lastOcrWithoutMutationByHwnd.delete(primaryHwnd);
      }
    } else {
      const activeOcrHwnds = [];
      for (const [k, v] of lastOcrWithoutMutationByHwnd.entries()) {
        if (v === true) activeOcrHwnds.push(k);
      }
      if (activeOcrHwnds.length === 1) {
        workerResult.note = OCR_SCREENSHOT_NOTE_TEXT;
        lastOcrWithoutMutationByHwnd.delete(activeOcrHwnds[0]);
      }
    }
  }

  // 3. v2.6.0 Self-Correction Coach (progressive loop-breaker + pending dialog guard; zero overhead on healthy turns)
  coach.recordAndEnrichOutcome(toolName, preparedArgs, workerResult);

  return workerResult;
}

/**
 * Handles incoming JSON-RPC 2.0 messages from Antigravity
 */
async function handleRpcMessage(msg) {
  if (!msg || typeof msg !== 'object') return;

  // 1. Antigravity pre-handshake quirk: server/discover
  if (msg.method === 'server/discover') {
    sendMcpMessage({
      jsonrpc: '2.0',
      id: msg.id !== undefined ? msg.id : null,
      error: {
        code: -32601,
        message: 'Method not found'
      }
    });
    return;
  }

  // Notifications (no id)
  if (msg.id === undefined || msg.id === null) {
    if (msg.method === 'notifications/initialized' || msg.method === 'initialized') {
      try {
        worker.ensureStarted();
      } catch (err) {
        logAt('warn', 'Worker pre-warm warning:', err.message);
      }
    }
    return;
  }

  const id = msg.id;
  let activeToolName = null;
  let activeToolArgs = null;

  try {
    if (msg.method === 'initialize') {
      const norm = normalizeInitializeParams(msg.params);
      try {
        worker.ensureStarted();
      } catch (err) {
        logAt('warn', 'Worker start during initialize warning:', err.message);
      }
      sendMcpMessage({
        jsonrpc: '2.0',
        id,
        result: {
          protocolVersion: norm.protocolVersion,
          capabilities: {
            tools: {
              listChanged: false
            }
          },
          serverInfo: SERVER_INFO
        }
      });
      return;
    }

    if (msg.method === 'ping') {
      sendMcpMessage({
        jsonrpc: '2.0',
        id,
        result: {}
      });
      return;
    }

    if (msg.method === 'tools/list') {
      sendMcpMessage({
        jsonrpc: '2.0',
        id,
        result: {
          tools: TOOLS
        }
      });
      return;
    }

    if (msg.method === 'resources/list') {
      sendMcpMessage({
        jsonrpc: '2.0',
        id,
        result: {
          resources: []
        }
      });
      return;
    }

    if (msg.method === 'prompts/list') {
      sendMcpMessage({
        jsonrpc: '2.0',
        id,
        result: {
          prompts: []
        }
      });
      return;
    }

    if (msg.method === 'tools/call') {
      const toolName = msg.params?.name;
      const toolArgs = (msg.params && typeof msg.params.arguments === 'object' && msg.params.arguments) || {};
      activeToolName = toolName || null;
      activeToolArgs = toolArgs;

      if (!toolName || !TOOLS.some((t) => t.name === toolName)) {
        sendMcpMessage({
          jsonrpc: '2.0',
          id,
          error: {
            code: -32602,
            message: `Unknown tool: ${toolName}`
          }
        });
        return;
      }

      const preparedArgs = prepareToolArgs(toolName, toolArgs);
      const session = preparedArgs.session || 'main';
      let workerResult;

      if (toolName === 'cu_observe') {
        workerResult = await handleObserveTool(preparedArgs);
      } else if (toolName === 'cu_watch') {
        workerResult = await handleWatchTool(preparedArgs);
      } else {
        const workerPayload = toWorkerPayload(toolName, preparedArgs);
        let timeoutMs = 45000;
        if (toolName === 'cu_run') {
          const stepCount =
            Array.isArray(preparedArgs.steps) && preparedArgs.steps.length > 0
              ? preparedArgs.steps.length
              : 1;
          timeoutMs = Math.min(300000, Math.max(120000, stepCount * 2500));
        } else if (toolName === 'cu_script') {
          const reqTimeout = Number(preparedArgs.timeout_ms) || 30000;
          timeoutMs = Math.min(300000, Math.max(45000, reqTimeout + 15000));
        }

        workerResult = await sendToWorker(toolName, workerPayload, timeoutMs, session);
        if (toolName === 'cu_script') {
          cleanScriptResponseEgress(workerResult);
        }
      }

      recordSessionHwnds(workerResult);
      applyToolTrackers(toolName, preparedArgs, workerResult);

      if (workerResult && workerResult.ok === false && !workerResult.did_you_mean) {
        const paramDiag = detectUnknownParams(toolName, preparedArgs);
        if (paramDiag.did_you_mean.length > 0) {
          workerResult.did_you_mean = paramDiag.did_you_mean;
        }
      }

      const isError = Boolean(workerResult && workerResult.ok === false);
      const content =
        toolName === 'cu_screenshot'
          ? buildScreenshotToolContent(workerResult)
          : toolName === 'cu_run'
            ? buildRunToolContent(workerResult)
            : [
                {
                  type: 'text',
                  text: formatToolResponse(workerResult)
                }
              ];

      sendMcpMessage({
        jsonrpc: '2.0',
        id,
        result: {
          content,
          isError
        }
      });
      return;
    }

    // Default unknown method response
    sendMcpMessage({
      jsonrpc: '2.0',
      id,
      error: {
        code: -32601,
        message: `Method not found: ${msg.method}`
      }
    });
  } catch (err) {
    logAt('error', `Error handling method ${msg.method}:`, err.message);
    const errorPayload = {
      ok: false,
      error: err.message || String(err),
      error_code: err.error_code || 'BRIDGE_ERROR'
    };
    if (err.line !== undefined) {
      errorPayload.line = err.line;
    }
    if (Array.isArray(err.did_you_mean) && err.did_you_mean.length > 0) {
      errorPayload.did_you_mean = err.did_you_mean;
    }
    if (err.recovery_hint) {
      errorPayload.recovery_hint = err.recovery_hint;
    } else if (!err.error_code) {
      errorPayload.recovery_hint =
        'Retry or call cu_observe({ include_status: true, rebuild: true }) if worker crashed.';
    }
    if (activeToolName) {
      coach.recordAndEnrichOutcome(activeToolName, activeToolArgs || {}, errorPayload);
    }
    sendMcpMessage({
      jsonrpc: '2.0',
      id,
      result: {
        content: [
          {
            type: 'text',
            text: formatToolResponse(errorPayload)
          }
        ],
        isError: true
      }
    });
  }
}

const facilitator = {
  DEFAULT_SHELL_TARGETS,
  FACILITATOR_ACTION_ALIASES,
  KNOWN_PARAMS_BY_TOOL,
  SEMANTIC_ANCHORS,
  VALID_SCRIPT_MODES: FACILITATOR_SCRIPT_MODES,
  VALID_INSPECT_MODES: FACILITATOR_INSPECT_MODES,
  camelToSnake,
  normalizeKeysToSnakeCase,
  levenshteinDistance,
  suggestClosestKey,
  detectUnknownParams,
  normalizeSemanticAnchor,
  parseFlexibleCoordValue,
  parseFlexiblePoint,
  normalizeFlexibleRect,
  flattenSemanticContainers,
  coerceFieldTypes,
  canonicalizeKeyToken,
  canonicalizeKeyInput,
  applyKeyInputCanonicalization,
  collapseModifierKeyArray,
  formatLaunchArgs,
  classifyStringTarget,
  normalizeCompactOpVerb,
  facilitateRunStep,
  facilitateRunArgs,
  facilitateInspectArgs,
  facilitateScriptArgs,
  facilitateToolArgs,
  cleanClixmlStderr,
  cleanScriptResponseEgress
};

export {
  TOOLS,
  OpsParseError,
  ToolValidationError,
  PIP_PIPE_NAME,
  PipWorkerClient,
  pipClient,
  probePipCapability,
  invalidatePipProbeCache,
  sendToWorker,
  parseCompactOps,
  prepareToolArgs,
  buildScreenshotToolContent,
  buildRunToolContent,
  getLatestShotPath,
  MAX_INLINE_MCP_IMAGE_BYTES,
  toWorkerPayload,
  applyToolTrackers,
  resetToolTrackers,
  consecutiveActionsByHwnd,
  lastOcrWithoutMutationByHwnd,
  facilitator,
  coach
};

// Setup stdio NDJSON reader when executed as main entry point
const isMainEntry =
  process.argv[1] && path.resolve(process.argv[1]).toLowerCase() === path.resolve(__filename).toLowerCase();

if (isMainEntry) {
  const stdinRl = readline.createInterface({
    input: process.stdin,
    crlfDelay: Infinity
  });

  stdinRl.on('line', (rawLine) => {
    const cleaned = stripBom(rawLine).trim();
    if (!cleaned) return;
    let parsed;
    try {
      parsed = JSON.parse(cleaned);
    } catch (_err) {
      logAt('warn', 'Ignored malformed JSON line on stdin:', cleaned.slice(0, 120));
      return;
    }
    handleRpcMessage(parsed);
  });

  let exiting = false;
  async function cleanExit() {
    if (exiting) return;
    exiting = true;
    pipClient.disconnect();
    await worker.shutdown();
    process.exit(0);
  }

  stdinRl.on('close', cleanExit);
  process.on('SIGINT', cleanExit);
  process.on('SIGTERM', cleanExit);
}
