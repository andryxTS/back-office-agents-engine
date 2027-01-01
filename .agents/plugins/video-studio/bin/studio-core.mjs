/**
 * studio-core.mjs
 * ---------------
 * Core condiviso (zero-dipendenze, Node.js v20+ ESM) per il plugin `video-studio`:
 * usato sia dal server MCP (`bin/mcp-server.mjs`) sia dal server HTTP Sidecar
 * (`bin/sidecar-server.mjs`).
 *
 * Regola ferrea: MAI scrivere log su stdout (solo process.stderr), perché
 * `mcp-server.mjs` usa stdout come canale JSON-RPC.
 */

import crypto from 'node:crypto';
import fs from 'node:fs';
import http from 'node:http';
import os from 'node:os';
import path from 'node:path';
import { spawn } from 'node:child_process';
import { fileURLToPath } from 'node:url';

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);

export const PLUGIN_ROOT = path.resolve(__dirname, '..');

export function resolveEngineRoot() {
  const relMarker = path.join('tools', 'video', 'video_studio_engine.py');
  const envDir = String(process.env.BACKOFFICE_ENGINE_DIR || '').trim();
  if (envDir) {
    const cand = path.resolve(envDir);
    if (fs.existsSync(path.join(cand, relMarker))) return cand;
  }

  let cur = PLUGIN_ROOT;
  for (let i = 0; i < 8; i++) {
    if (fs.existsSync(path.join(cur, relMarker))) return cur;
    const parent = path.dirname(cur);
    if (parent === cur) break;
    cur = parent;
  }

  const homeDefault = path.join(os.homedir(), 'BackOffice', 'back-office-agents-suite');
  if (fs.existsSync(path.join(homeDefault, relMarker))) return homeDefault;

  const cwd = process.cwd();
  if (fs.existsSync(path.join(cwd, relMarker))) return cwd;

  return path.resolve(PLUGIN_ROOT, '..', '..', '..');
}

export const ENGINE_ROOT = resolveEngineRoot();
export const ENGINE_PY_PATH = path.join(ENGINE_ROOT, 'tools', 'video', 'video_studio_engine.py');
export const INJECT_CHAT_PY_PATH = path.join(ENGINE_ROOT, 'tools', 'inject_chat_path.py');
export const DEFAULT_STUDIO_HTML = path.join(PLUGIN_ROOT, 'dist', 'studio.html');

export const RESOURCE_URI = 'ui://video-studio/studio.html';
export const RESOURCE_MIME = 'text/html;profile=mcp-app';
export const SERVER_INFO = { name: 'video-studio', version: '1.0.0' };
export const DEFAULT_PROTOCOL_VERSION = '2025-06-18';

// Parse CLI --data-dir=...
export function parseDataDir() {
  for (const arg of process.argv.slice(2)) {
    if (arg.startsWith('--data-dir=')) {
      const val = arg.slice('--data-dir='.length).trim();
      if (val && !val.includes('${PLUGIN_DATA}')) {
        return path.resolve(val);
      }
    }
  }
  const envData = String(process.env.ANTIGRAVITY_PLUGIN_DATA || process.env.PLUGIN_DATA || '').trim();
  if (envData && !envData.includes('${PLUGIN_DATA}')) {
    return path.resolve(envData);
  }
  return path.join(os.homedir(), '.gemini', 'antigravity', 'plugin_data', 'video-studio');
}

export const DATA_DIR = parseDataDir();
export const PROJECTS_DIR = path.join(DATA_DIR, 'projects');
export const PROXIES_DIR = path.join(DATA_DIR, 'proxies');
export const EXPORTS_DIR = path.join(DATA_DIR, 'exports');
export const RECENT_PATH = path.join(DATA_DIR, 'recent.json');
export const OUTPUT_INDEX_PATH = path.join(DATA_DIR, 'output_index.json');
const PREVIEW_WAVEFORM_CACHE = new Map(); // `${previewPath}|${mtimeMs}|${size}` -> { meta, waveform }

fs.mkdirSync(PROJECTS_DIR, { recursive: true });
fs.mkdirSync(PROXIES_DIR, { recursive: true });
fs.mkdirSync(EXPORTS_DIR, { recursive: true });

export function logErr(...parts) {
  process.stderr.write(`[video-studio] ${parts.join(' ')}\n`);
}

export function getStudioHtmlPath() {
  const override = (process.env.VIDEO_STUDIO_APP_HTML || '').trim();
  return override || DEFAULT_STUDIO_HTML;
}

// -----------------------------------------------------------------------------
// Path Normalization & Anti-Traversal Helpers
// -----------------------------------------------------------------------------
export function normalizePathForCompare(p) {
  let clean = String(p || '').trim();
  if (/^file:\/\//i.test(clean)) {
    clean = clean.replace(/^file:\/\//i, '');
    if (/^\/[a-zA-Z]:/.test(clean) || /^\/[a-zA-Z]%3A/i.test(clean)) {
      clean = clean.slice(1);
    }
    try {
      clean = decodeURIComponent(clean);
    } catch {
      // ignore malformed URI
    }
  }
  clean = clean.replace(/\\/g, '/').replace(/\/+$/, '');
  return process.platform === 'win32' ? clean.toLowerCase() : clean;
}

/**
 * Estrae e normalizza un percorso locale da un parametro query (`file`, `path`, `uri`, etc.).
 * Gestisce `file:///D:/...`, `file:///D%3A/...`, URI encoding e blocca path traversal (`..`).
 */
export function normalizeFileParam(raw) {
  let clean = String(raw ?? '').trim();
  if (!clean) return '';

  // Remove accidental surrounding quotes
  if ((clean.startsWith('"') && clean.endsWith('"')) || (clean.startsWith("'") && clean.endsWith("'"))) {
    clean = clean.slice(1, -1).trim();
  }

  // Decode URI components cautiously (handling double encoding if present)
  let decodedCheck = clean;
  try {
    decodedCheck = decodeURIComponent(clean);
  } catch {
    decodedCheck = clean;
  }

  if (clean.includes('..') || decodedCheck.includes('..')) {
    return '';
  }

  if (/^file:\/\//i.test(clean)) {
    try {
      clean = fileURLToPath(clean);
    } catch {
      let stripped = clean.replace(/^file:\/\//i, '');
      try {
        stripped = decodeURIComponent(stripped);
      } catch {
        // ignore
      }
      if (/^\/+[A-Za-z]:/.test(stripped)) {
        stripped = stripped.replace(/^\/+/, '');
      }
      clean = stripped;
    }
  } else {
    clean = decodedCheck;
  }

  clean = String(clean || '').trim();
  if (!clean || clean.includes('..')) return '';

  // Handle Windows paths that came through with leading slash like /D:/foo/bar.mp4
  if (process.platform === 'win32' && /^\/+[A-Za-z]:/.test(clean)) {
    clean = clean.replace(/^\/+/, '');
  }

  return path.normalize(clean);
}

// -----------------------------------------------------------------------------
// Media Registry & HTTP 206 Range Handler
// -----------------------------------------------------------------------------
export function mimeForExt(filePath) {
  const ext = path.extname(filePath).toLowerCase();
  const map = {
    '.mp4': 'video/mp4',
    '.m4v': 'video/mp4',
    '.mov': 'video/quicktime',
    '.webm': 'video/webm',
    '.mkv': 'video/x-matroska',
    '.avi': 'video/x-msvideo',
    '.mp3': 'audio/mpeg',
    '.wav': 'audio/wav',
    '.m4a': 'audio/mp4',
    '.aac': 'audio/aac',
    '.flac': 'audio/flac',
    '.ogg': 'audio/ogg',
    '.opus': 'audio/opus',
    '.png': 'image/png',
    '.jpg': 'image/jpeg',
    '.jpeg': 'image/jpeg',
  };
  return map[ext] || 'application/octet-stream';
}

export function createMediaContext(buildUrl) {
  const sessionToken = crypto.randomBytes(24).toString('hex');
  const registry = new Map(); // mediaId -> { filePath, mimeType }
  const pathToMediaId = new Map(); // resolvedPath -> mediaId

  function registerMediaFile(filePath) {
    const resolved = path.resolve(filePath);
    let id = pathToMediaId.get(resolved);
    if (!id) {
      id = crypto.randomBytes(12).toString('hex');
      registry.set(id, { filePath: resolved, mimeType: mimeForExt(resolved) });
      pathToMediaId.set(resolved, id);
    }
    return buildUrl(id, sessionToken);
  }

  function handleMediaHttpRequest(req, res, urlObj, normalizedPathname = null) {
    const corsHeaders = {
      'Access-Control-Allow-Origin': '*',
      'Access-Control-Allow-Methods': 'GET, HEAD, OPTIONS',
      'Access-Control-Allow-Headers': 'Range, Content-Type',
      'Access-Control-Expose-Headers': 'Content-Range, Content-Length, Accept-Ranges',
      'Cache-Control': 'no-store',
    };

    if (req.method === 'OPTIONS') {
      res.writeHead(204, corsHeaders);
      res.end();
      return;
    }

    if (req.method !== 'GET' && req.method !== 'HEAD') {
      res.writeHead(405, corsHeaders);
      res.end('Method Not Allowed');
      return;
    }

    const token = urlObj.searchParams.get('token') || '';
    if (!token || token !== sessionToken) {
      res.writeHead(403, corsHeaders);
      res.end('Forbidden');
      return;
    }

    const targetPath = normalizedPathname ?? urlObj.pathname;
    const match = targetPath.match(/^\/media\/([a-f0-9]+)$/i);
    if (!match) {
      res.writeHead(404, corsHeaders);
      res.end('Not Found');
      return;
    }

    const entry = registry.get(match[1]);
    if (!entry || !fs.existsSync(entry.filePath)) {
      res.writeHead(404, corsHeaders);
      res.end('Media Not Found');
      return;
    }

    let stat;
    try {
      stat = fs.statSync(entry.filePath);
    } catch {
      res.writeHead(500, corsHeaders);
      res.end('Stat Error');
      return;
    }

    const fileSize = stat.size;
    const rangeHeader = req.headers.range;

    if (rangeHeader) {
      const m = /^bytes=(\d*)-(\d*)$/i.exec(String(rangeHeader).trim());
      if (!m) {
        res.writeHead(416, { ...corsHeaders, 'Content-Range': `bytes */${fileSize}` });
        res.end();
        return;
      }
      let start;
      let end;
      if (!m[1] && m[2]) {
        const suffix = parseInt(m[2], 10);
        start = Math.max(0, fileSize - suffix);
        end = fileSize - 1;
      } else {
        start = m[1] ? parseInt(m[1], 10) : 0;
        end = m[2] ? parseInt(m[2], 10) : Math.min(fileSize - 1, start + 2 * 1024 * 1024 - 1);
      }
      if (Number.isNaN(start) || Number.isNaN(end) || start >= fileSize || start > end) {
        res.writeHead(416, { ...corsHeaders, 'Content-Range': `bytes */${fileSize}` });
        res.end();
        return;
      }
      end = Math.min(end, fileSize - 1);
      const chunkSize = end - start + 1;
      res.writeHead(206, {
        ...corsHeaders,
        'Content-Type': entry.mimeType,
        'Accept-Ranges': 'bytes',
        'Content-Range': `bytes ${start}-${end}/${fileSize}`,
        'Content-Length': String(chunkSize),
      });
      if (req.method === 'HEAD') {
        res.end();
        return;
      }
      const stream = fs.createReadStream(entry.filePath, { start, end });
      res.on('close', () => {
        if (!res.writableEnded) {
          try { stream.destroy(); } catch {}
        }
      });
      stream.on('error', () => {
        if (!res.headersSent) res.writeHead(500, corsHeaders);
        res.end();
      });
      stream.pipe(res);
      return;
    }

    res.writeHead(200, {
      ...corsHeaders,
      'Content-Type': entry.mimeType,
      'Accept-Ranges': 'bytes',
      'Content-Length': String(fileSize),
    });
    if (req.method === 'HEAD') {
      res.end();
      return;
    }
    const stream = fs.createReadStream(entry.filePath);
    res.on('close', () => {
      if (!res.writableEnded) {
        try { stream.destroy(); } catch {}
      }
    });
    stream.on('error', () => {
      if (!res.headersSent) res.writeHead(500, corsHeaders);
      res.end();
    });
    stream.pipe(res);
  }

  return {
    sessionToken,
    registerMediaFile,
    handleMediaHttpRequest,
  };
}

// -----------------------------------------------------------------------------
// Project Persistence Helpers (v2 Directory Layout + Legacy Backward Compat)
// -----------------------------------------------------------------------------
export function hashPath(filePath) {
  return crypto.createHash('sha1').update(path.resolve(filePath).toLowerCase()).digest('hex').slice(0, 12);
}

export function projectDirPath(filePath) {
  return path.join(PROJECTS_DIR, hashPath(filePath));
}

function legacyProjectFilePath(filePath) {
  return path.join(PROJECTS_DIR, `${hashPath(filePath)}.edl.json`);
}

export function projectFilePath(filePath) {
  return path.join(projectDirPath(filePath), 'project.edl.json');
}

export function projectManifestPath(filePath) {
  return path.join(projectDirPath(filePath), 'project_manifest.json');
}

export function projectRecipePath(filePath) {
  return path.join(projectDirPath(filePath), 'render_recipe.py');
}

export function projectRecipePrevPath(filePath) {
  return path.join(projectDirPath(filePath), 'render_recipe.prev.py');
}

export function loadOutputIndex() {
  if (!fs.existsSync(OUTPUT_INDEX_PATH)) {
    return { byOutput: {}, bySource: {} };
  }
  try {
    const parsed = JSON.parse(fs.readFileSync(OUTPUT_INDEX_PATH, 'utf8'));
    return {
      byOutput: parsed && typeof parsed.byOutput === 'object' && parsed.byOutput ? parsed.byOutput : {},
      bySource: parsed && typeof parsed.bySource === 'object' && parsed.bySource ? parsed.bySource : {},
    };
  } catch {
    return { byOutput: {}, bySource: {} };
  }
}

function saveOutputIndex(idx) {
  fs.writeFileSync(OUTPUT_INDEX_PATH, JSON.stringify(idx, null, 2), 'utf8');
}

function indexProjectPaths(sourcePath, outputPaths = []) {
  const resolvedSource = path.resolve(sourcePath);
  const pHash = hashPath(resolvedSource);
  const idx = loadOutputIndex();
  idx.bySource[normalizePathForCompare(resolvedSource)] = pHash;
  const indexed = [];
  for (const outP of outputPaths || []) {
    if (!outP || typeof outP !== 'string') continue;
    const resolvedOut = path.resolve(outP);
    if (normalizePathForCompare(resolvedOut) === normalizePathForCompare(resolvedSource)) continue;
    idx.byOutput[normalizePathForCompare(resolvedOut)] = {
      projectHash: pHash,
      sourcePath: resolvedSource,
      updatedAt: new Date().toISOString(),
    };
    indexed.push(resolvedOut);
  }
  saveOutputIndex(idx);
  return indexed;
}

export function resolveCanonicalSourcePath(inputPath) {
  const clean = String(inputPath || '').trim();
  if (!clean) {
    return { sourcePath: '', resolvedFromOutput: false, requestedOutputPath: '', projectHash: '' };
  }
  const resolved = path.resolve(clean);
  const idx = loadOutputIndex();
  const entry = idx.byOutput[normalizePathForCompare(resolved)];
  if (entry && entry.sourcePath && fs.existsSync(entry.sourcePath)) {
    return {
      sourcePath: path.resolve(entry.sourcePath),
      resolvedFromOutput: true,
      requestedOutputPath: resolved,
      projectHash: entry.projectHash || hashPath(entry.sourcePath),
    };
  }
  return {
    sourcePath: resolved,
    resolvedFromOutput: false,
    requestedOutputPath: '',
    projectHash: hashPath(resolved),
  };
}

export function loadSavedProject(filePath) {
  const { sourcePath } = resolveCanonicalSourcePath(filePath);
  const newPath = projectFilePath(sourcePath);
  if (fs.existsSync(newPath)) {
    try {
      return JSON.parse(fs.readFileSync(newPath, 'utf8'));
    } catch {
      return null;
    }
  }
  const legacyPath = legacyProjectFilePath(sourcePath);
  if (fs.existsSync(legacyPath)) {
    try {
      return JSON.parse(fs.readFileSync(legacyPath, 'utf8'));
    } catch {
      return null;
    }
  }
  return null;
}

export function saveProjectData(filePath, edl, opts = {}) {
  const { sourcePath } = resolveCanonicalSourcePath(filePath);
  const resolved = path.resolve(sourcePath);
  const dir = projectDirPath(resolved);
  fs.mkdirSync(dir, { recursive: true });
  const p = projectFilePath(resolved);
  const existing = loadSavedProject(resolved);
  let nextLastSent = existing?.lastSent || null;
  if (opts.lastSent !== undefined) {
    nextLastSent = opts.lastSent;
  } else if (opts.updateLastSent) {
    const prevVer = Number(existing?.lastSent?.version || 0);
    nextLastSent = {
      version: prevVer + 1,
      sentAt: new Date().toISOString(),
      edl: JSON.parse(JSON.stringify(edl || {})),
    };
  }
  const record = {
    sourcePath: resolved,
    fileName: path.basename(resolved),
    updatedAt: new Date().toISOString(),
    edl: edl || {},
    ...(nextLastSent ? { lastSent: nextLastSent } : {}),
  };
  fs.writeFileSync(p, JSON.stringify(record, null, 2), 'utf8');
  indexProjectPaths(resolved, []);
  touchRecent(resolved, edl);
  return { projectFile: p, record };
}

function dedupePathList(existingList, addList) {
  const seen = new Set();
  const out = [];
  for (const raw of [...(Array.isArray(existingList) ? existingList : []), ...(Array.isArray(addList) ? addList : [])]) {
    if (!raw || typeof raw !== 'string') continue;
    const resolved = path.resolve(raw);
    const key = normalizePathForCompare(resolved);
    if (!seen.has(key)) {
      seen.add(key);
      out.push(resolved);
    }
  }
  return out;
}

export function normalizeTimeMap(rawTimeMap) {
  if (!Array.isArray(rawTimeMap)) return [];
  const out = [];
  for (const seg of rawTimeMap) {
    if (!seg || typeof seg !== 'object') continue;
    let s0, s1, o0, o1;
    if (Array.isArray(seg.src) && seg.src.length >= 2) {
      s0 = Number(seg.src[0]);
      s1 = Number(seg.src[1]);
    } else if (seg.srcStart !== undefined || seg.srcEnd !== undefined) {
      s0 = Number(seg.srcStart);
      s1 = Number(seg.srcEnd);
    } else {
      s0 = Number(seg.src_start);
      s1 = Number(seg.src_end);
    }
    if (Array.isArray(seg.out) && seg.out.length >= 2) {
      o0 = Number(seg.out[0]);
      o1 = Number(seg.out[1]);
    } else if (Array.isArray(seg.dst) && seg.dst.length >= 2) {
      o0 = Number(seg.dst[0]);
      o1 = Number(seg.dst[1]);
    } else if (seg.dstStart !== undefined || seg.dstEnd !== undefined) {
      o0 = Number(seg.dstStart);
      o1 = Number(seg.dstEnd);
    } else if (seg.outStart !== undefined || seg.outEnd !== undefined) {
      o0 = Number(seg.outStart);
      o1 = Number(seg.outEnd);
    } else if (seg.dst_start !== undefined || seg.dst_end !== undefined) {
      o0 = Number(seg.dst_start);
      o1 = Number(seg.dst_end);
    } else {
      o0 = Number(seg.out_start);
      o1 = Number(seg.out_end);
    }
    if (![s0, s1, o0, o1].every((v) => Number.isFinite(v))) continue;
    if (o1 <= o0 + 1e-6 || s1 < s0) continue;
    out.push({
      src: [Number(s0.toFixed(4)), Number(s1.toFixed(4))],
      out: [Number(o0.toFixed(4)), Number(o1.toFixed(4))],
    });
  }
  out.sort((a, b) => a.out[0] - b.out[0]);
  return out;
}

export function loadProjectManifest(filePath) {
  const { sourcePath } = resolveCanonicalSourcePath(filePath);
  const mp = projectManifestPath(sourcePath);
  if (!fs.existsSync(mp)) return null;
  try {
    return JSON.parse(fs.readFileSync(mp, 'utf8'));
  } catch {
    return null;
  }
}

export function saveProjectManifest(filePath, patch = {}) {
  const { sourcePath } = resolveCanonicalSourcePath(filePath);
  const resolved = path.resolve(sourcePath);
  const dir = projectDirPath(resolved);
  fs.mkdirSync(dir, { recursive: true });
  const existing = loadProjectManifest(resolved) || {
    projectHash: hashPath(resolved),
    sourcePath: resolved,
    masterCleanPath: '',
    outputPaths: [],
    latestOutputPath: '',
    previewPath: '',
    previewUpdatedAt: null,
    previewVersion: 0,
    previewHasCustomAudio: false,
    timeMap: [],
    alignmentValid: true,
    alignmentReason: '',
    coverPaths: [],
    audioAssets: [],
    brandId: '',
    edlVersion: 1,
    recipePath: fs.existsSync(projectRecipePath(resolved)) ? projectRecipePath(resolved) : '',
    updatedAt: new Date().toISOString(),
  };

  const next = { ...existing, projectHash: hashPath(resolved), sourcePath: resolved };
  if (typeof patch.masterCleanPath === 'string') next.masterCleanPath = patch.masterCleanPath ? path.resolve(patch.masterCleanPath) : '';
  if (Array.isArray(patch.outputPaths)) {
    next.outputPaths = patch.replaceOutputs === true
      ? dedupePathList([], patch.outputPaths)
      : dedupePathList(existing.outputPaths, patch.outputPaths);
    if (next.outputPaths.length > 0) {
      next.latestOutputPath = next.outputPaths[next.outputPaths.length - 1];
    } else if (patch.replaceOutputs === true) {
      next.latestOutputPath = '';
    }
  }
  if (typeof patch.latestOutputPath === 'string') {
    next.latestOutputPath = patch.latestOutputPath ? path.resolve(patch.latestOutputPath) : '';
  }
  if (Array.isArray(patch.coverPaths)) next.coverPaths = dedupePathList(existing.coverPaths, patch.coverPaths);
  if (Array.isArray(patch.audioAssets)) next.audioAssets = dedupePathList(existing.audioAssets, patch.audioAssets);
  if (typeof patch.brandId === 'string') next.brandId = patch.brandId;
  if (typeof patch.edlVersion === 'number') next.edlVersion = patch.edlVersion;
  if (typeof patch.previewHasCustomAudio === 'boolean') next.previewHasCustomAudio = patch.previewHasCustomAudio;
  if (Array.isArray(patch.timeMap)) next.timeMap = normalizeTimeMap(patch.timeMap);
  if (typeof patch.alignmentValid === 'boolean') next.alignmentValid = patch.alignmentValid;
  if (typeof patch.alignmentReason === 'string') next.alignmentReason = patch.alignmentReason;

  if (typeof patch.previewPath === 'string' && patch.previewPath.trim()) {
    const resolvedPrev = path.resolve(patch.previewPath.trim());
    next.previewPath = resolvedPrev;
    next.previewUpdatedAt = patch.previewUpdatedAt || new Date().toISOString();
    next.previewVersion =
      typeof patch.previewVersion === 'number' && patch.previewVersion > 0
        ? patch.previewVersion
        : Number(existing.previewVersion || 0) + 1;
    const currentSaved = loadSavedProject(resolved);
    const snapEdl = currentSaved?.edl && typeof currentSaved.edl === 'object' ? currentSaved.edl : {};
    next.previewBaseline = {
      version: next.previewVersion,
      capturedAt: next.previewUpdatedAt,
      annotationIds: Array.isArray(snapEdl.annotations)
        ? snapEdl.annotations.map((a) => a?.id).filter(Boolean)
        : [],
      markerIds: Array.isArray(snapEdl.markers)
        ? snapEdl.markers.map((m) => m?.id).filter(Boolean)
        : [],
      mirrorLineY: snapEdl.mirrorLineY ?? null,
    };
    for (const k of PREVIEW_WAVEFORM_CACHE.keys()) {
      if (k.startsWith(`${resolvedPrev}|`)) PREVIEW_WAVEFORM_CACHE.delete(k);
    }
  }
  const rPath = projectRecipePath(resolved);
  next.recipePath = fs.existsSync(rPath) ? rPath : (patch.recipePath || existing.recipePath || '');
  next.updatedAt = new Date().toISOString();

  const mp = projectManifestPath(resolved);
  fs.writeFileSync(mp, JSON.stringify(next, null, 2), 'utf8');
  const toIndex = [...(next.outputPaths || [])];
  if (next.previewPath) toIndex.push(next.previewPath);
  const indexedOutputs = indexProjectPaths(resolved, toIndex);
  return { manifestPath: mp, manifest: next, indexedOutputs };
}

export async function buildPreviewPayload(sourcePath, mediaCtx) {
  const manifest = loadProjectManifest(sourcePath);
  if (!manifest || !manifest.previewPath || !fs.existsSync(manifest.previewPath)) {
    return null;
  }
  let stat;
  try {
    stat = fs.statSync(manifest.previewPath);
  } catch {
    return null;
  }
  const cacheKey = `${manifest.previewPath}|${stat.mtimeMs}|${stat.size}`;
  let cached = PREVIEW_WAVEFORM_CACHE.get(cacheKey);
  if (!cached) {
    const probeRes = await runEngine(
      'probe_and_waveform',
      { path: manifest.previewPath, proxy_dir: PROXIES_DIR, max_peaks: 5000 },
      30000
    );
    if (probeRes && probeRes.ok) {
      cached = { meta: probeRes.meta, waveform: probeRes.waveform };
      PREVIEW_WAVEFORM_CACHE.set(cacheKey, cached);
    }
  }
  const baseUrl = mediaCtx.registerMediaFile(manifest.previewPath);
  const previewUrl = `${baseUrl}&v=${Math.round(stat.mtimeMs)}`;
  return {
    previewUrl,
    previewPath: manifest.previewPath,
    previewUpdatedAt: manifest.previewUpdatedAt || new Date(stat.mtimeMs).toISOString(),
    previewVersion: Number(manifest.previewVersion || 1),
    previewDuration: Number(cached?.meta?.duration || 0),
    previewHasCustomAudio: Boolean(manifest.previewHasCustomAudio),
    previewWaveform: cached?.waveform || null,
    timeMap: normalizeTimeMap(manifest.timeMap),
    alignmentValid: manifest.alignmentValid !== false,
    alignmentReason: String(manifest.alignmentReason || ''),
    previewBaseline: manifest.previewBaseline || null,
  };
}

export function loadRecentList() {
  if (!fs.existsSync(RECENT_PATH)) return [];
  try {
    const parsed = JSON.parse(fs.readFileSync(RECENT_PATH, 'utf8'));
    return Array.isArray(parsed) ? parsed : [];
  } catch {
    return [];
  }
}

export function touchRecent(filePath, edl = null) {
  const resolved = path.resolve(filePath);
  const list = loadRecentList().filter((item) => item && item.path !== resolved);
  list.unshift({
    path: resolved,
    name: path.basename(resolved),
    updatedAt: new Date().toISOString(),
    markersCount: Array.isArray(edl?.markers) ? edl.markers.length : 0,
    annotationsCount: Array.isArray(edl?.annotations) ? edl.annotations.length : 0,
    splitsCount: Array.isArray(edl?.splits) ? edl.splits.length : 0,
  });
  fs.writeFileSync(RECENT_PATH, JSON.stringify(list.slice(0, 20), null, 2), 'utf8');
}

// -----------------------------------------------------------------------------
// Python Engine Runner & Active Chat Injection
// -----------------------------------------------------------------------------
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

export function resolvePythonCommand() {
  if (_cachedPythonCmd) return _cachedPythonCmd;

  const envPy = (process.env.VIDEO_STUDIO_PYTHON || process.env.BACKOFFICE_PYTHON || '').trim();
  if (envPy) {
    const looksLikePath = envPy.includes('\\') || envPy.includes('/');
    if (process.platform !== 'win32' || !looksLikePath || isRealWindowsPython(envPy)) {
      _cachedPythonCmd = { bin: envPy, prefix: [] };
      return _cachedPythonCmd;
    }
  }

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

  _cachedPythonCmd = { bin: 'python3', prefix: [] };
  return _cachedPythonCmd;
}

export function runEngine(action, payload = {}, timeoutMs = 45000) {
  return new Promise((resolve) => {
    const { bin, prefix } = resolvePythonCommand();
    const args = [...prefix, '-u', ENGINE_PY_PATH, action, '--stdin'];
    const env = {
      ...process.env,
      PYTHONUTF8: '1',
      PYTHONIOENCODING: 'utf-8',
    };

    let settled = false;
    const finish = (obj) => {
      if (!settled) {
        settled = true;
        resolve(obj);
      }
    };

    let child;
    try {
      child = spawn(bin, args, {
        stdio: ['pipe', 'pipe', 'pipe'],
        windowsHide: true,
        env,
      });
    } catch (err) {
      return finish({ ok: false, error: `Impossibile avviare video_studio_engine.py: ${err.message}` });
    }

    let stdout = '';
    let stderr = '';
    const timer = setTimeout(() => {
      try {
        child.kill('SIGKILL');
      } catch {
        // ignore
      }
      finish({ ok: false, error: 'Operazione interrotta per superamento del tempo limite.' });
    }, timeoutMs);

    child.stdout.on('data', (chunk) => {
      stdout += chunk.toString('utf8');
    });
    child.stderr.on('data', (chunk) => {
      stderr += chunk.toString('utf8');
    });

    child.on('error', (err) => {
      clearTimeout(timer);
      logErr(`Engine spawn error (${action}):`, err.message);
      finish({ ok: false, error: 'Motore video locale non disponibile.' });
    });

    child.on('close', (code) => {
      clearTimeout(timer);
      if (stderr.trim()) {
        logErr(`Engine stderr (${action}):`, stderr.trim().slice(0, 400));
      }
      const trimmed = stdout.trim();
      if (!trimmed) {
        return finish({
          ok: false,
          error: code === 0 ? 'Risposta vuota dal motore video.' : 'Errore durante elaborazione media.',
        });
      }
      try {
        return finish(JSON.parse(trimmed));
      } catch {
        const lines = trimmed.split(/\r?\n/).filter(Boolean);
        for (let i = lines.length - 1; i >= 0; i -= 1) {
          try {
            return finish(JSON.parse(lines[i]));
          } catch {
            // continue
          }
        }
        return finish({ ok: false, error: 'Formato risposta non valido dal motore video.' });
      }
    });

    try {
      child.stdin.write(JSON.stringify(payload || {}));
      child.stdin.end();
    } catch {
      // ignore
    }
  });
}

/**
 * Inietta testo nel composer della chat attiva tramite `tools/inject_chat_path.py`.
 */
export function injectTextToActiveChat(text, timeoutMs = 10000) {
  return new Promise((resolve) => {
    const cleanText = String(text || '');
    if (!cleanText.trim()) {
      return resolve({ ok: false, mode: 'empty', error: 'Nessun testo da inserire.' });
    }
    if (!fs.existsSync(INJECT_CHAT_PY_PATH)) {
      return resolve({
        ok: false,
        mode: 'missing_script',
        error: 'Utility di inserimento rapido in chat non disponibile.',
      });
    }

    const { bin, prefix } = resolvePythonCommand();
    const args = [...prefix, '-u', INJECT_CHAT_PY_PATH, '--text-stdin', '--autostart', '--json'];
    const env = {
      ...process.env,
      PYTHONUTF8: '1',
      PYTHONIOENCODING: 'utf-8',
    };

    let settled = false;
    const finish = (obj) => {
      if (!settled) {
        settled = true;
        resolve(obj);
      }
    };

    let child;
    try {
      child = spawn(bin, args, {
        stdio: ['pipe', 'pipe', 'pipe'],
        windowsHide: true,
        env,
      });
    } catch (err) {
      return finish({ ok: false, mode: 'spawn_error', error: err.message });
    }

    let stdout = '';
    let stderr = '';
    const timer = setTimeout(() => {
      try {
        child.kill('SIGKILL');
      } catch {
        // ignore
      }
      finish({ ok: false, mode: 'timeout', error: 'Timeout inserimento nella chat attiva.' });
    }, timeoutMs);

    child.stdout.on('data', (chunk) => {
      stdout += chunk.toString('utf8');
    });
    child.stderr.on('data', (chunk) => {
      stderr += chunk.toString('utf8');
    });

    child.on('error', (err) => {
      clearTimeout(timer);
      finish({ ok: false, mode: 'spawn_error', error: err.message });
    });

    child.on('close', (code) => {
      clearTimeout(timer);
      const trimmed = stdout.trim();
      if (trimmed) {
        try {
          const parsed = JSON.parse(trimmed);
          return finish({
            ok: Boolean(parsed?.ok && code === 0),
            mode: parsed?.mode || (code === 0 ? 'injected' : 'daemon_offline'),
            error: parsed?.error || (code !== 0 ? 'Daemon Back-Office non attivo.' : ''),
          });
        } catch {
          // fallback below
        }
      }
      finish({
        ok: code === 0,
        mode: code === 0 ? 'injected' : 'daemon_offline',
        error: code === 0 ? '' : (stderr.trim().slice(0, 200) || 'Daemon Back-Office non attivo.'),
      });
    });

    try {
      child.stdin.write(cleanText, 'utf8');
      child.stdin.end();
    } catch {
      // ignore
    }
  });
}

// -----------------------------------------------------------------------------
// Antigravity ConversationService Helpers (Global View -> New Chat in Back-Office)
// -----------------------------------------------------------------------------
function isExcludedServiceProject(id, name) {
  const cleanId = String(id || '').trim().toLowerCase();
  const cleanName = String(name || '').trim().toLowerCase();
  if (!cleanId || cleanId === 'default-cli-project') return true;
  if (cleanName.includes('centro notifiche')) return true;
  if (cleanName.includes('/')) return true;
  return false;
}

export function resolveBackOfficeProject() {
  const engineNorm = normalizePathForCompare(ENGINE_ROOT);
  const projectsDir = path.join(os.homedir(), '.gemini', 'config', 'projects');
  let best = null;
  let envProjectMatch = null;
  const envProjId = String(process.env.ANTIGRAVITY_PROJECT_ID || '').trim();

  if (fs.existsSync(projectsDir)) {
    let entries = [];
    try {
      entries = fs.readdirSync(projectsDir).filter((f) => f.endsWith('.json'));
    } catch {
      entries = [];
    }
    for (const file of entries) {
      try {
        const raw = fs.readFileSync(path.join(projectsDir, file), 'utf8');
        const data = JSON.parse(raw);
        if (!data || typeof data !== 'object') continue;
        const projId = String(data.id || path.parse(file).name).trim();
        const projName = String(data.name || '').trim();
        if (isExcludedServiceProject(projId, projName)) continue;

        const resources = Array.isArray(data?.projectResources?.resources)
          ? data.projectResources.resources
          : [];
        const uris = resources
          .map((r) => r?.gitFolder?.folderUri || r?.folderUri || '')
          .filter(Boolean)
          .map(normalizePathForCompare);

        let score = 0;
        if (uris.some((u) => u === engineNorm || u.endsWith('/back-office-agents-suite'))) {
          score = 100;
        } else if (projName.toLowerCase().includes('back-office')) {
          score = 50;
        }

        if (envProjId && projId === envProjId) {
          envProjectMatch = { projectId: projId, projectName: projName || 'Back-Office', score };
        }

        if (score > 0 && (!best || score > best.score)) {
          best = { score, projectId: projId, projectName: projName || 'Back-Office' };
        }
      } catch {
        // ignore invalid json
      }
    }
  }

  if (envProjectMatch && envProjectMatch.score >= 100) {
    return { projectId: envProjectMatch.projectId, projectName: envProjectMatch.projectName };
  }
  if (best) {
    return { projectId: best.projectId, projectName: best.projectName };
  }
  if (envProjectMatch) {
    return { projectId: envProjectMatch.projectId, projectName: envProjectMatch.projectName };
  }
  if (envProjId && !isExcludedServiceProject(envProjId, '')) {
    return { projectId: envProjId, projectName: 'Back-Office' };
  }
  return { projectId: '', projectName: 'Back-Office' };
}

export function createAntigravityConversation({
  title = 'Video & Audio Studio',
  prompt = '',
  model = 'flash',
  tags = ['video-studio'],
} = {}) {
  return new Promise((resolve) => {
    const cleanPrompt = String(prompt || '').trim();
    if (!cleanPrompt) {
      return resolve({ ok: false, error: 'Prompt vuoto.' });
    }
    const addr = String(process.env.ANTIGRAVITY_LS_ADDRESS || '').trim();
    const csrf = String(process.env.ANTIGRAVITY_CSRF_TOKEN || '').trim();
    if (!addr || !csrf) {
      return resolve({
        ok: false,
        code: 'NO_LS_ENV',
        error: 'Runtime Antigravity non esposto al plugin (ANTIGRAVITY_LS_ADDRESS/CSRF assenti).',
      });
    }

    const project = resolveBackOfficeProject();
    const bodyObj = {
      ...(project.projectId ? { projectId: project.projectId } : {}),
      title: String(title || 'Video & Audio Studio').trim(),
      model: String(model || 'flash').trim(),
      tags: Array.isArray(tags) && tags.length > 0 ? tags : ['video-studio'],
      prompt: [{ text: cleanPrompt }],
    };
    const payloadStr = JSON.stringify(bodyObj);

    let urlObj;
    try {
      urlObj = new URL(`http://${addr}/product.v1.ConversationService/CreateConversation`);
    } catch {
      return resolve({ ok: false, error: `Indirizzo Language Server non valido: ${addr}` });
    }

    let settled = false;
    const finish = (obj) => {
      if (!settled) {
        settled = true;
        resolve(obj);
      }
    };

    const req = http.request(
      {
        hostname: urlObj.hostname,
        port: urlObj.port ? Number(urlObj.port) : 80,
        path: urlObj.pathname,
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          'Content-Length': Buffer.byteLength(payloadStr, 'utf8'),
          'Connect-Protocol-Version': '1',
          'x-antigravity-csrf-token': csrf,
        },
        timeout: 10000,
      },
      (res) => {
        let raw = '';
        res.setEncoding('utf8');
        res.on('data', (chunk) => {
          raw += chunk;
        });
        res.on('end', () => {
          if (res.statusCode && res.statusCode >= 400) {
            return finish({
              ok: false,
              error: `Errore HTTP ${res.statusCode}: ${raw.slice(0, 200)}`,
            });
          }
          let parsed = {};
          try {
            parsed = raw ? JSON.parse(raw) : {};
          } catch {
            parsed = {};
          }
          const conversationId = String(
            parsed?.conversation?.id || parsed?.conversationId || parsed?.id || ''
          ).trim();
          finish({
            ok: true,
            conversationId,
            title: bodyObj.title,
            projectId: project.projectId,
            projectName: project.projectName || 'Back-Office',
          });
        });
      }
    );

    req.on('timeout', () => {
      try {
        req.destroy();
      } catch {
        // ignore
      }
      finish({ ok: false, error: 'Timeout creazione conversazione su Antigravity (10s).' });
    });

    req.on('error', (err) => {
      finish({ ok: false, error: `Errore connessione Antigravity: ${err.message}` });
    });

    req.write(payloadStr);
    req.end();
  });
}

// -----------------------------------------------------------------------------
// Tool Definitions (vs_open_studio exposed as `global` only; sidecar handles aux_pane)
// -----------------------------------------------------------------------------
export const TOOLS = [
  {
    name: 'vs_open_studio',
    description:
      'Apre Video & Audio Studio con timeline frame-accurate, forma d onda, trim In/Out, taglio e rimozione spezzoni con anteprima giunzione, crop visivo, marker testuali e annotazioni grafiche su fotogramma.',
    inputSchema: {
      type: 'object',
      additionalProperties: false,
      properties: {
        path: {
          type: 'string',
          description: 'Percorso assoluto opzionale di un file video o audio da aprire subito.',
        },
        mode: {
          type: 'string',
          enum: ['cut', 'annotate', 'crop'],
          description: 'Modalita iniziale opzionale (default: cut).',
        },
      },
    },
    _meta: {
      ui: {
        resourceUri: RESOURCE_URI,
        visibility: ['model', 'app'],
      },
      'ui/resourceUri': RESOURCE_URI,
      'com.google.antigravity/ui': {
        entrypoints: [
          { type: 'global', title: 'Video & Audio Studio' },
        ],
      },
    },
  },
  {
    name: 'vs_get_project',
    description:
      'Legge il progetto EDL corrente o piu recente di Video & Audio Studio (spezzoni mantenuti/eliminati al millisecondo, marker testuali, annotazioni grafiche con coordinate px/normalizzate, crop, linea specchio ed eventuali PNG annotati).',
    inputSchema: {
      type: 'object',
      additionalProperties: false,
      properties: {
        path: {
          type: 'string',
          description: 'Percorso assoluto del file media (opzionale: se omesso restituisce il progetto modificato piu di recente).',
        },
      },
    },
  },
  {
    name: 'vs_save_project_artifacts',
    description:
      'Salva in modo atomico e persistente gli artefatti di progetto (render_recipe.py con backup .prev.py, project_manifest.json con previewPath/outputPaths/timeMap/alignmentValid, indice inverso output_index.json ed eventuale EDL + baseline lastSent).',
    inputSchema: {
      type: 'object',
      additionalProperties: false,
      required: ['source_path'],
      properties: {
        source_path: {
          type: 'string',
          description: 'Percorso assoluto del file sorgente pulito.',
        },
        recipe_code: {
          type: 'string',
          description: 'Codice Python completo da salvare in render_recipe.py (backup automatico in render_recipe.prev.py).',
        },
        recipe_from_path: {
          type: 'string',
          description: 'Alternativa a recipe_code: copia uno script .py esistente in render_recipe.py.',
        },
        manifest_patch: {
          type: 'object',
          description: 'Campi da aggiornare in project_manifest.json (previewPath, outputPaths, latestOutputPath, replaceOutputs, timeMap [{ src: [s0, s1], out: [o0, o1] }], alignmentValid, alignmentReason, previewHasCustomAudio, coverPaths, audioAssets, brandId, masterCleanPath).',
        },
        edl: {
          type: 'object',
          description: 'EDL aggiornato opzionale da salvare in project.edl.json.',
        },
        edl_patch: {
          type: 'object',
          description:
            'Patch incrementale veloce su project.edl.json (senza riscrivere tutto l EDL): { inSec?: number, outSec?: number, update_annotations?: [{ id, textToInsert?, agentNote?, label?, timeSec?, startSec?, endSec?, color?, strokeWidth?, x?, y?, w?, h? }], update_markers?: [{ id, text?, title?, category?, timeSec? }], notes?: string }. Sincronizza automaticamente shapes[0], aggiorna updatedAt e ricarica l editor in tempo reale.',
        },
        update_last_sent: {
          type: 'boolean',
          description: 'Se true aggiorna anche la baseline lastSent in project.edl.json.',
        },
      },
    },
  },
  {
    name: 'vs_app_get_edl',
    description: 'Legge rapidamente l EDL salvato su disco per sincronizzare modifiche fatte dall Agente.',
    inputSchema: {
      type: 'object',
      additionalProperties: false,
      required: ['path'],
      properties: {
        path: { type: 'string' },
      },
    },
    _meta: { ui: { visibility: ['app'] } },
  },
  {
    name: 'vs_app_load_media',
    description: 'Carica un file video/audio, estrae metadati e forma d onda e registra lo streaming locale.',
    inputSchema: {
      type: 'object',
      additionalProperties: false,
      required: ['path'],
      properties: {
        path: { type: 'string' },
      },
    },
    _meta: { ui: { visibility: ['app'] } },
  },
  {
    name: 'vs_app_list_recent',
    description: 'Elenca progetti recenti e file video/audio disponibili in una cartella locale.',
    inputSchema: {
      type: 'object',
      additionalProperties: false,
      properties: {
        dir: { type: 'string' },
        query: { type: 'string' },
      },
    },
    _meta: { ui: { visibility: ['app'] } },
  },
  {
    name: 'vs_app_save_project',
    description: 'Salva lo stato EDL del progetto corrente su disco.',
    inputSchema: {
      type: 'object',
      additionalProperties: false,
      required: ['path', 'edl'],
      properties: {
        path: { type: 'string' },
        edl: { type: 'object' },
      },
    },
    _meta: { ui: { visibility: ['app'] } },
  },
  {
    name: 'vs_app_extract_frame',
    description: 'Estrae un istantanea PNG esatta al timestamp corrente (con opzionale copia annotata).',
    inputSchema: {
      type: 'object',
      additionalProperties: false,
      required: ['path', 'time_sec'],
      properties: {
        path: { type: 'string' },
        time_sec: { type: 'number' },
        out_dir: { type: 'string' },
        annotations: { type: 'array' },
      },
    },
    _meta: { ui: { visibility: ['app'] } },
  },
  {
    name: 'vs_app_export_edl_for_agent',
    description: 'Genera il bundle EDL JSON + eventuali fotogrammi PNG annotati pronti per l agente (supporta export selettivo PNG).',
    inputSchema: {
      type: 'object',
      additionalProperties: false,
      required: ['path', 'edl'],
      properties: {
        path: { type: 'string' },
        edl: { type: 'object' },
        changed_annotation_ids: {
          type: 'array',
          items: { type: 'string' },
        },
        force_full: { type: 'boolean' },
        diff: { type: 'object' },
      },
    },
    _meta: { ui: { visibility: ['app'] } },
  },
  {
    name: 'vs_app_export_media',
    description: 'Esporta direttamente il file tagliato/ricucito in modo non distruttivo tramite FFmpeg.',
    inputSchema: {
      type: 'object',
      additionalProperties: false,
      required: ['path', 'edl'],
      properties: {
        path: { type: 'string' },
        edl: { type: 'object' },
        mode: { type: 'string', enum: ['accurate', 'lossless'] },
        quality: { type: 'string', enum: ['standard', 'master'] },
        audio_xfade_ms: { type: 'number' },
        apply_crop: { type: 'boolean' },
      },
    },
    _meta: { ui: { visibility: ['app'] } },
  },
  {
    name: 'vs_app_start_agent_chat',
    description: 'Avvia una nuova conversazione nel progetto Back-Office con il prompt del progetto video/audio.',
    inputSchema: {
      type: 'object',
      additionalProperties: false,
      required: ['prompt'],
      properties: {
        prompt: { type: 'string' },
        title: { type: 'string' },
        model: { type: 'string' },
      },
    },
    _meta: { ui: { visibility: ['app'] } },
  },
  {
    name: 'vs_app_pick_path',
    description: 'Apre la finestra nativa di sistema per selezionare un file media o una cartella locale.',
    inputSchema: {
      type: 'object',
      additionalProperties: false,
      properties: {
        kind: { type: 'string', enum: ['file', 'folder'] },
        initial_dir: { type: 'string' },
      },
    },
    _meta: { ui: { visibility: ['app'] } },
  },
];

// -----------------------------------------------------------------------------
// Tool Handlers
// -----------------------------------------------------------------------------
async function loadMediaInternal(filePath, mediaCtx) {
  const resolvedInfo = resolveCanonicalSourcePath(filePath);
  const canonicalPath = resolvedInfo.sourcePath || filePath;
  const probeRes = await runEngine(
    'probe_and_waveform',
    { path: canonicalPath, proxy_dir: PROXIES_DIR, max_peaks: 5000 },
    90000
  );
  if (!probeRes.ok) {
    return probeRes;
  }
  const meta = probeRes.meta;
  const mediaUrl = mediaCtx.registerMediaFile(meta.playbackPath || meta.sourcePath);
  const saved = loadSavedProject(meta.sourcePath);
  const manifest = loadProjectManifest(meta.sourcePath);
  const preview = await buildPreviewPayload(meta.sourcePath, mediaCtx);
  const rPath = projectRecipePath(meta.sourcePath);
  touchRecent(meta.sourcePath, saved?.edl || null);
  return {
    ok: true,
    meta,
    waveform: probeRes.waveform,
    mediaUrl,
    edl: saved?.edl || null,
    lastSent: saved?.lastSent || null,
    edlUpdatedAt: saved?.updatedAt || null,
    projectFile: projectFilePath(meta.sourcePath),
    manifest,
    preview,
    recipePath: fs.existsSync(rPath) ? rPath : '',
    resolvedFromOutput: resolvedInfo.resolvedFromOutput,
    requestedOutputPath: resolvedInfo.requestedOutputPath,
  };
}

export async function handleToolCall(name, rawArgs, mediaCtx) {
  const args = rawArgs && typeof rawArgs === 'object' ? rawArgs : {};

  if (name === 'vs_open_studio') {
    const reqPath = typeof args.path === 'string' ? args.path.trim() : '';
    const initialMode = typeof args.mode === 'string' ? args.mode : 'cut';
    if (reqPath) {
      const loaded = await loadMediaInternal(reqPath, mediaCtx);
      if (!loaded.ok) {
        const recent = loadRecentList();
        const listed = await runEngine('list_media_files', {}, 15000);
        const structured = {
          viewMode: 'picker',
          initialMode,
          error: loaded.error || 'Impossibile caricare il file richiesto.',
          recent,
          files: listed.ok ? listed.files : [],
          currentDir: listed.ok ? listed.currentDir : '',
        };
        return {
          isError: false,
          content: [{ type: 'text', text: `Video & Audio Studio aperto (errore caricamento: ${structured.error}).` }],
          structuredContent: structured,
        };
      }
      const structured = {
        viewMode: 'studio',
        initialMode,
        ...loaded,
      };
      const resolvedNote = loaded.resolvedFromOutput
        ? ` (risolto automaticamente al sorgente pulito dal file finale)`
        : '';
      return {
        isError: false,
        content: [
          {
            type: 'text',
            text: `Video & Audio Studio aperto su "${loaded.meta.fileName}" (${loaded.meta.mediaType}, ${loaded.meta.duration}s)${resolvedNote}.`,
          },
        ],
        structuredContent: structured,
      };
    }

    const recent = loadRecentList();
    const listed = await runEngine('list_media_files', {}, 15000);
    const structured = {
      viewMode: 'picker',
      initialMode,
      recent,
      files: listed.ok ? listed.files : [],
      currentDir: listed.ok ? listed.currentDir : '',
    };
    return {
      isError: false,
      content: [
        {
          type: 'text',
          text: `Video & Audio Studio aperto: ${recent.length} progetti recenti, ${structured.files.length} file media trovati.`,
        },
      ],
      structuredContent: structured,
    };
  }

  if (name === 'vs_get_project') {
    let targetPath = typeof args.path === 'string' ? args.path.trim() : '';
    if (!targetPath) {
      const recent = loadRecentList();
      if (recent.length > 0) targetPath = recent[0].path;
    }
    if (!targetPath) {
      return {
        isError: false,
        content: [{ type: 'text', text: 'Nessun progetto Video & Audio Studio salvato al momento.' }],
        structuredContent: { ok: false, error: 'Nessun progetto salvato.' },
      };
    }
    const resolvedInfo = resolveCanonicalSourcePath(targetPath);
    const canonicalPath = resolvedInfo.sourcePath || targetPath;
    const saved = loadSavedProject(canonicalPath);
    const manifest = loadProjectManifest(canonicalPath);
    const rPath = projectRecipePath(canonicalPath);
    const recipePath = fs.existsSync(rPath) ? rPath : '';
    if (!saved && !manifest) {
      return {
        isError: false,
        content: [{ type: 'text', text: `Nessun progetto salvato trovato per: ${targetPath}` }],
        structuredContent: { ok: false, error: 'Progetto non trovato.', path: targetPath },
      };
    }
    const effectiveSource = saved?.sourcePath || manifest?.sourcePath || canonicalPath;
    const exportDir = path.join(EXPORTS_DIR, hashPath(effectiveSource));
    const edlBundlePath = path.join(exportDir, `${path.parse(effectiveSource).name}_edl.json`);
    let exportedBundle = null;
    if (fs.existsSync(edlBundlePath)) {
      try {
        exportedBundle = JSON.parse(fs.readFileSync(edlBundlePath, 'utf8'));
      } catch {
        exportedBundle = null;
      }
    }
    const result = {
      ok: true,
      sourcePath: effectiveSource,
      fileName: saved?.fileName || path.basename(effectiveSource),
      updatedAt: saved?.updatedAt || manifest?.updatedAt || null,
      resolvedFromOutput: resolvedInfo.resolvedFromOutput,
      requestedOutputPath: resolvedInfo.requestedOutputPath,
      edl: saved?.edl || null,
      lastSent: saved?.lastSent || null,
      manifest,
      recipePath,
      exportedBundlePath: exportedBundle ? edlBundlePath : '',
      exportedBundle,
    };
    return {
      isError: false,
      content: [{ type: 'text', text: JSON.stringify(result, null, 2) }],
      structuredContent: result,
    };
  }

  if (name === 'vs_save_project_artifacts') {
    try {
      const rawSrc = String(args.source_path || '').trim();
      if (!rawSrc) {
        return {
          isError: true,
          content: [{ type: 'text', text: 'source_path obbligatorio.' }],
          structuredContent: { ok: false, error: 'source_path obbligatorio.' },
        };
      }
      const { sourcePath } = resolveCanonicalSourcePath(rawSrc);
      const dir = projectDirPath(sourcePath);
      fs.mkdirSync(dir, { recursive: true });

      let savedRecipePath = '';
      const rPath = projectRecipePath(sourcePath);
      const rPrevPath = projectRecipePrevPath(sourcePath);
      if (typeof args.recipe_code === 'string' && args.recipe_code.length > 0) {
        if (fs.existsSync(rPath)) {
          fs.copyFileSync(rPath, rPrevPath);
        }
        fs.writeFileSync(rPath, args.recipe_code, 'utf8');
        savedRecipePath = rPath;
      } else if (typeof args.recipe_from_path === 'string' && args.recipe_from_path.trim()) {
        const srcRecipe = path.resolve(args.recipe_from_path.trim());
        if (!fs.existsSync(srcRecipe)) {
          return {
            isError: true,
            content: [{ type: 'text', text: `recipe_from_path non trovato: ${srcRecipe}` }],
            structuredContent: { ok: false, error: `recipe_from_path non trovato: ${srcRecipe}` },
          };
        }
        if (fs.existsSync(rPath) && normalizePathForCompare(srcRecipe) !== normalizePathForCompare(rPath)) {
          fs.copyFileSync(rPath, rPrevPath);
        }
        if (normalizePathForCompare(srcRecipe) !== normalizePathForCompare(rPath)) {
          fs.copyFileSync(srcRecipe, rPath);
        }
        savedRecipePath = rPath;
      } else if (fs.existsSync(rPath)) {
        savedRecipePath = rPath;
      }

      let patchedEdl = false;
      if (args.edl && typeof args.edl === 'object') {
        saveProjectData(sourcePath, args.edl, { updateLastSent: Boolean(args.update_last_sent) });
      } else if (args.edl_patch && typeof args.edl_patch === 'object') {
        const existing = loadSavedProject(sourcePath);
        if (existing?.edl && typeof existing.edl === 'object') {
          const nextEdl = JSON.parse(JSON.stringify(existing.edl));
          const ep = args.edl_patch;
          if (Array.isArray(ep.update_annotations) && Array.isArray(nextEdl.annotations)) {
            for (const upd of ep.update_annotations) {
              if (!upd || !upd.id) continue;
              const ann = nextEdl.annotations.find((a) => a && a.id === upd.id);
              if (!ann) continue;
              const { id: _id, ...fields } = upd;
              Object.assign(ann, fields);
              if (Array.isArray(ann.shapes) && ann.shapes.length > 0 && ann.shapes[0] && typeof ann.shapes[0] === 'object') {
                const syncKeys = ['x', 'y', 'w', 'h', 'x1', 'y1', 'x2', 'y2', 'color', 'strokeWidth'];
                for (const k of syncKeys) {
                  if (k in fields) ann.shapes[0][k] = fields[k];
                }
              }
              const isTb = ann.kind === 'textbox' || ann.shape === 'textbox';
              if (isTb && ('textToInsert' in fields || 'agentNote' in fields) && !('label' in fields)) {
                const t = String(ann.textToInsert || '').trim();
                const n = String(ann.agentNote || '').trim();
                ann.label = t && n ? `Testo: "${t}" | Nota AI: ${n}` : t ? `Testo: "${t}"` : n ? `Nota AI: ${n}` : '';
              }
              patchedEdl = true;
            }
          }
          if (Array.isArray(ep.update_markers) && Array.isArray(nextEdl.markers)) {
            for (const upd of ep.update_markers) {
              if (!upd || !upd.id) continue;
              const mk = nextEdl.markers.find((m) => m && m.id === upd.id);
              if (!mk) continue;
              const { id: _id, ...fields } = upd;
              Object.assign(mk, fields);
              patchedEdl = true;
            }
          }
          if (typeof ep.inSec === 'number' && Number.isFinite(ep.inSec) && ep.inSec >= 0) {
            nextEdl.inSec = ep.inSec;
            patchedEdl = true;
          }
          if (typeof ep.outSec === 'number' && Number.isFinite(ep.outSec) && ep.outSec >= 0) {
            nextEdl.outSec = ep.outSec;
            patchedEdl = true;
          }
          if (typeof ep.notes === 'string') {
            nextEdl.notes = ep.notes;
            patchedEdl = true;
          }
          if (patchedEdl || args.update_last_sent) {
            saveProjectData(sourcePath, nextEdl, { updateLastSent: Boolean(args.update_last_sent) });
          }
        }
      } else if (args.update_last_sent) {
        const existing = loadSavedProject(sourcePath);
        if (existing?.edl) {
          saveProjectData(sourcePath, existing.edl, { updateLastSent: true });
        }
      }

      const patch = args.manifest_patch && typeof args.manifest_patch === 'object' ? args.manifest_patch : {};
      const { manifestPath, manifest, indexedOutputs } = saveProjectManifest(sourcePath, {
        ...patch,
        ...(savedRecipePath ? { recipePath: savedRecipePath } : {}),
      });

      const res = {
        ok: true,
        projectHash: manifest.projectHash,
        projectDir: dir,
        manifestPath,
        recipePath: savedRecipePath,
        ...(patchedEdl ? { patchedEdl: true } : {}),
        manifest,
        indexedOutputs,
      };
      return {
        isError: false,
        content: [{ type: 'text', text: JSON.stringify(res, null, 2) }],
        structuredContent: res,
      };
    } catch (err) {
      const res = { ok: false, error: err?.message || String(err) };
      return {
        isError: true,
        content: [{ type: 'text', text: JSON.stringify(res) }],
        structuredContent: res,
      };
    }
  }

  if (name === 'vs_app_load_media') {
    const res = await loadMediaInternal(String(args.path || '').trim(), mediaCtx);
    return {
      isError: !res.ok,
      content: [{ type: 'text', text: JSON.stringify(res) }],
      structuredContent: res,
    };
  }

  if (name === 'vs_app_list_recent') {
    const recent = loadRecentList();
    const reqDir = typeof args.dir === 'string' ? args.dir.trim() : '';
    const listed = await runEngine(
      'list_media_files',
      { dir: reqDir, query: args.query || '' },
      15000
    );
    const res =
      reqDir && !listed.ok
        ? {
            ok: false,
            error: listed.error || `Cartella non trovata: ${reqDir}`,
            recent,
            files: [],
            currentDir: reqDir,
          }
        : {
            ok: true,
            recent,
            files: listed.ok ? listed.files : [],
            currentDir: listed.ok ? listed.currentDir : reqDir,
          };
    return {
      isError: false,
      content: [{ type: 'text', text: JSON.stringify(res) }],
      structuredContent: res,
    };
  }

  if (name === 'vs_app_get_edl') {
    try {
      const target = String(args.path || '');
      const saved = loadSavedProject(target);
      const manifest = loadProjectManifest(target);
      const preview = await buildPreviewPayload(target, mediaCtx);
      let effectiveUpdatedAt = saved?.updatedAt || null;
      try {
        const canonical = resolveCanonicalSourcePath(target).sourcePath;
        const pFile = projectFilePath(canonical);
        if (fs.existsSync(pFile)) {
          const mtimeMs = fs.statSync(pFile).mtimeMs;
          const savedMs = effectiveUpdatedAt ? Date.parse(effectiveUpdatedAt) : 0;
          if (!Number.isFinite(savedMs) || mtimeMs - savedMs > 2000) {
            effectiveUpdatedAt = new Date(mtimeMs).toISOString();
          }
        }
      } catch {
        // ignore stat errors
      }
      const res = {
        ok: true,
        updatedAt: effectiveUpdatedAt,
        edl: saved?.edl || null,
        lastSent: saved?.lastSent || null,
        manifest,
        preview,
      };
      return {
        isError: false,
        content: [{ type: 'text', text: JSON.stringify(res) }],
        structuredContent: res,
      };
    } catch (err) {
      const res = { ok: false, error: err.message };
      return {
        isError: true,
        content: [{ type: 'text', text: JSON.stringify(res) }],
        structuredContent: res,
      };
    }
  }

  if (name === 'vs_app_save_project') {
    try {
      const { projectFile, record } = saveProjectData(String(args.path || ''), args.edl || {});
      const res = { ok: true, projectFile, savedAt: record.updatedAt };
      return {
        isError: false,
        content: [{ type: 'text', text: JSON.stringify(res) }],
        structuredContent: res,
      };
    } catch (err) {
      const res = { ok: false, error: err.message };
      return {
        isError: true,
        content: [{ type: 'text', text: JSON.stringify(res) }],
        structuredContent: res,
      };
    }
  }

  if (name === 'vs_app_extract_frame') {
    const srcPath = String(args.path || '').trim();
    const timeSec = Number(args.time_sec || 0);
    const outDir = typeof args.out_dir === 'string' && args.out_dir.trim() ? args.out_dir.trim() : path.dirname(srcPath);
    const slug = `${String(Math.floor(timeSec / 60)).padStart(2, '0')}-${String(Math.floor(timeSec % 60)).padStart(2, '0')}-${String(Math.round((timeSec % 1) * 1000)).padStart(3, '0')}`;
    const stem = path.parse(srcPath).name;
    const outPath = path.join(outDir, `${stem}_frame_${slug}.png`);
    const annotations = Array.isArray(args.annotations) ? args.annotations : [];
    const annotatedOutPath = annotations.length > 0 ? path.join(outDir, `${stem}_frame_${slug}_annotated.png`) : '';

    const res = await runEngine(
      'extract_frame',
      {
        path: srcPath,
        time_sec: timeSec,
        out_path: outPath,
        annotations,
        annotated_out_path: annotatedOutPath,
      },
      30000
    );
    return {
      isError: !res.ok,
      content: [{ type: 'text', text: JSON.stringify(res) }],
      structuredContent: res,
    };
  }

  if (name === 'vs_app_export_edl_for_agent') {
    const srcPath = String(args.path || '').trim();
    const edl = args.edl || {};
    const forceFull = Boolean(args.force_full);
    const changedIds = Array.isArray(args.changed_annotation_ids) ? args.changed_annotation_ids : null;
    const { record } = saveProjectData(srcPath, edl, { updateLastSent: true });
    const exportDir = path.join(EXPORTS_DIR, hashPath(record.sourcePath));
    const res = await runEngine(
      'export_edl_bundle',
      {
        source_path: record.sourcePath,
        edl,
        out_dir: exportDir,
        ...(changedIds !== null ? { changed_annotation_ids: changedIds } : {}),
        force_full: forceFull,
      },
      60000
    );
    const rPath = projectRecipePath(record.sourcePath);
    const enriched = {
      ...res,
      lastSent: record.lastSent || null,
      recipePath: fs.existsSync(rPath) ? rPath : '',
    };
    return {
      isError: !res.ok,
      content: [{ type: 'text', text: JSON.stringify(enriched) }],
      structuredContent: enriched,
    };
  }

  if (name === 'vs_app_export_media') {
    const srcPath = String(args.path || '').trim();
    const edl = args.edl || {};
    saveProjectData(srcPath, edl);
    const res = await runEngine(
      'export_cut',
      {
        source_path: srcPath,
        edl,
        mode: args.mode || 'accurate',
        quality: args.quality || 'standard',
        audio_xfade_ms: args.audio_xfade_ms ?? 15,
        apply_crop: Boolean(args.apply_crop),
      },
      180000
    );
    return {
      isError: !res.ok,
      content: [{ type: 'text', text: JSON.stringify(res) }],
      structuredContent: res,
    };
  }

  if (name === 'vs_app_start_agent_chat') {
    const res = await createAntigravityConversation({
      title: typeof args.title === 'string' && args.title.trim() ? args.title.trim() : 'Video & Audio Studio',
      prompt: typeof args.prompt === 'string' ? args.prompt : '',
      model: typeof args.model === 'string' && args.model.trim() ? args.model.trim() : 'flash',
      tags: ['video-studio'],
    });
    return {
      isError: !res.ok,
      content: [{ type: 'text', text: JSON.stringify(res) }],
      structuredContent: res,
    };
  }

  if (name === 'vs_app_pick_path') {
    const kind = args.kind === 'folder' ? 'folder' : 'file';
    const initialDir = typeof args.initial_dir === 'string' ? args.initial_dir.trim() : '';
    const res = await runEngine('pick_path', { kind, initial_dir: initialDir }, 180000);
    return {
      isError: !res.ok,
      content: [{ type: 'text', text: JSON.stringify(res) }],
      structuredContent: res,
    };
  }

  return null;
}
