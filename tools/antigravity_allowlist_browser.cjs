#!/usr/bin/env node
'use strict';

/**
 * tools/antigravity_allowlist_browser.cjs
 * ---------------------------------------
 * Worker Playwright CDP (:9223) a 0 token per aggiungere in background un
 * hostname (es. `mail-bridge-<slug>.<subdominio>.workers.dev`) alla sezione
 * Settings -> Permissions -> (Remote) -> Network access rules -> Read URLs
 * su Antigravity Web (`https://antigravity.google.com/`).
 *
 * Caratteristiche:
 *  - Usa `tools/cdp_helper.cjs` (`connectHiddenPage`, zero focus, zero bringToFront).
 *  - Non chiude mai tab preesistenti dell'utente; chiude solo eventuali tab create dal worker.
 *  - Rileva login wall, estrae `account_email`, verifica idempotenza (`already_present`),
 *    e dopo `Add` + digitazione + `Enter` verifica realmente che il dominio compaia.
 *  - Stampa sempre un unico oggetto JSON UTF-8 su stdout e termina con process.exit(0).
 */

const {
  DEFAULT_PORT,
  connectHiddenPage,
  isCdpReachable,
  loadPlaywright,
} = require('./cdp_helper.cjs');

const DEFAULT_URL = 'https://antigravity.google.com/';
const URL_MATCH = 'antigravity.google.com';

const LOGIN_HOST_RE = /(?:^|\.)accounts\.google\.com$/i;
const LOGIN_PATH_RE = /\/(?:signin|ServiceLogin|v3\/signin|oauth2?\/authorize)/i;
const EMAIL_PAREN_RE = /\(([^()\s]+@[^()\s]+)\)/;
const EMAIL_ANY_RE = /([A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,})/;

function parseArgs(argv) {
  const out = {
    url: DEFAULT_URL,
    port: DEFAULT_PORT,
    hosts: [],
    dryRun: false,
    timeoutMs: 30000,
  };
  for (let i = 2; i < argv.length; i += 1) {
    const a = argv[i];
    if (a === '--url' && argv[i + 1]) {
      out.url = String(argv[++i]).trim();
    } else if (a === '--port' && argv[i + 1]) {
      out.port = parseInt(argv[++i], 10) || DEFAULT_PORT;
    } else if (a === '--host' && argv[i + 1]) {
      const h = normalizeHost(argv[++i]);
      if (h && !out.hosts.includes(h)) out.hosts.push(h);
    } else if (a === '--hosts' && argv[i + 1]) {
      const parts = String(argv[++i]).split(',');
      for (const p of parts) {
        const h = normalizeHost(p);
        if (h && !out.hosts.includes(h)) out.hosts.push(h);
      }
    } else if (a === '--dry-run') {
      out.dryRun = true;
    } else if (a === '--timeout-ms' && argv[i + 1]) {
      out.timeoutMs = parseInt(argv[++i], 10) || 30000;
    }
  }
  return out;
}

function normalizeHost(raw) {
  const s = String(raw || '').trim();
  if (!s) return '';
  if (s.includes('://')) {
    try {
      return (new URL(s).hostname || '').trim().toLowerCase();
    } catch (_) {
      return '';
    }
  }
  return s.split('/')[0].split('?')[0].trim().toLowerCase();
}

function emit(payload) {
  process.stdout.write(JSON.stringify(payload, null, 2) + '\n');
}

function isLoginUrl(rawUrl) {
  try {
    const u = new URL(String(rawUrl || ''));
    if (LOGIN_HOST_RE.test(u.hostname || '')) return true;
    if (LOGIN_PATH_RE.test(u.pathname || '')) return true;
    return false;
  } catch (_) {
    return false;
  }
}

async function hasExistingTab(port) {
  const up = await isCdpReachable(port, 1500);
  if (!up) return false;
  let browser = null;
  try {
    const { chromium } = loadPlaywright();
    browser = await chromium.connectOverCDP(`http://127.0.0.1:${port}`, { timeout: 5000 });
    for (const ctx of browser.contexts()) {
      for (const p of ctx.pages()) {
        if ((p.url() || '').toLowerCase().includes(URL_MATCH)) {
          return true;
        }
      }
    }
  } catch (_) {
    return false;
  } finally {
    if (browser) {
      await browser.close().catch(() => {});
    }
  }
  return false;
}

function extractEmail(ariaLabel) {
  const txt = String(ariaLabel || '');
  if (!txt) return null;
  const mParen = txt.match(EMAIL_PAREN_RE);
  if (mParen && mParen[1]) return mParen[1].trim();
  const mAny = txt.match(EMAIL_ANY_RE);
  if (mAny && mAny[1]) return mAny[1].trim();
  return null;
}

async function readAccountEmail(page) {
  const aria = await page.evaluate(() => {
    const els = Array.from(
      document.querySelectorAll(
        'a[aria-label*="Google Account" i], a[aria-label*="Account Google" i], button[aria-label*="Google Account" i], button[aria-label*="Account Google" i]'
      )
    );
    for (const el of els) {
      const a = (el.getAttribute('aria-label') || '').trim();
      if (a) return a;
    }
    return '';
  }).catch(() => '');
  return extractEmail(aria);
}

async function waitForAppReady(page, maxWaitMs = 15000) {
  const deadline = Date.now() + maxWaitMs;
  while (Date.now() < deadline) {
    const curUrl = page.url() || '';
    if (isLoginUrl(curUrl)) {
      return { state: 'login_url', url: curUrl };
    }
    const snap = await page.evaluate(() => {
      const hasPwd = Boolean(document.querySelector('input[type="password"]:not([disabled])'));
      const bodyLen = ((document.body && document.body.innerText) || '').trim().length;
      const hasButtons = document.querySelectorAll('button, a, [role="button"]').length > 2;
      return { hasPwd, bodyLen, hasButtons };
    }).catch(() => null);
    if (snap) {
      if (snap.hasPwd) return { state: 'login_form', url: curUrl };
      if (snap.bodyLen > 20 && snap.hasButtons) return { state: 'ready', url: curUrl };
    }
    await page.waitForTimeout(400);
  }
  return { state: 'timeout', url: page.url() || '' };
}

async function clickFirstVisibleByText(page, regex, roleSelectors) {
  const selectors = roleSelectors || ['button', '[role="button"]', 'a', '[role="tab"]', '[role="menuitem"]', 'li'];
  for (const sel of selectors) {
    const locs = page.locator(sel);
    const count = Math.min(await locs.count().catch(() => 0), 120);
    for (let i = 0; i < count; i += 1) {
      const loc = locs.nth(i);
      if (!(await loc.isVisible().catch(() => false))) continue;
      const txt = ((await loc.innerText().catch(() => '')) || '').replace(/\s+/g, ' ').trim();
      const aria = ((await loc.getAttribute('aria-label').catch(() => '')) || '').trim();
      if ((txt && regex.test(txt)) || (aria && regex.test(aria))) {
        await loc.click({ timeout: 5000 });
        return { clicked: true, label: txt || aria };
      }
    }
  }
  return { clicked: false, label: null };
}

async function isReadUrlsVisible(page) {
  return page.evaluate(() => {
    const els = Array.from(document.querySelectorAll('h1, h2, h3, h4, div, span, label, p'));
    for (const el of els) {
      if (el.offsetParent === null && el.getClientRects().length === 0) continue;
      const txt = (el.innerText || '').replace(/\s+/g, ' ').trim();
      if (/^read\s+urls$/i.test(txt) || /^url\s+di\s+lettura$/i.test(txt)) {
        return true;
      }
    }
    return false;
  }).catch(() => false);
}

async function clickOpenForNetworkRules(page) {
  return page.evaluate(() => {
    const rowRe = /network\s+access\s+rules|network\s+permissions|regole\s+di\s+accesso\s+alla\s+rete|permessi\s+di\s+rete/i;
    const openRe = /^(?:open|apri|manage|gestisci|configure|configura)$/i;
    const allEls = Array.from(document.querySelectorAll('div, section, li, tr, [role="row"]'));
    let bestRow = null;
    let bestLen = Infinity;
    for (const el of allEls) {
      if (el.offsetParent === null && el.getClientRects().length === 0) continue;
      const txt = (el.innerText || '').replace(/\s+/g, ' ').trim();
      if (!txt || !rowRe.test(txt)) continue;
      const hasOpenBtn = Array.from(el.querySelectorAll('button, [role="button"], a')).some((b) => {
        if (b.offsetParent === null && b.getClientRects().length === 0) return false;
        const bt = (b.innerText || '').trim();
        const ba = (b.getAttribute('aria-label') || '').trim();
        return openRe.test(bt) || openRe.test(ba);
      });
      if (hasOpenBtn && txt.length < bestLen) {
        bestRow = el;
        bestLen = txt.length;
      }
    }
    if (!bestRow) return { clicked: false };
    const btn = Array.from(bestRow.querySelectorAll('button, [role="button"], a')).find((b) => {
      if (b.offsetParent === null && b.getClientRects().length === 0) return false;
      const bt = (b.innerText || '').trim();
      const ba = (b.getAttribute('aria-label') || '').trim();
      return openRe.test(bt) || openRe.test(ba);
    });
    if (btn) {
      btn.click();
      return { clicked: true, label: (btn.innerText || btn.getAttribute('aria-label') || '').trim() };
    }
    return { clicked: false };
  }).catch(() => ({ clicked: false }));
}

async function readExistingReadUrls(page) {
  return page.evaluate(() => {
    const hostRe = /^[a-z0-9.-]+\.[a-z]{2,}(?::\d+)?(?:\/[^\s]*)?$/i;
    const found = [];
    const seen = new Set();
    const pushVal = (v) => {
      const s = String(v || '').trim().toLowerCase();
      if (!s || seen.has(s)) return;
      if (hostRe.test(s)) {
        seen.add(s);
        found.push(s);
      }
    };

    // Prefer scoping to the Read URLs section container (header + sibling rule rows)
    let container = null;
    const headings = Array.from(document.querySelectorAll('h1, h2, h3, h4, div, span, label'));
    for (const h of headings) {
      if (h.offsetParent === null && h.getClientRects().length === 0) continue;
      const txt = (h.innerText || '').replace(/\s+/g, ' ').trim();
      if (/^read\s+urls$/i.test(txt) || /^url\s+di\s+lettura$/i.test(txt)) {
        let cur = h.parentElement;
        for (let depth = 0; depth < 6 && cur; depth += 1) {
          const hasAdd = Array.from(cur.querySelectorAll('button, [role="button"]')).some((b) =>
            /^(?:add|aggiungi)$/i.test((b.innerText || '').trim()) ||
            /^(?:add|aggiungi)$/i.test((b.getAttribute('aria-label') || '').trim())
          );
          if (hasAdd) {
            container = cur;
            // In Antigravity Web, the "Add" button lives inside the header row,
            // while saved rule rows (Allow / <host>) are rendered as siblings inside
            // parentElement(s). Walk up while we stay inside the right-hand section
            // (stop before swallowing the whole settings sidebar/dialog).
            let section = cur;
            for (let up = 0; up < 3 && section.parentElement; up += 1) {
              const parent = section.parentElement;
              const pText = (parent.innerText || '');
              if (/\b(?:PREFERENCES|General|Appearance|Keyboard Shortcuts|Environments)\b/.test(pText)) {
                break;
              }
              section = parent;
              if (section.querySelector('button[aria-label="Remove"], button[aria-label="Edit"], button[aria-label="Rimuovi"]')) {
                break;
              }
            }
            container = section;
            break;
          }
          cur = cur.parentElement;
        }
        if (container) break;
      }
    }
    const scope = container || document;
    for (const inp of scope.querySelectorAll('input[type="text"], input:not([type]), textarea')) {
      if (inp.offsetParent === null && inp.getClientRects().length === 0) continue;
      pushVal(inp.value);
    }
    for (const el of scope.querySelectorAll('span, div, code, li')) {
      if (el.children.length > 0) continue;
      if (el.offsetParent === null && el.getClientRects().length === 0) continue;
      const t = (el.innerText || '').trim();
      if (t.length >= 4 && t.length <= 160 && !/\s/.test(t)) {
        pushVal(t);
      }
    }
    return { hosts: found, scoped: Boolean(container) };
  }).catch(() => ({ hosts: [], scoped: false }));
}

async function clickAddInReadUrls(page) {
  return page.evaluate(() => {
    const addRe = /^(?:add|aggiungi)$/i;
    const headings = Array.from(document.querySelectorAll('h1, h2, h3, h4, div, span, label'));
    for (const h of headings) {
      if (h.offsetParent === null && h.getClientRects().length === 0) continue;
      const txt = (h.innerText || '').replace(/\s+/g, ' ').trim();
      if (/^read\s+urls$/i.test(txt) || /^url\s+di\s+lettura$/i.test(txt)) {
        let cur = h.parentElement;
        for (let depth = 0; depth < 6 && cur; depth += 1) {
          const btn = Array.from(cur.querySelectorAll('button, [role="button"]')).find((b) => {
            if (b.offsetParent === null && b.getClientRects().length === 0) return false;
            const bt = (b.innerText || '').trim();
            const ba = (b.getAttribute('aria-label') || '').trim();
            return addRe.test(bt) || addRe.test(ba);
          });
          if (btn) {
            btn.click();
            return { clicked: true, scoped: true };
          }
          cur = cur.parentElement;
        }
      }
    }
    const fallback = Array.from(document.querySelectorAll('button, [role="button"]')).find((b) => {
      if (b.offsetParent === null && b.getClientRects().length === 0) return false;
      const bt = (b.innerText || '').trim();
      const ba = (b.getAttribute('aria-label') || '').trim();
      return addRe.test(bt) || addRe.test(ba);
    });
    if (fallback) {
      fallback.click();
      return { clicked: true, scoped: false };
    }
    return { clicked: false, scoped: false };
  }).catch(() => ({ clicked: false, scoped: false }));
}

async function typeHostIntoActiveOrEmptyInput(page, host) {
  await page.waitForTimeout(300);
  const activeOk = await page.evaluate(() => {
    const el = document.activeElement;
    if (!el) return false;
    const tag = (el.tagName || '').toLowerCase();
    if (tag === 'input' || tag === 'textarea') {
      const t = (el.getAttribute('type') || 'text').toLowerCase();
      return ['text', 'url', 'search', ''].includes(t) && !el.disabled && !el.readOnly;
    }
    return Boolean(el.isContentEditable);
  }).catch(() => false);

  if (activeOk) {
    await page.keyboard.type(host, { delay: 15 });
    await page.keyboard.press('Enter');
    return { method: 'active_element' };
  }

  // Fallback: locate the first visible empty text input in the Read URLs view
  const inputs = page.locator('input[type="text"], input:not([type]), input[type="url"]');
  const count = Math.min(await inputs.count().catch(() => 0), 40);
  for (let i = count - 1; i >= 0; i -= 1) {
    const loc = inputs.nth(i);
    if (!(await loc.isVisible().catch(() => false))) continue;
    const val = ((await loc.inputValue().catch(() => '')) || '').trim();
    if (!val) {
      await loc.click({ timeout: 3000 });
      await loc.fill(host, { timeout: 3000 });
      await loc.press('Enter');
      return { method: 'empty_input_fallback' };
    }
  }
  return { method: null };
}

async function navigateToReadUrls(page) {
  const steps = [];
  if (await isReadUrlsVisible(page)) {
    return { ok: true, steps: ['already_on_read_urls'] };
  }

  // 1. Open Settings
  const sRes = await clickFirstVisibleByText(
    page,
    /^(?:settings|impostazioni)$/i,
    ['button', 'a', '[role="button"]', '[role="menuitem"]', '[role="tab"]']
  );
  if (sRes.clicked) {
    steps.push(`settings:${sRes.label}`);
    await page.waitForTimeout(700);
  }
  if (await isReadUrlsVisible(page)) {
    return { ok: true, steps };
  }

  // 2. Open Permissions
  const pRes = await clickFirstVisibleByText(
    page,
    /^(?:permissions|autorizzazioni|permessi)$/i,
    ['button', 'a', '[role="button"]', '[role="tab"]', '[role="menuitem"]', 'li']
  );
  if (pRes.clicked) {
    steps.push(`permissions:${pRes.label}`);
    await page.waitForTimeout(600);
  }

  // 3. Select Remote tab if present
  const rRes = await clickFirstVisibleByText(
    page,
    /^(?:remote|remoto)$/i,
    ['button', '[role="tab"]', '[role="button"]']
  );
  if (rRes.clicked) {
    steps.push(`remote_tab:${rRes.label}`);
    await page.waitForTimeout(500);
  }

  if (await isReadUrlsVisible(page)) {
    return { ok: true, steps };
  }

  // 4. Open Network access rules / Network Permissions
  const oRes = await clickOpenForNetworkRules(page);
  if (oRes.clicked) {
    steps.push(`network_rules_open:${oRes.label || 'Open'}`);
    await page.waitForTimeout(700);
  }

  if (await isReadUrlsVisible(page)) {
    return { ok: true, steps };
  }

  return { ok: false, steps };
}

async function main() {
  const args = parseArgs(process.argv);
  if (!args.hosts.length) {
    emit({
      ok: false,
      status: 'missing_host',
      error: 'Specificare almeno un hostname con --host o --hosts.',
    });
    process.exit(0);
  }

  const hadTabBefore = await hasExistingTab(args.port);
  let session = null;
  try {
    session = await connectHiddenPage(args.url, {
      port: args.port,
      urlMatch: URL_MATCH,
      navigateIfDifferent: true,
      navTimeout: args.timeoutMs,
      autoStart: true,
    });
  } catch (err) {
    emit({
      ok: false,
      status: 'browser_connect_error',
      error: err && err.message ? err.message : String(err),
      url: args.url,
      hosts: args.hosts,
    });
    process.exit(0);
  }

  const { page, release } = session;
  const createdTabByUs = !hadTabBefore;

  try {
    const readiness = await waitForAppReady(page, 15000);
    if (readiness.state === 'login_url' || readiness.state === 'login_form') {
      emit({
        ok: false,
        status: 'login_required',
        url: readiness.url,
        account_email: null,
        hosts: args.hosts,
      });
      return;
    }

    await page.waitForTimeout(700);
    const accountEmail = await readAccountEmail(page);
    const nav = await navigateToReadUrls(page);
    if (!nav.ok) {
      emit({
        ok: false,
        status: 'read_urls_section_not_found',
        url: page.url() || args.url,
        account_email: accountEmail,
        hosts: args.hosts,
        nav_steps: nav.steps,
      });
      return;
    }

    const before = await readExistingReadUrls(page);
    const existingSet = new Set(before.hosts.map((h) => h.toLowerCase()));
    const missingHosts = args.hosts.filter((h) => !existingSet.has(h.toLowerCase()));

    if (missingHosts.length === 0) {
      emit({
        ok: true,
        status: 'already_present',
        host: args.hosts[0],
        hosts: args.hosts,
        existing_hosts: before.hosts,
        account_email: accountEmail,
        nav_steps: nav.steps,
      });
      return;
    }

    if (args.dryRun) {
      emit({
        ok: true,
        status: 'dry_run_ready',
        host: args.hosts[0],
        hosts: args.hosts,
        missing_hosts: missingHosts,
        existing_hosts: before.hosts,
        account_email: accountEmail,
        nav_steps: nav.steps,
      });
      return;
    }

    const added = [];
    const failed = [];
    for (const host of missingHosts) {
      const addBtn = await clickAddInReadUrls(page);
      if (!addBtn.clicked) {
        failed.push({ host, reason: 'add_button_not_found' });
        continue;
      }
      const typed = await typeHostIntoActiveOrEmptyInput(page, host);
      if (!typed.method) {
        failed.push({ host, reason: 'input_not_found' });
        continue;
      }
      await page.waitForTimeout(1000);
      const afterCheck = await readExistingReadUrls(page);
      const afterSet = new Set(afterCheck.hosts.map((h) => h.toLowerCase()));
      if (afterSet.has(host.toLowerCase())) {
        added.push({ host, method: typed.method });
      } else {
        failed.push({ host, reason: 'add_not_verified', method: typed.method });
      }
    }

    const finalState = await readExistingReadUrls(page);
    if (failed.length === 0) {
      emit({
        ok: true,
        status: 'added_ok',
        host: args.hosts[0],
        hosts: args.hosts,
        added,
        existing_hosts: finalState.hosts,
        account_email: accountEmail,
        nav_steps: nav.steps,
      });
    } else {
      emit({
        ok: false,
        status: 'add_not_verified',
        host: args.hosts[0],
        hosts: args.hosts,
        added,
        failed,
        existing_hosts: finalState.hosts,
        account_email: accountEmail,
        nav_steps: nav.steps,
      });
    }
  } catch (err) {
    emit({
      ok: false,
      status: 'runtime_error',
      error: err && err.message ? err.message : String(err),
      url: args.url,
      hosts: args.hosts,
    });
  } finally {
    if (createdTabByUs && page) {
      await page.close().catch(() => {});
    }
    await release({ idleStopMinutes: 10, armedBy: 'antigravity_allowlist_migration' });
    process.exit(0);
  }
}

main();
