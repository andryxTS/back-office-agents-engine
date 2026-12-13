#!/usr/bin/env node
/**
 * tools/kross_booking/kross_cdp.cjs
 * ---------------------------------
 * Helper Playwright CDP (ChromeBackOffice :9223) 100% READ-ONLY per Kross Booking.
 * - Verifica sessione autenticata sulla tab Kross Booking.
 * - Intercetta eventuali risposte JSON `/v5` di sola lettura e salva un bundle JSON in `--out-dir`.
 * - Non clicca mai pulsanti di modifica/cancellazione.
 */

'use strict';

const fs = require('fs');
const os = require('os');
const path = require('path');

function parseArgs(argv) {
  const out = { url: 'https://app.krossbooking.com', outDir: '' };
  for (let i = 2; i < argv.length; i++) {
    const a = argv[i];
    if (a === '--url' && argv[i + 1]) out.url = argv[++i];
    else if (a === '--out-dir' && argv[i + 1]) out.outDir = argv[++i];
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

async function main() {
  const args = parseArgs(process.argv);
  const { chromium } = loadPlaywright();
  const browser = await chromium.connectOverCDP('http://127.0.0.1:9223');

  try {
    const contexts = browser.contexts();
    const ctx = contexts[0] || (await browser.newContext());
    let page = ctx.pages().find((p) => (p.url() || '').includes('krossbooking.com'));
    if (!page) {
      page = await ctx.newPage();
      await page.goto(args.url, { waitUntil: 'domcontentloaded', timeout: 25000 });
    }

    const captured = { properties: [], reservations: [] };
    page.on('response', async (resp) => {
      try {
        const u = resp.url();
        if (!u.includes('krossbooking.com') || resp.status() !== 200) return;
        const ct = resp.headers()['content-type'] || '';
        if (!ct.includes('application/json')) return;
        const data = await resp.json().catch(() => null);
        if (!data || typeof data !== 'object') return;
        const payload = data.data || data;
        if (Array.isArray(payload.properties)) captured.properties.push(...payload.properties);
        if (Array.isArray(payload.reservations)) captured.reservations.push(...payload.reservations);
      } catch (_) {}
    });

    await page.waitForTimeout(2500);
    const currentUrl = page.url() || '';
    const hasLoginForm = await page.locator('input[type="password"]').count().catch(() => 0);

    if (currentUrl.toLowerCase().includes('login') || hasLoginForm > 0) {
      console.log(JSON.stringify({ ok: false, needs_login: true, url: currentUrl }));
      process.exit(0);
    }

    if (args.outDir && (captured.properties.length > 0 || captured.reservations.length > 0)) {
      fs.mkdirSync(args.outDir, { recursive: true });
      const outFile = path.join(args.outDir, 'cdp_captured_bundle.json');
      fs.writeFileSync(outFile, JSON.stringify(captured, null, 2), 'utf-8');
    }

    console.log(
      JSON.stringify({
        ok: true,
        needs_login: false,
        url: currentUrl,
        captured_properties: captured.properties.length,
        captured_reservations: captured.reservations.length,
      })
    );
    process.exit(0);
  } finally {
    await browser.close().catch(() => {});
  }
}

main().catch((err) => {
  console.log(JSON.stringify({ ok: false, error: String(err && err.message ? err.message : err) }));
  process.exit(1);
});
