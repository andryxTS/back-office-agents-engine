#!/usr/bin/env node
/**
 * tools/studio_agenda/adapters/portal_cdp.cjs
 * -------------------------------------------
 * Helper Playwright CDP (ChromeBackOffice :9223) 100% READ-ONLY e data-driven
 * per portali sanitari / agenda (es. MioDottore `pro.miodottore.it`).
 *
 * Modalità:
 * - `probe`: verifica sessione, intercetta passivamente risposte JSON dai domini consentiti
 *   e scrive `probe_report.json` (solo schema/chiavi, valori sensibili omessi) + `raw_captures/`.
 * - `capture`: intercetta passivamente risposte JSON (visitando eventuali `capture_paths`
 *   di sola lettura configurati in `<USER_ROOT>/config/studio_agenda_adapters/<adapter>.json`)
 *   e salva `cdp_raw_payloads.json` + `raw_captures/` per `importers.py`.
 *
 * Garanzie:
 * - 100% READ-ONLY: non clicca mai pulsanti di modifica, invio o cancellazione.
 * - Chiude sempre l'handle client CDP in `finally` senza chiudere Chrome dell'utente.
 */

'use strict';

const fs = require('fs');
const os = require('os');
const path = require('path');

function parseArgs(argv) {
  const out = {
    url: 'https://pro.miodottore.it',
    outDir: '',
    adapterConfig: '',
    mode: 'capture',
    waitMs: 5000,
  };
  for (let i = 2; i < argv.length; i++) {
    const a = argv[i];
    if (a === '--url' && argv[i + 1]) out.url = argv[++i];
    else if (a === '--out-dir' && argv[i + 1]) out.outDir = argv[++i];
    else if (a === '--adapter-config' && argv[i + 1]) out.adapterConfig = argv[++i];
    else if (a === '--mode' && argv[i + 1]) out.mode = argv[++i];
    else if (a === '--wait-ms' && argv[i + 1]) out.waitMs = Math.max(1000, parseInt(argv[++i], 10) || 5000);
  }
  return out;
}

function loadPlaywright() {
  const customPath = process.env.BACKOFFICE_PLAYWRIGHT_PATH;
  const candidates = [
    customPath,
    path.join(os.homedir(), '.antigravity-tools', 'node_modules', 'playwright'),
    'playwright',
  ].filter(Boolean);
  for (const cand of candidates) {
    try {
      return require(cand);
    } catch (_) {}
  }
  throw new Error('Playwright non trovato. Verifica ~/.antigravity-tools/node_modules/playwright o BACKOFFICE_PLAYWRIGHT_PATH');
}

function loadAdapterConfig(cfgPath) {
  if (!cfgPath || !fs.existsSync(cfgPath)) return {};
  try {
    return JSON.parse(fs.readFileSync(cfgPath, 'utf-8'));
  } catch (_) {
    return {};
  }
}

function summarizeSchema(data) {
  if (Array.isArray(data)) {
    const first = data.find((x) => x && typeof x === 'object' && !Array.isArray(x));
    return {
      kind: 'array',
      length: data.length,
      item_keys: first ? Object.keys(first).slice(0, 30) : [],
    };
  }
  if (data && typeof data === 'object') {
    const keys = Object.keys(data).slice(0, 30);
    const arrays = {};
    for (const k of keys) {
      const v = data[k];
      if (Array.isArray(v)) {
        const first = v.find((x) => x && typeof x === 'object' && !Array.isArray(x));
        arrays[k] = {
          length: v.length,
          item_keys: first ? Object.keys(first).slice(0, 25) : [],
        };
      }
    }
    return {
      kind: 'object',
      top_keys: keys,
      arrays,
    };
  }
  return { kind: typeof data };
}

function matchesAllowedDomain(urlStr, allowedDomains) {
  if (!allowedDomains || !allowedDomains.length) return true;
  const low = (urlStr || '').toLowerCase();
  return allowedDomains.some((d) => low.includes(String(d).toLowerCase()));
}

async function main() {
  const args = parseArgs(process.argv);
  const cfg = loadAdapterConfig(args.adapterConfig);
  const targetUrl = args.url || cfg.portal_url || 'https://pro.miodottore.it';
  const allowedDomains = Array.isArray(cfg.allowed_domains) && cfg.allowed_domains.length
    ? cfg.allowed_domains
    : ['miodottore.it', 'docplanner.com', 'docplanner.it'];

  const { chromium } = loadPlaywright();
  const browser = await chromium.connectOverCDP('http://127.0.0.1:9223');

  try {
    const contexts = browser.contexts();
    const ctx = contexts[0] || (await browser.newContext());
    let page = ctx.pages().find((p) => matchesAllowedDomain(p.url() || '', allowedDomains));
    if (!page) {
      page = await ctx.newPage();
      await page.goto(targetUrl, { waitUntil: 'domcontentloaded', timeout: 25000 });
    }

    const capturedPayloads = [];
    const seenUrls = new Set();

    page.on('response', async (resp) => {
      try {
        const u = resp.url();
        if (!matchesAllowedDomain(u, allowedDomains) || resp.status() !== 200) return;
        const ct = (resp.headers()['content-type'] || '').toLowerCase();
        if (!ct.includes('application/json')) return;
        const data = await resp.json().catch(() => null);
        if (data === null || data === undefined) return;
        capturedPayloads.push({
          url: u,
          status: resp.status(),
          captured_at: new Date().toISOString(),
          data,
        });
        seenUrls.add(u);
      } catch (_) {}
    });

    await page.waitForTimeout(Math.min(args.waitMs, 3000));
    const currentUrl = page.url() || '';
    const hasPassword = await page.locator('input[type="password"]').count().catch(() => 0);
    const looksLikeLogin =
      currentUrl.toLowerCase().includes('/login') ||
      currentUrl.toLowerCase().includes('signin') ||
      hasPassword > 0;

    if (looksLikeLogin) {
      console.log(
        JSON.stringify({
          ok: false,
          needs_login: true,
          url: currentUrl,
          message: 'Sessione non autenticata sul portale. Esegui il login/2FA in ChromeBackOffice.',
        })
      );
      process.exit(0);
    }

    // Naviga opzionalmente i percorsi di sola lettura configurati nell'adapter
    const pathsKey = args.mode === 'probe' ? 'probe_paths' : 'capture_paths';
    const extraPaths = Array.isArray(cfg[pathsKey]) ? cfg[pathsKey] : [];
    for (const rel of extraPaths) {
      if (!rel || typeof rel !== 'string') continue;
      const full = rel.startsWith('http') ? rel : new URL(rel, targetUrl).toString();
      if (!matchesAllowedDomain(full, allowedDomains)) continue;
      await page.goto(full, { waitUntil: 'domcontentloaded', timeout: 20000 }).catch(() => {});
      await page.waitForTimeout(2000);
    }

    if (extraPaths.length === 0 && args.waitMs > 3000) {
      await page.waitForTimeout(args.waitMs - 3000);
    }

    let reportPath = '';
    let payloadsPath = '';
    if (args.outDir) {
      fs.mkdirSync(args.outDir, { recursive: true });
      const rawDir = path.join(args.outDir, 'raw_captures');
      fs.mkdirSync(rawDir, { recursive: true });

      capturedPayloads.forEach((entry, idx) => {
        const fname = `capture_${String(idx + 1).padStart(3, '0')}.json`;
        fs.writeFileSync(path.join(rawDir, fname), JSON.stringify(entry, null, 2), 'utf-8');
      });

      if (args.mode === 'probe') {
        const report = {
          probed_at: new Date().toISOString(),
          url: currentUrl,
          endpoints_count: capturedPayloads.length,
          endpoints: capturedPayloads.map((e, idx) => ({
            index: idx + 1,
            url: e.url,
            status: e.status,
            schema: summarizeSchema(e.data),
          })),
        };
        reportPath = path.join(args.outDir, 'probe_report.json');
        fs.writeFileSync(reportPath, JSON.stringify(report, null, 2), 'utf-8');
      } else {
        payloadsPath = path.join(args.outDir, 'cdp_raw_payloads.json');
        fs.writeFileSync(payloadsPath, JSON.stringify(capturedPayloads, null, 2), 'utf-8');
      }
    }

    console.log(
      JSON.stringify({
        ok: true,
        needs_login: false,
        mode: args.mode,
        url: currentUrl,
        captured_responses: capturedPayloads.length,
        probe_report: reportPath,
        payloads_file: payloadsPath,
      })
    );
    process.exit(0);
  } finally {
    await browser.close().catch(() => {});
  }
}

main().catch((err) => {
  console.log(
    JSON.stringify({
      ok: false,
      error: String(err && err.message ? err.message : err),
    })
  );
  process.exit(1);
});
