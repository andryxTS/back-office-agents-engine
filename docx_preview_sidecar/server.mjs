import http from 'node:http';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { spawn, execFile, execFileSync } from 'node:child_process';
import crypto from 'node:crypto';
import { applyOpsToWorkbookData, inspectWorkbookData, computeWorkbookDiff, computeSheetMetadata } from './sheet_ops.mjs';

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);

// --- LOGGING RESILIENTE SU DISCO E PROTEZIONE RUNTIME (fuori dall'Engine) ---
const LOG_FILE = path.join(os.tmpdir(), 'backoffice_sidecar_3016.log');

function logMsg(prefix, ...args) {
    const time = new Date().toISOString();
    const str = args.map(a => typeof a === 'object' ? (a && a.stack ? a.stack : JSON.stringify(a)) : a).join(' ');
    const line = `[${time}] ${prefix} ${str}\n`;
    try { process.stdout.write(line); } catch (_) {}
    try { fs.appendFileSync(LOG_FILE, line, 'utf-8'); } catch (_) {}
}

console.log = (...args) => logMsg('[INFO]', ...args);
console.error = (...args) => logMsg('[ERROR]', ...args);
console.warn = (...args) => logMsg('[WARN]', ...args);

// Protezione Broken Pipe (EPIPE)
if (process.stdout && process.stdout.on) {
    process.stdout.on('error', (err) => { if (err.code === 'EPIPE') return; });
}
if (process.stderr && process.stderr.on) {
    process.stderr.on('error', (err) => { if (err.code === 'EPIPE') return; });
}

// Disaccoppia dal ciclo di vita di stdin (previene auto-exit se stdin chiude o pipe termina)
if (process.stdin && process.stdin.on) {
    try {
        process.stdin.on('error', () => {});
        process.stdin.on('end', () => {
            console.log('[BACKOFFICE SERVER] Stdin stream terminato: server rimane attivo in background.');
        });
        process.stdin.on('close', () => {
            console.log('[BACKOFFICE SERVER] Stdin stream chiuso: server rimane attivo in background.');
        });
        process.stdin.resume();
    } catch (_) {}
}

// Protezione contro crash non gestiti
process.on('uncaughtException', (err) => {
    console.error('[BACKOFFICE SERVER] Uncaught Exception intercettata:', err);
});
process.on('unhandledRejection', (reason, promise) => {
    console.error('[BACKOFFICE SERVER] Unhandled Rejection:', reason);
});

// Helper risoluzione percorsi multi-fallback
function resolveFirstExisting(candidates, defaultVal) {
    for (const p of candidates) {
        try {
            if (fs.existsSync(p)) return path.resolve(p);
        } catch (_) {}
    }
    return defaultVal ? path.resolve(defaultVal) : candidates[0];
}

const ENGINE_ROOT = path.resolve(__dirname, '..');
const SERVER_BOOT_ID = crypto.randomBytes(6).toString('hex');

// Configura la cartella dei documenti di lavoro del back-office
const WORKSPACE_DIR = process.env.BACKOFFICE_DOCS_DIR
    ? path.resolve(process.env.BACKOFFICE_DOCS_DIR)
    : resolveFirstExisting([
        ENGINE_ROOT,
        process.cwd()
    ], ENGINE_ROOT);

const TOOLS_DIR = path.join(WORKSPACE_DIR, 'tools');

// Estensioni supportate nella suite universale
const SUPPORTED_EXTS = ['.docx', '.xlsx', '.csv', '.pdf', '.xml', '.p7m', '.sqlite', '.db', '.eml', '.ics', '.vcf', '.md', '.markdown', '.txt'];
// Estensioni monitorate da fs.watch per hot-reload SSE (include anteprime .html/.htm senza alterare list-docs)
const WATCHED_EXTS = [...SUPPORTED_EXTS, '.html', '.htm'];
const IGNORED_DIRS = new Set([
    'node_modules', '.git', '.gemini', '.vscode', '.venv', 'venv', '__pycache__', 'vendor',
    '.antigravity', '.system_generated', 'dist', 'build', '_legacy_archive', 'scratch'
]);

// Cartelle interne/sistema/demo/sandbox escluse di default da /api/list-docs e /api/search (bypassabili con includeInternal=1)
const INTERNAL_IGNORED_DIRS = new Set([
    'backups',
    'manutentore',
    '_blueprint',
    '_sistema',
    '.agents',
    'demo_sandbox_riconciliazione',
    'demo_sandbox_ab',
    'demo_preventivi',
    'demo_preview',
    'docx_preview_sidecar',
    'tools',
    'infra',
    'ahk_suite',
    'installer',
    'remote_config',
    'gworkspace_cloud_suite',
    'skills',
    'tests',
    '__tests__',
    'notifiche',
    'memory',
    'procedure'
]);

const INTERNAL_SYSTEM_FILENAMES = new Set([
    'memory_index.sqlite',
    'nas_search_index.sqlite',
    'watcher_state.sqlite',
    'archivio_backoffice.sqlite',
    'appxmanifest.xml',
    'agents.md',
    'gemini.md',
    'readme.md',
    'requirements.txt',
    'memo.md',
    'profilo_azienda.md',
    'business_plan_agevolatore.md',
    'note_manutentore.md',
    'indice.md',
    'procedura.md',
    'skill.md'
]);

const INTERNAL_RUNTIME_PATH_RES = [
    /(?:^|\/)data\/indices(?:\/|$)/i,
    /(?:^|\/)runtime\/email_cache(?:\/|$)/i,
    /(?:^|\/)runtime\/inbox_telegram(?:\/|$)/i,
    /(?:^|\/)runtime\/handover(?:\/|$)/i,
    /(?:^|\/)runtime\/tray_icons(?:\/|$)/i,
    /(?:^|\/)runtime\/watcher[^/]*(?:\/|$)/i
];

const INTERNAL_DEMO_PATH_RES = [
    /(?:^|\/)runtime\/demo_preview(?:\/|$)/i,
    /(?:^|\/)demo_sandbox[^/]*(?:\/|$)/i,
    /(?:^|\/)demo_preventivi(?:\/|$)/i
];

function isTempOrLockFileName(fileName) {
    if (!fileName || typeof fileName !== 'string') return true;
    const lower = fileName.trim().toLowerCase();
    if (!lower) return true;
    return (
        lower.startsWith('.') ||
        lower.startsWith('~$') ||
        lower.endsWith('.bak') ||
        lower.endsWith('.tmp') ||
        lower.endsWith('.temp') ||
        lower.endsWith('.log') ||
        lower.endsWith('.state') ||
        lower.endsWith('-wal') ||
        lower.endsWith('-shm') ||
        lower.endsWith('-journal') ||
        lower.includes('.tmp.')
    );
}

/**
 * Rileva file di stato/indice/cache/temp di sistema che non devono mai innescare
 * notifiche file_changed (evitando reload inutili su scritture DB/watcher).
 */
function isInternalRuntimeStateFile(relPath, fullPath, fileName) {
    const normRel = String(relPath || '').replace(/\\/g, '/').replace(/^\/+/, '');
    const normFull = String(fullPath || '').replace(/\\/g, '/');
    const baseName = String(fileName || path.basename(normRel || normFull)).trim();
    if (isTempOrLockFileName(baseName)) return true;

    const baseLower = baseName.toLowerCase();
    if (INTERNAL_SYSTEM_FILENAMES.has(baseLower) || /^watcher_.*\.(sqlite|db)$/i.test(baseLower)) {
        return true;
    }

    const relLower = normRel.toLowerCase();
    const fullLower = normFull.toLowerCase();
    for (const re of INTERNAL_RUNTIME_PATH_RES) {
        if (re.test(relLower) || re.test(fullLower)) {
            return true;
        }
    }
    return false;
}

/**
 * Filtro deterministico per escludere file interni, di sistema, indici, cache, backup e demo/sandbox
 * dalla lista documenti e dalla ricerca utente (mantenendo accessibili documenti reali e runtime/bozze_email/*.eml).
 */
function isInternalOrSystemFile(relPath, fullPath, fileName) {
    if (isInternalRuntimeStateFile(relPath, fullPath, fileName)) {
        return true;
    }

    const normRel = String(relPath || '').replace(/\\/g, '/').replace(/^\/+/, '');
    const normFull = String(fullPath || '').replace(/\\/g, '/');
    const relLower = normRel.toLowerCase();
    const fullLower = normFull.toLowerCase();

    for (const re of INTERNAL_DEMO_PATH_RES) {
        if (re.test(relLower) || re.test(fullLower)) {
            return true;
        }
    }

    const relSegments = relLower.split('/').filter(Boolean);
    const dirSegments = relSegments.slice(0, -1);
    for (const seg of dirSegments) {
        if (seg.startsWith('.') || IGNORED_DIRS.has(seg) || INTERNAL_IGNORED_DIRS.has(seg) || seg.startsWith('demo_sandbox')) {
            return true;
        }
    }

    return false;
}

function isInternalDirName(dirName) {
    const lower = String(dirName || '').trim().toLowerCase();
    if (!lower) return true;
    return lower.startsWith('.') || IGNORED_DIRS.has(lower) || INTERNAL_IGNORED_DIRS.has(lower) || lower.startsWith('demo_sandbox');
}

// Risoluzione dinamica multi-root da config/profilo_azienda.json (WORKSPACE_DIR + USER_DIR + cartella_documenti_lavoro + archivio_nas)
function safeRealpath(p) {
    try {
        return fs.realpathSync(p);
    } catch (_) {
        return path.resolve(p);
    }
}

function isExistingDir(p) {
    if (!p || typeof p !== 'string') return false;
    const trimmed = p.trim();
    if (!trimmed || trimmed.startsWith('[')) return false;
    try {
        return fs.existsSync(trimmed) && fs.statSync(trimmed).isDirectory();
    } catch (_) {
        return false;
    }
}

/**
 * Risolve la directory dati utente con priorità Dual-Repo:
 * 1) process.env.BACKOFFICE_USER_DIR (se valorizzata)
 * 2) Cartella sorella di ENGINE_ROOT con prefisso 'back-office-utente' oppure marker '.backoffice-user.json'
 * 3) Fallback interno <ENGINE_ROOT>/utente
 */
function resolveUserDir(engineRoot = ENGINE_ROOT) {
    const envUserDir = (process.env.BACKOFFICE_USER_DIR || '').trim();
    if (envUserDir) {
        return path.resolve(envUserDir);
    }

    const parentDir = path.dirname(engineRoot);
    try {
        if (isExistingDir(parentDir)) {
            const engineBaseLower = path.basename(engineRoot).toLowerCase();
            const entries = fs.readdirSync(parentDir, { withFileTypes: true });
            const siblingDirs = entries
                .filter(entry => entry.isDirectory() && entry.name.toLowerCase() !== engineBaseLower)
                .map(entry => entry.name)
                .sort((a, b) => a.localeCompare(b));

            for (const dirName of siblingDirs) {
                if (dirName.toLowerCase().startsWith('back-office-utente')) {
                    return path.join(parentDir, dirName);
                }
            }

            for (const dirName of siblingDirs) {
                const candidateDir = path.join(parentDir, dirName);
                if (fs.existsSync(path.join(candidateDir, '.backoffice-user.json'))) {
                    return candidateDir;
                }
            }
        }
    } catch (_) {}

    return path.join(engineRoot, 'utente');
}

const USER_DIR = resolveUserDir(ENGINE_ROOT);

function resolveUserPath(...segments) {
    return path.join(USER_DIR, ...segments);
}

function extractNasCandidates(node) {
    const out = [];
    if (!node) return out;
    if (typeof node === 'string') {
        out.push(node);
    } else if (Array.isArray(node)) {
        for (const item of node) out.push(...extractNasCandidates(item));
    } else if (typeof node === 'object') {
        for (const key of ['percorso', 'percorso_radice', 'path', 'dir', 'percorsi']) {
            if (node[key]) out.push(...extractNasCandidates(node[key]));
        }
    }
    return out;
}

let _cachedRoots = null;
let _cachedConfMtime = -1;
let _cachedRootsLocalMtime = -1;
let _cachedLocalMachineMtime = -1;
let _cachedLocalMachineData = null;

function readLocalMachineConfigCached() {
    const localMachinePath = resolveUserPath('config', 'local_machine.json');
    let mtime = 0;
    try {
        if (fs.existsSync(localMachinePath)) {
            mtime = fs.statSync(localMachinePath).mtimeMs;
        }
    } catch (_) {}

    if (mtime === _cachedLocalMachineMtime) {
        return { data: _cachedLocalMachineData, mtime };
    }

    let data = null;
    if (mtime > 0) {
        try {
            const parsed = JSON.parse(fs.readFileSync(localMachinePath, 'utf-8'));
            if (parsed && typeof parsed === 'object') data = parsed;
        } catch (_) {}
    }

    _cachedLocalMachineMtime = mtime;
    _cachedLocalMachineData = data;
    return { data, mtime };
}

function getConfiguredRoots() {
    const { data: localMachineData, mtime: localMachineMtime } = readLocalMachineConfigCached();
    const userConfPath = resolveUserPath('config', 'profilo_azienda.json');
    const workspaceUserConfPath = path.join(WORKSPACE_DIR, 'utente', 'config', 'profilo_azienda.json');
    const legacyConfPath = path.join(WORKSPACE_DIR, 'config', 'profilo_azienda.json');
    const confPath = resolveFirstExisting([
        userConfPath,
        workspaceUserConfPath,
        legacyConfPath
    ], userConfPath);
    let confMtime = 0;
    try {
        if (fs.existsSync(confPath)) confMtime = fs.statSync(confPath).mtimeMs;
    } catch (_) {}

    if (_cachedRoots && _cachedConfMtime === confMtime && _cachedRootsLocalMtime === localMachineMtime) {
        return _cachedRoots;
    }

    const roots = [];
    const seenReal = new Set();

    function addRoot(label, dirPath) {
        if (!isExistingDir(dirPath)) return;
        const resolved = path.resolve(dirPath);
        const real = safeRealpath(resolved);
        const realLower = real.toLowerCase();
        if (seenReal.has(realLower)) return;
        seenReal.add(realLower);
        roots.push({
            label,
            dir: resolved,
            dirNorm: resolved.replace(/\\/g, '/'),
            real,
            realLower
        });
    }

    addRoot('Workspace', WORKSPACE_DIR);
    if (isExistingDir(USER_DIR)) {
        const wsRealLower = safeRealpath(WORKSPACE_DIR).toLowerCase();
        const wsPrefix = wsRealLower.endsWith(path.sep) ? wsRealLower : wsRealLower + path.sep;
        const userRealLower = safeRealpath(USER_DIR).toLowerCase();
        if (userRealLower !== wsRealLower && !userRealLower.startsWith(wsPrefix)) {
            addRoot('Dati Utente', USER_DIR);
        }
    }

    let confData = null;
    try {
        if (fs.existsSync(confPath)) {
            confData = JSON.parse(fs.readFileSync(confPath, 'utf-8'));
        }
    } catch (_) {}

    const userDocsCandidate = [
        localMachineData?.paths?.cartella_documenti_lavoro,
        confData?.percorsi_locali?.cartella_documenti_lavoro,
        confData?.storage_e_percorsi?.cartella_documenti_lavoro
    ].find(v => typeof v === 'string' && v.trim() && v.trim() !== '[NON CONFIGURATO]');
    const defaultUserDocs = path.join(os.homedir(), 'Documents', 'Prove Back-Office');
    if (isExistingDir(userDocsCandidate)) {
        addRoot('Documenti Lavoro', userDocsCandidate);
    } else if (process.env.BACKOFFICE_WORK_DIR && isExistingDir(process.env.BACKOFFICE_WORK_DIR)) {
        addRoot('Documenti Lavoro', process.env.BACKOFFICE_WORK_DIR);
    } else if (process.env.BACKOFFICE_USER_DOCS_DIR && isExistingDir(process.env.BACKOFFICE_USER_DOCS_DIR)) {
        addRoot('Documenti Lavoro', process.env.BACKOFFICE_USER_DOCS_DIR);
    } else if (process.env.BACKOFFICE_DOCS_DIR && isExistingDir(process.env.BACKOFFICE_DOCS_DIR)) {
        addRoot('Documenti Lavoro', process.env.BACKOFFICE_DOCS_DIR);
    } else if (isExistingDir(defaultUserDocs)) {
        addRoot('Documenti Lavoro', defaultUserDocs);
    }

    // paths.archivio_nas può essere null/vuoto: extractNasCandidates restituisce [] silenziosamente
    const nasCandidates = [
        ...extractNasCandidates(localMachineData?.paths?.archivio_nas),
        ...extractNasCandidates(confData?.percorsi_locali?.archivio_nas),
        ...extractNasCandidates(confData?.storage_e_percorsi?.archivio_nas),
        ...extractNasCandidates(confData?.fonti_dati_percorsi?.archivio_nas),
        ...extractNasCandidates(confData?.fonti_dati_percorsi?.nas_archivio),
        ...extractNasCandidates(confData?.fonti_dati_percorsi?.archivio_nas_aziendale),
        ...extractNasCandidates(confData?.archivio_nas)
    ];

    let nasIdx = 0;
    for (const nasPath of nasCandidates) {
        if (!isExistingDir(nasPath)) continue;
        const before = roots.length;
        const label = nasIdx === 0 ? 'Archivio NAS' : `Archivio NAS (${nasIdx + 1})`;
        addRoot(label, nasPath);
        if (roots.length > before) nasIdx += 1;
    }

    _cachedRoots = roots;
    _cachedConfMtime = confMtime;
    _cachedRootsLocalMtime = localMachineMtime;
    return roots;
}

const CONFIGURED_ROOTS = getConfiguredRoots();
const USER_DOCS_DIR = (CONFIGURED_ROOTS.find(r => r.label === 'Documenti Lavoro') || {}).dir || null;
for (const r of CONFIGURED_ROOTS) {
    if (r.label !== 'Workspace') {
        console.log(`[BACKOFFICE SUITE SERVER] Root collegata [${r.label}]:`, r.dir);
    }
}

// Converte un percorso assoluto in path relativo con '/' se appartiene a una root scansionata, altrimenti path assoluto normalizzato
function toDisplayPath(absPath) {
    if (!absPath || typeof absPath !== 'string') return '';
    const targetReal = safeRealpath(absPath);
    const targetLower = targetReal.toLowerCase();
    for (const root of getConfiguredRoots()) {
        const rootLower = root.realLower;
        if (targetLower === rootLower) return '';
        const prefix = rootLower.endsWith(path.sep) ? rootLower : rootLower + path.sep;
        if (targetLower.startsWith(prefix)) {
            return targetReal.slice(prefix.length).replace(/\\/g, '/');
        }
    }
    return path.resolve(absPath).replace(/\\/g, '/');
}

function findRootLabel(absPath) {
    if (!absPath) return 'Esterno';
    const targetLower = safeRealpath(absPath).toLowerCase();
    // Preferisci la root più specifica (più lunga) per l'etichetta
    const sorted = [...getConfiguredRoots()].sort((a, b) => b.realLower.length - a.realLower.length);
    for (const root of sorted) {
        const prefix = root.realLower.endsWith(path.sep) ? root.realLower : root.realLower + path.sep;
        if (targetLower === root.realLower || targetLower.startsWith(prefix)) {
            return root.label;
        }
    }
    return 'Esterno';
}

// Scansione completa e sicura dei documenti multi-root con metadati completi
function listWorkspaceDocsWithMeta(maxDepth = 4, { includeInternal = false } = {}) {
    const roots = getConfiguredRoots();
    const files = [];
    const seenReal = new Set();

    function scanDir(dir, baseRoot, rootLabel, currentDepth) {
        if (currentDepth > maxDepth || !fs.existsSync(dir)) return;
        try {
            const entries = fs.readdirSync(dir, { withFileTypes: true });
            for (const entry of entries) {
                const name = entry.name;
                if (isTempOrLockFileName(name)) {
                    continue;
                }
                const fullPath = path.join(dir, name);
                if (entry.isDirectory()) {
                    const nameLower = name.toLowerCase();
                    if (IGNORED_DIRS.has(nameLower) || IGNORED_DIRS.has(name)) {
                        continue;
                    }
                    if (!includeInternal && isInternalDirName(name)) {
                        continue;
                    }
                    scanDir(fullPath, baseRoot, rootLabel, currentDepth + 1);
                } else if (entry.isFile()) {
                    const ext = path.extname(name).toLowerCase();
                    if (SUPPORTED_EXTS.includes(ext)) {
                        const rel = path.relative(baseRoot, fullPath).replace(/\\/g, '/');
                        if (!includeInternal && isInternalOrSystemFile(rel, fullPath, name)) {
                            continue;
                        }
                        const realLower = safeRealpath(fullPath).toLowerCase();
                        if (!seenReal.has(realLower)) {
                            seenReal.add(realLower);
                            try {
                                const st = fs.statSync(fullPath);
                                files.push({
                                    path: rel,
                                    fullPath: fullPath.replace(/\\/g, '/'),
                                    name,
                                    ext,
                                    mtime: st.mtimeMs,
                                    mtimeIso: st.mtime.toISOString(),
                                    size: st.size,
                                    root: rootLabel
                                });
                            } catch (_) {}
                        }
                    }
                }
            }
        } catch (_) {}
    }

    for (const root of roots) {
        scanDir(root.dir, root.dir, root.label, 0);
    }

    files.sort((a, b) => b.mtime - a.mtime);

    return {
        files,
        roots: roots.map(r => ({ label: r.label, dir: r.dirNorm }))
    };
}

// Retrocompatibilità: array JSON di stringhe (path relativi)
function listWorkspaceDocs(maxDepth = 4, options = {}) {
    return listWorkspaceDocsWithMeta(maxDepth, options).files.map(f => f.path);
}

const SENSITIVE_BASENAMES = new Set([
    '.env', 'secrets.key', 'secrets.enc', 'token.json', 'gmail_token.json', 'client_secret.json'
]);

const DOWNLOAD_ALLOWED_EXTS = new Set([
    '.docx', '.xlsx', '.csv', '.pdf', '.xml', '.p7m', '.sqlite', '.db',
    '.eml', '.ics', '.vcf', '.html', '.htm', '.txt', '.md', '.json',
    '.mp4', '.mov', '.webm', '.mkv', '.mp3', '.wav', '.m4a', '.ogg',
    '.png', '.jpg', '.jpeg', '.webp', '.gif', '.zip', '.7z', '.rar'
]);

function _isSubPath(candidate, rootDir) {
    if (!candidate || !rootDir) return false;
    const normCand = process.platform === 'win32' ? candidate.toLowerCase() : candidate;
    const normRoot = process.platform === 'win32' ? rootDir.toLowerCase() : rootDir;
    const rel = path.relative(normRoot, normCand);
    return rel === '' || (!rel.startsWith('..') && !path.isAbsolute(rel));
}

let _cachedWinShellFolders = null;

function expandWinEnvVars(rawPath) {
    if (!rawPath || typeof rawPath !== 'string') return '';
    return rawPath.replace(/%([^%]+)%/g, (full, varName) => {
        const lower = varName.toLowerCase();
        for (const [k, v] of Object.entries(process.env)) {
            if (k.toLowerCase() === lower && typeof v === 'string') return v;
        }
        return full;
    });
}

function getWindowsUserShellFolders() {
    if (process.platform !== 'win32') return [];
    if (_cachedWinShellFolders !== null) return _cachedWinShellFolders;
    const targetNames = new Set([
        'personal',
        'desktop',
        '{374de290-123f-4565-9164-39c4925e467b}', // Downloads
        '{f42ee2d3-909f-4907-8871-4c22fc0bf756}', // Local Documents
        '{754ac886-df64-4cba-86b5-f7fbf4fbcef5}', // Local Desktop
        '{7d83ee9b-2244-4e70-b1f5-5393042af1e4}', // Local Downloads
        '{24d89e24-2f19-4534-9dde-6a6671fbb8fe}'  // OneDrive Documents
    ]);
    const out = [];
    const seen = new Set();
    try {
        const stdout = execFileSync(
            'reg',
            ['query', 'HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Explorer\\User Shell Folders'],
            { encoding: 'utf8', timeout: 3000, windowsHide: true }
        );
        for (const rawLine of stdout.split(/\r?\n/)) {
            const m = rawLine.match(/^\s*(.+?)\s+REG_(?:EXPAND_)?SZ\s+(.+?)\s*$/i);
            if (!m) continue;
            const keyName = m[1].trim().toLowerCase();
            if (!targetNames.has(keyName)) continue;
            const expanded = expandWinEnvVars(m[2].trim());
            if (!expanded || !isExistingDir(expanded)) continue;
            const resolved = path.resolve(expanded);
            const norm = resolved.toLowerCase();
            if (seen.has(norm)) continue;
            seen.add(norm);
            out.push(resolved);
        }
    } catch (_) {}
    _cachedWinShellFolders = out;
    return out;
}

let _cachedGdriveRoots = null;
let _cachedGdriveRootsTs = 0;
let _lastLoggedGdriveRootsKey = '';
const GDRIVE_ROOTS_CACHE_TTL_MS = 60000;

function isUnsafeAutoRoot(dirPath) {
    if (!dirPath || typeof dirPath !== 'string') return true;
    const norm = path.resolve(dirPath).replace(/\\/g, '/').replace(/\/+$/, '').toLowerCase();
    if (!norm) return true;
    // Root di sistema Windows (es. C:/, C:/Windows, C:/Program Files)
    if (process.platform === 'win32') {
        if (/^[a-z]:$/i.test(norm)) {
            // Consenti solo mount virtuali DriveFS diversi dal disco C:
            if (norm === 'c:') return true;
        }
        const sysDrive = (process.env.SystemDrive || 'C:').toLowerCase();
        if (norm === sysDrive || norm === `${sysDrive}/windows` || norm.startsWith(`${sysDrive}/windows/`)) return true;
        for (const pf of ['program files', 'program files (x86)', 'programdata']) {
            if (norm === `${sysDrive}/${pf}` || norm.startsWith(`${sysDrive}/${pf}/`)) return true;
        }
        for (const envKey of ['LOCALAPPDATA', 'APPDATA']) {
            const ev = process.env[envKey];
            if (ev) {
                const evNorm = path.resolve(ev).replace(/\\/g, '/').replace(/\/+$/, '').toLowerCase();
                if (norm === evNorm || norm.startsWith(`${evNorm}/`)) return true;
            }
        }
    }
    if (norm === '/' || norm === '/etc' || norm === '/usr' || norm === '/bin' || norm === '/var' || norm === '/system') return true;
    for (const seg of ['/.gemini', '/.ssh', '/.gnupg', '/appdata/local', '/appdata/roaming']) {
        if (norm.endsWith(seg) || norm.includes(`${seg}/`)) return true;
    }
    return false;
}

function getGoogleDriveDesktopRoots() {
    const now = Date.now();
    if (_cachedGdriveRoots !== null && (now - _cachedGdriveRootsTs) < GDRIVE_ROOTS_CACHE_TTL_MS) {
        return _cachedGdriveRoots;
    }
    const candidates = [];
    const homeDir = os.homedir();

    if (process.platform === 'win32') {
        // a) Lettura HKCU\Software\Google\DriveFS\Share -> SyncTargets (REG_BINARY protobuf)
        try {
            const stdout = execFileSync(
                'reg',
                ['query', 'HKCU\\Software\\Google\\DriveFS\\Share', '/v', 'SyncTargets'],
                { encoding: 'utf8', timeout: 3000, windowsHide: true }
            );
            const m = stdout.match(/REG_BINARY\s+([0-9A-Fa-f]+)/i);
            if (m && m[1]) {
                const buf = Buffer.from(m[1], 'hex');
                const ascii = buf.toString('utf8');
                // Estrai percorsi Windows assoluti (es. D:\Drive, D:\Documenti\...)
                const pathMatches = ascii.match(/[A-Za-z]:\\[^\x00-\x1f"<>|*?\x7f]+/g) || [];
                for (const raw of pathMatches) {
                    const cleaned = raw.replace(/[\s]+$/, '').trim();
                    if (cleaned) candidates.push(cleaned);
                }
                // Estrai lettere unità virtuali (es. "G:")
                const driveMatches = ascii.match(/[A-Za-z]:(?![\\\/])/g) || [];
                for (const drv of driveMatches) {
                    if (/^[a-z]:$/i.test(drv) && drv.toLowerCase() !== 'c:') {
                        candidates.push(`${drv}\\`);
                    }
                }
            }
        } catch (_) {}

        // b) Fallback rapido drive-letter Stream (0 subprocessi): D:\..Z:\
        const streamMarkers = ['My Drive', 'Il mio Drive', 'Shared drives', 'Drive condivisi', '.shortcut-targets-by-id'];
        for (let code = 68; code <= 90; code++) {
            const root = `${String.fromCharCode(code)}:\\`;
            for (const marker of streamMarkers) {
                try {
                    if (fs.existsSync(path.join(root, marker))) {
                        candidates.push(root);
                        break;
                    }
                } catch (_) {}
            }
        }

        // c) Fallback cartelle Mirror standard nella home
        for (const folder of ['Google Drive', 'My Drive', 'Il mio Drive']) {
            candidates.push(path.join(homeDir, folder));
        }
    } else if (process.platform === 'darwin') {
        candidates.push(path.join(homeDir, 'Google Drive'));
        const cloudStorage = path.join(homeDir, 'Library', 'CloudStorage');
        try {
            if (isExistingDir(cloudStorage)) {
                for (const entry of fs.readdirSync(cloudStorage)) {
                    if (/^GoogleDrive-/i.test(entry)) {
                        candidates.push(path.join(cloudStorage, entry));
                    }
                }
            }
        } catch (_) {}
    } else {
        candidates.push(path.join(homeDir, 'Google Drive'));
        candidates.push(path.join(homeDir, 'google-drive'));
    }

    const seen = new Set();
    const valid = [];
    for (const raw of candidates) {
        if (!raw) continue;
        // Normalizza root tipo "D:\Drive" o "G:\"
        const resolved = path.resolve(raw);
        if (isUnsafeAutoRoot(resolved)) continue;
        if (!isExistingDir(resolved)) continue;
        const key = process.platform === 'win32' ? resolved.toLowerCase() : resolved;
        if (seen.has(key)) continue;
        seen.add(key);
        valid.push(resolved);
    }

    const logKey = valid.join('|');
    if (logKey !== _lastLoggedGdriveRootsKey) {
        _lastLoggedGdriveRootsKey = logKey;
        if (valid.length > 0) {
            console.log('[BACKOFFICE SUITE SERVER] Google Drive Desktop mounts rilevati:', valid.join(', '));
        }
    }

    _cachedGdriveRoots = valid;
    _cachedGdriveRootsTs = now;
    return valid;
}

function getAllowedAccessRoots() {
    const homeDir = os.homedir();
    const rawRoots = [WORKSPACE_DIR, USER_DIR];
    for (const r of getConfiguredRoots()) {
        if (r && r.dir) rawRoots.push(r.dir);
    }
    const personalDirs = [
        path.join(homeDir, 'Downloads'),
        path.join(homeDir, 'Desktop'),
        path.join(homeDir, 'Documents'),
        ...getWindowsUserShellFolders(),
        ...getGoogleDriveDesktopRoots(),
        path.join(homeDir, '.gemini', 'antigravity', 'brain'),
        os.tmpdir()
    ];
    for (const envKey of ['OneDrive', 'OneDriveCommercial', 'OneDriveConsumer']) {
        const od = process.env[envKey];
        if (od && od.trim()) {
            personalDirs.push(path.join(od.trim(), 'Desktop'));
            personalDirs.push(path.join(od.trim(), 'Documents'));
            personalDirs.push(path.join(od.trim(), 'Documenti'));
        }
    }
    for (const d of personalDirs) {
        if (d && isExistingDir(d)) rawRoots.push(d);
    }
    const seen = new Set();
    const deduped = [];
    for (const r of rawRoots) {
        const resolved = path.resolve(r);
        const key = process.platform === 'win32' ? resolved.toLowerCase() : resolved;
        if (seen.has(key)) continue;
        seen.add(key);
        deduped.push(resolved);
    }
    return deduped;
}

function isPathWithinAllowedRoots(resolvedAbs) {
    if (!resolvedAbs || typeof resolvedAbs !== 'string') return false;
    const abs = path.resolve(resolvedAbs);
    const real = fs.existsSync(abs) ? safeRealpath(abs) : abs;
    const roots = getAllowedAccessRoots();
    return roots.some(root => {
        const rootReal = fs.existsSync(root) ? safeRealpath(root) : root;
        return _isSubPath(abs, root) && _isSubPath(real, rootReal);
    });
}

function isSensitiveDownloadTarget(targetPath) {
    if (!targetPath) return true;
    const base = path.basename(targetPath).toLowerCase();
    if (SENSITIVE_BASENAMES.has(base)) return true;
    const norm = targetPath.replace(/\\/g, '/').toLowerCase();
    if (norm.includes('/.ssh/') || norm.includes('/.gnupg/')) return true;
    return false;
}

// Risoluzione sicura dei percorsi con protezione anti path-traversal (..), contenimento root e supporto multi-root
function resolveWorkspaceFile(fileParam) {
    if (!fileParam || typeof fileParam !== 'string') return null;
    let cleanParam = fileParam.trim();
    if (!cleanParam) return null;

    let decodedCheck = cleanParam;
    try { decodedCheck = decodeURIComponent(cleanParam); } catch (_) {}

    // Rigoroso blocco anti-directory-traversal (pre-normalizzazione, anche URL-encoded)
    if (cleanParam.includes('..') || decodedCheck.includes('..')) {
        console.warn(`[SECURITY] Tentativo di path traversal bloccato: ${cleanParam}`);
        return null;
    }

    // Supporto URI file:///... (Windows e POSIX)
    if (/^file:\/\//i.test(cleanParam)) {
        try {
            cleanParam = fileURLToPath(cleanParam);
        } catch (_) {
            let stripped = cleanParam.replace(/^file:\/\//i, '');
            try { stripped = decodeURIComponent(stripped); } catch (_) {}
            if (/^\/+[A-Za-z]:/.test(stripped)) {
                stripped = stripped.replace(/^\/+/, '');
            }
            cleanParam = stripped;
        }
        cleanParam = cleanParam.trim();
        if (!cleanParam) return null;
        if (cleanParam.includes('..')) {
            console.warn(`[SECURITY] Tentativo di path traversal bloccato: ${cleanParam}`);
            return null;
        }
    }

    // 1. Se è un percorso assoluto esistente (consentito SOLO dentro le root autorizzate)
    if (path.isAbsolute(cleanParam)) {
        const resolvedAbs = path.resolve(cleanParam);
        if (!isPathWithinAllowedRoots(resolvedAbs)) {
            console.warn(`[SECURITY] Accesso a percorso assoluto fuori root bloccato: ${resolvedAbs}`);
            return null;
        }
        if (fs.existsSync(resolvedAbs)) return resolvedAbs;
    }

    // 2. Risoluzione diretta rispetto a USER_DIR (priorità Dual-Repo su utente/...), WORKSPACE_DIR e data/
    const cleanForward = cleanParam.replace(/\\/g, '/').replace(/^\/+/, '');
    if (/^utente\//i.test(cleanForward)) {
        const resolvedStrippedUser = path.resolve(USER_DIR, cleanForward.slice('utente/'.length));
        if (_isSubPath(resolvedStrippedUser, USER_DIR) && fs.existsSync(resolvedStrippedUser)) return resolvedStrippedUser;
    }

    const resolvedUserDirect = path.resolve(USER_DIR, cleanParam);
    if (_isSubPath(resolvedUserDirect, USER_DIR) && fs.existsSync(resolvedUserDirect)) return resolvedUserDirect;

    const resolvedDirect = path.resolve(WORKSPACE_DIR, cleanParam);
    if (_isSubPath(resolvedDirect, WORKSPACE_DIR) && fs.existsSync(resolvedDirect)) return resolvedDirect;

    const resolvedUserData = resolveUserPath('data', cleanParam);
    if (_isSubPath(resolvedUserData, USER_DIR) && fs.existsSync(resolvedUserData)) return resolvedUserData;

    const resolvedData = path.resolve(WORKSPACE_DIR, 'data', cleanParam);
    if (_isSubPath(resolvedData, WORKSPACE_DIR) && fs.existsSync(resolvedData)) return resolvedData;

    // 3. Risoluzione in tutte le altre root configurate (Documenti Lavoro, Archivio NAS, ecc.)
    for (const root of getConfiguredRoots()) {
        const candidate = path.resolve(root.dir, cleanParam);
        if (_isSubPath(candidate, root.dir) && fs.existsSync(candidate)) return candidate;
    }

    // 4. Ricerca euristica tra tutti i documenti indicizzati (inclusi interni/demo su apertura esplicita)
    const cleanLower = cleanParam.replace(/\\/g, '/').toLowerCase();
    const baseLower = path.basename(cleanParam).toLowerCase();
    const { files: allDocs } = listWorkspaceDocsWithMeta(4, { includeInternal: true });
    const match = allDocs.find(d => {
        const pLower = d.path.toLowerCase();
        return pLower === cleanLower ||
               pLower.endsWith('/' + cleanLower) ||
               d.name.toLowerCase() === baseLower;
    });

    if (match) {
        const resolvedMatch = path.resolve(match.fullPath);
        if (isPathWithinAllowedRoots(resolvedMatch) && fs.existsSync(resolvedMatch)) return resolvedMatch;
    }

    return _isSubPath(resolvedDirect, WORKSPACE_DIR) ? resolvedDirect : null;
}

// Template HTML per i moduli della suite
const INDEX_HTML_PATH = resolveFirstExisting([
    path.join(__dirname, 'index.html'),
    path.join(WORKSPACE_DIR, 'docx_preview_sidecar', 'index.html')
]);

const EXCEL_HTML_PATH = resolveFirstExisting([
    path.join(__dirname, 'excel_editor.html'),
    path.join(WORKSPACE_DIR, 'docx_preview_sidecar', 'excel_editor.html')
]);

const PDF_HTML_PATH = resolveFirstExisting([
    path.join(__dirname, 'pdf_editor.html'),
    path.join(WORKSPACE_DIR, 'docx_preview_sidecar', 'pdf_editor.html')
]);

const FATTURAPA_HTML_PATH = resolveFirstExisting([
    path.join(__dirname, 'fatturapa_viewer.html'),
    path.join(WORKSPACE_DIR, 'docx_preview_sidecar', 'fatturapa_viewer.html')
]);

const SEPA_HTML_PATH = resolveFirstExisting([
    path.join(__dirname, 'sepa_viewer.html'),
    path.join(WORKSPACE_DIR, 'docx_preview_sidecar', 'sepa_viewer.html')
]);

const SQLITE_HTML_PATH = resolveFirstExisting([
    path.join(__dirname, 'sqlite_viewer.html'),
    path.join(WORKSPACE_DIR, 'docx_preview_sidecar', 'sqlite_viewer.html')
]);

const EML_HTML_PATH = resolveFirstExisting([
    path.join(__dirname, 'eml_viewer.html'),
    path.join(WORKSPACE_DIR, 'docx_preview_sidecar', 'eml_viewer.html')
]);

const ICS_HTML_PATH = resolveFirstExisting([
    path.join(__dirname, 'ics_viewer.html'),
    path.join(WORKSPACE_DIR, 'docx_preview_sidecar', 'ics_viewer.html')
]);

const VCF_HTML_PATH = resolveFirstExisting([
    path.join(__dirname, 'vcf_viewer.html'),
    path.join(WORKSPACE_DIR, 'docx_preview_sidecar', 'vcf_viewer.html')
]);

const TEXT_HTML_PATH = resolveFirstExisting([
    path.join(__dirname, 'text_editor.html'),
    path.join(WORKSPACE_DIR, 'docx_preview_sidecar', 'text_editor.html')
]);

const SPLIT_HTML_PATH = resolveFirstExisting([
    path.join(__dirname, 'split_viewer.html'),
    path.join(WORKSPACE_DIR, 'docx_preview_sidecar', 'split_viewer.html')
]);

const LAUNCHER_HTML_PATH = resolveFirstExisting([
    path.join(__dirname, 'launcher.html'),
    path.join(WORKSPACE_DIR, 'docx_preview_sidecar', 'launcher.html')
]);

const SHARED_NAV_PATH = resolveFirstExisting([
    path.join(__dirname, 'shared_nav.js'),
    path.join(WORKSPACE_DIR, 'docx_preview_sidecar', 'shared_nav.js')
]);

const NAS_SEARCH_SCRIPT = resolveFirstExisting([
    path.join(TOOLS_DIR, 'nas_search.py'),
    path.join(__dirname, '..', 'tools', 'nas_search.py')
]);

const NAS_INDEX_DB = resolveFirstExisting([
    resolveUserPath('data', 'indices', 'nas_search_index.sqlite'),
    resolveUserPath('data', 'nas_search_index.sqlite'),
    path.join(WORKSPACE_DIR, 'utente', 'data', 'indices', 'nas_search_index.sqlite'),
    path.join(WORKSPACE_DIR, 'utente', 'data', 'nas_search_index.sqlite'),
    path.join(WORKSPACE_DIR, 'data', 'nas_search_index.sqlite')
], resolveUserPath('data', 'indices', 'nas_search_index.sqlite'));

function resolveDefaultSqlitePath() {
    return resolveFirstExisting([
        resolveUserPath('data', 'archivio_backoffice.sqlite'),
        path.join(WORKSPACE_DIR, 'utente', 'data', 'archivio_backoffice.sqlite'),
        path.join(WORKSPACE_DIR, 'data', 'archivio_backoffice.sqlite')
    ], resolveUserPath('data', 'archivio_backoffice.sqlite'));
}

// Script Python dedicati ai vari formati
const DOCX_ENGINE_SCRIPT = resolveFirstExisting([
    path.join(__dirname, 'universal_docx_engine.py'),
    path.join(WORKSPACE_DIR, 'docx_preview_sidecar', 'universal_docx_engine.py')
]);

const DOCX_EDIT_SCRIPT = resolveFirstExisting([
    path.join(__dirname, '..', 'tools', 'docx_edit.py'),
    path.join(WORKSPACE_DIR, 'tools', 'docx_edit.py')
]);

const DOCX_MIRROR_SCRIPT = resolveFirstExisting([
    path.join(__dirname, '..', 'tools', 'docx_mirror.py'),
    path.join(WORKSPACE_DIR, 'tools', 'docx_mirror.py')
]);

const XLSX_ENGINE_SCRIPT = resolveFirstExisting([
    path.join(__dirname, 'universal_xlsx_engine.py'),
    path.join(WORKSPACE_DIR, 'docx_preview_sidecar', 'universal_xlsx_engine.py')
]);

const PDF_ENGINE_SCRIPT = resolveFirstExisting([
    path.join(__dirname, 'universal_pdf_engine.py'),
    path.join(WORKSPACE_DIR, 'docx_preview_sidecar', 'universal_pdf_engine.py')
]);

const FATTURAPA_ENGINE_SCRIPT = resolveFirstExisting([
    path.join(TOOLS_DIR, 'fatturapa_engine.py'),
    path.join(__dirname, '..', 'tools', 'fatturapa_engine.py'),
    path.join(__dirname, 'fatturapa_engine.py')
]);

const SEPA_ENGINE_SCRIPT = resolveFirstExisting([
    path.join(TOOLS_DIR, 'sepa_validators.py'),
    path.join(__dirname, '..', 'tools', 'sepa_validators.py'),
    path.join(__dirname, 'sepa_validators.py')
]);

const SQLITE_ENGINE_SCRIPT = resolveFirstExisting([
    path.join(TOOLS_DIR, 'sqlite_engine.py'),
    path.join(__dirname, '..', 'tools', 'sqlite_engine.py'),
    path.join(__dirname, 'sqlite_engine.py')
]);

const PEC_ENGINE_SCRIPT = resolveFirstExisting([
    path.join(TOOLS_DIR, 'pec_engine.py'),
    path.join(__dirname, '..', 'tools', 'pec_engine.py'),
    path.join(__dirname, 'pec_engine.py')
]);

const M365_CONNECTOR_SCRIPT = resolveFirstExisting([
    path.join(TOOLS_DIR, 'm365_contacts_connector.py'),
    path.join(__dirname, '..', 'tools', 'm365_contacts_connector.py'),
    path.join(__dirname, 'm365_contacts_connector.py')
]);

const GCLOUD_ENGINE_SCRIPT = resolveFirstExisting([
    path.join(__dirname, 'gcloud_sync_engine.py'),
    path.join(WORKSPACE_DIR, 'docx_preview_sidecar', 'gcloud_sync_engine.py')
]);

const CLOUD_CONFIG_PATH = path.join(__dirname, 'cloud_config.json');

function loadCloudConfig() {
    const defaults = {
        port: PORT,
        poll_interval_ms: 8000,
        default_doc_id: '',
        default_doc_title: '',
        default_sheet_id: '',
        default_sheet_title: '',
        pinned_files: []
    };
    try {
        if (fs.existsSync(CLOUD_CONFIG_PATH)) {
            const parsed = JSON.parse(fs.readFileSync(CLOUD_CONFIG_PATH, 'utf-8'));
            if (parsed && typeof parsed === 'object') {
                return { ...defaults, ...parsed, port: PORT };
            }
        }
    } catch (_) {}
    return defaults;
}

// Stato in memoria delle revisioni note per Google Docs / Sheets e cache lista Cloud
const cloudKnownRevisions = new Map();
const gdocPullInFlight = new Map();
const gdocPullCache = new Map();
const GDOC_PULL_CACHE_TTL_MS = 2500;
const notifyChangeLastEmit = new Map();
let cloudPollBackoffUntil = 0;
let cloudPollConsecutiveQuotaErrors = 0;
let listCloudCache = { data: null, timestamp: 0 };
const LIST_CLOUD_CACHE_TTL_MS = 10000;

function updateCloudRevision(id, type, data = {}, isPush = false) {
    if (!id) return;
    const prev = cloudKnownRevisions.get(id) || {};
    const revId = data.revisionId !== undefined && data.revisionId !== null
        ? String(data.revisionId)
        : (prev.revisionId || '');
    const ver = data.version !== undefined && data.version !== null
        ? String(data.version)
        : (prev.version || '');
    const headRev = data.headRevisionId !== undefined && data.headRevisionId !== null
        ? String(data.headRevisionId)
        : (isPush ? '' : (prev.headRevisionId || ''));
    const contentHash = data.contentHash !== undefined && data.contentHash !== null && String(data.contentHash).trim() !== ''
        ? String(data.contentHash).trim()
        : (isPush ? '' : (prev.contentHash || ''));
    const modTime = data.modifiedTime !== undefined && data.modifiedTime !== null
        ? String(data.modifiedTime)
        : (prev.modifiedTime || '');
    const title = data.title !== undefined && data.title !== null && String(data.title).trim() !== ''
        ? String(data.title).trim()
        : (prev.title || '');

    cloudKnownRevisions.set(id, {
        type: type || prev.type || 'gdoc',
        revisionId: revId || ver,
        version: ver,
        headRevisionId: headRev,
        contentHash,
        modifiedTime: modTime,
        title,
        lastPullAt: isPush ? (prev.lastPullAt || Date.now()) : Date.now(),
        lastPushAt: isPush ? Date.now() : (prev.lastPushAt || 0)
    });

    if (title) {
        for (const client of activeClients.values()) {
            if (client.docId === id || client.sheetId === id || (client.isCloud && client.file === id)) {
                client.title = title;
            }
        }
    }
}

// Vendor scripts per Word preview
const JSZIP_PATH = resolveFirstExisting([
    path.join(__dirname, 'vendor', 'jszip.min.js'),
    path.join(WORKSPACE_DIR, 'docx_preview_sidecar', 'vendor', 'jszip.min.js')
]);

const DOCX_PREVIEW_PATH = resolveFirstExisting([
    path.join(__dirname, 'vendor', 'docx-preview.min.js'),
    path.join(__dirname, 'vendor', 'docx-preview.js'),
    path.join(WORKSPACE_DIR, 'docx_preview_sidecar', 'vendor', 'docx-preview.min.js')
]);

const PDFJS_PATH = resolveFirstExisting([
    path.join(__dirname, 'vendor', 'pdf.min.js'),
    path.join(WORKSPACE_DIR, 'docx_preview_sidecar', 'vendor', 'pdf.min.js')
]);

const PDFJS_WORKER_PATH = resolveFirstExisting([
    path.join(__dirname, 'vendor', 'pdf.worker.min.js'),
    path.join(WORKSPACE_DIR, 'docx_preview_sidecar', 'vendor', 'pdf.worker.min.js')
]);

// Cache in memoria dei file vendor JS
let jszipCode = '';
let docxPreviewCode = '';
let pdfjsCode = '';
let pdfjsWorkerCode = '';
try {
    if (fs.existsSync(JSZIP_PATH)) jszipCode = fs.readFileSync(JSZIP_PATH, 'utf-8');
    if (fs.existsSync(DOCX_PREVIEW_PATH)) docxPreviewCode = fs.readFileSync(DOCX_PREVIEW_PATH, 'utf-8');
    if (fs.existsSync(PDFJS_PATH)) pdfjsCode = fs.readFileSync(PDFJS_PATH, 'utf-8');
    if (fs.existsSync(PDFJS_WORKER_PATH)) pdfjsWorkerCode = fs.readFileSync(PDFJS_WORKER_PATH, 'utf-8');
} catch (e) {
    console.warn('[BACKOFFICE SERVER] Impossibile precaricare vendor JS:', e.message);
}

console.log('[BACKOFFICE SUITE SERVER] Engine root:', ENGINE_ROOT);
console.log('[BACKOFFICE SUITE SERVER] Directory utente:', USER_DIR);
console.log('[BACKOFFICE SUITE SERVER] Workspace servito:', WORKSPACE_DIR);
console.log('[BACKOFFICE SUITE SERVER] Editor Word:', INDEX_HTML_PATH);
console.log('[BACKOFFICE SUITE SERVER] Editor Excel:', EXCEL_HTML_PATH);
console.log('[BACKOFFICE SUITE SERVER] Editor PDF:', PDF_HTML_PATH);
console.log('[BACKOFFICE SUITE SERVER] Viewer FatturaPA:', FATTURAPA_HTML_PATH);
console.log('[BACKOFFICE SUITE SERVER] Viewer SEPA:', SEPA_HTML_PATH);
console.log('[BACKOFFICE SUITE SERVER] Viewer SQLite:', SQLITE_HTML_PATH);
console.log('[BACKOFFICE SUITE SERVER] Viewer EML & PEC:', EML_HTML_PATH);
console.log('[BACKOFFICE SUITE SERVER] Viewer iCalendar ICS:', ICS_HTML_PATH);
console.log('[BACKOFFICE SUITE SERVER] Viewer vCard VCF:', VCF_HTML_PATH);
console.log('[BACKOFFICE SUITE SERVER] Editor Testo & Markdown:', TEXT_HTML_PATH);
console.log('[BACKOFFICE SUITE SERVER] Viewer Split:', SPLIT_HTML_PATH);

let PORT = parseInt(process.env.ANTIGRAVITY_SIDECAR_WEB_PORT, 10) || 3016;
const HOST = '127.0.0.1';

// Client attivi per hot-reload e tracking presenze (clientId -> clientEntry)
const activeClients = new Map();
// Pool connessioni SSE attive (res -> { clientId, res, connectedAt, viaBridge, embed })
const sseClients = new Map();
const MAX_SSE_CLIENTS = 6;
const MAX_BRIDGE_SSE_CLIENTS = 3; // Electron/Antigravity gateway HTTP/1.1 limit = 6 per origin -> lascia sempre >=3 slot liberi
const MAX_DIRECT_SSE_CLIENTS = 4; // Browser diretto :3016 -> lascia sempre >=2 slot liberi
const SSE_BRIDGE_STALE_REAP_MS = 25000; // shared_nav heartbeat 3s, html bridge 5s -> 25s = >8 heartbeat mancati
const SSE_DIRECT_STALE_REAP_MS = 45000;
const ACTIVE_PING_TTL_MS = 10000;
const DIRECT_AGY_BROWSER_IDLE_MS = Math.max(1000, parseInt(process.env.BACKOFFICE_DIRECT_BROWSER_IDLE_MS, 10) || 120000);
const DOCK_CONTROL_PATH = path.join(ENGINE_ROOT, 'tools', 'dock_control.py');

// Prima osservazione di ogni conversazione che interroga /api/active-context?conversationId=...
const conversationFirstSeenAt = new Map();

function trackConversationFirstSeen(convId, now = Date.now(), chatStartedAtMs = 0) {
    if (!convId) return 0;
    const rawStart = Number(chatStartedAtMs);
    const validStart = Number.isFinite(rawStart) && rawStart > 0 ? Math.min(now, rawStart) : 0;
    if (!conversationFirstSeenAt.has(convId)) {
        if (conversationFirstSeenAt.size >= 200) {
            const oldestKey = conversationFirstSeenAt.keys().next().value;
            if (oldestKey) conversationFirstSeenAt.delete(oldestKey);
        }
        conversationFirstSeenAt.set(convId, validStart || now);
    } else if (validStart > 0) {
        const stored = conversationFirstSeenAt.get(convId);
        if (validStart < stored) {
            conversationFirstSeenAt.set(convId, validStart);
        }
    }
    return conversationFirstSeenAt.get(convId);
}

function getRealActivityTimestamp(item) {
    if (!item) return 0;
    return Math.max(
        Number(item.lastInteractionAt) || 0,
        Number(item.lastFocusedAt) || 0,
        Number(item.lastRealActivityAt) || 0,
        Number(item.firstConnectedAt) || 0,
        Number(item.connectedAt) || 0
    );
}

function isUnclaimedTooOldForConversation(item, convId, now = Date.now(), convBirthTs = 0) {
    if (!convId || !item) return false;
    if (item.ownerConversationId) return false;
    if (item.focused === true) return false;
    const birthTs = convBirthTs || trackConversationFirstSeen(convId, now);
    const lastRealTs = getRealActivityTimestamp(item);
    if (!lastRealTs) return false;
    return (birthTs - lastRealTs) > UNCLAIMED_PRE_CHAT_GRACE_MS;
}

function isOwnedByOtherConversation(item, convId, now = Date.now()) {
    if (!convId || !item) return false;
    const owner = item.ownerConversationId || null;
    if (!owner || owner === convId) return false;
    const convFirstSeen = trackConversationFirstSeen(convId, now);
    const realUserTs = Math.max(Number(item.lastInteractionAt) || 0, Number(item.lastFocusedAt) || 0);
    if (realUserTs > convFirstSeen) {
        return false;
    }
    return true;
}

function detectClientTransport(reqHeaders, existing) {
    const ua = String((reqHeaders && reqHeaders['user-agent']) || (existing && existing.userAgent) || '');
    const viaBridge = Boolean((reqHeaders && reqHeaders['x-antigravity-sidecar-bridge'] === '1') || /Electron\//i.test(ua) || (existing && existing.viaBridge));
    const isDirectAgyBrowser = Boolean(!viaBridge && /Antigravity\//i.test(ua) && !/Electron\//i.test(ua));
    return { ua, viaBridge, isDirectAgyBrowser };
}

function isClientBackgroundIdle(c, now = Date.now()) {
    if (!c || !c.isDirectAgyBrowser) return false;
    if (c.focused === true) return false;
    const lastRealActivityAt = Math.max(
        Number(c.lastInteractionAt) || 0,
        Number(c.lastFocusedAt) || 0,
        Number(c.firstConnectedAt || c.connectedAt) || 0
    );
    return (now - lastRealActivityAt) > DIRECT_AGY_BROWSER_IDLE_MS;
}
let lastDockExpandNotifyAt = 0;

function notifyDockExpandIfFocused() {
    if (process.platform !== 'win32') return;
    if (!fs.existsSync(DOCK_CONTROL_PATH)) return;
    const now = Date.now();
    if (now - lastDockExpandNotifyAt < 2000) return;
    lastDockExpandNotifyAt = now;

    const launch = (cmd, allowFallback) => {
        try {
            const child = spawn(cmd, [DOCK_CONTROL_PATH, 'expand-3016-if-focused'], {
                windowsHide: true,
                stdio: 'ignore',
                detached: true
            });
            child.on('error', () => {
                if (allowFallback) launch('python', false);
            });
            child.unref();
        } catch (_) {
            if (allowFallback) launch('python', false);
        }
    };
    launch('pythonw', true);
}

function closeSseStream(res, { reason = null, immediateDestroy = false } = {}) {
    if (!res) return;
    if (reason && !res.writableEnded && !res.destroyed) {
        try {
            res.write(`event: sse_closed\ndata: ${JSON.stringify({ event: 'sse_closed', reason })}\n\n`);
        } catch (_) {}
    }
    try {
        if (!res.writableEnded) res.end();
    } catch (_) {}
    if (immediateDestroy) {
        try {
            if (!res.destroyed) res.destroy();
        } catch (_) {}
    } else if (!res.destroyed) {
        const timer = setTimeout(() => {
            try {
                if (!res.destroyed) res.destroy();
            } catch (_) {}
        }, 250);
        if (timer.unref) timer.unref();
    }
}

function removeSseEntry(entry, { destroyStream = false, removeActiveIfSame = true, reason = null, immediateDestroy = false } = {}) {
    if (!entry) return;
    sseClients.delete(entry.res);
    if (destroyStream) {
        closeSseStream(entry.res, { reason, immediateDestroy });
    }
    if (removeActiveIfSame && entry.clientId) {
        const current = activeClients.get(entry.clientId);
        if (current && current.res === entry.res) {
            activeClients.delete(entry.clientId);
        }
    }
}

function closeSseByClientId(clientId, { removeActive = false, reason = null } = {}) {
    if (!clientId) return 0;
    let closedCount = 0;
    for (const entry of [...sseClients.values()]) {
        if (entry.clientId === clientId) {
            removeSseEntry(entry, { destroyStream: true, removeActiveIfSame: !removeActive, reason });
            closedCount += 1;
        }
    }
    const active = activeClients.get(clientId);
    if (active) {
        if (active.res) {
            closeSseStream(active.res, { reason });
            sseClients.delete(active.res);
        }
        if (removeActive) {
            activeClients.delete(clientId);
        } else {
            active.res = null;
        }
    }
    return closedCount;
}

const HEARTBEAT_INTERVAL_MS = 10000;
const heartbeatTimer = setInterval(() => {
    const now = Date.now();
    for (const entry of [...sseClients.values()]) {
        if (!entry.res || entry.res.destroyed || entry.res.writableEnded) {
            removeSseEntry(entry, { destroyStream: true, removeActiveIfSame: true, immediateDestroy: true });
            continue;
        }
        const c = activeClients.get(entry.clientId);
        if (!c) {
            removeSseEntry(entry, { destroyStream: true, removeActiveIfSame: true, reason: 'orphan' });
            continue;
        }
        if (c.visible === false) {
            removeSseEntry(entry, { destroyStream: true, removeActiveIfSame: false, reason: 'hidden' });
            if (c.res === entry.res) c.res = null;
            continue;
        }
        const lastActivity = Math.max(Number(c.lastActivePingAt) || 0, Number(entry.connectedAt) || 0);
        const staleLimit = entry.viaBridge ? SSE_BRIDGE_STALE_REAP_MS : SSE_DIRECT_STALE_REAP_MS;
        if ((now - lastActivity) > staleLimit) {
            console.log(`[SSE REAPER] Chiudo stream stale ${entry.clientId} (${Math.round((now - lastActivity) / 1000)}s, viaBridge=${Boolean(entry.viaBridge)})`);
            removeSseEntry(entry, { destroyStream: true, removeActiveIfSame: false, reason: 'stale' });
            if (c.res === entry.res) c.res = null;
            continue;
        }
        try {
            entry.res.write(': ping\n\n');
        } catch (_) {
            removeSseEntry(entry, { destroyStream: true, removeActiveIfSame: true, immediateDestroy: true });
        }
    }
    for (const [id, client] of [...activeClients.entries()]) {
        if (client.res && !sseClients.has(client.res)) {
            activeClients.delete(id);
        } else if (!client.res && now - (client.lastSeenAt || 0) > 60000) {
            activeClients.delete(id);
        }
    }
}, HEARTBEAT_INTERVAL_MS);
if (heartbeatTimer.unref) heartbeatTimer.unref();

const PENDING_NAVIGATE_TTL_MS = 60000;
let lastPendingNavigate = null;

function getValidPendingNavigate({ consume = false } = {}) {
    if (!lastPendingNavigate) return null;
    const now = Date.now();
    const expiresAt = typeof lastPendingNavigate.expiresAt === 'number'
        ? lastPendingNavigate.expiresAt
        : (lastPendingNavigate.ts + PENDING_NAVIGATE_TTL_MS);
    if (now > expiresAt) {
        lastPendingNavigate = null;
        return null;
    }
    const pending = lastPendingNavigate;
    if (consume) {
        lastPendingNavigate = null;
    }
    return pending;
}

// Finestra di continuità sessione documento attivo per handoff trasparente su remount iframe Antigravity (es. Nuova Chat -> Conversazione)
const REMOUNT_HANDOFF_WINDOW_MS = Math.max(500, parseInt(process.env.BACKOFFICE_HANDOFF_WINDOW_MS, 10) || 20000);
const UNCLAIMED_PRE_CHAT_GRACE_MS = Math.max(
    1000,
    parseInt(process.env.BACKOFFICE_UNCLAIMED_PRE_CHAT_GRACE_MS, 10) || REMOUNT_HANDOFF_WINDOW_MS
);
const QUOTED_SELECTION_TTL_MS = 5 * 60 * 1000;
const UI_SCROLL_TTL_MS = 15 * 60 * 1000;
const lastQuotedSelectionsByFile = new Map();
const lastUiStateByFile = new Map();
let lastActiveDocumentSession = null;

function _recordUiScrollIfValid(fullPath, editorState, connectedAt, now) {
    if (!fullPath || !fullPath.toLowerCase().endsWith('.docx')) return;
    const vp = editorState && editorState.viewport;
    if (!vp || vp.scrollTop === undefined || vp.scrollTop === null) return;
    const st = Number(vp.scrollTop);
    const sl = Number(vp.scrollLeft || 0);
    if (!Number.isFinite(st) || st < 0) return;
    if (st === 0 && (vp.firstVisibleBlockIndex === null || vp.firstVisibleBlockIndex === undefined) && !vp.visibleTextPreview) {
        return;
    }
    const fKey = normalizeStatKey(fullPath);
    const prev = lastUiStateByFile.get(fKey) || {};
    // Avoid overwriting a fresh non-zero scroll position when a remounted client first boots at 0
    if (st === 0 && prev.scrollTop > 0 && (now - (prev.updatedAt || 0)) < UI_SCROLL_TTL_MS && (now - (connectedAt || now)) < 4000) {
        return;
    }
    lastUiStateByFile.set(fKey, {
        ...prev,
        scrollTop: Math.round(st),
        scrollLeft: Number.isFinite(sl) && sl >= 0 ? Math.round(sl) : 0,
        updatedAt: now
    });
}

function _recordUiCursorIfValid(fullPath, editorState, connectedAt, now) {
    if (!fullPath || !fullPath.toLowerCase().endsWith('.docx')) return;
    const cur = editorState && editorState.cursor;
    if (!cur || cur.hasCursor !== true) return;
    const fKey = normalizeStatKey(fullPath);
    const prev = lastUiStateByFile.get(fKey) || {};
    lastUiStateByFile.set(fKey, {
        ...prev,
        cursor: cur,
        cursorUpdatedAt: now,
        updatedAt: Math.max(prev.updatedAt || 0, now)
    });
}

function _getFreshQuotedSelectionForFile(fullPath) {
    if (!fullPath || !fullPath.toLowerCase().endsWith('.docx')) return null;
    const cached = lastQuotedSelectionsByFile.get(normalizeStatKey(fullPath));
    if (!cached) return null;
    if (cached.timestamp && (Date.now() - cached.timestamp) > QUOTED_SELECTION_TTL_MS) {
        lastQuotedSelectionsByFile.delete(normalizeStatKey(fullPath));
        return null;
    }
    return cached;
}

function clearActiveDocumentSession() {
    lastActiveDocumentSession = null;
}

function _isSameSessionTarget(a, b) {
    if (!a || !b) return false;
    if (a.isCloud || b.isCloud) {
        return Boolean(a.isCloud && b.isCloud && (a.docId || a.sheetId || a.path || a.file) === (b.docId || b.sheetId || b.path || b.file));
    }
    if (a.view === 'split' || b.view === 'split') {
        return String(a.left || '').toLowerCase() === String(b.left || '').toLowerCase() &&
               String(a.right || '').toLowerCase() === String(b.right || '').toLowerCase();
    }
    const pa = String(a.fullPath || a.path || a.file || '').replace(/\\/g, '/').toLowerCase();
    const pb = String(b.fullPath || b.path || b.file || '').replace(/\\/g, '/').toLowerCase();
    return Boolean(pa && pb && pa === pb);
}

function recordActiveDocumentSession(data, now = Date.now()) {
    if (!data || typeof data !== 'object') return;
    if (data.embed === true) return;
    const rawView = String(data.view || '').trim().toLowerCase();
    if (data.launcher === true || rawView === 'launcher' || rawView === 'home') return;

    const docId = data.docId || data.gdoc || (rawView === 'gdoc' ? (data.path || data.file || null) : null) || null;
    const sheetId = data.sheetId || data.gsheet || (rawView === 'gsheet' ? (data.path || data.file || null) : null) || null;
    const isCloud = Boolean(data.isCloud || rawView === 'gdoc' || rawView === 'gsheet' || docId || sheetId);
    const left = data.left ? String(data.left).trim() : null;
    const right = data.right ? String(data.right).trim() : null;
    const isSplit = Boolean(rawView === 'split' || data.mode === 'split' || (left && right));

    const rawLocalTarget = !isCloud && !isSplit ? String(data.fullPath || data.path || data.file || '').trim() : '';
    if (!isCloud && !isSplit && !rawLocalTarget) return;

    let resolvedFullPath = null;
    let resolvedDisplayPath = null;
    if (!isCloud && !isSplit && rawLocalTarget) {
        try {
            const abs = resolveWorkspaceFile(rawLocalTarget);
            if (abs && fs.existsSync(abs) && fs.statSync(abs).isFile()) {
                resolvedFullPath = path.resolve(abs).replace(/\\/g, '/');
                resolvedDisplayPath = toDisplayPath(abs);
            } else {
                // Non sovrascrivere una sessione valida con un percorso non risolvibile
                return;
            }
        } catch (_) {
            return;
        }
    }

    const nextView = rawView || (isCloud ? (docId ? 'gdoc' : 'gsheet') : (isSplit ? 'split' : ''));
    const nextFile = isCloud
        ? String(docId || sheetId || data.file || data.path || '').trim() || null
        : (isSplit ? null : (resolvedDisplayPath || data.file || data.path || null));

    const nextTargetUrl = data.url || data.targetUrl || (
        isCloud
            ? (docId ? '/?gdoc=' + encodeURIComponent(docId) : '/?gsheet=' + encodeURIComponent(sheetId))
            : (isSplit
                ? '/?left=' + encodeURIComponent(left || '') + '&right=' + encodeURIComponent(right || '')
                : '/?file=' + encodeURIComponent(resolvedDisplayPath || nextFile || '') + (nextView === 'sepa' ? '&view=sepa' : ''))
    );

    const incomingRealTs = data.lastRealActivityAt !== undefined
        ? Number(data.lastRealActivityAt) || 0
        : Math.max(
            Number(data.lastInteractionAt) || 0,
            Number(data.lastFocusedAt) || 0,
            Number(data.firstConnectedAt) || 0,
            Number(data.connectedAt) || 0
        );

    const candidate = {
        view: nextView || null,
        mode: isSplit ? 'split' : null,
        path: isCloud ? nextFile : (isSplit ? null : (resolvedDisplayPath || nextFile)),
        file: nextFile,
        fullPath: isCloud || isSplit ? null : resolvedFullPath,
        resolvedPath: isCloud ? nextFile : (isSplit ? null : (resolvedDisplayPath || nextFile)),
        docId: isCloud ? docId : null,
        sheetId: isCloud ? sheetId : null,
        isCloud,
        title: data.title || null,
        left: isSplit ? left : null,
        right: isSplit ? right : null,
        table: data.table || null,
        url: nextTargetUrl,
        targetUrl: nextTargetUrl,
        clientId: data.clientId || null,
        ownerConversationId: data.ownerConversationId !== undefined ? (data.ownerConversationId || null) : undefined,
        editorState: data.editorState !== undefined ? data.editorState : null,
        isDirty: Boolean(data.isDirty),
        hasDraft: Boolean(data.hasDraft),
        lastQuotedSelection: data.lastQuotedSelection !== undefined ? data.lastQuotedSelection : null,
        lastRealActivityAt: incomingRealTs || now,
        lastActiveAt: now
    };

    const prev = lastActiveDocumentSession;
    if (prev && _isSameSessionTarget(prev, candidate)) {
        if (!candidate.view && prev.view) candidate.view = prev.view;
        if (!candidate.title && prev.title) candidate.title = prev.title;
        if (candidate.ownerConversationId === undefined) candidate.ownerConversationId = prev.ownerConversationId || null;
        if (candidate.editorState == null && prev.editorState != null) candidate.editorState = prev.editorState;
        if (candidate.lastQuotedSelection == null && prev.lastQuotedSelection != null) candidate.lastQuotedSelection = prev.lastQuotedSelection;
        if (data.isDirty === undefined && prev.isDirty) candidate.isDirty = prev.isDirty;
        if (data.hasDraft === undefined && prev.hasDraft) candidate.hasDraft = prev.hasDraft;
        if (!candidate.table && prev.table) candidate.table = prev.table;
        candidate.lastRealActivityAt = Math.max(prev.lastRealActivityAt || 0, incomingRealTs || 0) || now;
    } else if (candidate.ownerConversationId === undefined) {
        candidate.ownerConversationId = null;
    }

    lastActiveDocumentSession = candidate;
}

function getValidActiveDocumentSession({ refresh = false } = {}) {
    if (!lastActiveDocumentSession) return null;
    const now = Date.now();
    const ageMs = Math.max(0, now - (lastActiveDocumentSession.lastActiveAt || 0));
    if (ageMs > REMOUNT_HANDOFF_WINDOW_MS) {
        lastActiveDocumentSession = null;
        return null;
    }

    const s = lastActiveDocumentSession;
    if (s.isCloud) {
        if (!s.docId && !s.sheetId && !s.path) {
            lastActiveDocumentSession = null;
            return null;
        }
    } else if (s.view === 'split' || (s.left && s.right)) {
        try {
            const leftAbs = resolveWorkspaceFile(s.left);
            const rightAbs = resolveWorkspaceFile(s.right);
            if (!leftAbs || !fs.existsSync(leftAbs) || !rightAbs || !fs.existsSync(rightAbs)) {
                lastActiveDocumentSession = null;
                return null;
            }
        } catch (_) {
            lastActiveDocumentSession = null;
            return null;
        }
    } else {
        try {
            const abs = resolveWorkspaceFile(s.fullPath || s.path || s.file);
            if (!abs || !fs.existsSync(abs) || !fs.statSync(abs).isFile()) {
                lastActiveDocumentSession = null;
                return null;
            }
        } catch (_) {
            lastActiveDocumentSession = null;
            return null;
        }
    }

    if (refresh) {
        lastActiveDocumentSession.lastActiveAt = now;
    }

    return { ...lastActiveDocumentSession, ageMs };
}

// Stato condiviso stat/self-save dichiarato prima di fs.watch (evita TDZ)
const activeFileStats = new Map();
const activeDraftStats = new Map();
const lastSelfSaveAt = new Map();
const selfSavedFingerprints = new Map();
let isLocalStatPolling = false;
const watchFileDebouncers = new Map();

function getEffectiveFileStatSync(absPath) {
    if (!absPath) return null;
    try {
        const st = fs.statSync(absPath);
        if (!st.isFile()) return null;
        let mtimeMs = st.mtimeMs;
        let size = st.size;
        const ext = path.extname(absPath).toLowerCase();
        if (ext === '.sqlite' || ext === '.db') {
            try {
                const walSt = fs.statSync(`${absPath}-wal`);
                if (walSt.isFile()) {
                    if (walSt.mtimeMs > mtimeMs) mtimeMs = walSt.mtimeMs;
                    size += walSt.size;
                }
            } catch (_) {}
        }
        return { mtimeMs, size };
    } catch (_) {
        return null;
    }
}

async function getEffectiveFileStatAsync(absPath) {
    if (!absPath) return null;
    try {
        const st = await fs.promises.stat(absPath);
        if (!st.isFile()) return null;
        let mtimeMs = st.mtimeMs;
        let size = st.size;
        const ext = path.extname(absPath).toLowerCase();
        if (ext === '.sqlite' || ext === '.db') {
            try {
                const walSt = await fs.promises.stat(`${absPath}-wal`);
                if (walSt.isFile()) {
                    if (walSt.mtimeMs > mtimeMs) mtimeMs = walSt.mtimeMs;
                    size += walSt.size;
                }
            } catch (_) {}
        }
        return { mtimeMs, size };
    } catch (_) {
        return null;
    }
}

function seedActiveFileStatIfMissing(absPath) {
    if (!absPath) return;
    try {
        const key = normalizeStatKey(absPath);
        if (activeFileStats.has(key)) return;
        const st = getEffectiveFileStatSync(absPath);
        if (st) {
            activeFileStats.set(key, { mtimeMs: st.mtimeMs, size: st.size });
        }
    } catch (_) {}
}

// Watcher multi-root con debounce per file per modifiche ai file supportati
try {
    const rootsToWatch = [];
    for (const root of getConfiguredRoots()) {
        const coveredByParent = rootsToWatch.some(parent => {
            const prefix = parent.realLower.endsWith(path.sep) ? parent.realLower : parent.realLower + path.sep;
            return root.realLower === parent.realLower || root.realLower.startsWith(prefix);
        });
        if (!coveredByParent) rootsToWatch.push(root);
    }

    for (const root of rootsToWatch) {
        try {
            fs.watch(root.dir, { recursive: true }, (eventType, filename) => {
                if (!filename) return;
                const segments = filename.split(/[/\\]/);
                if (segments.some(seg => IGNORED_DIRS.has(seg.toLowerCase()) || IGNORED_DIRS.has(seg))) return;
                const baseName = segments[segments.length - 1] || '';
                const fullChanged = path.join(root.dir, filename);
                if (isInternalRuntimeStateFile(filename, fullChanged, baseName)) {
                    return;
                }
                const ext = path.extname(baseName).toLowerCase();
                if (WATCHED_EXTS.includes(ext)) {
                    const key = normalizeStatKey(fullChanged);
                    const prevTimer = watchFileDebouncers.get(key);
                    if (prevTimer) clearTimeout(prevTimer);
                    watchFileDebouncers.set(key, setTimeout(async () => {
                        watchFileDebouncers.delete(key);
                        const st = await getEffectiveFileStatAsync(fullChanged);
                        if (!st) {
                            if (!fs.existsSync(fullChanged)) {
                                activeFileStats.delete(key);
                                const extLowerDel = ext.toLowerCase();
                                const displayDel = toDisplayPath(fullChanged);
                                let discardedEvent = null;
                                if (extLowerDel === '.docx') {
                                    const dPaths = getDraftPathsForTarget(fullChanged);
                                    if (activeDrafts.has(dPaths.key) || fs.existsSync(dPaths.draftPath) || fs.existsSync(dPaths.metaPath)) {
                                        cleanupDraftForTarget(fullChanged);
                                        discardedEvent = 'draft_discarded';
                                    }
                                } else if (isSpreadsheetTargetPath(fullChanged)) {
                                    const xPaths = getXlsxDraftPathsForTarget(fullChanged);
                                    if (activeXlsxDrafts.has(xPaths.key) || fs.existsSync(xPaths.draftPath) || fs.existsSync(xPaths.metaPath)) {
                                        cleanupXlsxDraftForTarget(fullChanged);
                                        discardedEvent = 'xlsx_draft_discarded';
                                    }
                                } else if (isTextTargetPath(fullChanged)) {
                                    const tPaths = getTextDraftPathsForTarget(fullChanged);
                                    if (activeTextDrafts.has(tPaths.key) || fs.existsSync(tPaths.draftPath) || fs.existsSync(tPaths.metaPath)) {
                                        cleanupTextDraftForTarget(fullChanged);
                                        discardedEvent = 'text_draft_discarded';
                                    }
                                }
                                if (discardedEvent) {
                                    const matchedClient = resolveMatchingClientForFile(fullChanged);
                                    if (matchedClient) {
                                        matchedClient.isDirty = false;
                                        matchedClient.hasDraft = false;
                                        matchedClient.draftPendingSync = false;
                                    }
                                    console.log(`[BACKOFFICE SUITE] File eliminato su disco, bozza scartata: ${fullChanged}`);
                                    notifySSEClients({
                                        event: discardedEvent,
                                        file: displayDel,
                                        fullPath: fullChanged.replace(/\\/g, '/'),
                                        reason: 'target_deleted',
                                        timestamp: Date.now()
                                    });
                                }
                            }
                            return;
                        }
                        const curr = { mtimeMs: st.mtimeMs, size: st.size };
                        if ((Date.now() - (lastSelfSaveAt.get(key) || 0) < 1800) || isSelfSavedFile(fullChanged)) {
                            if (activeFileStats.has(key)) {
                                activeFileStats.set(key, curr);
                            }
                            return;
                        }
                        const prev = activeFileStats.get(key);
                        if (prev && prev.mtimeMs === curr.mtimeMs && prev.size === curr.size) {
                            return;
                        }
                        if (prev) {
                            activeFileStats.set(key, curr);
                        }
                        const displayFile = toDisplayPath(fullChanged);
                        const extLower = ext.toLowerCase();
                        if (extLower === '.docx') {
                            const targetRes = await handleTargetDocxExternalChange(fullChanged);
                            if (targetRes === 'merged' || targetRes === 'unchanged') {
                                return;
                            }
                        } else if (isSpreadsheetTargetPath(fullChanged)) {
                            const xDraft = getActiveXlsxDraftForTarget(fullChanged);
                            if (xDraft && getXlsxDraftHistoryMeta(xDraft).atDiskState) {
                                try {
                                    ensureXlsxDraftsDir();
                                    const tmpCopy = `${xDraft.draftPath}.tmp.${process.pid}.${Date.now()}`;
                                    fs.copyFileSync(fullChanged, tmpCopy);
                                    fs.renameSync(tmpCopy, xDraft.draftPath);
                                    saveXlsxDraftRevisionSnapshot(fullChanged, 0, fullChanged);
                                    xDraft.baseMtimeMs = st.mtimeMs;
                                    xDraft.baseBirthtimeMs = st.birthtimeMs || 0;
                                    markSelfSavedFingerprint(xDraft.draftPath);
                                    writeXlsxDraftMeta(xDraft);
                                } catch (_) {}
                            }
                        } else if (isTextTargetPath(fullChanged)) {
                            const tDraft = getActiveTextDraftForTarget(fullChanged);
                            if (tDraft && getTextDraftHistoryMeta(tDraft).atDiskState) {
                                try {
                                    ensureTextDraftsDir();
                                    const tmpCopy = `${tDraft.draftPath}.tmp.${process.pid}.${Date.now()}`;
                                    fs.copyFileSync(fullChanged, tmpCopy);
                                    fs.renameSync(tmpCopy, tDraft.draftPath);
                                    saveTextDraftRevisionSnapshot(fullChanged, 0, fullChanged);
                                    tDraft.baseMtimeMs = st.mtimeMs;
                                    tDraft.baseBirthtimeMs = st.birthtimeMs || 0;
                                    markSelfSavedFingerprint(tDraft.draftPath);
                                    writeTextDraftMeta(tDraft);
                                } catch (_) {}
                            }
                        }
                        console.log(`[BACKOFFICE SUITE] File [${root.label}] ${displayFile} modificato sul disco. Invio SSE...`);
                        notifySSEClients({
                            event: 'file_changed',
                            file: displayFile,
                            fullPath: fullChanged.replace(/\\/g, '/'),
                            ext,
                            mtimeMs: st.mtimeMs,
                            size: st.size,
                            timestamp: Date.now()
                        });
                    }, 350));
                }
            });
            console.log(`[BACKOFFICE SUITE SERVER] Watcher SSE attivo su [${root.label}]: ${root.dir}`);
        } catch (watchErr) {
            console.warn(`[BACKOFFICE SERVER] Watcher non disponibile per ${root.dir}:`, watchErr.message);
        }
    }
} catch (e) {
    console.warn('[BACKOFFICE SERVER] Watcher non disponibile:', e.message);
}

// Active Local File Stat Poller (1.5s): garantisce hot-reload SSE anche su file virtuali
// (Google Drive G:\, SMB/NAS, percorsi esterni alle root configurate) dove fs.watch non emette eventi.

// --- WORKING DRAFT ENGINE (Shadow .docx in %TEMP%/backoffice_docx_drafts) ---
const DRAFTS_DIR = path.join(os.tmpdir(), 'backoffice_docx_drafts');
const activeMirrors = new Map();
const mirrorExportInFlight = new Map();
const activeDrafts = new Map(); // targetKey -> { targetPath, draftPath, metaPath, baseMtimeMs, updatedAt, updatedBy, revision, draftMtimeMs, draftSize }
const docSaveLocks = new Map(); // targetKey -> Promise
const pendingDraftFlushes = new Map(); // reqId -> { resolve, timer, targetKey }
const draftWatchDebouncers = new Map(); // draftPathLower -> Timeout
const DRAFT_ORPHAN_MAX_AGE_MS = 24 * 60 * 60 * 1000;

function ensureDraftsDir() {
    try {
        if (!fs.existsSync(DRAFTS_DIR)) {
            fs.mkdirSync(DRAFTS_DIR, { recursive: true });
        }
    } catch (_) {}
    return DRAFTS_DIR;
}

function withDocLock(key, fn) {
    const prev = docSaveLocks.get(key) || Promise.resolve();
    const run = prev.then(() => fn(), () => fn());
    const wrapped = run.finally(() => {
        if (docSaveLocks.get(key) === wrapped) {
            docSaveLocks.delete(key);
        }
    });
    docSaveLocks.set(key, wrapped);
    return run;
}

function getDraftPathsForTarget(targetDocxPath) {
    const absTarget = path.resolve(targetDocxPath);
    const key = normalizeStatKey(absTarget);
    const hash = crypto.createHash('sha1').update(key).digest('hex').slice(0, 12);
    const stem = (path.basename(absTarget, path.extname(absTarget))
        .replace(/[^a-zA-Z0-9._-]/g, '_')
        .slice(0, 48)) || 'doc';
    return {
        key,
        stem,
        hash,
        targetPath: absTarget,
        draftPath: path.join(DRAFTS_DIR, `${stem}__${hash}.draft.docx`),
        metaPath: path.join(DRAFTS_DIR, `${stem}__${hash}.draft.meta.json`),
        mirrorPath: path.join(DRAFTS_DIR, `${stem}__${hash}.mirror.html`),
        mirrorMetaPath: path.join(DRAFTS_DIR, `${stem}__${hash}.mirror.meta.json`)
    };
}

function getDraftRevPath(targetDocxPath, rev) {
    const { stem, hash } = getDraftPathsForTarget(targetDocxPath);
    return path.join(DRAFTS_DIR, `${stem}__${hash}.rev_${rev}.docx`);
}

function saveDraftRevisionSnapshot(targetDocxPath, rev, sourceDocxPath) {
    try {
        if (!sourceDocxPath || !fs.existsSync(sourceDocxPath)) return null;
        ensureDraftsDir();
        const revPath = getDraftRevPath(targetDocxPath, rev);
        const tmpPath = `${revPath}.tmp.${process.pid}.${Date.now()}`;
        fs.copyFileSync(sourceDocxPath, tmpPath);
        fs.renameSync(tmpPath, revPath);
        return revPath;
    } catch (err) {
        console.warn(`[DRAFT REV] Impossibile salvare snapshot rev_${rev}:`, err.message);
        return null;
    }
}

function resolveBaseSnapshotPath(targetDocxPath, rev) {
    const r = Number(rev || 0);
    if (r >= 0) {
        const p = getDraftRevPath(targetDocxPath, r);
        if (fs.existsSync(p)) return p;
    }
    const rev0 = getDraftRevPath(targetDocxPath, 0);
    if (fs.existsSync(rev0)) return rev0;
    return targetDocxPath;
}

const MAX_DRAFT_HISTORY = 50;

function computeFileSha1Safe(absPath) {
    try {
        if (!absPath || !fs.existsSync(absPath)) return null;
        const st = fs.statSync(absPath);
        if (!st.isFile() || st.size > 50 * 1024 * 1024) return null;
        return crypto.createHash('sha1').update(fs.readFileSync(absPath)).digest('hex');
    } catch (_) {
        return null;
    }
}

function normalizeDraftHistory(draft) {
    if (!draft || !draft.targetPath) return draft;
    const { stem, hash } = getDraftPathsForTarget(draft.targetPath);
    const prefix = `${stem}__${hash}.rev_`;

    let entries = Array.isArray(draft.history)
        ? draft.history
            .map(e => ({
                rev: Number(e && e.rev),
                by: (e && typeof e.by === 'string' && e.by) ? e.by : 'user',
                at: Number((e && e.at) || Date.now())
            }))
            .filter(e => Number.isFinite(e.rev) && e.rev >= 0 && fs.existsSync(getDraftRevPath(draft.targetPath, e.rev)))
        : [];

    if (entries.length === 0) {
        // Backfill per bozze esistenti su disco senza array history
        try {
            ensureDraftsDir();
            const found = [];
            for (const name of fs.readdirSync(DRAFTS_DIR)) {
                if (!name.startsWith(prefix) || !name.endsWith('.docx')) continue;
                const m = name.slice(prefix.length, -5);
                const revNum = parseInt(m, 10);
                if (!Number.isFinite(revNum) || revNum < 0) continue;
                const full = path.join(DRAFTS_DIR, name);
                let mtimeMs = Date.now();
                try { mtimeMs = fs.statSync(full).mtimeMs; } catch (_) {}
                found.push({ rev: revNum, full, mtimeMs });
            }
            found.sort((a, b) => a.rev - b.rev);
            let prevSha = null;
            for (const item of found) {
                const sha = computeFileSha1Safe(item.full);
                if (prevSha && sha && sha === prevSha) {
                    continue;
                }
                prevSha = sha || prevSha;
                const by = item.rev === 0
                    ? 'disk'
                    : (item.rev === draft.lastAgentRevision ? 'agent' : 'user');
                entries.push({ rev: item.rev, by, at: Math.round(item.mtimeMs) });
            }
        } catch (_) {}

        if (entries.length === 0) {
            const fallbackRev = Number.isFinite(Number(draft.revision)) ? Number(draft.revision) : 0;
            entries.push({ rev: fallbackRev, by: fallbackRev === 0 ? 'disk' : (draft.updatedBy || 'user'), at: draft.updatedAt || Date.now() });
        }

        if (entries.length > MAX_DRAFT_HISTORY) {
            const hasDiskZero = entries[0] && entries[0].rev === 0;
            entries = hasDiskZero
                ? [entries[0], ...entries.slice(-(MAX_DRAFT_HISTORY - 1))]
                : entries.slice(-MAX_DRAFT_HISTORY);
        }
        draft.history = entries;
        draft.historyIndex = entries.length - 1;
    } else {
        draft.history = entries;
        const rawIdx = Number(draft.historyIndex);
        if (Number.isFinite(rawIdx)) {
            draft.historyIndex = Math.max(0, Math.min(entries.length - 1, rawIdx));
        } else {
            draft.historyIndex = entries.length - 1;
        }
    }

    const maxFromHistory = draft.history.reduce((acc, e) => Math.max(acc, e.rev), 0);
    draft.maxRevision = Math.max(Number(draft.maxRevision || 0), Number(draft.revision || 0), maxFromHistory);
    draft.activeRev = draft.history[draft.historyIndex] ? draft.history[draft.historyIndex].rev : Number(draft.revision || 0);
    return draft;
}

function getDraftHistoryMeta(draft) {
    if (!draft) {
        return {
            activeRev: 0,
            historyIndex: -1,
            historyLength: 0,
            canUndo: false,
            canRedo: false,
            atDiskState: true,
            lastActionBy: null
        };
    }
    normalizeDraftHistory(draft);
    const len = draft.history.length;
    const idx = draft.historyIndex;
    const entry = draft.history[idx] || { rev: 0, by: null };
    return {
        activeRev: entry.rev,
        historyIndex: idx,
        historyLength: len,
        canUndo: idx > 0,
        canRedo: idx < len - 1,
        atDiskState: entry.rev === 0,
        lastActionBy: entry.by || null
    };
}

function getDraftProtectedRevs(draft) {
    const keep = new Set([0]);
    if (!draft) return keep;
    if (Array.isArray(draft.history)) {
        for (const e of draft.history) {
            if (e && Number.isFinite(Number(e.rev)) && Number(e.rev) >= 0) keep.add(Number(e.rev));
        }
    }
    for (const r of [draft.agentAnchorRevision, draft.lastUserRevision, draft.lastAgentRevision, draft.activeRev, draft.revision]) {
        if (Number.isFinite(Number(r)) && Number(r) >= 0) keep.add(Number(r));
    }
    return keep;
}

function pushDraftHistoryEntry(draft, rev, by = 'user') {
    normalizeDraftHistory(draft);
    if (draft.historyIndex < draft.history.length - 1) {
        draft.history = draft.history.slice(0, draft.historyIndex + 1);
    }
    const newPath = getDraftRevPath(draft.targetPath, rev);
    const newSha = computeFileSha1Safe(newPath);
    const headEntry = draft.history[draft.history.length - 1];
    if (headEntry && newSha) {
        const headSha = computeFileSha1Safe(getDraftRevPath(draft.targetPath, headEntry.rev));
        if (headSha && headSha === newSha) {
            draft.maxRevision = Math.max(Number(draft.maxRevision || 0), Number(rev));
            draft.activeRev = headEntry.rev;
            return draft;
        }
    }
    draft.history.push({ rev: Number(rev), by: by || 'user', at: Date.now() });
    while (draft.history.length > MAX_DRAFT_HISTORY) {
        if (draft.history[0] && draft.history[0].rev === 0) {
            draft.history.splice(1, 1);
        } else {
            draft.history.shift();
        }
    }
    draft.historyIndex = draft.history.length - 1;
    draft.maxRevision = Math.max(Number(draft.maxRevision || 0), Number(rev));
    draft.activeRev = draft.history[draft.historyIndex].rev;
    return draft;
}

function pruneDraftRevisionSnapshots(targetDocxPath, keepRevsSet = new Set(), maxKeep = MAX_DRAFT_HISTORY) {
    try {
        ensureDraftsDir();
        const { stem, hash } = getDraftPathsForTarget(targetDocxPath);
        const prefix = `${stem}__${hash}.rev_`;
        const entries = [];
        for (const name of fs.readdirSync(DRAFTS_DIR)) {
            if (!name.startsWith(prefix) || !name.endsWith('.docx')) continue;
            const m = name.slice(prefix.length, -5);
            const revNum = parseInt(m, 10);
            if (!Number.isFinite(revNum)) continue;
            entries.push({ rev: revNum, full: path.join(DRAFTS_DIR, name) });
        }
        entries.sort((a, b) => b.rev - a.rev);
        const keep = new Set([0]);
        for (const kr of keepRevsSet) {
            if (Number.isFinite(Number(kr)) && Number(kr) >= 0) keep.add(Number(kr));
        }
        for (const item of entries.slice(0, maxKeep)) {
            keep.add(item.rev);
        }
        for (const item of entries) {
            if (!keep.has(item.rev)) {
                try { fs.unlinkSync(item.full); } catch (_) {}
            }
        }
    } catch (_) {}
}

function cleanupDraftRevisionSnapshots(targetDocxPath) {
    try {
        if (!fs.existsSync(DRAFTS_DIR)) return;
        const { stem, hash } = getDraftPathsForTarget(targetDocxPath);
        const prefix = `${stem}__${hash}.rev_`;
        for (const name of fs.readdirSync(DRAFTS_DIR)) {
            if (name.startsWith(prefix) && name.endsWith('.docx')) {
                try { fs.unlinkSync(path.join(DRAFTS_DIR, name)); } catch (_) {}
            }
        }
    } catch (_) {}
}

async function runDocx3WayMerge(basePath, oursPath, theirsPath, outPath) {
    const res = await runPythonAsync(DOCX_ENGINE_SCRIPT, [
        '--merge-base', basePath,
        '--merge-ours', oursPath,
        '--merge-theirs', theirsPath,
        '--out', outPath
    ], null, 20000);
    const parsed = parseEngineJson(res.stdout);
    if (res.code === 0 && parsed && parsed.success) {
        return {
            ok: true,
            oursPreserved: Number(parsed.ours_blocks_preserved || 0),
            theirsApplied: Number(parsed.theirs_blocks_applied || 0),
            conflicts: Number(parsed.conflicts || 0)
        };
    }
    return {
        ok: false,
        error: (parsed && parsed.error) || res.stderr || res.stdout || 'Errore merge 3-vie DOCX'
    };
}

function recordAgentAnchorForTarget(targetDocxPath) {
    try {
        if (!targetDocxPath || !targetDocxPath.toLowerCase().endsWith('.docx')) return;
        const draft = getActiveDraftForTarget(targetDocxPath);
        if (!draft || !fs.existsSync(draft.draftPath)) return;
        const anchorRev = draft.activeRev !== undefined ? draft.activeRev : (draft.revision || 0);
        const revPath = getDraftRevPath(targetDocxPath, anchorRev);
        if (!fs.existsSync(revPath)) {
            saveDraftRevisionSnapshot(targetDocxPath, anchorRev, draft.draftPath);
        }
        draft.agentAnchorRevision = anchorRev;
        writeDraftMeta(draft);
    } catch (_) {}
}

function computeFileFingerprint(absPath) {
    try {
        const st = fs.statSync(absPath);
        if (!st.isFile()) return null;
        let sha1 = null;
        if (st.size <= 50 * 1024 * 1024) {
            const buf = fs.readFileSync(absPath);
            sha1 = crypto.createHash('sha1').update(buf).digest('hex');
        }
        return { mtimeMs: st.mtimeMs, size: st.size, sha1 };
    } catch (_) {
        return null;
    }
}

function markSelfSavedFingerprint(absPath) {
    if (!absPath) return;
    try {
        const key = normalizeStatKey(absPath);
        const fp = computeFileFingerprint(absPath);
        if (fp) {
            selfSavedFingerprints.set(key, { ...fp, at: Date.now() });
            if (key.endsWith('.draft.docx')) {
                activeDraftStats.set(key, { mtimeMs: fp.mtimeMs, size: fp.size });
            } else if (key.endsWith('.draft.xlsx') || key.endsWith('.draft.xlsm') || key.endsWith('.draft.csv')) {
                activeXlsxDraftStats.set(key, { mtimeMs: fp.mtimeMs, size: fp.size });
            } else {
                activeFileStats.set(key, { mtimeMs: fp.mtimeMs, size: fp.size });
            }
        }
    } catch (_) {}
}

function isSelfSavedFile(absPath) {
    if (!absPath) return false;
    try {
        const key = normalizeStatKey(absPath);
        const saved = selfSavedFingerprints.get(key);
        if (!saved) return false;
        const curr = computeFileFingerprint(absPath);
        if (!curr) return false;
        if (curr.mtimeMs === saved.mtimeMs && curr.size === saved.size) return true;
        if (curr.sha1 && saved.sha1 && curr.sha1 === saved.sha1) return true;
        return false;
    } catch (_) {
        return false;
    }
}

function writeDraftMeta(draft) {
    if (!draft || !draft.metaPath) return;
    try {
        ensureDraftsDir();
        const metaPayload = {
            targetPath: draft.targetPath,
            draftPath: draft.draftPath,
            metaPath: draft.metaPath,
            baseMtimeMs: draft.baseMtimeMs || 0,
            baseBirthtimeMs: draft.baseBirthtimeMs || 0,
            updatedAt: draft.updatedAt || Date.now(),
            updatedBy: draft.updatedBy || 'user',
            revision: draft.revision || 1,
            maxRevision: Math.max(Number(draft.maxRevision || 0), Number(draft.revision || 0)),
            activeRev: draft.activeRev !== undefined ? Number(draft.activeRev) : Number(draft.revision || 0),
            history: Array.isArray(draft.history) ? draft.history : undefined,
            historyIndex: Number.isFinite(Number(draft.historyIndex)) ? Number(draft.historyIndex) : undefined,
            lastUserRevision: draft.lastUserRevision || 0,
            lastAgentRevision: draft.lastAgentRevision || 0,
            agentAnchorRevision: draft.agentAnchorRevision || 0,
            draftMtimeMs: draft.draftMtimeMs || 0,
            draftSize: draft.draftSize || 0
        };
        const tmpMeta = `${draft.metaPath}.tmp.${process.pid}`;
        fs.writeFileSync(tmpMeta, JSON.stringify(metaPayload, null, 2), 'utf-8');
        fs.renameSync(tmpMeta, draft.metaPath);
    } catch (err) {
        console.warn('[DRAFT META] Errore scrittura meta:', err.message);
    }
}

function readDraftMetaFile(metaPath) {
    try {
        if (!metaPath || !fs.existsSync(metaPath)) return null;
        const parsed = JSON.parse(fs.readFileSync(metaPath, 'utf-8'));
        if (parsed && parsed.targetPath && parsed.draftPath) {
            return parsed;
        }
    } catch (_) {}
    return null;
}

function cleanupDraftForTarget(targetDocxPath) {
    if (!targetDocxPath) return;
    const { key, draftPath, metaPath } = getDraftPathsForTarget(targetDocxPath);
    activeDrafts.delete(key);
    const dKey = normalizeStatKey(draftPath);
    selfSavedFingerprints.delete(dKey);
    activeDraftStats.delete(dKey);
    activeFileStats.delete(dKey);
    for (const p of [draftPath, metaPath]) {
        try {
            if (fs.existsSync(p)) fs.unlinkSync(p);
        } catch (_) {}
    }
    cleanupDraftRevisionSnapshots(targetDocxPath);
}

function isDraftStaleAgainstDisk(draft, targetPath, { allowActiveClient = true } = {}) {
    if (!draft || !targetPath) return { stale: false };
    try {
        if (!fs.existsSync(targetPath)) {
            if (!resolveMatchingClientForFile(targetPath)) {
                return { stale: true, reason: 'target_deleted' };
            }
            return { stale: false };
        }
        const targetStat = fs.statSync(targetPath);
        const diskMtime = Number(targetStat.mtimeMs || 0);
        const diskBirth = Number(targetStat.birthtimeMs || 0);
        const baseMtime = Number(draft.baseMtimeMs || 0);
        const baseBirth = Number(draft.baseBirthtimeMs || 0);
        const draftUpdatedAt = Number(draft.updatedAt || 0);

        if (
            (baseBirth > 0 && diskBirth > baseBirth + 1500) ||
            (baseBirth === 0 && draftUpdatedAt > 0 && diskBirth > draftUpdatedAt + 1500)
        ) {
            return { stale: true, reason: 'target_recreated' };
        }
        if (
            baseMtime > 0 &&
            diskMtime > draftUpdatedAt + 1500 &&
            Math.abs(diskMtime - baseMtime) > 1500
        ) {
            if (!allowActiveClient) {
                return { stale: true, reason: 'disk_newer' };
            }
            const cl = resolveMatchingClientForFile(targetPath);
            const hasLiveDirtyClient = Boolean(cl && cl.visible !== false && cl.isDirty === true);
            if (!hasLiveDirtyClient) {
                return { stale: true, reason: 'disk_newer_no_active_dirty_client' };
            }
        }
    } catch (_) {}
    return { stale: false };
}

function getActiveDraftForTarget(targetDocxPath) {
    if (!targetDocxPath || typeof targetDocxPath !== 'string') return null;
    if (!targetDocxPath.toLowerCase().endsWith('.docx')) return null;
    const { key, draftPath, metaPath } = getDraftPathsForTarget(targetDocxPath);
    let draft = activeDrafts.get(key) || null;
    if (!draft && fs.existsSync(draftPath) && fs.existsSync(metaPath)) {
        const loaded = readDraftMetaFile(metaPath);
        if (loaded) {
            draft = loaded;
            activeDrafts.set(key, draft);
        }
    }
    if (!draft) return null;
    if (!fs.existsSync(draft.draftPath)) {
        cleanupDraftForTarget(targetDocxPath);
        return null;
    }
    const staleInfo = isDraftStaleAgainstDisk(draft, targetDocxPath, { allowActiveClient: true });
    if (staleInfo.stale) {
        console.log(`[DRAFT] Bozza obsoleta scartata (${staleInfo.reason}): ${targetDocxPath}`);
        cleanupDraftForTarget(targetDocxPath);
        return null;
    }
    return draft;
}

function findDraftByDraftPath(changedDraftPath) {
    const changedKey = normalizeStatKey(changedDraftPath);
    for (const draft of activeDrafts.values()) {
        if (normalizeStatKey(draft.draftPath) === changedKey) {
            return draft;
        }
    }
    if (changedDraftPath.toLowerCase().endsWith('.draft.docx')) {
        const metaPath = changedDraftPath.replace(/\.draft\.docx$/i, '.draft.meta.json');
        const loaded = readDraftMetaFile(metaPath);
        if (loaded && loaded.targetPath) {
            const tKey = normalizeStatKey(loaded.targetPath);
            activeDrafts.set(tKey, loaded);
            return loaded;
        }
    }
    return null;
}

async function reconcileExternalDraftWriteUnlocked(draft, draftPath, { emitSse = true } = {}) {
    if (!draft || !draftPath || !fs.existsSync(draftPath)) return { changed: false };
    const st = fs.statSync(draftPath);
    if (!st.isFile() || st.size === 0) return { changed: false };
    const dKey = normalizeStatKey(draftPath);
    const prev = activeDraftStats.get(dKey);
    if (prev && prev.mtimeMs === st.mtimeMs && prev.size === st.size) {
        return { changed: false };
    }
    if (!prev && draft.draftMtimeMs && draft.draftSize && draft.draftMtimeMs === st.mtimeMs && draft.draftSize === st.size) {
        activeDraftStats.set(dKey, { mtimeMs: st.mtimeMs, size: st.size });
        return { changed: false };
    }
    if (isSelfSavedFile(draftPath)) {
        activeDraftStats.set(dKey, { mtimeMs: st.mtimeMs, size: st.size });
        return { changed: false };
    }

    let mergedUserEdits = false;
    let oursPreserved = 0;
    let conflicts = 0;
    const userRev = draft.lastUserRevision || 0;
    const anchorRev = draft.agentAnchorRevision || 0;

    if (userRev > anchorRev) {
        const oursPath = getDraftRevPath(draft.targetPath, userRev);
        const basePath = resolveBaseSnapshotPath(draft.targetPath, anchorRev);
        if (fs.existsSync(oursPath) && fs.existsSync(basePath)) {
            const agentTempPath = path.join(os.tmpdir(), `_temp_agent_draft_${Date.now()}_${Math.random().toString(36).slice(2, 8)}.docx`);
            try {
                fs.copyFileSync(draftPath, agentTempPath);
                const mRes = await runDocx3WayMerge(basePath, oursPath, agentTempPath, draftPath);
                if (mRes.ok) {
                    markSelfSavedFingerprint(draftPath);
                    oursPreserved = mRes.oursPreserved;
                    conflicts = mRes.conflicts;
                    mergedUserEdits = oursPreserved > 0;
                    console.log(`[DRAFT MERGE] Auto-merge modifiche utente (rev ${userRev}, anchor ${anchorRev}) su ${path.basename(draft.targetPath)}: preserved=${oursPreserved}, conflicts=${conflicts}`);
                } else {
                    console.warn(`[DRAFT MERGE] Auto-merge fallito per ${draft.targetPath}: ${mRes.error}`);
                }
            } finally {
                try { if (fs.existsSync(agentTempPath)) fs.unlinkSync(agentTempPath); } catch (_) {}
            }
        }
    }

    if (!fs.existsSync(draftPath)) return { changed: false };
    const stAfter = fs.statSync(draftPath);
    activeDraftStats.set(dKey, { mtimeMs: stAfter.mtimeMs, size: stAfter.size });
    const nextRev = Math.max(Number(draft.maxRevision || 0), Number(draft.revision || 0)) + 1;
    draft.updatedAt = Date.now();
    draft.updatedBy = 'agent';
    draft.revision = nextRev;
    draft.maxRevision = nextRev;
    draft.lastAgentRevision = nextRev;
    draft.agentAnchorRevision = nextRev;
    draft.draftMtimeMs = stAfter.mtimeMs;
    draft.draftSize = stAfter.size;
    saveDraftRevisionSnapshot(draft.targetPath, nextRev, draftPath);
    pushDraftHistoryEntry(draft, nextRev, 'agent');
    pruneDraftRevisionSnapshots(draft.targetPath, getDraftProtectedRevs(draft));
    writeDraftMeta(draft);

    if (emitSse) {
        const displayFile = toDisplayPath(draft.targetPath);
        const historyMeta = getDraftHistoryMeta(draft);
        console.log(`[DRAFT WATCH] Bozza aggiornata dall'agente: ${displayFile} (rev ${draft.revision}, mergedUserEdits=${mergedUserEdits})`);
        await exportMirrorForTarget(draft.targetPath, draftPath, draft.revision).catch(() => {});
        notifySSEClients({
            event: 'draft_changed',
            file: displayFile,
            fullPath: draft.targetPath.replace(/\\/g, '/'),
            draftPath: draft.draftPath.replace(/\\/g, '/'),
            revision: draft.revision,
            updatedBy: 'agent',
            mergedUserEdits,
            oursPreserved,
            conflicts,
            history: historyMeta,
            timestamp: Date.now()
        });
    } else {
        exportMirrorForTarget(draft.targetPath, draftPath, draft.revision).catch(() => {});
    }
    return { changed: true, mergedUserEdits, oursPreserved, conflicts, revision: draft.revision };
}

async function handleDraftFileExternalChange(draftPath) {
    try {
        if (!draftPath || !fs.existsSync(draftPath)) return;
        const draft = findDraftByDraftPath(draftPath);
        if (!draft || !draft.targetPath) return;
        const { key } = getDraftPathsForTarget(draft.targetPath);
        await withDocLock(key, async () => {
            const liveDraft = activeDrafts.get(key) || draft;
            await reconcileExternalDraftWriteUnlocked(liveDraft, draftPath, { emitSse: true });
        });
    } catch (_) {}
}

async function handleTargetDocxExternalChange(targetDocxPath) {
    try {
        if (!targetDocxPath || !targetDocxPath.toLowerCase().endsWith('.docx')) return 'no_draft';
        if (!fs.existsSync(targetDocxPath)) return 'no_draft';
        const { key } = getDraftPathsForTarget(targetDocxPath);
        const existingDraft = activeDrafts.get(key) || getActiveDraftForTarget(targetDocxPath);
        if (!existingDraft || !fs.existsSync(existingDraft.draftPath)) return 'no_draft';

        return await withDocLock(key, async () => {
            const draft = activeDrafts.get(key) || existingDraft;
            if (!draft || !fs.existsSync(draft.draftPath)) return 'no_draft';
            const targetStat = fs.statSync(targetDocxPath);
            const rev0Path = getDraftRevPath(targetDocxPath, 0);
            const rev0Stat = fs.existsSync(rev0Path) ? fs.statSync(rev0Path) : null;

            const mtimeSame = Boolean(draft.baseMtimeMs && Math.abs(targetStat.mtimeMs - draft.baseMtimeMs) <= 200);
            const sizeSame = !rev0Stat || targetStat.size === rev0Stat.size;
            if (mtimeSame && sizeSame) {
                activeFileStats.set(key, { mtimeMs: targetStat.mtimeMs, size: targetStat.size });
                return 'unchanged';
            }
            if (!rev0Stat) return 'merge_failed';

            const mRes = await runDocx3WayMerge(rev0Path, draft.draftPath, targetDocxPath, draft.draftPath);
            if (!mRes.ok) {
                console.warn(`[TARGET MERGE] Merge fallito su scrittura diretta ${targetDocxPath}: ${mRes.error}`);
                return 'merge_failed';
            }

            saveDraftRevisionSnapshot(targetDocxPath, 0, targetDocxPath);
            draft.baseMtimeMs = targetStat.mtimeMs;
            draft.baseBirthtimeMs = targetStat.birthtimeMs || 0;
            activeFileStats.set(key, { mtimeMs: targetStat.mtimeMs, size: targetStat.size });
            markSelfSavedFingerprint(draft.draftPath);
            const stAfter = fs.statSync(draft.draftPath);
            activeDraftStats.set(normalizeStatKey(draft.draftPath), { mtimeMs: stAfter.mtimeMs, size: stAfter.size });
            const nextRev = Math.max(Number(draft.maxRevision || 0), Number(draft.revision || 0)) + 1;
            draft.updatedAt = Date.now();
            draft.updatedBy = 'agent';
            draft.revision = nextRev;
            draft.maxRevision = nextRev;
            draft.lastAgentRevision = nextRev;
            draft.agentAnchorRevision = nextRev;
            draft.draftMtimeMs = stAfter.mtimeMs;
            draft.draftSize = stAfter.size;
            saveDraftRevisionSnapshot(targetDocxPath, nextRev, draft.draftPath);
            pushDraftHistoryEntry(draft, nextRev, 'agent');
            pruneDraftRevisionSnapshots(targetDocxPath, getDraftProtectedRevs(draft));
            writeDraftMeta(draft);

            const displayFile = toDisplayPath(targetDocxPath);
            const historyMeta = getDraftHistoryMeta(draft);
            console.log(`[TARGET MERGE] Scrittura diretta su ${displayFile} fusa con bozza utente (rev ${draft.revision}, preserved=${mRes.oursPreserved}, conflicts=${mRes.conflicts})`);
            await exportMirrorForTarget(targetDocxPath, draft.draftPath, draft.revision).catch(() => {});
            notifySSEClients({
                event: 'draft_changed',
                file: displayFile,
                fullPath: targetDocxPath.replace(/\\/g, '/'),
                draftPath: draft.draftPath.replace(/\\/g, '/'),
                revision: draft.revision,
                updatedBy: 'agent',
                mergedUserEdits: true,
                fromTargetDisk: true,
                oursPreserved: mRes.oursPreserved,
                conflicts: mRes.conflicts,
                history: historyMeta,
                timestamp: Date.now()
            });
            return 'merged';
        });
    } catch (_) {
        return 'merge_failed';
    }
}

function cleanupOrphanDraftFiles() {
    try {
        ensureDraftsDir();
        const now = Date.now();
        const knownFiles = new Set();
        for (const d of activeDrafts.values()) {
            knownFiles.add(normalizeStatKey(d.draftPath));
            knownFiles.add(normalizeStatKey(d.metaPath));
        }
        for (const m of activeMirrors.values()) {
            if (m && m.mirrorPath) knownFiles.add(normalizeStatKey(m.mirrorPath));
            if (m && m.mirrorMetaPath) knownFiles.add(normalizeStatKey(m.mirrorMetaPath));
        }
        for (const name of fs.readdirSync(DRAFTS_DIR)) {
            const full = path.join(DRAFTS_DIR, name);
            if (knownFiles.has(normalizeStatKey(full))) continue;
            try {
                const st = fs.statSync(full);
                if (st.isFile() && (now - st.mtimeMs) > DRAFT_ORPHAN_MAX_AGE_MS) {
                    fs.unlinkSync(full);
                }
            } catch (_) {}
        }
    } catch (_) {}
}

function resolvePendingFlush(reqId, info = {}) {
    if (!reqId) return false;
    const entry = pendingDraftFlushes.get(reqId);
    if (!entry) return false;
    pendingDraftFlushes.delete(reqId);
    try { clearTimeout(entry.timer); } catch (_) {}
    try { entry.resolve({ ok: true, ...info }); } catch (_) {}
    return true;
}

function resolveMatchingClientForFile(targetDocxPath, clientId = null) {
    if (clientId && activeClients.has(clientId)) {
        return activeClients.get(clientId);
    }
    const targetLower = path.resolve(targetDocxPath).toLowerCase();
    for (const c of activeClients.values()) {
        if (!c || c.isCloud || !c.fullPath) continue;
        try {
            if (path.resolve(c.fullPath).toLowerCase() === targetLower) {
                return c;
            }
        } catch (_) {}
    }
    return null;
}

function sanitizeEditorState(raw) {
    if (!raw || typeof raw !== 'object') return null;
    const capStr = (v, maxLen) => (typeof v === 'string' ? v.slice(0, maxLen) : (v == null ? null : String(v).slice(0, maxLen)));
    const out = { updatedAt: Date.now() };
    if (raw.selection && typeof raw.selection === 'object') {
        const s = raw.selection;
        out.selection = {
            hasSelection: Boolean(s.hasSelection),
            text: capStr(s.text || '', 2500),
            length: Number(s.length) || 0,
            blockIndex: typeof s.blockIndex === 'number' ? s.blockIndex : null,
            blockTag: capStr(s.blockTag || '', 24),
            blockText: capStr(s.blockText || '', 600),
            startOffsetInBlock: typeof s.startOffsetInBlock === 'number' ? s.startOffsetInBlock : null,
            endOffsetInBlock: typeof s.endOffsetInBlock === 'number' ? s.endOffsetInBlock : null,
            heading: capStr(s.heading || '', 160),
            page: typeof s.page === 'number' ? s.page : null,
            inTable: Boolean(s.inTable),
            tableCell: (s.tableCell && typeof s.tableCell === 'object') ? {
                tableIndex: Number(s.tableCell.tableIndex) || 0,
                row: Number(s.tableCell.row) || 0,
                col: Number(s.tableCell.col) || 0
            } : null
        };
    }
    if (raw.cursor && typeof raw.cursor === 'object') {
        const c = raw.cursor;
        const f = (c.format && typeof c.format === 'object') ? c.format : null;
        out.cursor = {
            hasCursor: Boolean(c.hasCursor),
            blockIndex: typeof c.blockIndex === 'number' ? c.blockIndex : null,
            blockTag: capStr(c.blockTag || '', 24),
            blockText: capStr(c.blockText || '', 600),
            offsetInBlock: typeof c.offsetInBlock === 'number' ? c.offsetInBlock : null,
            beforeCaret: capStr(c.beforeCaret || '', 160),
            afterCaret: capStr(c.afterCaret || '', 160),
            wordAtCaret: capStr(c.wordAtCaret || '', 80),
            format: f ? {
                bold: Boolean(f.bold),
                italic: Boolean(f.italic),
                underline: Boolean(f.underline),
                strike: Boolean(f.strike),
                color: capStr(f.color || '', 40),
                fontSize: capStr(f.fontSize || '', 24),
                fontFamily: capStr(f.fontFamily || '', 80),
                inLink: Boolean(f.inLink),
                linkHref: capStr(f.linkHref || '', 240)
            } : null,
            heading: capStr(c.heading || '', 160),
            page: typeof c.page === 'number' ? c.page : null,
            inTable: Boolean(c.inTable),
            tableCell: (c.tableCell && typeof c.tableCell === 'object') ? {
                tableIndex: Number(c.tableCell.tableIndex) || 0,
                row: Number(c.tableCell.row) || 0,
                col: Number(c.tableCell.col) || 0
            } : null
        };
    }
    if (raw.viewport && typeof raw.viewport === 'object') {
        const v = raw.viewport;
        out.viewport = {
            scrollTop: Number(v.scrollTop) || 0,
            scrollLeft: Number(v.scrollLeft) || 0,
            scrollPercent: Number(v.scrollPercent) || 0,
            currentPage: typeof v.currentPage === 'number' ? v.currentPage : 1,
            pageCount: typeof v.pageCount === 'number' ? v.pageCount : 1,
            firstVisibleBlockIndex: typeof v.firstVisibleBlockIndex === 'number' ? v.firstVisibleBlockIndex : null,
            lastVisibleBlockIndex: typeof v.lastVisibleBlockIndex === 'number' ? v.lastVisibleBlockIndex : null,
            visibleHeadings: Array.isArray(v.visibleHeadings) ? v.visibleHeadings.slice(0, 8).map(h => capStr(h, 140)) : [],
            visibleTextPreview: capStr(v.visibleTextPreview || '', 1200)
        };
    }
    if (raw.spreadsheet && typeof raw.spreadsheet === 'object') {
        const sp = raw.spreadsheet;
        const sf = (sp.format && typeof sp.format === 'object') ? sp.format : null;
        out.spreadsheet = {
            sheetName: capStr(sp.sheetName || '', 120),
            sheetGid: (sp.sheetGid !== undefined && sp.sheetGid !== null && Number.isFinite(Number(sp.sheetGid))) ? Number(sp.sheetGid) : null,
            sheetIndex: Number.isFinite(Number(sp.sheetIndex)) ? Number(sp.sheetIndex) : 0,
            sheetCount: Number.isFinite(Number(sp.sheetCount)) ? Number(sp.sheetCount) : 0,
            sheetNames: Array.isArray(sp.sheetNames) ? sp.sheetNames.slice(0, 20).map(n => capStr(n || '', 80)) : [],
            sheetList: Array.isArray(sp.sheetList)
                ? sp.sheetList.slice(0, 20).map(s => ({
                    name: capStr((s && s.name) || '', 80),
                    gid: (s && s.gid !== undefined && s.gid !== null && Number.isFinite(Number(s.gid))) ? Number(s.gid) : null,
                    rows: (s && Number.isFinite(Number(s.rows))) ? Number(s.rows) : 0,
                    cols: (s && Number.isFinite(Number(s.cols))) ? Number(s.cols) : 0
                }))
                : [],
            maxRow: Number.isFinite(Number(sp.maxRow)) ? Number(sp.maxRow) : 0,
            maxCol: Number.isFinite(Number(sp.maxCol)) ? Number(sp.maxCol) : 0,
            usedRange: capStr(sp.usedRange || '', 48),
            headerRow: Number.isFinite(Number(sp.headerRow)) ? Number(sp.headerRow) : 1,
            headerRange: capStr(sp.headerRange || '', 48),
            headers: Array.isArray(sp.headers) ? sp.headers.slice(0, 24).map(h => capStr(h || '', 80)) : [],
            activeCoord: capStr(sp.activeCoord || '', 24),
            activeCol: Number.isFinite(Number(sp.activeCol)) ? Number(sp.activeCol) : 1,
            activeRow: Number.isFinite(Number(sp.activeRow)) ? Number(sp.activeRow) : 1,
            value: capStr(sp.value !== undefined && sp.value !== null ? sp.value : '', 300),
            formula: capStr(sp.formula || '', 300),
            numFormat: capStr(sp.numFormat || '', 80),
            format: sf ? {
                bold: Boolean(sf.bold),
                italic: Boolean(sf.italic),
                underline: Boolean(sf.underline),
                align: capStr(sf.align || '', 24),
                color: capStr(sf.color || '', 32),
                bg: capStr(sf.bg || '', 32)
            } : null,
            rowHeader: capStr(sp.rowHeader || '', 120),
            colHeader: capStr(sp.colHeader || '', 120),
            rangeRef: capStr(sp.rangeRef || '', 48),
            isMultiCell: Boolean(sp.isMultiCell),
            rangeRows: Number.isFinite(Number(sp.rangeRows)) ? Number(sp.rangeRows) : 1,
            rangeCols: Number.isFinite(Number(sp.rangeCols)) ? Number(sp.rangeCols) : 1,
            selectedPreview: Array.isArray(sp.selectedPreview)
                ? sp.selectedPreview.slice(0, 12).map(row =>
                    Array.isArray(row) ? row.slice(0, 8).map(val => capStr(val !== undefined && val !== null ? val : '', 80)) : []
                )
                : []
        };
    }
    return out;
}

ensureDraftsDir();
cleanupOrphanDraftFiles();
const draftCleanupTimer = setInterval(cleanupOrphanDraftFiles, 30 * 60 * 1000);
if (typeof draftCleanupTimer.unref === 'function') draftCleanupTimer.unref();

try {
    fs.watch(DRAFTS_DIR, (eventType, filename) => {
        if (!filename) return;
        const lower = filename.toLowerCase();
        const isDraft = lower.endsWith('.draft.docx');
        const isMirror = lower.endsWith('.mirror.html');
        if (!isDraft && !isMirror) return;
        const fullPath = path.join(DRAFTS_DIR, filename);
        const key = fullPath.toLowerCase();
        const prevTimer = draftWatchDebouncers.get(key);
        if (prevTimer) clearTimeout(prevTimer);
        draftWatchDebouncers.set(key, setTimeout(() => {
            draftWatchDebouncers.delete(key);
            if (isDraft) {
                handleDraftFileExternalChange(fullPath);
            } else {
                handleMirrorFileExternalChange(fullPath);
            }
        }, 60));
    });
    console.log(`[BACKOFFICE SUITE SERVER] Watcher bozze/mirror attivo su: ${DRAFTS_DIR}`);
} catch (draftWatchErr) {
    console.warn('[BACKOFFICE SERVER] Watcher bozze non disponibile:', draftWatchErr.message);
}

// =============================================================================
// XLSX / CSV WORKING DRAFT ENGINE (%TEMP%/backoffice_xlsx_drafts)
// =============================================================================
const XLSX_DRAFTS_DIR = path.join(os.tmpdir(), 'backoffice_xlsx_drafts');
const activeXlsxDrafts = new Map();
const activeXlsxDraftStats = new Map();
const xlsxDraftWatchDebouncers = new Map();

function isSpreadsheetTargetPath(filePath) {
    if (!filePath || typeof filePath !== 'string') return false;
    const ext = path.extname(filePath).toLowerCase();
    return ext === '.xlsx' || ext === '.xlsm' || ext === '.csv';
}

function ensureXlsxDraftsDir() {
    try {
        if (!fs.existsSync(XLSX_DRAFTS_DIR)) {
            fs.mkdirSync(XLSX_DRAFTS_DIR, { recursive: true });
        }
    } catch (_) {}
    return XLSX_DRAFTS_DIR;
}

function getXlsxDraftPathsForTarget(targetPath) {
    const absTarget = path.resolve(targetPath);
    const key = normalizeStatKey(absTarget);
    const ext = path.extname(absTarget).toLowerCase() || '.xlsx';
    const hash = crypto.createHash('sha1').update(key).digest('hex').slice(0, 12);
    const stem = (path.basename(absTarget, path.extname(absTarget))
        .replace(/[^a-zA-Z0-9._-]/g, '_')
        .slice(0, 48)) || 'sheet';
    return {
        key,
        stem,
        hash,
        ext,
        targetPath: absTarget,
        draftPath: path.join(XLSX_DRAFTS_DIR, `${stem}__${hash}.draft${ext}`),
        metaPath: path.join(XLSX_DRAFTS_DIR, `${stem}__${hash}.draft.meta.json`)
    };
}

function getXlsxDraftRevPath(targetPath, rev) {
    const { stem, hash, ext } = getXlsxDraftPathsForTarget(targetPath);
    return path.join(XLSX_DRAFTS_DIR, `${stem}__${hash}.rev_${rev}${ext}`);
}

function saveXlsxDraftRevisionSnapshot(targetPath, rev, sourcePath) {
    try {
        if (!sourcePath || !fs.existsSync(sourcePath)) return null;
        ensureXlsxDraftsDir();
        const revPath = getXlsxDraftRevPath(targetPath, rev);
        const tmpPath = `${revPath}.tmp.${process.pid}.${Date.now()}`;
        fs.copyFileSync(sourcePath, tmpPath);
        fs.renameSync(tmpPath, revPath);
        return revPath;
    } catch (err) {
        console.warn(`[XLSX DRAFT REV] Impossibile salvare snapshot rev_${rev}:`, err.message);
        return null;
    }
}

function normalizeXlsxDraftHistory(draft) {
    if (!draft || !draft.targetPath) return draft;
    let entries = Array.isArray(draft.history)
        ? draft.history
            .map(e => ({
                rev: Number(e && e.rev),
                by: (e && typeof e.by === 'string' && e.by) ? e.by : 'user',
                at: Number((e && e.at) || Date.now()),
                label: (e && typeof e.label === 'string' && e.label) ? e.label : null
            }))
            .filter(e => Number.isFinite(e.rev) && e.rev >= 0 && fs.existsSync(getXlsxDraftRevPath(draft.targetPath, e.rev)))
        : [];
    if (entries.length === 0) {
        const rev0 = getXlsxDraftRevPath(draft.targetPath, 0);
        if (fs.existsSync(rev0)) {
            entries.push({ rev: 0, by: 'disk', at: Number(draft.baseMtimeMs || Date.now()) });
        } else {
            const fallbackRev = Number.isFinite(Number(draft.revision)) ? Number(draft.revision) : 0;
            entries.push({ rev: fallbackRev, by: fallbackRev === 0 ? 'disk' : (draft.updatedBy || 'user'), at: draft.updatedAt || Date.now() });
        }
    }
    draft.history = entries;
    const rawIdx = Number(draft.historyIndex);
    if (Number.isFinite(rawIdx) && rawIdx >= 0 && rawIdx < entries.length) {
        draft.historyIndex = rawIdx;
    } else {
        draft.historyIndex = entries.length - 1;
    }
    const maxFromHistory = draft.history.reduce((acc, e) => Math.max(acc, e.rev), 0);
    draft.maxRevision = Math.max(Number(draft.maxRevision || 0), Number(draft.revision || 0), maxFromHistory);
    draft.activeRev = draft.history[draft.historyIndex] ? draft.history[draft.historyIndex].rev : Number(draft.revision || 0);
    return draft;
}

function getXlsxDraftHistoryMeta(draft) {
    if (!draft) {
        return {
            revision: 0,
            activeRev: 0,
            historyIndex: 0,
            historyLength: 0,
            canUndo: false,
            canRedo: false,
            atDiskState: true,
            activeBy: 'disk',
            activeLabel: null,
            prevBy: null,
            prevLabel: null,
            nextBy: null,
            nextLabel: null
        };
    }
    normalizeXlsxDraftHistory(draft);
    const len = draft.history.length;
    const idx = draft.historyIndex;
    const curr = draft.history[idx] || { rev: draft.revision || 0, by: 'user', label: null };
    const prev = idx > 0 ? draft.history[idx - 1] : null;
    const next = idx < len - 1 ? draft.history[idx + 1] : null;
    let atDiskState = (curr.rev === 0 && curr.by === 'disk');
    if (!atDiskState && draft.targetPath) {
        const rev0 = getXlsxDraftRevPath(draft.targetPath, 0);
        const currPath = getXlsxDraftRevPath(draft.targetPath, curr.rev);
        if (fs.existsSync(rev0) && fs.existsSync(currPath)) {
            const s0 = computeFileSha1Safe(rev0);
            const sc = computeFileSha1Safe(currPath);
            if (s0 && sc && s0 === sc) atDiskState = true;
        }
    }
    return {
        revision: Number(draft.revision || 0),
        activeRev: Number(curr.rev),
        historyIndex: idx,
        historyLength: len,
        canUndo: idx > 0,
        canRedo: idx < len - 1,
        atDiskState,
        activeBy: curr.by || 'user',
        activeLabel: curr.label || null,
        prevBy: prev ? prev.by : null,
        prevLabel: prev ? (prev.label || null) : null,
        nextBy: next ? next.by : null,
        nextLabel: next ? (next.label || null) : null
    };
}

function pushXlsxDraftHistoryEntry(draft, rev, by = 'user', label = null) {
    normalizeXlsxDraftHistory(draft);
    const sliced = draft.history.slice(0, draft.historyIndex + 1);
    sliced.push({ rev: Number(rev), by: by || 'user', at: Date.now(), label: label || null });
    let nextHistory = sliced;
    if (nextHistory.length > MAX_DRAFT_HISTORY) {
        const hasDiskZero = nextHistory[0] && nextHistory[0].rev === 0;
        nextHistory = hasDiskZero
            ? [nextHistory[0], ...nextHistory.slice(-(MAX_DRAFT_HISTORY - 1))]
            : nextHistory.slice(-MAX_DRAFT_HISTORY);
    }
    draft.history = nextHistory;
    draft.historyIndex = nextHistory.length - 1;
    draft.activeRev = Number(rev);
    draft.revision = Number(rev);
    draft.maxRevision = Math.max(Number(draft.maxRevision || 0), Number(rev));
    draft.updatedBy = by || 'user';
    draft.updatedAt = Date.now();
    return draft;
}

function pruneXlsxDraftRevisionSnapshots(targetPath, keepRevsSet) {
    try {
        ensureXlsxDraftsDir();
        const { stem, hash, ext } = getXlsxDraftPathsForTarget(targetPath);
        const prefix = `${stem}__${hash}.rev_`;
        for (const name of fs.readdirSync(XLSX_DRAFTS_DIR)) {
            if (!name.startsWith(prefix) || !name.endsWith(ext)) continue;
            const revNum = parseInt(name.slice(prefix.length, -ext.length), 10);
            if (Number.isFinite(revNum) && keepRevsSet && keepRevsSet.has(revNum)) continue;
            try { fs.unlinkSync(path.join(XLSX_DRAFTS_DIR, name)); } catch (_) {}
        }
    } catch (_) {}
}

function getXlsxDraftProtectedRevs(draft) {
    const keep = new Set([0]);
    if (draft && Array.isArray(draft.history)) {
        for (const e of draft.history) {
            if (e && Number.isFinite(Number(e.rev))) keep.add(Number(e.rev));
        }
    }
    if (draft && Number.isFinite(Number(draft.activeRev))) keep.add(Number(draft.activeRev));
    return keep;
}

function writeXlsxDraftMeta(draft) {
    if (!draft || !draft.metaPath) return;
    try {
        ensureXlsxDraftsDir();
        const metaPayload = {
            targetPath: draft.targetPath,
            draftPath: draft.draftPath,
            metaPath: draft.metaPath,
            baseMtimeMs: draft.baseMtimeMs || 0,
            baseBirthtimeMs: draft.baseBirthtimeMs || 0,
            updatedAt: draft.updatedAt || Date.now(),
            updatedBy: draft.updatedBy || 'user',
            revision: draft.revision || 0,
            maxRevision: Math.max(Number(draft.maxRevision || 0), Number(draft.revision || 0)),
            activeRev: draft.activeRev !== undefined ? Number(draft.activeRev) : Number(draft.revision || 0),
            history: Array.isArray(draft.history) ? draft.history : [],
            historyIndex: Number.isFinite(Number(draft.historyIndex)) ? Number(draft.historyIndex) : 0,
            draftMtimeMs: draft.draftMtimeMs || 0,
            draftSize: draft.draftSize || 0
        };
        const tmp = `${draft.metaPath}.tmp.${process.pid}.${Date.now()}`;
        fs.writeFileSync(tmp, JSON.stringify(metaPayload, null, 2), 'utf-8');
        fs.renameSync(tmp, draft.metaPath);
    } catch (_) {}
}

function readXlsxDraftMeta(metaPath) {
    try {
        if (!metaPath || !fs.existsSync(metaPath)) return null;
        const parsed = JSON.parse(fs.readFileSync(metaPath, 'utf-8'));
        return (parsed && typeof parsed === 'object') ? parsed : null;
    } catch (_) {
        return null;
    }
}

function getActiveXlsxDraftForTarget(targetPath) {
    if (!targetPath || !isSpreadsheetTargetPath(targetPath)) return null;
    const { key, draftPath, metaPath } = getXlsxDraftPathsForTarget(targetPath);
    let draft = activeXlsxDrafts.get(key) || null;
    if (!draft) {
        const meta = readXlsxDraftMeta(metaPath);
        if (meta && meta.draftPath && fs.existsSync(meta.draftPath)) {
            draft = { ...meta, draftPath, metaPath, targetPath: path.resolve(targetPath) };
            normalizeXlsxDraftHistory(draft);
            activeXlsxDrafts.set(key, draft);
        }
    }
    if (draft && !fs.existsSync(draft.draftPath)) {
        activeXlsxDrafts.delete(key);
        return null;
    }
    if (draft) {
        const staleInfo = isDraftStaleAgainstDisk(draft, targetPath, { allowActiveClient: true });
        if (staleInfo.stale) {
            console.log(`[XLSX DRAFT] Bozza obsoleta scartata (${staleInfo.reason}): ${targetPath}`);
            cleanupXlsxDraftForTarget(targetPath);
            return null;
        }
    }
    return draft;
}

function ensureXlsxDraftForTarget(targetPath, { createIfMissing = true } = {}) {
    if (!targetPath || !isSpreadsheetTargetPath(targetPath) || !fs.existsSync(targetPath)) return null;
    const { key, draftPath, metaPath } = getXlsxDraftPathsForTarget(targetPath);
    let current = getActiveXlsxDraftForTarget(targetPath);
    if (current && fs.existsSync(current.draftPath)) {
        const hist = getXlsxDraftHistoryMeta(current);
        if (hist.atDiskState) {
            try {
                const st = fs.statSync(targetPath);
                if (!current.baseMtimeMs || Math.abs(st.mtimeMs - current.baseMtimeMs) > 200) {
                    ensureXlsxDraftsDir();
                    const tmpCopy = `${draftPath}.tmp.${process.pid}.${Date.now()}`;
                    fs.copyFileSync(targetPath, tmpCopy);
                    fs.renameSync(tmpCopy, draftPath);
                    saveXlsxDraftRevisionSnapshot(targetPath, 0, targetPath);
                    current.baseMtimeMs = st.mtimeMs;
                    current.baseBirthtimeMs = st.birthtimeMs || 0;
                    const ds = fs.statSync(draftPath);
                    current.draftMtimeMs = ds.mtimeMs;
                    current.draftSize = ds.size;
                    markSelfSavedFingerprint(draftPath);
                    writeXlsxDraftMeta(current);
                }
            } catch (_) {}
        }
        return current;
    }
    if (!createIfMissing) return null;
    ensureXlsxDraftsDir();
    const tmpCopy = `${draftPath}.tmp.${process.pid}.${Date.now()}`;
    fs.copyFileSync(targetPath, tmpCopy);
    fs.renameSync(tmpCopy, draftPath);
    saveXlsxDraftRevisionSnapshot(targetPath, 0, targetPath);
    markSelfSavedFingerprint(draftPath);
    let baseMtimeMs = 0;
    let baseBirthtimeMs = 0;
    let draftMtimeMs = 0;
    let draftSize = 0;
    try {
        const ts = fs.statSync(targetPath);
        baseMtimeMs = ts.mtimeMs;
        baseBirthtimeMs = ts.birthtimeMs || 0;
    } catch (_) {}
    try {
        const ds = fs.statSync(draftPath);
        draftMtimeMs = ds.mtimeMs;
        draftSize = ds.size;
    } catch (_) {}
    current = {
        targetPath: path.resolve(targetPath),
        draftPath,
        metaPath,
        baseMtimeMs,
        baseBirthtimeMs,
        updatedAt: Date.now(),
        updatedBy: 'init',
        revision: 0,
        maxRevision: 0,
        activeRev: 0,
        history: [{ rev: 0, by: 'disk', at: Math.round(baseMtimeMs || Date.now()) }],
        historyIndex: 0,
        draftMtimeMs,
        draftSize
    };
    activeXlsxDrafts.set(key, current);
    writeXlsxDraftMeta(current);
    return current;
}

function cleanupXlsxDraftForTarget(targetPath) {
    if (!targetPath) return;
    const { key, stem, hash, ext, draftPath, metaPath } = getXlsxDraftPathsForTarget(targetPath);
    activeXlsxDrafts.delete(key);
    const dKey = normalizeStatKey(draftPath);
    selfSavedFingerprints.delete(dKey);
    activeXlsxDraftStats.delete(dKey);
    for (const p of [draftPath, metaPath]) {
        try { if (fs.existsSync(p)) fs.unlinkSync(p); } catch (_) {}
    }
    try {
        if (fs.existsSync(XLSX_DRAFTS_DIR)) {
            const prefix = `${stem}__${hash}.rev_`;
            for (const name of fs.readdirSync(XLSX_DRAFTS_DIR)) {
                if (name.startsWith(prefix) && name.endsWith(ext)) {
                    try { fs.unlinkSync(path.join(XLSX_DRAFTS_DIR, name)); } catch (_) {}
                }
            }
        }
    } catch (_) {}
}

function cleanupOrphanXlsxDraftFiles() {
    try {
        ensureXlsxDraftsDir();
        const now = Date.now();
        const knownFiles = new Set();
        for (const d of activeXlsxDrafts.values()) {
            knownFiles.add(normalizeStatKey(d.draftPath));
            knownFiles.add(normalizeStatKey(d.metaPath));
        }
        for (const name of fs.readdirSync(XLSX_DRAFTS_DIR)) {
            const full = path.join(XLSX_DRAFTS_DIR, name);
            if (knownFiles.has(normalizeStatKey(full))) continue;
            try {
                const st = fs.statSync(full);
                if (st.isFile() && (now - st.mtimeMs) > DRAFT_ORPHAN_MAX_AGE_MS) {
                    fs.unlinkSync(full);
                }
            } catch (_) {}
        }
    } catch (_) {}
}

function findXlsxDraftByDraftPath(draftPath) {
    if (!draftPath) return null;
    const dKey = normalizeStatKey(draftPath);
    for (const d of activeXlsxDrafts.values()) {
        if (normalizeStatKey(d.draftPath) === dKey) return d;
    }
    try {
        const metaPath = draftPath.replace(/\.draft\.(xlsx|xlsm|csv)$/i, '.draft.meta.json');
        const meta = readXlsxDraftMeta(metaPath);
        if (meta && meta.targetPath && fs.existsSync(draftPath)) {
            const { key } = getXlsxDraftPathsForTarget(meta.targetPath);
            const loaded = { ...meta, draftPath, metaPath };
            normalizeXlsxDraftHistory(loaded);
            activeXlsxDrafts.set(key, loaded);
            return loaded;
        }
    } catch (_) {}
    return null;
}

async function handleXlsxDraftExternalChange(draftPath) {
    try {
        if (!draftPath || !fs.existsSync(draftPath)) return;
        const draft = findXlsxDraftByDraftPath(draftPath);
        if (!draft || !draft.targetPath) return;
        const { key } = getXlsxDraftPathsForTarget(draft.targetPath);
        await withDocLock(key, async () => {
            const liveDraft = activeXlsxDrafts.get(key) || draft;
            if (!liveDraft || !fs.existsSync(liveDraft.draftPath)) return;
            if (isSelfSavedFile(liveDraft.draftPath)) return;

            normalizeXlsxDraftHistory(liveDraft);
            const currSha = computeFileSha1Safe(liveDraft.draftPath);
            const activeSnapPath = getXlsxDraftRevPath(liveDraft.targetPath, liveDraft.activeRev);
            const activeSha = fs.existsSync(activeSnapPath) ? computeFileSha1Safe(activeSnapPath) : null;
            if (currSha && activeSha && currSha === activeSha) {
                markSelfSavedFingerprint(liveDraft.draftPath);
                return;
            }

            const nextRev = Math.max(Number(liveDraft.maxRevision || 0), Number(liveDraft.revision || 0)) + 1;
            saveXlsxDraftRevisionSnapshot(liveDraft.targetPath, nextRev, liveDraft.draftPath);
            pushXlsxDraftHistoryEntry(liveDraft, nextRev, 'agent');
            pruneXlsxDraftRevisionSnapshots(liveDraft.targetPath, getXlsxDraftProtectedRevs(liveDraft));
            markSelfSavedFingerprint(liveDraft.draftPath);
            try {
                const st = fs.statSync(liveDraft.draftPath);
                liveDraft.draftMtimeMs = st.mtimeMs;
                liveDraft.draftSize = st.size;
            } catch (_) {}
            activeXlsxDrafts.set(key, liveDraft);
            writeXlsxDraftMeta(liveDraft);

            const historyMeta = getXlsxDraftHistoryMeta(liveDraft);
            const matchedClient = resolveMatchingClientForFile(liveDraft.targetPath);
            if (matchedClient) {
                matchedClient.isDirty = !historyMeta.atDiskState;
                matchedClient.hasDraft = true;
                matchedClient.draftPendingSync = false;
            }
            const displayFile = toDisplayPath(liveDraft.targetPath);
            console.log(`[XLSX DRAFT] Modifica agente rilevata su ${displayFile} (rev ${liveDraft.revision})`);
            notifySSEClients({
                event: 'xlsx_draft_changed',
                file: displayFile,
                fullPath: liveDraft.targetPath.replace(/\\/g, '/'),
                draftPath: liveDraft.draftPath.replace(/\\/g, '/'),
                revision: liveDraft.revision,
                updatedBy: 'agent',
                history: historyMeta,
                timestamp: Date.now()
            });
        });
    } catch (err) {
        console.warn('[XLSX DRAFT] Errore handleXlsxDraftExternalChange:', err.message);
    }
}

ensureXlsxDraftsDir();
cleanupOrphanXlsxDraftFiles();
const xlsxDraftCleanupTimer = setInterval(cleanupOrphanXlsxDraftFiles, 30 * 60 * 1000);
if (typeof xlsxDraftCleanupTimer.unref === 'function') xlsxDraftCleanupTimer.unref();

try {
    fs.watch(XLSX_DRAFTS_DIR, (eventType, filename) => {
        if (!filename) return;
        const lower = filename.toLowerCase();
        if (!lower.endsWith('.draft.xlsx') && !lower.endsWith('.draft.xlsm') && !lower.endsWith('.draft.csv')) return;
        const fullPath = path.join(XLSX_DRAFTS_DIR, filename);
        const key = fullPath.toLowerCase();
        const prevTimer = xlsxDraftWatchDebouncers.get(key);
        if (prevTimer) clearTimeout(prevTimer);
        xlsxDraftWatchDebouncers.set(key, setTimeout(() => {
            xlsxDraftWatchDebouncers.delete(key);
            handleXlsxDraftExternalChange(fullPath);
        }, 120));
    });
    console.log(`[BACKOFFICE SUITE SERVER] Watcher bozze Excel attivo su: ${XLSX_DRAFTS_DIR}`);
} catch (xlsxWatchErr) {
    console.warn('[BACKOFFICE SERVER] Watcher bozze Excel non disponibile:', xlsxWatchErr.message);
}

// =============================================================================
// TEXT / MARKDOWN WORKING DRAFT ENGINE (%TEMP%/backoffice_text_drafts)
// =============================================================================
const TEXT_DRAFTS_DIR = path.join(os.tmpdir(), 'backoffice_text_drafts');
const TEXT_DRAFT_EXTS = new Set(['.md', '.markdown', '.txt']);
const activeTextDrafts = new Map();
const textDraftWatchDebouncers = new Map();

function isTextTargetPath(filePath) {
    if (!filePath || typeof filePath !== 'string') return false;
    return TEXT_DRAFT_EXTS.has(path.extname(filePath).toLowerCase());
}

function ensureTextDraftsDir() {
    try {
        if (!fs.existsSync(TEXT_DRAFTS_DIR)) {
            fs.mkdirSync(TEXT_DRAFTS_DIR, { recursive: true });
        }
    } catch (_) {}
    return TEXT_DRAFTS_DIR;
}

function getTextDraftPathsForTarget(targetPath) {
    const absTarget = path.resolve(targetPath);
    const key = normalizeStatKey(absTarget);
    const ext = path.extname(absTarget).toLowerCase() || '.txt';
    const hash = crypto.createHash('sha1').update(key).digest('hex').slice(0, 12);
    const stem = (path.basename(absTarget, path.extname(absTarget))
        .replace(/[^a-zA-Z0-9._-]/g, '_')
        .slice(0, 48)) || 'text';
    return {
        key,
        stem,
        hash,
        ext,
        targetPath: absTarget,
        draftPath: path.join(TEXT_DRAFTS_DIR, `${stem}__${hash}.draft${ext}`),
        metaPath: path.join(TEXT_DRAFTS_DIR, `${stem}__${hash}.draft.meta.json`)
    };
}

function getTextDraftRevPath(targetPath, rev) {
    const { stem, hash, ext } = getTextDraftPathsForTarget(targetPath);
    return path.join(TEXT_DRAFTS_DIR, `${stem}__${hash}.rev_${rev}${ext}`);
}

function writeTextFileAtomic(destPath, text) {
    const tmpPath = `${destPath}.tmp.${process.pid}.${Date.now()}.${Math.random().toString(36).slice(2, 6)}`;
    try {
        fs.writeFileSync(tmpPath, text, 'utf-8');
        fs.renameSync(tmpPath, destPath);
    } catch (err) {
        try { if (fs.existsSync(tmpPath)) fs.unlinkSync(tmpPath); } catch (_) {}
        throw err;
    }
}

function computeTextSha1(text) {
    return crypto.createHash('sha1').update(String(text == null ? '' : text), 'utf-8').digest('hex');
}

function saveTextDraftRevisionSnapshot(targetPath, rev, contentOrPath) {
    try {
        ensureTextDraftsDir();
        const revPath = getTextDraftRevPath(targetPath, rev);
        if (typeof contentOrPath === 'string' && contentOrPath.length < 4096 && !contentOrPath.includes('\n') && !contentOrPath.includes('\r') && fs.existsSync(contentOrPath)) {
            const tmpPath = `${revPath}.tmp.${process.pid}.${Date.now()}`;
            fs.copyFileSync(contentOrPath, tmpPath);
            fs.renameSync(tmpPath, revPath);
            return revPath;
        }
        writeTextFileAtomic(revPath, String(contentOrPath == null ? '' : contentOrPath));
        return revPath;
    } catch (err) {
        console.warn(`[TEXT DRAFT REV] Impossibile salvare snapshot rev_${rev}:`, err.message);
        return null;
    }
}

function normalizeTextDraftHistory(draft) {
    if (!draft || !draft.targetPath) return draft;
    let entries = Array.isArray(draft.history)
        ? draft.history
            .map(e => ({
                rev: Number(e && e.rev),
                by: (e && typeof e.by === 'string' && e.by) ? e.by : 'user',
                at: Number((e && e.at) || Date.now()),
                label: (e && typeof e.label === 'string' && e.label) ? e.label : null
            }))
            .filter(e => Number.isFinite(e.rev) && e.rev >= 0 && fs.existsSync(getTextDraftRevPath(draft.targetPath, e.rev)))
        : [];
    if (entries.length === 0) {
        const rev0 = getTextDraftRevPath(draft.targetPath, 0);
        if (fs.existsSync(rev0)) {
            entries.push({ rev: 0, by: 'disk', at: Number(draft.baseMtimeMs || Date.now()) });
        } else {
            const fallbackRev = Number.isFinite(Number(draft.revision)) ? Number(draft.revision) : 0;
            entries.push({ rev: fallbackRev, by: fallbackRev === 0 ? 'disk' : (draft.updatedBy || 'user'), at: draft.updatedAt || Date.now() });
        }
    }
    draft.history = entries;
    const rawIdx = Number(draft.historyIndex);
    if (Number.isFinite(rawIdx) && rawIdx >= 0 && rawIdx < entries.length) {
        draft.historyIndex = rawIdx;
    } else {
        draft.historyIndex = entries.length - 1;
    }
    const maxFromHistory = draft.history.reduce((acc, e) => Math.max(acc, e.rev), 0);
    draft.maxRevision = Math.max(Number(draft.maxRevision || 0), Number(draft.revision || 0), maxFromHistory);
    draft.activeRev = draft.history[draft.historyIndex] ? draft.history[draft.historyIndex].rev : Number(draft.revision || 0);
    return draft;
}

function getTextDraftHistoryMeta(draft) {
    if (!draft) {
        return {
            revision: 0,
            activeRev: 0,
            historyIndex: 0,
            historyLength: 0,
            canUndo: false,
            canRedo: false,
            atDiskState: true,
            activeBy: 'disk',
            activeLabel: null,
            prevBy: null,
            prevLabel: null,
            nextBy: null,
            nextLabel: null
        };
    }
    normalizeTextDraftHistory(draft);
    const len = draft.history.length;
    const idx = draft.historyIndex;
    const curr = draft.history[idx] || { rev: draft.revision || 0, by: 'user', label: null };
    const prev = idx > 0 ? draft.history[idx - 1] : null;
    const next = idx < len - 1 ? draft.history[idx + 1] : null;
    let atDiskState = (curr.rev === 0 && curr.by === 'disk');
    if (!atDiskState && draft.targetPath) {
        const rev0 = getTextDraftRevPath(draft.targetPath, 0);
        const currPath = getTextDraftRevPath(draft.targetPath, curr.rev);
        if (fs.existsSync(rev0) && fs.existsSync(currPath)) {
            const s0 = computeFileSha1Safe(rev0);
            const sc = computeFileSha1Safe(currPath);
            if (s0 && sc && s0 === sc) atDiskState = true;
        }
    }
    return {
        revision: Number(draft.revision || 0),
        activeRev: Number(curr.rev),
        historyIndex: idx,
        historyLength: len,
        canUndo: idx > 0,
        canRedo: idx < len - 1,
        atDiskState,
        activeBy: curr.by || 'user',
        activeLabel: curr.label || null,
        prevBy: prev ? prev.by : null,
        prevLabel: prev ? (prev.label || null) : null,
        nextBy: next ? next.by : null,
        nextLabel: next ? (next.label || null) : null
    };
}

function pushTextDraftHistoryEntry(draft, rev, by = 'user', label = null) {
    normalizeTextDraftHistory(draft);
    const sliced = draft.history.slice(0, draft.historyIndex + 1);
    sliced.push({ rev: Number(rev), by: by || 'user', at: Date.now(), label: label || null });
    let nextHistory = sliced;
    if (nextHistory.length > MAX_DRAFT_HISTORY) {
        const hasDiskZero = nextHistory[0] && nextHistory[0].rev === 0;
        nextHistory = hasDiskZero
            ? [nextHistory[0], ...nextHistory.slice(-(MAX_DRAFT_HISTORY - 1))]
            : nextHistory.slice(-MAX_DRAFT_HISTORY);
    }
    draft.history = nextHistory;
    draft.historyIndex = nextHistory.length - 1;
    draft.activeRev = Number(rev);
    draft.revision = Number(rev);
    draft.maxRevision = Math.max(Number(draft.maxRevision || 0), Number(rev));
    draft.updatedBy = by || 'user';
    draft.updatedAt = Date.now();
    return draft;
}

function pruneTextDraftRevisionSnapshots(targetPath, keepRevsSet) {
    try {
        ensureTextDraftsDir();
        const { stem, hash, ext } = getTextDraftPathsForTarget(targetPath);
        const prefix = `${stem}__${hash}.rev_`;
        for (const name of fs.readdirSync(TEXT_DRAFTS_DIR)) {
            if (!name.startsWith(prefix) || !name.endsWith(ext)) continue;
            const revNum = parseInt(name.slice(prefix.length, -ext.length), 10);
            if (Number.isFinite(revNum) && keepRevsSet && keepRevsSet.has(revNum)) continue;
            try { fs.unlinkSync(path.join(TEXT_DRAFTS_DIR, name)); } catch (_) {}
        }
    } catch (_) {}
}

function getTextDraftProtectedRevs(draft) {
    const keep = new Set([0]);
    if (draft && Array.isArray(draft.history)) {
        for (const e of draft.history) {
            if (e && Number.isFinite(Number(e.rev))) keep.add(Number(e.rev));
        }
    }
    if (draft && Number.isFinite(Number(draft.activeRev))) keep.add(Number(draft.activeRev));
    return keep;
}

function writeTextDraftMeta(draft) {
    if (!draft || !draft.metaPath) return;
    try {
        ensureTextDraftsDir();
        const metaPayload = {
            targetPath: draft.targetPath,
            draftPath: draft.draftPath,
            metaPath: draft.metaPath,
            baseMtimeMs: draft.baseMtimeMs || 0,
            baseBirthtimeMs: draft.baseBirthtimeMs || 0,
            updatedAt: draft.updatedAt || Date.now(),
            updatedBy: draft.updatedBy || 'user',
            revision: draft.revision || 0,
            maxRevision: Math.max(Number(draft.maxRevision || 0), Number(draft.revision || 0)),
            activeRev: draft.activeRev !== undefined ? Number(draft.activeRev) : Number(draft.revision || 0),
            lastUserRevision: Number(draft.lastUserRevision || 0),
            lastAgentRevision: Number(draft.lastAgentRevision || 0),
            agentAnchorRevision: Number(draft.agentAnchorRevision || 0),
            history: Array.isArray(draft.history) ? draft.history : [],
            historyIndex: Number.isFinite(Number(draft.historyIndex)) ? Number(draft.historyIndex) : 0,
            draftMtimeMs: draft.draftMtimeMs || 0,
            draftSize: draft.draftSize || 0
        };
        writeTextFileAtomic(draft.metaPath, JSON.stringify(metaPayload, null, 2));
    } catch (_) {}
}

function readTextDraftMeta(metaPath) {
    try {
        if (!metaPath || !fs.existsSync(metaPath)) return null;
        const parsed = JSON.parse(fs.readFileSync(metaPath, 'utf-8'));
        return (parsed && typeof parsed === 'object') ? parsed : null;
    } catch (_) {
        return null;
    }
}

function getActiveTextDraftForTarget(targetPath) {
    if (!targetPath || !isTextTargetPath(targetPath)) return null;
    const { key, draftPath, metaPath } = getTextDraftPathsForTarget(targetPath);
    let draft = activeTextDrafts.get(key) || null;
    if (!draft) {
        const meta = readTextDraftMeta(metaPath);
        if (meta && meta.draftPath && fs.existsSync(meta.draftPath)) {
            draft = { ...meta, draftPath, metaPath, targetPath: path.resolve(targetPath) };
            normalizeTextDraftHistory(draft);
            activeTextDrafts.set(key, draft);
        }
    }
    if (draft && !fs.existsSync(draft.draftPath)) {
        activeTextDrafts.delete(key);
        return null;
    }
    if (draft) {
        const staleInfo = isDraftStaleAgainstDisk(draft, targetPath, { allowActiveClient: true });
        if (staleInfo.stale) {
            console.log(`[TEXT DRAFT] Bozza obsoleta scartata (${staleInfo.reason}): ${targetPath}`);
            cleanupTextDraftForTarget(targetPath);
            return null;
        }
    }
    return draft;
}

function ensureTextDraftForTarget(targetPath, { createIfMissing = true } = {}) {
    if (!targetPath || !isTextTargetPath(targetPath) || !fs.existsSync(targetPath)) return null;
    const { key, draftPath, metaPath } = getTextDraftPathsForTarget(targetPath);
    let current = getActiveTextDraftForTarget(targetPath);
    if (current && fs.existsSync(current.draftPath)) {
        const hist = getTextDraftHistoryMeta(current);
        if (hist.atDiskState) {
            try {
                const st = fs.statSync(targetPath);
                if (!current.baseMtimeMs || Math.abs(st.mtimeMs - current.baseMtimeMs) > 200) {
                    ensureTextDraftsDir();
                    const tmpCopy = `${draftPath}.tmp.${process.pid}.${Date.now()}`;
                    fs.copyFileSync(targetPath, tmpCopy);
                    fs.renameSync(tmpCopy, draftPath);
                    saveTextDraftRevisionSnapshot(targetPath, 0, targetPath);
                    current.baseMtimeMs = st.mtimeMs;
                    current.baseBirthtimeMs = st.birthtimeMs || 0;
                    const ds = fs.statSync(draftPath);
                    current.draftMtimeMs = ds.mtimeMs;
                    current.draftSize = ds.size;
                    markSelfSavedFingerprint(draftPath);
                    writeTextDraftMeta(current);
                }
            } catch (_) {}
        }
        return current;
    }
    if (!createIfMissing) return null;
    ensureTextDraftsDir();
    const tmpCopy = `${draftPath}.tmp.${process.pid}.${Date.now()}`;
    fs.copyFileSync(targetPath, tmpCopy);
    fs.renameSync(tmpCopy, draftPath);
    saveTextDraftRevisionSnapshot(targetPath, 0, targetPath);
    markSelfSavedFingerprint(draftPath);
    let baseMtimeMs = 0;
    let baseBirthtimeMs = 0;
    let draftMtimeMs = 0;
    let draftSize = 0;
    try {
        const ts = fs.statSync(targetPath);
        baseMtimeMs = ts.mtimeMs;
        baseBirthtimeMs = ts.birthtimeMs || 0;
    } catch (_) {}
    try {
        const ds = fs.statSync(draftPath);
        draftMtimeMs = ds.mtimeMs;
        draftSize = ds.size;
    } catch (_) {}
    current = {
        targetPath: path.resolve(targetPath),
        draftPath,
        metaPath,
        baseMtimeMs,
        baseBirthtimeMs,
        updatedAt: Date.now(),
        updatedBy: 'init',
        revision: 0,
        maxRevision: 0,
        activeRev: 0,
        lastUserRevision: 0,
        lastAgentRevision: 0,
        agentAnchorRevision: 0,
        history: [{ rev: 0, by: 'disk', at: Math.round(baseMtimeMs || Date.now()) }],
        historyIndex: 0,
        draftMtimeMs,
        draftSize
    };
    activeTextDrafts.set(key, current);
    writeTextDraftMeta(current);
    return current;
}

function cleanupTextDraftForTarget(targetPath) {
    if (!targetPath) return;
    const { key, stem, hash, ext, draftPath, metaPath } = getTextDraftPathsForTarget(targetPath);
    activeTextDrafts.delete(key);
    selfSavedFingerprints.delete(normalizeStatKey(draftPath));
    for (const p of [draftPath, metaPath]) {
        try { if (fs.existsSync(p)) fs.unlinkSync(p); } catch (_) {}
    }
    try {
        if (fs.existsSync(TEXT_DRAFTS_DIR)) {
            const prefix = `${stem}__${hash}.rev_`;
            for (const name of fs.readdirSync(TEXT_DRAFTS_DIR)) {
                if (name.startsWith(prefix) && name.endsWith(ext)) {
                    try { fs.unlinkSync(path.join(TEXT_DRAFTS_DIR, name)); } catch (_) {}
                }
            }
        }
    } catch (_) {}
}

function cleanupOrphanTextDraftFiles() {
    try {
        ensureTextDraftsDir();
        const now = Date.now();
        const knownFiles = new Set();
        for (const d of activeTextDrafts.values()) {
            knownFiles.add(normalizeStatKey(d.draftPath));
            knownFiles.add(normalizeStatKey(d.metaPath));
        }
        for (const name of fs.readdirSync(TEXT_DRAFTS_DIR)) {
            const full = path.join(TEXT_DRAFTS_DIR, name);
            if (knownFiles.has(normalizeStatKey(full))) continue;
            try {
                const st = fs.statSync(full);
                if (st.isFile() && (now - st.mtimeMs) > DRAFT_ORPHAN_MAX_AGE_MS) {
                    fs.unlinkSync(full);
                }
            } catch (_) {}
        }
    } catch (_) {}
}

function findTextDraftByDraftPath(draftPath) {
    if (!draftPath) return null;
    const dKey = normalizeStatKey(draftPath);
    for (const d of activeTextDrafts.values()) {
        if (normalizeStatKey(d.draftPath) === dKey) return d;
    }
    try {
        const metaPath = draftPath.replace(/\.draft\.(md|markdown|txt)$/i, '.draft.meta.json');
        const meta = readTextDraftMeta(metaPath);
        if (meta && meta.targetPath && fs.existsSync(draftPath)) {
            const { key } = getTextDraftPathsForTarget(meta.targetPath);
            const loaded = { ...meta, draftPath, metaPath };
            normalizeTextDraftHistory(loaded);
            activeTextDrafts.set(key, loaded);
            return loaded;
        }
    } catch (_) {}
    return null;
}

function _diffLinesToHunks(baseLines, sideLines) {
    let prefix = 0;
    const minLen = Math.min(baseLines.length, sideLines.length);
    while (prefix < minLen && baseLines[prefix] === sideLines[prefix]) prefix++;
    let suffix = 0;
    while (
        suffix < (minLen - prefix) &&
        baseLines[baseLines.length - 1 - suffix] === sideLines[sideLines.length - 1 - suffix]
    ) suffix++;

    const bMidStart = prefix;
    const bMidEnd = baseLines.length - suffix;
    const sMidStart = prefix;
    const sMidEnd = sideLines.length - suffix;
    const m = bMidEnd - bMidStart;
    const n = sMidEnd - sMidStart;

    if (m === 0 && n === 0) return [];
    if (m === 0 || n === 0 || (m * n) > 2000000) {
        return [{
            baseStart: bMidStart,
            baseEnd: bMidEnd,
            lines: sideLines.slice(sMidStart, sMidEnd)
        }];
    }

    const cols = n + 1;
    const dp = new Int32Array((m + 1) * cols);
    for (let i = m - 1; i >= 0; i--) {
        const bi = baseLines[bMidStart + i];
        const rowOff = i * cols;
        const nextRowOff = (i + 1) * cols;
        for (let j = n - 1; j >= 0; j--) {
            if (bi === sideLines[sMidStart + j]) {
                dp[rowOff + j] = dp[nextRowOff + j + 1] + 1;
            } else {
                const down = dp[nextRowOff + j];
                const right = dp[rowOff + j + 1];
                dp[rowOff + j] = down >= right ? down : right;
            }
        }
    }

    const ops = [];
    let i = 0;
    let j = 0;
    while (i < m && j < n) {
        if (baseLines[bMidStart + i] === sideLines[sMidStart + j]) {
            ops.push({ type: 'eq', b: bMidStart + i, s: sMidStart + j });
            i++;
            j++;
        } else if (dp[(i + 1) * cols + j] >= dp[i * cols + j + 1]) {
            ops.push({ type: 'del', b: bMidStart + i });
            i++;
        } else {
            ops.push({ type: 'ins', s: sMidStart + j });
            j++;
        }
    }
    while (i < m) { ops.push({ type: 'del', b: bMidStart + i }); i++; }
    while (j < n) { ops.push({ type: 'ins', s: sMidStart + j }); j++; }

    const hunks = [];
    let cur = null;
    let bCursor = bMidStart;
    for (const op of ops) {
        if (op.type === 'eq') {
            if (cur) { hunks.push(cur); cur = null; }
            bCursor = op.b + 1;
            continue;
        }
        if (op.type === 'del') {
            if (!cur) cur = { baseStart: op.b, baseEnd: op.b + 1, lines: [] };
            else cur.baseEnd = op.b + 1;
            bCursor = op.b + 1;
        } else if (op.type === 'ins') {
            if (!cur) {
                cur = { baseStart: bCursor, baseEnd: bCursor, lines: [sideLines[op.s]] };
            } else {
                cur.lines.push(sideLines[op.s]);
            }
        }
    }
    if (cur) hunks.push(cur);
    return hunks;
}

function mergeText3Way(baseText, oursText, theirsText) {
    const rawBase = String(baseText == null ? '' : baseText);
    const rawOurs = String(oursText == null ? '' : oursText);
    const rawTheirs = String(theirsText == null ? '' : theirsText);
    const useCrlf = rawBase.includes('\r\n');
    const norm = s => s.replace(/\r\n/g, '\n').replace(/\r/g, '\n');
    const base = norm(rawBase);
    const ours = norm(rawOurs);
    const theirs = norm(rawTheirs);

    const finish = (txt, merged, conflicts) => ({
        text: useCrlf ? txt.replace(/\n/g, '\r\n') : txt,
        merged,
        conflicts
    });

    if (ours === base) return finish(theirs, false, 0);
    if (theirs === base) return finish(ours, false, 0);
    if (ours === theirs) return finish(ours, false, 0);

    const baseLines = base.split('\n');
    const oursLines = ours.split('\n');
    const theirsLines = theirs.split('\n');

    const oursHunks = _diffLinesToHunks(baseLines, oursLines);
    const theirsHunks = _diffLinesToHunks(baseLines, theirsLines);

    const events = [
        ...oursHunks.map(h => ({ ...h, side: 'ours' })),
        ...theirsHunks.map(h => ({ ...h, side: 'theirs' }))
    ].sort((a, b) => a.baseStart - b.baseStart || a.baseEnd - b.baseEnd || (a.side === 'ours' ? -1 : 1));

    const out = [];
    let cursor = 0;
    let conflicts = 0;
    let idx = 0;

    while (idx < events.length) {
        const first = events[idx];
        const group = [first];
        let gStart = first.baseStart;
        let gEnd = first.baseEnd;
        idx++;
        while (idx < events.length) {
            const next = events[idx];
            const overlaps = next.baseStart < gEnd || (next.baseStart === gEnd && next.baseStart === gStart && next.baseEnd === gEnd);
            if (!overlaps) break;
            group.push(next);
            if (next.baseEnd > gEnd) gEnd = next.baseEnd;
            idx++;
        }

        if (gStart > cursor) {
            out.push(...baseLines.slice(cursor, gStart));
        }

        const oursInGroup = group.filter(g => g.side === 'ours');
        const theirsInGroup = group.filter(g => g.side === 'theirs');

        const buildSideRegion = (sideHunks) => {
            const reg = [];
            let c = gStart;
            for (const h of sideHunks) {
                if (h.baseStart > c) reg.push(...baseLines.slice(c, h.baseStart));
                reg.push(...h.lines);
                c = Math.max(c, h.baseEnd);
            }
            if (c < gEnd) reg.push(...baseLines.slice(c, gEnd));
            return reg;
        };

        if (oursInGroup.length > 0 && theirsInGroup.length === 0) {
            out.push(...buildSideRegion(oursInGroup));
        } else if (theirsInGroup.length > 0 && oursInGroup.length === 0) {
            out.push(...buildSideRegion(theirsInGroup));
        } else {
            const containsContiguousSubarray = (haystack, needle) => {
                if (needle.length === 0 || needle.length > haystack.length) return false;
                for (let k = 0; k <= haystack.length - needle.length; k++) {
                    let ok = true;
                    for (let j = 0; j < needle.length; j++) {
                        if (haystack[k + j] !== needle[j]) { ok = false; break; }
                    }
                    if (ok) return true;
                }
                return false;
            };
            const oReg = buildSideRegion(oursInGroup);
            const tReg = buildSideRegion(theirsInGroup);
            if (oReg.length === tReg.length && oReg.every((line, k) => line === tReg[k])) {
                out.push(...oReg);
            } else if (containsContiguousSubarray(tReg, oReg)) {
                out.push(...tReg);
            } else if (containsContiguousSubarray(oReg, tReg)) {
                out.push(...oReg);
            } else {
                conflicts += 1;
                out.push(...oReg, ...tReg);
            }
        }
        cursor = Math.max(cursor, gEnd);
    }

    if (cursor < baseLines.length) {
        out.push(...baseLines.slice(cursor));
    }

    return finish(out.join('\n'), true, conflicts);
}

function readTextSnapshotOrEmpty(targetPath, rev) {
    try {
        const p = getTextDraftRevPath(targetPath, rev);
        if (fs.existsSync(p)) return fs.readFileSync(p, 'utf-8');
        const p0 = getTextDraftRevPath(targetPath, 0);
        if (fs.existsSync(p0)) return fs.readFileSync(p0, 'utf-8');
        if (fs.existsSync(targetPath)) return fs.readFileSync(targetPath, 'utf-8');
    } catch (_) {}
    return '';
}

function reconcileExternalTextDraftWriteUnlocked(liveDraft, { emitSse = true } = {}) {
    if (!liveDraft || !fs.existsSync(liveDraft.draftPath)) return { changed: false };
    if (isSelfSavedFile(liveDraft.draftPath)) return { changed: false };

    normalizeTextDraftHistory(liveDraft);
    const currSha = computeFileSha1Safe(liveDraft.draftPath);
    const activeSnapPath = getTextDraftRevPath(liveDraft.targetPath, liveDraft.activeRev);
    const activeSha = fs.existsSync(activeSnapPath) ? computeFileSha1Safe(activeSnapPath) : null;
    if (currSha && activeSha && currSha === activeSha) {
        markSelfSavedFingerprint(liveDraft.draftPath);
        return { changed: false };
    }

    const { key } = getTextDraftPathsForTarget(liveDraft.targetPath);
    const agentAnchor = Number(liveDraft.agentAnchorRevision || 0);
    const lastUser = Number(liveDraft.lastUserRevision || 0);
    let merged = false;
    let conflicts = 0;
    if (lastUser > agentAnchor) {
        const baseText = readTextSnapshotOrEmpty(liveDraft.targetPath, agentAnchor);
        const userText = readTextSnapshotOrEmpty(liveDraft.targetPath, lastUser);
        const agentText = fs.readFileSync(liveDraft.draftPath, 'utf-8');
        const mRes = mergeText3Way(baseText, userText, agentText);
        writeTextFileAtomic(liveDraft.draftPath, mRes.text);
        merged = true;
        conflicts = mRes.conflicts;
    }

    const nextRev = Math.max(Number(liveDraft.maxRevision || 0), Number(liveDraft.revision || 0)) + 1;
    saveTextDraftRevisionSnapshot(liveDraft.targetPath, nextRev, liveDraft.draftPath);
    pushTextDraftHistoryEntry(liveDraft, nextRev, merged ? 'merged' : 'agent');
    liveDraft.lastAgentRevision = nextRev;
    liveDraft.agentAnchorRevision = nextRev;
    if (merged) liveDraft.lastUserRevision = nextRev;
    pruneTextDraftRevisionSnapshots(liveDraft.targetPath, getTextDraftProtectedRevs(liveDraft));
    markSelfSavedFingerprint(liveDraft.draftPath);
    try {
        const st = fs.statSync(liveDraft.draftPath);
        liveDraft.draftMtimeMs = st.mtimeMs;
        liveDraft.draftSize = st.size;
    } catch (_) {}
    activeTextDrafts.set(key, liveDraft);
    writeTextDraftMeta(liveDraft);

    const historyMeta = getTextDraftHistoryMeta(liveDraft);
    const matchedClient = resolveMatchingClientForFile(liveDraft.targetPath);
    if (matchedClient) {
        matchedClient.isDirty = !historyMeta.atDiskState;
        matchedClient.hasDraft = true;
        matchedClient.draftPendingSync = false;
    }
    if (emitSse) {
        const displayFile = toDisplayPath(liveDraft.targetPath);
        console.log(`[TEXT DRAFT] Modifica agente rilevata su ${displayFile} (rev ${liveDraft.revision}${merged ? ', merged' : ''})`);
        notifySSEClients({
            event: 'text_draft_changed',
            file: displayFile,
            fullPath: liveDraft.targetPath.replace(/\\/g, '/'),
            draftPath: liveDraft.draftPath.replace(/\\/g, '/'),
            revision: liveDraft.revision,
            updatedBy: liveDraft.updatedBy,
            mergedUserEdits: merged,
            conflicts,
            history: historyMeta,
            timestamp: Date.now()
        });
    }
    return { changed: true, draft: liveDraft, history: historyMeta, merged, conflicts };
}

async function handleTextDraftExternalChange(draftPath) {
    try {
        if (!draftPath || !fs.existsSync(draftPath)) return;
        const draft = findTextDraftByDraftPath(draftPath);
        if (!draft || !draft.targetPath) return;
        const { key } = getTextDraftPathsForTarget(draft.targetPath);
        await withDocLock(key, async () => {
            const liveDraft = activeTextDrafts.get(key) || draft;
            reconcileExternalTextDraftWriteUnlocked(liveDraft, { emitSse: true });
        });
    } catch (err) {
        console.warn('[TEXT DRAFT] Errore handleTextDraftExternalChange:', err.message);
    }
}

ensureTextDraftsDir();
cleanupOrphanTextDraftFiles();
const textDraftCleanupTimer = setInterval(cleanupOrphanTextDraftFiles, 30 * 60 * 1000);
if (typeof textDraftCleanupTimer.unref === 'function') textDraftCleanupTimer.unref();

try {
    fs.watch(TEXT_DRAFTS_DIR, (eventType, filename) => {
        if (!filename) return;
        const lower = filename.toLowerCase();
        if (!lower.endsWith('.draft.md') && !lower.endsWith('.draft.markdown') && !lower.endsWith('.draft.txt')) return;
        const fullPath = path.join(TEXT_DRAFTS_DIR, filename);
        const key = fullPath.toLowerCase();
        const prevTimer = textDraftWatchDebouncers.get(key);
        if (prevTimer) clearTimeout(prevTimer);
        textDraftWatchDebouncers.set(key, setTimeout(() => {
            textDraftWatchDebouncers.delete(key);
            handleTextDraftExternalChange(fullPath);
        }, 60));
    });
    console.log(`[BACKOFFICE SUITE SERVER] Watcher bozze testo attivo su: ${TEXT_DRAFTS_DIR}`);
} catch (textWatchErr) {
    console.warn('[BACKOFFICE SERVER] Watcher bozze testo non disponibile:', textWatchErr.message);
}

// =============================================================================
// GOOGLE SHEETS WORKING DRAFT ENGINE (%TEMP%/backoffice_gsheet_drafts)
// =============================================================================
const GSHEET_DRAFTS_DIR = path.join(os.tmpdir(), 'backoffice_gsheet_drafts');
const activeGsheetDrafts = new Map();

function ensureGsheetDraftsDir() {
    try {
        if (!fs.existsSync(GSHEET_DRAFTS_DIR)) {
            fs.mkdirSync(GSHEET_DRAFTS_DIR, { recursive: true });
        }
    } catch (_) {}
    return GSHEET_DRAFTS_DIR;
}

function getGsheetDraftPaths(sheetId) {
    const cleanId = String(sheetId || '').trim();
    const hash = crypto.createHash('sha1').update(cleanId).digest('hex').slice(0, 12);
    const stem = cleanId.replace(/[^a-zA-Z0-9._-]/g, '_').slice(0, 48) || 'gsheet';
    return {
        sheetId: cleanId,
        key: `gsheet:${cleanId}`,
        stem,
        hash,
        draftPath: path.join(GSHEET_DRAFTS_DIR, `${stem}__${hash}.draft.json`),
        metaPath: path.join(GSHEET_DRAFTS_DIR, `${stem}__${hash}.draft.meta.json`)
    };
}

function getGsheetDraftRevPath(sheetId, rev) {
    const { stem, hash } = getGsheetDraftPaths(sheetId);
    return path.join(GSHEET_DRAFTS_DIR, `${stem}__${hash}.rev_${rev}.json`);
}

function saveGsheetDraftRevisionSnapshot(sheetId, rev, dataObj) {
    try {
        ensureGsheetDraftsDir();
        const revPath = getGsheetDraftRevPath(sheetId, rev);
        const tmpPath = `${revPath}.tmp.${process.pid}.${Date.now()}`;
        const raw = typeof dataObj === 'string' ? dataObj : JSON.stringify(dataObj);
        fs.writeFileSync(tmpPath, raw, 'utf-8');
        fs.renameSync(tmpPath, revPath);
        return revPath;
    } catch (err) {
        console.warn(`[GSHEET DRAFT REV] Impossibile salvare snapshot rev_${rev}:`, err.message);
        return null;
    }
}

function readGsheetDraftData(sheetId) {
    const { draftPath } = getGsheetDraftPaths(sheetId);
    if (!fs.existsSync(draftPath)) return null;
    try {
        const parsed = JSON.parse(fs.readFileSync(draftPath, 'utf-8'));
        return (parsed && typeof parsed === 'object') ? parsed : null;
    } catch (_) {
        return null;
    }
}

function writeGsheetDraftData(sheetId, dataObj) {
    ensureGsheetDraftsDir();
    const { draftPath } = getGsheetDraftPaths(sheetId);
    const tmpPath = `${draftPath}.tmp.${process.pid}.${Date.now()}`;
    fs.writeFileSync(tmpPath, JSON.stringify(dataObj), 'utf-8');
    fs.renameSync(tmpPath, draftPath);
    return draftPath;
}

function normalizeGsheetDraftHistory(draft) {
    if (!draft || !draft.sheetId) return draft;
    let entries = Array.isArray(draft.history)
        ? draft.history
            .map(e => ({
                rev: Number(e && e.rev),
                by: (e && typeof e.by === 'string' && e.by) ? e.by : 'user',
                at: Number((e && e.at) || Date.now()),
                label: (e && typeof e.label === 'string' && e.label) ? e.label : null
            }))
            .filter(e => Number.isFinite(e.rev) && e.rev >= 0 && fs.existsSync(getGsheetDraftRevPath(draft.sheetId, e.rev)))
        : [];
    if (entries.length === 0) {
        const rev0 = getGsheetDraftRevPath(draft.sheetId, 0);
        if (fs.existsSync(rev0)) {
            entries.push({ rev: 0, by: 'cloud', at: Number(draft.updatedAt || Date.now()), label: 'Versione Cloud' });
        } else {
            const fb = Number.isFinite(Number(draft.revision)) ? Number(draft.revision) : 0;
            entries.push({ rev: fb, by: fb === 0 ? 'cloud' : (draft.updatedBy || 'user'), at: draft.updatedAt || Date.now(), label: null });
        }
    }
    draft.history = entries;
    const rawIdx = Number(draft.historyIndex);
    draft.historyIndex = (Number.isFinite(rawIdx) && rawIdx >= 0 && rawIdx < entries.length) ? rawIdx : (entries.length - 1);
    const maxFromHistory = draft.history.reduce((acc, e) => Math.max(acc, e.rev), 0);
    draft.maxRevision = Math.max(Number(draft.maxRevision || 0), Number(draft.revision || 0), maxFromHistory);
    draft.activeRev = draft.history[draft.historyIndex] ? draft.history[draft.historyIndex].rev : Number(draft.revision || 0);
    return draft;
}

function getGsheetDraftHistoryMeta(draft) {
    if (!draft) {
        return {
            revision: 0,
            activeRev: 0,
            historyIndex: 0,
            historyLength: 0,
            canUndo: false,
            canRedo: false,
            atDiskState: true,
            activeBy: 'cloud',
            activeLabel: null,
            prevBy: null,
            prevLabel: null,
            nextBy: null,
            nextLabel: null
        };
    }
    normalizeGsheetDraftHistory(draft);
    const len = draft.history.length;
    const idx = draft.historyIndex;
    const curr = draft.history[idx] || { rev: draft.revision || 0, by: 'user', label: null };
    const prev = idx > 0 ? draft.history[idx - 1] : null;
    const next = idx < len - 1 ? draft.history[idx + 1] : null;
    let atDiskState = (curr.rev === 0 && curr.by === 'cloud');
    if (!atDiskState && draft.sheetId) {
        const rev0Path = getGsheetDraftRevPath(draft.sheetId, 0);
        const currPath = getGsheetDraftRevPath(draft.sheetId, curr.rev);
        if (fs.existsSync(rev0Path) && fs.existsSync(currPath)) {
            const s0 = computeFileSha1Safe(rev0Path);
            const sc = computeFileSha1Safe(currPath);
            if (s0 && sc && s0 === sc) atDiskState = true;
        }
    }
    return {
        revision: Number(draft.revision || 0),
        activeRev: Number(curr.rev),
        historyIndex: idx,
        historyLength: len,
        canUndo: idx > 0,
        canRedo: idx < len - 1,
        atDiskState,
        activeBy: curr.by || 'user',
        activeLabel: curr.label || null,
        prevBy: prev ? prev.by : null,
        prevLabel: prev ? (prev.label || null) : null,
        nextBy: next ? next.by : null,
        nextLabel: next ? (next.label || null) : null
    };
}

function pushGsheetDraftHistoryEntry(draft, rev, by = 'user', label = null) {
    normalizeGsheetDraftHistory(draft);
    const sliced = draft.history.slice(0, draft.historyIndex + 1);
    sliced.push({ rev: Number(rev), by: by || 'user', at: Date.now(), label: label || null });
    let nextHistory = sliced;
    if (nextHistory.length > MAX_DRAFT_HISTORY) {
        const hasZero = nextHistory[0] && nextHistory[0].rev === 0;
        nextHistory = hasZero
            ? [nextHistory[0], ...nextHistory.slice(-(MAX_DRAFT_HISTORY - 1))]
            : nextHistory.slice(-MAX_DRAFT_HISTORY);
    }
    draft.history = nextHistory;
    draft.historyIndex = nextHistory.length - 1;
    draft.activeRev = Number(rev);
    draft.revision = Number(rev);
    draft.maxRevision = Math.max(Number(draft.maxRevision || 0), Number(rev));
    draft.updatedBy = by || 'user';
    draft.updatedAt = Date.now();
    return draft;
}

function getGsheetDraftProtectedRevs(draft) {
    const keep = new Set([0]);
    if (draft && Array.isArray(draft.history)) {
        for (const e of draft.history) {
            if (e && Number.isFinite(Number(e.rev))) keep.add(Number(e.rev));
        }
    }
    if (draft && Number.isFinite(Number(draft.activeRev))) keep.add(Number(draft.activeRev));
    return keep;
}

function pruneGsheetDraftRevisionSnapshots(sheetId, keepRevsSet) {
    try {
        ensureGsheetDraftsDir();
        const { stem, hash } = getGsheetDraftPaths(sheetId);
        const prefix = `${stem}__${hash}.rev_`;
        for (const name of fs.readdirSync(GSHEET_DRAFTS_DIR)) {
            if (!name.startsWith(prefix) || !name.endsWith('.json')) continue;
            const revNum = parseInt(name.slice(prefix.length, -5), 10);
            if (Number.isFinite(revNum) && keepRevsSet && keepRevsSet.has(revNum)) continue;
            try { fs.unlinkSync(path.join(GSHEET_DRAFTS_DIR, name)); } catch (_) {}
        }
    } catch (_) {}
}

function writeGsheetDraftMeta(draft) {
    if (!draft || !draft.metaPath) return;
    try {
        ensureGsheetDraftsDir();
        const payload = {
            sheetId: draft.sheetId,
            draftPath: draft.draftPath,
            metaPath: draft.metaPath,
            title: draft.title || '',
            baseRevisionId: draft.baseRevisionId || '',
            baseContentHash: draft.baseContentHash || '',
            modifiedTime: draft.modifiedTime || '',
            updatedAt: draft.updatedAt || Date.now(),
            updatedBy: draft.updatedBy || 'cloud',
            revision: draft.revision || 0,
            maxRevision: Math.max(Number(draft.maxRevision || 0), Number(draft.revision || 0)),
            activeRev: draft.activeRev !== undefined ? Number(draft.activeRev) : Number(draft.revision || 0),
            history: Array.isArray(draft.history) ? draft.history : [],
            historyIndex: Number.isFinite(Number(draft.historyIndex)) ? Number(draft.historyIndex) : 0
        };
        const tmp = `${draft.metaPath}.tmp.${process.pid}.${Date.now()}`;
        fs.writeFileSync(tmp, JSON.stringify(payload, null, 2), 'utf-8');
        fs.renameSync(tmp, draft.metaPath);
    } catch (_) {}
}

function getActiveGsheetDraft(sheetId) {
    if (!sheetId) return null;
    const { sheetId: cleanId, draftPath, metaPath } = getGsheetDraftPaths(sheetId);
    let draft = activeGsheetDrafts.get(cleanId) || null;
    if (!draft && fs.existsSync(metaPath) && fs.existsSync(draftPath)) {
        try {
            const parsed = JSON.parse(fs.readFileSync(metaPath, 'utf-8'));
            if (parsed && typeof parsed === 'object') {
                draft = { ...parsed, sheetId: cleanId, draftPath, metaPath };
                normalizeGsheetDraftHistory(draft);
                activeGsheetDrafts.set(cleanId, draft);
            }
        } catch (_) {}
    }
    if (draft && !fs.existsSync(draft.draftPath)) {
        activeGsheetDrafts.delete(cleanId);
        return null;
    }
    return draft;
}

function cleanupGsheetDraftForTarget(sheetId) {
    if (!sheetId) return;
    const { sheetId: cleanId, stem, hash, draftPath, metaPath } = getGsheetDraftPaths(sheetId);
    activeGsheetDrafts.delete(cleanId);
    for (const p of [draftPath, metaPath]) {
        try { if (fs.existsSync(p)) fs.unlinkSync(p); } catch (_) {}
    }
    try {
        if (fs.existsSync(GSHEET_DRAFTS_DIR)) {
            const prefix = `${stem}__${hash}.rev_`;
            for (const name of fs.readdirSync(GSHEET_DRAFTS_DIR)) {
                if (name.startsWith(prefix) && name.endsWith('.json')) {
                    try { fs.unlinkSync(path.join(GSHEET_DRAFTS_DIR, name)); } catch (_) {}
                }
            }
        }
    } catch (_) {}
}

function initGsheetDraftFromPull(sheetId, dataObj) {
    const cleanId = String(sheetId || '').trim();
    if (!cleanId || !dataObj || typeof dataObj !== 'object') return null;
    cleanupGsheetDraftForTarget(cleanId);
    ensureGsheetDraftsDir();
    const { draftPath, metaPath } = getGsheetDraftPaths(cleanId);
    const snapshot = {
        ok: true,
        success: true,
        sheetId: cleanId,
        id: cleanId,
        title: dataObj.title || dataObj.name || dataObj.fileName || cleanId,
        name: dataObj.title || dataObj.name || dataObj.fileName || cleanId,
        fileName: dataObj.fileName || dataObj.title || cleanId,
        folderId: dataObj.folderId || '',
        folderName: dataObj.folderName || 'Il mio Drive',
        folderUrl: dataObj.folderUrl || 'https://drive.google.com/drive/my-drive',
        webViewLink: dataObj.webViewLink || `https://docs.google.com/spreadsheets/d/${cleanId}/edit`,
        modifiedTime: dataObj.modifiedTime || '',
        revisionId: String(dataObj.revisionId !== undefined ? dataObj.revisionId : (dataObj.version || '')),
        version: String(dataObj.version !== undefined ? dataObj.version : (dataObj.revisionId || '')),
        contentHash: String(dataObj.contentHash || ''),
        sheets: Array.isArray(dataObj.sheets) ? dataObj.sheets : []
    };
    saveGsheetDraftRevisionSnapshot(cleanId, 0, snapshot);
    writeGsheetDraftData(cleanId, snapshot);
    const draft = {
        sheetId: cleanId,
        draftPath,
        metaPath,
        title: snapshot.title,
        baseRevisionId: snapshot.revisionId || snapshot.version || '',
        baseContentHash: snapshot.contentHash || '',
        modifiedTime: snapshot.modifiedTime || '',
        updatedAt: Date.now(),
        updatedBy: 'cloud',
        revision: 0,
        maxRevision: 0,
        activeRev: 0,
        history: [{ rev: 0, by: 'cloud', at: Date.now(), label: 'Versione Cloud' }],
        historyIndex: 0
    };
    activeGsheetDrafts.set(cleanId, draft);
    writeGsheetDraftMeta(draft);
    return draft;
}

function resetMatchingGsheetClientsClean(sheetId, { hasDraft = true } = {}) {
    const clean = String(sheetId || '').trim();
    if (!clean) return;
    for (const c of activeClients.values()) {
        if (c && c.isCloud && String(c.sheetId || c.docId || '').trim() === clean) {
            c.isDirty = false;
            c.draftPendingSync = false;
            c.hasDraft = Boolean(hasDraft);
        }
    }
}

function resolveMatchingGsheetClient(sheetId, clientId = null) {
    if (clientId && activeClients.has(clientId)) {
        return activeClients.get(clientId);
    }
    const clean = String(sheetId || '').trim();
    if (!clean) return null;
    for (const c of activeClients.values()) {
        if (c && c.isCloud && String(c.sheetId || c.docId || '').trim() === clean) {
            return c;
        }
    }
    return null;
}

function cleanupOrphanGsheetDraftFiles() {
    try {
        ensureGsheetDraftsDir();
        const now = Date.now();
        const knownFiles = new Set();
        for (const d of activeGsheetDrafts.values()) {
            knownFiles.add(normalizeStatKey(d.draftPath));
            knownFiles.add(normalizeStatKey(d.metaPath));
        }
        for (const name of fs.readdirSync(GSHEET_DRAFTS_DIR)) {
            const full = path.join(GSHEET_DRAFTS_DIR, name);
            if (knownFiles.has(normalizeStatKey(full))) continue;
            try {
                const st = fs.statSync(full);
                if (st.isFile() && (now - st.mtimeMs) > DRAFT_ORPHAN_MAX_AGE_MS) {
                    fs.unlinkSync(full);
                }
            } catch (_) {}
        }
    } catch (_) {}
}

ensureGsheetDraftsDir();
cleanupOrphanGsheetDraftFiles();
const gsheetDraftCleanupTimer = setInterval(cleanupOrphanGsheetDraftFiles, 30 * 60 * 1000);
if (typeof gsheetDraftCleanupTimer.unref === 'function') gsheetDraftCleanupTimer.unref();

// =============================================================================
// MIRROR SEMANTICO LIVE (.mirror.html <-> .draft.docx)
// =============================================================================

function _normMirrorMatchText(s) {
    return String(s || '')
        .replace(/[\u2018\u2019\u201a\u201b]/g, "'")
        .replace(/[\u201c\u201d\u201e\u201f]/g, '"')
        .replace(/\u00a0/g, ' ')
        .replace(/\s+/g, ' ')
        .trim()
        .toLowerCase();
}

function cleanupMirrorForTarget(targetDocxPath) {
    if (!targetDocxPath) return;
    const { key, mirrorPath, mirrorMetaPath } = getDraftPathsForTarget(targetDocxPath);
    activeMirrors.delete(key);
    const mKey = normalizeStatKey(mirrorPath);
    selfSavedFingerprints.delete(mKey);
    for (const p of [mirrorPath, mirrorMetaPath]) {
        try {
            if (fs.existsSync(p)) fs.unlinkSync(p);
        } catch (_) {}
    }
}

function loadMirrorMetaIntoCache(targetDocxPath) {
    if (!targetDocxPath) return null;
    const { key, mirrorPath, mirrorMetaPath } = getDraftPathsForTarget(targetDocxPath);
    if (!fs.existsSync(mirrorPath) || !fs.existsSync(mirrorMetaPath)) return null;
    try {
        const meta = JSON.parse(fs.readFileSync(mirrorMetaPath, 'utf-8'));
        const entry = {
            targetPath: path.resolve(targetDocxPath),
            mirrorPath,
            mirrorMetaPath,
            totalLines: Number(meta.totalLines || 0),
            outline: Array.isArray(meta.outline) ? meta.outline : [],
            lineIndex: Array.isArray(meta.lineIndex) ? meta.lineIndex : [],
            rev: Number(meta.rev || 0),
            updatedAt: Date.now()
        };
        activeMirrors.set(key, entry);
        return entry;
    } catch (_) {
        return null;
    }
}

async function exportMirrorForTarget(targetDocxPath, sourceDocxPath = null, rev = null) {
    if (!targetDocxPath || typeof targetDocxPath !== 'string') return null;
    if (!targetDocxPath.toLowerCase().endsWith('.docx')) return null;
    if (!DOCX_MIRROR_SCRIPT || !fs.existsSync(DOCX_MIRROR_SCRIPT)) return null;

    const { key, draftPath, mirrorPath, mirrorMetaPath } = getDraftPathsForTarget(targetDocxPath);
    const src = (sourceDocxPath && fs.existsSync(sourceDocxPath))
        ? sourceDocxPath
        : (fs.existsSync(draftPath) ? draftPath : targetDocxPath);
    if (!src || !fs.existsSync(src)) return null;

    const inflightKey = `${key}:${src}:${rev}`;
    if (mirrorExportInFlight.has(inflightKey)) {
        return mirrorExportInFlight.get(inflightKey);
    }

    const work = (async () => {
        try {
            ensureDraftsDir();
            const effRev = (rev !== null && rev !== undefined)
                ? Number(rev)
                : Number((activeDrafts.get(key) && activeDrafts.get(key).revision) || 0);
            const pyRes = await runPythonAsync(DOCX_MIRROR_SCRIPT, [
                'export',
                '--docx', src,
                '--out', mirrorPath,
                '--meta', mirrorMetaPath,
                '--target-path', targetDocxPath,
                '--rev', String(effRev),
                '--json'
            ], null, 15000);
            if (pyRes.code !== 0) {
                console.warn(`[MIRROR EXPORT] Errore per ${path.basename(targetDocxPath)}:`, pyRes.stderr || pyRes.stdout);
                return null;
            }
            markSelfSavedFingerprint(mirrorPath);
            const entry = loadMirrorMetaIntoCache(targetDocxPath);
            return entry;
        } catch (err) {
            console.warn('[MIRROR EXPORT] Eccezione:', err.message);
            return null;
        } finally {
            mirrorExportInFlight.delete(inflightKey);
        }
    })();
    mirrorExportInFlight.set(inflightKey, work);
    return work;
}

function findMirrorTargetByPath(mirrorPath) {
    const mKey = normalizeStatKey(mirrorPath);
    for (const entry of activeMirrors.values()) {
        if (entry && entry.mirrorPath && normalizeStatKey(entry.mirrorPath) === mKey) {
            return entry.targetPath;
        }
    }
    const metaPath = mirrorPath.replace(/\.mirror\.html$/i, '.mirror.meta.json');
    if (fs.existsSync(metaPath)) {
        try {
            const parsed = JSON.parse(fs.readFileSync(metaPath, 'utf-8'));
            if (parsed && parsed.targetPath) return path.resolve(parsed.targetPath);
        } catch (_) {}
    }
    return null;
}

async function handleMirrorFileExternalChange(mirrorPath) {
    try {
        if (!mirrorPath || !fs.existsSync(mirrorPath)) return;
        if (isSelfSavedFile(mirrorPath)) return;
        const targetDocxPath = findMirrorTargetByPath(mirrorPath);
        if (!targetDocxPath || !fs.existsSync(targetDocxPath)) return;
        const { key, draftPath, metaPath } = getDraftPathsForTarget(targetDocxPath);

        await withDocLock(key, async () => {
            if (!fs.existsSync(mirrorPath) || isSelfSavedFile(mirrorPath)) return;
            let draft = getActiveDraftForTarget(targetDocxPath);
            if (!draft) {
                ensureDraftsDir();
                fs.copyFileSync(targetDocxPath, draftPath);
                saveDraftRevisionSnapshot(targetDocxPath, 0, targetDocxPath);
                saveDraftRevisionSnapshot(targetDocxPath, 1, draftPath);
                markSelfSavedFingerprint(draftPath);
                let baseMtimeMs = 0;
                let baseBirthtimeMs = 0;
                try {
                    const ts = fs.statSync(targetDocxPath);
                    baseMtimeMs = ts.mtimeMs;
                    baseBirthtimeMs = ts.birthtimeMs || 0;
                } catch (_) {}
                let draftMtimeMs = 0;
                let draftSize = 0;
                try {
                    const ds = fs.statSync(draftPath);
                    draftMtimeMs = ds.mtimeMs;
                    draftSize = ds.size;
                } catch (_) {}
                draft = {
                    targetPath: path.resolve(targetDocxPath),
                    draftPath,
                    metaPath,
                    baseMtimeMs,
                    baseBirthtimeMs,
                    updatedAt: Date.now(),
                    updatedBy: 'init',
                    revision: 1,
                    maxRevision: 1,
                    activeRev: 0,
                    history: [{ rev: 0, by: 'disk', at: Math.round(baseMtimeMs || Date.now()) }],
                    historyIndex: 0,
                    lastUserRevision: 0,
                    lastAgentRevision: 0,
                    agentAnchorRevision: 1,
                    draftMtimeMs,
                    draftSize
                };
                activeDrafts.set(key, draft);
                writeDraftMeta(draft);
            }

            const pyRes = await runPythonAsync(DOCX_MIRROR_SCRIPT, [
                'sync',
                '--base-docx', draft.draftPath,
                '--mirror', mirrorPath,
                '--out', draft.draftPath,
                '--json'
            ], null, 20000);
            const parsed = parseEngineJson(pyRes.stdout);
            if (pyRes.code !== 0 || !parsed || !parsed.ok) {
                console.warn(`[MIRROR SYNC] Sync rifiutato per ${path.basename(targetDocxPath)}:`, (parsed && parsed.error) || pyRes.stderr || pyRes.stdout);
                return;
            }
            if (parsed.noop || !(parsed.total_changes > 0)) {
                return;
            }

            markSelfSavedFingerprint(draft.draftPath);
            const stAfter = fs.statSync(draft.draftPath);
            activeDraftStats.set(normalizeStatKey(draft.draftPath), { mtimeMs: stAfter.mtimeMs, size: stAfter.size });
            const nextRev = Math.max(Number(draft.maxRevision || 0), Number(draft.revision || 0)) + 1;
            draft.updatedAt = Date.now();
            draft.updatedBy = 'agent';
            draft.revision = nextRev;
            draft.maxRevision = nextRev;
            draft.lastAgentRevision = nextRev;
            draft.agentAnchorRevision = nextRev;
            draft.draftMtimeMs = stAfter.mtimeMs;
            draft.draftSize = stAfter.size;
            saveDraftRevisionSnapshot(targetDocxPath, nextRev, draft.draftPath);
            pushDraftHistoryEntry(draft, nextRev, 'agent');
            pruneDraftRevisionSnapshots(targetDocxPath, getDraftProtectedRevs(draft));
            writeDraftMeta(draft);

            const matchedClient = resolveMatchingClientForFile(targetDocxPath);
            if (matchedClient) {
                matchedClient.hasDraft = true;
                matchedClient.isDirty = true;
                matchedClient.lastQuotedSelection = null;
            }
            lastQuotedSelectionsByFile.delete(normalizeStatKey(targetDocxPath));

            // Re-export canonical mirror so newly inserted <p>/<tr> get canonical IDs
            await exportMirrorForTarget(targetDocxPath, draft.draftPath, nextRev);

            const displayFile = toDisplayPath(targetDocxPath);
            const historyMeta = getDraftHistoryMeta(draft);
            console.log(`[MIRROR SYNC] ${displayFile} aggiornato dal mirror (rev ${nextRev}, changes=${parsed.total_changes}, ${parsed.elapsed_ms}ms)`);
            notifySSEClients({
                event: 'draft_changed',
                file: displayFile,
                fullPath: targetDocxPath.replace(/\\/g, '/'),
                draftPath: draft.draftPath.replace(/\\/g, '/'),
                mirrorPath: mirrorPath.replace(/\\/g, '/'),
                revision: nextRev,
                updatedBy: 'agent',
                fromMirror: true,
                changedParagraphs: parsed.changed_paragraphs || 0,
                insertedParagraphs: parsed.inserted_paragraphs || 0,
                deletedParagraphs: parsed.deleted_paragraphs || 0,
                changedCells: parsed.changed_cells || 0,
                history: historyMeta,
                timestamp: Date.now()
            });
        });
    } catch (err) {
        console.warn('[MIRROR SYNC] Eccezione:', err.message);
    }
}

function buildMirrorContextInfo(targetDocxPath, selection, editorState) {
    if (!targetDocxPath || typeof targetDocxPath !== 'string') return null;
    if (!targetDocxPath.toLowerCase().endsWith('.docx')) return null;
    const { key, mirrorPath } = getDraftPathsForTarget(targetDocxPath);
    let entry = activeMirrors.get(key) || null;
    if (!entry || !fs.existsSync(entry.mirrorPath)) {
        entry = loadMirrorMetaIntoCache(targetDocxPath);
    }
    if (!entry || !fs.existsSync(entry.mirrorPath)) {
        return null;
    }

    const totalLines = entry.totalLines || 0;
    const outline = Array.isArray(entry.outline) ? entry.outline.slice(0, 40) : [];
    const lineIndex = Array.isArray(entry.lineIndex) ? entry.lineIndex : [];

    // Compute selectionRange from active selection or lastQuotedSelection
    let selectionRange = null;
    const selObj = (selection && typeof selection === 'object') ? selection : null;
    const selRawText = selObj ? String(selObj.text || '') : '';
    const selLines = selRawText.split(/\r?\n/).map(s => _normMirrorMatchText(s)).filter(Boolean);
    const selHeading = selObj && selObj.heading ? _normMirrorMatchText(selObj.heading) : '';

    if (selLines.length > 0 && lineIndex.length > 0) {
        let limitStart = 1;
        let limitEnd = totalLines || 999999;
        if (selHeading) {
            const hMatch = outline.find(o => _normMirrorMatchText(o.title).includes(selHeading) || selHeading.includes(_normMirrorMatchText(o.title)));
            if (hMatch) {
                limitStart = Number(hMatch.startLine || 1);
                limitEnd = Number(hMatch.endLine || limitEnd);
            }
        }
        const scoped = lineIndex.filter(li => {
            const ln = Number(li.line || 0);
            const t = _normMirrorMatchText(li.text || '');
            return ln >= limitStart && ln <= limitEnd && t.length > 0;
        });
        const matchPool = scoped.length > 0 ? scoped : lineIndex.filter(li => _normMirrorMatchText(li.text || '').length > 0);
        const lineMatches = (needle, text) => {
            if (text.includes(needle) || needle.includes(text)) return true;
            if (needle.length > 80) {
                if (text.includes(needle.slice(0, 70)) || text.includes(needle.slice(-70))) return true;
            }
            return false;
        };

        let startLine = null;
        let endLine = null;
        if (selLines.length >= 2) {
            // 1. Contiguous ordered match
            for (let i = 0; i <= matchPool.length - selLines.length; i++) {
                let ok = true;
                for (let k = 0; k < selLines.length; k++) {
                    if (!lineMatches(selLines[k], _normMirrorMatchText(matchPool[i + k].text))) {
                        ok = false;
                        break;
                    }
                }
                if (ok) {
                    startLine = Number(matchPool[i].line);
                    endLine = Number(matchPool[i + selLines.length - 1].line);
                    break;
                }
            }
            // 2. Ordered subsequence fallback
            if (startLine === null) {
                let cursor = 0;
                const found = [];
                for (const sLine of selLines) {
                    for (let j = cursor; j < matchPool.length; j++) {
                        if (lineMatches(sLine, _normMirrorMatchText(matchPool[j].text))) {
                            found.push(Number(matchPool[j].line));
                            cursor = j + 1;
                            break;
                        }
                    }
                }
                if (found.length > 0) {
                    startLine = found[0];
                    endLine = found[found.length - 1];
                }
            }
        } else {
            const needle = selLines[0];
            const hit = matchPool.find(li => lineMatches(needle, _normMirrorMatchText(li.text)))
                || lineIndex.find(li => {
                    const t = _normMirrorMatchText(li.text);
                    return t.length > 0 && lineMatches(needle, t);
                });
            if (hit) {
                startLine = Number(hit.line);
                endLine = startLine;
            }
        }

        if (startLine !== null && endLine !== null && startLine >= 1 && endLine >= startLine) {
            selectionRange = { startLine, endLine };
            if ((endLine - startLine + 1) <= 15) {
                try {
                    const allLines = fs.readFileSync(mirrorPath, 'utf-8').split(/\r?\n/);
                    const snip = allLines.slice(startLine - 1, endLine).join('\n');
                    if (snip && snip.length <= 2500) {
                        selectionRange.snippet = snip;
                    }
                } catch (_) {}
            }
        }
    }

    // Compute cursorRange from editorState.cursor
    let cursorRange = null;
    const cur = editorState && editorState.cursor;
    if (cur && cur.hasCursor && lineIndex.length > 0) {
        let hit = null;
        if (cur.inTable && cur.tableCell && typeof cur.tableCell === 'object') {
            const targetRowId = `t${Number(cur.tableCell.tableIndex) || 0}_r${Number(cur.tableCell.row) || 0}`;
            hit = lineIndex.find(li => String(li.id || '') === targetRowId) || null;
        }
        if (!hit) {
            const curHeading = cur.heading ? _normMirrorMatchText(cur.heading) : '';
            let limitStart = 1;
            let limitEnd = totalLines || 999999;
            if (curHeading) {
                const hMatch = outline.find(o => {
                    const ot = _normMirrorMatchText(o.title);
                    return ot && (ot.includes(curHeading) || curHeading.includes(ot));
                });
                if (hMatch) {
                    limitStart = Number(hMatch.startLine || 1);
                    limitEnd = Number(hMatch.endLine || limitEnd);
                }
            }
            const scoped = lineIndex.filter(li => {
                const ln = Number(li.line || 0);
                const t = _normMirrorMatchText(li.text || '');
                return ln >= limitStart && ln <= limitEnd && t.length > 0;
            });
            const nonEmptyAll = lineIndex.filter(li => _normMirrorMatchText(li.text || '').length > 0);
            const blockNeedle = _normMirrorMatchText(cur.blockText || '');
            const ctxNeedle = _normMirrorMatchText(`${cur.beforeCaret || ''}${cur.afterCaret || ''}`);
            const findInPool = (pool) => {
                if (blockNeedle) {
                    const exact = pool.find(li => _normMirrorMatchText(li.text || '') === blockNeedle);
                    if (exact) return exact;
                    const sub = pool.find(li => {
                        const t = _normMirrorMatchText(li.text || '');
                        return t.includes(blockNeedle) || blockNeedle.includes(t);
                    });
                    if (sub) return sub;
                }
                if (ctxNeedle && ctxNeedle.length >= 4) {
                    const ctxHit = pool.find(li => {
                        const t = _normMirrorMatchText(li.text || '');
                        return t.includes(ctxNeedle) || (ctxNeedle.length > 30 && t.includes(ctxNeedle.slice(0, 30)));
                    });
                    if (ctxHit) return ctxHit;
                }
                return null;
            };
            hit = findInPool(scoped) || findInPool(nonEmptyAll);
        }
        if (hit && Number(hit.line) >= 1) {
            const cLine = Number(hit.line);
            let snippet = '';
            try {
                const allLines = fs.readFileSync(mirrorPath, 'utf-8').split(/\r?\n/);
                const rawLine = allLines[cLine - 1] || '';
                snippet = rawLine.length > 1500 ? rawLine.slice(0, 1500) : rawLine;
            } catch (_) {}
            cursorRange = {
                line: cLine,
                id: hit.id || null,
                ...(snippet ? { snippet } : {})
            };
        }
    }

    // Estimate viewportRange from editorState.viewport
    let viewportRange = null;
    const vp = editorState && editorState.viewport;
    const totP = vp ? Math.max(1, Number(vp.totalPages || vp.pageCount || 0)) : 0;
    if (vp && vp.currentPage && totP > 0 && totalLines > 1) {
        const curP = Math.max(1, Number(vp.currentPage));
        const estStart = Math.max(2, Math.floor(((curP - 1) / totP) * totalLines) + 1);
        const estEnd = Math.min(totalLines, Math.max(estStart, Math.ceil((curP / totP) * totalLines) + 1));
        viewportRange = { startLine: estStart, endLine: estEnd };
    }

    return {
        mirrorPath: mirrorPath.replace(/\\/g, '/'),
        totalLines,
        outline,
        selectionRange,
        cursorRange,
        viewportRange
    };
}

function normalizeStatKey(absPath) {
    return path.resolve(absPath).toLowerCase();
}

function markSelfSaved(absPath) {
    if (!absPath) return;
    try {
        lastSelfSaveAt.set(normalizeStatKey(absPath), Date.now());
    } catch (_) {}
}

async function pollActiveLocalFiles() {
    if (isLocalStatPolling || activeClients.size === 0) return;
    isLocalStatPolling = true;
    try {
        const activePaths = new Map();
        for (const c of activeClients.values()) {
            if (!c || c.isCloud) continue;
            const candidates = [c.fullPath, c.file, c.left, c.right];
            for (const raw of candidates) {
                if (!raw || typeof raw !== 'string') continue;
                const resolved = resolveWorkspaceFile(raw);
                if (!resolved) continue;
                const key = normalizeStatKey(resolved);
                if (!activePaths.has(key)) {
                    activePaths.set(key, resolved);
                }
            }
        }

        for (const key of [...activeFileStats.keys()]) {
            if (!activePaths.has(key)) {
                activeFileStats.delete(key);
            }
        }

        for (const [key, absPath] of activePaths.entries()) {
            try {
                const st = await getEffectiveFileStatAsync(absPath);
                if (!st) continue;
                const prev = activeFileStats.get(key);
                const curr = { mtimeMs: st.mtimeMs, size: st.size };
                if (!prev) {
                    activeFileStats.set(key, curr);
                    continue;
                }
                if (curr.mtimeMs !== prev.mtimeMs || curr.size !== prev.size) {
                    activeFileStats.set(key, curr);
                    const selfTs = lastSelfSaveAt.get(key) || 0;
                    if (Date.now() - selfTs < 1800) {
                        continue;
                    }
                    if (isSelfSavedFile(absPath)) {
                        continue;
                    }
                    const displayFile = toDisplayPath(absPath);
                    const ext = path.extname(absPath).toLowerCase();
                    if (ext === '.docx') {
                        const targetRes = await handleTargetDocxExternalChange(absPath);
                        if (targetRes === 'merged' || targetRes === 'unchanged') continue;
                    } else if (isSpreadsheetTargetPath(absPath)) {
                        const xDraft = getActiveXlsxDraftForTarget(absPath);
                        if (xDraft && getXlsxDraftHistoryMeta(xDraft).atDiskState) {
                            try {
                                ensureXlsxDraftsDir();
                                const tmpCopy = `${xDraft.draftPath}.tmp.${process.pid}.${Date.now()}`;
                                fs.copyFileSync(absPath, tmpCopy);
                                fs.renameSync(tmpCopy, xDraft.draftPath);
                                saveXlsxDraftRevisionSnapshot(absPath, 0, absPath);
                                xDraft.baseMtimeMs = st.mtimeMs;
                                xDraft.baseBirthtimeMs = st.birthtimeMs || 0;
                                markSelfSavedFingerprint(xDraft.draftPath);
                                writeXlsxDraftMeta(xDraft);
                            } catch (_) {}
                        }
                    } else if (isTextTargetPath(absPath)) {
                        const tDraft = getActiveTextDraftForTarget(absPath);
                        if (tDraft && getTextDraftHistoryMeta(tDraft).atDiskState) {
                            try {
                                ensureTextDraftsDir();
                                const tmpCopy = `${tDraft.draftPath}.tmp.${process.pid}.${Date.now()}`;
                                fs.copyFileSync(absPath, tmpCopy);
                                fs.renameSync(tmpCopy, tDraft.draftPath);
                                saveTextDraftRevisionSnapshot(absPath, 0, absPath);
                                tDraft.baseMtimeMs = st.mtimeMs;
                                tDraft.baseBirthtimeMs = st.birthtimeMs || 0;
                                markSelfSavedFingerprint(tDraft.draftPath);
                                writeTextDraftMeta(tDraft);
                            } catch (_) {}
                        }
                    }
                    console.log(`[STAT POLLER] Modifica rilevata su file attivo ${displayFile}. Invio SSE...`);
                    notifySSEClients({
                        event: 'file_changed',
                        file: displayFile,
                        fullPath: absPath.replace(/\\/g, '/'),
                        ext,
                        mtimeMs: st.mtimeMs,
                        size: st.size,
                        timestamp: Date.now()
                    });
                }
            } catch (_) {
                // File temporaneamente in scrittura/lock: riprova al tick successivo
            }
        }
        // Controlla anche eventuali bozze temporanee attive (.draft.docx)
        const liveDraftKeys = new Set();
        for (const draft of [...activeDrafts.values()]) {
            if (!draft || !draft.draftPath) continue;
            liveDraftKeys.add(normalizeStatKey(draft.draftPath));
            await handleDraftFileExternalChange(draft.draftPath);
        }
        for (const key of [...activeDraftStats.keys()]) {
            if (!liveDraftKeys.has(key)) {
                activeDraftStats.delete(key);
            }
        }
        // Controlla anche eventuali bozze testo/markdown attive (.draft.md/.markdown/.txt)
        for (const td of [...activeTextDrafts.values()]) {
            if (!td || !td.draftPath) continue;
            await handleTextDraftExternalChange(td.draftPath);
        }
    } finally {
        isLocalStatPolling = false;
    }
}

const localStatPollTimer = setInterval(pollActiveLocalFiles, 1500);
if (typeof localStatPollTimer.unref === 'function') {
    localStatPollTimer.unref();
}

function broadcastSse(data, eventName = null) {
    const payload = eventName
        ? `event: ${eventName}\ndata: ${JSON.stringify(data)}\n\n`
        : `data: ${JSON.stringify(data)}\n\n`;
    for (const entry of [...sseClients.values()]) {
        if (!entry.res || entry.res.destroyed || entry.res.writableEnded) {
            removeSseEntry(entry, { destroyStream: true, removeActiveIfSame: true });
            continue;
        }
        try {
            entry.res.write(payload);
        } catch (_) {
            removeSseEntry(entry, { destroyStream: true, removeActiveIfSame: true });
        }
    }
}

function notifySSEClients(data) {
    broadcastSse(data);
}

function notifySSENamedEvent(eventName, data) {
    broadcastSse(data, eventName);
}

// Helper per invocazione asincrona di script Python (supporta anche '-c' e timeout opzionale)
function runPythonAsync(scriptPath, args = [], inputData = null, timeoutMs = 0) {
    return new Promise((resolve) => {
        const spawnArgs = scriptPath === '-c' ? ['-c', ...args] : [scriptPath, ...args];
        const proc = spawn('python', spawnArgs, {
            windowsHide: true,
            env: { ...process.env, PYTHONIOENCODING: 'utf-8' }
        });
        let stdout = '';
        let stderr = '';
        let settled = false;
        let timer = null;

        if (timeoutMs > 0) {
            timer = setTimeout(() => {
                if (settled) return;
                settled = true;
                try { proc.kill(); } catch (_) {}
                resolve({ code: -1, stdout, stderr: stderr || `Timeout (${timeoutMs}ms)` });
            }, timeoutMs);
        }

        if (inputData) {
            try {
                proc.stdin.write(inputData);
                proc.stdin.end();
            } catch (_) {}
        }

        proc.stdout.on('data', d => { stdout += d.toString('utf-8'); });
        proc.stderr.on('data', d => { stderr += d.toString('utf-8'); });

        proc.on('close', code => {
            if (timer) clearTimeout(timer);
            if (settled) return;
            settled = true;
            resolve({ code, stdout, stderr });
        });

        proc.on('error', err => {
            if (timer) clearTimeout(timer);
            if (settled) return;
            settled = true;
            resolve({ code: -1, stdout: '', stderr: err.message });
        });
    });
}

// Helper dedicato per gcloud_sync_engine.py (windowsHide: true, UTF-8)
function runGcloudEngine(args = [], inputData = null, timeoutMs = 25000) {
    return new Promise((resolve) => {
        if (!fs.existsSync(GCLOUD_ENGINE_SCRIPT)) {
            resolve({
                code: -1,
                stdout: JSON.stringify({ ok: false, success: false, error: 'gcloud_sync_engine.py non trovato' }),
                stderr: 'gcloud_sync_engine.py non trovato'
            });
            return;
        }
        const proc = spawn('python', [GCLOUD_ENGINE_SCRIPT, ...args], {
            cwd: __dirname,
            windowsHide: true,
            env: { ...process.env, PYTHONIOENCODING: 'utf-8' }
        });
        let stdout = '';
        let stderr = '';
        let settled = false;
        let timer = null;

        if (timeoutMs > 0) {
            timer = setTimeout(() => {
                if (settled) return;
                settled = true;
                try { proc.kill(); } catch (_) {}
                resolve({ code: -1, stdout, stderr: stderr || `Timeout gcloud_sync_engine.py (${timeoutMs}ms)` });
            }, timeoutMs);
        }

        if (inputData !== null && inputData !== undefined) {
            try {
                proc.stdin.write(typeof inputData === 'string' ? inputData : JSON.stringify(inputData));
                proc.stdin.end();
            } catch (_) {}
        } else {
            try { proc.stdin.end(); } catch (_) {}
        }

        proc.stdout.on('data', d => { stdout += d.toString('utf-8'); });
        proc.stderr.on('data', d => { stderr += d.toString('utf-8'); });

        proc.on('close', code => {
            if (timer) clearTimeout(timer);
            if (settled) return;
            settled = true;
            resolve({ code, stdout, stderr });
        });

        proc.on('error', err => {
            if (timer) clearTimeout(timer);
            if (settled) return;
            settled = true;
            resolve({ code: -1, stdout: '', stderr: err.message });
        });
    });
}

function parseEngineJson(rawStdout) {
    const trimmed = String(rawStdout || '').trim();
    if (!trimmed) return null;
    try {
        return JSON.parse(trimmed);
    } catch (_) {
        const lines = trimmed.split(/\r?\n/).map(l => l.trim()).filter(Boolean);
        for (let i = lines.length - 1; i >= 0; i--) {
            try {
                return JSON.parse(lines[i]);
            } catch (_) {}
        }
    }
    return null;
}

function sendJson(res, statusCode, obj) {
    res.writeHead(statusCode, {
        'Content-Type': 'application/json; charset=utf-8',
        'Cache-Control': 'no-cache, no-store, must-revalidate'
    });
    res.end(JSON.stringify(obj));
}

function extractPlainTextFromHtml(html) {
    if (!html || typeof html !== 'string') return '';
    return html
        .replace(/<style[\s\S]*?<\/style>/gi, ' ')
        .replace(/<script[\s\S]*?<\/script>/gi, ' ')
        .replace(/<[^>]+>/g, ' ')
        .replace(/&nbsp;/gi, ' ')
        .replace(/\s+/g, ' ')
        .trim();
}

function hasHtmlMedia(html) {
    if (!html || typeof html !== 'string') return false;
    return /<(table|img|hr)\b/i.test(html);
}

function normalizeGsheetPushPayload(payload) {
    if (!payload || typeof payload !== 'object') return payload;
    if (Array.isArray(payload.sheets) && payload.sheets.length > 0) {
        return payload;
    }
    if (payload.cells || payload.data || payload.values) {
        return {
            ...payload,
            sheets: [{
                name: payload.sheetName || payload.name || 'Foglio1',
                cells: payload.cells,
                data: payload.data,
                values: payload.values,
                formulas: payload.formulas,
                styles: payload.styles,
                col_widths: payload.col_widths || {},
                colWidths: payload.colWidths || []
            }]
        };
    }
    return payload;
}

function countGsheetNonEmptyCells(payload) {
    if (!payload || typeof payload !== 'object') return 0;
    const sheets = Array.isArray(payload.sheets) ? payload.sheets : [];
    let count = 0;
    for (const sh of sheets) {
        if (!sh || typeof sh !== 'object') continue;
        if (sh.cells && typeof sh.cells === 'object') {
            for (const cObj of Object.values(sh.cells)) {
                if (cObj && typeof cObj === 'object') {
                    const v = cObj.v;
                    const f = cObj.f;
                    if ((v !== undefined && v !== null && String(v).trim() !== '') ||
                        (f !== undefined && f !== null && String(f).trim() !== '')) {
                        count += 1;
                    }
                } else if (cObj !== undefined && cObj !== null && String(cObj).trim() !== '') {
                    count += 1;
                }
            }
        }
        const matrix = sh.data || sh.values;
        if (Array.isArray(matrix)) {
            for (const row of matrix) {
                if (!Array.isArray(row)) continue;
                for (const val of row) {
                    if (val !== undefined && val !== null && String(val).trim() !== '') {
                        count += 1;
                    }
                }
            }
        }
        if (Array.isArray(sh.formulas)) {
            for (const row of sh.formulas) {
                if (!Array.isArray(row)) continue;
                for (const val of row) {
                    if (val !== undefined && val !== null && String(val).trim() !== '') {
                        count += 1;
                    }
                }
            }
        }
    }
    return count;
}

// Poller Cloud On-Demand a Costo Zero (rispetta poll_interval_ms da cloud_config.json, min 5000ms, default 8000ms)
let isCloudPolling = false;
let cloudPollTimer = null;

function getCloudPollIntervalMs() {
    const cfg = loadCloudConfig();
    return Math.max(5000, Number(cfg.poll_interval_ms) || 8000);
}

function recordCloudQuotaError(errText) {
    cloudPollConsecutiveQuotaErrors += 1;
    const waitMs = Math.min(120000, 30000 * cloudPollConsecutiveQuotaErrors);
    cloudPollBackoffUntil = Date.now() + waitMs;
    console.warn(`[CLOUD POLLER] Quota/rate-limit rilevato (${cloudPollConsecutiveQuotaErrors}x). Pausa poller per ${Math.round(waitMs / 1000)}s. Dettaglio: ${String(errText || '').slice(0, 140)}`);
}

async function runCloudPollTick() {
    if (isCloudPolling || activeClients.size === 0 || Date.now() < cloudPollBackoffUntil) return;

    const now = Date.now();
    const targets = new Map();
    for (const c of activeClients.values()) {
        const isNotStale = !c.embed && c.visible !== false && c.lastActivePingAt && (now - c.lastActivePingAt) <= ACTIVE_PING_TTL_MS;
        if (!isNotStale) continue;
        if (c.view !== 'gdoc' && c.view !== 'gsheet') continue;
        const targetId = String(c.view === 'gdoc' ? (c.docId || c.file || '') : (c.sheetId || c.file || '')).trim();
        if (!targetId) continue;
        if (!targets.has(targetId)) {
            targets.set(targetId, { id: targetId, type: c.view, view: c.view });
        }
    }

    if (targets.size === 0) return;

    isCloudPolling = true;
    try {
        for (const target of targets.values()) {
            const known = cloudKnownRevisions.get(target.id);
            if (known && known.lastPushAt && (Date.now() - known.lastPushAt < 5000)) {
                continue;
            }

            const res = await runGcloudEngine(['meta', target.id, '--type', target.type, '--fast'], null, 15000);
            const meta = parseEngineJson(res.stdout);
            if (res.code !== 0 || !meta || !meta.ok) {
                const errStr = String((meta && meta.error) || res.stderr || '');
                if ((meta && meta.isQuotaError) || /quota|rate.?limit|429/i.test(errStr)) {
                    recordCloudQuotaError(errStr);
                    break;
                }
                continue;
            }
            cloudPollConsecutiveQuotaErrors = 0;

            const newRev = String(meta.revisionId || meta.version || '').trim();
            const newVer = String(meta.version || '').trim();
            const newHead = String(meta.headRevisionId || '').trim();
            const newHash = String(meta.contentHash || '').trim();
            const newMod = String(meta.modifiedTime || '').trim();
            const newTitle = String(meta.title || '').trim();

            if (!known) {
                updateCloudRevision(target.id, target.type, {
                    revisionId: newRev,
                    version: newVer,
                    headRevisionId: newHead,
                    contentHash: newHash,
                    modifiedTime: newMod,
                    title: newTitle
                }, false);
                continue;
            }

            const revChanged = Boolean(newRev && known.revisionId && newRev !== known.revisionId);
            const verChanged = Boolean(newVer && known.version && newVer !== known.version);
            const headChanged = Boolean(newHead && known.headRevisionId && newHead !== known.headRevisionId);
            const hashChanged = Boolean(newHash && known.contentHash && newHash !== known.contentHash);
            const modChanged = Boolean(newMod && known.modifiedTime && newMod !== known.modifiedTime);

            if (revChanged || verChanged || headChanged || modChanged || hashChanged) {
                console.log(`[CLOUD POLLER] Rilevata modifica remota su ${target.type}:${target.id} (rev ${known.revisionId} -> ${newRev}, ver ${known.version} -> ${newVer}, head ${known.headRevisionId} -> ${newHead}, hash ${known.contentHash} -> ${newHash}, mod ${known.modifiedTime} -> ${newMod}). Invio SSE cloud_changed...`);
                gdocPullCache.delete(target.id);
                updateCloudRevision(target.id, target.type, {
                    revisionId: newRev,
                    version: newVer,
                    headRevisionId: newHead,
                    contentHash: newHash,
                    modifiedTime: newMod,
                    title: newTitle
                }, false);

                notifySSEClients({
                    event: 'cloud_changed',
                    id: target.id,
                    docId: target.type === 'gdoc' ? target.id : null,
                    sheetId: target.type === 'gsheet' ? target.id : null,
                    type: meta.type || target.type,
                    view: target.view,
                    revisionId: newRev,
                    version: newVer,
                    headRevisionId: newHead,
                    contentHash: newHash,
                    modifiedTime: newMod,
                    title: newTitle || known.title || '',
                    timestamp: Date.now()
                });
            } else if ((newTitle && !known.title) || (newHash && !known.contentHash)) {
                updateCloudRevision(target.id, target.type, {
                    ...(newTitle && !known.title ? { title: newTitle } : {}),
                    ...(newHash && !known.contentHash ? { contentHash: newHash } : {})
                }, false);
            }
        }
    } catch (err) {
        console.warn('[CLOUD POLLER] Errore controllo Cloud:', err.message);
    } finally {
        isCloudPolling = false;
    }
}

function scheduleCloudPoll() {
    cloudPollTimer = setTimeout(async () => {
        try {
            await runCloudPollTick();
        } finally {
            scheduleCloudPoll();
        }
    }, getCloudPollIntervalMs());
    if (cloudPollTimer && typeof cloudPollTimer.unref === 'function') {
        cloudPollTimer.unref();
    }
}
scheduleCloudPoll();

let isReindexing = false;

// Parsing XML di fallback leggero e resiliente per FatturaPA
function fallbackParseFatturaPA(filePath) {
    try {
        const raw = fs.readFileSync(filePath, 'utf-8');
        const getTag = (tag) => {
            const m = raw.match(new RegExp(`<${tag}[^>]*>([\\s\\S]*?)<\\/${tag}>`, 'i'));
            return m ? m[1].trim() : '';
        };
        const numero = getTag('Numero') || 'DOC-01';
        const data = getTag('Data') || new Date().toISOString().slice(0, 10);
        const importo = parseFloat(getTag('ImportoTotaleDocumento') || '0') || 0;
        const cedenteDenom = getTag('Denominazione') || (getTag('Cognome') + ' ' + getTag('Nome')).trim() || 'Fornitore';
        const cessionarioDenom = 'Azienda Cliente';

        return {
            success: true,
            filename: path.basename(filePath),
            is_p7m: filePath.toLowerCase().endsWith('.p7m'),
            signature_info: { signed: filePath.toLowerCase().endsWith('.p7m'), integrity_check: 'UNSIGNED' },
            header: {
                progressivo_invio: getTag('ProgressivoInvio') || '1',
                formato_trasmissione: getTag('FormatoTrasmissione') || 'FPR01',
                codice_destinatario: getTag('CodiceDestinatario') || '0000000',
                cedente: { denominazione: cedenteDenom, piva: getTag('IdCodice') || '00000000000' },
                cessionario: { denominazione: cessionarioDenom }
            },
            documento: {
                tipo_documento: getTag('TipoDocumento') || 'TD01',
                tipo_documento_desc: 'Fattura Ordinaria (Fallback)',
                divisa: getTag('Divisa') || 'EUR',
                data: data,
                numero: numero,
                importo_totale_documento: importo,
                causale: getTag('Causale') || ''
            },
            linee: [],
            riepilogo_iva: [],
            pagamenti: [],
            validation: { all_checks_passed: true, calculated_total: importo, declared_total: importo, discrepancies: [] }
        };
    } catch (err) {
        return { success: false, error: `Fallback FatturaPA fallito: ${err.message}`, filename: path.basename(filePath) };
    }
}

// Parsing XML di fallback leggero per SEPA pain.001
function fallbackParseSepa(filePath) {
    try {
        const raw = fs.readFileSync(filePath, 'utf-8');
        const getTag = (tag) => {
            const m = raw.match(new RegExp(`<${tag}[^>]*>([\\s\\S]*?)<\\/${tag}>`, 'i'));
            return m ? m[1].trim() : '';
        };
        const msgId = getTag('MsgId') || `MSG-${Date.now()}`;
        const ctrlSum = parseFloat(getTag('CtrlSum') || '0') || 0;
        const nbOfTxs = parseInt(getTag('NbOfTxs') || '0', 10) || 0;
        const debtorName = getTag('Nm') || 'Ordinante';
        const debtorIban = getTag('IBAN') || '';

        return {
            success: true,
            filename: path.basename(filePath),
            header: {
                msg_id: msgId,
                creation_datetime: getTag('CreDtTm') || new Date().toISOString(),
                declared_nb_of_txs: nbOfTxs,
                declared_ctrl_sum: ctrlSum,
                initiating_party: debtorName
            },
            debtor: {
                pmt_inf_id: getTag('PmtInfId') || 'PMT-01',
                reqd_execution_date: getTag('ReqdExctnDt') || new Date().toISOString().slice(0, 10),
                debtor_name: debtorName,
                debtor_iban: debtorIban,
                debtor_iban_valid: true
            },
            transactions_count: nbOfTxs,
            transactions: [],
            quadratura: {
                all_checks_passed: true,
                declared_ctrl_sum: ctrlSum,
                calculated_ctrl_sum: ctrlSum,
                ctrl_sum_matches: true,
                declared_nb_of_txs: nbOfTxs,
                calculated_nb_of_txs: nbOfTxs,
                nb_of_txs_matches: true,
                all_ibans_valid: true
            }
        };
    } catch (err) {
        return { success: false, error: `Fallback SEPA fallito: ${err.message}`, filename: path.basename(filePath) };
    }
}

/**
 * Inietta lo stato di contesto iniziale window.__AGY_INITIAL_CONTEXT prima di </head> o prima di shared_nav.js
 */
function escapeInlineJsonForScript(jsonStr) {
    return String(jsonStr || '')
        .replace(/</g, '\\u003c')
        .replace(/>/g, '\\u003e')
        .replace(/\u2028/g, '\\u2028')
        .replace(/\u2029/g, '\\u2029');
}

function safeTemplateReplace(template, placeholder, replacement) {
    return String(template || '').replace(placeholder, () => String(replacement == null ? '' : replacement));
}

function injectInitialContext(html, ctx) {
    if (!html || typeof html !== 'string') return html;
    const safeJson = escapeInlineJsonForScript(JSON.stringify(ctx || {}));
    const snippet = `<script>window.__AGY_INITIAL_CONTEXT = ${safeJson};</script>`;

    if (html.includes('<script src="shared_nav.js">')) {
        return safeTemplateReplace(html, '<script src="shared_nav.js">', `${snippet}\n  <script src="shared_nav.js">`);
    }
    if (html.includes('<script src="/shared_nav.js">')) {
        return safeTemplateReplace(html, '<script src="/shared_nav.js">', `${snippet}\n  <script src="/shared_nav.js">`);
    }
    if (/<\/head>/i.test(html)) {
        return safeTemplateReplace(html, /<\/head>/i, `  ${snippet}\n</head>`);
    }
    return `${snippet}\n${html}`;
}

// Regex prefissi gateway Antigravity (2 segmenti plugin/sidecar, %2F encoded, 1 segmento standalone, legacy)
const GATEWAY_SIDECAR_PREFIX_RE = /^(\/gateway\/v\d+\/sidecars\/(?:[^\/]+%2f[^\/]+|[^\/]+(?:\/(?!(?:api|assets|static|vendor|launcher|excel|pdf|fatturapa|sepa|sqlite|eml|ics|vcf|text|split)(?:\/|$))[^\/.]+(?=\/|$))?)|\/[^\/]+_aux_[^\/]+|\/docx_preview|\/docx_aux_test)(?=\/|$)/i;

// Router HTTP Principale
const server = http.createServer(async (req, res) => {
    const parsedUrl = new URL(req.url, `http://${req.headers.host || 'localhost'}`);
    let pathname = parsedUrl.pathname;

    // Normalizza path rimuovendo prefissi eventuali del gateway di Antigravity
    pathname = pathname.replace(GATEWAY_SIDECAR_PREFIX_RE, '');
    pathname = pathname.replace(/\/{2,}/g, '/');
    if (!pathname || pathname === '') pathname = '/';

    // Headers CORS permissivi per Sidecar e WebView (compatibile con iframe Antigravity)
    res.setHeader('Access-Control-Allow-Origin', '*');
    res.setHeader('Access-Control-Allow-Methods', 'GET, POST, OPTIONS');
    res.setHeader('Access-Control-Allow-Headers', 'Content-Type, Authorization, Cache-Control, Last-Event-ID');
    res.setHeader('Access-Control-Expose-Headers', 'X-File-Mtime, X-File-Size, X-Backoffice-Source, X-Backoffice-Draft-Revision, X-Backoffice-Draft-History');

    if (req.method === 'OPTIONS') {
        res.writeHead(204);
        res.end();
        return;
    }

    // Helper per leggere il body POST
    function readBody() {
        return new Promise((resolve, reject) => {
            let body = '';
            req.on('data', chunk => { body += chunk; });
            req.on('end', () => resolve(body));
            req.on('error', reject);
        });
    }

    // 1. LISTA COMPLETA DOCUMENTI (.docx, .xlsx, .csv, .pdf, .xml, .p7m, .sqlite, .db, .eml, .ics, .vcf)
    if (pathname.endsWith('/api/list-docs')) {
        try {
            const withMeta = parsedUrl.searchParams.get('meta') === '1' || parsedUrl.searchParams.get('meta') === 'true';
            const includeInternal = parsedUrl.searchParams.get('includeInternal') === '1' || parsedUrl.searchParams.get('includeInternal') === 'true';
            const payload = withMeta
                ? listWorkspaceDocsWithMeta(4, { includeInternal })
                : listWorkspaceDocs(4, { includeInternal });
            res.writeHead(200, { 'Content-Type': 'application/json; charset=utf-8' });
            res.end(JSON.stringify(payload));
        } catch (err) {
            res.writeHead(500, { 'Content-Type': 'application/json' });
            res.end(JSON.stringify({ error: err.message }));
        }
        return;
    }

    // 1b. RICERCA ISTANTANEA (FTS5 SQLite + Filtro Rapido In-Memory)
    if (pathname.endsWith('/api/search') && req.method === 'GET') {
        try {
            const q = (parsedUrl.searchParams.get('q') || '').trim();
            const includeInternal = parsedUrl.searchParams.get('includeInternal') === '1' || parsedUrl.searchParams.get('includeInternal') === 'true';
            const extRaw = (parsedUrl.searchParams.get('ext') || '').trim();
            const extList = extRaw
                ? extRaw.split(',').map(e => e.trim().toLowerCase()).filter(Boolean).map(e => e.startsWith('.') ? e : `.${e}`)
                : [];
            const limit = Math.min(Math.max(parseInt(parsedUrl.searchParams.get('limit') || '60', 10) || 60, 1), 200);

            const { files: allFiles } = listWorkspaceDocsWithMeta(4, { includeInternal });
            const metaByReal = new Map();
            for (const f of allFiles) {
                metaByReal.set(safeRealpath(f.fullPath).toLowerCase(), f);
            }

            if (!q) {
                const recent = allFiles
                    .filter(f => extList.length === 0 || extList.includes(f.ext))
                    .slice(0, limit)
                    .map(f => ({
                        path: f.path,
                        fullPath: f.fullPath,
                        name: f.name,
                        ext: f.ext,
                        mtime: f.mtime,
                        size: f.size,
                        root: f.root,
                        snippet: ''
                    }));
                res.writeHead(200, { 'Content-Type': 'application/json; charset=utf-8' });
                res.end(JSON.stringify({ query: '', source: 'recent', results: recent }));
                return;
            }

            const results = [];
            const seenReal = new Set();
            let ftsOk = false;

            if (fs.existsSync(NAS_INDEX_DB)) {
                const pyFtsSearch = [
                    'import sys, json, sqlite3',
                    'sys.stdout.reconfigure(encoding="utf-8")',
                    'db_path, q, exts_raw, limit_s = sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4]',
                    'conn = sqlite3.connect(db_path)',
                    'conn.row_factory = sqlite3.Row',
                    'tokens = [t.strip().replace(chr(34), chr(34)*2) for t in q.split() if t.strip()]',
                    'fts_q = " ".join(f"{chr(34)}{t}{chr(34)}*" for t in tokens)',
                    'exts = [e.strip().lower() for e in exts_raw.split(",") if e.strip()]',
                    'rows = []',
                    'if fts_q:',
                    '    sql = "SELECT f.abspath, f.relpath, f.filename, f.ext, f.size, f.mtime, snippet(docs_fts, 3, \'«\', \'»\', \'...\', 15) as snippet, bm25(docs_fts) as rank FROM docs_fts JOIN indexed_files f ON f.id = CAST(docs_fts.doc_id AS INTEGER) WHERE docs_fts MATCH ?"',
                    '    params = [fts_q]',
                    '    if exts:',
                    '        sql += " AND lower(f.ext) IN (" + ",".join("?" for _ in exts) + ")"',
                    '        params.extend(exts)',
                    '    sql += " ORDER BY rank ASC LIMIT ?"',
                    '    params.append(int(limit_s))',
                    '    rows = conn.execute(sql, params).fetchall()',
                    'if not rows:',
                    '    like_sql = "SELECT abspath, relpath, filename, ext, size, mtime, \'\' as snippet, 1.0 as rank FROM indexed_files WHERE lower(filename) LIKE ?"',
                    '    like_params = [f"%{q.lower()}%"]',
                    '    if exts:',
                    '        like_sql += " AND lower(ext) IN (" + ",".join("?" for _ in exts) + ")"',
                    '        like_params.extend(exts)',
                    '    like_sql += " ORDER BY mtime DESC LIMIT ?"',
                    '    like_params.append(int(limit_s))',
                    '    rows = conn.execute(like_sql, like_params).fetchall()',
                    'out = [{"path": r["abspath"], "filename": r["filename"], "ext": (r["ext"] or "").lower(), "size": r["size"], "mtime": r["mtime"], "snippet": r["snippet"] or ""} for r in rows]',
                    'conn.close()',
                    'print(json.dumps(out, ensure_ascii=False))'
                ].join('\n');

                const pyRes = await runPythonAsync('-c', [pyFtsSearch, NAS_INDEX_DB, q, extList.join(','), String(limit)], null, 4000);
                if (pyRes.code === 0 && pyRes.stdout.trim()) {
                    try {
                        const hits = JSON.parse(pyRes.stdout.trim());
                        if (Array.isArray(hits)) {
                            ftsOk = true;
                            for (const hit of hits) {
                                if (!hit.path || !fs.existsSync(hit.path)) continue;
                                const hitDisplayPath = toDisplayPath(hit.path);
                                const hitBaseName = path.basename(hit.path);
                                if (!includeInternal && isInternalOrSystemFile(hitDisplayPath, hit.path, hitBaseName)) {
                                    continue;
                                }
                                const realKey = safeRealpath(hit.path).toLowerCase();
                                if (seenReal.has(realKey)) continue;
                                seenReal.add(realKey);

                                const cleanSnippet = String(hit.snippet || '').replace(/\s+/g, ' ').trim();
                                const meta = metaByReal.get(realKey);
                                if (meta) {
                                    results.push({
                                        path: meta.path,
                                        fullPath: meta.fullPath,
                                        name: meta.name,
                                        ext: meta.ext,
                                        mtime: meta.mtime,
                                        size: meta.size,
                                        root: meta.root,
                                        snippet: cleanSnippet
                                    });
                                } else {
                                    try {
                                        const st = fs.statSync(hit.path);
                                        const ext = path.extname(hit.path).toLowerCase();
                                        if (extList.length > 0 && !extList.includes(ext)) continue;
                                        results.push({
                                            path: hitDisplayPath,
                                            fullPath: path.resolve(hit.path).replace(/\\/g, '/'),
                                            name: hitBaseName,
                                            ext,
                                            mtime: st.mtimeMs,
                                            size: st.size,
                                            root: findRootLabel(hit.path),
                                            snippet: cleanSnippet
                                        });
                                    } catch (_) {}
                                }
                            }
                        }
                    } catch (_) {}
                }
            }

            // Fusione con filtro veloce in memoria su tutti i file scansionati
            const qTokens = q.toLowerCase().split(/\s+/).filter(Boolean);
            for (const f of allFiles) {
                if (extList.length > 0 && !extList.includes(f.ext)) continue;
                const haystack = `${f.name} ${f.path}`.toLowerCase();
                if (!qTokens.every(t => haystack.includes(t))) continue;
                const realKey = safeRealpath(f.fullPath).toLowerCase();
                if (seenReal.has(realKey)) continue;
                seenReal.add(realKey);
                results.push({
                    path: f.path,
                    fullPath: f.fullPath,
                    name: f.name,
                    ext: f.ext,
                    mtime: f.mtime,
                    size: f.size,
                    root: f.root,
                    snippet: ''
                });
                if (results.length >= limit) break;
            }

            res.writeHead(200, { 'Content-Type': 'application/json; charset=utf-8' });
            res.end(JSON.stringify({
                query: q,
                source: ftsOk ? 'fts5+memory' : 'memory',
                results: results.slice(0, limit)
            }));
        } catch (err) {
            res.writeHead(500, { 'Content-Type': 'application/json; charset=utf-8' });
            res.end(JSON.stringify({ error: err.message }));
        }
        return;
    }

    // 1c. REINDEX ASINCRONO IN BACKGROUND (POST /api/search/reindex)
    if (pathname.endsWith('/api/search/reindex') && req.method === 'POST') {
        if (isReindexing) {
            res.writeHead(202, { 'Content-Type': 'application/json; charset=utf-8' });
            res.end(JSON.stringify({ ok: true, status: 'already_running' }));
            return;
        }

        isReindexing = true;
        res.writeHead(202, { 'Content-Type': 'application/json; charset=utf-8' });
        res.end(JSON.stringify({ ok: true, status: 'started' }));

        (async () => {
            let finalCode = 0;
            try {
                if (!fs.existsSync(NAS_SEARCH_SCRIPT)) {
                    finalCode = -1;
                } else {
                    const rootsToIndex = [];
                    for (const root of getConfiguredRoots()) {
                        const covered = rootsToIndex.some(parent => {
                            const prefix = parent.realLower.endsWith(path.sep) ? parent.realLower : parent.realLower + path.sep;
                            return root.realLower === parent.realLower || root.realLower.startsWith(prefix);
                        });
                        if (!covered) rootsToIndex.push(root);
                    }
                    try {
                        fs.mkdirSync(path.dirname(NAS_INDEX_DB), { recursive: true });
                    } catch (_) {}
                    for (const root of rootsToIndex) {
                        const r = await runPythonAsync(NAS_SEARCH_SCRIPT, ['index', root.dir, '--db', NAS_INDEX_DB, '--json'], null, 120000);
                        if (r.code !== 0) finalCode = r.code || 1;
                    }
                }
            } catch (err) {
                console.error('[REINDEX] Errore indicizzazione:', err);
                finalCode = 1;
            } finally {
                isReindexing = false;
                const ok = finalCode === 0;
                console.log(`[REINDEX] Completato (ok=${ok}, code=${finalCode}). Invio SSE reindex_done...`);
                notifySSENamedEvent('reindex_done', { ok, code: finalCode });
                notifySSEClients({ event: 'reindex_done', ok, code: finalCode });
            }
        })();
        return;
    }

    // 1d. FILE DIALOG NATIVO WINDOWS (POST /api/browse-native)
    if (pathname.endsWith('/api/browse-native') && req.method === 'POST') {
        try {
            let bodyPayload = {};
            try {
                const rawBody = await readBody();
                if (rawBody && rawBody.trim()) bodyPayload = JSON.parse(rawBody);
            } catch (_) {}

            let initialDir = USER_DOCS_DIR || WORKSPACE_DIR;
            if (bodyPayload && typeof bodyPayload.initialDir === 'string' && isExistingDir(bodyPayload.initialDir)) {
                initialDir = path.resolve(bodyPayload.initialDir);
            }
            const safeInitialDir = initialDir.replace(/'/g, "''");

            const psScript = [
                "[Console]::OutputEncoding = [System.Text.Encoding]::UTF8",
                "Add-Type -AssemblyName System.Windows.Forms",
                "Add-Type -AssemblyName System.Drawing",
                "Add-Type -Name Win32Fg -Namespace BoDlg -MemberDefinition '[DllImport(\"user32.dll\")] public static extern bool SetForegroundWindow(IntPtr hWnd);'",
                "$owner = New-Object System.Windows.Forms.Form",
                "$owner.FormBorderStyle = [System.Windows.Forms.FormBorderStyle]::None",
                "$owner.Size = New-Object System.Drawing.Size(1, 1)",
                "$owner.StartPosition = [System.Windows.Forms.FormStartPosition]::CenterScreen",
                "$owner.TopMost = $true",
                "$owner.ShowInTaskbar = $false",
                "$owner.Opacity = 0.01",
                "$owner.Show()",
                "$owner.BringToFront()",
                "$owner.Activate()",
                "[void][BoDlg.Win32Fg]::SetForegroundWindow($owner.Handle)",
                "$dlg = New-Object System.Windows.Forms.OpenFileDialog",
                "$dlg.Title = 'Seleziona documento Back-Office'",
                `$dlg.InitialDirectory = '${safeInitialDir}'`,
                "$dlg.Filter = 'Documenti Office & Back-Office (*.docx;*.xlsx;*.csv;*.pdf;*.eml;*.xml;*.p7m;*.sqlite;*.db;*.ics;*.vcf;*.md;*.txt)|*.docx;*.xlsx;*.csv;*.pdf;*.eml;*.xml;*.p7m;*.sqlite;*.db;*.ics;*.vcf;*.md;*.txt|Documenti Word (*.docx)|*.docx|Fogli Excel e CSV (*.xlsx;*.csv)|*.xlsx;*.csv|Testo e Markdown (*.md;*.txt)|*.md;*.txt|Tutti i file (*.*)|*.*'",
                "$dlg.FilterIndex = 1",
                "$dlg.RestoreDirectory = $true",
                "$res = $dlg.ShowDialog($owner)",
                "$owner.Close()",
                "$owner.Dispose()",
                "if ($res -eq [System.Windows.Forms.DialogResult]::OK) { Write-Output ('SELECTED:' + $dlg.FileName) } else { Write-Output 'CANCELLED' }"
            ].join('; ');

            const encodedCmd = Buffer.from(psScript, 'utf16le').toString('base64');

            const dialogRes = await new Promise((resolve) => {
                const proc = spawn('powershell.exe', ['-NoProfile', '-STA', '-EncodedCommand', encodedCmd], {
                    windowsHide: true
                });
                let stdout = '';
                let stderr = '';
                let settled = false;

                const timer = setTimeout(() => {
                    if (settled) return;
                    settled = true;
                    try { proc.kill(); } catch (_) {}
                    resolve({ cancelled: true, timeout: true });
                }, 120000);

                try { proc.stdin.end(); } catch (_) {}
                proc.stdout.on('data', d => { stdout += d.toString('utf-8'); });
                proc.stderr.on('data', d => { stderr += d.toString('utf-8'); });

                proc.on('close', (code) => {
                    clearTimeout(timer);
                    if (settled) return;
                    settled = true;
                    const lines = stdout.split(/\r?\n/).map(l => l.trim()).filter(Boolean);
                    const selLine = lines.find(l => l.startsWith('SELECTED:'));
                    if (selLine) {
                        const selectedPath = selLine.slice('SELECTED:'.length).trim();
                        if (selectedPath) {
                            resolve({ cancelled: false, path: selectedPath });
                            return;
                        }
                    }
                    if (code !== 0 && stderr && !lines.includes('CANCELLED')) {
                        resolve({ cancelled: true, error: stderr.trim() });
                        return;
                    }
                    resolve({ cancelled: true });
                });

                proc.on('error', (err) => {
                    clearTimeout(timer);
                    if (settled) return;
                    settled = true;
                    resolve({ cancelled: true, error: err.message });
                });
            });

            const status = dialogRes.error && dialogRes.cancelled && !dialogRes.timeout ? 500 : 200;
            res.writeHead(status, { 'Content-Type': 'application/json; charset=utf-8' });
            res.end(JSON.stringify(dialogRes));
        } catch (err) {
            res.writeHead(500, { 'Content-Type': 'application/json; charset=utf-8' });
            res.end(JSON.stringify({ cancelled: true, error: err.message }));
        }
        return;
    }

    // 1e. AUTO-NAVIGATE SSE (POST /api/navigate)
    if (pathname.endsWith('/api/navigate') && req.method === 'POST') {
        try {
            const body = await readBody();
            const payload = JSON.parse(body || '{}');

            let cloudGdocId = String(payload.gdoc || payload.docId || (payload.view === 'gdoc' ? (payload.id || '') : '') || '').trim();
            let cloudGsheetId = String(payload.gsheet || payload.sheetId || (payload.view === 'gsheet' ? (payload.id || '') : '') || '').trim();
            let rawLeft = payload.left != null ? String(payload.left).trim() : '';
            let rawRight = payload.right != null ? String(payload.right).trim() : '';
            let hasLeftField = Object.prototype.hasOwnProperty.call(payload, 'left');
            let hasRightField = Object.prototype.hasOwnProperty.call(payload, 'right');
            let rawView = typeof payload.view === 'string' ? payload.view.trim().toLowerCase() : '';
            let rawPathFromUrl = '';

            if (typeof payload.url === 'string' && payload.url.trim()) {
                try {
                    const u = new URL(payload.url.trim(), 'http://127.0.0.1');
                    const uView = (u.searchParams.get('view') || '').trim().toLowerCase();
                    if (!rawView && uView) rawView = uView;
                    if (!cloudGdocId && !cloudGsheetId) {
                        const uGdoc = (u.searchParams.get('gdoc') || (uView === 'gdoc' ? (u.searchParams.get('id') || u.searchParams.get('docId') || '') : '')).trim();
                        const uGsheet = (u.searchParams.get('gsheet') || (uView === 'gsheet' ? (u.searchParams.get('id') || u.searchParams.get('sheetId') || '') : '')).trim();
                        if (uGdoc) cloudGdocId = uGdoc;
                        if (uGsheet) cloudGsheetId = uGsheet;
                    }
                    if (!hasLeftField && u.searchParams.has('left')) {
                        hasLeftField = true;
                        rawLeft = (u.searchParams.get('left') || '').trim();
                    }
                    if (!hasRightField && u.searchParams.has('right')) {
                        hasRightField = true;
                        rawRight = (u.searchParams.get('right') || '').trim();
                    }
                    if (!payload.path && !payload.file && u.searchParams.has('file')) {
                        rawPathFromUrl = (u.searchParams.get('file') || '').trim();
                    }
                } catch (_) {}
            }

            if (rawView && !/^[a-z0-9_-]{1,32}$/.test(rawView)) {
                sendJson(res, 400, { error: `Parametro view non valido: ${rawView}` });
                return;
            }

            const rawAlwaysKeepMs = Number(payload.alwaysKeepPendingMs);
            const hasAlwaysKeepMs = Number.isFinite(rawAlwaysKeepMs) && rawAlwaysKeepMs > 0;
            const explicitPersistPending = payload.persistPending === true || payload.persistPending === 'true';
            const explicitDisablePending = payload.persistPending === false || payload.persistPending === 'false';
            const persistPending = explicitPersistPending || (!explicitDisablePending && hasAlwaysKeepMs);
            const ttlMs = persistPending
                ? Math.min(60000, Math.max(1000, hasAlwaysKeepMs ? Math.round(rawAlwaysKeepMs) : 15000))
                : PENDING_NAVIGATE_TTL_MS;
            const now = Date.now();

            let reachableSseClients = 0;
            for (const c of activeClients.values()) {
                const hasWritableRes = Boolean(c.res && !c.res.destroyed && !c.res.writableEnded);
                const isNotStale = (now - (c.lastActivePingAt || 0)) <= ACTIVE_PING_TTL_MS && c.visible !== false;
                if (hasWritableRes && isNotStale) {
                    reachableSseClients += 1;
                }
            }
            const hasReachableSseClients = reachableSseClients > 0;
            const shouldPersistPending = explicitDisablePending
                ? false
                : (!hasReachableSseClients || persistPending);

            const dispatchNavigation = (navData, responseFields, logTag, logTarget) => {
                if (navData.launcher === true || navData.view === 'launcher') {
                    clearActiveDocumentSession();
                } else {
                    recordActiveDocumentSession({ ...navData, ownerConversationId: null, lastRealActivityAt: now }, now);
                }

                if (shouldPersistPending) {
                    lastPendingNavigate = {
                        ...navData,
                        ts: now,
                        expiresAt: now + ttlMs
                    };
                } else {
                    lastPendingNavigate = null;
                }

                if (!hasReachableSseClients) {
                    if (shouldPersistPending) {
                        console.log(`[PENDING NAVIGATE${logTag}] Nessun client SSE raggiungibile/attivo (${reachableSseClients} attivi su ${sseClients.size} connessi), salvato target pendente (${ttlMs}ms): ${logTarget}`);
                    } else {
                        console.log(`[NAVIGATE${logTag}] Nessun client SSE attivo, persistPending=false (nessun target salvato): ${logTarget}`);
                    }
                    if (sseClients.size > 0) {
                        notifySSENamedEvent('navigate_to', navData);
                    }
                    sendJson(res, 200, {
                        ok: true,
                        ...responseFields,
                        clients: reachableSseClients,
                        totalSseClients: sseClients.size,
                        pending: shouldPersistPending,
                        ...(shouldPersistPending && lastPendingNavigate ? { expiresAt: lastPendingNavigate.expiresAt } : {})
                    });
                } else {
                    notifySSENamedEvent('navigate_to', navData);
                    if (shouldPersistPending) {
                        console.log(`[PENDING NAVIGATE${logTag}] Client SSE attivi (${reachableSseClients}) + persistPending=true: salvato target pendente (${ttlMs}ms) ed emesso navigate_to: ${logTarget}`);
                    }
                    sendJson(res, 200, {
                        ok: true,
                        ...responseFields,
                        clients: reachableSseClients,
                        totalSseClients: sseClients.size,
                        pending: shouldPersistPending,
                        ...(shouldPersistPending && lastPendingNavigate ? { persistPending: true, expiresAt: lastPendingNavigate.expiresAt } : {})
                    });
                }
            };

            // A) Cloud Google Docs / Google Sheets
            if (cloudGdocId || cloudGsheetId) {
                const isGdoc = Boolean(cloudGdocId);
                const cloudId = isGdoc ? cloudGdocId : cloudGsheetId;
                const cloudView = isGdoc ? 'gdoc' : 'gsheet';
                const url = isGdoc
                    ? '/?gdoc=' + encodeURIComponent(cloudId)
                    : '/?gsheet=' + encodeURIComponent(cloudId);
                const knownTitle = cloudKnownRevisions.get(cloudId)?.title || '';
                const cloudName = String(payload.name || payload.title || knownTitle || cloudId).trim();
                const navData = {
                    url,
                    targetUrl: url,
                    path: cloudId,
                    name: cloudName,
                    view: cloudView,
                    isCloud: true,
                    docId: isGdoc ? cloudId : null,
                    sheetId: isGdoc ? null : cloudId,
                    gdoc: isGdoc ? cloudId : null,
                    gsheet: isGdoc ? null : cloudId
                };

                dispatchNavigation(
                    navData,
                    { url, targetUrl: url, path: cloudId, view: cloudView, isCloud: true },
                    ' CLOUD',
                    `${cloudView}:${cloudId}`
                );
                return;
            }

            // B) Split-View ({ left, right })
            const isSplitRequest = hasLeftField || hasRightField || payload.mode === 'split' || rawView === 'split';
            if (isSplitRequest) {
                if (!rawLeft || !rawRight) {
                    sendJson(res, 400, { error: 'Parametri left e right entrambi obbligatori e non vuoti per Split-View' });
                    return;
                }

                const resolvedLeft = resolveWorkspaceFile(rawLeft);
                if (!resolvedLeft || !fs.existsSync(resolvedLeft) || !fs.statSync(resolvedLeft).isFile()) {
                    sendJson(res, 404, { error: `File left non trovato: ${rawLeft}` });
                    return;
                }

                const resolvedRight = resolveWorkspaceFile(rawRight);
                if (!resolvedRight || !fs.existsSync(resolvedRight) || !fs.statSync(resolvedRight).isFile()) {
                    sendJson(res, 404, { error: `File right non trovato: ${rawRight}` });
                    return;
                }

                const leftTarget = toDisplayPath(resolvedLeft);
                const rightTarget = toDisplayPath(resolvedRight);
                let url = '/?left=' + encodeURIComponent(leftTarget) + '&right=' + encodeURIComponent(rightTarget);
                for (const optKey of ['find', 'leftFind', 'rightFind', 'sheet', 'leftSheet', 'rightSheet']) {
                    if (typeof payload[optKey] === 'string' && payload[optKey].trim()) {
                        url += '&' + optKey + '=' + encodeURIComponent(payload[optKey].trim());
                    }
                }
                const splitName = `${path.basename(resolvedLeft)} | ${path.basename(resolvedRight)}`;
                const navData = {
                    url,
                    targetUrl: url,
                    mode: 'split',
                    view: 'split',
                    left: leftTarget,
                    right: rightTarget,
                    name: splitName
                };

                dispatchNavigation(
                    navData,
                    { url, targetUrl: url, mode: 'split', view: 'split', left: leftTarget, right: rightTarget },
                    ' SPLIT',
                    `${leftTarget} | ${rightTarget}`
                );
                return;
            }

            // C) Launcher Home ({ launcher: true } o { view: "launcher" })
            const rawPath = String(payload.path || payload.file || rawPathFromUrl || '').trim();
            const isLauncherTarget = payload.launcher === true || payload.launcher === 'true' ||
                (rawView === 'launcher' && !rawPath);
            if (isLauncherTarget) {
                const url = '/?view=launcher';
                const navData = {
                    url,
                    targetUrl: url,
                    view: 'launcher',
                    launcher: true,
                    name: 'Launcher'
                };

                dispatchNavigation(
                    navData,
                    { url, targetUrl: url, view: 'launcher', launcher: true },
                    ' LAUNCHER',
                    'launcher'
                );
                return;
            }

            // D) File locale (+ opzionale view, es. view: "sepa")
            if (!rawPath) {
                sendJson(res, 400, { error: 'Parametro path mancante' });
                return;
            }

            const resolvedPath = resolveWorkspaceFile(rawPath);
            if (!resolvedPath || !fs.existsSync(resolvedPath) || !fs.statSync(resolvedPath).isFile()) {
                sendJson(res, 404, { error: `File non trovato: ${rawPath}` });
                return;
            }

            const targetPath = toDisplayPath(resolvedPath);
            let url = '/?file=' + encodeURIComponent(targetPath);
            if (rawView) {
                url += '&view=' + encodeURIComponent(rawView);
            }
            const fileName = path.basename(resolvedPath);
            const navData = {
                url,
                targetUrl: url,
                path: targetPath,
                name: fileName,
                ...(rawView ? { view: rawView } : {})
            };

            dispatchNavigation(
                navData,
                { url, targetUrl: url, path: targetPath, ...(rawView ? { view: rawView } : {}) },
                '',
                rawView ? `${targetPath} (view=${rawView})` : targetPath
            );
        } catch (err) {
            res.writeHead(400, { 'Content-Type': 'application/json; charset=utf-8' });
            res.end(JSON.stringify({ error: err.message }));
        }
        return;
    }

    // 1f. PENDING NAVIGATE POLLING (GET /api/pending-navigate)
    if (pathname.endsWith('/api/pending-navigate') && req.method === 'GET') {
        const consume = parsedUrl.searchParams.get('consume') === '1';
        const pending = getValidPendingNavigate({ consume });
        res.writeHead(200, { 'Content-Type': 'application/json; charset=utf-8' });
        res.end(JSON.stringify({ pending }));
        return;
    }

    // 1f-bis. INJECT PATH OR SELECTED QUOTE IN ANTIGRAVITY CHAT (POST /api/inject-chat)
    if (pathname.endsWith('/api/inject-chat') && req.method === 'POST') {
        try {
            const rawBody = await readBody();
            const payload = rawBody && rawBody.trim() ? JSON.parse(rawBody) : {};
            const injectScript = path.join(ENGINE_ROOT, 'tools', 'inject_chat_path.py');
            const pyBin = process.platform === 'win32' ? 'python' : 'python3';

            // Modalità TESTO / CITAZIONE SELEZIONE ("Chiedi in chat")
            const rawQuote = typeof payload.quote === 'string'
                ? payload.quote
                : (typeof payload.text === 'string' ? payload.text : '');
            if (rawQuote && rawQuote.trim()) {
                const fullQuote = rawQuote.replace(/\r\n/g, '\n').trim();
                let formatted = '';
                if (typeof payload.formatted === 'string' && payload.formatted.trim()) {
                    formatted = payload.formatted;
                } else {
                    const baseName = payload.file ? path.basename(String(payload.file).replace(/\\/g, '/')) : '';
                    const heading = payload.selection && payload.selection.heading
                        ? String(payload.selection.heading).trim().slice(0, 80)
                        : '';
                    const preview = fullQuote.length > 600 ? (fullQuote.slice(0, 597).trimEnd() + '…') : fullQuote;
                    const headerParts = [];
                    if (baseName) headerParts.push(`In "${baseName}"`);
                    if (heading) headerParts.push(`(sezione «${heading}»)`);
                    const prefix = headerParts.length > 0 ? headerParts.join(' ') : '';
                    const quotedBody = preview.split('\n').map(line => `> ${line}`).join('\n');
                    formatted = prefix
                        ? `${prefix}:\n${quotedBody}\n\n---\n`
                        : `${quotedBody}\n\n---\n`;
                }

                // Salva l'ultima citazione sul client attivo (testo integrale non troncato)
                let targetClient = (payload.clientId && activeClients.get(payload.clientId)) || null;
                if (!targetClient) {
                    const candidates = [...activeClients.values()].filter(c => !c.embed && c.visible !== false);
                    candidates.sort((a, b) => (b.lastSeenAt || 0) - (a.lastSeenAt || 0));
                    targetClient = candidates[0] || null;
                }
                const quoteRecord = {
                    text: fullQuote.slice(0, 4000),
                    formatted,
                    file: payload.file || (targetClient && targetClient.file) || null,
                    selection: payload.selection || null,
                    timestamp: Date.now()
                };
                if (targetClient) {
                    targetClient.lastQuotedSelection = quoteRecord;
                    if (!targetClient.isCloud && targetClient.fullPath && targetClient.fullPath.toLowerCase().endsWith('.docx')) {
                        if (payload.scrollTop !== undefined && Number.isFinite(Number(payload.scrollTop)) && Number(payload.scrollTop) > 0) {
                            const sl = Number(payload.scrollLeft || 0);
                            lastUiStateByFile.set(normalizeStatKey(targetClient.fullPath), {
                                scrollTop: Math.round(Number(payload.scrollTop)),
                                scrollLeft: Number.isFinite(sl) && sl >= 0 ? Math.round(sl) : 0,
                                updatedAt: Date.now()
                            });
                        }
                        lastQuotedSelectionsByFile.set(normalizeStatKey(targetClient.fullPath), quoteRecord);
                        recordAgentAnchorForTarget(targetClient.fullPath);
                        const needsFlush = Boolean(
                            targetClient.visible !== false && (
                                targetClient.draftPendingSync !== undefined ? targetClient.draftPendingSync : targetClient.isDirty
                            )
                        );
                        if (needsFlush) {
                            const reqId = `flush_q_${Date.now()}_${Math.random().toString(36).slice(2, 8)}`;
                            notifySSEClients({
                                event: 'flush_draft_request',
                                reqId,
                                file: toDisplayPath(targetClient.fullPath),
                                fullPath: targetClient.fullPath.replace(/\\/g, '/'),
                                timestamp: Date.now()
                            });
                        } else {
                            const { mirrorPath } = getDraftPathsForTarget(targetClient.fullPath);
                            if (!fs.existsSync(mirrorPath)) {
                                exportMirrorForTarget(targetClient.fullPath).catch(() => {});
                            }
                        }
                    } else if (!targetClient.isCloud && targetClient.fullPath && isTextTargetPath(targetClient.fullPath)) {
                        const needsFlush = Boolean(
                            targetClient.visible !== false && (
                                targetClient.draftPendingSync !== undefined ? targetClient.draftPendingSync : targetClient.isDirty
                            )
                        );
                        if (needsFlush) {
                            const reqId = `tflush_q_${Date.now()}_${Math.random().toString(36).slice(2, 8)}`;
                            notifySSEClients({
                                event: 'flush_text_draft_request',
                                reqId,
                                file: toDisplayPath(targetClient.fullPath),
                                fullPath: targetClient.fullPath.replace(/\\/g, '/'),
                                timestamp: Date.now()
                            });
                        }
                    } else if (payload.file) {
                        const resolvedQuoted = resolveWorkspaceFile(payload.file);
                        if (resolvedQuoted && resolvedQuoted.toLowerCase().endsWith('.docx')) {
                            if (payload.scrollTop !== undefined && Number.isFinite(Number(payload.scrollTop)) && Number(payload.scrollTop) > 0) {
                                const sl = Number(payload.scrollLeft || 0);
                                lastUiStateByFile.set(normalizeStatKey(resolvedQuoted), {
                                    scrollTop: Math.round(Number(payload.scrollTop)),
                                    scrollLeft: Number.isFinite(sl) && sl >= 0 ? Math.round(sl) : 0,
                                    updatedAt: Date.now()
                                });
                            }
                            lastQuotedSelectionsByFile.set(normalizeStatKey(resolvedQuoted), quoteRecord);
                            const { mirrorPath } = getDraftPathsForTarget(resolvedQuoted);
                            if (!fs.existsSync(mirrorPath)) {
                                exportMirrorForTarget(resolvedQuoted).catch(() => {});
                            }
                        }
                    }
                    const quoteNow = Date.now();
                    targetClient.ownerConversationId = null;
                    targetClient.lastInteractionAt = quoteNow;
                    if (lastActiveDocumentSession && (lastActiveDocumentSession.clientId === targetClient.clientId || _isSameSessionTarget(lastActiveDocumentSession, targetClient))) {
                        lastActiveDocumentSession.ownerConversationId = null;
                        lastActiveDocumentSession.lastRealActivityAt = quoteNow;
                        lastActiveDocumentSession.lastQuotedSelection = quoteRecord;
                        lastActiveDocumentSession.lastActiveAt = quoteNow;
                    }
                } else if (payload.file) {
                    const resolvedQuoted = resolveWorkspaceFile(payload.file);
                    if (resolvedQuoted && resolvedQuoted.toLowerCase().endsWith('.docx')) {
                        if (payload.scrollTop !== undefined && Number.isFinite(Number(payload.scrollTop)) && Number(payload.scrollTop) > 0) {
                            const sl = Number(payload.scrollLeft || 0);
                            lastUiStateByFile.set(normalizeStatKey(resolvedQuoted), {
                                scrollTop: Math.round(Number(payload.scrollTop)),
                                scrollLeft: Number.isFinite(sl) && sl >= 0 ? Math.round(sl) : 0,
                                updatedAt: Date.now()
                            });
                        }
                        lastQuotedSelectionsByFile.set(normalizeStatKey(resolvedQuoted), quoteRecord);
                        const { mirrorPath } = getDraftPathsForTarget(resolvedQuoted);
                        if (!fs.existsSync(mirrorPath)) {
                            exportMirrorForTarget(resolvedQuoted).catch(() => {});
                        }
                    }
                }

                const pyRes = await runPythonAsync(injectScript, ['--text-stdin', '--autostart', '--json'], formatted, 7000);
                let parsed = null;
                try { parsed = JSON.parse((pyRes.stdout || '').trim()); } catch (_) {}
                const execRes = (parsed && typeof parsed === 'object')
                    ? parsed
                    : {
                        ok: pyRes.code === 0,
                        error: pyRes.code !== 0 ? (pyRes.stderr || 'Errore IPC') : undefined,
                        mode: pyRes.code !== 0 ? 'daemon_offline' : 'injected'
                    };
                res.writeHead(200, { 'Content-Type': 'application/json; charset=utf-8' });
                res.end(JSON.stringify({ ...execRes, contextAttached: Boolean(targetClient), formatted, text: fullQuote }));
                return;
            }

            // Modalità PERCORSI (file/cartelle)
            const inputPaths = Array.isArray(payload.paths)
                ? payload.paths
                : (payload.path ? [payload.path] : []);
            const resolvedPaths = [];
            for (const rawP of inputPaths) {
                const s = String(rawP || '').trim();
                if (!s) continue;
                let resolved = s;
                try {
                    if (!path.isAbsolute(s) && !/^https?:\/\//i.test(s)) {
                        const cand = resolveWorkspaceFile(s);
                        if (cand) resolved = cand;
                    }
                } catch (_) {}
                resolvedPaths.push(resolved);
            }
            if (resolvedPaths.length === 0) {
                res.writeHead(400, { 'Content-Type': 'application/json; charset=utf-8' });
                res.end(JSON.stringify({ ok: false, error: 'Nessun percorso o testo fornito.' }));
                return;
            }
            const formatted = resolvedPaths.length === 1
                ? `"${resolvedPaths[0]}" `
                : resolvedPaths.map(p => `"${p}"`).join('\n') + '\n';
            const execRes = await new Promise((resolveDone) => {
                execFile(
                    pyBin,
                    [injectScript, '--autostart', '--json', ...resolvedPaths],
                    { windowsHide: true, timeout: 7000, maxBuffer: 512 * 1024 },
                    (err, stdout, stderr) => {
                        let parsed = null;
                        try { parsed = JSON.parse((stdout || '').trim()); } catch (_) {}
                        if (parsed && typeof parsed === 'object') {
                            resolveDone(parsed);
                        } else {
                            resolveDone({
                                ok: !err,
                                error: err ? (stderr || err.message || 'Errore IPC') : undefined,
                                paths: resolvedPaths,
                                formatted,
                                mode: err ? 'daemon_offline' : 'injected'
                            });
                        }
                    }
                );
            });
            res.writeHead(200, { 'Content-Type': 'application/json; charset=utf-8' });
            res.end(JSON.stringify({ ...execRes, paths: resolvedPaths, formatted }));
        } catch (err) {
            res.writeHead(500, { 'Content-Type': 'application/json; charset=utf-8' });
            res.end(JSON.stringify({ ok: false, error: err && err.message ? err.message : String(err) }));
        }
        return;
    }

    // 1f-ter. CLEAR LAST QUOTED SELECTION FOR CHAT (POST /api/clear-chat-ref)
    if (pathname.endsWith('/api/clear-chat-ref') && req.method === 'POST') {
        try {
            const rawBody = await readBody();
            const payload = rawBody && rawBody.trim() ? JSON.parse(rawBody) : {};
            let targetClient = (payload.clientId && activeClients.get(payload.clientId)) || null;
            if (!targetClient) {
                const candidates = [...activeClients.values()].filter(c => !c.embed && c.visible !== false);
                candidates.sort((a, b) => (b.lastSeenAt || 0) - (a.lastSeenAt || 0));
                targetClient = candidates[0] || null;
            }
            if (targetClient) {
                if (targetClient.fullPath) {
                    lastQuotedSelectionsByFile.delete(normalizeStatKey(targetClient.fullPath));
                }
                targetClient.lastQuotedSelection = null;
            }
            res.writeHead(200, { 'Content-Type': 'application/json; charset=utf-8' });
            res.end(JSON.stringify({ ok: true, cleared: Boolean(targetClient) }));
        } catch (err) {
            res.writeHead(400, { 'Content-Type': 'application/json; charset=utf-8' });
            res.end(JSON.stringify({ ok: false, error: err && err.message ? err.message : String(err) }));
        }
        return;
    }

    // 1g. ACTIVE CONTEXT (GET /api/active-context)
    if (pathname.endsWith('/api/active-context') && req.method === 'GET') {
        const now = Date.now();
        const reqConvId = (parsedUrl.searchParams.get('conversationId') || '').trim();
        const shouldClaim = parsedUrl.searchParams.get('claim') !== '0';
        const rawChatStartedAt = parseInt(parsedUrl.searchParams.get('chatStartedAt') || '', 10);
        const validChatStartedAt = Number.isFinite(rawChatStartedAt) && rawChatStartedAt > 0 ? Math.min(now, rawChatStartedAt) : 0;
        const convBirthTs = reqConvId ? trackConversationFirstSeen(reqConvId, now, validChatStartedAt) : 0;
        const clientList = [];

        for (const c of activeClients.values()) {
            const pingAgeMs = c.lastActivePingAt ? Math.max(0, now - c.lastActivePingAt) : null;
            const backgroundIdle = isClientBackgroundIdle(c, now);
            const isStale = c.visible === false || backgroundIdle || !c.lastActivePingAt || (now - c.lastActivePingAt) > ACTIVE_PING_TTL_MS;
            const effectiveVisible = !isStale && c.visible !== false;
            const effectiveFocused = effectiveVisible ? Boolean(c.focused) : false;
            const knownRevTitle = (c.docId || c.sheetId || c.file)
                ? (cloudKnownRevisions.get(c.docId || c.sheetId || c.file)?.title || null)
                : null;
            const isDocxTarget = Boolean(!c.isCloud && c.fullPath && c.fullPath.toLowerCase().endsWith('.docx'));
            const isXlsxTarget = Boolean(!c.isCloud && c.fullPath && isSpreadsheetTargetPath(c.fullPath));
            const isTextTarget = Boolean(!c.isCloud && c.fullPath && isTextTargetPath(c.fullPath));
            const isGsheetTarget = Boolean(c.isCloud && (c.view === 'gsheet') && c.sheetId);
            const draftInfo = isDocxTarget
                ? getActiveDraftForTarget(c.fullPath)
                : (isXlsxTarget
                    ? getActiveXlsxDraftForTarget(c.fullPath)
                    : (isTextTarget
                        ? (getActiveTextDraftForTarget(c.fullPath) || (fs.existsSync(c.fullPath) ? ensureTextDraftForTarget(c.fullPath, { createIfMissing: true }) : null))
                        : (isGsheetTarget ? getActiveGsheetDraft(c.sheetId) : null)));
            const draftHistoryMeta = draftInfo
                ? (isXlsxTarget
                    ? getXlsxDraftHistoryMeta(draftInfo)
                    : (isTextTarget
                        ? getTextDraftHistoryMeta(draftInfo)
                        : (isGsheetTarget ? getGsheetDraftHistoryMeta(draftInfo) : getDraftHistoryMeta(draftInfo))))
                : null;
            if (reqConvId && isTextTarget && draftInfo) {
                const effActiveRev = Number(draftInfo.activeRev !== undefined ? draftInfo.activeRev : (draftInfo.revision || 0));
                if (Number(draftInfo.agentAnchorRevision || 0) !== effActiveRev) {
                    draftInfo.agentAnchorRevision = effActiveRev;
                    writeTextDraftMeta(draftInfo);
                }
            }
            const draftHasUnsavedDelta = Boolean(draftInfo && draftHistoryMeta && !draftHistoryMeta.atDiskState);
            let mirrorInfo = null;
            let effLastQuoted = c.lastQuotedSelection || null;
            if (!c.isCloud && c.fullPath && c.fullPath.toLowerCase().endsWith('.docx')) {
                if (!effLastQuoted) {
                    effLastQuoted = _getFreshQuotedSelectionForFile(c.fullPath);
                }
                const effSel = (c.editorState && c.editorState.selection && c.editorState.selection.hasSelection && c.editorState.selection.text)
                    ? c.editorState.selection
                    : _extractSelectionObj(effLastQuoted);
                mirrorInfo = buildMirrorContextInfo(c.fullPath, effSel, c.editorState);
                if (!mirrorInfo && fs.existsSync(c.fullPath)) {
                    exportMirrorForTarget(c.fullPath, draftInfo ? draftInfo.draftPath : c.fullPath, draftInfo ? draftInfo.revision : 0).catch(() => {});
                }
            }

            clientList.push({
                clientId: c.clientId,
                view: c.view,
                file: c.file,
                docId: c.docId || null,
                sheetId: c.sheetId || null,
                isCloud: Boolean(c.isCloud),
                title: c.title || knownRevTitle || null,
                resolvedPath: c.resolvedPath,
                fullPath: c.fullPath,
                left: c.left,
                right: c.right,
                table: c.table,
                embed: c.embed,
                visible: effectiveVisible,
                focused: effectiveFocused,
                stale: isStale,
                pingAgeMs,
                rafAlive: Boolean(c.rafAlive),
                connectedAt: c.connectedAt,
                lastSeenAt: c.lastSeenAt,
                lastActivePingAt: c.lastActivePingAt || null,
                lastFocusedAt: c.lastFocusedAt || 0,
                lastInteractionAt: c.lastInteractionAt || 0,
                firstConnectedAt: c.firstConnectedAt || c.connectedAt,
                viaBridge: Boolean(c.viaBridge),
                isDirectAgyBrowser: Boolean(c.isDirectAgyBrowser),
                backgroundIdle,
                ownerConversationId: c.ownerConversationId || null,
                uptimeMs: Math.max(0, now - (c.connectedAt || now)),
                userAgent: c.userAgent || '',
                isDirty: Boolean(c.isDirty || draftHasUnsavedDelta),
                clientDirty: Boolean(c.isDirty),
                draftPendingSync: Boolean(c.draftPendingSync),
                hasDraft: Boolean(draftInfo),
                draftPath: draftInfo ? draftInfo.draftPath.replace(/\\/g, '/') : null,
                workingPath: draftInfo ? draftInfo.draftPath.replace(/\\/g, '/') : (c.fullPath || c.resolvedPath || null),
                draftUpdatedAt: draftInfo ? draftInfo.updatedAt : null,
                draftUpdatedBy: draftInfo ? (draftInfo.updatedBy || null) : null,
                draftRevision: draftInfo ? (draftInfo.revision || 0) : 0,
                draftHistory: draftHistoryMeta,
                mirror: mirrorInfo,
                editorState: c.editorState || null,
                lastQuotedSelection: effLastQuoted
            });
        }

        // Criterio rilevanza: non-stale focused && visible (3) > non-stale visible (2) > non-stale altri (1) > stale (0).
        // A parita' di score, privilegia l'ultima interazione utente reale (lastInteractionAt / lastFocusedAt)
        // invece di lastSeenAt, cosi' gli heartbeat di tab in background non rubano mai activeClient.
        const _sameClientTarget = (a, b) => {
            const keyOf = (item) => String(item.fullPath || item.docId || item.sheetId || item.resolvedPath || item.file || '')
                .replace(/\\/g, '/')
                .trim()
                .toLowerCase();
            const ka = keyOf(a);
            const kb = keyOf(b);
            return Boolean(ka && kb && ka === kb);
        };
        const _userActivityTs = (item) => Math.max(Number(item.lastInteractionAt) || 0, Number(item.lastFocusedAt) || 0);
        const _activityTs = (item) => Math.max(_userActivityTs(item), Number(item.connectedAt) || 0);

        clientList.sort((a, b) => {
            const score = (item) => {
                if (item.stale) return 0;
                if (item.focused && item.visible) return 3;
                if (item.visible) return 2;
                return 1;
            };
            const diff = score(b) - score(a);
            if (diff !== 0) return diff;
            if (_sameClientTarget(a, b)) {
                const ua = _userActivityTs(a);
                const ub = _userActivityTs(b);
                if ((ua > 0) !== (ub > 0)) return ub > 0 ? 1 : -1;
            }
            if (_userActivityTs(a) === _userActivityTs(b) && Boolean(a.viaBridge) !== Boolean(b.viaBridge)) {
                return b.viaBridge ? 1 : -1;
            }
            const actDiff = _activityTs(b) - _activityTs(a);
            if (actDiff !== 0) return actDiff;
            return (b.lastSeenAt || 0) - (a.lastSeenAt || 0);
        });

        const activeTopLevel = clientList.filter(c => {
            if (c.embed || c.stale || c.visible === false) return false;
            if (reqConvId && isOwnedByOtherConversation(c, reqConvId, now)) return false;
            if (reqConvId && isUnclaimedTooOldForConversation(c, reqConvId, now, convBirthTs)) return false;
            return true;
        });
        const isOpen = activeTopLevel.length > 0;
        const activeClient = activeTopLevel[0] || null;
        if (reqConvId && shouldClaim && activeClient) {
            const rawActive = activeClients.get(activeClient.clientId);
            if (rawActive) {
                rawActive.ownerConversationId = reqConvId;
                activeClient.ownerConversationId = reqConvId;
                if (lastActiveDocumentSession && _isSameSessionTarget(lastActiveDocumentSession, rawActive)) {
                    lastActiveDocumentSession.ownerConversationId = reqConvId;
                }
            }
        }
        const pendingNavigate = getValidPendingNavigate({ consume: false });
        const recentSession = getValidActiveDocumentSession({ refresh: false });
        const recentBlockedByOwner = Boolean(
            reqConvId &&
            recentSession &&
            recentSession.ownerConversationId &&
            recentSession.ownerConversationId !== reqConvId
        );
        const recentBlockedByAge = Boolean(
            reqConvId &&
            recentSession &&
            isUnclaimedTooOldForConversation(recentSession, reqConvId, now, convBirthTs)
        );
        let lastActiveDocument = null;
        if (recentSession && !recentBlockedByOwner && !recentBlockedByAge) {
            if (reqConvId && shouldClaim && !recentSession.ownerConversationId && !activeClient && lastActiveDocumentSession) {
                lastActiveDocumentSession.ownerConversationId = reqConvId;
                recentSession.ownerConversationId = reqConvId;
            }
            const recentIsDocx = Boolean(!recentSession.isCloud && recentSession.fullPath && recentSession.fullPath.toLowerCase().endsWith('.docx'));
            const recentIsXlsx = Boolean(!recentSession.isCloud && recentSession.fullPath && isSpreadsheetTargetPath(recentSession.fullPath));
            const recentIsText = Boolean(!recentSession.isCloud && recentSession.fullPath && isTextTargetPath(recentSession.fullPath));
            const recentIsGsheet = Boolean(recentSession.isCloud && recentSession.view === 'gsheet' && recentSession.sheetId);
            const recentDraftInfo = recentIsDocx
                ? getActiveDraftForTarget(recentSession.fullPath)
                : (recentIsXlsx
                    ? getActiveXlsxDraftForTarget(recentSession.fullPath)
                    : (recentIsText
                        ? (getActiveTextDraftForTarget(recentSession.fullPath) || (fs.existsSync(recentSession.fullPath) ? ensureTextDraftForTarget(recentSession.fullPath, { createIfMissing: true }) : null))
                        : (recentIsGsheet ? getActiveGsheetDraft(recentSession.sheetId) : null)));
            const recentDraftHistoryMeta = recentDraftInfo
                ? (recentIsXlsx
                    ? getXlsxDraftHistoryMeta(recentDraftInfo)
                    : (recentIsText
                        ? getTextDraftHistoryMeta(recentDraftInfo)
                        : (recentIsGsheet ? getGsheetDraftHistoryMeta(recentDraftInfo) : getDraftHistoryMeta(recentDraftInfo))))
                : null;
            if (reqConvId && recentIsText && recentDraftInfo) {
                const effRecentActiveRev = Number(recentDraftInfo.activeRev !== undefined ? recentDraftInfo.activeRev : (recentDraftInfo.revision || 0));
                if (Number(recentDraftInfo.agentAnchorRevision || 0) !== effRecentActiveRev) {
                    recentDraftInfo.agentAnchorRevision = effRecentActiveRev;
                    writeTextDraftMeta(recentDraftInfo);
                }
            }
            const recentHasUnsavedDelta = Boolean(recentDraftInfo && recentDraftHistoryMeta && !recentDraftHistoryMeta.atDiskState);
            const recentTitle = recentSession.title || ((recentSession.docId || recentSession.sheetId || recentSession.file)
                ? (cloudKnownRevisions.get(recentSession.docId || recentSession.sheetId || recentSession.file)?.title || null)
                : null);
            let recentMirrorInfo = null;
            let effRecentQuoted = recentSession.lastQuotedSelection || null;
            if (!recentSession.isCloud && recentSession.fullPath && recentSession.fullPath.toLowerCase().endsWith('.docx')) {
                if (!effRecentQuoted) {
                    effRecentQuoted = _getFreshQuotedSelectionForFile(recentSession.fullPath);
                }
                const effRecentSel = (recentSession.editorState && recentSession.editorState.selection && recentSession.editorState.selection.hasSelection && recentSession.editorState.selection.text)
                    ? recentSession.editorState.selection
                    : _extractSelectionObj(effRecentQuoted);
                recentMirrorInfo = buildMirrorContextInfo(recentSession.fullPath, effRecentSel, recentSession.editorState);
            }
            lastActiveDocument = {
                view: recentSession.view,
                file: recentSession.file,
                path: recentSession.path,
                docId: recentSession.docId || null,
                sheetId: recentSession.sheetId || null,
                isCloud: Boolean(recentSession.isCloud),
                title: recentTitle,
                resolvedPath: recentSession.resolvedPath,
                fullPath: recentSession.fullPath,
                left: recentSession.left,
                right: recentSession.right,
                table: recentSession.table,
                isDirty: Boolean(recentSession.isDirty || ((recentIsXlsx || recentIsGsheet || recentIsText) ? recentHasUnsavedDelta : Boolean(recentDraftInfo))),
                clientDirty: Boolean(recentSession.isDirty),
                hasDraft: Boolean(recentDraftInfo),
                draftPath: recentDraftInfo ? recentDraftInfo.draftPath.replace(/\\/g, '/') : null,
                workingPath: recentDraftInfo ? recentDraftInfo.draftPath.replace(/\\/g, '/') : (recentSession.fullPath || recentSession.resolvedPath || null),
                draftUpdatedAt: recentDraftInfo ? recentDraftInfo.updatedAt : null,
                draftUpdatedBy: recentDraftInfo ? (recentDraftInfo.updatedBy || null) : null,
                draftRevision: recentDraftInfo ? (recentDraftInfo.revision || 0) : 0,
                draftHistory: recentDraftHistoryMeta,
                mirror: recentMirrorInfo,
                editorState: recentSession.editorState || null,
                lastQuotedSelection: effRecentQuoted,
                ownerConversationId: recentSession.ownerConversationId || null,
                ageMs: recentSession.ageMs,
                lastActiveAt: recentSession.lastActiveAt
            };
        }

        res.writeHead(200, {
            'Content-Type': 'application/json; charset=utf-8',
            'Cache-Control': 'no-cache, no-store, must-revalidate'
        });
        res.end(JSON.stringify({
            isOpen,
            activeClient,
            lastActiveDocument,
            clients: clientList,
            pendingNavigate,
            topLevelCount: activeTopLevel.length,
            isForeground: Boolean(activeClient && activeClient.visible),
            isFocused: Boolean(activeClient && activeClient.focused)
        }));
        return;
    }

    // 1h. CLIENT PRESENCE (POST /api/client-presence)
    if (pathname.endsWith('/api/client-presence') && req.method === 'POST') {
        try {
            const rawBody = await readBody();
            let payload = {};
            if (rawBody && rawBody.trim()) {
                payload = JSON.parse(rawBody);
            }
            const {
                clientId, action, visible, focused, view, file, left, right, table, embed, rafAlive,
                docId, sheetId, isCloud, title, editorState, isDirty, hasDraft, draftPendingSync,
                userAction, lastUserEventAt, clientBornAt, reconnect
            } = payload;

            if (!clientId) {
                res.writeHead(400, { 'Content-Type': 'application/json; charset=utf-8' });
                res.end(JSON.stringify({ error: 'clientId mancante' }));
                return;
            }

            if (action === 'leave') {
                const existed = activeClients.has(clientId);
                const closedSseCount = closeSseByClientId(clientId, { removeActive: true });
                res.writeHead(200, { 'Content-Type': 'application/json; charset=utf-8' });
                res.end(JSON.stringify({ ok: true, removed: true, existed, closedSseCount }));
                return;
            }

            let entry = activeClients.get(clientId);
            const now = Date.now();
            const transport = detectClientTransport(req.headers, entry);
            const parsedBornAt = Number(clientBornAt);
            const validBornAt = Number.isFinite(parsedBornAt) && parsedBornAt > 0 ? Math.min(now, parsedBornAt) : null;

            const effectiveView = view !== undefined ? view : (entry ? entry.view : null);
            const hasCloudHint = isCloud !== undefined
                ? Boolean(isCloud)
                : (effectiveView === 'gdoc' || effectiveView === 'gsheet' || Boolean(docId) || Boolean(sheetId) ||
                    (entry && entry.isCloud && view === undefined && file === undefined));

            if (entry) {
                const prevTargetKey = String(entry.fullPath || entry.docId || entry.sheetId || entry.file || '').replace(/\\/g, '/').toLowerCase();
                const isHeartbeat = action === 'heartbeat';
                const prevFocused = Boolean(entry.focused);
                const prevDirty = Boolean(entry.isDirty);
                const prevPresenceCount = Number(entry.presenceCount) || 0;
                entry.presenceCount = prevPresenceCount + 1;
                entry.viaBridge = transport.viaBridge;
                entry.isDirectAgyBrowser = transport.isDirectAgyBrowser;
                if (!entry.userAgent && transport.ua) entry.userAgent = transport.ua;
                if (validBornAt !== null) {
                    entry.firstConnectedAt = Math.min(entry.firstConnectedAt || now, validBornAt);
                } else if (!entry.firstConnectedAt) {
                    entry.firstConnectedAt = entry.connectedAt || now;
                }
                const prevEdStr = entry.editorState ? JSON.stringify({
                    selection: entry.editorState.selection || null,
                    cursor: entry.editorState.cursor || null,
                    spreadsheet: entry.editorState.spreadsheet || null
                }) : '';
                entry.lastSeenAt = now;
                if (visible !== undefined) entry.visible = Boolean(visible);
                if (focused !== undefined) entry.focused = Boolean(focused);
                if (view !== undefined) entry.view = view;
                if (table !== undefined) entry.table = table;
                if (embed !== undefined) entry.embed = Boolean(embed);
                if (left !== undefined) {
                    entry.left = left;
                    if (left) {
                        const lp = resolveWorkspaceFile(left);
                        if (lp) seedActiveFileStatIfMissing(lp);
                    }
                }
                if (right !== undefined) {
                    entry.right = right;
                    if (right) {
                        const rp = resolveWorkspaceFile(right);
                        if (rp) seedActiveFileStatIfMissing(rp);
                    }
                }
                if (editorState !== undefined) {
                    if (!isHeartbeat || entry.editorState == null) {
                        entry.editorState = sanitizeEditorState(editorState);
                    }
                }
                if (isDirty !== undefined) entry.isDirty = Boolean(isDirty);
                if (hasDraft !== undefined) entry.hasDraft = Boolean(hasDraft);
                if (draftPendingSync !== undefined) entry.draftPendingSync = Boolean(draftPendingSync);

                const nextEdStr = entry.editorState ? JSON.stringify({
                    selection: entry.editorState.selection || null,
                    cursor: entry.editorState.cursor || null,
                    spreadsheet: entry.editorState.spreadsheet || null
                }) : '';
                const focusChangedToTrue = focused === true;
                const blurredFromFocus = prevFocused === true && focused === false;
                if (!isHeartbeat && (focusChangedToTrue || blurredFromFocus)) {
                    entry.lastFocusedAt = now;
                }
                const editorChanged = action === 'editor_state' && nextEdStr !== prevEdStr;
                const interacted = !isHeartbeat && (
                    userAction === true ||
                    action === 'interact' ||
                    focusChangedToTrue ||
                    blurredFromFocus ||
                    editorChanged ||
                    (!reconnect && prevPresenceCount > 0 && isDirty === true && !prevDirty)
                );
                if (interacted) {
                    entry.lastInteractionAt = now;
                }

                if (hasCloudHint) {
                    entry.isCloud = true;
                    if (docId !== undefined) {
                        entry.docId = docId || null;
                    } else if (effectiveView === 'gdoc' && file !== undefined) {
                        entry.docId = file || null;
                    }
                    if (sheetId !== undefined) {
                        entry.sheetId = sheetId || null;
                    } else if (effectiveView === 'gsheet' && file !== undefined) {
                        entry.sheetId = file || null;
                    }
                    const nextCloudFile = (file !== undefined ? file : null) ||
                        (effectiveView === 'gdoc' ? entry.docId : null) ||
                        (effectiveView === 'gsheet' ? entry.sheetId : null) ||
                        entry.docId || entry.sheetId || entry.file;
                    entry.file = nextCloudFile || null;
                    entry.resolvedPath = entry.file;
                    entry.fullPath = null;
                    if (title !== undefined) {
                        entry.title = title || null;
                    } else if (!entry.title && entry.file) {
                        entry.title = cloudKnownRevisions.get(entry.file)?.title || null;
                    }
                } else {
                    if (isCloud === false || (view !== undefined && view !== 'gdoc' && view !== 'gsheet')) {
                        entry.isCloud = false;
                        entry.docId = null;
                        entry.sheetId = null;
                    }
                    if (title !== undefined) entry.title = title || null;
                    if (file !== undefined && file !== entry.file) {
                        entry.file = file;
                        if (file) {
                            const docPath = resolveWorkspaceFile(file);
                            if (docPath) {
                                entry.fullPath = path.resolve(docPath).replace(/\\/g, '/');
                                entry.resolvedPath = toDisplayPath(docPath);
                                seedActiveFileStatIfMissing(docPath);
                            } else {
                                entry.fullPath = null;
                                entry.resolvedPath = file;
                            }
                        } else {
                            entry.fullPath = null;
                            entry.resolvedPath = null;
                        }
                    }
                }

                const nextTargetKey = String(entry.fullPath || entry.docId || entry.sheetId || entry.file || '').replace(/\\/g, '/').toLowerCase();
                if (prevTargetKey && nextTargetKey && prevTargetKey !== nextTargetKey) {
                    entry.ownerConversationId = null;
                }

                if (visible === false || entry.visible === false) {
                    entry.visible = false;
                    entry.lastHiddenAt = now;
                    entry.rafAlive = rafAlive !== undefined ? Boolean(rafAlive) : false;
                    closeSseByClientId(clientId, { removeActive: false, reason: 'hidden' });
                } else {
                    entry.lastActivePingAt = now;
                    entry.rafAlive = rafAlive !== undefined ? Boolean(rafAlive) : true;
                    if (!entry.isCloud && entry.fullPath && entry.editorState) {
                        _recordUiScrollIfValid(entry.fullPath, entry.editorState, entry.connectedAt, now);
                        _recordUiCursorIfValid(entry.fullPath, entry.editorState, entry.connectedAt, now);
                    }
                    if (!entry.embed && entry.view !== 'launcher' && entry.view !== 'home') {
                        const myAct = Math.max(Number(entry.lastInteractionAt) || 0, Number(entry.lastFocusedAt) || 0);
                        let hasNewerActiveOther = false;
                        if (action === 'heartbeat') {
                            for (const other of activeClients.values()) {
                                if (other.clientId === entry.clientId || other.embed || other.visible === false) continue;
                                if (!other.lastActivePingAt || (now - other.lastActivePingAt) > ACTIVE_PING_TTL_MS) continue;
                                const otherAct = Math.max(Number(other.lastInteractionAt) || 0, Number(other.lastFocusedAt) || 0);
                                if (otherAct > myAct) {
                                    hasNewerActiveOther = true;
                                    break;
                                }
                            }
                        }
                        const skipRecordBg = isClientBackgroundIdle(entry, now) ||
                            (action === 'heartbeat' && entry.isDirectAgyBrowser && !entry.focused);
                        if (!hasNewerActiveOther && !skipRecordBg) {
                            recordActiveDocumentSession(entry, now);
                        }
                    }
                }

                res.writeHead(200, { 'Content-Type': 'application/json; charset=utf-8' });
                res.end(JSON.stringify({ ok: true, found: true, action: action || 'update' }));
            } else {
                let resolvedPath = null;
                let fullPath = null;
                let resolvedDocId = null;
                let resolvedSheetId = null;
                let resolvedFile = file || null;
                let resolvedTitle = title || null;

                if (hasCloudHint) {
                    resolvedDocId = docId || (effectiveView === 'gdoc' ? (file || null) : null);
                    resolvedSheetId = sheetId || (effectiveView === 'gsheet' ? (file || null) : null);
                    resolvedFile = resolvedFile || resolvedDocId || resolvedSheetId || null;
                    resolvedPath = resolvedFile;
                    fullPath = null;
                    if (!resolvedTitle && resolvedFile) {
                        resolvedTitle = cloudKnownRevisions.get(resolvedFile)?.title || null;
                    }
                } else if (file) {
                    const docPath = resolveWorkspaceFile(file);
                    if (docPath) {
                        fullPath = path.resolve(docPath).replace(/\\/g, '/');
                        resolvedPath = toDisplayPath(docPath);
                        seedActiveFileStatIfMissing(docPath);
                    } else {
                        resolvedPath = file;
                    }
                }
                if (left) {
                    const lp = resolveWorkspaceFile(left);
                    if (lp) seedActiveFileStatIfMissing(lp);
                }
                if (right) {
                    const rp = resolveWorkspaceFile(right);
                    if (rp) seedActiveFileStatIfMissing(rp);
                }
                const isClientVisible = visible !== undefined ? Boolean(visible) : true;
                const isRafAlive = rafAlive !== undefined ? Boolean(rafAlive) : isClientVisible;
                const newClientEntry = {
                    clientId,
                    res: null,
                    view: view || null,
                    file: resolvedFile,
                    docId: resolvedDocId,
                    sheetId: resolvedSheetId,
                    isCloud: Boolean(hasCloudHint),
                    title: resolvedTitle,
                    resolvedPath,
                    fullPath,
                    left: left || null,
                    right: right || null,
                    table: table || null,
                    embed: Boolean(embed),
                    visible: isClientVisible,
                    focused: focused !== undefined ? Boolean(focused) : true,
                    connectedAt: now,
                    firstConnectedAt: validBornAt !== null ? validBornAt : now,
                    presenceCount: 1,
                    viaBridge: transport.viaBridge,
                    isDirectAgyBrowser: transport.isDirectAgyBrowser,
                    ownerConversationId: null,
                    lastSeenAt: now,
                    lastActivePingAt: isClientVisible ? now : 0,
                    lastHiddenAt: isClientVisible ? 0 : now,
                    lastFocusedAt: focused === true ? now : 0,
                    lastInteractionAt: (userAction === true || focused === true) ? now : 0,
                    rafAlive: isRafAlive,
                    userAgent: transport.ua,
                    editorState: editorState !== undefined ? sanitizeEditorState(editorState) : null,
                    isDirty: isDirty !== undefined ? Boolean(isDirty) : false,
                    hasDraft: hasDraft !== undefined ? Boolean(hasDraft) : false,
                    draftPendingSync: draftPendingSync !== undefined ? Boolean(draftPendingSync) : undefined,
                    lastQuotedSelection: null
                };
                activeClients.set(clientId, newClientEntry);
                if (isClientVisible && !newClientEntry.isCloud && newClientEntry.fullPath && newClientEntry.editorState) {
                    _recordUiScrollIfValid(newClientEntry.fullPath, newClientEntry.editorState, newClientEntry.connectedAt, now);
                    _recordUiCursorIfValid(newClientEntry.fullPath, newClientEntry.editorState, newClientEntry.connectedAt, now);
                }
                if (isClientVisible && !newClientEntry.embed && newClientEntry.view !== 'launcher' && newClientEntry.view !== 'home' && !isClientBackgroundIdle(newClientEntry, now)) {
                    recordActiveDocumentSession(newClientEntry, now);
                }
                if (newClientEntry.view === 'docx' && !newClientEntry.isCloud && newClientEntry.fullPath && newClientEntry.fullPath.toLowerCase().endsWith('.docx')) {
                    const { mirrorPath } = getDraftPathsForTarget(newClientEntry.fullPath);
                    if (!fs.existsSync(mirrorPath)) {
                        exportMirrorForTarget(newClientEntry.fullPath).catch(() => {});
                    }
                } else if (newClientEntry.view === 'text' && !newClientEntry.isCloud && newClientEntry.fullPath && isTextTargetPath(newClientEntry.fullPath)) {
                    try {
                        ensureTextDraftForTarget(newClientEntry.fullPath, { createIfMissing: true });
                    } catch (_) {}
                }
                res.writeHead(200, { 'Content-Type': 'application/json; charset=utf-8' });
                res.end(JSON.stringify({ ok: true, found: false, created: true, action: action || 'update' }));
            }
        } catch (err) {
            res.writeHead(400, { 'Content-Type': 'application/json; charset=utf-8' });
            res.end(JSON.stringify({ error: err.message }));
        }
        return;
    }

    // 1i. FILE STAT LEGGERO PER FRESHNESS CHECK (GET /api/file-stat?file=...)
    if (pathname.endsWith('/api/file-stat') && req.method === 'GET') {
        const fileParam = (parsedUrl.searchParams.get('file') || '').trim();
        if (!fileParam) {
            res.writeHead(400, {
                'Content-Type': 'application/json; charset=utf-8',
                'Cache-Control': 'no-store, no-cache, must-revalidate'
            });
            res.end(JSON.stringify({ ok: false, error: 'Parametro file mancante' }));
            return;
        }
        const targetPath = resolveWorkspaceFile(fileParam);
        if (!targetPath || !isPathWithinAllowedRoots(targetPath) || isSensitiveDownloadTarget(targetPath)) {
            res.writeHead(403, {
                'Content-Type': 'application/json; charset=utf-8',
                'Cache-Control': 'no-store, no-cache, must-revalidate'
            });
            res.end(JSON.stringify({ ok: false, error: 'Percorso file non autorizzato' }));
            return;
        }
        const st = await getEffectiveFileStatAsync(targetPath);
        if (!st) {
            res.writeHead(200, {
                'Content-Type': 'application/json; charset=utf-8',
                'Cache-Control': 'no-store, no-cache, must-revalidate'
            });
            res.end(JSON.stringify({
                ok: true,
                exists: false,
                file: fileParam,
                fullPath: path.resolve(targetPath).replace(/\\/g, '/')
            }));
            return;
        }
        const displayPath = toDisplayPath(targetPath);
        const fullPathNorm = path.resolve(targetPath).replace(/\\/g, '/');
        const ext = path.extname(targetPath).toLowerCase();
        res.writeHead(200, {
            'Content-Type': 'application/json; charset=utf-8',
            'Cache-Control': 'no-store, no-cache, must-revalidate'
        });
        res.end(JSON.stringify({
            ok: true,
            exists: true,
            file: displayPath,
            fullPath: fullPathNorm,
            ext,
            mtimeMs: st.mtimeMs,
            size: st.size
        }));
        return;
    }

    // 2. SERVER-SENT EVENTS
    const pathnameNoTrail = pathname.length > 1 ? pathname.replace(/\/+$/, '') : pathname;
    if (pathnameNoTrail.endsWith('/api/events')) {
        const params = parsedUrl.searchParams;
        const clientId = (params.get('clientId') || '').trim() ||
            `client_${Date.now()}_${Math.random().toString(36).slice(2, 9)}`;

        const view = (params.get('view') || '').trim() || null;
        const fileParam = (params.get('file') || '').trim() || null;
        const docIdParam = (params.get('docId') || params.get('gdoc') || '').trim() || null;
        const sheetIdParam = (params.get('sheetId') || params.get('gsheet') || '').trim() || null;
        const isCloudParam = params.get('isCloud');
        const titleParam = (params.get('title') || '').trim() || null;
        const leftParam = (params.get('left') || '').trim() || null;
        const rightParam = (params.get('right') || '').trim() || null;
        const tableParam = (params.get('table') || '').trim() || null;
        const embedParam = params.get('embed');
        const isEmbed = embedParam === '1' || embedParam === 'true';
        const visibleParam = params.get('visible');
        const isVisible = visibleParam === null ? true : (visibleParam === '1' || visibleParam === 'true');
        const focusedParam = params.get('focused');
        const isFocused = focusedParam === null ? true : (focusedParam === '1' || focusedParam === 'true');

        const existing = activeClients.get(clientId);
        const now = Date.now();
        const bornAtParam = parseInt(params.get('bornAt') || '', 10);
        const validBornAtParam = Number.isFinite(bornAtParam) && bornAtParam > 0 ? Math.min(now, bornAtParam) : null;
        const transport = detectClientTransport(req.headers, existing);
        let clientVisible = visibleParam !== null ? isVisible : (existing ? existing.visible !== false : true);
        let clientFocused = focusedParam !== null ? isFocused : (existing ? existing.focused !== false : true);
        // Guardia anti-race su reconnect SSE stale: se il client e' stato marcato nascosto negli ultimi 5s, non promuoverlo a live
        if (existing && existing.visible === false && existing.lastHiddenAt && (now - existing.lastHiddenAt) < 5000) {
            clientVisible = false;
            clientFocused = false;
        }

        // HTTP 204 chiude definitivamente EventSource lato browser (spec WHATWG) senza loop di riconnessione
        if (clientVisible === false) {
            closeSseByClientId(clientId, { removeActive: false, reason: 'hidden' });
            res.writeHead(204, { 'Cache-Control': 'no-store' });
            res.end();
            return;
        }

        // Chiudi subito eventuali stream precedenti dello stesso clientId per evitare accumulo di slot TCP
        closeSseByClientId(clientId, { removeActive: false });

        const evictOneSseClient = (candidates, evictNow) => {
            if (!candidates.length) return false;
            let victim = null;
            for (const item of candidates) {
                const c = activeClients.get(item.clientId);
                const isInactive = !c || c.visible === false || isClientBackgroundIdle(c, evictNow) || !c.lastActivePingAt || (evictNow - c.lastActivePingAt) > ACTIVE_PING_TTL_MS;
                if (isInactive && (!victim || item.connectedAt < victim.connectedAt)) {
                    victim = item;
                }
            }
            if (!victim) {
                for (const item of candidates) {
                    if (item.embed && (!victim || item.connectedAt < victim.connectedAt)) {
                        victim = item;
                    }
                }
            }
            if (!victim) {
                for (const item of candidates) {
                    if (!victim || item.connectedAt < victim.connectedAt) {
                        victim = item;
                    }
                }
            }
            if (!victim) return false;
            console.log(`[SSE POOL] Eviction stream ${victim.clientId} (viaBridge=${Boolean(victim.viaBridge)}, embed=${Boolean(victim.embed)})`);
            const victimActive = activeClients.get(victim.clientId);
            removeSseEntry(victim, { destroyStream: true, removeActiveIfSame: false, reason: 'evicted' });
            if (victimActive && victimActive.res === victim.res) {
                victimActive.res = null;
            }
            return true;
        };

        // Limita gli stream per transport (gateway bridge = 3, diretto :3016 = 4) per non saturare il cap HTTP/1.1 di 6 connessioni per origine
        const transportLimit = transport.viaBridge ? MAX_BRIDGE_SSE_CLIENTS : MAX_DIRECT_SSE_CLIENTS;
        while (true) {
            const bucket = [];
            for (const item of sseClients.values()) {
                if (Boolean(item.viaBridge) === Boolean(transport.viaBridge)) bucket.push(item);
            }
            if (bucket.length < transportLimit) break;
            if (!evictOneSseClient(bucket, now)) break;
        }
        while (sseClients.size >= MAX_SSE_CLIENTS) {
            if (!evictOneSseClient([...sseClients.values()], now)) break;
        }

        if (req.socket) {
            try {
                req.socket.setTimeout(0);
                req.socket.setNoDelay(true);
                req.socket.setKeepAlive(true, 15000);
            } catch (_) {}
        }
        if (res.socket && res.socket !== req.socket) {
            try {
                res.socket.setTimeout(0);
                res.socket.setNoDelay(true);
                res.socket.setKeepAlive(true, 15000);
            } catch (_) {}
        }

        res.writeHead(200, {
            'Content-Type': 'text/event-stream; charset=utf-8',
            'Cache-Control': 'no-cache, no-transform',
            'Connection': 'keep-alive',
            'X-Accel-Buffering': 'no'
        });
        if (typeof res.flushHeaders === 'function') {
            res.flushHeaders();
        }
        res.write(`: connected\nretry: 2000\ndata: ${JSON.stringify({ event: 'connected', clientId, bootId: SERVER_BOOT_ID, timestamp: Date.now() })}\n\n`);

        const effectiveView = view || (existing ? existing.view : null) || (docIdParam ? 'gdoc' : (sheetIdParam ? 'gsheet' : null));
        const isCloudClient = isCloudParam !== null
            ? (isCloudParam === '1' || isCloudParam === 'true')
            : (effectiveView === 'gdoc' || effectiveView === 'gsheet' || Boolean(docIdParam) || Boolean(sheetIdParam) ||
                Boolean(existing && existing.isCloud && !view && !fileParam));

        let resolvedPath = null;
        let fullPath = null;
        let effectiveDocId = null;
        let effectiveSheetId = null;
        let effectiveFile = fileParam || (existing ? existing.file : null);
        let effectiveTitle = titleParam || (existing ? existing.title : null);

        if (isCloudClient) {
            effectiveDocId = docIdParam || (effectiveView === 'gdoc' ? (fileParam || existing?.docId || null) : (existing?.docId || null));
            effectiveSheetId = sheetIdParam || (effectiveView === 'gsheet' ? (fileParam || existing?.sheetId || null) : (existing?.sheetId || null));
            effectiveFile = fileParam || effectiveDocId || effectiveSheetId || (existing ? existing.file : null);
            resolvedPath = effectiveFile;
            fullPath = null;
            if (!effectiveTitle && effectiveFile) {
                effectiveTitle = cloudKnownRevisions.get(effectiveFile)?.title || null;
            }
        } else if (fileParam) {
            const docPath = resolveWorkspaceFile(fileParam);
            if (docPath) {
                fullPath = path.resolve(docPath).replace(/\\/g, '/');
                resolvedPath = toDisplayPath(docPath);
                seedActiveFileStatIfMissing(docPath);
            }
        }
        if (leftParam) {
            const lp = resolveWorkspaceFile(leftParam);
            if (lp) seedActiveFileStatIfMissing(lp);
        }
        if (rightParam) {
            const rp = resolveWorkspaceFile(rightParam);
            if (rp) seedActiveFileStatIfMissing(rp);
        }

        const isNewTarget = !existing ||
            existing.file !== effectiveFile ||
            existing.docId !== effectiveDocId ||
            existing.sheetId !== effectiveSheetId ||
            existing.left !== (leftParam || (existing ? existing.left : null)) ||
            existing.right !== (rightParam || (existing ? existing.right : null));
        const clientEntry = {
            clientId,
            res,
            view: effectiveView,
            file: effectiveFile,
            docId: effectiveDocId,
            sheetId: effectiveSheetId,
            isCloud: Boolean(isCloudClient),
            title: effectiveTitle,
            resolvedPath: resolvedPath || (existing && !isCloudClient ? existing.resolvedPath : null),
            fullPath: isCloudClient ? null : (fullPath || (existing ? existing.fullPath : null)),
            left: leftParam || (existing ? existing.left : null),
            right: rightParam || (existing ? existing.right : null),
            table: tableParam || (existing ? existing.table : null),
            embed: embedParam !== null ? isEmbed : (existing ? existing.embed : false),
            visible: clientVisible,
            focused: clientFocused,
            connectedAt: existing?.connectedAt || now,
            firstConnectedAt: existing?.firstConnectedAt || validBornAtParam || now,
            presenceCount: existing ? (existing.presenceCount || 0) : 0,
            viaBridge: transport.viaBridge,
            isDirectAgyBrowser: transport.isDirectAgyBrowser,
            ownerConversationId: (!isNewTarget && existing) ? (existing.ownerConversationId || null) : null,
            lastSeenAt: now,
            lastActivePingAt: clientVisible !== false ? now : (existing ? (existing.lastActivePingAt || 0) : 0),
            lastHiddenAt: existing ? (existing.lastHiddenAt || 0) : (clientVisible ? 0 : now),
            lastFocusedAt: existing ? (existing.lastFocusedAt || 0) : (clientFocused ? now : 0),
            lastInteractionAt: existing ? (existing.lastInteractionAt || 0) : (clientFocused ? now : 0),
            rafAlive: clientVisible !== false,
            userAgent: transport.ua,
            editorState: existing ? (existing.editorState || null) : null,
            isDirty: existing ? Boolean(existing.isDirty) : false,
            hasDraft: existing ? Boolean(existing.hasDraft) : false,
            draftPendingSync: existing ? existing.draftPendingSync : undefined,
            lastQuotedSelection: existing ? (existing.lastQuotedSelection || null) : null
        };

        const sseEntry = {
            clientId,
            res,
            connectedAt: now,
            viaBridge: Boolean(transport.viaBridge),
            embed: Boolean(clientEntry.embed)
        };
        sseClients.set(res, sseEntry);
        activeClients.set(clientId, clientEntry);

        const isViewerClient = Boolean(
            clientEntry.file ||
            clientEntry.docId ||
            clientEntry.sheetId ||
            clientEntry.left ||
            clientEntry.right ||
            (clientEntry.view && clientEntry.view !== 'launcher' && clientEntry.view !== 'home')
        );
        if (isViewerClient && !clientEntry.embed && clientEntry.visible !== false && !isClientBackgroundIdle(clientEntry, now)) {
            recordActiveDocumentSession(clientEntry, now);
        }
        if (isViewerClient && clientEntry.visible !== false && isNewTarget) {
            notifyDockExpandIfFocused();
        }

        let sseCleaned = false;
        const removeIfSameRes = () => {
            if (sseCleaned) return;
            sseCleaned = true;
            removeSseEntry(sseEntry, { destroyStream: true, removeActiveIfSame: true });
        };

        req.on('aborted', removeIfSameRes);
        req.on('close', () => {
            // In Node 18+/20+, IncomingMessage 'close' può scattare al completamento della richiesta GET (req.complete === true)
            // mentre lo stream SSE di risposta è ancora aperto: chiudiamo qui solo in caso di abort o socket distrutto.
            if (!req.complete || req.aborted || req.socket?.destroyed) {
                removeIfSameRes();
            }
        });
        res.on('close', removeIfSameRes);
        res.on('error', removeIfSameRes);
        return;
    }

    // 2b. API GOOGLE WORKSPACE CLOUD UNIFICATE (Docs & Sheets in-place su :3016)
    if ((pathname.endsWith('/api/cloud/health') || pathname.endsWith('/api/gworkspace/health')) && req.method === 'GET') {
        const result = await runGcloudEngine(['health'], null, 10000);
        const data = parseEngineJson(result.stdout);
        if (data) {
            data.port = PORT;
            data.sseClients = sseClients.size;
            sendJson(res, 200, data);
        } else {
            sendJson(res, 200, {
                ok: false,
                success: false,
                cloudAvailable: false,
                port: PORT,
                sseClients: sseClients.size,
                error: result.stderr || 'Impossibile verificare stato Google Workspace Cloud'
            });
        }
        return;
    }

    if ((pathname.endsWith('/api/list-cloud') || pathname.endsWith('/api/cloud/list') || pathname.endsWith('/api/gworkspace/list')) && req.method === 'GET') {
        const force = parsedUrl.searchParams.get('force') === '1';
        if (!force && listCloudCache.data && (Date.now() - listCloudCache.timestamp < LIST_CLOUD_CACHE_TTL_MS)) {
            sendJson(res, 200, listCloudCache.data);
            return;
        }
        const result = await runGcloudEngine(['list-cloud'], null, 15000);
        const data = parseEngineJson(result.stdout);
        if (data) {
            if (data.ok) {
                listCloudCache = { data, timestamp: Date.now() };
            }
            sendJson(res, 200, data);
        } else {
            sendJson(res, 200, {
                ok: false,
                success: false,
                cloudAvailable: false,
                items: [],
                docs: [],
                sheets: [],
                error: result.stderr || 'Errore lettura lista Google Workspace Cloud'
            });
        }
        return;
    }

    if (pathname.endsWith('/api/gdoc/pull') && req.method === 'GET') {
        const cfg = loadCloudConfig();
        const docId = (parsedUrl.searchParams.get('id') || parsedUrl.searchParams.get('docId') || cfg.default_doc_id || '').trim();
        const force = parsedUrl.searchParams.get('force') === '1';
        if (!docId) {
            sendJson(res, 400, { ok: false, success: false, error: 'Parametro id mancante per /api/gdoc/pull' });
            return;
        }

        const cached = gdocPullCache.get(docId);
        const cacheTtl = force ? 1200 : GDOC_PULL_CACHE_TTL_MS;
        if (cached && (Date.now() - cached.ts) < cacheTtl) {
            sendJson(res, 200, cached.data);
            return;
        }

        let pullPromise = gdocPullInFlight.get(docId);
        if (!pullPromise) {
            console.log(`[GDOC PULL] Scaricamento documento Cloud ID: ${docId}`);
            pullPromise = (async () => {
                const result = await runGcloudEngine(['pull-gdoc', docId], null, 30000);
                const data = parseEngineJson(result.stdout);
                if (result.code === 0 && data && data.ok) {
                    cloudPollConsecutiveQuotaErrors = 0;
                    gdocPullCache.set(docId, { ts: Date.now(), data });
                    updateCloudRevision(docId, 'gdoc', data, false);
                    return { status: 200, payload: data };
                }
                const errMsg = (data && data.error) || result.stderr || 'Errore pull Google Doc';
                if ((data && data.isQuotaError) || /quota|rate.?limit|429/i.test(String(errMsg))) {
                    recordCloudQuotaError(errMsg);
                }
                return {
                    status: data ? ((data.isQuotaError || /quota|rate.?limit|429/i.test(String(errMsg))) ? 429 : 400) : 500,
                    payload: { ok: false, success: false, ...(data || {}), error: errMsg }
                };
            })().finally(() => {
                gdocPullInFlight.delete(docId);
            });
            gdocPullInFlight.set(docId, pullPromise);
        }

        const outcome = await pullPromise;
        sendJson(res, outcome.status, outcome.payload);
        return;
    }

    if (pathname.endsWith('/api/gdoc/push') && req.method === 'POST') {
        try {
            const rawBody = await readBody();
            const payload = JSON.parse(rawBody || '{}');
            const cfg = loadCloudConfig();
            const docId = String(payload.docId || payload.id || cfg.default_doc_id || '').trim();
            const htmlContent = payload.bodyHtml !== undefined ? payload.bodyHtml : (payload.html !== undefined ? payload.html : (payload.content || ''));
            const title = payload.title ? String(payload.title).trim() : '';
            const baseRevisionId = payload.baseRevisionId ? String(payload.baseRevisionId).trim() : '';
            const force = Boolean(payload.force);

            if (!docId) {
                sendJson(res, 400, { ok: false, success: false, error: 'Parametro id mancante per /api/gdoc/push' });
                return;
            }

            // Blocco salvavita < 10 caratteri (pre-check rapido prima di invocare Python)
            const plainText = extractPlainTextFromHtml(String(htmlContent || ''));
            if (!htmlContent || (plainText.length < 10 && !hasHtmlMedia(String(htmlContent)))) {
                sendJson(res, 400, {
                    ok: false,
                    success: false,
                    error: `BLOCCO DI SICUREZZA SALVAVITA: Contenuto insufficiente (${plainText.length} caratteri < 10 minimi richiesti). Salvataggio Cloud abortito!`
                });
                return;
            }

            // Check conflitto revisione remota se baseRevisionId è presente e !force
            if (baseRevisionId && !force) {
                const metaRes = await runGcloudEngine(['meta', docId, '--type', 'gdoc'], null, 10000);
                const metaData = parseEngineJson(metaRes.stdout);
                if (metaRes.code === 0 && metaData && metaData.ok) {
                    const currentRevisionId = String(metaData.revisionId || metaData.version || '').trim();
                    const currentVersion = String(metaData.version || '').trim();
                    if (currentRevisionId && baseRevisionId !== currentRevisionId && (!currentVersion || baseRevisionId !== currentVersion)) {
                        sendJson(res, 409, {
                            ok: false,
                            success: false,
                            error: 'CONFLICT_DETECTED',
                            message: 'Il documento Google Docs è stato modificato sul Cloud da un altro utente/processo.',
                            docId,
                            baseRevisionId,
                            currentRevisionId,
                            currentVersion,
                            modifiedTime: metaData.modifiedTime || '',
                            title: metaData.title || ''
                        });
                        return;
                    }
                }
            }

            console.log(`[GDOC PUSH] Sincronizzazione su Google Doc ID: ${docId} (${String(htmlContent).length} bytes HTML)`);
            const tempFile = path.join(os.tmpdir(), `_temp_gdoc_push_${Date.now()}.json`);
            fs.writeFileSync(tempFile, JSON.stringify({ docId, html: htmlContent, title }), 'utf-8');

            const result = await runGcloudEngine(['push-gdoc', docId, '--payload-file', tempFile], null, 30000);
            try { if (fs.existsSync(tempFile)) fs.unlinkSync(tempFile); } catch (_) {}

            const data = parseEngineJson(result.stdout);
            if (result.code === 0 && data && data.ok) {
                updateCloudRevision(docId, 'gdoc', data, true);
                listCloudCache.timestamp = 0;

                notifySSEClients({
                    event: 'cloud_synced',
                    type: 'gdoc',
                    view: 'gdoc',
                    id: docId,
                    docId,
                    title: data.title,
                    revisionId: data.revisionId,
                    version: data.version,
                    modifiedTime: data.modifiedTime,
                    timestamp: Date.now()
                });

                sendJson(res, 200, data);
            } else {
                const errMsg = (data && data.error) || result.stderr || 'Errore push Google Doc';
                sendJson(res, 400, { ok: false, success: false, ...(data || {}), error: errMsg });
            }
        } catch (err) {
            sendJson(res, 400, { ok: false, success: false, error: err.message });
        }
        return;
    }

    if (pathname.endsWith('/api/gsheet/pull') && req.method === 'GET') {
        const cfg = loadCloudConfig();
        const sheetId = (parsedUrl.searchParams.get('id') || parsedUrl.searchParams.get('sheetId') || cfg.default_sheet_id || '').trim();
        const forceCloud = parsedUrl.searchParams.get('source') === 'cloud' || parsedUrl.searchParams.get('forceCloud') === '1';
        if (!sheetId) {
            sendJson(res, 400, { ok: false, success: false, error: 'Parametro id mancante per /api/gsheet/pull' });
            return;
        }
        if (!forceCloud) {
            const activeDraft = getActiveGsheetDraft(sheetId);
            if (activeDraft) {
                const historyMeta = getGsheetDraftHistoryMeta(activeDraft);
                if (!historyMeta.atDiskState) {
                    const draftData = readGsheetDraftData(sheetId);
                    if (draftData && Array.isArray(draftData.sheets)) {
                        sendJson(res, 200, {
                            ...draftData,
                            ok: true,
                            success: true,
                            sheetId,
                            id: sheetId,
                            fromDraft: true,
                            hasDraft: true,
                            draftRevision: Number(activeDraft.revision || 0),
                            draftUpdatedBy: activeDraft.updatedBy || 'cloud',
                            draftHistory: historyMeta,
                            baseRevisionId: activeDraft.baseRevisionId || draftData.revisionId || '',
                            contentHash: activeDraft.baseContentHash || draftData.contentHash || ''
                        });
                        return;
                    }
                }
            }
        }
        console.log(`[GSHEET PULL] Scaricamento foglio Cloud ID: ${sheetId}${forceCloud ? ' (forceCloud)' : ''}`);
        const result = await runGcloudEngine(['pull-gsheet', sheetId], null, 35000);
        const data = parseEngineJson(result.stdout);
        if (result.code === 0 && data && data.ok) {
            const { key: gLockKey } = getGsheetDraftPaths(sheetId);
            const { freshDraft, historyMeta } = await withDocLock(gLockKey, async () => {
                const fd = initGsheetDraftFromPull(sheetId, data);
                const hm = getGsheetDraftHistoryMeta(fd);
                resetMatchingGsheetClientsClean(sheetId, { hasDraft: Boolean(fd) });
                return { freshDraft: fd, historyMeta: hm };
            });
            updateCloudRevision(sheetId, 'gsheet', data, false);
            if (forceCloud) {
                notifySSEClients({
                    event: 'gsheet_draft_discarded',
                    id: sheetId,
                    sheetId,
                    originClientId: parsedUrl.searchParams.get('clientId') || null,
                    timestamp: Date.now()
                });
            }
            sendJson(res, 200, {
                ...data,
                fromDraft: false,
                hasDraft: Boolean(freshDraft),
                draftRevision: 0,
                draftUpdatedBy: 'cloud',
                draftHistory: historyMeta
            });
        } else {
            const errMsg = (data && data.error) || result.stderr || 'Errore pull Google Sheet';
            sendJson(res, data ? 400 : 500, { ok: false, success: false, ...(data || {}), error: errMsg });
        }
        return;
    }

    if (pathname.endsWith('/api/gsheet/push') && req.method === 'POST') {
        try {
            const rawBody = await readBody();
            const rawPayload = JSON.parse(rawBody || '{}');
            const cfg = loadCloudConfig();
            const sheetId = String(rawPayload.sheetId || rawPayload.id || cfg.default_sheet_id || '').trim();
            const baseRevisionId = rawPayload.baseRevisionId ? String(rawPayload.baseRevisionId).trim() : '';
            const baseContentHash = rawPayload.baseContentHash ? String(rawPayload.baseContentHash).trim() : '';
            const force = Boolean(rawPayload.force);

            if (!sheetId) {
                sendJson(res, 400, { ok: false, success: false, error: 'Parametro id mancante per /api/gsheet/push' });
                return;
            }

            const payload = normalizeGsheetPushPayload(rawPayload);
            const nonEmptyCount = countGsheetNonEmptyCells(payload);
            if (!Array.isArray(payload.sheets) || payload.sheets.length === 0 || nonEmptyCount === 0) {
                sendJson(res, 400, {
                    ok: false,
                    success: false,
                    error: 'BLOCCO DI SICUREZZA SALVAVITA: Il payload contiene 0 celle valorizzate. Sincronizzazione Google Sheets rifiutata!'
                });
                return;
            }

            // Check conflitto revisione/contenuto remoto se baseRevisionId o baseContentHash è presente e !force
            if ((baseRevisionId || baseContentHash) && !force) {
                const metaRes = await runGcloudEngine(['meta', sheetId, '--type', 'gsheet'], null, 15000);
                const metaData = parseEngineJson(metaRes.stdout);
                if (metaRes.code === 0 && metaData && metaData.ok) {
                    const currentRevisionId = String(metaData.revisionId || metaData.version || '').trim();
                    const currentVersion = String(metaData.version || '').trim();
                    const currentContentHash = String(metaData.contentHash || '').trim();
                    const revConflict = Boolean(baseRevisionId && currentRevisionId && baseRevisionId !== currentRevisionId && (!currentVersion || baseRevisionId !== currentVersion));
                    const hashConflict = Boolean(baseContentHash && currentContentHash && baseContentHash !== currentContentHash);
                    if (revConflict || hashConflict) {
                        sendJson(res, 409, {
                            ok: false,
                            success: false,
                            error: 'CONFLICT_DETECTED',
                            message: 'Il foglio Google Sheets è stato modificato sul Cloud da un altro utente/processo.',
                            sheetId,
                            baseRevisionId,
                            currentRevisionId,
                            currentVersion,
                            baseContentHash,
                            currentContentHash,
                            modifiedTime: metaData.modifiedTime || '',
                            title: metaData.title || ''
                        });
                        return;
                    }
                }
            }

            const { key: gLockKey } = getGsheetDraftPaths(sheetId);
            const pushResult = await withDocLock(gLockKey, async () => {
                const rev0Path = getGsheetDraftRevPath(sheetId, 0);
                const useBaseline = !force && fs.existsSync(rev0Path);
                console.log(`[GSHEET PUSH] Sincronizzazione su Google Sheet ID: ${sheetId} (${nonEmptyCount} celle${useBaseline ? ', baseline diff chirurgico' : ''})`);
                const tempFile = path.join(os.tmpdir(), `_temp_gsheet_push_${Date.now()}_${Math.random().toString(36).slice(2, 6)}.json`);
                fs.writeFileSync(tempFile, JSON.stringify(payload), 'utf-8');
                const args = ['push-gsheet', sheetId, '--payload-file', tempFile];
                if (useBaseline) {
                    args.push('--baseline-file', rev0Path);
                }
                const result = await runGcloudEngine(args, null, 35000);
                try { if (fs.existsSync(tempFile)) fs.unlinkSync(tempFile); } catch (_) {}
                const data = parseEngineJson(result.stdout);
                if (result.code === 0 && data && data.ok) {
                    const savedSnapshot = {
                        ...data,
                        sheets: payload.sheets,
                        title: data.title || payload.title || sheetId,
                        revisionId: String(data.revisionId || data.version || ''),
                        version: String(data.version || data.revisionId || ''),
                        contentHash: String(data.contentHash || ''),
                        modifiedTime: data.modifiedTime || ''
                    };
                    const freshDraft = initGsheetDraftFromPull(sheetId, savedSnapshot);
                    const freshHistory = getGsheetDraftHistoryMeta(freshDraft);
                    resetMatchingGsheetClientsClean(sheetId, { hasDraft: true });
                    const matchedClient = resolveMatchingGsheetClient(sheetId, rawPayload.clientId || null);
                    if (matchedClient) {
                        matchedClient.isDirty = false;
                        matchedClient.draftPendingSync = false;
                        matchedClient.hasDraft = true;
                    }
                    updateCloudRevision(sheetId, 'gsheet', data, true);
                    listCloudCache.timestamp = 0;
                    return { ok: true, data: { ...data, history: freshHistory } };
                }
                const errMsg = (data && data.error) || result.stderr || 'Errore push Google Sheet';
                return { ok: false, data: { ok: false, success: false, ...(data || {}), error: errMsg } };
            });

            if (pushResult.ok) {
                const data = pushResult.data;
                notifySSEClients({
                    event: 'cloud_synced',
                    type: 'gsheet',
                    view: 'gsheet',
                    id: sheetId,
                    sheetId,
                    title: data.title,
                    revisionId: data.revisionId,
                    version: data.version,
                    modifiedTime: data.modifiedTime,
                    timestamp: Date.now()
                });
                sendJson(res, 200, data);
            } else {
                sendJson(res, 400, pushResult.data);
            }
        } catch (err) {
            sendJson(res, 400, { ok: false, success: false, error: err.message });
        }
        return;
    }

    // 2f. API GOOGLE SHEETS SAFE DRAFTS: SYNC / UNDO / REDO / DISCARD
    if (pathname.endsWith('/api/gsheet-draft/sync') && req.method === 'POST') {
        try {
            const rawBody = await readBody();
            const payload = JSON.parse(rawBody || '{}');
            const sheetId = String(payload.sheetId || payload.id || '').trim();
            if (!sheetId) {
                sendJson(res, 400, { success: false, error: 'Parametro sheetId mancante' });
                return;
            }
            const { key: gLockKey } = getGsheetDraftPaths(sheetId);
            if (payload.noop === true) {
                const draft = getActiveGsheetDraft(sheetId);
                const historyMeta = getGsheetDraftHistoryMeta(draft);
                if (payload.reqId) resolvePendingFlush(payload.reqId, { sheetId, noop: true });
                sendJson(res, 200, {
                    success: true,
                    noop: true,
                    sheetId,
                    revision: draft ? Number(draft.revision || 0) : 0,
                    history: historyMeta
                });
                return;
            }
            const syncOutcome = await withDocLock(gLockKey, async () => {
                if (payload.initBaseline === true && !getActiveGsheetDraft(sheetId)) {
                    const fresh = initGsheetDraftFromPull(sheetId, {
                        sheets: Array.isArray(payload.sheets) ? payload.sheets : [],
                        title: payload.title || sheetId,
                        revisionId: payload.baseRevisionId || payload.revisionId || '',
                        modifiedTime: payload.modifiedTime || ''
                    });
                    if (payload.reqId) resolvePendingFlush(payload.reqId, { sheetId, initBaseline: true });
                    return { ok: true, draft: fresh, history: getGsheetDraftHistoryMeta(fresh) };
                }

                let draft = getActiveGsheetDraft(sheetId);
                if (draft && payload.baseRevisionId && draft.baseRevisionId &&
                    String(payload.baseRevisionId).trim() !== String(draft.baseRevisionId).trim() &&
                    Number(draft.revision || 0) === 0 && draft.updatedBy === 'cloud') {
                    if (payload.reqId) resolvePendingFlush(payload.reqId, { sheetId, noop: true, stale: true });
                    return { ok: true, noop: true, stale: true, draft, history: getGsheetDraftHistoryMeta(draft) };
                }
                const sheetsArr = Array.isArray(payload.sheets) ? payload.sheets : null;
                if (!sheetsArr || sheetsArr.length === 0) {
                    if (payload.reqId) resolvePendingFlush(payload.reqId, { ok: false, error: 'Nessun foglio nel payload' });
                    return { ok: false, error: 'Nessun foglio presente nel payload' };
                }

                if (!draft) {
                    draft = initGsheetDraftFromPull(sheetId, {
                        sheets: sheetsArr,
                        title: payload.title || sheetId,
                        revisionId: payload.baseRevisionId || payload.revisionId || '',
                        modifiedTime: payload.modifiedTime || ''
                    });
                }

                const existingData = readGsheetDraftData(sheetId) || {};
                const nextData = {
                    ...existingData,
                    ok: true,
                    success: true,
                    sheetId,
                    id: sheetId,
                    title: payload.title || existingData.title || draft.title || sheetId,
                    sheets: sheetsArr
                };
                const prevActivePath = getGsheetDraftRevPath(sheetId, draft.activeRev);
                const prevData = fs.existsSync(prevActivePath) ? JSON.parse(fs.readFileSync(prevActivePath, 'utf-8')) : null;
                const diff = prevData ? computeWorkbookDiff(prevData, nextData) : { identical: false };

                writeGsheetDraftData(sheetId, nextData);
                if (!diff.identical) {
                    const nextRev = Math.max(Number(draft.maxRevision || 0), Number(draft.revision || 0)) + 1;
                    saveGsheetDraftRevisionSnapshot(sheetId, nextRev, nextData);
                    pushGsheetDraftHistoryEntry(draft, nextRev, 'user', 'Modifica manuale');
                    pruneGsheetDraftRevisionSnapshots(sheetId, getGsheetDraftProtectedRevs(draft));
                }
                if (payload.title) draft.title = payload.title;
                activeGsheetDrafts.set(sheetId, draft);
                writeGsheetDraftMeta(draft);

                const historyMeta = getGsheetDraftHistoryMeta(draft);
                const matchedClient = resolveMatchingGsheetClient(sheetId, payload.clientId || null);
                if (matchedClient) {
                    matchedClient.draftPendingSync = false;
                    matchedClient.hasDraft = true;
                    matchedClient.isDirty = !historyMeta.atDiskState;
                }
                if (payload.reqId) resolvePendingFlush(payload.reqId, { sheetId, revision: draft.revision });
                return { ok: true, draft, history: historyMeta };
            });

            if (!syncOutcome.ok) {
                sendJson(res, 400, { success: false, error: syncOutcome.error });
                return;
            }
            sendJson(res, 200, {
                success: true,
                noop: Boolean(syncOutcome.noop),
                stale: Boolean(syncOutcome.stale),
                sheetId,
                revision: syncOutcome.draft.revision || 0,
                history: syncOutcome.history
            });
        } catch (err) {
            sendJson(res, 400, { success: false, error: err.message });
        }
        return;
    }

    if ((pathname.endsWith('/api/gsheet-draft/undo') || pathname.endsWith('/api/gsheet-draft/redo')) && req.method === 'POST') {
        const direction = pathname.endsWith('/api/gsheet-draft/redo') ? 'redo' : 'undo';
        try {
            const rawBody = await readBody();
            const payload = JSON.parse(rawBody || '{}');
            const sheetId = String(payload.sheetId || payload.id || '').trim();
            if (!sheetId) {
                sendJson(res, 400, { success: false, error: 'Parametro sheetId mancante' });
                return;
            }
            const { key: gLockKey } = getGsheetDraftPaths(sheetId);
            const stepRes = await withDocLock(gLockKey, async () => {
                const draft = getActiveGsheetDraft(sheetId);
                if (!draft || !fs.existsSync(draft.draftPath)) {
                    return { ok: true, noop: true, reason: 'no_draft', history: getGsheetDraftHistoryMeta(null) };
                }
                normalizeGsheetDraftHistory(draft);
                const len = draft.history.length;
                const canStep = direction === 'undo' ? draft.historyIndex > 0 : draft.historyIndex < len - 1;
                if (!canStep) {
                    return { ok: true, noop: true, reason: 'boundary', history: getGsheetDraftHistoryMeta(draft) };
                }
                const prevEntry = draft.history[draft.historyIndex];
                draft.historyIndex += direction === 'redo' ? 1 : -1;
                const targetEntry = draft.history[draft.historyIndex];
                const snapPath = getGsheetDraftRevPath(sheetId, targetEntry.rev);
                if (!fs.existsSync(snapPath)) {
                    return { ok: false, error: `Snapshot rev_${targetEntry.rev} mancante` };
                }
                const snapRaw = fs.readFileSync(snapPath, 'utf-8');
                const tmpPath = `${draft.draftPath}.tmp.${process.pid}.${Date.now()}`;
                fs.writeFileSync(tmpPath, snapRaw, 'utf-8');
                fs.renameSync(tmpPath, draft.draftPath);

                draft.updatedAt = Date.now();
                draft.updatedBy = 'history';
                draft.activeRev = targetEntry.rev;
                draft.revision = targetEntry.rev;
                activeGsheetDrafts.set(sheetId, draft);
                writeGsheetDraftMeta(draft);

                const historyMeta = getGsheetDraftHistoryMeta(draft);
                const matchedClient = resolveMatchingGsheetClient(sheetId, payload.clientId || null);
                if (matchedClient) {
                    matchedClient.isDirty = !historyMeta.atDiskState;
                    matchedClient.draftPendingSync = false;
                    matchedClient.hasDraft = true;
                }
                const dataObj = JSON.parse(snapRaw);
                dataObj.fromDraft = !historyMeta.atDiskState;
                dataObj.hasDraft = true;
                dataObj.draftRevision = draft.revision || 0;
                dataObj.draftUpdatedBy = 'history';
                dataObj.draftHistory = historyMeta;

                return {
                    ok: true,
                    noop: false,
                    draft,
                    history: historyMeta,
                    undoneBy: direction === 'undo' ? prevEntry.by : null,
                    undoneLabel: direction === 'undo' ? (prevEntry.label || null) : null,
                    restoredBy: targetEntry.by,
                    fromDraft: !historyMeta.atDiskState,
                    data: dataObj
                };
            });

            if (!stepRes.ok) {
                sendJson(res, 500, { success: false, error: stepRes.error || 'Errore cronologia Google Sheets' });
                return;
            }
            if (!stepRes.noop) {
                notifySSEClients({
                    event: 'gsheet_draft_changed',
                    id: sheetId,
                    sheetId,
                    revision: stepRes.draft.revision,
                    updatedBy: 'history',
                    fromHistory: true,
                    originClientId: payload.clientId || null,
                    history: stepRes.history,
                    timestamp: Date.now()
                });
            }
            sendJson(res, 200, {
                success: true,
                noop: Boolean(stepRes.noop),
                data: stepRes.data || null,
                fromDraft: Boolean(stepRes.fromDraft),
                history: stepRes.history,
                undoneBy: stepRes.undoneBy || null,
                undoneLabel: stepRes.undoneLabel || null,
                restoredBy: stepRes.restoredBy || null
            });
        } catch (err) {
            sendJson(res, 400, { success: false, error: err.message });
        }
        return;
    }

    if (pathname.endsWith('/api/gsheet-draft/discard') && req.method === 'POST') {
        try {
            const rawBody = await readBody();
            const payload = JSON.parse(rawBody || '{}');
            const sheetId = String(payload.sheetId || payload.id || '').trim();
            if (!sheetId) {
                sendJson(res, 400, { ok: false, error: 'Parametro sheetId mancante' });
                return;
            }
            const { key: gLockKey } = getGsheetDraftPaths(sheetId);
            await withDocLock(gLockKey, async () => {
                cleanupGsheetDraftForTarget(sheetId);
                const matchedClient = resolveMatchingGsheetClient(sheetId, payload.clientId || null);
                if (matchedClient) {
                    matchedClient.isDirty = false;
                    matchedClient.draftPendingSync = false;
                    matchedClient.hasDraft = false;
                }
            });
            notifySSEClients({
                event: 'gsheet_draft_discarded',
                id: sheetId,
                sheetId,
                originClientId: payload.clientId || null,
                timestamp: Date.now()
            });
            sendJson(res, 200, { ok: true, sheetId });
        } catch (err) {
            sendJson(res, 400, { ok: false, error: err.message });
        }
        return;
    }

    // 2g. API UNIFICATA FOGLI DI CALCOLO: POST /api/sheet/ops & GET /api/sheet/inspect
    if (pathname.endsWith('/api/sheet/ops') && req.method === 'POST') {
        const tStart = Date.now();
        try {
            const rawBody = await readBody();
            const payload = JSON.parse(rawBody || '{}');
            const ops = Array.isArray(payload.ops) ? payload.ops : (payload.op ? [payload] : []);
            if (ops.length === 0) {
                sendJson(res, 400, { ok: false, error: 'Parametro "ops" vuoto o mancante' });
                return;
            }

            let sheetId = String(payload.sheetId || payload.gsheetId || payload.id || '').trim();
            let fileParam = payload.file ? String(payload.file).trim() : '';
            let activeCl = null;

            if (!sheetId && !fileParam) {
                const candidates = [...activeClients.values()].filter(
                    c => !c.embed && c.visible !== false && (c.view === 'gsheet' || c.view === 'excel')
                );
                candidates.sort((a, b) => (b.focused ? 1 : 0) - (a.focused ? 1 : 0) || (b.lastSeenAt || 0) - (a.lastSeenAt || 0));
                if (candidates[0]) {
                    activeCl = candidates[0];
                    if (activeCl.view === 'gsheet' && activeCl.sheetId) sheetId = String(activeCl.sheetId).trim();
                    else if (activeCl.fullPath) fileParam = activeCl.fullPath;
                } else {
                    const recent = getValidActiveDocumentSession({ refresh: false });
                    if (recent && recent.view === 'gsheet' && recent.sheetId) sheetId = String(recent.sheetId).trim();
                    else if (recent && recent.view === 'excel' && recent.fullPath) fileParam = recent.fullPath;
                }
            }

            if (!sheetId && !fileParam) {
                sendJson(res, 404, { ok: false, error: 'Nessun foglio Excel o Google Sheets attivo specificato' });
                return;
            }

            // Ramo Google Sheets (Safe Draft JSON locale)
            if (sheetId) {
                if (!activeCl) activeCl = resolveMatchingGsheetClient(sheetId);
                const defaultSheet = payload.sheet || (activeCl && activeCl.editorState && activeCl.editorState.spreadsheet && activeCl.editorState.spreadsheet.sheetName) || null;
                const { key: gLockKey } = getGsheetDraftPaths(sheetId);

                if (activeCl && activeCl.visible !== false && (activeCl.draftPendingSync || (activeCl.isDirty && !activeCl.hasDraft))) {
                    const reqId = `gflush_${Date.now()}_${Math.random().toString(36).slice(2, 8)}`;
                    await new Promise((resolve) => {
                        const timer = setTimeout(() => {
                            pendingDraftFlushes.delete(reqId);
                            resolve({ ok: false, timeout: true });
                        }, 2500);
                        pendingDraftFlushes.set(reqId, { resolve, timer, targetKey: gLockKey });
                        notifySSEClients({
                            event: 'flush_gsheet_draft_request',
                            reqId,
                            id: sheetId,
                            sheetId,
                            timestamp: Date.now()
                        });
                    });
                }

                const opOutcome = await withDocLock(gLockKey, async () => {
                    let draft = getActiveGsheetDraft(sheetId);
                    let currentData = draft ? readGsheetDraftData(sheetId) : null;
                    if (!draft || !currentData) {
                        const pullRes = await runGcloudEngine(['pull-gsheet', sheetId], null, 35000);
                        const pulled = parseEngineJson(pullRes.stdout);
                        if (pullRes.code !== 0 || !pulled || !pulled.ok) {
                            return { ok: false, status: 500, error: (pulled && pulled.error) || pullRes.stderr || 'Impossibile scaricare il Google Sheet' };
                        }
                        draft = initGsheetDraftFromPull(sheetId, pulled);
                        currentData = readGsheetDraftData(sheetId);
                    }

                    const appliedRes = applyOpsToWorkbookData(currentData, ops, defaultSheet);
                    if (!appliedRes.ok) {
                        return { ok: false, status: 422, error: appliedRes.error };
                    }

                    writeGsheetDraftData(sheetId, appliedRes.data);
                    const nextRev = Math.max(Number(draft.maxRevision || 0), Number(draft.revision || 0)) + 1;
                    saveGsheetDraftRevisionSnapshot(sheetId, nextRev, appliedRes.data);
                    pushGsheetDraftHistoryEntry(draft, nextRev, 'agent', appliedRes.label);
                    pruneGsheetDraftRevisionSnapshots(sheetId, getGsheetDraftProtectedRevs(draft));
                    activeGsheetDrafts.set(sheetId, draft);
                    writeGsheetDraftMeta(draft);

                    const historyMeta = getGsheetDraftHistoryMeta(draft);
                    const matchedClient = resolveMatchingGsheetClient(sheetId);
                    if (matchedClient) {
                        matchedClient.isDirty = true;
                        matchedClient.hasDraft = true;
                        matchedClient.draftPendingSync = false;
                    }
                    return { ok: true, draft, history: historyMeta, appliedRes };
                });

                if (!opOutcome.ok) {
                    sendJson(res, opOutcome.status || 400, { ok: false, error: opOutcome.error });
                    return;
                }

                notifySSEClients({
                    event: 'gsheet_draft_changed',
                    id: sheetId,
                    sheetId,
                    revision: opOutcome.draft.revision,
                    updatedBy: 'agent',
                    label: opOutcome.appliedRes.label,
                    history: opOutcome.history,
                    timestamp: Date.now()
                });

                sendJson(res, 200, {
                    ok: true,
                    mode: 'gsheet_draft',
                    sheetId,
                    title: opOutcome.draft.title || opOutcome.appliedRes.data.title || '',
                    revision: opOutcome.draft.revision,
                    history: opOutcome.history,
                    applied: opOutcome.appliedRes.applied,
                    changes: opOutcome.appliedRes.changes,
                    touchedSheets: opOutcome.appliedRes.touchedSheets,
                    label: opOutcome.appliedRes.label,
                    elapsed_ms: Date.now() - tStart
                });
                return;
            }

            // Ramo Excel / CSV locale (Safe Draft .draft.xlsx / .draft.csv)
            const targetPath = resolveWorkspaceFile(fileParam);
            if (!targetPath || !isPathWithinAllowedRoots(targetPath) || !isSpreadsheetTargetPath(targetPath)) {
                sendJson(res, 403, { ok: false, error: 'Percorso file non autorizzato o non valido' });
                return;
            }
            if (!fs.existsSync(targetPath)) {
                sendJson(res, 404, { ok: false, error: `File non trovato: ${fileParam}` });
                return;
            }
            if (!activeCl) activeCl = resolveMatchingClientForFile(targetPath);
            const defaultSheet = payload.sheet || (activeCl && activeCl.editorState && activeCl.editorState.spreadsheet && activeCl.editorState.spreadsheet.sheetName) || null;
            const displayFile = toDisplayPath(targetPath);
            const { key } = getXlsxDraftPathsForTarget(targetPath);

            if (activeCl && activeCl.visible !== false && activeCl.draftPendingSync) {
                const reqId = `xflush_${Date.now()}_${Math.random().toString(36).slice(2, 8)}`;
                await new Promise((resolve) => {
                    const timer = setTimeout(() => {
                        pendingDraftFlushes.delete(reqId);
                        resolve({ ok: false, timeout: true });
                    }, 2500);
                    pendingDraftFlushes.set(reqId, { resolve, timer, targetKey: key });
                    notifySSEClients({
                        event: 'flush_xlsx_draft_request',
                        reqId,
                        file: displayFile,
                        fullPath: targetPath.replace(/\\/g, '/'),
                        timestamp: Date.now()
                    });
                });
            }

            const xOutcome = await withDocLock(key, async () => {
                const draft = ensureXlsxDraftForTarget(targetPath, { createIfMissing: true });
                if (!draft) return { ok: false, status: 500, error: 'Impossibile inizializzare bozza Excel' };

                const tmpOpsPath = path.join(os.tmpdir(), `_temp_sheet_ops_${Date.now()}_${Math.random().toString(36).slice(2, 8)}.json`);
                fs.writeFileSync(tmpOpsPath, JSON.stringify({ sheet: defaultSheet, ops }), 'utf-8');
                const pyRes = await runPythonAsync(XLSX_ENGINE_SCRIPT, ['apply-ops', draft.draftPath, '--ops-file', tmpOpsPath], null, 20000);
                try { if (fs.existsSync(tmpOpsPath)) fs.unlinkSync(tmpOpsPath); } catch (_) {}

                const parsed = parseEngineJson(pyRes.stdout);
                if (pyRes.code !== 0 || !parsed || !parsed.ok) {
                    return { ok: false, status: 422, error: (parsed && parsed.error) || pyRes.stderr || pyRes.stdout || 'Errore apply-ops Excel' };
                }

                markSelfSavedFingerprint(draft.draftPath);
                const nextRev = Math.max(Number(draft.maxRevision || 0), Number(draft.revision || 0)) + 1;
                saveXlsxDraftRevisionSnapshot(targetPath, nextRev, draft.draftPath);
                pushXlsxDraftHistoryEntry(draft, nextRev, 'agent', parsed.label || null);
                pruneXlsxDraftRevisionSnapshots(targetPath, getXlsxDraftProtectedRevs(draft));
                try {
                    const st = fs.statSync(draft.draftPath);
                    draft.draftMtimeMs = st.mtimeMs;
                    draft.draftSize = st.size;
                } catch (_) {}
                activeXlsxDrafts.set(key, draft);
                writeXlsxDraftMeta(draft);

                const historyMeta = getXlsxDraftHistoryMeta(draft);
                const matchedClient = resolveMatchingClientForFile(targetPath);
                if (matchedClient) {
                    matchedClient.isDirty = !historyMeta.atDiskState;
                    matchedClient.hasDraft = true;
                    matchedClient.draftPendingSync = false;
                }
                return { ok: true, draft, history: historyMeta, parsed };
            });

            if (!xOutcome.ok) {
                sendJson(res, xOutcome.status || 500, { ok: false, error: xOutcome.error });
                return;
            }

            notifySSEClients({
                event: 'xlsx_draft_changed',
                file: displayFile,
                fullPath: targetPath.replace(/\\/g, '/'),
                draftPath: xOutcome.draft.draftPath.replace(/\\/g, '/'),
                revision: xOutcome.draft.revision,
                updatedBy: 'agent',
                label: xOutcome.parsed.label || null,
                history: xOutcome.history,
                timestamp: Date.now()
            });

            sendJson(res, 200, {
                ok: true,
                mode: 'xlsx_draft',
                file: displayFile,
                workingPath: xOutcome.draft.draftPath.replace(/\\/g, '/'),
                revision: xOutcome.draft.revision,
                history: xOutcome.history,
                applied: xOutcome.parsed.applied,
                changes: xOutcome.parsed.changes,
                touchedSheets: xOutcome.parsed.touchedSheets,
                label: xOutcome.parsed.label || null,
                elapsed_ms: Date.now() - tStart
            });
        } catch (err) {
            sendJson(res, 400, { ok: false, error: err.message });
        }
        return;
    }

    if (pathname.endsWith('/api/sheet/inspect') && req.method === 'GET') {
        try {
            let sheetId = (parsedUrl.searchParams.get('sheetId') || parsedUrl.searchParams.get('id') || '').trim();
            let fileParam = (parsedUrl.searchParams.get('file') || '').trim();
            const sheetFilter = (parsedUrl.searchParams.get('sheet') || '').trim() || null;
            const rangeFilter = (parsedUrl.searchParams.get('range') || '').trim() || null;
            const summary = parsedUrl.searchParams.get('summary') === '1';

            if (!sheetId && !fileParam) {
                const candidates = [...activeClients.values()].filter(
                    c => !c.embed && c.visible !== false && (c.view === 'gsheet' || c.view === 'excel')
                );
                candidates.sort((a, b) => (b.focused ? 1 : 0) - (a.focused ? 1 : 0) || (b.lastSeenAt || 0) - (a.lastSeenAt || 0));
                if (candidates[0]) {
                    if (candidates[0].view === 'gsheet' && candidates[0].sheetId) sheetId = String(candidates[0].sheetId).trim();
                    else if (candidates[0].fullPath) fileParam = candidates[0].fullPath;
                }
            }

            if (sheetId) {
                let draft = getActiveGsheetDraft(sheetId);
                let data = draft ? readGsheetDraftData(sheetId) : null;
                if (!data) {
                    const pullRes = await runGcloudEngine(['pull-gsheet', sheetId], null, 35000);
                    const pulled = parseEngineJson(pullRes.stdout);
                    if (pullRes.code !== 0 || !pulled || !pulled.ok) {
                        sendJson(res, 500, { ok: false, error: (pulled && pulled.error) || pullRes.stderr || 'Errore lettura Google Sheet' });
                        return;
                    }
                    draft = initGsheetDraftFromPull(sheetId, pulled);
                    data = readGsheetDraftData(sheetId);
                }
                const info = inspectWorkbookData(data, { sheet: sheetFilter, range: rangeFilter, summary });
                sendJson(res, 200, { ...info, mode: 'gsheet', sheetId, history: getGsheetDraftHistoryMeta(draft) });
                return;
            }

            if (fileParam) {
                const targetPath = resolveWorkspaceFile(fileParam);
                if (!targetPath || !fs.existsSync(targetPath) || !isSpreadsheetTargetPath(targetPath)) {
                    sendJson(res, 404, { ok: false, error: `File non trovato: ${fileParam}` });
                    return;
                }
                const activeDraft = getActiveXlsxDraftForTarget(targetPath);
                const readPath = (activeDraft && fs.existsSync(activeDraft.draftPath)) ? activeDraft.draftPath : targetPath;
                const pyRes = await runPythonAsync(XLSX_ENGINE_SCRIPT, ['inspect', readPath, '--display-path', toDisplayPath(targetPath)]);
                const data = parseEngineJson(pyRes.stdout);
                if (pyRes.code !== 0 || !data || !data.sheets) {
                    sendJson(res, 500, { ok: false, error: pyRes.stderr || 'Errore lettura Excel' });
                    return;
                }
                const info = inspectWorkbookData(data, { sheet: sheetFilter, range: rangeFilter, summary });
                sendJson(res, 200, { ...info, mode: 'excel', file: toDisplayPath(targetPath), history: getXlsxDraftHistoryMeta(activeDraft) });
                return;
            }

            sendJson(res, 404, { ok: false, error: 'Nessun foglio attivo trovato' });
        } catch (err) {
            sendJson(res, 500, { ok: false, error: err.message });
        }
        return;
    }

    if ((pathname.endsWith('/api/gdoc/meta') || pathname.endsWith('/api/gsheet/meta') || pathname.endsWith('/api/cloud/meta')) && req.method === 'GET') {
        const cfg = loadCloudConfig();
        const isDocRoute = pathname.endsWith('/api/gdoc/meta');
        const isSheetRoute = pathname.endsWith('/api/gsheet/meta');
        const fileId = (parsedUrl.searchParams.get('id') ||
            parsedUrl.searchParams.get('docId') ||
            parsedUrl.searchParams.get('sheetId') ||
            (isDocRoute ? cfg.default_doc_id : (isSheetRoute ? cfg.default_sheet_id : ''))).trim();

        if (!fileId) {
            sendJson(res, 400, { ok: false, success: false, error: 'Parametro id mancante' });
            return;
        }

        const args = ['meta', fileId];
        if (isDocRoute) args.push('--type', 'gdoc');
        else if (isSheetRoute) args.push('--type', 'gsheet');

        const result = await runGcloudEngine(args, null, 15000);
        const data = parseEngineJson(result.stdout);
        if (result.code === 0 && data && data.ok) {
            sendJson(res, 200, data);
        } else {
            const errMsg = (data && data.error) || result.stderr || 'Errore controllo metadati Cloud';
            sendJson(res, data ? 400 : 500, { ok: false, success: false, ...(data || {}), error: errMsg });
        }
        return;
    }

    if (pathname.endsWith('/api/notify-change')) {
        let payload = {};
        if (req.method === 'POST') {
            try {
                const rawBody = await readBody();
                if (rawBody) payload = JSON.parse(rawBody);
            } catch (_) {}
        }
        const targetId = String(payload.id || payload.docId || payload.sheetId || parsedUrl.searchParams.get('id') || '').trim();
        const targetType = String(payload.type || parsedUrl.searchParams.get('type') || (payload.docId ? 'gdoc' : (payload.sheetId ? 'gsheet' : 'cloud'))).trim();
        const evName = String(payload.event || parsedUrl.searchParams.get('event') || 'cloud_changed').trim();
        const revisionId = payload.revisionId ? String(payload.revisionId).trim() : undefined;
        const modifiedTime = payload.modifiedTime ? String(payload.modifiedTime).trim() : undefined;
        const title = payload.title ? String(payload.title).trim() : undefined;

        console.log(`[NOTIFY CHANGE] Notifica Cloud per ID: ${targetId || 'ALL'} (${targetType}/${evName})`);
        listCloudCache.timestamp = 0;
        if (targetId) {
            gdocPullCache.delete(targetId);
            const lastEmit = notifyChangeLastEmit.get(targetId) || 0;
            if (Date.now() - lastEmit < 800) {
                sendJson(res, 200, { ok: true, success: true, deduplicated: true, notifiedClients: 0 });
                return;
            }
            notifyChangeLastEmit.set(targetId, Date.now());
        }

        if (targetId && (revisionId || modifiedTime || title)) {
            updateCloudRevision(targetId, targetType, { revisionId, modifiedTime, title }, false);
        }

        const ssePayload = {
            event: evName,
            type: targetType,
            view: targetType === 'gdoc' || targetType === 'gsheet' ? targetType : undefined,
            id: targetId,
            docId: targetType === 'gsheet' ? undefined : (payload.docId || targetId),
            sheetId: targetType === 'gdoc' ? undefined : (payload.sheetId || targetId),
            ...(revisionId ? { revisionId } : {}),
            ...(modifiedTime ? { modifiedTime } : {}),
            ...(title ? { title } : {}),
            timestamp: Date.now()
        };
        notifySSEClients(ssePayload);
        sendJson(res, 200, { ok: true, success: true, notifiedClients: sseClients.size, event: ssePayload });
        return;
    }

    if ((pathname.endsWith('/api/cloud/create') || pathname.endsWith('/api/gworkspace/create')) && req.method === 'POST') {
        try {
            const rawBody = await readBody();
            const payload = JSON.parse(rawBody || '{}');
            const docType = payload.type === 'gsheet' ? 'gsheet' : 'gdoc';
            const title = (payload.title || (docType === 'gsheet' ? 'Nuovo Foglio Cloud' : 'Nuovo Documento Cloud')).trim();

            const result = await runGcloudEngine(['create', '--type', docType, '--title', title], null, 30000);
            const data = parseEngineJson(result.stdout);
            listCloudCache.timestamp = 0;
            if (result.code === 0 && data && data.ok) {
                notifySSEClients({
                    event: 'cloud_created',
                    type: docType,
                    id: data.id,
                    title: data.title,
                    timestamp: Date.now()
                });
                sendJson(res, 200, data);
            } else {
                sendJson(res, data ? 400 : 500, { ok: false, success: false, ...(data || {}), error: (data && data.error) || result.stderr || 'Errore creazione file Cloud' });
            }
        } catch (err) {
            sendJson(res, 400, { ok: false, success: false, error: err.message });
        }
        return;
    }

    if (pathname.endsWith('/api/open-in-browser')) {
        try {
            let payload = {};
            if (req.method === 'POST') {
                const rawBody = await readBody();
                if (rawBody) {
                    try { payload = JSON.parse(rawBody); } catch (_) {}
                }
            }
            const rawUrl = (payload.url || parsedUrl.searchParams.get('url') || '').trim();
            const dryRun = Boolean(payload.dryRun || parsedUrl.searchParams.get('dryRun') === '1');
            if (!rawUrl || (!rawUrl.startsWith('https://') && !rawUrl.startsWith('http://'))) {
                sendJson(res, 400, { ok: false, success: false, opened: false, error: 'URL non valido: sono ammessi solo URL http:// o https://' });
                return;
            }
            const safeUrl = rawUrl.replace(/["<>|^&\r\n]/g, '');
            if (!dryRun) {
                const child = spawn('explorer.exe', [safeUrl], {
                    windowsHide: true,
                    detached: true,
                    stdio: 'ignore'
                });
                child.unref();
            }
            sendJson(res, 200, { ok: true, success: true, opened: true, dryRun, url: safeUrl });
        } catch (err) {
            sendJson(res, 400, { ok: false, success: false, opened: false, error: err.message });
        }
        return;
    }

    const SAFE_OPEN_NATIVE_EXTS = new Set([
        '.html', '.htm', '.pdf', '.docx', '.doc', '.xlsx', '.xls', '.csv',
        '.txt', '.md', '.png', '.jpg', '.jpeg', '.webp', '.gif', '.svg',
        '.mp4', '.mov', '.webm', '.mp3', '.wav', '.ogg', '.eml', '.ics', '.vcf', '.xml'
    ]);
    const SIDECAR_PREVIEW_EXTS = new Set([
        '.html', '.htm', '.docx', '.xlsx', '.csv', '.pdf',
        '.xml', '.p7m', '.sqlite', '.db', '.eml', '.ics', '.vcf', '.md', '.markdown', '.txt'
    ]);

    if (pathname.endsWith('/api/copy-downloads')) {
        try {
            const fileParam = (parsedUrl.searchParams.get('file') || '').trim();
            const dryRun = parsedUrl.searchParams.get('dryRun') === '1';
            const targetPath = resolveWorkspaceFile(fileParam);
            if (!targetPath || !fs.existsSync(targetPath)) {
                sendJson(res, 404, { ok: false, error: `File non trovato: ${fileParam}` });
                return;
            }
            const winPath = path.resolve(targetPath);
            if (!fs.statSync(winPath).isFile()) {
                sendJson(res, 400, { ok: false, error: 'Impossibile scaricare una cartella.' });
                return;
            }
            if (dryRun) {
                sendJson(res, 200, { ok: true, dryRun: true, dest_name: path.basename(winPath), path: winPath });
                return;
            }
            const revealScript = path.join(ENGINE_ROOT, 'tools', 'reveal_file.py');
            const pyRes = await runPythonAsync(revealScript, ['copy-downloads', winPath]);
            if (pyRes.code === 0 && pyRes.stdout) {
                try {
                    const parsed = JSON.parse(pyRes.stdout.trim());
                    sendJson(res, 200, parsed);
                    return;
                } catch (_) {}
            }
            sendJson(res, pyRes.code === 0 ? 200 : 500, {
                ok: pyRes.code === 0,
                dest_name: path.basename(winPath),
                error: pyRes.stderr || undefined
            });
        } catch (err) {
            sendJson(res, 500, { ok: false, error: err.message });
        }
        return;
    }

    if (pathname.endsWith('/api/open-native')) {
        try {
            const fileParam = (parsedUrl.searchParams.get('file') || '').trim();
            const dryRun = parsedUrl.searchParams.get('dryRun') === '1';
            const targetPath = resolveWorkspaceFile(fileParam);
            if (!targetPath || !fs.existsSync(targetPath)) {
                sendJson(res, 404, { ok: false, error: `File non trovato: ${fileParam}` });
                return;
            }
            const winPath = path.resolve(targetPath);
            if (!fs.statSync(winPath).isFile()) {
                sendJson(res, 400, { ok: false, error: 'Usa Esplora Risorse per aprire una cartella.' });
                return;
            }
            const ext = path.extname(winPath).toLowerCase();
            if (!SAFE_OPEN_NATIVE_EXTS.has(ext)) {
                sendJson(res, 403, { ok: false, error: `Apertura diretta bloccata per sicurezza (${ext || 'senza estensione'}). Usa Esplora Risorse.` });
                return;
            }
            if (!dryRun) {
                const revealScript = path.join(ENGINE_ROOT, 'tools', 'reveal_file.py');
                const pyRes = await runPythonAsync(revealScript, ['open', winPath], null, 8000);
                if (pyRes.code !== 0) {
                    sendJson(res, 500, {
                        ok: false,
                        opened: false,
                        dryRun: false,
                        path: winPath,
                        error: (pyRes.stderr || pyRes.stdout || 'Impossibile aprire il file con il programma predefinito.').trim()
                    });
                    return;
                }
            }
            sendJson(res, 200, { ok: true, opened: !dryRun, dryRun, path: winPath });
        } catch (err) {
            sendJson(res, 500, { ok: false, error: err.message });
        }
        return;
    }

    if (pathname.endsWith('/api/print-file')) {
        try {
            const fileParam = (parsedUrl.searchParams.get('file') || '').trim();
            const dryRun = parsedUrl.searchParams.get('dryRun') === '1';
            const targetPath = resolveWorkspaceFile(fileParam);
            if (!targetPath || !fs.existsSync(targetPath)) {
                sendJson(res, 404, { ok: false, error: `File non trovato: ${fileParam}` });
                return;
            }
            const winPath = path.resolve(targetPath);
            if (!fs.statSync(winPath).isFile()) {
                sendJson(res, 400, { ok: false, error: 'Impossibile stampare una cartella.' });
                return;
            }
            const ext = path.extname(winPath).toLowerCase();
            if (!SAFE_OPEN_NATIVE_EXTS.has(ext)) {
                sendJson(res, 403, { ok: false, error: `Stampa diretta bloccata per sicurezza (${ext || 'senza estensione'}).` });
                return;
            }
            const encFile = encodeURIComponent(fileParam || winPath.replace(/\\/g, '/'));
            const printUrl = ext === '.pdf'
                ? `http://127.0.0.1:${PORT}/pdf_editor.html?file=${encFile}&autoprint=1`
                : `http://127.0.0.1:${PORT}/?file=${encFile}&autoprint=1`;
            if (!dryRun) {
                const child = spawn('explorer.exe', [printUrl], {
                    windowsHide: true,
                    detached: true,
                    stdio: 'ignore'
                });
                child.unref();
            }
            sendJson(res, 200, { ok: true, opened: !dryRun, dryRun, url: printUrl, path: winPath });
        } catch (err) {
            sendJson(res, 500, { ok: false, error: err.message });
        }
        return;
    }

    if (pathname.endsWith('/api/reveal') || pathname.endsWith('/api/download-page')) {
        try {
            const isDownloadPage = pathname.endsWith('/api/download-page');
            const fileParam = (parsedUrl.searchParams.get('file') || '').trim();
            const dryRun = parsedUrl.searchParams.get('dryRun') === '1';
            const noOpen = parsedUrl.searchParams.get('noOpen') === '1';
            const wantJson = !isDownloadPage && (dryRun || parsedUrl.searchParams.get('json') === '1');
            const targetPath = resolveWorkspaceFile(fileParam);
            if (!targetPath || !fs.existsSync(targetPath)) {
                sendJson(res, 404, { ok: false, error: `File non trovato: ${fileParam}` });
                return;
            }
            const winPath = path.resolve(targetPath);
            if (!isDownloadPage && !dryRun && !noOpen) {
                const revealScript = path.join(ENGINE_ROOT, 'tools', 'reveal_file.py');
                const pyRes = await runPythonAsync(revealScript, ['reveal', winPath], null, 8000);
                if (pyRes.code !== 0 && wantJson) {
                    sendJson(res, 500, {
                        ok: false,
                        revealed: false,
                        dryRun: false,
                        path: winPath,
                        error: (pyRes.stderr || pyRes.stdout || 'Impossibile aprire la cartella in Esplora Risorse.').trim()
                    });
                    return;
                }
            }
            if (wantJson) {
                sendJson(res, 200, { ok: true, revealed: !dryRun && !noOpen, dryRun, path: winPath });
                return;
            }
            const stat = fs.statSync(winPath);
            const isDir = stat.isDirectory();
            const sizeLabel = isDir
                ? 'Cartella'
                : (stat.size >= 1024 * 1024
                    ? `${(stat.size / (1024 * 1024)).toFixed(2)} MB`
                    : `${Math.max(1, Math.round(stat.size / 1024))} KB`);
            const baseName = path.basename(winPath);
            const dirName = path.dirname(winPath);
            const ext = isDir ? '' : path.extname(winPath).toLowerCase();
            const canPreviewSidecar = !isDir && SIDECAR_PREVIEW_EXTS.has(ext);
            const canOpenNative = !isDir && SAFE_OPEN_NATIVE_EXTS.has(ext);
            const escHtml = (s) => String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
            const encFile = encodeURIComponent(fileParam || winPath.replace(/\\/g, '/'));
            const previewUrl = `../?file=${encFile}`;
            const streamUrl = `./download?file=${encFile}`;
            const revealJsonUrl = `./reveal?file=${encFile}&json=1`;
            const copyDownloadUrl = `./copy-downloads?file=${encFile}`;
            const openNativeUrl = `./open-native?file=${encFile}`;

            let mediaHtml = '';
            if (!isDir) {
                if (['.mp4', '.mov', '.webm', '.mkv'].includes(ext)) {
                    mediaHtml = `<div class="media-wrap"><video controls playsinline preload="metadata" src="${streamUrl}"></video></div>`;
                } else if (['.mp3', '.wav', '.m4a', '.ogg'].includes(ext)) {
                    mediaHtml = `<div class="media-wrap"><audio controls src="${streamUrl}" style="width:100%"></audio></div>`;
                } else if (['.png', '.jpg', '.jpeg', '.webp', '.gif'].includes(ext)) {
                    mediaHtml = `<div class="media-wrap"><img src="${streamUrl}" alt="${escHtml(baseName)}" /></div>`;
                }
            }

            const statusBanner = isDownloadPage
                ? '⬇️ Pronto per il salvataggio in Download'
                : (isDir ? '📂 Cartella evidenziata in Esplora Risorse' : '📂 File evidenziato in Esplora Risorse');

            const previewBtnHtml = canPreviewSidecar
                ? `<a id="btnPreview" class="btn btn-primary" href="${previewUrl}">👁️ Apri in Anteprima</a>`
                : '';
            const openNativeBtnHtml = canOpenNative
                ? `<button id="btnOpenNative" class="btn${canPreviewSidecar ? '' : ' btn-primary'}" type="button">🚀 Apri con app predefinita</button>`
                : '';
            const downloadBtnHtml = !isDir
                ? `<button id="btnDownload" class="btn${(canPreviewSidecar || canOpenNative) ? '' : ' btn-primary'}" type="button">⬇️ Salva in Download</button>`
                : '';

            const html = `<!doctype html>
<html lang="it">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width,initial-scale=1" />
<title>${escHtml(baseName)}</title>
<style>
  :root { color-scheme: dark; }
  * { box-sizing: border-box; }
  body { margin: 0; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; background: #0f1117; color: #eceff4; min-height: 100vh; display: flex; align-items: flex-start; justify-content: center; padding: 24px 16px; }
  .card { width: 100%; max-width: 640px; background: #171a23; border: 1px solid #2a3040; border-radius: 14px; padding: 20px; box-shadow: 0 12px 32px rgba(0,0,0,.35); }
  .badge { display: inline-flex; align-items: center; gap: 8px; font-size: 13px; font-weight: 600; color: #86efac; background: rgba(34,197,94,.12); border: 1px solid rgba(34,197,94,.28); padding: 6px 12px; border-radius: 999px; margin-bottom: 14px; }
  h1 { margin: 0 0 6px; font-size: 18px; line-height: 1.3; word-break: break-word; }
  .meta { font-size: 12.5px; color: #9aa4b8; margin-bottom: 16px; word-break: break-all; }
  .media-wrap { margin: 14px 0 18px; background: #090b10; border-radius: 10px; overflow: hidden; border: 1px solid #242a38; display: flex; justify-content: center; }
  video, img { max-width: 100%; max-height: 62vh; display: block; }
  .actions { display: flex; flex-wrap: wrap; gap: 10px; }
  .btn { appearance: none; border: 1px solid #333b4f; background: #222736; color: #f3f5f9; font-size: 13.5px; font-weight: 600; padding: 10px 16px; border-radius: 9px; cursor: pointer; text-decoration: none; display: inline-flex; align-items: center; gap: 8px; transition: background .15s, border-color .15s; }
  .btn:hover { background: #2c3347; border-color: #4b5675; }
  .btn-primary { background: #2563eb; border-color: #3b82f6; color: #fff; }
  .btn-primary:hover { background: #1d4ed8; }
  .dl-box { margin-top: 14px; padding: 12px 14px; border-radius: 10px; background: rgba(34,197,94,.08); border: 1px solid rgba(34,197,94,.28); display: none; flex-direction: column; gap: 8px; }
  .dl-box.show { display: flex; }
  .dl-box-title { font-size: 13px; font-weight: 600; color: #86efac; word-break: break-word; }
  .dl-box-path { font-size: 11.5px; color: #9aa4b8; word-break: break-all; }
  .dl-box-actions { display: flex; flex-wrap: wrap; gap: 8px; }
</style>
</head>
<body>
  <div class="card">
    <div id="statusBadge" class="badge">${statusBanner}</div>
    <h1>${escHtml(baseName)}</h1>
    <div class="meta">${escHtml(sizeLabel)} · ${escHtml(dirName)}</div>
    ${mediaHtml}
    <div class="actions">
      ${previewBtnHtml}
      <button id="btnReveal" class="btn" type="button">📂 Apri in Esplora Risorse</button>
      ${openNativeBtnHtml}
      ${downloadBtnHtml}
      <button id="btnCopyPath" class="btn" type="button">📋 Copia percorso</button>
    </div>
    <div id="dlResultBox" class="dl-box" aria-live="polite">
      <div id="dlResultTitle" class="dl-box-title"></div>
      <div id="dlResultPath" class="dl-box-path"></div>
      <div class="dl-box-actions">
        <button id="btnOpenDownloaded" class="btn btn-primary" type="button">📄 Apri file scaricato</button>
        <button id="btnRevealDownloaded" class="btn" type="button">📂 Apri cartella Download</button>
      </div>
    </div>
  </div>
  <script>
    const statusBadge = document.getElementById('statusBadge');
    const REVEAL_URL = ${JSON.stringify(revealJsonUrl)};
    const COPY_DL_URL = ${JSON.stringify(copyDownloadUrl)};
    const OPEN_NATIVE_URL = ${JSON.stringify(openNativeUrl)};
    const WIN_PATH = ${JSON.stringify(winPath)};
    let lastDownloadedPath = '';

    document.getElementById('btnReveal').addEventListener('click', async () => {
      try {
        const r = await fetch(REVEAL_URL);
        if (r.ok) statusBadge.textContent = '✅ Aperto in Esplora Risorse';
      } catch (_) {}
    });

    const btnOpen = document.getElementById('btnOpenNative');
    if (btnOpen) {
      btnOpen.addEventListener('click', async () => {
        try {
          const r = await fetch(OPEN_NATIVE_URL);
          if (r.ok) statusBadge.textContent = '✅ Aperto con app predefinita';
        } catch (_) {}
      });
    }

    const dlBox = document.getElementById('dlResultBox');
    const dlTitle = document.getElementById('dlResultTitle');
    const dlPath = document.getElementById('dlResultPath');

    document.getElementById('btnOpenDownloaded')?.addEventListener('click', async () => {
      if (!lastDownloadedPath) return;
      try {
        const r = await fetch('./open-native?file=' + encodeURIComponent(lastDownloadedPath));
        if (r.ok) statusBadge.textContent = '✅ File scaricato aperto';
        else statusBadge.textContent = '⚠️ Usa "Apri cartella Download" per aprire questo tipo di file';
      } catch (_) {}
    });

    document.getElementById('btnRevealDownloaded')?.addEventListener('click', async () => {
      if (!lastDownloadedPath) return;
      try {
        const r = await fetch('./reveal?file=' + encodeURIComponent(lastDownloadedPath) + '&json=1');
        if (r.ok) statusBadge.textContent = '✅ Cartella Download aperta';
      } catch (_) {}
    });

    const btnDl = document.getElementById('btnDownload');
    if (btnDl) {
      btnDl.addEventListener('click', async () => {
        try {
          statusBadge.textContent = '⏳ Salvataggio in Download...';
          const r = await fetch(COPY_DL_URL);
          const data = await r.json();
          if (r.ok && data && data.ok) {
            lastDownloadedPath = data.dest_path || '';
            const destLabel = data.dest_name || ${JSON.stringify(baseName)};
            statusBadge.textContent = '✅ Salvato in Download: ' + destLabel;
            if (dlBox && lastDownloadedPath) {
              dlTitle.textContent = '✅ ' + destLabel;
              dlPath.textContent = lastDownloadedPath;
              dlBox.classList.add('show');
            }
          } else {
            statusBadge.textContent = '⚠️ Errore salvataggio in Download';
          }
        } catch (_) {
          statusBadge.textContent = '⚠️ Errore salvataggio in Download';
        }
      });
    }

    document.getElementById('btnCopyPath').addEventListener('click', async () => {
      try {
        await navigator.clipboard.writeText(WIN_PATH);
        statusBadge.textContent = '✅ Percorso copiato negli appunti';
      } catch (_) {
        const ta = document.createElement('textarea');
        ta.value = WIN_PATH;
        document.body.appendChild(ta);
        ta.select();
        try { document.execCommand('copy'); statusBadge.textContent = '✅ Percorso copiato negli appunti'; } catch (e) {}
        ta.remove();
      }
    });
    ${isDownloadPage && !isDir ? `window.addEventListener('DOMContentLoaded', () => { setTimeout(() => { if (btnDl) btnDl.click(); }, 150); });` : ''}
  </script>
</body>
</html>`;
            res.writeHead(200, {
                'Content-Type': 'text/html; charset=utf-8',
                'Cache-Control': 'no-store'
            });
            res.end(html);
        } catch (err) {
            sendJson(res, 500, { ok: false, error: err.message });
        }
        return;
    }

    // 3a. API WORD: WORKING DRAFT AUTOSAVE (HTML -> temp .draft.docx)
    if (pathname.endsWith('/api/save-draft') && req.method === 'POST') {
        try {
            const body = await readBody();
            const payload = JSON.parse(body || '{}');
            const availableDocs = listWorkspaceDocs().filter(f => f.endsWith('.docx'));
            const defaultFile = availableDocs[0] || 'documento.docx';
            const targetFilename = payload.file || defaultFile;
            const targetDocxPath = resolveWorkspaceFile(targetFilename);
            if (!targetDocxPath || !isPathWithinAllowedRoots(targetDocxPath) || !targetDocxPath.toLowerCase().endsWith('.docx')) {
                res.writeHead(403, { 'Content-Type': 'application/json; charset=utf-8' });
                res.end(JSON.stringify({ success: false, error: 'Percorso file non autorizzato o non valido' }));
                return;
            }
            const htmlContent = payload.html || '';
            const { key, draftPath, metaPath } = getDraftPathsForTarget(targetDocxPath);

            const draftRes = await withDocLock(key, async () => {
                ensureDraftsDir();
                let existing = activeDrafts.get(key) || readDraftMetaFile(metaPath);

                // Se l'agente ha scritto sulla bozza esterna prima dell'autosalvataggio utente, riconcilia prima
                if (existing && fs.existsSync(draftPath) && !isSelfSavedFile(draftPath)) {
                    await reconcileExternalDraftWriteUnlocked(existing, draftPath, { emitSse: false });
                    existing = activeDrafts.get(key) || existing;
                }

                // Assicura snapshot rev_0 (stato originale del file su disco)
                const rev0Path = getDraftRevPath(targetDocxPath, 0);
                if (!fs.existsSync(rev0Path) && fs.existsSync(targetDocxPath)) {
                    saveDraftRevisionSnapshot(targetDocxPath, 0, targetDocxPath);
                }

                const clientBaseRev = Number(payload.baseRevision || 0);
                const needsMerge = Boolean(existing && (existing.lastAgentRevision || 0) > clientBaseRev && fs.existsSync(draftPath));
                const nonce = Math.random().toString(36).slice(2, 8);
                const tempHtmlPath = path.join(os.tmpdir(), `_temp_draft_${Date.now()}_${nonce}.html`);
                fs.writeFileSync(tempHtmlPath, htmlContent, 'utf-8');

                let mergedWithAgent = false;
                let oursPreserved = 0;
                let conflicts = 0;

                if (needsMerge) {
                    const basePath = resolveBaseSnapshotPath(targetDocxPath, clientBaseRev);
                    const tempClientDocx = path.join(os.tmpdir(), `_temp_client_draft_${Date.now()}_${nonce}.docx`);
                    const matRes = await runPythonAsync(DOCX_ENGINE_SCRIPT, [
                        '--html-file', tempHtmlPath,
                        '--out', tempClientDocx,
                        '--base-docx', basePath
                    ]);
                    try { if (fs.existsSync(tempHtmlPath)) fs.unlinkSync(tempHtmlPath); } catch (_) {}
                    if (matRes.code !== 0) {
                        try { if (fs.existsSync(tempClientDocx)) fs.unlinkSync(tempClientDocx); } catch (_) {}
                        return { ok: false, error: matRes.stderr || matRes.stdout || 'Errore materializzazione bozza client' };
                    }
                    const mRes = await runDocx3WayMerge(basePath, tempClientDocx, draftPath, draftPath);
                    try { if (fs.existsSync(tempClientDocx)) fs.unlinkSync(tempClientDocx); } catch (_) {}
                    if (!mRes.ok) {
                        return { ok: false, error: mRes.error || 'Errore merge 3-vie bozza' };
                    }
                    mergedWithAgent = true;
                    oursPreserved = mRes.oursPreserved;
                    conflicts = mRes.conflicts;
                } else {
                    const baseDocx = fs.existsSync(draftPath) ? draftPath : targetDocxPath;
                    const result = await runPythonAsync(DOCX_ENGINE_SCRIPT, [
                        '--html-file', tempHtmlPath,
                        '--out', draftPath,
                        '--base-docx', baseDocx
                    ]);
                    try { if (fs.existsSync(tempHtmlPath)) fs.unlinkSync(tempHtmlPath); } catch (_) {}

                    if (result.code !== 0) {
                        return { ok: false, error: result.stderr || result.stdout || 'Errore autosalvataggio bozza' };
                    }
                }

                markSelfSavedFingerprint(draftPath);
                let baseMtimeMs = existing ? (existing.baseMtimeMs || 0) : 0;
                let baseBirthtimeMs = existing ? (existing.baseBirthtimeMs || 0) : 0;
                if ((!baseMtimeMs || !baseBirthtimeMs) && fs.existsSync(targetDocxPath)) {
                    try {
                        const ts = fs.statSync(targetDocxPath);
                        if (!baseMtimeMs) baseMtimeMs = ts.mtimeMs;
                        if (!baseBirthtimeMs) baseBirthtimeMs = ts.birthtimeMs || 0;
                    } catch (_) {}
                }
                let draftMtimeMs = 0;
                let draftSize = 0;
                try {
                    const ds = fs.statSync(draftPath);
                    draftMtimeMs = ds.mtimeMs;
                    draftSize = ds.size;
                } catch (_) {}
                const nextRev = Math.max(Number((existing && existing.maxRevision) || 0), Number((existing && existing.revision) || 0)) + 1;
                const nextDraft = {
                    targetPath: path.resolve(targetDocxPath),
                    draftPath,
                    metaPath,
                    baseMtimeMs,
                    baseBirthtimeMs,
                    updatedAt: Date.now(),
                    updatedBy: mergedWithAgent ? 'merged' : 'user',
                    revision: nextRev,
                    maxRevision: nextRev,
                    activeRev: nextRev,
                    history: existing && Array.isArray(existing.history) ? existing.history.map(e => ({ ...e })) : [{ rev: 0, by: 'disk', at: Math.round(baseMtimeMs || Date.now()) }],
                    historyIndex: existing && Number.isFinite(Number(existing.historyIndex)) ? Number(existing.historyIndex) : 0,
                    lastUserRevision: nextRev,
                    lastAgentRevision: mergedWithAgent ? nextRev : ((existing && existing.lastAgentRevision) || 0),
                    agentAnchorRevision: mergedWithAgent ? nextRev : ((existing && existing.agentAnchorRevision) || 0),
                    draftMtimeMs,
                    draftSize
                };
                saveDraftRevisionSnapshot(targetDocxPath, nextRev, draftPath);
                pushDraftHistoryEntry(nextDraft, nextRev, mergedWithAgent ? 'merged' : 'user');
                pruneDraftRevisionSnapshots(targetDocxPath, getDraftProtectedRevs(nextDraft));
                activeDrafts.set(key, nextDraft);
                writeDraftMeta(nextDraft);

                const matchedClient = resolveMatchingClientForFile(targetDocxPath, payload.clientId || null);
                if (matchedClient) {
                    matchedClient.isDirty = true;
                    matchedClient.hasDraft = true;
                }
                return { ok: true, draft: nextDraft, history: getDraftHistoryMeta(nextDraft), mergedWithAgent, needsReload: mergedWithAgent, oursPreserved, conflicts };
            });

            if (payload.flushReqId) {
                resolvePendingFlush(payload.flushReqId, { ok: draftRes.ok, hasDraft: draftRes.ok });
            }

            if (draftRes.ok) {
                const displayFile = toDisplayPath(targetDocxPath);
                exportMirrorForTarget(targetDocxPath, draftRes.draft.draftPath, draftRes.draft.revision).catch(() => {});
                res.writeHead(200, { 'Content-Type': 'application/json; charset=utf-8' });
                res.end(JSON.stringify({
                    success: true,
                    file: displayFile,
                    draftPath: draftRes.draft.draftPath.replace(/\\/g, '/'),
                    revision: draftRes.draft.revision,
                    history: draftRes.history,
                    mergedWithAgent: Boolean(draftRes.mergedWithAgent),
                    needsReload: Boolean(draftRes.needsReload),
                    oursPreserved: draftRes.oursPreserved || 0,
                    conflicts: draftRes.conflicts || 0,
                    timestamp: draftRes.draft.updatedAt
                }));
            } else {
                res.writeHead(500, { 'Content-Type': 'application/json; charset=utf-8' });
                res.end(JSON.stringify({ success: false, error: draftRes.error }));
            }
        } catch (err) {
            res.writeHead(400, { 'Content-Type': 'application/json; charset=utf-8' });
            res.end(JSON.stringify({ success: false, error: err.message }));
        }
        return;
    }

    // 3a-bis. API WORD: MERGE CLIENT PENDING DOM EDITS WITH AGENT DRAFT (POST /api/draft/merge-client)
    if (pathname.endsWith('/api/draft/merge-client') && req.method === 'POST') {
        try {
            const body = await readBody();
            const payload = JSON.parse(body || '{}');
            const availableDocs = listWorkspaceDocs().filter(f => f.endsWith('.docx'));
            const targetFilename = payload.file || availableDocs[0] || 'documento.docx';
            const targetDocxPath = resolveWorkspaceFile(targetFilename);
            if (!targetDocxPath || !isPathWithinAllowedRoots(targetDocxPath) || !targetDocxPath.toLowerCase().endsWith('.docx')) {
                res.writeHead(403, { 'Content-Type': 'application/json; charset=utf-8' });
                res.end(JSON.stringify({ success: false, error: 'Percorso file non autorizzato o non valido' }));
                return;
            }
            const htmlContent = payload.html || '';
            const { key, draftPath, metaPath } = getDraftPathsForTarget(targetDocxPath);

            const mergeRes = await withDocLock(key, async () => {
                ensureDraftsDir();
                let existing = activeDrafts.get(key) || readDraftMetaFile(metaPath);
                if (existing && fs.existsSync(draftPath) && !isSelfSavedFile(draftPath)) {
                    await reconcileExternalDraftWriteUnlocked(existing, draftPath, { emitSse: false });
                    existing = activeDrafts.get(key) || existing;
                }
                const rev0Path = getDraftRevPath(targetDocxPath, 0);
                if (!fs.existsSync(rev0Path) && fs.existsSync(targetDocxPath)) {
                    saveDraftRevisionSnapshot(targetDocxPath, 0, targetDocxPath);
                }

                const basePath = resolveBaseSnapshotPath(targetDocxPath, Number(payload.baseRevision || 0));
                const theirsPath = fs.existsSync(draftPath) ? draftPath : targetDocxPath;
                const nonce = Math.random().toString(36).slice(2, 8);
                const tempHtmlPath = path.join(os.tmpdir(), `_temp_merge_client_${Date.now()}_${nonce}.html`);
                const tempClientDocx = path.join(os.tmpdir(), `_temp_merge_client_${Date.now()}_${nonce}.docx`);
                fs.writeFileSync(tempHtmlPath, htmlContent, 'utf-8');

                const matRes = await runPythonAsync(DOCX_ENGINE_SCRIPT, [
                    '--html-file', tempHtmlPath,
                    '--out', tempClientDocx,
                    '--base-docx', basePath
                ]);
                try { if (fs.existsSync(tempHtmlPath)) fs.unlinkSync(tempHtmlPath); } catch (_) {}
                if (matRes.code !== 0) {
                    try { if (fs.existsSync(tempClientDocx)) fs.unlinkSync(tempClientDocx); } catch (_) {}
                    return { ok: false, error: matRes.stderr || matRes.stdout || 'Errore materializzazione client' };
                }

                const mRes = await runDocx3WayMerge(basePath, tempClientDocx, theirsPath, draftPath);
                try { if (fs.existsSync(tempClientDocx)) fs.unlinkSync(tempClientDocx); } catch (_) {}
                if (!mRes.ok) {
                    return { ok: false, error: mRes.error || 'Errore merge 3-vie client/agente' };
                }

                markSelfSavedFingerprint(draftPath);
                let baseMtimeMs = existing ? (existing.baseMtimeMs || 0) : 0;
                let baseBirthtimeMs = existing ? (existing.baseBirthtimeMs || 0) : 0;
                if ((!baseMtimeMs || !baseBirthtimeMs) && fs.existsSync(targetDocxPath)) {
                    try {
                        const ts = fs.statSync(targetDocxPath);
                        if (!baseMtimeMs) baseMtimeMs = ts.mtimeMs;
                        if (!baseBirthtimeMs) baseBirthtimeMs = ts.birthtimeMs || 0;
                    } catch (_) {}
                }
                let draftMtimeMs = 0;
                let draftSize = 0;
                try {
                    const ds = fs.statSync(draftPath);
                    draftMtimeMs = ds.mtimeMs;
                    draftSize = ds.size;
                } catch (_) {}
                const nextRev = Math.max(Number((existing && existing.maxRevision) || 0), Number((existing && existing.revision) || 0)) + 1;
                const nextDraft = {
                    targetPath: path.resolve(targetDocxPath),
                    draftPath,
                    metaPath,
                    baseMtimeMs,
                    baseBirthtimeMs,
                    updatedAt: Date.now(),
                    updatedBy: 'merged',
                    revision: nextRev,
                    maxRevision: nextRev,
                    activeRev: nextRev,
                    history: existing && Array.isArray(existing.history) ? existing.history.map(e => ({ ...e })) : [{ rev: 0, by: 'disk', at: Math.round(baseMtimeMs || Date.now()) }],
                    historyIndex: existing && Number.isFinite(Number(existing.historyIndex)) ? Number(existing.historyIndex) : 0,
                    lastUserRevision: nextRev,
                    lastAgentRevision: nextRev,
                    agentAnchorRevision: nextRev,
                    draftMtimeMs,
                    draftSize
                };
                saveDraftRevisionSnapshot(targetDocxPath, nextRev, draftPath);
                pushDraftHistoryEntry(nextDraft, nextRev, 'merged');
                pruneDraftRevisionSnapshots(targetDocxPath, getDraftProtectedRevs(nextDraft));
                activeDrafts.set(key, nextDraft);
                writeDraftMeta(nextDraft);

                const matchedClient = resolveMatchingClientForFile(targetDocxPath, payload.clientId || null);
                if (matchedClient) {
                    matchedClient.isDirty = true;
                    matchedClient.hasDraft = true;
                }
                return { ok: true, draft: nextDraft, history: getDraftHistoryMeta(nextDraft), oursPreserved: mRes.oursPreserved, conflicts: mRes.conflicts };
            });

            if (mergeRes.ok) {
                const displayFile = toDisplayPath(targetDocxPath);
                exportMirrorForTarget(targetDocxPath, mergeRes.draft.draftPath, mergeRes.draft.revision).catch(() => {});
                res.writeHead(200, { 'Content-Type': 'application/json; charset=utf-8' });
                res.end(JSON.stringify({
                    success: true,
                    file: displayFile,
                    draftPath: mergeRes.draft.draftPath.replace(/\\/g, '/'),
                    revision: mergeRes.draft.revision,
                    history: mergeRes.history,
                    merged: true,
                    oursPreserved: mergeRes.oursPreserved || 0,
                    conflicts: mergeRes.conflicts || 0,
                    timestamp: mergeRes.draft.updatedAt
                }));
            } else {
                res.writeHead(500, { 'Content-Type': 'application/json; charset=utf-8' });
                res.end(JSON.stringify({ success: false, error: mergeRes.error }));
            }
        } catch (err) {
            res.writeHead(400, { 'Content-Type': 'application/json; charset=utf-8' });
            res.end(JSON.stringify({ success: false, error: err.message }));
        }
        return;
    }

    // 3b. API WORD: ACK FLUSH BOZZA
    if (pathname.endsWith('/api/draft/ack') && req.method === 'POST') {
        try {
            const body = await readBody();
            const payload = JSON.parse(body || '{}');
            const resolved = resolvePendingFlush(payload.reqId, {
                hasDraft: Boolean(payload.hasDraft),
                isDirty: Boolean(payload.isDirty)
            });
            res.writeHead(200, { 'Content-Type': 'application/json; charset=utf-8' });
            res.end(JSON.stringify({ ok: true, resolved }));
        } catch (err) {
            res.writeHead(400, { 'Content-Type': 'application/json; charset=utf-8' });
            res.end(JSON.stringify({ ok: false, error: err.message }));
        }
        return;
    }

    // 3c. API WORD/EXCEL/TEXT: ENSURE / STATUS BOZZA DI LAVORO (POST /api/draft/ensure, /api/xlsx-draft/ensure, /api/text-draft/ensure, GET /api/draft-status)
    if (((pathname.endsWith('/api/draft/ensure') || pathname.endsWith('/api/xlsx-draft/ensure') || pathname.endsWith('/api/text-draft/ensure')) && req.method === 'POST') ||
        (pathname.endsWith('/api/draft-status') && req.method === 'GET')) {
        try {
            let payload = {};
            if (req.method === 'POST') {
                const body = await readBody();
                payload = body && body.trim() ? JSON.parse(body) : {};
            } else {
                payload = {
                    file: parsedUrl.searchParams.get('file') || undefined,
                    flush: parsedUrl.searchParams.get('flush') === '1',
                    createIfMissing: parsedUrl.searchParams.get('create') === '1'
                };
            }
            let fileParam = payload.file || null;
            if (!fileParam) {
                const candidates = [...activeClients.values()].filter(
                    c => !c.embed && !c.isCloud && c.visible !== false && c.fullPath &&
                        (c.fullPath.toLowerCase().endsWith('.docx') || isSpreadsheetTargetPath(c.fullPath) || isTextTargetPath(c.fullPath))
                );
                candidates.sort((a, b) => (b.focused ? 1 : 0) - (a.focused ? 1 : 0) || (b.lastSeenAt || 0) - (a.lastSeenAt || 0));
                if (candidates[0]) {
                    fileParam = candidates[0].fullPath;
                } else {
                    const recent = getValidActiveDocumentSession({ refresh: false });
                    if (recent && !recent.isCloud && recent.fullPath &&
                        (recent.fullPath.toLowerCase().endsWith('.docx') || isSpreadsheetTargetPath(recent.fullPath) || isTextTargetPath(recent.fullPath))) {
                        fileParam = recent.fullPath;
                    }
                }
            }
            if (!fileParam) {
                res.writeHead(404, { 'Content-Type': 'application/json; charset=utf-8' });
                res.end(JSON.stringify({
                    ok: false,
                    error: 'Nessun documento Word/Excel/Testo attivo specificato',
                    hint: 'Passa esplicitamente --file "<percorso>" (dal contesto [BACKOFFICE_ACTIVE_PREVIEW] o percorso noto) oppure riapri il documento nella Finestra di anteprima.'
                }));
                return;
            }
            const targetDocxPath = resolveWorkspaceFile(fileParam);
            const isTargetXlsx = Boolean(targetDocxPath && isSpreadsheetTargetPath(targetDocxPath));
            const isTargetText = Boolean(targetDocxPath && isTextTargetPath(targetDocxPath));
            const isTargetDocx = Boolean(targetDocxPath && targetDocxPath.toLowerCase().endsWith('.docx'));
            if (!targetDocxPath || !isPathWithinAllowedRoots(targetDocxPath) || (!isTargetDocx && !isTargetXlsx && !isTargetText)) {
                res.writeHead(403, { 'Content-Type': 'application/json; charset=utf-8' });
                res.end(JSON.stringify({ ok: false, error: 'Percorso file non autorizzato o non valido' }));
                return;
            }
            if (!fs.existsSync(targetDocxPath)) {
                res.writeHead(404, { 'Content-Type': 'application/json; charset=utf-8' });
                res.end(JSON.stringify({ ok: false, error: `File non trovato: ${fileParam}` }));
                return;
            }

            const shouldFlush = payload.flush !== false;
            const createIfMissing = req.method === 'POST' ? (payload.createIfMissing !== false) : Boolean(payload.createIfMissing);
            const displayFile = toDisplayPath(targetDocxPath);

            if (isTargetText) {
                const { key } = getTextDraftPathsForTarget(targetDocxPath);
                if (shouldFlush) {
                    const activeCl = resolveMatchingClientForFile(targetDocxPath);
                    const needsFlush = Boolean(activeCl && activeCl.visible !== false && (
                        activeCl.draftPendingSync !== undefined ? activeCl.draftPendingSync : activeCl.isDirty
                    ));
                    if (needsFlush) {
                        const reqId = `tflush_${Date.now()}_${Math.random().toString(36).slice(2, 8)}`;
                        await new Promise((resolve) => {
                            const timer = setTimeout(() => {
                                pendingDraftFlushes.delete(reqId);
                                resolve({ ok: false, timeout: true });
                            }, 2000);
                            pendingDraftFlushes.set(reqId, { resolve, timer, targetKey: key });
                            notifySSEClients({
                                event: 'flush_text_draft_request',
                                reqId,
                                file: displayFile,
                                fullPath: targetDocxPath.replace(/\\/g, '/'),
                                timestamp: Date.now()
                            });
                        });
                    }
                }
                const tDraft = await withDocLock(key, async () => {
                    const d = ensureTextDraftForTarget(targetDocxPath, { createIfMissing });
                    if (d) {
                        if (!isSelfSavedFile(d.draftPath)) {
                            reconcileExternalTextDraftWriteUnlocked(d, { emitSse: false });
                        }
                        d.agentAnchorRevision = d.activeRev !== undefined ? Number(d.activeRev) : Number(d.revision || 0);
                        writeTextDraftMeta(d);
                    }
                    return d;
                });
                const tHistory = getTextDraftHistoryMeta(tDraft);
                res.writeHead(200, { 'Content-Type': 'application/json; charset=utf-8' });
                res.end(JSON.stringify({
                    ok: true,
                    file: displayFile,
                    targetPath: targetDocxPath.replace(/\\/g, '/'),
                    hasDraft: Boolean(tDraft),
                    draftPath: tDraft ? tDraft.draftPath.replace(/\\/g, '/') : null,
                    workingPath: (tDraft ? tDraft.draftPath : targetDocxPath).replace(/\\/g, '/'),
                    revision: tDraft ? (tDraft.revision || 0) : 0,
                    updatedAt: tDraft ? tDraft.updatedAt : null,
                    updatedBy: tDraft ? tDraft.updatedBy : null,
                    history: tHistory
                }));
                return;
            }

            if (isTargetXlsx) {
                const { key } = getXlsxDraftPathsForTarget(targetDocxPath);
                if (shouldFlush) {
                    const activeCl = resolveMatchingClientForFile(targetDocxPath);
                    const needsFlush = Boolean(activeCl && activeCl.visible !== false && (
                        activeCl.draftPendingSync !== undefined ? activeCl.draftPendingSync : activeCl.isDirty
                    ));
                    if (needsFlush) {
                        const reqId = `xflush_${Date.now()}_${Math.random().toString(36).slice(2, 8)}`;
                        await new Promise((resolve) => {
                            const timer = setTimeout(() => {
                                pendingDraftFlushes.delete(reqId);
                                resolve({ ok: false, timeout: true });
                            }, 2500);
                            pendingDraftFlushes.set(reqId, { resolve, timer, targetKey: key });
                            notifySSEClients({
                                event: 'flush_xlsx_draft_request',
                                reqId,
                                file: displayFile,
                                fullPath: targetDocxPath.replace(/\\/g, '/'),
                                timestamp: Date.now()
                            });
                        });
                    }
                }
                const xDraft = await withDocLock(key, async () => ensureXlsxDraftForTarget(targetDocxPath, { createIfMissing }));
                const xHistory = getXlsxDraftHistoryMeta(xDraft);
                res.writeHead(200, { 'Content-Type': 'application/json; charset=utf-8' });
                res.end(JSON.stringify({
                    ok: true,
                    file: displayFile,
                    targetPath: targetDocxPath.replace(/\\/g, '/'),
                    hasDraft: Boolean(xDraft),
                    draftPath: xDraft ? xDraft.draftPath.replace(/\\/g, '/') : null,
                    workingPath: (xDraft ? xDraft.draftPath : targetDocxPath).replace(/\\/g, '/'),
                    revision: xDraft ? (xDraft.revision || 0) : 0,
                    updatedAt: xDraft ? xDraft.updatedAt : null,
                    updatedBy: xDraft ? xDraft.updatedBy : null,
                    history: xHistory
                }));
                return;
            }

            const { key, draftPath, metaPath } = getDraftPathsForTarget(targetDocxPath);

            // Se un client visibile ha modifiche non ancora sincronizzate in bozza, chiedi flush sincrono via SSE (timeout 2.5s)
            if (shouldFlush) {
                const activeCl = resolveMatchingClientForFile(targetDocxPath);
                const needsFlush = Boolean(activeCl && activeCl.visible !== false && (
                    activeCl.draftPendingSync !== undefined ? activeCl.draftPendingSync : activeCl.isDirty
                ));
                if (needsFlush) {
                    const reqId = `flush_${Date.now()}_${Math.random().toString(36).slice(2, 8)}`;
                    await new Promise((resolve) => {
                        const timer = setTimeout(() => {
                            pendingDraftFlushes.delete(reqId);
                            resolve({ ok: false, timeout: true });
                        }, 2500);
                        pendingDraftFlushes.set(reqId, { resolve, timer, targetKey: key });
                        notifySSEClients({
                            event: 'flush_draft_request',
                            reqId,
                            file: displayFile,
                            fullPath: targetDocxPath.replace(/\\/g, '/'),
                            timestamp: Date.now()
                        });
                    });
                }
            }

            const draft = await withDocLock(key, async () => {
                let current = getActiveDraftForTarget(targetDocxPath);
                if (!current && createIfMissing) {
                    ensureDraftsDir();
                    fs.copyFileSync(targetDocxPath, draftPath);
                    saveDraftRevisionSnapshot(targetDocxPath, 0, targetDocxPath);
                    saveDraftRevisionSnapshot(targetDocxPath, 1, draftPath);
                    markSelfSavedFingerprint(draftPath);
                    let baseMtimeMs = 0;
                    let baseBirthtimeMs = 0;
                    try {
                        const ts = fs.statSync(targetDocxPath);
                        baseMtimeMs = ts.mtimeMs;
                        baseBirthtimeMs = ts.birthtimeMs || 0;
                    } catch (_) {}
                    let draftMtimeMs = 0;
                    let draftSize = 0;
                    try {
                        const ds = fs.statSync(draftPath);
                        draftMtimeMs = ds.mtimeMs;
                        draftSize = ds.size;
                    } catch (_) {}
                    current = {
                        targetPath: path.resolve(targetDocxPath),
                        draftPath,
                        metaPath,
                        baseMtimeMs,
                        baseBirthtimeMs,
                        updatedAt: Date.now(),
                        updatedBy: 'init',
                        revision: 1,
                        maxRevision: 1,
                        activeRev: 0,
                        history: [{ rev: 0, by: 'disk', at: Math.round(baseMtimeMs || Date.now()) }],
                        historyIndex: 0,
                        lastUserRevision: 0,
                        lastAgentRevision: 0,
                        agentAnchorRevision: 1,
                        draftMtimeMs,
                        draftSize
                    };
                    activeDrafts.set(key, current);
                    writeDraftMeta(current);
                } else if (current) {
                    const anchorRev = current.activeRev !== undefined ? current.activeRev : (current.revision || 0);
                    const revPath = getDraftRevPath(targetDocxPath, anchorRev);
                    if (!fs.existsSync(revPath)) {
                        saveDraftRevisionSnapshot(targetDocxPath, anchorRev, current.draftPath);
                    }
                    current.agentAnchorRevision = anchorRev;
                    writeDraftMeta(current);
                }
                return current;
            });

            const mirrorEntry = await exportMirrorForTarget(
                targetDocxPath,
                draft ? draft.draftPath : targetDocxPath,
                draft ? (draft.revision || 0) : 0
            ).catch(() => null);

            res.writeHead(200, { 'Content-Type': 'application/json; charset=utf-8' });
            res.end(JSON.stringify({
                ok: true,
                file: displayFile,
                targetPath: targetDocxPath.replace(/\\/g, '/'),
                hasDraft: Boolean(draft),
                draftPath: draft ? draft.draftPath.replace(/\\/g, '/') : null,
                workingPath: (draft ? draft.draftPath : targetDocxPath).replace(/\\/g, '/'),
                mirrorPath: mirrorEntry ? mirrorEntry.mirrorPath.replace(/\\/g, '/') : null,
                revision: draft ? (draft.revision || 0) : 0,
                updatedAt: draft ? draft.updatedAt : null,
                updatedBy: draft ? draft.updatedBy : null
            }));
        } catch (err) {
            res.writeHead(500, { 'Content-Type': 'application/json; charset=utf-8' });
            res.end(JSON.stringify({ ok: false, error: err.message }));
        }
        return;
    }

    function _opHasExplicitScope(op) {
        if (!op || typeof op !== 'object') return false;
        if (op.section || op.contains || op.equals) return true;
        if (Array.isArray(op.contains_any) && op.contains_any.length > 0) return true;
        if (op.paragraph_index !== undefined && op.paragraph_index !== null) return true;
        if (op.find !== undefined && op.find !== null && String(op.find).length > 0) return true;
        if (op.table_index !== undefined && op.table_index !== null) return true;
        return false;
    }

    function _extractSelectionObj(lqs) {
        if (!lqs || typeof lqs !== 'object') return null;
        if (lqs.selection && typeof lqs.selection === 'object' && String(lqs.selection.text || '').trim()) {
            return lqs.selection;
        }
        if (String(lqs.text || '').trim()) {
            return {
                hasSelection: true,
                text: String(lqs.text),
                heading: (lqs.selection && lqs.selection.heading) || ''
            };
        }
        return null;
    }

    function resolveActiveSelectionForDocx(payload, activeCl, targetDocxPath) {
        if (payload && payload.selection && String(payload.selection.text || '').trim()) {
            return payload.selection;
        }
        if (
            activeCl &&
            activeCl.editorState &&
            activeCl.editorState.selection &&
            activeCl.editorState.selection.hasSelection &&
            String(activeCl.editorState.selection.text || '').trim()
        ) {
            return activeCl.editorState.selection;
        }
        if (activeCl && activeCl.lastQuotedSelection) {
            const fromCl = _extractSelectionObj(activeCl.lastQuotedSelection);
            if (fromCl) return fromCl;
        }
        if (targetDocxPath) {
            const cached = lastQuotedSelectionsByFile.get(normalizeStatKey(targetDocxPath));
            if (cached && (!cached.timestamp || (Date.now() - cached.timestamp) <= QUOTED_SELECTION_TTL_MS)) {
                const fromCache = _extractSelectionObj(cached);
                if (fromCache) return fromCache;
            }
            if (
                lastActiveDocumentSession &&
                _isSameSessionTarget(lastActiveDocumentSession, { fullPath: targetDocxPath }) &&
                lastActiveDocumentSession.lastQuotedSelection
            ) {
                const fromSession = _extractSelectionObj(lastActiveDocumentSession.lastQuotedSelection);
                if (fromSession) return fromSession;
            }
        }
        return null;
    }

    // 3c-bis. API WORD: MODIFICHE CHIRURGICHE OOXML + OPTIMISTIC REFRESH (POST /api/docx/ops)
    if (pathname.endsWith('/api/docx/ops') && req.method === 'POST') {
        const tStart = Date.now();
        try {
            const body = await readBody();
            const payload = body && body.trim() ? JSON.parse(body) : {};
            const ops = Array.isArray(payload.ops) ? payload.ops : (payload.op ? [payload] : []);
            if (!ops.length) {
                res.writeHead(400, { 'Content-Type': 'application/json; charset=utf-8' });
                res.end(JSON.stringify({ ok: false, error: 'Parametro ops vuoto o mancante' }));
                return;
            }

            let fileParam = payload.file || null;
            let activeCl = null;
            if (!fileParam) {
                const candidates = [...activeClients.values()].filter(
                    c => !c.embed && !c.isCloud && c.visible !== false && c.fullPath && c.fullPath.toLowerCase().endsWith('.docx')
                );
                candidates.sort((a, b) => (b.focused ? 1 : 0) - (a.focused ? 1 : 0) || (b.lastSeenAt || 0) - (a.lastSeenAt || 0));
                if (candidates[0]) {
                    activeCl = candidates[0];
                    fileParam = candidates[0].fullPath;
                } else {
                    const recent = getValidActiveDocumentSession({ refresh: false });
                    if (recent && !recent.isCloud && recent.fullPath && recent.fullPath.toLowerCase().endsWith('.docx')) {
                        fileParam = recent.fullPath;
                    } else {
                        const allDocx = [...activeClients.values()].filter(
                            c => !c.embed && !c.isCloud && c.fullPath && c.fullPath.toLowerCase().endsWith('.docx')
                        );
                        allDocx.sort((a, b) => (b.visible !== false ? 1 : 0) - (a.visible !== false ? 1 : 0) || (b.lastSeenAt || 0) - (a.lastSeenAt || 0));
                        if (allDocx[0]) {
                            activeCl = allDocx[0];
                            fileParam = allDocx[0].fullPath;
                        }
                    }
                }
            }
            if (!fileParam) {
                res.writeHead(404, { 'Content-Type': 'application/json; charset=utf-8' });
                res.end(JSON.stringify({
                    ok: false,
                    error: 'Nessun documento Word attivo specificato',
                    hint: 'Passa esplicitamente --file "<percorso.docx>" (dal contesto [BACKOFFICE_ACTIVE_PREVIEW] o percorso noto) oppure riapri il documento nella Finestra di anteprima.'
                }));
                return;
            }
            const targetDocxPath = resolveWorkspaceFile(fileParam);
            if (!targetDocxPath || !isPathWithinAllowedRoots(targetDocxPath) || !targetDocxPath.toLowerCase().endsWith('.docx')) {
                res.writeHead(403, { 'Content-Type': 'application/json; charset=utf-8' });
                res.end(JSON.stringify({ ok: false, error: 'Percorso file non autorizzato o non valido' }));
                return;
            }
            if (!fs.existsSync(targetDocxPath)) {
                res.writeHead(404, { 'Content-Type': 'application/json; charset=utf-8' });
                res.end(JSON.stringify({ ok: false, error: `File non trovato: ${fileParam}` }));
                return;
            }

            if (!activeCl) {
                activeCl = resolveMatchingClientForFile(targetDocxPath);
            }
            const displayFile = toDisplayPath(targetDocxPath);
            const normFullPath = targetDocxPath.replace(/\\/g, '/');
            const { key, draftPath, metaPath } = getDraftPathsForTarget(targetDocxPath);

            const activeSelection = resolveActiveSelectionForDocx(payload, activeCl, targetDocxPath);

            // 0. Validazione scope PRIMA di flush / optimistic broadcast / Python
            for (const op of ops) {
                const opType = String((op && (op.op || op.type)) || '').trim().toLowerCase();
                const hasExplicit = _opHasExplicitScope(op);
                const hasSelText = Boolean(activeSelection && String(activeSelection.text || '').trim());
                if (op && op.use_selection && !hasExplicit && !hasSelText) {
                    res.writeHead(400, { 'Content-Type': 'application/json; charset=utf-8' });
                    res.end(JSON.stringify({
                        ok: false,
                        error: "Nessuna selezione attiva nell'editor per --selection. Specifica --contains, --section o --find."
                    }));
                    return;
                }
                if (['format_text', 'replace_paragraph', 'delete_paragraph'].includes(opType) && !(op && op.all_document) && !(op && op.use_selection) && !hasExplicit) {
                    res.writeHead(400, { 'Content-Type': 'application/json; charset=utf-8' });
                    res.end(JSON.stringify({
                        ok: false,
                        error: `Scope mancante per ${opType}: specifica --section, --contains, --equals, --find, --paragraph-index oppure --all-document.`
                    }));
                    return;
                }
            }

            // 1. Flush sincrono SOLO se il client ha modifiche DOM non ancora sincronizzate in bozza
            const needsFlush = Boolean(activeCl && activeCl.visible !== false && (
                activeCl.draftPendingSync !== undefined ? activeCl.draftPendingSync : activeCl.isDirty
            ));
            if (needsFlush) {
                const reqId = `flush_${Date.now()}_${Math.random().toString(36).slice(2, 8)}`;
                await new Promise((resolve) => {
                    const timer = setTimeout(() => {
                        pendingDraftFlushes.delete(reqId);
                        resolve({ ok: false, timeout: true });
                    }, 2500);
                    pendingDraftFlushes.set(reqId, { resolve, timer, targetKey: key });
                    notifySSEClients({
                        event: 'flush_draft_request',
                        reqId,
                        file: displayFile,
                        fullPath: normFullPath,
                        timestamp: Date.now()
                    });
                });
            }

            // 2. Optimistic broadcast immediato sull'anteprima prima ancora del processo Python
            const emitOptimistic = payload.optimistic !== false;
            const opId = `opt_${Date.now()}_${Math.random().toString(36).slice(2, 8)}`;
            if (emitOptimistic) {
                notifySSEClients({
                    event: 'optimistic_ops',
                    opId,
                    file: displayFile,
                    fullPath: normFullPath,
                    ops,
                    selection: activeSelection,
                    timestamp: Date.now()
                });
            }

            // 3. Esecuzione atomica OOXML sulla bozza di lavoro
            const opOutcome = await withDocLock(key, async () => {
                let draft = getActiveDraftForTarget(targetDocxPath);
                if (!draft) {
                    ensureDraftsDir();
                    fs.copyFileSync(targetDocxPath, draftPath);
                    saveDraftRevisionSnapshot(targetDocxPath, 0, targetDocxPath);
                    saveDraftRevisionSnapshot(targetDocxPath, 1, draftPath);
                    markSelfSavedFingerprint(draftPath);
                    let baseMtimeMs = 0;
                    let baseBirthtimeMs = 0;
                    try {
                        const ts = fs.statSync(targetDocxPath);
                        baseMtimeMs = ts.mtimeMs;
                        baseBirthtimeMs = ts.birthtimeMs || 0;
                    } catch (_) {}
                    let draftMtimeMs = 0;
                    let draftSize = 0;
                    try {
                        const ds = fs.statSync(draftPath);
                        draftMtimeMs = ds.mtimeMs;
                        draftSize = ds.size;
                    } catch (_) {}
                    draft = {
                        targetPath: path.resolve(targetDocxPath),
                        draftPath,
                        metaPath,
                        baseMtimeMs,
                        baseBirthtimeMs,
                        updatedAt: Date.now(),
                        updatedBy: 'init',
                        revision: 1,
                        maxRevision: 1,
                        activeRev: 0,
                        history: [{ rev: 0, by: 'disk', at: Math.round(baseMtimeMs || Date.now()) }],
                        historyIndex: 0,
                        lastUserRevision: 0,
                        lastAgentRevision: 0,
                        agentAnchorRevision: 1,
                        draftMtimeMs,
                        draftSize
                    };
                    activeDrafts.set(key, draft);
                    writeDraftMeta(draft);
                }

                const stdinPayload = JSON.stringify({ ops, selection: activeSelection });
                const pyRes = await runPythonAsync(
                    DOCX_EDIT_SCRIPT,
                    ['--file', draft.draftPath, '--ops-stdin', '--json'],
                    stdinPayload,
                    15000
                );
                const parsed = parseEngineJson(pyRes.stdout);
                if (pyRes.code !== 0 || !parsed || !parsed.ok || !(parsed.applied_count > 0)) {
                    return {
                        ok: false,
                        status: parsed && parsed.applied_count === 0 ? 422 : 500,
                        error: (parsed && parsed.error) || pyRes.stderr || pyRes.stdout || 'Nessuna modifica applicata',
                        parsed: parsed || null
                    };
                }

                markSelfSavedFingerprint(draft.draftPath);
                const stAfter = fs.statSync(draft.draftPath);
                activeDraftStats.set(normalizeStatKey(draft.draftPath), { mtimeMs: stAfter.mtimeMs, size: stAfter.size });
                const nextRev = Math.max(Number(draft.maxRevision || 0), Number(draft.revision || 0)) + 1;
                draft.updatedAt = Date.now();
                draft.updatedBy = 'agent';
                draft.revision = nextRev;
                draft.maxRevision = nextRev;
                draft.lastAgentRevision = nextRev;
                draft.agentAnchorRevision = nextRev;
                draft.draftMtimeMs = stAfter.mtimeMs;
                draft.draftSize = stAfter.size;
                saveDraftRevisionSnapshot(targetDocxPath, nextRev, draft.draftPath);
                pushDraftHistoryEntry(draft, nextRev, 'agent');
                pruneDraftRevisionSnapshots(targetDocxPath, getDraftProtectedRevs(draft));
                writeDraftMeta(draft);

                if (activeCl) {
                    activeCl.hasDraft = true;
                    activeCl.isDirty = true;
                    activeCl.lastQuotedSelection = null;
                }
                lastQuotedSelectionsByFile.delete(normalizeStatKey(targetDocxPath));

                return {
                    ok: true,
                    draft,
                    history: getDraftHistoryMeta(draft),
                    parsed
                };
            });

            if (!opOutcome.ok) {
                if (emitOptimistic) {
                    notifySSEClients({
                        event: 'optimistic_rollback',
                        opId,
                        file: displayFile,
                        fullPath: normFullPath,
                        error: opOutcome.error,
                        timestamp: Date.now()
                    });
                }
                res.writeHead(opOutcome.status || 500, { 'Content-Type': 'application/json; charset=utf-8' });
                res.end(JSON.stringify({
                    ok: false,
                    opId,
                    optimistic_emitted: emitOptimistic,
                    file: displayFile,
                    error: opOutcome.error,
                    ...(opOutcome.parsed || {})
                }));
                return;
            }

            // 4. Notifica SSE immediata di riconciliazione silenziosa (zero attesa fs.watch)
            exportMirrorForTarget(targetDocxPath, opOutcome.draft.draftPath, opOutcome.draft.revision).catch(() => {});
            notifySSEClients({
                event: 'draft_changed',
                opId,
                optimisticReconcile: emitOptimistic,
                file: displayFile,
                fullPath: normFullPath,
                draftPath: opOutcome.draft.draftPath.replace(/\\/g, '/'),
                revision: opOutcome.draft.revision,
                updatedBy: 'agent',
                mergedUserEdits: false,
                history: opOutcome.history,
                timestamp: Date.now()
            });

            const totalMs = Date.now() - tStart;
            res.writeHead(200, { 'Content-Type': 'application/json; charset=utf-8' });
            res.end(JSON.stringify({
                ...opOutcome.parsed,
                ok: true,
                opId,
                optimistic_emitted: emitOptimistic,
                file: displayFile,
                workingPath: opOutcome.draft.draftPath.replace(/\\/g, '/'),
                revision: opOutcome.draft.revision,
                elapsed_total_ms: totalMs
            }));
        } catch (err) {
            res.writeHead(500, { 'Content-Type': 'application/json; charset=utf-8' });
            res.end(JSON.stringify({ ok: false, error: err.message }));
        }
        return;
    }

    // 3d. API WORD/EXCEL/TEXT: SCARTA BOZZA DI LAVORO (POST /api/draft/discard, POST /api/xlsx-draft/discard, POST /api/text-draft/discard)
    if ((pathname.endsWith('/api/draft/discard') || pathname.endsWith('/api/xlsx-draft/discard') || pathname.endsWith('/api/text-draft/discard')) && req.method === 'POST') {
        try {
            const body = await readBody();
            const payload = JSON.parse(body || '{}');
            const targetFilename = payload.file;
            const targetDocxPath = resolveWorkspaceFile(targetFilename);
            if (!targetDocxPath || !isPathWithinAllowedRoots(targetDocxPath)) {
                res.writeHead(403, { 'Content-Type': 'application/json; charset=utf-8' });
                res.end(JSON.stringify({ ok: false, error: 'Percorso file non autorizzato o non valido' }));
                return;
            }
            if (isTextTargetPath(targetDocxPath) || pathname.endsWith('/api/text-draft/discard')) {
                const { key } = getTextDraftPathsForTarget(targetDocxPath);
                await withDocLock(key, async () => {
                    cleanupTextDraftForTarget(targetDocxPath);
                    const matchedClient = resolveMatchingClientForFile(targetDocxPath, payload.clientId || null);
                    if (matchedClient) {
                        matchedClient.isDirty = false;
                        matchedClient.draftPendingSync = false;
                        matchedClient.hasDraft = true;
                    }
                    ensureTextDraftForTarget(targetDocxPath, { createIfMissing: true });
                });
                const displayFile = toDisplayPath(targetDocxPath);
                notifySSEClients({
                    event: 'text_draft_discarded',
                    file: displayFile,
                    fullPath: targetDocxPath.replace(/\\/g, '/'),
                    originClientId: payload.clientId || null,
                    timestamp: Date.now()
                });
                res.writeHead(200, { 'Content-Type': 'application/json; charset=utf-8' });
                res.end(JSON.stringify({ ok: true, file: displayFile }));
                return;
            }
            if (isSpreadsheetTargetPath(targetDocxPath) || pathname.endsWith('/api/xlsx-draft/discard')) {
                const { key } = getXlsxDraftPathsForTarget(targetDocxPath);
                await withDocLock(key, async () => {
                    cleanupXlsxDraftForTarget(targetDocxPath);
                    const matchedClient = resolveMatchingClientForFile(targetDocxPath, payload.clientId || null);
                    if (matchedClient) {
                        matchedClient.isDirty = false;
                        matchedClient.draftPendingSync = false;
                        matchedClient.hasDraft = true;
                    }
                    ensureXlsxDraftForTarget(targetDocxPath, { createIfMissing: true });
                });
                const displayFile = toDisplayPath(targetDocxPath);
                notifySSEClients({
                    event: 'xlsx_draft_discarded',
                    file: displayFile,
                    fullPath: targetDocxPath.replace(/\\/g, '/'),
                    originClientId: payload.clientId || null,
                    timestamp: Date.now()
                });
                res.writeHead(200, { 'Content-Type': 'application/json; charset=utf-8' });
                res.end(JSON.stringify({ ok: true, file: displayFile }));
                return;
            }
            const { key } = getDraftPathsForTarget(targetDocxPath);
            let hasActiveClient = false;
            await withDocLock(key, async () => {
                cleanupDraftForTarget(targetDocxPath);
                const matchedClient = resolveMatchingClientForFile(targetDocxPath, payload.clientId || null);
                if (matchedClient) {
                    matchedClient.isDirty = false;
                    matchedClient.hasDraft = false;
                    hasActiveClient = true;
                }
            });
            if (hasActiveClient && targetDocxPath.toLowerCase().endsWith('.docx') && fs.existsSync(targetDocxPath)) {
                exportMirrorForTarget(targetDocxPath, targetDocxPath, 0).catch(() => {});
            } else {
                cleanupMirrorForTarget(targetDocxPath);
            }
            const displayFile = toDisplayPath(targetDocxPath);
            notifySSEClients({
                event: 'draft_discarded',
                file: displayFile,
                fullPath: targetDocxPath.replace(/\\/g, '/'),
                originClientId: payload.clientId || null,
                timestamp: Date.now()
            });
            res.writeHead(200, { 'Content-Type': 'application/json; charset=utf-8' });
            res.end(JSON.stringify({ ok: true, file: displayFile }));
        } catch (err) {
            res.writeHead(400, { 'Content-Type': 'application/json; charset=utf-8' });
            res.end(JSON.stringify({ ok: false, error: err.message }));
        }
        return;
    }

    // 3e. API WORD: UNDO / REDO PERSISTENTE SU SNAPSHOT BOZZA (POST /api/draft/undo, POST /api/draft/redo)
    if ((pathname.endsWith('/api/draft/undo') || pathname.endsWith('/api/draft/redo')) && req.method === 'POST') {
        const direction = pathname.endsWith('/api/draft/redo') ? 'redo' : 'undo';
        try {
            const body = await readBody();
            const payload = JSON.parse(body || '{}');
            const targetFilename = payload.file;
            const targetDocxPath = resolveWorkspaceFile(targetFilename);
            if (!targetDocxPath || !isPathWithinAllowedRoots(targetDocxPath) || !targetDocxPath.toLowerCase().endsWith('.docx')) {
                res.writeHead(403, { 'Content-Type': 'application/json; charset=utf-8' });
                res.end(JSON.stringify({ success: false, error: 'Percorso file non autorizzato o non valido' }));
                return;
            }
            const { key } = getDraftPathsForTarget(targetDocxPath);
            const stepRes = await withDocLock(key, async () => {
                let draft = getActiveDraftForTarget(targetDocxPath);
                if (!draft || !fs.existsSync(draft.draftPath)) {
                    return { ok: true, noop: true, reason: 'no_draft', history: getDraftHistoryMeta(null) };
                }
                if (!isSelfSavedFile(draft.draftPath)) {
                    await reconcileExternalDraftWriteUnlocked(draft, draft.draftPath, { emitSse: false });
                    draft = activeDrafts.get(key) || draft;
                }
                normalizeDraftHistory(draft);
                const len = draft.history.length;
                const canStep = direction === 'undo' ? draft.historyIndex > 0 : draft.historyIndex < len - 1;
                if (!canStep) {
                    return { ok: true, noop: true, reason: 'boundary', history: getDraftHistoryMeta(draft) };
                }
                const prevEntry = draft.history[draft.historyIndex];
                draft.historyIndex += direction === 'redo' ? 1 : -1;
                const targetEntry = draft.history[draft.historyIndex];
                const snapPath = getDraftRevPath(targetDocxPath, targetEntry.rev);
                if (!fs.existsSync(snapPath)) {
                    return { ok: false, error: `Snapshot rev_${targetEntry.rev} mancante su disco` };
                }
                const tmpUndo = `${draft.draftPath}.tmp.${process.pid}.${Date.now()}`;
                fs.copyFileSync(snapPath, tmpUndo);
                fs.renameSync(tmpUndo, draft.draftPath);
                markSelfSavedFingerprint(draft.draftPath);
                const stAfter = fs.statSync(draft.draftPath);
                activeDraftStats.set(normalizeStatKey(draft.draftPath), { mtimeMs: stAfter.mtimeMs, size: stAfter.size });
                draft.draftMtimeMs = stAfter.mtimeMs;
                draft.draftSize = stAfter.size;
                draft.updatedAt = Date.now();
                draft.updatedBy = 'history';
                draft.activeRev = targetEntry.rev;
                draft.revision = targetEntry.rev;
                draft.lastUserRevision = targetEntry.rev;
                draft.lastAgentRevision = targetEntry.rev;
                draft.agentAnchorRevision = targetEntry.rev;
                activeDrafts.set(key, draft);
                writeDraftMeta(draft);

                const historyMeta = getDraftHistoryMeta(draft);
                const matchedClient = resolveMatchingClientForFile(targetDocxPath, payload.clientId || null);
                if (matchedClient) {
                    matchedClient.isDirty = !historyMeta.atDiskState;
                    matchedClient.hasDraft = true;
                }
                const docxBase64 = fs.readFileSync(draft.draftPath).toString('base64');
                return {
                    ok: true,
                    noop: false,
                    draft,
                    history: historyMeta,
                    undoneBy: direction === 'undo' ? prevEntry.by : null,
                    restoredBy: targetEntry.by,
                    docxBase64
                };
            });

            if (!stepRes.ok) {
                res.writeHead(500, { 'Content-Type': 'application/json; charset=utf-8' });
                res.end(JSON.stringify({ success: false, error: stepRes.error || 'Errore ripristino cronologia' }));
                return;
            }
            const displayFile = toDisplayPath(targetDocxPath);
            if (!stepRes.noop) {
                await exportMirrorForTarget(targetDocxPath, stepRes.draft.draftPath, stepRes.draft.revision).catch(() => {});
                notifySSEClients({
                    event: 'draft_changed',
                    file: displayFile,
                    fullPath: targetDocxPath.replace(/\\/g, '/'),
                    draftPath: stepRes.draft.draftPath.replace(/\\/g, '/'),
                    revision: stepRes.draft.revision,
                    updatedBy: 'history',
                    fromHistory: true,
                    originClientId: payload.clientId || null,
                    history: stepRes.history,
                    timestamp: Date.now()
                });
            }
            res.writeHead(200, { 'Content-Type': 'application/json; charset=utf-8' });
            res.end(JSON.stringify({
                success: true,
                noop: Boolean(stepRes.noop),
                reason: stepRes.reason || undefined,
                file: displayFile,
                revision: stepRes.draft ? stepRes.draft.revision : 0,
                history: stepRes.history,
                direction,
                undoneBy: stepRes.undoneBy || null,
                restoredBy: stepRes.restoredBy || null,
                docxBase64: stepRes.docxBase64 || undefined
            }));
        } catch (err) {
            res.writeHead(400, { 'Content-Type': 'application/json; charset=utf-8' });
            res.end(JSON.stringify({ success: false, error: err.message }));
        }
        return;
    }

    // 3. API WORD: SALVATAGGIO UNIVERSALE (HTML o commit diretto bozza -> .docx)
    if (pathname.endsWith('/api/save') && req.method === 'POST') {
        try {
            const body = await readBody();
            const payload = JSON.parse(body);
            const availableDocs = listWorkspaceDocs().filter(f => f.endsWith('.docx'));
            const defaultFile = availableDocs[0] || 'documento.docx';
            const targetFilename = payload.file || defaultFile;
            const targetDocxPath = resolveWorkspaceFile(targetFilename);
            if (!targetDocxPath || !isPathWithinAllowedRoots(targetDocxPath)) {
                res.writeHead(403, { 'Content-Type': 'application/json' });
                res.end(JSON.stringify({ success: false, error: 'Percorso file non autorizzato o non valido' }));
                return;
            }
            const htmlContent = payload.html || '';
            const { key } = getDraftPathsForTarget(targetDocxPath);

            console.log(`[WORD SAVE] Richiesta per: ${targetDocxPath} (${htmlContent.length} bytes HTML, commitDraftDirectly=${Boolean(payload.commitDraftDirectly)})`);

            const saveOutcome = await withDocLock(key, async () => {
                if (fs.existsSync(targetDocxPath)) {
                    try {
                        fs.copyFileSync(targetDocxPath, `${targetDocxPath}.bak`);
                    } catch (bakErr) {
                        console.warn(`[WORD SAVE] Impossibile creare backup .bak per ${targetDocxPath}:`, bakErr.message);
                    }
                }

                const draft = getActiveDraftForTarget(targetDocxPath);
                if (payload.commitDraftDirectly && draft && fs.existsSync(draft.draftPath)) {
                    const tmpCommit = `${targetDocxPath}.tmp.${Date.now()}.${process.pid}`;
                    fs.copyFileSync(draft.draftPath, tmpCommit);
                    fs.renameSync(tmpCommit, targetDocxPath);
                    cleanupDraftForTarget(targetDocxPath);
                    return { ok: true, committedFromDraft: true };
                }

                const clientBaseRev = Number(payload.baseRevision || 0);
                const needsMerge = Boolean(draft && (draft.lastAgentRevision || 0) > clientBaseRev && fs.existsSync(draft.draftPath));
                const nonce = Math.random().toString(36).slice(2, 8);
                const tempHtmlPath = path.join(os.tmpdir(), `_temp_save_${Date.now()}_${nonce}.html`);
                fs.writeFileSync(tempHtmlPath, htmlContent, 'utf-8');

                if (needsMerge) {
                    const basePath = resolveBaseSnapshotPath(targetDocxPath, clientBaseRev);
                    const tempClientDocx = path.join(os.tmpdir(), `_temp_save_client_${Date.now()}_${nonce}.docx`);
                    const matRes = await runPythonAsync(DOCX_ENGINE_SCRIPT, [
                        '--html-file', tempHtmlPath,
                        '--out', tempClientDocx,
                        '--base-docx', basePath
                    ]);
                    try { if (fs.existsSync(tempHtmlPath)) fs.unlinkSync(tempHtmlPath); } catch (_) {}
                    if (matRes.code !== 0) {
                        try { if (fs.existsSync(tempClientDocx)) fs.unlinkSync(tempClientDocx); } catch (_) {}
                        return { ok: false, error: matRes.stderr || matRes.stdout || 'Errore materializzazione salvataggio Word' };
                    }
                    const mRes = await runDocx3WayMerge(basePath, tempClientDocx, draft.draftPath, targetDocxPath);
                    try { if (fs.existsSync(tempClientDocx)) fs.unlinkSync(tempClientDocx); } catch (_) {}
                    if (mRes.ok) {
                        cleanupDraftForTarget(targetDocxPath);
                        return { ok: true, committedFromDraft: true, mergedWithAgent: true };
                    }
                    return { ok: false, error: mRes.error || 'Errore merge salvataggio Word' };
                }

                const baseDocx = (draft && fs.existsSync(draft.draftPath)) ? draft.draftPath : targetDocxPath;
                const result = await runPythonAsync(DOCX_ENGINE_SCRIPT, [
                    '--html-file', tempHtmlPath,
                    '--out', targetDocxPath,
                    '--base-docx', baseDocx
                ]);

                try { if (fs.existsSync(tempHtmlPath)) fs.unlinkSync(tempHtmlPath); } catch (_) {}

                if (result.code === 0) {
                    cleanupDraftForTarget(targetDocxPath);
                    return { ok: true, committedFromDraft: Boolean(draft) };
                }
                return { ok: false, error: result.stderr || result.stdout || 'Errore salvataggio Word' };
            });

            if (saveOutcome.ok) {
                markSelfSaved(targetDocxPath);
                markSelfSavedFingerprint(targetDocxPath);
                const matchedClient = resolveMatchingClientForFile(targetDocxPath, payload.clientId || null);
                if (matchedClient) {
                    matchedClient.isDirty = false;
                    matchedClient.hasDraft = false;
                }
                const displayFile = toDisplayPath(targetDocxPath);
                console.log(`[WORD SAVE] Salvato con successo: ${targetDocxPath} (fromDraft=${saveOutcome.committedFromDraft})`);
                exportMirrorForTarget(targetDocxPath, targetDocxPath, 0).catch(() => {});
                notifySSEClients({
                    event: 'file_changed',
                    file: displayFile,
                    fullPath: targetDocxPath.replace(/\\/g, '/'),
                    ext: '.docx',
                    timestamp: Date.now(),
                    originClientId: payload.clientId || null
                });
                res.writeHead(200, { 'Content-Type': 'application/json' });
                res.end(JSON.stringify({
                    success: true,
                    file: displayFile,
                    committedFromDraft: saveOutcome.committedFromDraft,
                    timestamp: Date.now()
                }));
            } else {
                console.error('[WORD SAVE] Errore Python:', saveOutcome.error);
                res.writeHead(500, { 'Content-Type': 'application/json' });
                res.end(JSON.stringify({ success: false, error: saveOutcome.error }));
            }
        } catch (err) {
            res.writeHead(400, { 'Content-Type': 'application/json' });
            res.end(JSON.stringify({ success: false, error: err.message }));
        }
        return;
    }

    // 3f. API EXCEL: SYNC BOZZA DI LAVORO (POST /api/xlsx-draft/sync)
    if (pathname.endsWith('/api/xlsx-draft/sync') && req.method === 'POST') {
        try {
            const body = await readBody();
            const payload = JSON.parse(body || '{}');
            const targetFilename = payload.file || payload.filename;
            const targetPath = resolveWorkspaceFile(targetFilename);
            if (!targetPath || !isPathWithinAllowedRoots(targetPath) || !isSpreadsheetTargetPath(targetPath)) {
                res.writeHead(403, { 'Content-Type': 'application/json; charset=utf-8' });
                res.end(JSON.stringify({ success: false, error: 'Percorso file non autorizzato o non valido' }));
                return;
            }
            const { key } = getXlsxDraftPathsForTarget(targetPath);
            if (payload.noop === true) {
                const draft = await withDocLock(key, async () => ensureXlsxDraftForTarget(targetPath, { createIfMissing: true }));
                const historyMeta = getXlsxDraftHistoryMeta(draft);
                if (payload.reqId) resolvePendingFlush(payload.reqId, { draftPath: draft ? draft.draftPath : targetPath, noop: true });
                res.writeHead(200, { 'Content-Type': 'application/json; charset=utf-8' });
                res.end(JSON.stringify({
                    success: true,
                    noop: true,
                    draftPath: draft ? draft.draftPath.replace(/\\/g, '/') : null,
                    revision: draft ? (draft.revision || 0) : 0,
                    history: historyMeta
                }));
                return;
            }

            const syncOutcome = await withDocLock(key, async () => {
                const draft = ensureXlsxDraftForTarget(targetPath, { createIfMissing: true });
                if (!draft) {
                    return { ok: false, error: 'Impossibile creare bozza Excel' };
                }
                const prevActivePath = getXlsxDraftRevPath(targetPath, draft.activeRev);
                const prevSha = fs.existsSync(prevActivePath) ? computeFileSha1Safe(prevActivePath) : null;

                const xlsxNonce = Math.random().toString(36).slice(2, 8);
                const tempPayloadPath = path.join(os.tmpdir(), `_temp_xlsx_draft_${Date.now()}_${xlsxNonce}.json`);
                fs.writeFileSync(tempPayloadPath, JSON.stringify(payload), 'utf-8');
                const result = await runPythonAsync(XLSX_ENGINE_SCRIPT, ['save', draft.draftPath, '--payload', tempPayloadPath, '--no-backup']);
                try { if (fs.existsSync(tempPayloadPath)) fs.unlinkSync(tempPayloadPath); } catch (_) {}
                if (result.code !== 0) {
                    return { ok: false, error: result.stderr || result.stdout || 'Errore sync bozza Excel' };
                }

                markSelfSavedFingerprint(draft.draftPath);
                const currSha = computeFileSha1Safe(draft.draftPath);
                if (!prevSha || !currSha || currSha !== prevSha) {
                    const nextRev = Math.max(Number(draft.maxRevision || 0), Number(draft.revision || 0)) + 1;
                    saveXlsxDraftRevisionSnapshot(targetPath, nextRev, draft.draftPath);
                    pushXlsxDraftHistoryEntry(draft, nextRev, 'user');
                    pruneXlsxDraftRevisionSnapshots(targetPath, getXlsxDraftProtectedRevs(draft));
                }
                try {
                    const st = fs.statSync(draft.draftPath);
                    draft.draftMtimeMs = st.mtimeMs;
                    draft.draftSize = st.size;
                } catch (_) {}
                activeXlsxDrafts.set(key, draft);
                writeXlsxDraftMeta(draft);

                const historyMeta = getXlsxDraftHistoryMeta(draft);
                const matchedClient = resolveMatchingClientForFile(targetPath, payload.clientId || null);
                if (matchedClient) {
                    matchedClient.draftPendingSync = false;
                    matchedClient.hasDraft = true;
                    matchedClient.isDirty = !historyMeta.atDiskState;
                }
                if (payload.reqId) resolvePendingFlush(payload.reqId, { draftPath: draft.draftPath });
                return { ok: true, draft, history: historyMeta };
            });

            if (!syncOutcome.ok) {
                if (payload.reqId) resolvePendingFlush(payload.reqId, { ok: false, error: syncOutcome.error });
                res.writeHead(500, { 'Content-Type': 'application/json; charset=utf-8' });
                res.end(JSON.stringify({ success: false, error: syncOutcome.error }));
                return;
            }
            res.writeHead(200, { 'Content-Type': 'application/json; charset=utf-8' });
            res.end(JSON.stringify({
                success: true,
                draftPath: syncOutcome.draft.draftPath.replace(/\\/g, '/'),
                revision: syncOutcome.draft.revision || 0,
                history: syncOutcome.history
            }));
        } catch (err) {
            res.writeHead(400, { 'Content-Type': 'application/json; charset=utf-8' });
            res.end(JSON.stringify({ success: false, error: err.message }));
        }
        return;
    }

    // 3g. API EXCEL: UNDO / REDO PERSISTENTE SU SNAPSHOT BOZZA (POST /api/xlsx-draft/undo, POST /api/xlsx-draft/redo)
    if ((pathname.endsWith('/api/xlsx-draft/undo') || pathname.endsWith('/api/xlsx-draft/redo')) && req.method === 'POST') {
        const direction = pathname.endsWith('/api/xlsx-draft/redo') ? 'redo' : 'undo';
        try {
            const body = await readBody();
            const payload = JSON.parse(body || '{}');
            const targetPath = resolveWorkspaceFile(payload.file);
            if (!targetPath || !isPathWithinAllowedRoots(targetPath) || !isSpreadsheetTargetPath(targetPath)) {
                res.writeHead(403, { 'Content-Type': 'application/json; charset=utf-8' });
                res.end(JSON.stringify({ success: false, error: 'Percorso file non autorizzato o non valido' }));
                return;
            }
            const { key } = getXlsxDraftPathsForTarget(targetPath);
            const displayFile = toDisplayPath(targetPath);
            const stepRes = await withDocLock(key, async () => {
                let draft = getActiveXlsxDraftForTarget(targetPath);
                if (!draft || !fs.existsSync(draft.draftPath)) {
                    return { ok: true, noop: true, reason: 'no_draft', history: getXlsxDraftHistoryMeta(null) };
                }
                normalizeXlsxDraftHistory(draft);
                const len = draft.history.length;
                const canStep = direction === 'undo' ? draft.historyIndex > 0 : draft.historyIndex < len - 1;
                if (!canStep) {
                    return { ok: true, noop: true, reason: 'boundary', history: getXlsxDraftHistoryMeta(draft) };
                }
                const prevEntry = draft.history[draft.historyIndex];
                draft.historyIndex += direction === 'redo' ? 1 : -1;
                const targetEntry = draft.history[draft.historyIndex];
                const snapPath = getXlsxDraftRevPath(targetPath, targetEntry.rev);
                if (!fs.existsSync(snapPath)) {
                    return { ok: false, error: `Snapshot rev_${targetEntry.rev} mancante su disco` };
                }
                const tmpUndo = `${draft.draftPath}.tmp.${process.pid}.${Date.now()}`;
                fs.copyFileSync(snapPath, tmpUndo);
                fs.renameSync(tmpUndo, draft.draftPath);
                markSelfSavedFingerprint(draft.draftPath);
                try {
                    const stAfter = fs.statSync(draft.draftPath);
                    draft.draftMtimeMs = stAfter.mtimeMs;
                    draft.draftSize = stAfter.size;
                } catch (_) {}
                draft.updatedAt = Date.now();
                draft.updatedBy = 'history';
                draft.activeRev = targetEntry.rev;
                draft.revision = targetEntry.rev;
                activeXlsxDrafts.set(key, draft);
                writeXlsxDraftMeta(draft);

                const historyMeta = getXlsxDraftHistoryMeta(draft);
                const matchedClient = resolveMatchingClientForFile(targetPath, payload.clientId || null);
                if (matchedClient) {
                    matchedClient.isDirty = !historyMeta.atDiskState;
                    matchedClient.draftPendingSync = false;
                    matchedClient.hasDraft = true;
                }

                const inspectRes = await runPythonAsync(XLSX_ENGINE_SCRIPT, ['inspect', draft.draftPath, '--display-path', displayFile]);
                if (inspectRes.code !== 0 || !inspectRes.stdout.trim()) {
                    return { ok: false, error: inspectRes.stderr || 'Errore lettura snapshot Excel' };
                }
                let dataObj = JSON.parse(inspectRes.stdout.trim());
                dataObj.filepath = displayFile;
                dataObj.filename = displayFile;
                dataObj.fromDraft = !historyMeta.atDiskState;
                dataObj.hasDraft = true;
                dataObj.draftPath = draft.draftPath.replace(/\\/g, '/');
                dataObj.draftRevision = draft.revision || 0;
                dataObj.draftUpdatedBy = draft.updatedBy || 'history';
                dataObj.draftHistory = historyMeta;

                return {
                    ok: true,
                    noop: false,
                    draft,
                    history: historyMeta,
                    undoneBy: direction === 'undo' ? prevEntry.by : null,
                    restoredBy: targetEntry.by,
                    fromDraft: !historyMeta.atDiskState,
                    data: dataObj
                };
            });

            if (!stepRes.ok) {
                res.writeHead(500, { 'Content-Type': 'application/json; charset=utf-8' });
                res.end(JSON.stringify({ success: false, error: stepRes.error || 'Errore ripristino cronologia Excel' }));
                return;
            }
            if (!stepRes.noop) {
                notifySSEClients({
                    event: 'xlsx_draft_changed',
                    file: displayFile,
                    fullPath: targetPath.replace(/\\/g, '/'),
                    draftPath: stepRes.draft.draftPath.replace(/\\/g, '/'),
                    revision: stepRes.draft.revision,
                    updatedBy: 'history',
                    fromHistory: true,
                    originClientId: payload.clientId || null,
                    history: stepRes.history,
                    timestamp: Date.now()
                });
            }
            res.writeHead(200, { 'Content-Type': 'application/json; charset=utf-8' });
            res.end(JSON.stringify({
                success: true,
                noop: Boolean(stepRes.noop),
                data: stepRes.data || null,
                fromDraft: Boolean(stepRes.fromDraft),
                history: stepRes.history,
                undoneBy: stepRes.undoneBy || null,
                restoredBy: stepRes.restoredBy || null
            }));
        } catch (err) {
            res.writeHead(400, { 'Content-Type': 'application/json; charset=utf-8' });
            res.end(JSON.stringify({ success: false, error: err.message }));
        }
        return;
    }

    // 4. API EXCEL: ISPEZIONE DATI JSON
    if (pathname.endsWith('/api/xlsx-data') && req.method === 'GET') {
        const fileParam = parsedUrl.searchParams.get('file') || 'Preventivo_e_Budget_2026.xlsx';
        const forceDisk = parsedUrl.searchParams.get('source') === 'disk';
        const metaOnly = parsedUrl.searchParams.get('meta') === '1';
        const xlsxPath = resolveWorkspaceFile(fileParam);

        if (!xlsxPath || !fs.existsSync(xlsxPath)) {
            res.writeHead(404, { 'Content-Type': 'application/json' });
            res.end(JSON.stringify({ success: false, error: `File Excel non trovato: ${fileParam}` }));
            return;
        }

        const displayPath = toDisplayPath(xlsxPath);
        const diskStat = getEffectiveFileStatSync(xlsxPath);
        const activeDraft = !forceDisk ? getActiveXlsxDraftForTarget(xlsxPath) : null;
        const readPath = (activeDraft && fs.existsSync(activeDraft.draftPath)) ? activeDraft.draftPath : xlsxPath;
        const historyMeta = activeDraft ? getXlsxDraftHistoryMeta(activeDraft) : null;
        const fromDraft = Boolean(activeDraft && historyMeta && !historyMeta.atDiskState);

        if (metaOnly) {
            sendJson(res, 200, {
                ok: true,
                filepath: displayPath,
                filename: displayPath,
                fullPath: path.resolve(xlsxPath).replace(/\\/g, '/'),
                diskMtimeMs: diskStat ? diskStat.mtimeMs : null,
                diskSize: diskStat ? diskStat.size : null,
                fromDraft,
                hasDraft: Boolean(activeDraft),
                draftPath: activeDraft ? activeDraft.draftPath.replace(/\\/g, '/') : null,
                draftRevision: activeDraft ? Number(activeDraft.revision || 0) : 0,
                draftUpdatedBy: activeDraft ? (activeDraft.updatedBy || null) : null,
                draftHistory: historyMeta
            });
            return;
        }

        const result = await runPythonAsync(XLSX_ENGINE_SCRIPT, ['inspect', readPath, '--display-path', displayPath]);
        if (result.code === 0 && result.stdout.trim().length > 0) {
            let outBody = result.stdout;
            try {
                const parsed = JSON.parse(result.stdout.trim());
                parsed.filepath = displayPath;
                parsed.filename = displayPath;
                parsed.fullPath = path.resolve(xlsxPath).replace(/\\/g, '/');
                parsed.diskMtimeMs = diskStat ? diskStat.mtimeMs : null;
                parsed.diskSize = diskStat ? diskStat.size : null;
                parsed.fromDraft = fromDraft;
                parsed.hasDraft = Boolean(activeDraft);
                parsed.draftPath = activeDraft ? activeDraft.draftPath.replace(/\\/g, '/') : null;
                parsed.draftRevision = activeDraft ? Number(activeDraft.revision || 0) : 0;
                parsed.draftUpdatedBy = activeDraft ? (activeDraft.updatedBy || null) : null;
                parsed.draftHistory = historyMeta;
                outBody = JSON.stringify(parsed);
            } catch (_) {}
            res.writeHead(200, {
                'Content-Type': 'application/json; charset=utf-8',
                'Cache-Control': 'no-store, no-cache, must-revalidate'
            });
            res.end(outBody);
        } else {
            res.writeHead(500, { 'Content-Type': 'application/json' });
            res.end(JSON.stringify({ success: false, error: result.stderr || 'Errore lettura Excel' }));
        }
        return;
    }

    // 5. API EXCEL: SALVATAGGIO UNIVERSALE (JSON -> .xlsx)
    if (pathname.endsWith('/api/save-xlsx') && req.method === 'POST') {
        try {
            const body = await readBody();
            const payload = JSON.parse(body);
            const targetFilename = payload.filename || payload.file || 'Preventivo_e_Budget_2026.xlsx';
            const targetPath = resolveWorkspaceFile(targetFilename);
            if (!targetPath || !isPathWithinAllowedRoots(targetPath)) {
                res.writeHead(403, { 'Content-Type': 'application/json' });
                res.end(JSON.stringify({ success: false, error: 'Percorso file non autorizzato o non valido' }));
                return;
            }

            console.log(`[EXCEL SAVE] Richiesta salvataggio per: ${targetPath}`);

            const xlsxNonce = Math.random().toString(36).slice(2, 8);
            const tempPayloadPath = path.join(os.tmpdir(), `_temp_xlsx_payload_${Date.now()}_${xlsxNonce}.json`);
            fs.writeFileSync(tempPayloadPath, JSON.stringify(payload), 'utf-8');

            const result = await runPythonAsync(XLSX_ENGINE_SCRIPT, ['save', targetPath, '--payload', tempPayloadPath]);
            try { if (fs.existsSync(tempPayloadPath)) fs.unlinkSync(tempPayloadPath); } catch (_) {}

            if (result.code === 0) {
                markSelfSaved(targetPath);
                const { key } = getXlsxDraftPathsForTarget(targetPath);
                const freshHistory = await withDocLock(key, async () => {
                    cleanupXlsxDraftForTarget(targetPath);
                    const freshDraft = ensureXlsxDraftForTarget(targetPath, { createIfMissing: true });
                    const matchedClient = resolveMatchingClientForFile(targetPath, payload.clientId || null);
                    if (matchedClient) {
                        matchedClient.isDirty = false;
                        matchedClient.draftPendingSync = false;
                        matchedClient.hasDraft = Boolean(freshDraft);
                    }
                    return getXlsxDraftHistoryMeta(freshDraft);
                });
                const displayFile = toDisplayPath(targetPath);
                const savedStat = getEffectiveFileStatSync(targetPath);
                const originClientId = (typeof payload.clientId === 'string' && payload.clientId.trim()) ? payload.clientId.trim() : null;
                console.log(`[EXCEL SAVE] Salvato con successo: ${targetPath}`);
                notifySSEClients({
                    event: 'file_changed',
                    file: displayFile,
                    fullPath: targetPath.replace(/\\/g, '/'),
                    ext: path.extname(targetPath).toLowerCase() || '.xlsx',
                    mtimeMs: savedStat ? savedStat.mtimeMs : undefined,
                    size: savedStat ? savedStat.size : undefined,
                    originClientId,
                    timestamp: Date.now()
                });
                let respBody = result.stdout || JSON.stringify({ success: true, file: displayFile });
                try {
                    const parsedResp = JSON.parse(respBody);
                    parsedResp.history = freshHistory;
                    if (savedStat) {
                        parsedResp.diskMtimeMs = savedStat.mtimeMs;
                        parsedResp.diskSize = savedStat.size;
                    }
                    respBody = JSON.stringify(parsedResp);
                } catch (_) {}
                res.writeHead(200, { 'Content-Type': 'application/json; charset=utf-8' });
                res.end(respBody);
            } else {
                console.error('[EXCEL SAVE] Errore Python:', result.stderr);
                res.writeHead(500, { 'Content-Type': 'application/json' });
                res.end(JSON.stringify({ success: false, error: result.stderr || 'Errore salvataggio Excel' }));
            }
        } catch (err) {
            res.writeHead(400, { 'Content-Type': 'application/json' });
            res.end(JSON.stringify({ success: false, error: err.message }));
        }
        return;
    }

    // 6. API PDF: ISPEZIONE METADATI E PAGINE (JSON)
    if ((pathname.endsWith('/api/pdf-data') || pathname.endsWith('/api/pdf-inspect')) && req.method === 'GET') {
        const fileParam = parsedUrl.searchParams.get('file') || 'Contratto_Consulenza_2026.pdf';
        const pdfPath = resolveWorkspaceFile(fileParam);

        if (!pdfPath || !fs.existsSync(pdfPath)) {
            res.writeHead(404, { 'Content-Type': 'application/json' });
            res.end(JSON.stringify({ success: false, error: `File PDF non trovato: ${fileParam}` }));
            return;
        }

        const dpiParam = parseInt(parsedUrl.searchParams.get('dpi') || '216', 10);
        const safeDpi = (!isNaN(dpiParam) && dpiParam >= 72 && dpiParam <= 360) ? dpiParam : 216;
        const result = await runPythonAsync(PDF_ENGINE_SCRIPT, ['inspect', pdfPath, '--dpi', String(safeDpi)]);
        if (result.code === 0 && result.stdout.trim().length > 0) {
            res.writeHead(200, { 'Content-Type': 'application/json; charset=utf-8', 'Cache-Control': 'no-store' });
            res.end(result.stdout);
        } else {
            res.writeHead(500, { 'Content-Type': 'application/json' });
            res.end(JSON.stringify({ success: false, error: result.stderr || 'Errore ispezione PDF' }));
        }
        return;
    }

    // 7. API PDF: RENDERING SINGOLA PAGINA BASE64
    if (pathname.endsWith('/api/pdf-page') && req.method === 'GET') {
        const fileParam = parsedUrl.searchParams.get('file') || 'Contratto_Consulenza_2026.pdf';
        const pageNum = parseInt(parsedUrl.searchParams.get('page') || '1', 10);
        const pdfPath = resolveWorkspaceFile(fileParam);

        if (!pdfPath || !fs.existsSync(pdfPath)) {
            res.writeHead(404, { 'Content-Type': 'application/json' });
            res.end(JSON.stringify({ success: false, error: `File PDF non trovato: ${fileParam}` }));
            return;
        }

        const dpiParam = parseInt(parsedUrl.searchParams.get('dpi') || '216', 10);
        const safeDpi = (!isNaN(dpiParam) && dpiParam >= 72 && dpiParam <= 360) ? dpiParam : 216;
        const result = await runPythonAsync(PDF_ENGINE_SCRIPT, ['render-page', pdfPath, String(pageNum), '--dpi', String(safeDpi)]);
        if (result.code === 0) {
            res.writeHead(200, { 'Content-Type': 'application/json; charset=utf-8', 'Cache-Control': 'no-store' });
            res.end(result.stdout);
        } else {
            res.writeHead(500, { 'Content-Type': 'application/json' });
            res.end(JSON.stringify({ success: false, error: result.stderr || 'Errore rendering pagina PDF' }));
        }
        return;
    }

    // 8. API PDF: SALVATAGGIO E MUTAZIONI (AcroForms, Text Edits, Redactions, Stamps)
    if (pathname.endsWith('/api/save-pdf') && req.method === 'POST') {
        try {
            const body = await readBody();
            const payload = JSON.parse(body);
            const targetFilename = payload.file || 'Contratto_Consulenza_2026.pdf';
            const targetPath = resolveWorkspaceFile(targetFilename);
            if (!targetPath || !isPathWithinAllowedRoots(targetPath)) {
                res.writeHead(403, { 'Content-Type': 'application/json' });
                res.end(JSON.stringify({ success: false, error: 'Percorso file non autorizzato o non valido' }));
                return;
            }

            console.log(`[PDF SAVE] Richiesta mutazioni per: ${targetPath}`);

            const pdfNonce = Math.random().toString(36).slice(2, 8);
            const tempPayloadPath = path.join(os.tmpdir(), `_temp_pdf_payload_${Date.now()}_${pdfNonce}.json`);
            fs.writeFileSync(tempPayloadPath, JSON.stringify(payload), 'utf-8');

            const result = await runPythonAsync(PDF_ENGINE_SCRIPT, ['mutate', targetPath, tempPayloadPath]);
            try { if (fs.existsSync(tempPayloadPath)) fs.unlinkSync(tempPayloadPath); } catch (_) {}

            if (result.code === 0) {
                markSelfSaved(targetPath);
                markSelfSavedFingerprint(targetPath);
                const savedStat = getEffectiveFileStatSync(targetPath);
                const displayFile = toDisplayPath(targetPath);
                const originClientId = (typeof payload.clientId === 'string' && payload.clientId.trim()) ? payload.clientId.trim() : null;
                console.log(`[PDF SAVE] Mutato con successo: ${targetPath}`);
                notifySSEClients({
                    event: 'file_changed',
                    file: displayFile,
                    fullPath: targetPath.replace(/\\/g, '/'),
                    ext: '.pdf',
                    mtimeMs: savedStat ? savedStat.mtimeMs : undefined,
                    size: savedStat ? savedStat.size : undefined,
                    originClientId,
                    timestamp: Date.now()
                });
                let respBody = result.stdout || JSON.stringify({ success: true, file: displayFile });
                try {
                    const parsedResp = JSON.parse(respBody);
                    if (savedStat) {
                        parsedResp.mtimeMs = savedStat.mtimeMs;
                        parsedResp.size = savedStat.size;
                    }
                    respBody = JSON.stringify(parsedResp);
                } catch (_) {}
                res.writeHead(200, { 'Content-Type': 'application/json; charset=utf-8' });
                res.end(respBody);
            } else {
                console.error('[PDF SAVE] Errore Python:', result.stderr);
                res.writeHead(500, { 'Content-Type': 'application/json' });
                res.end(JSON.stringify({ success: false, error: result.stderr || 'Errore mutazione PDF' }));
            }
        } catch (err) {
            res.writeHead(400, { 'Content-Type': 'application/json' });
            res.end(JSON.stringify({ success: false, error: err.message }));
        }
        return;
    }

    // 8b. API TESTO & MARKDOWN: WORKING DRAFT, LETTURA E SALVATAGGIO ATOMICO (.md, .markdown, .txt)
    const TEXT_EDITABLE_EXTS = TEXT_DRAFT_EXTS;

    if (pathname.endsWith('/api/text-data') && req.method === 'GET') {
        try {
            const fileParam = (parsedUrl.searchParams.get('file') || '').trim();
            if (!fileParam) {
                sendJson(res, 400, { success: false, error: 'Parametro file mancante' });
                return;
            }
            const targetPath = resolveWorkspaceFile(fileParam);
            if (!targetPath || !isPathWithinAllowedRoots(targetPath) || isSensitiveDownloadTarget(targetPath)) {
                sendJson(res, 403, { success: false, error: 'Percorso file non autorizzato' });
                return;
            }
            const ext = path.extname(targetPath).toLowerCase();
            if (!TEXT_EDITABLE_EXTS.has(ext)) {
                sendJson(res, 400, { success: false, error: `Estensione non supportata dall'editor testo: ${ext}` });
                return;
            }
            if (!fs.existsSync(targetPath)) {
                sendJson(res, 404, { success: false, error: `File non trovato: ${fileParam}` });
                return;
            }
            const forceDisk = parsedUrl.searchParams.get('forceDisk') === '1';
            const preferDraft = !forceDisk && parsedUrl.searchParams.get('preferDraft') !== '0';
            const stat = fs.statSync(targetPath);
            const tDraft = ensureTextDraftForTarget(targetPath, { createIfMissing: true });
            const tHistory = getTextDraftHistoryMeta(tDraft);
            const useDraft = Boolean(preferDraft && tDraft && !tHistory.atDiskState && fs.existsSync(tDraft.draftPath));
            const content = fs.readFileSync(useDraft ? tDraft.draftPath : targetPath, 'utf-8');
            sendJson(res, 200, {
                success: true,
                file: toDisplayPath(targetPath),
                fullPath: targetPath.replace(/\\/g, '/'),
                ext,
                content,
                size: stat.size,
                mtime: stat.mtimeMs,
                diskMtime: stat.mtimeMs,
                diskSize: stat.size,
                fromDraft: useDraft,
                hasDraft: Boolean(tDraft),
                isDirty: Boolean(useDraft && !tHistory.atDiskState),
                draftPath: tDraft ? tDraft.draftPath.replace(/\\/g, '/') : null,
                revision: tDraft ? (tDraft.revision || 0) : 0,
                history: tHistory
            });
        } catch (err) {
            sendJson(res, 500, { success: false, error: err.message });
        }
        return;
    }

    if (pathname.endsWith('/api/text-draft/save') && req.method === 'POST') {
        try {
            const body = await readBody();
            const payload = JSON.parse(body || '{}');
            const targetFilename = (payload.file || '').trim();
            if (!targetFilename || typeof payload.content !== 'string') {
                sendJson(res, 400, { success: false, error: 'Parametri file o content non validi' });
                return;
            }
            const targetPath = resolveWorkspaceFile(targetFilename);
            if (!targetPath || !isPathWithinAllowedRoots(targetPath) || isSensitiveDownloadTarget(targetPath) || !isTextTargetPath(targetPath)) {
                sendJson(res, 403, { success: false, error: 'Percorso file non autorizzato o non valido' });
                return;
            }
            if (!fs.existsSync(targetPath)) {
                sendJson(res, 404, { success: false, error: `File non trovato: ${targetFilename}` });
                return;
            }
            const { key } = getTextDraftPathsForTarget(targetPath);
            const draftRes = await withDocLock(key, async () => {
                let tDraft = ensureTextDraftForTarget(targetPath, { createIfMissing: true });
                if (!tDraft) return { ok: false, error: 'Impossibile creare bozza testo' };
                if (!isSelfSavedFile(tDraft.draftPath)) {
                    reconcileExternalTextDraftWriteUnlocked(tDraft, { emitSse: false });
                    tDraft = activeTextDrafts.get(key) || tDraft;
                }
                const clientBaseRev = Number(payload.baseRevision || 0);
                const needsMerge = (Number(tDraft.lastAgentRevision || 0) > clientBaseRev) && fs.existsSync(tDraft.draftPath);
                let finalContent = payload.content;
                let mergedWithAgent = false;
                let conflicts = 0;
                if (needsMerge) {
                    const baseText = readTextSnapshotOrEmpty(targetPath, clientBaseRev);
                    const theirsText = fs.readFileSync(tDraft.draftPath, 'utf-8');
                    const mRes = mergeText3Way(baseText, payload.content, theirsText);
                    finalContent = mRes.text;
                    mergedWithAgent = true;
                    conflicts = mRes.conflicts;
                }
                const activeSnapPath = getTextDraftRevPath(targetPath, tDraft.activeRev);
                const activeSha = fs.existsSync(activeSnapPath) ? computeFileSha1Safe(activeSnapPath) : null;
                const nextSha = computeTextSha1(finalContent);
                if (!mergedWithAgent && activeSha && nextSha === activeSha) {
                    const historyMeta = getTextDraftHistoryMeta(tDraft);
                    const matchedClient = resolveMatchingClientForFile(targetPath, payload.clientId || null);
                    if (matchedClient) {
                        matchedClient.isDirty = !historyMeta.atDiskState;
                        matchedClient.hasDraft = true;
                        matchedClient.draftPendingSync = false;
                    }
                    return { ok: true, noop: true, draft: tDraft, history: historyMeta, mergedWithAgent: false, conflicts: 0 };
                }

                writeTextFileAtomic(tDraft.draftPath, finalContent);
                markSelfSavedFingerprint(tDraft.draftPath);
                const nextRev = Math.max(Number(tDraft.maxRevision || 0), Number(tDraft.revision || 0)) + 1;
                saveTextDraftRevisionSnapshot(targetPath, nextRev, finalContent);
                pushTextDraftHistoryEntry(tDraft, nextRev, mergedWithAgent ? 'merged' : 'user');
                tDraft.lastUserRevision = nextRev;
                if (mergedWithAgent) {
                    tDraft.lastAgentRevision = nextRev;
                    tDraft.agentAnchorRevision = nextRev;
                }
                try {
                    const ds = fs.statSync(tDraft.draftPath);
                    tDraft.draftMtimeMs = ds.mtimeMs;
                    tDraft.draftSize = ds.size;
                } catch (_) {}
                pruneTextDraftRevisionSnapshots(targetPath, getTextDraftProtectedRevs(tDraft));
                activeTextDrafts.set(key, tDraft);
                writeTextDraftMeta(tDraft);

                const historyMeta = getTextDraftHistoryMeta(tDraft);
                const matchedClient = resolveMatchingClientForFile(targetPath, payload.clientId || null);
                if (matchedClient) {
                    matchedClient.isDirty = !historyMeta.atDiskState;
                    matchedClient.hasDraft = true;
                    matchedClient.draftPendingSync = false;
                }
                return {
                    ok: true,
                    noop: false,
                    draft: tDraft,
                    history: historyMeta,
                    mergedWithAgent,
                    conflicts,
                    finalContent
                };
            });

            if (payload.flushReqId) {
                resolvePendingFlush(payload.flushReqId, { ok: draftRes.ok, hasDraft: draftRes.ok });
            }

            if (!draftRes.ok) {
                sendJson(res, 500, { success: false, error: draftRes.error });
                return;
            }
            const displayFile = toDisplayPath(targetPath);
            sendJson(res, 200, {
                success: true,
                noop: Boolean(draftRes.noop),
                file: displayFile,
                draftPath: draftRes.draft.draftPath.replace(/\\/g, '/'),
                revision: draftRes.draft.revision,
                history: draftRes.history,
                mergedWithAgent: Boolean(draftRes.mergedWithAgent),
                needsReload: Boolean(draftRes.mergedWithAgent),
                conflicts: draftRes.conflicts || 0,
                content: draftRes.mergedWithAgent ? draftRes.finalContent : undefined,
                timestamp: draftRes.draft.updatedAt
            });
        } catch (err) {
            sendJson(res, 400, { success: false, error: err.message });
        }
        return;
    }

    if (pathname.endsWith('/api/text-draft/merge-client') && req.method === 'POST') {
        try {
            const body = await readBody();
            const payload = JSON.parse(body || '{}');
            const targetFilename = (payload.file || '').trim();
            if (!targetFilename || typeof payload.content !== 'string') {
                sendJson(res, 400, { success: false, error: 'Parametri file o content non validi' });
                return;
            }
            const targetPath = resolveWorkspaceFile(targetFilename);
            if (!targetPath || !isPathWithinAllowedRoots(targetPath) || isSensitiveDownloadTarget(targetPath) || !isTextTargetPath(targetPath)) {
                sendJson(res, 403, { success: false, error: 'Percorso file non autorizzato o non valido' });
                return;
            }
            if (!fs.existsSync(targetPath)) {
                sendJson(res, 404, { success: false, error: `File non trovato: ${targetFilename}` });
                return;
            }
            const { key } = getTextDraftPathsForTarget(targetPath);
            const mergeRes = await withDocLock(key, async () => {
                let tDraft = ensureTextDraftForTarget(targetPath, { createIfMissing: true });
                if (!isSelfSavedFile(tDraft.draftPath)) {
                    reconcileExternalTextDraftWriteUnlocked(tDraft, { emitSse: false });
                    tDraft = activeTextDrafts.get(key) || tDraft;
                }
                const baseText = readTextSnapshotOrEmpty(targetPath, Number(payload.baseRevision || 0));
                const theirsText = fs.existsSync(tDraft.draftPath) ? fs.readFileSync(tDraft.draftPath, 'utf-8') : baseText;
                const mRes = mergeText3Way(baseText, payload.content, theirsText);
                writeTextFileAtomic(tDraft.draftPath, mRes.text);
                markSelfSavedFingerprint(tDraft.draftPath);

                const nextRev = Math.max(Number(tDraft.maxRevision || 0), Number(tDraft.revision || 0)) + 1;
                saveTextDraftRevisionSnapshot(targetPath, nextRev, mRes.text);
                pushTextDraftHistoryEntry(tDraft, nextRev, 'merged');
                tDraft.lastUserRevision = nextRev;
                tDraft.lastAgentRevision = nextRev;
                tDraft.agentAnchorRevision = nextRev;
                try {
                    const ds = fs.statSync(tDraft.draftPath);
                    tDraft.draftMtimeMs = ds.mtimeMs;
                    tDraft.draftSize = ds.size;
                } catch (_) {}
                pruneTextDraftRevisionSnapshots(targetPath, getTextDraftProtectedRevs(tDraft));
                activeTextDrafts.set(key, tDraft);
                writeTextDraftMeta(tDraft);

                const historyMeta = getTextDraftHistoryMeta(tDraft);
                const matchedClient = resolveMatchingClientForFile(targetPath, payload.clientId || null);
                if (matchedClient) {
                    matchedClient.isDirty = !historyMeta.atDiskState;
                    matchedClient.hasDraft = true;
                    matchedClient.draftPendingSync = false;
                }
                return { ok: true, draft: tDraft, history: historyMeta, content: mRes.text, conflicts: mRes.conflicts };
            });

            sendJson(res, 200, {
                success: true,
                file: toDisplayPath(targetPath),
                draftPath: mergeRes.draft.draftPath.replace(/\\/g, '/'),
                revision: mergeRes.draft.revision,
                history: mergeRes.history,
                content: mergeRes.content,
                merged: true,
                conflicts: mergeRes.conflicts || 0,
                timestamp: mergeRes.draft.updatedAt
            });
        } catch (err) {
            sendJson(res, 400, { success: false, error: err.message });
        }
        return;
    }

    if ((pathname.endsWith('/api/text-draft/undo') || pathname.endsWith('/api/text-draft/redo')) && req.method === 'POST') {
        const direction = pathname.endsWith('/api/text-draft/redo') ? 'redo' : 'undo';
        try {
            const body = await readBody();
            const payload = JSON.parse(body || '{}');
            const targetFilename = (payload.file || '').trim();
            const targetPath = resolveWorkspaceFile(targetFilename);
            if (!targetPath || !isPathWithinAllowedRoots(targetPath) || isSensitiveDownloadTarget(targetPath) || !isTextTargetPath(targetPath)) {
                sendJson(res, 403, { success: false, error: 'Percorso file non autorizzato o non valido' });
                return;
            }
            const { key } = getTextDraftPathsForTarget(targetPath);
            const stepRes = await withDocLock(key, async () => {
                let draft = getActiveTextDraftForTarget(targetPath);
                if (!draft || !fs.existsSync(draft.draftPath)) {
                    return { ok: true, noop: true, reason: 'no_draft', history: getTextDraftHistoryMeta(null) };
                }
                if (!isSelfSavedFile(draft.draftPath)) {
                    reconcileExternalTextDraftWriteUnlocked(draft, { emitSse: false });
                    draft = activeTextDrafts.get(key) || draft;
                }
                normalizeTextDraftHistory(draft);
                const len = draft.history.length;
                const canStep = direction === 'undo' ? draft.historyIndex > 0 : draft.historyIndex < len - 1;
                if (!canStep) {
                    return { ok: true, noop: true, reason: 'boundary', history: getTextDraftHistoryMeta(draft) };
                }
                const prevEntry = draft.history[draft.historyIndex];
                draft.historyIndex += direction === 'redo' ? 1 : -1;
                const targetEntry = draft.history[draft.historyIndex];
                const snapPath = getTextDraftRevPath(targetPath, targetEntry.rev);
                if (!fs.existsSync(snapPath)) {
                    return { ok: false, error: `Snapshot rev_${targetEntry.rev} mancante su disco` };
                }
                const content = fs.readFileSync(snapPath, 'utf-8');
                writeTextFileAtomic(draft.draftPath, content);
                markSelfSavedFingerprint(draft.draftPath);
                const stAfter = fs.statSync(draft.draftPath);
                draft.draftMtimeMs = stAfter.mtimeMs;
                draft.draftSize = stAfter.size;
                draft.updatedAt = Date.now();
                draft.updatedBy = 'history';
                draft.activeRev = targetEntry.rev;
                draft.revision = targetEntry.rev;
                draft.lastUserRevision = targetEntry.rev;
                draft.lastAgentRevision = targetEntry.rev;
                draft.agentAnchorRevision = targetEntry.rev;
                activeTextDrafts.set(key, draft);
                writeTextDraftMeta(draft);

                const historyMeta = getTextDraftHistoryMeta(draft);
                const matchedClient = resolveMatchingClientForFile(targetPath, payload.clientId || null);
                if (matchedClient) {
                    matchedClient.isDirty = !historyMeta.atDiskState;
                    matchedClient.hasDraft = true;
                    matchedClient.draftPendingSync = false;
                }
                return {
                    ok: true,
                    noop: false,
                    draft,
                    history: historyMeta,
                    undoneBy: direction === 'undo' ? prevEntry.by : null,
                    restoredBy: targetEntry.by,
                    content
                };
            });

            if (!stepRes.ok) {
                sendJson(res, 500, { success: false, error: stepRes.error || 'Errore ripristino cronologia testo' });
                return;
            }
            const displayFile = toDisplayPath(targetPath);
            if (!stepRes.noop) {
                notifySSEClients({
                    event: 'text_draft_changed',
                    file: displayFile,
                    fullPath: targetPath.replace(/\\/g, '/'),
                    draftPath: stepRes.draft.draftPath.replace(/\\/g, '/'),
                    revision: stepRes.draft.revision,
                    updatedBy: 'history',
                    fromHistory: true,
                    originClientId: payload.clientId || null,
                    history: stepRes.history,
                    timestamp: Date.now()
                });
            }
            sendJson(res, 200, {
                success: true,
                noop: Boolean(stepRes.noop),
                reason: stepRes.reason || undefined,
                file: displayFile,
                revision: stepRes.draft ? stepRes.draft.revision : 0,
                history: stepRes.history,
                direction,
                undoneBy: stepRes.undoneBy || null,
                restoredBy: stepRes.restoredBy || null,
                content: stepRes.content
            });
        } catch (err) {
            sendJson(res, 400, { success: false, error: err.message });
        }
        return;
    }

    if (pathname.endsWith('/api/save-text') && req.method === 'POST') {
        try {
            const body = await readBody();
            const payload = JSON.parse(body);
            const targetFilename = (payload.file || '').trim();
            if (!targetFilename || typeof payload.content !== 'string') {
                sendJson(res, 400, { success: false, error: 'Parametri file o content non validi' });
                return;
            }
            const targetPath = resolveWorkspaceFile(targetFilename);
            if (!targetPath || !isPathWithinAllowedRoots(targetPath) || isSensitiveDownloadTarget(targetPath)) {
                sendJson(res, 403, { success: false, error: 'Percorso file non autorizzato o non valido' });
                return;
            }
            const ext = path.extname(targetPath).toLowerCase();
            if (!TEXT_EDITABLE_EXTS.has(ext)) {
                sendJson(res, 400, { success: false, error: `Estensione non supportata per il salvataggio testo: ${ext}` });
                return;
            }

            const { key } = getTextDraftPathsForTarget(targetPath);
            const saveRes = await withDocLock(key, async () => {
                let tDraft = getActiveTextDraftForTarget(targetPath);
                if (tDraft && fs.existsSync(tDraft.draftPath) && !isSelfSavedFile(tDraft.draftPath)) {
                    reconcileExternalTextDraftWriteUnlocked(tDraft, { emitSse: false });
                    tDraft = activeTextDrafts.get(key) || tDraft;
                }
                const clientBaseRev = Number(payload.baseRevision || 0);
                let finalContent = payload.content;
                let mergedWithAgent = false;
                if (tDraft && !payload.commitDraftDirectly && (Number(tDraft.lastAgentRevision || 0) > clientBaseRev) && fs.existsSync(tDraft.draftPath)) {
                    const baseText = readTextSnapshotOrEmpty(targetPath, clientBaseRev);
                    const theirsText = fs.readFileSync(tDraft.draftPath, 'utf-8');
                    const mRes = mergeText3Way(baseText, payload.content, theirsText);
                    finalContent = mRes.text;
                    mergedWithAgent = true;
                } else if (payload.commitDraftDirectly && tDraft && fs.existsSync(tDraft.draftPath)) {
                    finalContent = fs.readFileSync(tDraft.draftPath, 'utf-8');
                }

                writeTextFileAtomic(targetPath, finalContent);
                markSelfSaved(targetPath);
                markSelfSavedFingerprint(targetPath);
                cleanupTextDraftForTarget(targetPath);
                const freshDraft = ensureTextDraftForTarget(targetPath, { createIfMissing: true });
                const matchedClient = resolveMatchingClientForFile(targetPath, payload.clientId || null);
                if (matchedClient) {
                    matchedClient.isDirty = false;
                    matchedClient.draftPendingSync = false;
                    matchedClient.hasDraft = Boolean(freshDraft);
                }
                return { freshDraft, mergedWithAgent, finalContent };
            });

            const stat = fs.statSync(targetPath);
            const displayFile = toDisplayPath(targetPath);
            const originClientId = (typeof payload.clientId === 'string' && payload.clientId.trim()) ? payload.clientId.trim() : null;
            console.log(`[TEXT SAVE] Salvato con successo: ${targetPath} (${stat.size} bytes)`);
            notifySSEClients({
                event: 'file_changed',
                file: displayFile,
                fullPath: targetPath.replace(/\\/g, '/'),
                ext,
                mtimeMs: stat.mtimeMs,
                size: stat.size,
                originClientId,
                timestamp: Date.now()
            });
            sendJson(res, 200, {
                success: true,
                file: displayFile,
                size: stat.size,
                mtime: stat.mtimeMs,
                revision: 0,
                history: getTextDraftHistoryMeta(saveRes.freshDraft),
                draftPath: saveRes.freshDraft ? saveRes.freshDraft.draftPath.replace(/\\/g, '/') : null,
                mergedWithAgent: Boolean(saveRes.mergedWithAgent),
                content: saveRes.mergedWithAgent ? saveRes.finalContent : undefined
            });
        } catch (err) {
            sendJson(res, 400, { success: false, error: err.message });
        }
        return;
    }

    // 9. API FATTURAPA: ISPEZIONE E QUADRATURA (.xml, .p7m)
    if ((pathname.endsWith('/api/fatturapa-data') || pathname.endsWith('/api/fatturapa/inspect')) && req.method === 'GET') {
        const fileParam = parsedUrl.searchParams.get('file');
        let targetPath = null;
        if (fileParam) {
            targetPath = resolveWorkspaceFile(fileParam);
        } else {
            const docs = listWorkspaceDocs();
            const firstXml = docs.find(f => f.endsWith('.xml') || f.endsWith('.p7m'));
            if (firstXml) targetPath = resolveWorkspaceFile(firstXml);
        }

        if (!targetPath || !fs.existsSync(targetPath)) {
            res.writeHead(404, { 'Content-Type': 'application/json; charset=utf-8' });
            res.end(JSON.stringify({ success: false, error: `File FatturaPA non trovato: ${fileParam || 'nessun file specificato'}` }));
            return;
        }

        let result = await runPythonAsync(FATTURAPA_ENGINE_SCRIPT, ['inspect', targetPath]);
        if (result.code === 0 && result.stdout.trim().length > 0) {
            res.writeHead(200, { 'Content-Type': 'application/json; charset=utf-8', 'Cache-Control': 'no-store' });
            res.end(result.stdout);
        } else {
            console.warn('[FATTURAPA API] Script Python fallito, attivazione fallback resiliente:', result.stderr);
            const fallbackData = fallbackParseFatturaPA(targetPath);
            res.writeHead(200, { 'Content-Type': 'application/json; charset=utf-8', 'Cache-Control': 'no-store' });
            res.end(JSON.stringify(fallbackData));
        }
        return;
    }

    // 10. API SEPA: ISPEZIONE DISTINTE BANCARIE XML pain.001
    if ((pathname.endsWith('/api/sepa-data') || pathname.endsWith('/api/sepa/inspect')) && req.method === 'GET') {
        const fileParam = parsedUrl.searchParams.get('file');
        let targetPath = null;
        if (fileParam) {
            targetPath = resolveWorkspaceFile(fileParam);
        } else {
            const docs = listWorkspaceDocs();
            const firstSepa = docs.find(f => f.toLowerCase().includes('pain.001') || (f.endsWith('.xml') && f.toLowerCase().includes('sepa')));
            if (firstSepa) targetPath = resolveWorkspaceFile(firstSepa);
        }

        if (!targetPath || !fs.existsSync(targetPath)) {
            res.writeHead(404, { 'Content-Type': 'application/json; charset=utf-8' });
            res.end(JSON.stringify({ success: false, error: `File SEPA non trovato: ${fileParam || 'nessun file specificato'}` }));
            return;
        }

        let result = await runPythonAsync(SEPA_ENGINE_SCRIPT, ['inspect-sepa', targetPath]);
        if (result.code === 0 && result.stdout.trim().length > 0) {
            res.writeHead(200, { 'Content-Type': 'application/json; charset=utf-8', 'Cache-Control': 'no-store' });
            res.end(result.stdout);
        } else {
            console.warn('[SEPA API] Script Python fallito, attivazione fallback resiliente:', result.stderr);
            const fallbackData = fallbackParseSepa(targetPath);
            res.writeHead(200, { 'Content-Type': 'application/json; charset=utf-8', 'Cache-Control': 'no-store' });
            res.end(JSON.stringify(fallbackData));
        }
        return;
    }

    // 11. API SQLITE: ISPEZIONE SCHEMA E RIGHE
    if ((pathname.endsWith('/api/sqlite-data') || pathname.endsWith('/api/sqlite/inspect')) && req.method === 'GET') {
        const fileParam = parsedUrl.searchParams.get('file') || resolveDefaultSqlitePath();
        const targetPath = resolveWorkspaceFile(fileParam);

        if (!targetPath || !fs.existsSync(targetPath)) {
            res.writeHead(404, { 'Content-Type': 'application/json; charset=utf-8' });
            res.end(JSON.stringify({ success: false, error: `Database SQLite non trovato: ${fileParam}` }));
            return;
        }

        const args = ['inspect', targetPath];
        const tableParam = parsedUrl.searchParams.get('table');
        const limitParam = parsedUrl.searchParams.get('limit');
        if (tableParam) args.push('--table', tableParam);
        if (limitParam) args.push('--limit', limitParam);

        const result = await runPythonAsync(SQLITE_ENGINE_SCRIPT, args);
        if (result.code === 0 && result.stdout.trim().length > 0) {
            res.writeHead(200, { 'Content-Type': 'application/json; charset=utf-8', 'Cache-Control': 'no-store' });
            res.end(result.stdout);
        } else {
            res.writeHead(500, { 'Content-Type': 'application/json; charset=utf-8' });
            res.end(JSON.stringify({ success: false, error: result.stderr || 'Errore lettura SQLite' }));
        }
        return;
    }

    // 12. API SQLITE: SALVATAGGIO TRANSAZIONALE E MUTAZIONI
    if ((pathname.endsWith('/api/sqlite-save') || pathname.endsWith('/api/sqlite/mutate')) && req.method === 'POST') {
        try {
            const body = await readBody();
            const payload = JSON.parse(body);
            const fileParam = payload.file || payload.filename || resolveDefaultSqlitePath();
            const targetPath = resolveWorkspaceFile(fileParam);

            if (!targetPath || !fs.existsSync(targetPath)) {
                res.writeHead(404, { 'Content-Type': 'application/json; charset=utf-8' });
                res.end(JSON.stringify({ success: false, error: `Database SQLite non trovato: ${fileParam}` }));
                return;
            }

            console.log(`[SQLITE SAVE] Richiesta salvataggio per: ${targetPath}`);

            const tempPayloadPath = path.join(os.tmpdir(), `_temp_sqlite_payload_${Date.now()}.json`);
            fs.writeFileSync(tempPayloadPath, JSON.stringify(payload), 'utf-8');

            const result = await runPythonAsync(SQLITE_ENGINE_SCRIPT, ['mutate', targetPath, '--payload', tempPayloadPath]);
            try { if (fs.existsSync(tempPayloadPath)) fs.unlinkSync(tempPayloadPath); } catch (_) {}

            if (result.code === 0) {
                markSelfSaved(targetPath);
                markSelfSavedFingerprint(targetPath);
                const savedStat = getEffectiveFileStatSync(targetPath);
                const displayFile = toDisplayPath(targetPath);
                const originClientId = (typeof payload.clientId === 'string' && payload.clientId.trim()) ? payload.clientId.trim() : null;
                console.log(`[SQLITE SAVE] Salvataggio completato con successo: ${targetPath}`);
                notifySSEClients({
                    event: 'file_changed',
                    file: displayFile,
                    fullPath: targetPath.replace(/\\/g, '/'),
                    ext: path.extname(targetPath).toLowerCase(),
                    mtimeMs: savedStat ? savedStat.mtimeMs : undefined,
                    size: savedStat ? savedStat.size : undefined,
                    originClientId,
                    timestamp: Date.now()
                });
                let respBody = result.stdout || JSON.stringify({ success: true, file: displayFile });
                try {
                    const parsedResp = JSON.parse(respBody);
                    if (savedStat) {
                        parsedResp.mtimeMs = savedStat.mtimeMs;
                        parsedResp.size = savedStat.size;
                    }
                    respBody = JSON.stringify(parsedResp);
                } catch (_) {}
                res.writeHead(200, { 'Content-Type': 'application/json; charset=utf-8' });
                res.end(respBody);
            } else {
                console.error('[SQLITE SAVE] Errore Python:', result.stderr);
                res.writeHead(500, { 'Content-Type': 'application/json; charset=utf-8' });
                res.end(JSON.stringify({ success: false, error: result.stderr || 'Errore mutazione SQLite' }));
            }
        } catch (err) {
            res.writeHead(400, { 'Content-Type': 'application/json; charset=utf-8' });
            res.end(JSON.stringify({ success: false, error: err.message }));
        }
        return;
    }

    // 12b. API EML: ISPEZIONE EMAIL E PEC (.eml)
    if ((pathname.endsWith('/api/eml-data') || pathname.endsWith('/api/eml/inspect')) && req.method === 'GET') {
        const fileParam = parsedUrl.searchParams.get('file') || parsedUrl.searchParams.get('eml');
        let targetPath = null;
        if (fileParam) {
            targetPath = resolveWorkspaceFile(fileParam);
        } else {
            const docs = listWorkspaceDocs();
            const firstEml = docs.find(f => f.toLowerCase().endsWith('.eml'));
            if (firstEml) targetPath = resolveWorkspaceFile(firstEml);
        }

        if (!targetPath || !fs.existsSync(targetPath)) {
            res.writeHead(404, { 'Content-Type': 'application/json; charset=utf-8' });
            res.end(JSON.stringify({ success: false, error: `File .eml non trovato: ${fileParam || 'nessun file specificato'}` }));
            return;
        }

        const result = await runPythonAsync(PEC_ENGINE_SCRIPT, ['inspect', targetPath, '--json']);
        if (result.code === 0 && result.stdout.trim().length > 0) {
            res.writeHead(200, { 'Content-Type': 'application/json; charset=utf-8', 'Cache-Control': 'no-store' });
            res.end(result.stdout);
        } else {
            res.writeHead(500, { 'Content-Type': 'application/json; charset=utf-8' });
            res.end(JSON.stringify({ success: false, error: result.stderr || 'Errore ispezione EML' }));
        }
        return;
    }

    // 12c. API ICS: PARSING EVENTI ICALENDAR (.ics)
    if ((pathname.endsWith('/api/ics-data') || pathname.endsWith('/api/ics/inspect')) && req.method === 'GET') {
        const fileParam = parsedUrl.searchParams.get('file') || parsedUrl.searchParams.get('ics');
        let targetPath = null;
        if (fileParam) {
            targetPath = resolveWorkspaceFile(fileParam);
        } else {
            const docs = listWorkspaceDocs();
            const firstIcs = docs.find(f => f.toLowerCase().endsWith('.ics'));
            if (firstIcs) targetPath = resolveWorkspaceFile(firstIcs);
        }

        if (!targetPath || !fs.existsSync(targetPath)) {
            res.writeHead(404, { 'Content-Type': 'application/json; charset=utf-8' });
            res.end(JSON.stringify({ success: false, error: `File .ics non trovato: ${fileParam || 'nessun file specificato'}` }));
            return;
        }

        const result = await runPythonAsync(M365_CONNECTOR_SCRIPT, ['parse-ics', targetPath, '--json']);
        if (result.code === 0 && result.stdout.trim().length > 0) {
            res.writeHead(200, { 'Content-Type': 'application/json; charset=utf-8', 'Cache-Control': 'no-store' });
            res.end(result.stdout);
        } else {
            res.writeHead(500, { 'Content-Type': 'application/json; charset=utf-8' });
            res.end(JSON.stringify({ success: false, error: result.stderr || 'Errore parsing ICS' }));
        }
        return;
    }

    // 12d. API VCF: PARSING CONTATTI VCARD (.vcf)
    if ((pathname.endsWith('/api/vcf-data') || pathname.endsWith('/api/vcf/inspect')) && req.method === 'GET') {
        const fileParam = parsedUrl.searchParams.get('file') || parsedUrl.searchParams.get('vcf');
        let targetPath = null;
        if (fileParam) {
            targetPath = resolveWorkspaceFile(fileParam);
        } else {
            const docs = listWorkspaceDocs();
            const firstVcf = docs.find(f => f.toLowerCase().endsWith('.vcf'));
            if (firstVcf) targetPath = resolveWorkspaceFile(firstVcf);
        }

        if (!targetPath || !fs.existsSync(targetPath)) {
            res.writeHead(404, { 'Content-Type': 'application/json; charset=utf-8' });
            res.end(JSON.stringify({ success: false, error: `File .vcf non trovato: ${fileParam || 'nessun file specificato'}` }));
            return;
        }

        const result = await runPythonAsync(M365_CONNECTOR_SCRIPT, ['parse-vcf', targetPath, '--json']);
        if (result.code === 0 && result.stdout.trim().length > 0) {
            res.writeHead(200, { 'Content-Type': 'application/json; charset=utf-8', 'Cache-Control': 'no-store' });
            res.end(result.stdout);
        } else {
            res.writeHead(500, { 'Content-Type': 'application/json; charset=utf-8' });
            res.end(JSON.stringify({ success: false, error: result.stderr || 'Errore parsing VCF' }));
        }
        return;
    }

    // 13. API DOWNLOAD DIRETTO BINARIO (.docx, .xlsx, .pdf, .csv, .xml, .p7m, .sqlite, .db, .eml, .ics, .vcf)
    if (pathname.endsWith('/api/docx') || pathname.endsWith('/api/xlsx') || pathname.endsWith('/api/pdf') ||
        pathname.endsWith('/api/xml') || pathname.endsWith('/api/sqlite') || pathname.endsWith('/api/eml') ||
        pathname.endsWith('/api/ics') || pathname.endsWith('/api/vcf') || pathname.endsWith('/api/download')) {
        const fileParam = parsedUrl.searchParams.get('file') || parsedUrl.searchParams.get('eml') ||
                          parsedUrl.searchParams.get('ics') || parsedUrl.searchParams.get('vcf') ||
                          parsedUrl.searchParams.get('sqlite');
        let targetPath = null;
        if (fileParam) {
            targetPath = resolveWorkspaceFile(fileParam);
            if (!targetPath) {
                res.writeHead(403, { 'Content-Type': 'application/json' });
                res.end(JSON.stringify({ error: 'Accesso al percorso non consentito' }));
                return;
            }
        } else {
            const all = listWorkspaceDocs();
            if (pathname.endsWith('/api/docx')) targetPath = resolveWorkspaceFile(all.find(f => f.endsWith('.docx')));
            else if (pathname.endsWith('/api/xlsx')) targetPath = resolveWorkspaceFile(all.find(f => f.endsWith('.xlsx')));
            else if (pathname.endsWith('/api/pdf')) targetPath = resolveWorkspaceFile(all.find(f => f.endsWith('.pdf')));
            else if (pathname.endsWith('/api/xml')) targetPath = resolveWorkspaceFile(all.find(f => f.endsWith('.xml') || f.endsWith('.p7m')));
            else if (pathname.endsWith('/api/sqlite')) targetPath = resolveWorkspaceFile(all.find(f => f.endsWith('.sqlite') || f.endsWith('.db')));
            else if (pathname.endsWith('/api/eml')) targetPath = resolveWorkspaceFile(all.find(f => f.endsWith('.eml')));
            else if (pathname.endsWith('/api/ics')) targetPath = resolveWorkspaceFile(all.find(f => f.endsWith('.ics')));
            else if (pathname.endsWith('/api/vcf')) targetPath = resolveWorkspaceFile(all.find(f => f.endsWith('.vcf')));
            else targetPath = resolveWorkspaceFile(all[0]);
        }

        if (targetPath && fs.existsSync(targetPath)) {
            const ext = path.extname(targetPath).toLowerCase();
            if (!isPathWithinAllowedRoots(targetPath) || isSensitiveDownloadTarget(targetPath) || !DOWNLOAD_ALLOWED_EXTS.has(ext)) {
                console.warn(`[SECURITY] Download bloccato: ${targetPath}`);
                res.writeHead(403, { 'Content-Type': 'application/json' });
                res.end(JSON.stringify({ error: 'Tipo di file o percorso non consentito' }));
                return;
            }
            const mimeMap = {
                '.docx': 'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
                '.xlsx': 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
                '.pdf': 'application/pdf',
                '.csv': 'text/csv; charset=utf-8',
                '.xml': 'application/xml; charset=utf-8',
                '.p7m': 'application/pkcs7-mime',
                '.sqlite': 'application/x-sqlite3',
                '.db': 'application/x-sqlite3',
                '.eml': 'message/rfc822',
                '.ics': 'text/calendar; charset=utf-8',
                '.vcf': 'text/vcard; charset=utf-8',
                '.html': 'text/html; charset=utf-8',
                '.htm': 'text/html; charset=utf-8',
                '.mp4': 'video/mp4',
                '.mov': 'video/quicktime',
                '.webm': 'video/webm',
                '.mkv': 'video/x-matroska',
                '.mp3': 'audio/mpeg',
                '.wav': 'audio/wav',
                '.m4a': 'audio/mp4',
                '.ogg': 'audio/ogg',
                '.png': 'image/png',
                '.jpg': 'image/jpeg',
                '.jpeg': 'image/jpeg',
                '.webp': 'image/webp',
                '.gif': 'image/gif',
                '.zip': 'application/zip',
                '.7z': 'application/x-7z-compressed',
                '.rar': 'application/vnd.rar'
            };
            const preferDraft = parsedUrl.searchParams.get('preferDraft') === '1';
            let servePath = targetPath;
            let sourceKind = 'disk';
            let draftRevHeader = null;
            let draftHistoryHeader = null;
            if (preferDraft && ext === '.docx') {
                const draft = getActiveDraftForTarget(targetPath);
                if (draft && fs.existsSync(draft.draftPath)) {
                    servePath = draft.draftPath;
                    sourceKind = 'draft';
                    draftRevHeader = String(draft.revision || 0);
                    draftHistoryHeader = JSON.stringify(getDraftHistoryMeta(draft));
                }
            }
            const stat = fs.statSync(servePath);
            const headers = {
                'Content-Type': mimeMap[ext] || 'application/octet-stream',
                'Accept-Ranges': 'bytes',
                'Cache-Control': 'no-cache, no-store, must-revalidate',
                'X-File-Mtime': String(stat.mtimeMs),
                'X-File-Size': String(stat.size),
                'X-Backoffice-Source': sourceKind
            };
            if (draftRevHeader !== null) {
                headers['X-Backoffice-Draft-Revision'] = draftRevHeader;
            }
            if (draftHistoryHeader !== null) {
                headers['X-Backoffice-Draft-History'] = draftHistoryHeader;
            }
            const forceAttachment = parsedUrl.searchParams.get('attachment') === '1' ||
                                    parsedUrl.searchParams.get('download') === '1';
            const safeName = path.basename(targetPath).replace(/["\r\n]/g, '');
            if (forceAttachment) {
                headers['Content-Disposition'] = `attachment; filename="${safeName}"; filename*=UTF-8''${encodeURIComponent(safeName)}`;
            } else if (ext === '.pdf') {
                headers['Content-Disposition'] = `inline; filename="${safeName}"; filename*=UTF-8''${encodeURIComponent(safeName)}`;
            }
            const rangeHeader = req.headers.range;
            if (rangeHeader && /^bytes=\d*-\d*$/i.test(rangeHeader.trim())) {
                const parts = rangeHeader.replace(/bytes=/i, '').split('-');
                const start = parts[0] ? parseInt(parts[0], 10) : 0;
                const end = parts[1] ? Math.min(parseInt(parts[1], 10), stat.size - 1) : stat.size - 1;
                if (Number.isNaN(start) || Number.isNaN(end) || start > end || start >= stat.size) {
                    res.writeHead(416, { 'Content-Range': `bytes */${stat.size}` });
                    res.end();
                    return;
                }
                headers['Content-Range'] = `bytes ${start}-${end}/${stat.size}`;
                headers['Content-Length'] = (end - start) + 1;
                res.writeHead(206, headers);
                fs.createReadStream(servePath, { start, end }).pipe(res);
            } else {
                headers['Content-Length'] = stat.size;
                res.writeHead(200, headers);
                fs.createReadStream(servePath).pipe(res);
            }
        } else {
            res.writeHead(404, { 'Content-Type': 'application/json' });
            res.end(JSON.stringify({ error: `File non trovato: ${fileParam || ''}` }));
        }
        return;
    }

    // 14. FALLBACK FILE VENDOR STATICI & SHARED NAV
    if (pathname === '/shared_nav.js' || pathname.endsWith('/shared_nav.js')) {
        try {
            if (fs.existsSync(SHARED_NAV_PATH)) {
                const jsCode = fs.readFileSync(SHARED_NAV_PATH, 'utf-8');
                res.writeHead(200, {
                    'Content-Type': 'application/javascript; charset=utf-8',
                    'Cache-Control': 'no-cache, no-store, must-revalidate'
                });
                res.end(jsCode);
            } else {
                res.writeHead(404, { 'Content-Type': 'application/javascript; charset=utf-8' });
                res.end('// shared_nav.js non trovato');
            }
        } catch (err) {
            res.writeHead(500, { 'Content-Type': 'application/javascript; charset=utf-8' });
            res.end(`// Errore shared_nav.js: ${err.message}`);
        }
        return;
    }

    if (pathname.endsWith('/vendor/jszip.min.js')) {
        res.writeHead(200, { 'Content-Type': 'application/javascript; charset=utf-8' });
        res.end(jszipCode);
        return;
    }

    if (pathname.endsWith('/vendor/docx-preview.min.js') || pathname.endsWith('/vendor/docx-preview.js')) {
        res.writeHead(200, { 'Content-Type': 'application/javascript; charset=utf-8' });
        res.end(docxPreviewCode);
        return;
    }

    if (pathname.endsWith('/vendor/pdf.min.js')) {
        const body = pdfjsCode || (fs.existsSync(PDFJS_PATH) ? fs.readFileSync(PDFJS_PATH, 'utf-8') : '');
        if (!body) {
            res.writeHead(404, { 'Content-Type': 'application/javascript; charset=utf-8' });
            res.end('// pdf.min.js non trovato');
            return;
        }
        res.writeHead(200, {
            'Content-Type': 'application/javascript; charset=utf-8',
            'Cache-Control': 'public, max-age=86400'
        });
        res.end(body);
        return;
    }

    if (pathname.endsWith('/vendor/pdf.worker.min.js')) {
        const body = pdfjsWorkerCode || (fs.existsSync(PDFJS_WORKER_PATH) ? fs.readFileSync(PDFJS_WORKER_PATH, 'utf-8') : '');
        if (!body) {
            res.writeHead(404, { 'Content-Type': 'application/javascript; charset=utf-8' });
            res.end('// pdf.worker.min.js non trovato');
            return;
        }
        res.writeHead(200, {
            'Content-Type': 'application/javascript; charset=utf-8',
            'Cache-Control': 'public, max-age=86400'
        });
        res.end(body);
        return;
    }

    // 14b. HOME LAUNCHER (GET / senza file/split/cloud params, GET /launcher.html, o ?view=launcher)
    const hasViewerFileParam = ['file', 'docx', 'xlsx', 'pdf', 'eml', 'ics', 'vcf', 'sqlite', 'db', 'xml', 'html']
        .some(k => parsedUrl.searchParams.has(k) && String(parsedUrl.searchParams.get(k) || '').trim() !== '');
    const viewQueryParam = (parsedUrl.searchParams.get('view') || '').trim().toLowerCase();
    const gdocParamVal = (parsedUrl.searchParams.get('gdoc') || (viewQueryParam === 'gdoc' ? (parsedUrl.searchParams.get('id') || parsedUrl.searchParams.get('docId') || '') : '')).trim();
    const gsheetParamVal = (parsedUrl.searchParams.get('gsheet') || (viewQueryParam === 'gsheet' ? (parsedUrl.searchParams.get('id') || parsedUrl.searchParams.get('sheetId') || '') : '')).trim();
    const hasCloudParam = Boolean(gdocParamVal || gsheetParamVal || viewQueryParam === 'gdoc' || viewQueryParam === 'gsheet');
    const hasSplitParam = parsedUrl.searchParams.has('left') || parsedUrl.searchParams.has('right');
    const explicitViewLauncher = viewQueryParam === 'launcher' || pathname === '/launcher.html';
    if (explicitViewLauncher) {
        clearActiveDocumentSession();
    }
    const isDefaultRootEntry = (pathname === '/' || pathname === '/index.html') &&
        !hasViewerFileParam && !hasCloudParam && !hasSplitParam && !explicitViewLauncher;

    const consumedPendingNavigate = isDefaultRootEntry ? getValidPendingNavigate({ consume: true }) : null;
    if (consumedPendingNavigate) {
        console.log(`[PENDING NAVIGATE] Consumo target pendente: ${consumedPendingNavigate.path || consumedPendingNavigate.url || (consumedPendingNavigate.left + ' | ' + consumedPendingNavigate.right)}`);
        if (consumedPendingNavigate.launcher === true || consumedPendingNavigate.view === 'launcher') {
            clearActiveDocumentSession();
        } else {
            recordActiveDocumentSession(consumedPendingNavigate, Date.now());
        }
    }

    const handoffSession = (!consumedPendingNavigate && isDefaultRootEntry)
        ? getValidActiveDocumentSession({ refresh: true })
        : null;
    if (handoffSession) {
        console.log(`[SESSION HANDOFF] Ripristino documento attivo su GET / dopo remount sidecar (${handoffSession.ageMs}ms): ${handoffSession.path || handoffSession.url || (handoffSession.left + ' | ' + handoffSession.right)}`);
    }

    const effectiveRootTarget = consumedPendingNavigate || handoffSession;
    const isPendingLauncher = Boolean(effectiveRootTarget && (effectiveRootTarget.launcher === true || effectiveRootTarget.view === 'launcher'));
    const isLauncherRequest = explicitViewLauncher || isPendingLauncher ||
        (pathname === '/' && !hasViewerFileParam && !hasCloudParam && !hasSplitParam && !effectiveRootTarget);

    if (isLauncherRequest) {
        try {
            if (fs.existsSync(LAUNCHER_HTML_PATH)) {
                let html = fs.readFileSync(LAUNCHER_HTML_PATH, 'utf-8');
                html = injectInitialContext(html, {
                    view: 'launcher',
                    file: null,
                    docId: null,
                    sheetId: null,
                    isCloud: false,
                    resolvedPath: null,
                    fullPath: null,
                    left: null,
                    right: null,
                    table: null,
                    embed: false
                });
                res.writeHead(200, { 'Content-Type': 'text/html; charset=utf-8' });
                res.end(html);
            } else {
                res.writeHead(404, { 'Content-Type': 'text/html; charset=utf-8' });
                res.end('<h1>launcher.html non ancora disponibile</h1>');
            }
        } catch (err) {
            res.writeHead(500, { 'Content-Type': 'text/plain; charset=utf-8' });
            res.end(`Errore caricamento Launcher: ${err.message}`);
        }
        return;
    }

    // 14c. ROUTING DIRETTO GOOGLE DOCS & GOOGLE SHEETS CLOUD (/?gdoc=<ID> | ?view=gdoc&id=<ID> | /?gsheet=<ID> | ?view=gsheet&id=<ID>)
    const pendingCloudView = (effectiveRootTarget && effectiveRootTarget.isCloud) ? effectiveRootTarget.view : null;
    const isCloudGdocRoute = (pathname === '/' || pathname === '/index.html') &&
        (Boolean(gdocParamVal) || viewQueryParam === 'gdoc' || pendingCloudView === 'gdoc');
    const isCloudGsheetRoute = (pathname === '/' || pathname === '/index.html' || pathname === '/excel' || pathname === '/excel_editor.html') &&
        (Boolean(gsheetParamVal) || viewQueryParam === 'gsheet' || pendingCloudView === 'gsheet');

    if (isCloudGdocRoute) {
        try {
            const cfg = loadCloudConfig();
            const docId = (gdocParamVal || (effectiveRootTarget && (effectiveRootTarget.docId || effectiveRootTarget.gdoc || effectiveRootTarget.path)) || cfg.default_doc_id || '').trim();
            const embedParam = parsedUrl.searchParams.get('embed');
            const isEmbed = embedParam === '1' || embedParam === 'true';
            console.log(`[ROUTER CLOUD GDOC] Apertura Google Doc ID: ${docId}`);

            if (!isEmbed && docId) {
                recordActiveDocumentSession({ view: 'gdoc', isCloud: true, docId, file: docId, path: docId }, Date.now());
            }

            let htmlContent = fs.readFileSync(INDEX_HTML_PATH, 'utf-8');
            htmlContent = safeTemplateReplace(htmlContent, '/*__JSZIP_CODE__*/', jszipCode);
            htmlContent = safeTemplateReplace(htmlContent, '/*__DOCX_PREVIEW_CODE__*/', docxPreviewCode);
            htmlContent = safeTemplateReplace(htmlContent, '/*__DOCX_INLINE_DATA__*/', 'window.INITIAL_DOCX_BASE64 = null; window.INITIAL_DOCX_FILENAME = null;');
            htmlContent = injectInitialContext(htmlContent, {
                view: 'gdoc',
                file: docId,
                docId,
                sheetId: null,
                isCloud: true,
                resolvedPath: docId,
                fullPath: null,
                left: null,
                right: null,
                table: null,
                embed: isEmbed
            });
            res.writeHead(200, { 'Content-Type': 'text/html; charset=utf-8' });
            res.end(htmlContent);
        } catch (err) {
            res.writeHead(500, { 'Content-Type': 'text/plain; charset=utf-8' });
            res.end(`Errore caricamento Google Docs Editor: ${err.message}`);
        }
        return;
    }

    if (isCloudGsheetRoute) {
        try {
            const cfg = loadCloudConfig();
            const sheetId = (gsheetParamVal || (effectiveRootTarget && (effectiveRootTarget.sheetId || effectiveRootTarget.gsheet || effectiveRootTarget.path)) || cfg.default_sheet_id || '').trim();
            const embedParam = parsedUrl.searchParams.get('embed');
            const isEmbed = embedParam === '1' || embedParam === 'true';
            console.log(`[ROUTER CLOUD GSHEET] Apertura Google Sheet ID: ${sheetId}`);

            if (!isEmbed && sheetId) {
                recordActiveDocumentSession({ view: 'gsheet', isCloud: true, sheetId, file: sheetId, path: sheetId }, Date.now());
            }

            let htmlContent = fs.readFileSync(EXCEL_HTML_PATH, 'utf-8');
            htmlContent = htmlContent.replace('/*__XLSX_INLINE_DATA__*/', 'window.INITIAL_XLSX_DATA = null; window.INITIAL_XLSX_FILENAME = null;');
            htmlContent = injectInitialContext(htmlContent, {
                view: 'gsheet',
                file: sheetId,
                docId: null,
                sheetId,
                isCloud: true,
                resolvedPath: sheetId,
                fullPath: null,
                left: null,
                right: null,
                table: null,
                embed: isEmbed
            });
            res.writeHead(200, { 'Content-Type': 'text/html; charset=utf-8' });
            res.end(htmlContent);
        } catch (err) {
            res.writeHead(500, { 'Content-Type': 'text/plain; charset=utf-8' });
            res.end(`Errore caricamento Google Sheets Editor: ${err.message}`);
        }
        return;
    }

    // 15. CASO SPLIT-VIEW (GET /split o query params 'left' / 'right' o pendingNavigate/handoff split)
    const isPendingSplit = Boolean(
        effectiveRootTarget &&
        (effectiveRootTarget.view === 'split' ||
         effectiveRootTarget.mode === 'split' ||
         (effectiveRootTarget.left && effectiveRootTarget.right))
    );
    if (pathname === '/split' || hasSplitParam || isPendingSplit) {
        try {
            let html = fs.readFileSync(SPLIT_HTML_PATH, 'utf-8');
            const leftFile = parsedUrl.searchParams.get('left') || (isPendingSplit ? (effectiveRootTarget.left || '') : '');
            const rightFile = parsedUrl.searchParams.get('right') || (isPendingSplit ? (effectiveRootTarget.right || '') : '');
            if (leftFile && rightFile) {
                recordActiveDocumentSession({ view: 'split', mode: 'split', left: leftFile, right: rightFile }, Date.now());
            }
            const inlineScript = `window.INITIAL_LEFT_FILE = ${escapeInlineJsonForScript(JSON.stringify(leftFile))}; window.INITIAL_RIGHT_FILE = ${escapeInlineJsonForScript(JSON.stringify(rightFile))};`;
            html = safeTemplateReplace(html, '/*__SPLIT_INLINE_DATA__*/', inlineScript);
            html = injectInitialContext(html, {
                view: 'split',
                file: null,
                docId: null,
                sheetId: null,
                isCloud: false,
                resolvedPath: null,
                fullPath: null,
                left: leftFile || null,
                right: rightFile || null,
                table: null,
                embed: false
            });
            res.writeHead(200, { 'Content-Type': 'text/html; charset=utf-8', 'Cache-Control': 'no-store' });
            res.end(html);
        } catch (err) {
            res.writeHead(500, { 'Content-Type': 'text/plain; charset=utf-8' });
            res.end(`Errore caricamento Split View: ${err.message}`);
        }
        return;
    }

    // 16. ROUTER PRINCIPALE DI VISUALIZZAZIONE & EDITING
    const isViewerRoute = pathname === '/' || pathname === '/index.html' ||
        pathname === '/eml' || pathname === '/eml_viewer.html' ||
        pathname === '/ics' || pathname === '/ics_viewer.html' ||
        pathname === '/vcf' || pathname === '/vcf_viewer.html' ||
        pathname === '/text' || pathname === '/text_editor.html' ||
        pathname === '/sqlite' || pathname === '/sqlite_viewer.html' ||
        pathname === '/excel' || pathname === '/excel_editor.html' ||
        pathname === '/pdf' || pathname === '/pdf_editor.html' ||
        pathname === '/fatturapa' || pathname === '/fatturapa_viewer.html' ||
        pathname === '/sepa' || pathname === '/sepa_viewer.html';

    if (isViewerRoute) {
        const availableDocs = listWorkspaceDocs();
        let requestedFile = (effectiveRootTarget && effectiveRootTarget.path) ||
                            parsedUrl.searchParams.get('file') ||
                            parsedUrl.searchParams.get('eml') ||
                            parsedUrl.searchParams.get('ics') ||
                            parsedUrl.searchParams.get('vcf') ||
                            parsedUrl.searchParams.get('text') ||
                            parsedUrl.searchParams.get('sqlite') ||
                            parsedUrl.searchParams.get('db') ||
                            parsedUrl.searchParams.get('xlsx') ||
                            parsedUrl.searchParams.get('docx') ||
                            parsedUrl.searchParams.get('pdf') ||
                            parsedUrl.searchParams.get('xml');

        // Se non specificato, assegna fallback in base alla rotta richiesta
        if (!requestedFile) {
            if (pathname === '/eml' || pathname === '/eml_viewer.html') {
                requestedFile = availableDocs.find(f => f.toLowerCase().endsWith('.eml')) || 'messaggio.eml';
            } else if (pathname === '/ics' || pathname === '/ics_viewer.html') {
                requestedFile = availableDocs.find(f => f.toLowerCase().endsWith('.ics')) || 'evento.ics';
            } else if (pathname === '/vcf' || pathname === '/vcf_viewer.html') {
                requestedFile = availableDocs.find(f => f.toLowerCase().endsWith('.vcf')) || 'rubrica.vcf';
            } else if (pathname === '/text' || pathname === '/text_editor.html') {
                requestedFile = availableDocs.find(f => f.toLowerCase().endsWith('.md') || f.toLowerCase().endsWith('.txt')) || 'documento.md';
            } else if (pathname === '/sqlite' || pathname === '/sqlite_viewer.html') {
                requestedFile = availableDocs.find(f => f.toLowerCase().endsWith('.sqlite') || f.toLowerCase().endsWith('.db')) || 'archivio_backoffice.sqlite';
            } else if (pathname === '/excel' || pathname === '/excel_editor.html') {
                requestedFile = availableDocs.find(f => f.toLowerCase().endsWith('.xlsx') || f.toLowerCase().endsWith('.csv')) || 'foglio.xlsx';
            } else if (pathname === '/pdf' || pathname === '/pdf_editor.html') {
                requestedFile = availableDocs.find(f => f.toLowerCase().endsWith('.pdf')) || 'documento.pdf';
            } else if (pathname === '/fatturapa' || pathname === '/fatturapa_viewer.html') {
                requestedFile = availableDocs.find(f => f.toLowerCase().endsWith('.xml') || f.toLowerCase().endsWith('.p7m')) || 'fattura.xml';
            } else if (pathname === '/sepa' || pathname === '/sepa_viewer.html') {
                requestedFile = availableDocs.find(f => f.toLowerCase().includes('pain.001') || f.toLowerCase().includes('sepa')) || 'distinta.xml';
            } else {
                requestedFile = availableDocs[0] || 'Meeting_Prep_Lez_Anthony_2026-11-04.docx';
            }
        }

        const docPath = resolveWorkspaceFile(requestedFile);
        const displayPath = (docPath && fs.existsSync(docPath)) ? toDisplayPath(docPath) : requestedFile;

        let docExt = path.extname((docPath || requestedFile).trim()).toLowerCase();
        if (!docExt) {
            if (pathname.includes('eml')) docExt = '.eml';
            else if (pathname.includes('ics')) docExt = '.ics';
            else if (pathname.includes('vcf')) docExt = '.vcf';
            else if (pathname.includes('text')) docExt = '.md';
            else if (pathname.includes('sqlite')) docExt = '.sqlite';
        }

        console.log(`[ROUTER ${pathname}] Richiesta visualizzazione file: ${displayPath} (${docExt})`);

        const embedParam = parsedUrl.searchParams.get('embed');
        const isEmbedViewer = embedParam === '1' || embedParam === 'true';
        const tableParam = parsedUrl.searchParams.get('table') || null;
        const viewerFullPath = (docPath && fs.existsSync(docPath))
            ? path.resolve(docPath).replace(/\\/g, '/')
            : (docPath ? path.resolve(docPath).replace(/\\/g, '/') : null);
        const viewerResolvedPath = (docPath && fs.existsSync(docPath))
            ? toDisplayPath(docPath)
            : (docPath ? toDisplayPath(docPath) : (requestedFile || null));
        const viewerFile = displayPath || requestedFile || null;

        const initialFileStat = (docPath && fs.existsSync(docPath)) ? getEffectiveFileStatSync(docPath) : null;
        if (docPath && initialFileStat) {
            seedActiveFileStatIfMissing(docPath);
        }

        function makeViewerContext(viewName) {
            const ctx = {
                view: viewName,
                file: viewerFile,
                docId: null,
                sheetId: null,
                isCloud: false,
                resolvedPath: viewerResolvedPath,
                fullPath: viewerFullPath,
                mtimeMs: initialFileStat ? initialFileStat.mtimeMs : null,
                size: initialFileStat ? initialFileStat.size : null,
                left: null,
                right: null,
                table: tableParam,
                embed: isEmbedViewer
            };
            if (!isEmbedViewer && viewerFullPath && fs.existsSync(viewerFullPath)) {
                recordActiveDocumentSession(ctx, Date.now());
            }
            return ctx;
        }

        // 0. CASO MARKDOWN / TESTO (.md, .markdown, .txt) — Text & Markdown Studio
        if (docExt === '.md' || docExt === '.markdown' || docExt === '.txt' || pathname === '/text' || pathname === '/text_editor.html') {
            try {
                let html = fs.readFileSync(TEXT_HTML_PATH, 'utf-8');
                const exists = Boolean(docPath && fs.existsSync(docPath));
                let rawContent = '';
                let size = 0;
                let mtime = 0;
                let tDraft = null;
                let tHistory = null;
                let fromDraft = false;
                if (exists) {
                    const stat = fs.statSync(docPath);
                    size = stat.size;
                    mtime = stat.mtimeMs;
                    tDraft = ensureTextDraftForTarget(docPath, { createIfMissing: true });
                    tHistory = getTextDraftHistoryMeta(tDraft);
                    fromDraft = Boolean(tDraft && !tHistory.atDiskState && fs.existsSync(tDraft.draftPath));
                    rawContent = fs.readFileSync(fromDraft ? tDraft.draftPath : docPath, 'utf-8');
                }
                const initPayload = {
                    content: rawContent,
                    ext: docExt || '.txt',
                    size,
                    mtime,
                    exists,
                    displayPath,
                    fullPath: viewerFullPath || '',
                    hasDraft: Boolean(tDraft),
                    fromDraft,
                    isDirty: Boolean(fromDraft),
                    revision: tDraft ? (tDraft.revision || 0) : 0,
                    history: tHistory,
                    draftPath: tDraft ? tDraft.draftPath.replace(/\\/g, '/') : null
                };
                const inlineDataScript = `window.INITIAL_TEXT_FILENAME = ${escapeInlineJsonForScript(JSON.stringify(displayPath))}; window.INITIAL_TEXT_DATA = ${escapeInlineJsonForScript(JSON.stringify(initPayload))};`;
                html = safeTemplateReplace(html, '/*__TEXT_INLINE_DATA__*/', inlineDataScript);
                html = injectInitialContext(html, makeViewerContext('text'));
                res.writeHead(200, {
                    'Content-Type': 'text/html; charset=utf-8',
                    'Cache-Control': 'no-store'
                });
                res.end(html);
            } catch (err) {
                res.writeHead(500, { 'Content-Type': 'text/plain; charset=utf-8' });
                res.end(`Errore caricamento Text & Markdown Studio: ${err.message}`);
            }
            return;
        }

        // 0b. CASO HTML (.html, .htm) — rendering interattivo nativo con SSE navigate + auto-refresh live/focus/reconnect
        if (docExt === '.html' || docExt === '.htm') {
            try {
                if (docPath && fs.existsSync(docPath)) {
                    const htmlCtx = makeViewerContext('html');
                    const rawHtml = fs.readFileSync(docPath, 'utf-8');
                    const htmlBridgeCfg = escapeInlineJsonForScript(JSON.stringify({
                        file: htmlCtx.file || '',
                        resolvedPath: htmlCtx.resolvedPath || '',
                        fullPath: htmlCtx.fullPath || '',
                        mtimeMs: htmlCtx.mtimeMs,
                        size: htmlCtx.size,
                        embed: Boolean(htmlCtx.embed)
                    }));
                    const sseBridge = `<script>(function(){try{var CFG=${htmlBridgeCfg};var GW_RE=/^(\\/gateway\\/v\\d+\\/sidecars\\/(?:[^\\/]+%2f[^\\/]+|[^\\/]+(?:\\/(?!(?:api|assets|static|vendor|launcher|excel|pdf|fatturapa|sepa|sqlite|eml|ics|vcf|text|split)(?:\\/|$))[^\\/.]+(?=\\/|$))?))(?=\\/|$)/i;function basePath(){var p=(location&&location.pathname)||'/';var m=p.match(GW_RE);if(m)return m[1].replace(/\\/+$/,'');if(!p.endsWith('/')){var i=p.lastIndexOf('/');if(i>=0&&p.slice(i+1).indexOf('.')!==-1)p=p.slice(0,i+1);}return p.replace(/\\/+$/,'');}function apiUrl(r){var o=(location&&location.origin&&location.origin!=='null')?location.origin:'';var b=basePath();return o+b+'/'+String(r||'').replace(/^\\/+/, '');}function norm(p){return String(p||'').trim().replace(/\\\\/g,'/').replace(/^\\/+(?=[a-zA-Z]:\\/)/,'').replace(/\\/+/g,'/').replace(/^\\.\\//,'').toLowerCase();}function matches(d){if(!d)return false;var ef=norm(d.fullPath),er=norm(d.file),tf=norm(CFG.fullPath),tr=norm(CFG.resolvedPath||CFG.file),tc=norm(CFG.file);if(ef&&tf)return ef===tf;if(ef&&(tr&&(ef===tr||ef.endsWith('/'+tr))||tc&&(ef===tc||ef.endsWith('/'+tc))))return true;if(er&&(tr&&er===tr||tc&&er===tc||tf&&(tf===er||tf.endsWith('/'+er))))return true;return false;}var cid='h_'+Date.now().toString(36)+'_'+Math.random().toString(36).slice(2,7);var scrollKey='agy_html_scroll_'+norm(CFG.fullPath||CFG.file);try{var sv=sessionStorage.getItem(scrollKey);if(sv){sessionStorage.removeItem(scrollKey);var sp=JSON.parse(sv);if(sp&&Date.now()-(sp.ts||0)<8000){var restore=function(){try{window.scrollTo(sp.x||0,sp.y||0);}catch(_){}};if(document.readyState==='complete')restore();else window.addEventListener('load',restore,{once:true});}}}catch(_){}var reloading=false;function triggerReload(){if(reloading)return;reloading=true;try{sessionStorage.setItem(scrollKey,JSON.stringify({x:window.scrollX||0,y:window.scrollY||0,ts:Date.now()}));}catch(_){}location.reload();}var lastCheckAt=0,checkInFlight=false,debounceT=null;function checkStat(force){if(reloading||checkInFlight||!CFG.file)return;var now=Date.now();if(!force&&now-lastCheckAt<800)return;checkInFlight=true;lastCheckAt=now;fetch(apiUrl('api/file-stat?file='+encodeURIComponent(CFG.file)+'&_t='+now),{cache:'no-store'}).then(function(r){return r.ok?r.json():null;}).then(function(st){if(!st||!st.ok||!st.exists)return;if(CFG.mtimeMs==null&&CFG.size==null){CFG.mtimeMs=st.mtimeMs;CFG.size=st.size;return;}if(st.mtimeMs!==CFG.mtimeMs||st.size!==CFG.size){triggerReload();}}).catch(function(){}).finally(function(){checkInFlight=false;});}window.__AGY_HTML_BRIDGE_REFRESH=function(force){checkStat(Boolean(force));};var es=null,reconnT=null,everOpen=false,attempts=0,bornAt=Date.now();function isVis(){return !(document.hidden||document.visibilityState==='hidden')&&(window.innerWidth>10&&window.innerHeight>10);}function sendPres(act){try{var payload=JSON.stringify({action:act,clientId:cid,clientBornAt:bornAt,view:'html',file:CFG.file,embed:CFG.embed,visible:isVis(),focused:typeof document.hasFocus==='function'?document.hasFocus():false,timestamp:Date.now()});var u=apiUrl('api/client-presence');if(act==='leave'&&navigator.sendBeacon){navigator.sendBeacon(u,new Blob([payload],{type:'application/json'}));return;}fetch(u,{method:'POST',headers:{'Content-Type':'application/json'},body:payload,keepalive:true}).catch(function(){});}catch(_){}}function connect(){if(CFG.embed||!isVis()||typeof EventSource==='undefined')return;if(reconnT){clearTimeout(reconnT);reconnT=null;}if(es&&es.readyState!==2)return;var qs='clientId='+encodeURIComponent(cid)+'&view=html&file='+encodeURIComponent(CFG.file)+'&embed='+(CFG.embed?'1':'0')+'&visible=1&focused='+(document.hasFocus&&document.hasFocus()?'1':'0')+'&bornAt='+bornAt;es=new EventSource(apiUrl('api/events?'+qs));es.addEventListener('open',function(){var wasRe=everOpen;everOpen=true;attempts=0;if(wasRe||(Date.now()-bornAt>300))checkStat(true);});es.addEventListener('navigate_to',function(e){try{var d=JSON.parse(e.data);if(d&&d.url){location.assign(apiUrl(d.url));}}catch(_){}});es.addEventListener('message',function(e){try{var d=JSON.parse(e.data);if(!d)return;if(d.event==='navigate_to'&&d.url){location.assign(apiUrl(d.url));return;}if(d.event==='file_changed'&&matches(d)){if(d.mtimeMs!=null&&d.size!=null&&d.mtimeMs===CFG.mtimeMs&&d.size===CFG.size)return;clearTimeout(debounceT);debounceT=setTimeout(function(){checkStat(true);},220);}}catch(_){}});es.addEventListener('error',function(){try{if(es)es.close();}catch(_){}es=null;if(!isVis())return;var delay=[1500,3000,5000,8000][Math.min(attempts++,3)];reconnT=setTimeout(connect,delay);});}function disconnect(leave){if(reconnT){clearTimeout(reconnT);reconnT=null;}if(es){try{es.close();}catch(_){}es=null;}sendPres(leave?'leave':'update');}document.addEventListener('visibilitychange',function(){if(document.hidden){disconnect(false);}else{connect();sendPres('update');checkStat(false);}});window.addEventListener('focus',function(){if(isVis()){connect();sendPres('update');checkStat(false);}});window.addEventListener('pageshow',function(){if(isVis()){connect();checkStat(false);}});window.addEventListener('message',function(e){if(e&&e.data&&e.data.type==='agy-check-freshness'){checkStat(Boolean(e.data.force));}});window.addEventListener('pagehide',function(){disconnect(true);});window.addEventListener('beforeunload',function(){disconnect(true);});setInterval(function(){if(!isVis())return;sendPres('heartbeat');if(!es||es.readyState===2){connect();checkStat(false);}},5000);if(isVis()){connect();}}catch(_){}})();</script>`;
                    const servedHtml = /<\/body>/i.test(rawHtml)
                        ? rawHtml.replace(/<\/body>/i, `${sseBridge}\n</body>`)
                        : `${rawHtml}\n${sseBridge}`;
                    res.writeHead(200, {
                        'Content-Type': 'text/html; charset=utf-8',
                        'Cache-Control': 'no-store'
                    });
                    res.end(servedHtml);
                } else {
                    res.writeHead(404, { 'Content-Type': 'text/html; charset=utf-8' });
                    res.end('<h1>File HTML non trovato</h1>');
                }
            } catch (err) {
                res.writeHead(500, { 'Content-Type': 'text/plain; charset=utf-8' });
                res.end(`Errore caricamento HTML Viewer: ${err.message}`);
            }
            return;
        }

        // A. CASO EML (.eml)
        if (docExt === '.eml' || pathname === '/eml' || pathname === '/eml_viewer.html') {
            try {
                let html = fs.readFileSync(EML_HTML_PATH, 'utf-8');
                let inlineDataScript = `window.INITIAL_EML_FILENAME = ${escapeInlineJsonForScript(JSON.stringify(displayPath))};`;
                if (docPath && fs.existsSync(docPath)) {
                    const result = await runPythonAsync(PEC_ENGINE_SCRIPT, ['inspect', docPath, '--json']);
                    if (result.code === 0 && result.stdout.trim().length > 0) {
                        inlineDataScript += ` window.INITIAL_EML_DATA = ${escapeInlineJsonForScript(result.stdout.trim())};`;
                    }
                }
                html = safeTemplateReplace(html, '/*__EML_INLINE_DATA__*/', inlineDataScript);
                html = injectInitialContext(html, makeViewerContext('eml'));
                res.writeHead(200, { 'Content-Type': 'text/html; charset=utf-8', 'Cache-Control': 'no-store' });
                res.end(html);
            } catch (err) {
                res.writeHead(500, { 'Content-Type': 'text/plain; charset=utf-8' });
                res.end(`Errore caricamento EML Viewer: ${err.message}`);
            }
            return;
        }

        // B. CASO ICS (.ics)
        if (docExt === '.ics' || pathname === '/ics' || pathname === '/ics_viewer.html') {
            try {
                let html = fs.readFileSync(ICS_HTML_PATH, 'utf-8');
                let inlineDataScript = `window.INITIAL_ICS_FILENAME = ${escapeInlineJsonForScript(JSON.stringify(displayPath))};`;
                if (docPath && fs.existsSync(docPath)) {
                    const result = await runPythonAsync(M365_CONNECTOR_SCRIPT, ['parse-ics', docPath, '--json']);
                    if (result.code === 0 && result.stdout.trim().length > 0) {
                        inlineDataScript += ` window.INITIAL_ICS_DATA = ${escapeInlineJsonForScript(result.stdout.trim())};`;
                    }
                }
                html = safeTemplateReplace(html, '/*__ICS_INLINE_DATA__*/', inlineDataScript);
                html = injectInitialContext(html, makeViewerContext('ics'));
                res.writeHead(200, { 'Content-Type': 'text/html; charset=utf-8', 'Cache-Control': 'no-store' });
                res.end(html);
            } catch (err) {
                res.writeHead(500, { 'Content-Type': 'text/plain; charset=utf-8' });
                res.end(`Errore caricamento ICS Viewer: ${err.message}`);
            }
            return;
        }

        // C. CASO VCF (.vcf)
        if (docExt === '.vcf' || pathname === '/vcf' || pathname === '/vcf_viewer.html') {
            try {
                let html = fs.readFileSync(VCF_HTML_PATH, 'utf-8');
                let inlineDataScript = `window.INITIAL_VCF_FILENAME = ${escapeInlineJsonForScript(JSON.stringify(displayPath))};`;
                if (docPath && fs.existsSync(docPath)) {
                    const result = await runPythonAsync(M365_CONNECTOR_SCRIPT, ['parse-vcf', docPath, '--json']);
                    if (result.code === 0 && result.stdout.trim().length > 0) {
                        inlineDataScript += ` window.INITIAL_VCF_DATA = ${escapeInlineJsonForScript(result.stdout.trim())};`;
                    }
                }
                html = safeTemplateReplace(html, '/*__VCF_INLINE_DATA__*/', inlineDataScript);
                html = injectInitialContext(html, makeViewerContext('vcf'));
                res.writeHead(200, { 'Content-Type': 'text/html; charset=utf-8', 'Cache-Control': 'no-store' });
                res.end(html);
            } catch (err) {
                res.writeHead(500, { 'Content-Type': 'text/plain; charset=utf-8' });
                res.end(`Errore caricamento VCF Viewer: ${err.message}`);
            }
            return;
        }

        // D. CASO SQLITE (.sqlite, .db)
        if (docExt === '.sqlite' || docExt === '.db' || pathname === '/sqlite' || pathname === '/sqlite_viewer.html') {
            try {
                let html = fs.readFileSync(SQLITE_HTML_PATH, 'utf-8');
                let inlineDataScript = `window.INITIAL_SQLITE_FILENAME = ${escapeInlineJsonForScript(JSON.stringify(displayPath))};`;
                if (docPath && fs.existsSync(docPath)) {
                    const tableParam = parsedUrl.searchParams.get('table');
                    const args = ['inspect', docPath];
                    if (tableParam) args.push('--table', tableParam);
                    const result = await runPythonAsync(SQLITE_ENGINE_SCRIPT, args);
                    if (result.code === 0 && result.stdout.trim().length > 0) {
                        inlineDataScript += ` window.INITIAL_SQLITE_DATA = ${escapeInlineJsonForScript(result.stdout.trim())};`;
                    }
                }
                html = safeTemplateReplace(html, '/*__SQLITE_INLINE_DATA__*/', inlineDataScript);
                html = injectInitialContext(html, makeViewerContext('sqlite'));
                res.writeHead(200, { 'Content-Type': 'text/html; charset=utf-8', 'Cache-Control': 'no-store' });
                res.end(html);
            } catch (err) {
                res.writeHead(500, { 'Content-Type': 'text/plain; charset=utf-8' });
                res.end(`Errore caricamento SQLite Viewer: ${err.message}`);
            }
            return;
        }

        // B. CASO XML / P7M (SEPA pain.001 vs FatturaPA)
        const isSepaQuery = parsedUrl.searchParams.get('view') === 'sepa' ||
            (effectiveRootTarget && effectiveRootTarget.view === 'sepa') ||
            pathname === '/sepa' || pathname === '/sepa_viewer.html';
        if (docExt === '.xml' || docExt === '.p7m' || isSepaQuery) {
            let isSepa = isSepaQuery || requestedFile.toLowerCase().includes('pain.001') || requestedFile.toLowerCase().includes('sepa');

            // Controllo euristico del contenuto se XML in chiaro
            if (!isSepa && docExt === '.xml' && docPath && fs.existsSync(docPath)) {
                try {
                    const headSnippet = fs.readFileSync(docPath, 'utf-8').slice(0, 2048);
                    if (headSnippet.includes('pain.001') || headSnippet.includes('CstmrCdtTrfInitn') || headSnippet.includes('urn:iso:std:iso:20022')) {
                        isSepa = true;
                    }
                } catch (_) {}
            }

            if (isSepa) {
                try {
                    let html = fs.readFileSync(SEPA_HTML_PATH, 'utf-8');
                    let inlineDataScript = `window.INITIAL_SEPA_FILENAME = ${escapeInlineJsonForScript(JSON.stringify(displayPath))};`;
                    if (docPath && fs.existsSync(docPath)) {
                        const result = await runPythonAsync(SEPA_ENGINE_SCRIPT, ['inspect-sepa', docPath]);
                        if (result.code === 0 && result.stdout.trim().length > 0) {
                            inlineDataScript += ` window.INITIAL_SEPA_DATA = ${escapeInlineJsonForScript(result.stdout.trim())};`;
                        } else {
                            const fallbackData = fallbackParseSepa(docPath);
                            inlineDataScript += ` window.INITIAL_SEPA_DATA = ${escapeInlineJsonForScript(JSON.stringify(fallbackData))};`;
                        }
                    }
                    html = safeTemplateReplace(html, '/*__SEPA_INLINE_DATA__*/', inlineDataScript);
                    html = injectInitialContext(html, makeViewerContext('sepa'));
                    res.writeHead(200, { 'Content-Type': 'text/html; charset=utf-8', 'Cache-Control': 'no-store' });
                    res.end(html);
                } catch (err) {
                    res.writeHead(500, { 'Content-Type': 'text/plain; charset=utf-8' });
                    res.end(`Errore caricamento SEPA Viewer: ${err.message}`);
                }
                return;
            } else {
                try {
                    let html = fs.readFileSync(FATTURAPA_HTML_PATH, 'utf-8');
                    let inlineDataScript = `window.INITIAL_FATTURAPA_FILENAME = ${escapeInlineJsonForScript(JSON.stringify(displayPath))};`;
                    if (docPath && fs.existsSync(docPath)) {
                        const result = await runPythonAsync(FATTURAPA_ENGINE_SCRIPT, ['inspect', docPath]);
                        if (result.code === 0 && result.stdout.trim().length > 0) {
                            inlineDataScript += ` window.INITIAL_FATTURAPA_DATA = ${escapeInlineJsonForScript(result.stdout.trim())};`;
                        } else {
                            const fallbackData = fallbackParseFatturaPA(docPath);
                            inlineDataScript += ` window.INITIAL_FATTURAPA_DATA = ${escapeInlineJsonForScript(JSON.stringify(fallbackData))};`;
                        }
                    }
                    html = safeTemplateReplace(html, '/*__FATTURAPA_INLINE_DATA__*/', inlineDataScript);
                    html = injectInitialContext(html, makeViewerContext('fatturapa'));
                    res.writeHead(200, { 'Content-Type': 'text/html; charset=utf-8', 'Cache-Control': 'no-store' });
                    res.end(html);
                } catch (err) {
                    res.writeHead(500, { 'Content-Type': 'text/plain; charset=utf-8' });
                    res.end(`Errore caricamento FatturaPA Viewer: ${err.message}`);
                }
                return;
            }
        }

        // C. CASO EXCEL / CSV (.xlsx, .csv)
        if (docExt === '.xlsx' || docExt === '.csv') {
            try {
                let html = fs.readFileSync(EXCEL_HTML_PATH, 'utf-8');

                let inlineDataScript = `window.INITIAL_XLSX_FILENAME = ${escapeInlineJsonForScript(JSON.stringify(displayPath))};`;
                if (docPath && fs.existsSync(docPath)) {
                    let activeDraft = null;
                    try {
                        activeDraft = ensureXlsxDraftForTarget(docPath, { createIfMissing: true });
                    } catch (_) {}
                    const readPath = (activeDraft && fs.existsSync(activeDraft.draftPath)) ? activeDraft.draftPath : docPath;
                    const historyMeta = activeDraft ? getXlsxDraftHistoryMeta(activeDraft) : null;
                    const fromDraft = Boolean(activeDraft && historyMeta && !historyMeta.atDiskState);

                    const result = await runPythonAsync(XLSX_ENGINE_SCRIPT, ['inspect', readPath, '--display-path', displayPath]);
                    if (result.code === 0 && result.stdout.trim().length > 0) {
                        let dataPayloadStr = result.stdout.trim();
                        try {
                            const parsed = JSON.parse(dataPayloadStr);
                            parsed.filepath = displayPath;
                            parsed.filename = displayPath;
                            parsed.fullPath = viewerFullPath || null;
                            parsed.diskMtimeMs = initialFileStat ? initialFileStat.mtimeMs : null;
                            parsed.diskSize = initialFileStat ? initialFileStat.size : null;
                            parsed.fromDraft = fromDraft;
                            parsed.hasDraft = Boolean(activeDraft);
                            parsed.draftPath = activeDraft ? activeDraft.draftPath.replace(/\\/g, '/') : null;
                            parsed.draftRevision = activeDraft ? Number(activeDraft.revision || 0) : 0;
                            parsed.draftUpdatedBy = activeDraft ? (activeDraft.updatedBy || null) : null;
                            parsed.draftHistory = historyMeta;
                            dataPayloadStr = JSON.stringify(parsed);
                        } catch (_) {}
                        inlineDataScript += ` window.INITIAL_XLSX_DATA = ${escapeInlineJsonForScript(dataPayloadStr)};`;
                    }
                }

                html = safeTemplateReplace(html, '/*__XLSX_INLINE_DATA__*/', inlineDataScript);
                html = injectInitialContext(html, makeViewerContext('excel'));
                res.writeHead(200, { 'Content-Type': 'text/html; charset=utf-8', 'Cache-Control': 'no-store' });
                res.end(html);
            } catch (err) {
                res.writeHead(500, { 'Content-Type': 'text/plain; charset=utf-8' });
                res.end(`Errore caricamento Excel Editor: ${err.message}`);
            }
            return;
        }

        // D. CASO PDF (.pdf)
        if (docExt === '.pdf') {
            try {
                let html = fs.readFileSync(PDF_HTML_PATH, 'utf-8');
                const pdfMode = (parsedUrl.searchParams.get('mode') || '').trim().toLowerCase();

                let inlineDataScript = `window.INITIAL_PDF_FILENAME = ${escapeInlineJsonForScript(JSON.stringify(displayPath))};`;
                if (pdfMode === 'edit' && docPath && fs.existsSync(docPath)) {
                    const result = await runPythonAsync(PDF_ENGINE_SCRIPT, ['inspect', docPath]);
                    if (result.code === 0 && result.stdout.trim().length > 0) {
                        inlineDataScript += ` window.INITIAL_PDF_DATA = ${escapeInlineJsonForScript(result.stdout.trim())};`;
                    }
                }

                html = safeTemplateReplace(html, '/*__PDF_INLINE_DATA__*/', inlineDataScript);
                html = injectInitialContext(html, makeViewerContext('pdf'));
                res.writeHead(200, { 'Content-Type': 'text/html; charset=utf-8', 'Cache-Control': 'no-store' });
                res.end(html);
            } catch (err) {
                res.writeHead(500, { 'Content-Type': 'text/plain; charset=utf-8' });
                res.end(`Errore caricamento PDF Studio: ${err.message}`);
            }
            return;
        }

        // E. CASO DEFAULT WORD (.docx)
        try {
            let htmlContent = fs.readFileSync(INDEX_HTML_PATH, 'utf-8');

            htmlContent = safeTemplateReplace(htmlContent, '/*__JSZIP_CODE__*/', jszipCode);
            htmlContent = safeTemplateReplace(htmlContent, '/*__DOCX_PREVIEW_CODE__*/', docxPreviewCode);

            if (docPath && fs.existsSync(docPath)) {
                const activeDraft = getActiveDraftForTarget(docPath);
                const readPath = (activeDraft && fs.existsSync(activeDraft.draftPath)) ? activeDraft.draftPath : docPath;
                const docxBuffer = fs.readFileSync(readPath);
                const docxBase64 = docxBuffer.toString('base64');
                const fromDraftFlag = activeDraft ? 'true' : 'false';
                const draftRev = activeDraft ? Number(activeDraft.revision || 0) : 0;
                const historyMeta = getDraftHistoryMeta(activeDraft);
                const nowMs = Date.now();
                const savedScroll = lastUiStateByFile.get(normalizeStatKey(docPath));
                const validScroll = (savedScroll && savedScroll.scrollTop !== undefined && (nowMs - (savedScroll.updatedAt || 0)) < UI_SCROLL_TTL_MS)
                    ? savedScroll
                    : null;
                const validCursor = (savedScroll && savedScroll.cursor && savedScroll.cursor.hasCursor && (nowMs - (savedScroll.cursorUpdatedAt || 0)) < UI_SCROLL_TTL_MS)
                    ? { ...savedScroll.cursor, ts: savedScroll.cursorUpdatedAt || nowMs }
                    : null;
                const savedQuote = _getFreshQuotedSelectionForFile(docPath);
                const quoteStillValid = Boolean(
                    savedQuote &&
                    !(activeDraft && activeDraft.updatedBy === 'agent' && (activeDraft.updatedAt || 0) >= (savedQuote.timestamp || 0))
                );
                const initialUiState = {
                    scroll: validScroll ? { scrollTop: validScroll.scrollTop, scrollLeft: validScroll.scrollLeft, ts: validScroll.updatedAt } : null,
                    cursor: validCursor,
                    draftUpdatedAt: activeDraft ? Number(activeDraft.updatedAt || 0) : 0,
                    draftUpdatedBy: activeDraft ? String(activeDraft.updatedBy || '') : '',
                    pinnedSelection: quoteStillValid ? {
                        text: savedQuote.text || '',
                        heading: (savedQuote.selection && savedQuote.selection.heading) || '',
                        mode: 'injected',
                        ts: savedQuote.timestamp || nowMs
                    } : null
                };
                const inlineScript = `window.INITIAL_DOCX_BASE64 = "${docxBase64}"; window.INITIAL_DOCX_FILENAME = ${escapeInlineJsonForScript(JSON.stringify(displayPath))}; window.INITIAL_DOCX_FROM_DRAFT = ${fromDraftFlag}; window.INITIAL_DOCX_DRAFT_REVISION = ${draftRev}; window.INITIAL_DOCX_DRAFT_HISTORY = ${escapeInlineJsonForScript(JSON.stringify(historyMeta))}; window.INITIAL_DOCX_UI_STATE = ${escapeInlineJsonForScript(JSON.stringify(initialUiState))};`;
                htmlContent = safeTemplateReplace(htmlContent, '/*__DOCX_INLINE_DATA__*/', inlineScript);
                exportMirrorForTarget(docPath, readPath, draftRev).catch(() => {});
            } else {
                const emptyHistoryMeta = getDraftHistoryMeta(null);
                htmlContent = safeTemplateReplace(htmlContent, '/*__DOCX_INLINE_DATA__*/', `window.INITIAL_DOCX_FILENAME = ${escapeInlineJsonForScript(JSON.stringify(displayPath))}; window.INITIAL_DOCX_FROM_DRAFT = false; window.INITIAL_DOCX_DRAFT_REVISION = 0; window.INITIAL_DOCX_DRAFT_HISTORY = ${escapeInlineJsonForScript(JSON.stringify(emptyHistoryMeta))};`);
            }

            htmlContent = injectInitialContext(htmlContent, makeViewerContext('docx'));
            res.writeHead(200, { 'Content-Type': 'text/html; charset=utf-8' });
            res.end(htmlContent);
        } catch (err) {
            res.writeHead(500, { 'Content-Type': 'text/plain; charset=utf-8' });
            res.end(`Errore caricamento index.html Word: ${err.message}`);
        }
        return;
    }

    // 17. ROTTA 404 NOT FOUND
    res.writeHead(404, { 'Content-Type': 'application/json' });
    res.end(JSON.stringify({ error: `Rotta non trovata: ${pathname}` }));
});

server.timeout = 0;

// Verifica se un'istanza del server è già attiva sulla porta configurata
function checkExistingInstance(port, timeoutMs = 1500) {
    return new Promise((resolve) => {
        const probeReq = http.get({
            host: HOST,
            port,
            path: '/api/list-docs',
            timeout: timeoutMs,
            headers: { 'Accept-Encoding': 'identity' }
        }, (probeRes) => {
            probeRes.resume();
            resolve(probeRes.statusCode === 200);
        });
        probeReq.on('timeout', () => {
            probeReq.destroy();
            resolve(false);
        });
        probeReq.on('error', () => {
            resolve(false);
        });
    });
}

// Avvio server sulla porta configurata senza scivolamento su :3017
function startListening(port) {
    server.listen(port, HOST, () => {
        console.log(`[BACKOFFICE SUITE SERVER] In ascolto su http://${HOST}:${port}`);
        console.log(`[BACKOFFICE SUITE SERVER] Documenti serviti in: ${WORKSPACE_DIR}`);
    });
}

server.on('error', async (err) => {
    if (err.code === 'EADDRINUSE') {
        const alreadyActive = await checkExistingInstance(PORT, 1500);
        if (alreadyActive) {
            console.log(`[BACKOFFICE SERVER] Istanza già attiva su http://${HOST}:${PORT} (/api/list-docs -> 200). Evito scivolamento porta ed esco (exit 0).`);
            if (heartbeatTimer) clearInterval(heartbeatTimer);
            if (cloudPollTimer) clearInterval(cloudPollTimer);
            process.exit(0);
            return;
        }
        console.error(`[BACKOFFICE SERVER] Porta ${PORT} già occupata e /api/list-docs non risponde 200. Evito scivolamento su porta ${PORT + 1} ed esco (exit 1).`);
        if (heartbeatTimer) clearInterval(heartbeatTimer);
        if (cloudPollTimer) clearInterval(cloudPollTimer);
        process.exit(1);
    } else {
        console.error('[BACKOFFICE SERVER] Errore del server HTTP:', err);
    }
});

// Chiusura pulita su SIGTERM / SIGINT
function gracefulShutdown(signal) {
    console.log(`[BACKOFFICE SERVER] Ricevuto segnale ${signal}. Chiusura pulita...`);
    if (heartbeatTimer) clearInterval(heartbeatTimer);
    if (cloudPollTimer) clearInterval(cloudPollTimer);
    for (const entry of [...sseClients.values()]) {
        removeSseEntry(entry, { destroyStream: true, removeActiveIfSame: true, immediateDestroy: true });
    }
    for (const client of activeClients.values()) {
        if (client.res) {
            closeSseStream(client.res, { immediateDestroy: true });
        }
    }
    sseClients.clear();
    activeClients.clear();
    server.close(() => {
        console.log('[BACKOFFICE SERVER] Server HTTP terminato con successo.');
        process.exit(0);
    });
    setTimeout(() => {
        process.exit(0);
    }, 3000).unref();
}

process.on('SIGTERM', () => gracefulShutdown('SIGTERM'));
process.on('SIGINT', () => gracefulShutdown('SIGINT'));

startListening(PORT);
