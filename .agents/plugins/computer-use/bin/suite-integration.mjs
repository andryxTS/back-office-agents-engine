/**
 * Back-Office Suite Optional Integration Module (Port :3016 + FTS5)
 * Zero external npm dependencies. Strictly uses port :3016 only.
 * Loaded by mcp-server.mjs when cu_observe uses include_suite=true or include_status=true.
 */

import { execFile } from 'node:child_process';
import fs from 'node:fs';
import http from 'node:http';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);

const SUITE_ACTIVE_CONTEXT_URL = 'http://127.0.0.1:3016/api/active-context';
const SUITE_LIST_DOCS_URL = 'http://127.0.0.1:3016/api/list-docs?meta=1';

const SIDECAR_DOC_REF_KEYS = [
  'fullPath',
  'resolvedPath',
  'file',
  'left',
  'right',
  'gdoc',
  'gsheet',
  'docId',
  'sheetId'
];

const KEEP_FALSE_SIDECAR_KEYS = new Set(['ok', 'focus_stolen', 'reachable']);

function compactSidecarValue(val, { stripFalse = false } = {}) {
  if (val === null || val === undefined || val === '') {
    return undefined;
  }
  if (Array.isArray(val)) {
    const mapped = [];
    for (const item of val) {
      if (item && typeof item === 'object') {
        const cleaned = compactSidecarValue(item, { stripFalse });
        if (cleaned !== undefined) mapped.push(cleaned);
      } else if (item !== undefined) {
        mapped.push(item);
      }
    }
    return mapped.length > 0 ? mapped : undefined;
  }
  if (typeof val === 'object') {
    const out = {};
    for (const [k, v] of Object.entries(val)) {
      if (v === false && stripFalse && !KEEP_FALSE_SIDECAR_KEYS.has(k)) {
        continue;
      }
      const cleaned = compactSidecarValue(v, { stripFalse });
      if (cleaned !== undefined) {
        out[k] = cleaned;
      }
    }
    return Object.keys(out).length > 0 ? out : undefined;
  }
  return val;
}

function buildResolvedDocEntry(cand, resolvedPath, source) {
  const entry = {
    candidate_name: cand.candidate_name,
    resolved_path: resolvedPath,
    resolution_source: source
  };
  if (cand.hwnd !== null && cand.hwnd !== undefined && cand.hwnd !== '') entry.hwnd = cand.hwnd;
  if (cand.process_name) entry.process_name = cand.process_name;
  if (cand.window_title) entry.window_title = cand.window_title;
  if (cand.z_index !== null && cand.z_index !== undefined) entry.z_index = cand.z_index;
  return entry;
}

/**
 * Performs a fast HTTP GET expecting JSON with strict timeout. Never throws.
 */
function httpGetJson(url, timeoutMs = 500) {
  const t0 = Date.now();
  return new Promise((resolve) => {
    let settled = false;
    const finish = (res) => {
      if (settled) return;
      settled = true;
      resolve({ ...res, timingMs: Date.now() - t0 });
    };

    let req;
    const timer = setTimeout(() => {
      try {
        if (req) req.destroy(new Error(`HTTP timeout after ${timeoutMs}ms`));
      } catch (_e) {}
      finish({ ok: false, status: null, data: null, error: `Timeout after ${timeoutMs}ms` });
    }, timeoutMs);

    try {
      req = http.get(
        url,
        {
          headers: { Accept: 'application/json' },
          timeout: timeoutMs
        },
        (res) => {
          const chunks = [];
          res.on('data', (chunk) => chunks.push(chunk));
          res.on('end', () => {
            clearTimeout(timer);
            const raw = Buffer.concat(chunks).toString('utf8');
            if (res.statusCode < 200 || res.statusCode >= 300) {
              finish({
                ok: false,
                status: res.statusCode,
                data: null,
                error: `HTTP ${res.statusCode}`
              });
              return;
            }
            try {
              const parsed = JSON.parse(raw);
              finish({ ok: true, status: res.statusCode, data: parsed, error: null });
            } catch (parseErr) {
              finish({
                ok: false,
                status: res.statusCode,
                data: null,
                error: `Invalid JSON: ${parseErr.message}`
              });
            }
          });
        }
      );

      req.on('error', (err) => {
        clearTimeout(timer);
        finish({ ok: false, status: null, data: null, error: err.message });
      });

      req.on('timeout', () => {
        clearTimeout(timer);
        try { req.destroy(); } catch (_e) {}
        finish({ ok: false, status: null, data: null, error: `Socket timeout after ${timeoutMs}ms` });
      });
    } catch (err) {
      clearTimeout(timer);
      finish({ ok: false, status: null, data: null, error: err.message });
    }
  });
}

function extractSidecarDocRefs(client) {
  if (!client || typeof client !== 'object' || Array.isArray(client)) {
    return [];
  }
  const refs = [];
  for (const key of SIDECAR_DOC_REF_KEYS) {
    const val = client[key];
    if (typeof val === 'string' && val.trim().length > 0) {
      refs.push([key, val.trim()]);
    }
  }
  return refs;
}

function isValidActiveSidecarClient(client) {
  if (!client || typeof client !== 'object' || Array.isArray(client)) {
    return false;
  }
  if (client.visible !== true) {
    return false;
  }
  if (client.embed === true) {
    return false;
  }
  const view = String(client.view || '').trim().toLowerCase();
  if (view === 'launcher') {
    return false;
  }
  return extractSidecarDocRefs(client).length > 0;
}

function pickBestSidecarClient(payload) {
  if (!payload || typeof payload !== 'object' || !payload.isOpen) {
    return null;
  }
  if (isValidActiveSidecarClient(payload.activeClient)) {
    return payload.activeClient;
  }
  if (Array.isArray(payload.clients)) {
    const valid = payload.clients.filter(isValidActiveSidecarClient);
    if (valid.length > 0) {
      valid.sort((a, b) => {
        const focusDiff = (b.focused ? 1 : 0) - (a.focused ? 1 : 0);
        if (focusDiff !== 0) return focusDiff;
        return (Number(b.lastSeenAt) || 0) - (Number(a.lastSeenAt) || 0);
      });
      return valid[0];
    }
  }
  return null;
}

function matchCandidateName(candidate, filePathOrName) {
  if (!candidate || !filePathOrName) return false;
  const base = path.basename(String(filePathOrName));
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

function normalizeCandidateItem(item) {
  if (typeof item === 'string') {
    const trimmed = item.trim();
    return trimmed
      ? {
          hwnd: null,
          process_name: null,
          window_title: trimmed,
          candidate_name: trimmed,
          z_index: null
        }
      : null;
  }
  if (item && typeof item === 'object') {
    const candidateName = String(
      item.candidate_name || item.candidate || item.name || item.window_title || item.title || ''
    ).trim();
    if (!candidateName) return null;
    return {
      hwnd: item.hwnd ?? null,
      process_name: item.process_name ?? item.process ?? null,
      window_title: item.window_title ?? item.title ?? candidateName,
      candidate_name: candidateName,
      z_index: item.z_index ?? null
    };
  }
  return null;
}

function findSuiteWorkspaceRoot(explicitRoot) {
  if (explicitRoot && fs.existsSync(explicitRoot)) {
    return path.resolve(explicitRoot);
  }
  let dir = path.resolve(__dirname, '..');
  for (let i = 0; i < 6; i++) {
    if (
      fs.existsSync(path.join(dir, 'utente', 'data', 'nas_search_index.sqlite')) ||
      fs.existsSync(path.join(dir, 'tools', 'nas_search.py')) ||
      fs.existsSync(path.join(dir, 'AGENTS.md'))
    ) {
      return dir;
    }
    const parent = path.dirname(dir);
    if (parent === dir) break;
    dir = parent;
  }
  return path.resolve(process.cwd());
}

function resolveFts5DbPath(workspaceRoot) {
  const root = findSuiteWorkspaceRoot(workspaceRoot);
  const candidates = [
    path.join(root, 'utente', 'data', 'nas_search_index.sqlite'),
    path.join(root, 'data', 'nas_search_index.sqlite'),
    path.join(root, 'nas_search_index.sqlite')
  ];
  for (const p of candidates) {
    if (fs.existsSync(p)) {
      return p;
    }
  }
  return null;
}

/**
 * Tier 1 Fast-Path: queries ONLY http://127.0.0.1:3016/api/active-context.
 * Returns a Tier 1 structure compatible with os_vision.py (`resolved_documents`).
 */
export async function probeSuiteSidecarTier1(timeoutMs = 500) {
  const res = await httpGetJson(SUITE_ACTIVE_CONTEXT_URL, timeoutMs);
  const payload = res.ok && res.data && typeof res.data === 'object' ? res.data : null;
  const ac = payload && typeof payload.activeClient === 'object' ? payload.activeClient : null;

  const portInfo = { reachable: res.ok };
  if (payload?.isOpen) portInfo.is_open = true;
  if (ac?.view) portInfo.active_view = ac.view;
  const activeFile = ac ? ac.fullPath || ac.resolvedPath || ac.file : null;
  if (activeFile) portInfo.active_file = activeFile;
  if (res.error) portInfo.error = res.error;
  const portSummary = { '3016': portInfo };

  const client = payload ? pickBestSidecarClient(payload) : null;
  if (!client) {
    return {
      hit: false,
      timing_ms: res.timingMs,
      tier1_sidecar: {
        timing_ms: res.timingMs,
        ports: portSummary
      },
      resolved_documents: []
    };
  }

  const srcLabel = 'tier1_sidecar_3016';
  const resolvedDocs = [];

  const primaryPath = client.fullPath || client.resolvedPath || client.file;
  if (typeof primaryPath === 'string' && primaryPath.trim()) {
    const cleanPrimary = primaryPath.trim();
    const docEntry = {
      process_name: 'sidecar:3016',
      window_title: `Back-Office Suite :3016 (${client.view || 'doc'})`,
      candidate_name: path.basename(cleanPrimary.replace(/\//g, path.sep)),
      resolved_path: cleanPrimary,
      resolution_source: srcLabel,
      z_index: 0
    };
    if (client.workingPath && client.workingPath !== cleanPrimary) {
      docEntry.working_path = client.workingPath;
      docEntry.has_draft = Boolean(client.hasDraft);
    }
    resolvedDocs.push(docEntry);
  }

  for (const splitKey of ['left', 'right']) {
    const sval = client[splitKey];
    if (typeof sval === 'string' && sval.trim()) {
      const cleanSplit = sval.trim();
      resolvedDocs.push({
        process_name: 'sidecar:3016',
        window_title: `Split-View ${splitKey} :3016`,
        candidate_name: path.basename(cleanSplit.replace(/\//g, path.sep)),
        resolved_path: cleanSplit,
        resolution_source: srcLabel,
        z_index: 0
      });
    }
  }

  for (const cloudKey of ['gdoc', 'gsheet', 'docId', 'sheetId']) {
    const cval = client[cloudKey];
    if (typeof cval === 'string' && cval.trim() && resolvedDocs.length === 0) {
      const cleanCloud = cval.trim();
      resolvedDocs.push({
        process_name: 'sidecar:3016',
        window_title: `Cloud Suite :3016 (${cloudKey})`,
        candidate_name: cleanCloud,
        resolved_path: cleanCloud,
        resolution_source: srcLabel,
        z_index: 0
      });
    }
  }

  const docLabel = primaryPath || (resolvedDocs[0] ? resolvedDocs[0].resolved_path : client.view);
  const draftTag = client.hasDraft ? ', draft=true' : '';
  const selText = client.editorState && client.editorState.selection && client.editorState.selection.hasSelection
    ? String(client.editorState.selection.text || '').replace(/\s+/g, ' ').trim().slice(0, 60)
    : '';
  const selTag = selText ? `, selected="${selText}"` : '';
  const summary = `Tier 1 :3016 (${client.view || 'doc'}): ${docLabel} [focused=${Boolean(client.focused)}${draftTag}${selTag}, ${res.timingMs}ms]`;

  const tier1Sidecar = compactSidecarValue(
    {
      matched_port: 3016,
      selected_client: client,
      ports: portSummary
    },
    { stripFalse: true }
  );

  return {
    hit: true,
    timing_ms: res.timingMs,
    tier_used: 'tier1_suite_sidecar',
    tier1_sidecar: tier1Sidecar,
    resolved_documents: resolvedDocs,
    summary
  };
}

/**
 * Queries GET http://127.0.0.1:3016/api/list-docs?meta=1 and matches candidate_titles.
 * Accepts either fetchSuiteDocsIndex(timeoutMs, candidateTitles) or fetchSuiteDocsIndex(candidateTitles, timeoutMs).
 */
export async function fetchSuiteDocsIndex(timeoutMsOrCandidates = 500, maybeCandidates = []) {
  let timeoutMs = 500;
  let candidateTitles = [];

  if (Array.isArray(timeoutMsOrCandidates)) {
    candidateTitles = timeoutMsOrCandidates;
    if (typeof maybeCandidates === 'number') {
      timeoutMs = maybeCandidates;
    }
  } else {
    if (typeof timeoutMsOrCandidates === 'number' && timeoutMsOrCandidates > 0) {
      timeoutMs = timeoutMsOrCandidates;
    }
    if (Array.isArray(maybeCandidates)) {
      candidateTitles = maybeCandidates;
    }
  }

  const res = await httpGetJson(SUITE_LIST_DOCS_URL, timeoutMs);
  const files = res.ok && res.data && Array.isArray(res.data.files) ? res.data.files : [];
  const matches = [];

  if (files.length > 0 && candidateTitles.length > 0) {
    for (const rawCand of candidateTitles) {
      const cand = normalizeCandidateItem(rawCand);
      if (!cand) continue;

      for (const entry of files) {
        if (!entry || typeof entry !== 'object') continue;
        const fullP = entry.fullPath || entry.path;
        const name = entry.name || (fullP ? path.basename(String(fullP)) : '');
        if (fullP && name && matchCandidateName(cand.candidate_name, name)) {
          try {
            if (fs.existsSync(fullP) && fs.statSync(fullP).isFile()) {
              matches.push(buildResolvedDocEntry(cand, fullP, 'sidecar_index'));
              break;
            }
          } catch (_e) {}
        }
      }
    }
  }

  const result = {
    ok: res.ok,
    timing_ms: res.timingMs,
    files_count: files.length,
    files,
    matches
  };
  if (res.error) result.error = res.error;
  return result;
}

/**
 * Searches utente/data/nas_search_index.sqlite in read-only mode via Python stdlib sqlite3
 * (with FTS5 + LIKE fallback) to resolve partial document names.
 */
export function searchSuiteFts5(candidates, workspaceRoot, timeoutMs = 1500) {
  const t0 = Date.now();
  const normalized = (Array.isArray(candidates) ? candidates : [])
    .map(normalizeCandidateItem)
    .filter(Boolean);

  if (normalized.length === 0) {
    return Promise.resolve({
      ok: true,
      matches: [],
      timing_ms: Date.now() - t0
    });
  }

  const dbPath = resolveFts5DbPath(workspaceRoot);
  if (!dbPath) {
    return Promise.resolve({
      ok: false,
      matches: [],
      error: 'nas_search_index.sqlite not found',
      timing_ms: Date.now() - t0
    });
  }

  const pyScript = `
import json, os, sqlite3, sys, urllib.request
db_path = sys.argv[1]
candidates = json.loads(sys.argv[2])
out = {}
conn = None
try:
    uri = "file:" + urllib.request.pathname2url(db_path) + "?mode=ro"
    try:
        conn = sqlite3.connect(uri, uri=True, timeout=1.0)
    except Exception:
        conn = sqlite3.connect(db_path, timeout=1.0)
    conn.row_factory = sqlite3.Row
    for cand in candidates:
        if not cand or cand in out:
            continue
        hit = None
        rows = conn.execute(
            "SELECT abspath, filename FROM indexed_files WHERE lower(filename) = lower(?) LIMIT 10",
            (cand,),
        ).fetchall()
        for r in rows:
            ap = r["abspath"]
            if ap and os.path.isfile(ap):
                hit = ap
                break
        if not hit and not os.path.splitext(cand)[1]:
            rows = conn.execute(
                "SELECT abspath, filename FROM indexed_files WHERE lower(filename) LIKE lower(?) LIMIT 10",
                (cand + ".%",),
            ).fetchall()
            for r in rows:
                ap = r["abspath"]
                if ap and os.path.isfile(ap):
                    stem = os.path.splitext(os.path.basename(ap))[0].lower()
                    if stem == cand.lower():
                        hit = ap
                        break
        if not hit:
            try:
                tokens = [t.strip().replace('"', '""') for t in cand.split() if t.strip()]
                if tokens:
                    fts_q = " ".join('"' + t + '"' for t in tokens)
                    rows = conn.execute(
                        "SELECT f.abspath, f.filename FROM docs_fts JOIN indexed_files f ON f.id = CAST(docs_fts.doc_id AS INTEGER) WHERE docs_fts MATCH ? LIMIT 10",
                        (fts_q,),
                    ).fetchall()
                    for r in rows:
                        ap = r["abspath"]
                        if ap and os.path.isfile(ap):
                            hit = ap
                            break
            except Exception:
                pass
        if not hit:
            rows = conn.execute(
                "SELECT abspath, filename FROM indexed_files WHERE lower(filename) LIKE lower(?) LIMIT 10",
                ("%" + cand + "%",),
            ).fetchall()
            for r in rows:
                ap = r["abspath"]
                if ap and os.path.isfile(ap):
                    hit = ap
                    break
        if hit:
            out[cand] = hit
    print(json.dumps({"ok": True, "matches": out}, ensure_ascii=False))
except Exception as exc:
    print(json.dumps({"ok": False, "error": str(exc), "matches": {}}, ensure_ascii=False))
finally:
    if conn is not None:
        try:
            conn.close()
        except Exception:
            pass
`.trim();

  const candNames = Array.from(new Set(normalized.map((c) => c.candidate_name)));

  return new Promise((resolve) => {
    execFile(
      'python',
      ['-c', pyScript, dbPath, JSON.stringify(candNames)],
      {
        encoding: 'utf8',
        timeout: timeoutMs,
        windowsHide: true
      },
      (err, stdout, stderr) => {
        if (err) {
          resolve({
            ok: false,
            db_path: dbPath,
            matches: [],
            error: err.message || stderr || 'python sqlite3 query failed',
            timing_ms: Date.now() - t0
          });
          return;
        }
        try {
          const parsed = JSON.parse((stdout || '{}').trim());
          const matchMap = parsed.matches || {};
          const matches = [];
          for (const cand of normalized) {
            const resolvedPath = matchMap[cand.candidate_name];
            if (resolvedPath) {
              matches.push(buildResolvedDocEntry(cand, resolvedPath, 'fts5_index'));
            }
          }
          const out = {
            ok: Boolean(parsed.ok),
            db_path: dbPath,
            matches,
            timing_ms: Date.now() - t0
          };
          if (parsed.error) out.error = parsed.error;
          resolve(out);
        } catch (parseErr) {
          resolve({
            ok: false,
            db_path: dbPath,
            matches: [],
            error: parseErr.message,
            timing_ms: Date.now() - t0
          });
        }
      }
    );
  });
}

/**
 * Quickly checks whether Back-Office Suite integration is available
 * (either utente/data/nas_search_index.sqlite exists or :3016 responds).
 */
export async function isSuiteAvailable(workspaceRoot) {
  if (resolveFts5DbPath(workspaceRoot)) {
    return true;
  }
  const probe = await httpGetJson(SUITE_ACTIVE_CONTEXT_URL, 250);
  return probe.ok;
}
