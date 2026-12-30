#!/usr/bin/env node
'use strict';

/**
 * tools/cloud_automations_sync_browser.cjs
 * ----------------------------------------
 * Worker Playwright CDP (:9223) per ispezionare e sincronizzare in sicurezza
 * le Cloud Automations Telegram su Antigravity Web
 * (`https://antigravity.google.com/remote/sidecars`).
 *
 * - Default safe: `--dry-run` (solo diff, nessuna modifica).
 * - Tocca ESCLUSIVAMENTE le automazioni che corrispondono a `managed_name_regex`
 *   (default `/^(?:Telegram|Back-Office Telegram)/i`).
 * - Usa `tools/cdp_helper.cjs` (`connectHiddenPage`, zero focus steal).
 * - Output: singolo oggetto JSON UTF-8 su stdout + process.exit(0).
 */

const fs = require('fs');
const {
  DEFAULT_PORT,
  connectHiddenPage,
  isCdpReachable,
  loadPlaywright,
} = require('./cdp_helper.cjs');

const DEFAULT_URL = 'https://antigravity.google.com/remote/sidecars';
const URL_MATCH = 'antigravity.google.com/remote/sidecars';
const DEFAULT_MANAGED_RE = /\btelegram\b/i;

const LOGIN_HOST_RE = /(?:^|\.)accounts\.google\.com$/i;
const LOGIN_PATH_RE = /\/(?:signin|ServiceLogin|v3\/signin|oauth2?\/authorize)/i;
const EMAIL_PAREN_RE = /\(([^()\s]+@[^()\s]+)\)/;
const EMAIL_ANY_RE = /([A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,})/;

function parseArgs(argv) {
  const out = {
    mode: 'inspect',
    url: DEFAULT_URL,
    port: DEFAULT_PORT,
    dryRun: true,
    specFile: '',
    expectedEmail: '',
    timeoutMs: 30000,
  };
  for (let i = 2; i < argv.length; i += 1) {
    const a = argv[i];
    if (a === '--mode' && argv[i + 1]) {
      out.mode = String(argv[++i]).trim().toLowerCase();
    } else if (a === '--url' && argv[i + 1]) {
      out.url = String(argv[++i]).trim();
    } else if (a === '--port' && argv[i + 1]) {
      out.port = parseInt(argv[++i], 10) || DEFAULT_PORT;
    } else if (a === '--spec-file' && argv[i + 1]) {
      out.specFile = String(argv[++i]).trim();
    } else if (a === '--expected-email' && argv[i + 1]) {
      out.expectedEmail = String(argv[++i]).trim();
    } else if (a === '--timeout-ms' && argv[i + 1]) {
      out.timeoutMs = parseInt(argv[++i], 10) || 30000;
    } else if (a === '--apply') {
      out.dryRun = false;
    } else if (a === '--dry-run') {
      out.dryRun = true;
    }
  }
  return out;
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

function extractEmail(ariaLabel) {
  const txt = String(ariaLabel || '');
  if (!txt) return null;
  const mParen = txt.match(EMAIL_PAREN_RE);
  if (mParen && mParen[1]) return mParen[1].trim();
  const mAny = txt.match(EMAIL_ANY_RE);
  if (mAny && mAny[1]) return mAny[1].trim();
  return null;
}

function formatHour12(hour24) {
  const h = ((parseInt(hour24, 10) % 24) + 24) % 24;
  const suffix = h < 12 ? 'AM' : 'PM';
  const h12 = h % 12 === 0 ? 12 : h % 12;
  return `${h12}:00 ${suffix}`;
}

function parseScheduleHour24(text) {
  const m = String(text || '').match(/\b(\d{1,2}):00\s*(AM|PM)\b/i);
  if (!m) return null;
  let h = parseInt(m[1], 10);
  const ap = m[2].toUpperCase();
  if (ap === 'AM') {
    if (h === 12) h = 0;
  } else if (h !== 12) {
    h += 12;
  }
  return h;
}

async function hasExistingSidecarsTab(port) {
  const up = await isCdpReachable(port, 1500);
  if (!up) return false;
  let browser = null;
  try {
    const { chromium } = loadPlaywright();
    browser = await chromium.connectOverCDP(`http://127.0.0.1:${port}`, { timeout: 5000 });
    for (const ctx of browser.contexts()) {
      for (const p of ctx.pages()) {
        if ((p.url() || '').toLowerCase().includes(URL_MATCH)) return true;
      }
    }
  } catch (_) {
    return false;
  } finally {
    if (browser) await browser.close().catch(() => {});
  }
  return false;
}

async function waitForPageReady(page, maxWaitMs = 15000) {
  const deadline = Date.now() + maxWaitMs;
  while (Date.now() < deadline) {
    const curUrl = page.url() || '';
    if (isLoginUrl(curUrl)) return { state: 'login_url', url: curUrl };
    const snap = await page.evaluate(() => {
      const hasPwd = Boolean(document.querySelector('input[type="password"]:not([disabled])'));
      const bodyText = (document.body && document.body.innerText) || '';
      const hasHeading = /\bautomations\b|\bautomazioni\b/i.test(bodyText);
      const hasAdd = Array.from(document.querySelectorAll('button')).some((b) =>
        /add automation|aggiungi automazione/i.test(b.getAttribute('aria-label') || b.innerText || '')
      );
      const hasSwitches = document.querySelectorAll('button[role="switch"]').length > 0;
      return { hasPwd, hasHeading, hasAdd, hasSwitches };
    }).catch(() => null);
    if (snap) {
      if (snap.hasPwd) return { state: 'login_form', url: curUrl };
      if (snap.hasHeading && (snap.hasAdd || snap.hasSwitches)) return { state: 'ready', url: curUrl };
    }
    await page.waitForTimeout(400);
  }
  return { state: 'timeout', url: page.url() || '' };
}

async function inspectPage(page) {
  return page.evaluate(() => {
    const accountEls = Array.from(
      document.querySelectorAll(
        'a[aria-label*="Google Account" i], a[aria-label*="Account Google" i], button[aria-label*="Google Account" i], button[aria-label*="Account Google" i]'
      )
    );
    let accountAria = '';
    for (const el of accountEls) {
      const a = (el.getAttribute('aria-label') || '').trim();
      if (a) {
        accountAria = a;
        break;
      }
    }

    const switches = Array.from(document.querySelectorAll('button[role="switch"]'));
    const items = switches.map((sw, idx) => {
      const active = String(sw.getAttribute('aria-checked') || '').toLowerCase() === 'true';
      let rowEl = sw.closest('tr, li, [role="row"]');
      if (!rowEl) {
        let cur = sw.parentElement;
        for (let d = 0; d < 6 && cur; d += 1) {
          const txt = ((cur.innerText || '').trim());
          if (txt.length > 0 && cur.querySelectorAll('button[role="switch"]').length === 1) {
            rowEl = cur;
            break;
          }
          cur = cur.parentElement;
        }
      }
      const rawText = ((rowEl && rowEl.innerText) || '').trim();
      const lines = rawText.split('\n').map((l) => l.trim()).filter(Boolean);
      const name = lines[0] || (sw.getAttribute('aria-label') || '').trim() || `automation_${idx}`;
      const isRemote = /\bremote\b|\bremoto\b/i.test(rawText);
      return {
        index: idx,
        name,
        active,
        is_remote: isRemote,
        summary: lines.join(' | ').slice(0, 260),
      };
    });
    return { url: location.href, accountAria, items };
  });
}

async function closeModalIfOpen(page) {
  const cancelBtn = page.locator('button:has-text("Cancel"), button:has-text("Annulla")').first();
  if (await cancelBtn.isVisible().catch(() => false)) {
    await cancelBtn.click({ timeout: 3000 }).catch(() => {});
    await page.waitForTimeout(300);
  }
}

async function selectDropdownOption(page, triggerLocator, optionText) {
  await triggerLocator.click({ timeout: 5000 });
  await page.waitForTimeout(250);
  const opt = page
    .locator('[role="option"], [role="menuitem"], li, button')
    .filter({ hasText: new RegExp(`^\\s*${optionText.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')}\\s*$`, 'i') })
    .first();
  if (await opt.isVisible().catch(() => false)) {
    await opt.click({ timeout: 5000 });
    await page.waitForTimeout(200);
    return true;
  }
  await page.keyboard.press('Escape').catch(() => {});
  return false;
}

async function createAutomation(page, item) {
  const addBtn = page
    .locator('button[aria-label*="Add automation" i], button:has-text("Add automation")')
    .first();
  await addBtn.click({ timeout: 6000 });
  await page.waitForTimeout(500);

  // Name
  const nameInput = page
    .locator('input[aria-label="Name"], input[placeholder="Untitled"], input[type="text"]')
    .first();
  await nameInput.fill(item.name, { timeout: 5000 });

  // Model (default Gemini Flash)
  const desiredModel = String(item.model || 'Gemini Flash');
  const modelBtn = page.locator('[role="combobox"]:has-text("Gemini")').first();
  if (await modelBtn.isVisible().catch(() => false)) {
    const curModelTxt = (await modelBtn.innerText().catch(() => '')) || '';
    if (!curModelTxt.toLowerCase().includes(desiredModel.toLowerCase())) {
      await selectDropdownOption(page, modelBtn, desiredModel);
    }
  }

  // Project (required for Back-Office Remoto; abort safely before deleting anything if missing)
  const desiredProject = String(item.project || '').trim();
  if (desiredProject) {
    const projBtn = page.locator('[role="combobox"]:has-text("Standalone")').first();
    if (await projBtn.isVisible().catch(() => false)) {
      const selected = await selectDropdownOption(page, projBtn, desiredProject);
      if (!selected) {
        await closeModalIfOpen(page);
        return {
          ok: false,
          action: 'create_failed',
          name: item.name,
          error: `project_select_failed:${desiredProject}`,
        };
      }
    } else {
      const alreadyProj = page
        .locator('[role="combobox"]')
        .filter({ hasText: desiredProject })
        .first();
      if (!(await alreadyProj.isVisible().catch(() => false))) {
        await closeModalIfOpen(page);
        return {
          ok: false,
          action: 'create_failed',
          name: item.name,
          error: `project_combobox_not_found:${desiredProject}`,
        };
      }
    }
  }

  // Schedule
  const addScheduleBtn = page.locator('button:has-text("Add schedule")').first();
  if (await addScheduleBtn.isVisible().catch(() => false)) {
    await addScheduleBtn.click({ timeout: 5000 });
    await page.waitForTimeout(300);
  }

  // Frequency -> Every day
  const freqSelect = page.locator('select').first();
  if (await freqSelect.isVisible().catch(() => false)) {
    await freqSelect.selectOption('daily').catch(() => {});
  } else {
    const freqBtn = page.locator('button:has-text("Every"), [role="combobox"]:has-text("Every")').first();
    if (await freqBtn.isVisible().catch(() => false)) {
      await selectDropdownOption(page, freqBtn, 'Every day');
    }
  }

  // Hour slot
  const targetLabel = formatHour12(item.hour_24);
  const hourSelect = page.locator('select').nth(1);
  if (await hourSelect.isVisible().catch(() => false)) {
    await hourSelect.selectOption({ label: targetLabel }).catch(() => {});
  } else {
    const hourBtn = page
      .locator('button:has-text("AM"), button:has-text("PM"), [role="combobox"]:has-text("AM"), [role="combobox"]:has-text("PM")')
      .first();
    if (await hourBtn.isVisible().catch(() => false)) {
      await selectDropdownOption(page, hourBtn, targetLabel);
    }
  }

  // Prompt
  const promptBox = page.locator('textarea[aria-label="Prompt"], textarea').first();
  await promptBox.fill(item.prompt, { timeout: 5000 });

  // Submit Create
  const createBtn = page.locator('button:has-text("Create")').last();
  await createBtn.click({ timeout: 6000 });
  await page.waitForTimeout(1000);
  return { ok: true, action: 'created', name: item.name, hour_24: item.hour_24, project: desiredProject || null };
}

async function deleteAutomationByName(page, name) {
  const row = page.locator('div, li, tr').filter({ hasText: name }).filter({ has: page.locator('button[role="switch"]') }).last();
  const actionsBtn = row.locator('button[aria-label="Actions" i], button[aria-label*="More" i]').first();
  if (!(await actionsBtn.isVisible().catch(() => false))) {
    return { ok: false, action: 'delete_failed', name, error: 'actions_button_not_found' };
  }
  await actionsBtn.click({ timeout: 5000 });
  await page.waitForTimeout(300);
  const delItem = page.locator('[role="menuitem"]:has-text("Delete"), button:has-text("Delete")').last();
  await delItem.click({ timeout: 5000 });
  await page.waitForTimeout(400);
  const confirmBtn = page.locator('button:has-text("Delete"), button:has-text("Confirm")').last();
  if (await confirmBtn.isVisible().catch(() => false)) {
    await confirmBtn.click({ timeout: 4000 }).catch(() => {});
  }
  await page.waitForTimeout(800);
  return { ok: true, action: 'deleted', name };
}

async function clickRefreshAllCredentials(page) {
  const btn = page
    .locator('button[aria-label*="Refresh all credentials" i], button:has-text("Refresh all credentials")')
    .first();
  if (!(await btn.isVisible().catch(() => false))) {
    return { ok: false, skipped: true, reason: 'button_not_found' };
  }
  await btn.click({ timeout: 5000 });
  await page.waitForTimeout(1500);
  return { ok: true, clicked: true };
}

async function main() {
  const args = parseArgs(process.argv);
  let spec = { desired: [], managed_name_regex: DEFAULT_MANAGED_RE.source, refresh_credentials: true };
  if (args.specFile) {
    spec = JSON.parse(fs.readFileSync(args.specFile, 'utf-8'));
  }
  const managedRe = new RegExp(spec.managed_name_regex || DEFAULT_MANAGED_RE.source, 'i');
  const hadTabBefore = await hasExistingSidecarsTab(args.port);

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
    });
    process.exit(0);
  }

  const { page, release } = session;
  const createdTabByUs = !hadTabBefore;

  try {
    const readiness = await waitForPageReady(page, 15000);
    if (readiness.state === 'login_url' || readiness.state === 'login_form') {
      emit({ ok: false, status: 'login_required', url: readiness.url });
      return;
    }

    await page.waitForTimeout(800);
    const info = await inspectPage(page);
    const accountEmail = extractEmail(info.accountAria);

    if (args.expectedEmail) {
      const expLow = args.expectedEmail.toLowerCase();
      const gotLow = String(accountEmail || '').toLowerCase();
      if (!gotLow || gotLow !== expLow) {
        emit({
          ok: false,
          status: 'wrong_account',
          account_email: accountEmail,
          expected_email: args.expectedEmail,
        });
        return;
      }
    }

    if (args.mode === 'inspect') {
      emit({
        ok: true,
        status: 'inspected',
        account_email: accountEmail,
        url: info.url,
        automations: info.items,
      });
      return;
    }

    const existingManaged = info.items.filter((it) => managedRe.test(it.name));
    const desiredList = Array.isArray(spec.desired) ? spec.desired : [];
    const desiredByName = new Map(desiredList.map((d) => [d.name, d]));
    const existingByName = new Map(existingManaged.map((e) => [e.name, e]));

    const toCreate = [];
    const toKeep = [];
    const toDelete = [];

    for (const d of desiredList) {
      const cur = existingByName.get(d.name);
      if (!cur) {
        toCreate.push(d);
      } else {
        const curHour = parseScheduleHour24(cur.summary);
        if (curHour === d.hour_24 && cur.active) {
          toKeep.push({ name: d.name, hour_24: d.hour_24 });
        } else {
          toDelete.push(cur);
          toCreate.push(d);
        }
      }
    }
    for (const e of existingManaged) {
      if (!desiredByName.has(e.name)) {
        toDelete.push(e);
      }
    }

    const diff = {
      keep: toKeep,
      create: toCreate.map((d) => ({ name: d.name, hour_24: d.hour_24 })),
      delete: toDelete.map((e) => ({ name: e.name, summary: e.summary })),
    };

    if (args.dryRun) {
      emit({
        ok: true,
        status: 'dry_run',
        account_email: accountEmail,
        diff,
        existing_managed_count: existingManaged.length,
        desired_count: desiredList.length,
      });
      return;
    }

    const results = [];
    // Safe create-before-delete order: never remove existing working automations if creation fails.
    const sameNameDeletes = toDelete.filter((delItem) => desiredByName.has(delItem.name));
    const obsoleteDeletes = toDelete.filter((delItem) => !desiredByName.has(delItem.name));

    for (const delItem of sameNameDeletes) {
      results.push(await deleteAutomationByName(page, delItem.name));
    }

    let allCreatedOk = true;
    for (const crItem of toCreate) {
      await closeModalIfOpen(page);
      const crRes = await createAutomation(page, crItem);
      results.push(crRes);
      if (!crRes.ok) {
        allCreatedOk = false;
        break;
      }
    }

    if (allCreatedOk) {
      for (const delItem of obsoleteDeletes) {
        results.push(await deleteAutomationByName(page, delItem.name));
      }
    }

    let refreshRes = null;
    if (allCreatedOk && spec.refresh_credentials !== false && desiredList.length > 0) {
      refreshRes = await clickRefreshAllCredentials(page);
    }

    emit({
      ok: allCreatedOk,
      status: allCreatedOk ? 'synced' : 'create_failed',
      account_email: accountEmail,
      existing_managed_count: existingManaged.length,
      all_created_ok: allCreatedOk,
      diff,
      results,
      refresh_credentials: refreshRes,
    });
  } catch (err) {
    emit({
      ok: false,
      status: 'runtime_error',
      error: err && err.message ? err.message : String(err),
    });
  } finally {
    if (createdTabByUs && page) {
      await page.close().catch(() => {});
    }
    await release({ idleStopMinutes: 10, armedBy: 'cloud_automations_sync' });
    process.exit(0);
  }
}

main();
