/**
 * Web App Background Advisor for cu_observe (Zero external npm dependencies).
 * Reads <ENGINE_ROOT>/config/web_apps_registry.json + <USER_ROOT>/config/web_apps_user.json
 * (cached by mtime) and evaluates open browser windows in browser_and_viewer_context.
 */

import fs from 'node:fs';
import http from 'node:http';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);

const fileCache = new Map();

function readJsonCached(filePath) {
  if (!filePath) return null;
  try {
    const st = fs.statSync(filePath);
    if (!st.isFile()) return null;
    const prev = fileCache.get(filePath);
    if (prev && prev.mtimeMs === st.mtimeMs) {
      return prev.data;
    }
    const raw = fs.readFileSync(filePath, 'utf8');
    const data = JSON.parse(raw);
    fileCache.set(filePath, { mtimeMs: st.mtimeMs, data });
    return data;
  } catch (_e) {
    return null;
  }
}

export function resolveEngineRoot(explicitRoot) {
  const candidates = [];
  if (explicitRoot) candidates.push(path.resolve(explicitRoot));
  if (process.env.BACKOFFICE_ENGINE_DIR) candidates.push(path.resolve(process.env.BACKOFFICE_ENGINE_DIR));

  let dir = path.resolve(__dirname, '..');
  for (let i = 0; i < 6; i++) {
    candidates.push(dir);
    const parent = path.dirname(dir);
    if (parent === dir) break;
    dir = parent;
  }
  candidates.push(path.join(os.homedir(), 'BackOffice', 'back-office-agents-suite'));
  candidates.push(process.cwd());

  for (const cand of candidates) {
    try {
      if (fs.existsSync(path.join(cand, 'config', 'web_apps_registry.json'))) {
        return cand;
      }
    } catch (_e) {}
  }
  return null;
}

export function resolveUserRoot(engineRoot, explicitUserRoot) {
  if (explicitUserRoot && fs.existsSync(explicitUserRoot)) {
    return path.resolve(explicitUserRoot);
  }
  if (process.env.BACKOFFICE_USER_DIR && fs.existsSync(process.env.BACKOFFICE_USER_DIR)) {
    return path.resolve(process.env.BACKOFFICE_USER_DIR);
  }
  if (engineRoot) {
    const wsJson = readJsonCached(path.join(engineRoot, '.backoffice-workspace.json'));
    if (wsJson && typeof wsJson.user_root === 'string' && fs.existsSync(wsJson.user_root)) {
      return path.resolve(wsJson.user_root);
    }
    const parentDir = path.dirname(engineRoot);
    try {
      const entries = fs.readdirSync(parentDir, { withFileTypes: true });
      for (const e of entries) {
        if (e.isDirectory() && e.name.startsWith('back-office-utente-')) {
          return path.join(parentDir, e.name);
        }
      }
    } catch (_e) {}
    const legacy = path.join(engineRoot, 'utente');
    if (fs.existsSync(legacy)) return legacy;
  }
  return null;
}

export function probeChromeBackOfficeTabs(port = 9223, timeoutMs = 150) {
  return new Promise((resolve) => {
    let settled = false;
    const finish = (res) => {
      if (settled) return;
      settled = true;
      resolve(res);
    };

    let req;
    const timer = setTimeout(() => {
      try { if (req) req.destroy(); } catch (_e) {}
      finish({ online: false, tabs: [] });
    }, timeoutMs);

    try {
      req = http.get(
        `http://127.0.0.1:${port}/json/list`,
        { headers: { Accept: 'application/json' }, timeout: timeoutMs },
        (res) => {
          const chunks = [];
          res.on('data', (c) => chunks.push(c));
          res.on('end', () => {
            clearTimeout(timer);
            if (res.statusCode < 200 || res.statusCode >= 300) {
              finish({ online: false, tabs: [] });
              return;
            }
            try {
              const parsed = JSON.parse(Buffer.concat(chunks).toString('utf8'));
              const tabs = Array.isArray(parsed)
                ? parsed
                    .filter((t) => t && t.type === 'page' && typeof t.url === 'string' && t.url)
                    .map((t) => ({ id: String(t.id || ''), url: t.url, title: String(t.title || '') }))
                : [];
              finish({ online: true, tabs });
            } catch (_e) {
              finish({ online: true, tabs: [] });
            }
          });
        }
      );
      req.on('error', () => {
        clearTimeout(timer);
        finish({ online: false, tabs: [] });
      });
      req.on('timeout', () => {
        clearTimeout(timer);
        try { req.destroy(); } catch (_e) {}
        finish({ online: false, tabs: [] });
      });
    } catch (_e) {
      clearTimeout(timer);
      finish({ online: false, tabs: [] });
    }
  });
}

function parseUrlParts(rawUrl) {
  const raw = String(rawUrl || '').trim();
  if (!raw) return { raw: '', normalizedUrl: '', scheme: '', host: '', hostNoWww: '', path: '' };
  const low = raw.toLowerCase();
  const hasScheme = /^[a-z][a-z0-9+.-]*:\/\//.test(low) || low.startsWith('about:') || low.startsWith('data:');
  const candidate = hasScheme ? raw : `https://${raw}`;
  try {
    const u = new URL(candidate);
    const scheme = (u.protocol || '').replace(':', '').toLowerCase();
    const host = (u.hostname || '').toLowerCase().replace(/\.$/, '');
    const hostNoWww = host.startsWith('www.') && host.length > 4 ? host.slice(4) : host;
    const pathname = (u.pathname || '').toLowerCase();
    const normalizedUrl = (scheme === 'http' || scheme === 'https') && host ? candidate : raw;
    return { raw, normalizedUrl, scheme, host, hostNoWww, path: pathname };
  } catch (_e) {
    return { raw, normalizedUrl: raw, scheme: '', host: '', hostNoWww: '', path: '' };
  }
}

function domainMatches(host, hostNoWww, pathname, pattern) {
  const pat = String(pattern || '').trim().toLowerCase();
  if (!pat) return false;
  if (!pat.includes('.') && !pat.includes('/')) {
    return (pathname || '').includes(`/${pat}`);
  }
  const clean = pat.startsWith('www.') && pat.length > 4 ? pat.slice(4) : pat;
  for (const h of [host, hostNoWww]) {
    if (!h) continue;
    if (h === clean || h.endsWith(`.${clean}`)) return true;
  }
  return false;
}

function isIgnored(parts, title, engineData) {
  const rawLow = parts.raw.toLowerCase();
  const ign = (engineData && engineData.ignored_patterns) || {};
  for (const sch of ign.schemes || []) {
    if (rawLow.startsWith(String(sch).toLowerCase())) return true;
  }
  for (const h of ign.hosts || []) {
    const hl = String(h).toLowerCase();
    if (parts.host === hl || parts.hostNoWww === hl) return true;
  }
  for (const suf of ign.host_suffixes || []) {
    if (parts.host.endsWith(String(suf).toLowerCase())) return true;
  }
  const fullNoScheme = `${parts.host}${parts.path}`;
  for (const pat of ign.url_patterns || []) {
    const p = String(pat).toLowerCase();
    if (p.includes('*')) {
      const escaped = p.replace(/[.+?^${}()|[\]\\]/g, '\\$&').replace(/\*/g, '[^/]*');
      const rx = new RegExp(`^.*${escaped}.*$`);
      if (rx.test(fullNoScheme) || rx.test(rawLow)) return true;
    } else if (fullNoScheme.includes(p) || rawLow.includes(p)) {
      return true;
    }
  }
  const titleLow = String(title || '').trim().toLowerCase();
  if (!parts.raw && ['', 'new tab', 'nuova scheda', 'untitled', 'senza titolo'].includes(titleLow)) {
    return true;
  }
  return false;
}

function matchByDomain(apps, host, hostNoWww, pathname) {
  if (!host && !pathname) return null;
  let best = null;
  let bestScore = -1;
  for (const app of apps) {
    if (!app || typeof app !== 'object') continue;
    for (const dom of app.domains || []) {
      if (domainMatches(host, hostNoWww, pathname, dom)) {
        const sc = String(dom).length;
        if (sc > bestScore) {
          bestScore = sc;
          best = app;
        }
      }
    }
  }
  return best;
}

function matchByAlias(apps, title) {
  const hay = String(title || '').trim().toLowerCase();
  if (!hay) return null;
  let best = null;
  let bestScore = -1;
  for (const app of apps) {
    if (!app || typeof app !== 'object') continue;
    const cands = [app.id, app.name, ...(app.aliases || [])].filter(Boolean);
    for (const c of cands) {
      const cl = String(c).trim().toLowerCase();
      if (cl.length < 3) continue;
      const escaped = cl.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
      const rx = new RegExp(`(?<![a-z0-9])${escaped}(?![a-z0-9])`);
      if (hay === cl || rx.test(hay)) {
        const sc = cl.length + (hay === cl ? 100 : 0);
        if (sc > bestScore) {
          bestScore = sc;
          best = app;
        }
      }
    }
  }
  return best;
}

function matchesStrictHeuristic(host, pathname, title, engineData) {
  const heur = (engineData && engineData.strict_2fa_heuristics) || {};
  const domText = `${host}${pathname}`.toLowerCase();
  for (const kw of heur.domain_keywords || []) {
    const k = String(kw || '').trim().toLowerCase();
    if (k && domText.includes(k)) return `domain:${k}`;
  }
  const titleLow = String(title || '').toLowerCase();
  for (const kw of heur.title_keywords || []) {
    const k = String(kw || '').trim().toLowerCase();
    if (k && titleLow.includes(k)) return `title:${k}`;
  }
  return null;
}

function slugify(val) {
  return String(val || '')
    .trim()
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, '_')
    .replace(/^_+|_+$/g, '') || 'web_app';
}

export function analyzeBrowserContext(browserAndViewerContext, options = {}) {
  if (!Array.isArray(browserAndViewerContext) || browserAndViewerContext.length === 0) {
    return [];
  }
  const engineRoot = resolveEngineRoot(options.engineRoot);
  if (!engineRoot) return [];
  const engineData = readJsonCached(path.join(engineRoot, 'config', 'web_apps_registry.json'));
  if (!engineData || typeof engineData !== 'object') return [];

  const userRoot = resolveUserRoot(engineRoot, options.userRoot);
  const userData = userRoot ? readJsonCached(path.join(userRoot, 'config', 'web_apps_user.json')) : null;
  const userOverrides = userData && userData.overrides && typeof userData.overrides === 'object'
    ? Object.values(userData.overrides)
    : [];
  const userStates = (userData && userData.user_states && typeof userData.user_states === 'object')
    ? userData.user_states
    : {};
  const engineApps = Array.isArray(engineData.apps) ? engineData.apps : [];
  const cdpTabs = Array.isArray(options.cdpTabs) ? options.cdpTabs : [];

  const adviceList = [];
  const seenKeys = new Set();

  for (const item of browserAndViewerContext) {
    if (!item || item.category !== 'browser') continue;
    const rawUrl = item.real_url || '';
    const title = item.window_title || '';
    const inferredLow = String(item.inferred_service || '').toLowerCase();
    if (
      inferredLow.includes('unified back-office suite') ||
      inferredLow.includes(':3016') ||
      inferredLow.includes('antigravity')
    ) {
      continue;
    }
    const parts = parseUrlParts(rawUrl);
    if (!parts.raw && !title) continue;
    if (!parts.raw && /\bantigravity\b/i.test(title)) continue;
    if (isIgnored(parts, title, engineData)) continue;

    let matched = matchByDomain(userOverrides, parts.host, parts.hostNoWww, parts.path)
      || matchByAlias(userOverrides, title);
    let matchSource = matched ? 'user_override' : 'unknown_web_app';

    if (!matched) {
      matched = matchByDomain(engineApps, parts.host, parts.hostNoWww, parts.path);
      if (matched) {
        matchSource = 'engine_domain';
      } else {
        matched = matchByAlias(engineApps, title);
        if (matched) matchSource = 'engine_alias';
      }
    }

    const heurHit = !matched ? matchesStrictHeuristic(parts.host, parts.path, title, engineData) : null;
    if (heurHit) matchSource = 'heuristic_strict_2fa';

    const appId = matched
      ? String(matched.id || slugify(matched.name || parts.hostNoWww))
      : slugify(parts.hostNoWww || title || 'web_app');
    const appName = matched
      ? String(matched.name || parts.hostNoWww || title)
      : (parts.hostNoWww || title || 'Applicazione web');
    const authMode = matched
      ? String(matched.auth_mode || 'unknown')
      : (heurHit ? 'strict_2fa' : 'unknown');
    const appDomains = matched && Array.isArray(matched.domains)
      ? matched.domains.map(String)
      : (parts.hostNoWww ? [parts.hostNoWww] : []);

    const targetUrl = parts.normalizedUrl || (matched && matched.login_url) || '';
    if (!targetUrl && authMode === 'unknown') continue;

    const dedupKey = `${item.hwnd || ''}|${appId}|${targetUrl}`;
    if (seenKeys.has(dedupKey)) continue;
    seenKeys.add(dedupKey);

    const hostSlug = parts.hostNoWww ? slugify(parts.hostNoWww) : '';
    const st = userStates[appId]
      || (parts.hostNoWww ? userStates[parts.hostNoWww] : null)
      || (hostSlug ? userStates[hostSlug] : null)
      || {};
    const userStatus = String(st.status || 'none');

    // Check if ChromeBackOffice :9223 already has a tab on this domain
    const cdpHasTab = cdpTabs.some((t) => {
      const tp = parseUrlParts(t.url);
      return (parts.hostNoWww && domainMatches(tp.host, tp.hostNoWww, tp.path, parts.hostNoWww))
        || appDomains.some((d) => d.includes('.') && domainMatches(tp.host, tp.hostNoWww, tp.path, d));
    });

    let recommendation;
    let directive;
    let actionCommand = null;

    if (authMode === 'strict_2fa' || userStatus === 'stay_personal') {
      recommendation = 'stay_in_personal_browser';
      directive = authMode === 'strict_2fa'
        ? 'App con 2FA obbligatoria a ogni sessione: NON proporre cambio browser, opera sulla finestra già autenticata con Safe Drafts.'
        : 'Utente ha scelto il browser personale per questa app: opera direttamente con Safe Drafts.';
    } else if (userStatus === 'connected' || cdpHasTab) {
      recommendation = 'use_chrome_backoffice';
      directive = 'Sessione già disponibile su ChromeBackOffice (:9223): usa tool deterministico o MCP chrome-devtools-mcp (take_snapshot + evaluate_script su popover/menu SPA asincroni) in background invece di Computer Use sul browser personale.';
    } else {
      recommendation = 'recommend_background_login';
      actionCommand = `python tools/web_apps_registry.py onboard-login --url "${targetUrl}" --json`;
      directive = 'STOP prima di usare cu_run sul browser personale: esegui action_command per aprire il browser dedicato sull\'URL esatto e invita l\'utente (Zero-Tech) a fare login una tantum lì per lavorare sempre in background.';
    }

    const entry = {
      hwnd: item.hwnd || null,
      browser: item.process_name || 'browser',
      url: targetUrl,
      app_id: appId,
      app_name: appName,
      auth_mode: authMode,
      match_source: matchSource,
      chrome_backoffice_has_tab: cdpHasTab,
      recommendation,
      directive
    };
    if (actionCommand) entry.action_command = actionCommand;
    adviceList.push(entry);
  }

  return adviceList;
}
